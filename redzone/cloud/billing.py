"""Stripe: subscribe (Checkout), manage/cancel (Customer Portal), and the webhook that keeps plans current.

Configure with environment variables (see deploy/cloud.md):
  STRIPE_SECRET_KEY       sk_live_… / sk_test_…
  STRIPE_PRICE_ID         the price to sell (recurring = subscription, one-time = season pass)
  STRIPE_MODE             "subscription" (default) or "payment" (a one-time season pass)
  RZ_SEASON_END           season pass: ISO date it runs until, e.g. 2027-02-15
  STRIPE_WEBHOOK_SECRET   whsec_… (Dashboard → Developers → Webhooks → your endpoint)

We never see card numbers: Stripe's pages take the payment and tell us what happened via the webhook.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from datetime import datetime, timezone

import httpx

from redzone.cloud.accounts import Accounts, User

log = logging.getLogger(__name__)
API = "https://api.stripe.com/v1"
TOLERANCE_S = 300
GRACE_S = 3 * 86400          # a failed renewal keeps working this long while Stripe retries the card
ACTIVE = {"active", "trialing"}
GRACE = {"past_due"}


class BillingError(RuntimeError):
    pass


def configured() -> bool:
    return bool(os.environ.get("STRIPE_SECRET_KEY") and os.environ.get("STRIPE_PRICE_ID"))


def season_end() -> float:
    d = os.environ.get("RZ_SEASON_END", "")
    try:
        return datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return time.time() + 180 * 86400


async def _stripe(client: httpx.AsyncClient, path: str, data: dict) -> dict:
    key = os.environ.get("STRIPE_SECRET_KEY", "")
    if not key:
        raise BillingError("Payments aren't set up on this server yet")
    r = await client.post(API + path, data=data, auth=(key, ""), timeout=20)
    d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200:
        raise BillingError((d.get("error") or {}).get("message") or f"Stripe HTTP {r.status_code}")
    return d


async def checkout_url(client: httpx.AsyncClient, user: User, base_url: str) -> str:
    mode = os.environ.get("STRIPE_MODE", "subscription")
    data = {"mode": mode, "line_items[0][price]": os.environ.get("STRIPE_PRICE_ID", ""),
            "line_items[0][quantity]": "1", "client_reference_id": str(user.id),
            "success_url": f"{base_url}/account?paid=1", "cancel_url": f"{base_url}/account",
            "metadata[user_id]": str(user.id), "allow_promotion_codes": "true"}
    if user.stripe_customer:
        data["customer"] = user.stripe_customer
    else:
        data["customer_email"] = user.email
        if mode == "payment":
            data["customer_creation"] = "always"
    if mode == "subscription":
        data["subscription_data[metadata][user_id]"] = str(user.id)
    return (await _stripe(client, "/checkout/sessions", data))["url"]


async def portal_url(client: httpx.AsyncClient, user: User, base_url: str) -> str:
    if not user.stripe_customer:
        raise BillingError("No billing account yet — subscribe first")
    d = await _stripe(client, "/billing_portal/sessions",
                      {"customer": user.stripe_customer, "return_url": f"{base_url}/account"})
    return d["url"]


def verify(payload: bytes, header: str, secret: str, now: float | None = None) -> dict:
    """Check Stripe's signature (Stripe-Signature: t=…,v1=…) and return the event. Raises BillingError."""
    if not secret:
        raise BillingError("webhook secret not configured")
    parts = {}
    for item in (header or "").split(","):
        k, _, v = item.strip().partition("=")
        parts.setdefault(k, []).append(v)
    try:
        t = int(parts.get("t", [""])[0])
    except ValueError:
        raise BillingError("bad signature header") from None
    if abs((now or time.time()) - t) > TOLERANCE_S:
        raise BillingError("signature too old")
    want = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(want, v) for v in parts.get("v1", [])):
        raise BillingError("bad signature")
    return json.loads(payload)


def _period_end(sub: dict) -> float | None:
    v = sub.get("current_period_end")
    if v is None:   # newer Stripe API versions keep it on the subscription items
        items = (sub.get("items") or {}).get("data") or []
        v = max((i.get("current_period_end") or 0 for i in items), default=None)
    return float(v) if v else None


def handle(accounts: Accounts, event: dict, now: float | None = None) -> str:
    """Apply one webhook event to the user's plan. Returns what happened (for logs and tests)."""
    now = now or time.time()
    if accounts.seen_event(str(event.get("id") or "")):
        return "duplicate"
    kind = event.get("type", "")
    obj = (event.get("data") or {}).get("object") or {}
    if kind == "checkout.session.completed":
        uid = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("user_id")
        user = accounts.user(int(uid)) if uid and str(uid).isdigit() else None
        if user is None:
            return "unknown user"
        accounts.set_billing(user.id, customer=obj.get("customer") or None, sub=obj.get("subscription") or None)
        if obj.get("mode") == "payment" and obj.get("payment_status") == "paid":
            accounts.set_billing(user.id, paid_until=season_end(), plan="season")
            return "season pass"
        return "linked customer"
    if kind in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
        uid = (obj.get("metadata") or {}).get("user_id")
        user = (accounts.user(int(uid)) if uid and str(uid).isdigit() else None) or \
            accounts.user_by_customer(obj.get("customer") or "")
        if user is None:
            return "unknown user"
        status = obj.get("status", "")
        end = _period_end(obj) or now
        if kind == "customer.subscription.deleted" or status in ("canceled", "unpaid", "incomplete_expired"):
            paid = min(user.paid_until or now, now) if status != "canceled" else min(end, now)
            accounts.set_billing(user.id, customer=obj.get("customer"), sub="", paid_until=paid, plan="")
            return "ended"
        if status in ACTIVE:
            accounts.set_billing(user.id, customer=obj.get("customer"), sub=obj.get("id"), paid_until=end,
                                 plan="monthly")
            return "active"
        if status in GRACE:
            accounts.set_billing(user.id, paid_until=max(user.paid_until, now + GRACE_S))
            return "grace"
        return f"ignored status {status}"
    return "ignored"
