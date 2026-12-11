"""The cloud web app.

  /login /link /account     small pages: sign in or create an account, link a TV, plan & devices
  /                         the same phone page as at home, showing YOUR RedZone
  /api/...                  the same API as at home, scoped to the signed-in subscriber
  /api/auth/*  /api/me      accounts
  /api/device/start|poll    the TV's sign-in (device code)       /api/devices  link / list / remove
  /ws/device                the TV's live connection (it dials out; see relay.py)
  /api/billing/*            Stripe checkout, portal, webhook
  /api/yttv/table|report    the shared table of YouTube TV channel codes (anonymous; see yttv_share.py)

Safety: browser sessions are HttpOnly cookies; state-changing requests from another site are refused
(Origin check); sign-in attempts are rate limited; the TV only accepts commands from this server.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from redzone.cloud import billing
from redzone.cloud.accounts import AccountError, Accounts, User
from redzone.cloud.hub import Hub
from redzone.cloud.relay import DeviceConn
from redzone.engine import Engine
from redzone.web.server import STATIC, build_app

log = logging.getLogger(__name__)
PAGES = Path(__file__).with_name("pages")
COOKIE = "rz_session"
OPEN_POSTS = {"/api/billing/webhook", "/api/device/start", "/api/device/poll", "/api/yttv/report"}


class RateLimit:
    def __init__(self, n: int, per_s: float):
        self.n, self.per_s = n, per_s
        self.hits: dict[str, deque] = defaultdict(deque)

    def ok(self, key: str) -> bool:
        now = time.time()
        q = self.hits[key]
        while q and now - q[0] > self.per_s:
            q.popleft()
        if len(q) >= self.n:
            return False
        q.append(now)
        if len(self.hits) > 50_000:
            self.hits.clear()
        return True


def build_cloud_app(hub: Hub, base_url: str = "") -> FastAPI:
    accounts = hub.accounts
    app = FastAPI(title="Pulse", docs_url=None, redoc_url=None)
    secure = base_url.startswith("https://")
    login_limit, code_limit = RateLimit(10, 600), RateLimit(30, 3600)
    share_limit, share_install_limit = RateLimit(30, 3600), RateLimit(12, 3600)
    share_salt = os.urandom(16)   # per process: the share rate limit never keeps an address, even in memory

    def anon(text: str) -> str:
        return hashlib.sha256(share_salt + text.encode()).hexdigest()[:24]

    def ip(request: Request) -> str:
        return request.client.host if request.client else "?"

    def base(request: Request) -> str:
        return base_url or str(request.base_url).rstrip("/")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path not in OPEN_POSTS:
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host", ""):
                return JSONResponse({"ok": False, "message": "cross-site request refused"}, status_code=403)
        resp = await call_next(request)
        if request.url.path.startswith("/api"):
            resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["X-Frame-Options"] = "DENY"
        return resp

    # --- who's asking --------------------------------------------------------------

    def user_of(request: Request) -> User | None:
        return accounts.session_user(request.cookies.get(COOKIE))

    def need_user(request: Request) -> User:
        u = user_of(request)
        if u is None:
            raise HTTPException(401, "Please sign in")
        return u

    async def engine_for(request: Request) -> Engine:
        return hub.tenant(need_user(request).id).engine

    def signed_in(resp: JSONResponse, uid: int) -> JSONResponse:
        resp.set_cookie(COOKIE, accounts.new_session(uid), max_age=60 * 86400, httponly=True, secure=secure,
                        samesite="lax", path="/")
        return resp

    # --- pages ---------------------------------------------------------------------

    @app.get("/")
    async def index(request: Request):
        if user_of(request) is None:
            return RedirectResponse("/login", status_code=303)
        return FileResponse(STATIC / "index.html")

    for page in ("login", "link", "account"):
        app.add_api_route(f"/{page}", lambda page=page: FileResponse(PAGES / f"{page}.html"), methods=["GET"])

    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "subscribers_loaded": len(hub.tenants),
                "games": len(hub.feed.merger.games)}

    # --- accounts ------------------------------------------------------------------

    @app.post("/api/auth/signup")
    async def signup(body: dict, request: Request):
        if os.environ.get("RZ_SIGNUP", "open") != "open":
            return JSONResponse({"ok": False, "message": "Sign-ups are closed right now"}, status_code=403)
        if not login_limit.ok(f"signup:{ip(request)}"):
            return JSONResponse({"ok": False, "message": "Too many tries — wait a few minutes"}, status_code=429)
        try:
            u = accounts.signup(str(body.get("email", "")), str(body.get("password", "")))
        except AccountError as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
        return signed_in(JSONResponse({"ok": True, "message": "Welcome! Your free trial has started."}), u.id)

    @app.post("/api/auth/login")
    async def login(body: dict, request: Request):
        email = str(body.get("email", "")).strip().lower()
        if not login_limit.ok(f"login:{ip(request)}") or not login_limit.ok(f"login:{email}"):
            return JSONResponse({"ok": False, "message": "Too many tries — wait a few minutes"}, status_code=429)
        try:
            u = accounts.login(email, str(body.get("password", "")))
        except AccountError as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
        return signed_in(JSONResponse({"ok": True, "message": "Signed in"}), u.id)

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        accounts.end_session(request.cookies.get(COOKIE))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/")
        return resp

    @app.get("/api/me")
    async def me(request: Request):
        u = need_user(request)
        t = hub.tenants.get(u.id)
        online = set(t.conns) if t else set()
        return {"email": u.email, "status": u.status, "trial_until": u.trial_until, "paid_until": u.paid_until,
                "plan": u.plan, "has_billing": bool(u.stripe_customer), "billing": billing.configured(),
                "devices": [{"id": d.id, "name": d.name, "online": d.id in online, "last_seen": d.last_seen}
                            for d in accounts.devices(u.id)]}

    # --- TV sign-in ----------------------------------------------------------------

    @app.post("/api/device/start")
    async def device_start(body: dict, request: Request):
        if not code_limit.ok(ip(request)):
            return JSONResponse({"ok": False, "message": "Too many codes — wait a bit"}, status_code=429)
        dc, uc = accounts.start_device(str(body.get("name") or "Fire TV"))
        return {"ok": True, "device_code": dc, "user_code": uc, "verify_url": f"{base(request)}/link",
                "interval": 3, "expires_in": 900}

    @app.post("/api/device/poll")
    async def device_poll(body: dict):
        try:
            got = accounts.poll_device(str(body.get("device_code", "")))
        except AccountError as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
        if got is None:
            return {"ok": True, "pending": True}
        did, tok = got
        return {"ok": True, "pending": False, "device_id": did, "token": tok}

    @app.post("/api/devices/link")
    async def device_link(body: dict, request: Request):
        u = need_user(request)
        try:
            name = accounts.link_code(str(body.get("code", "")), u.id)
        except AccountError as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
        return {"ok": True, "message": f"Linked {name} — it'll connect in a few seconds"}

    @app.delete("/api/devices/{did}")
    async def device_remove(did: str, request: Request):
        u = need_user(request)
        ok = accounts.remove_device(u.id, did)
        t = hub.tenants.get(u.id)
        if t and did in t.conns:
            t.conns[did].close()
        return {"ok": ok, "message": "Removed" if ok else "Not found"}

    @app.websocket("/ws/device")
    async def device_ws(ws: WebSocket):
        auth = ws.headers.get("authorization", "")
        dev = accounts.device_by_token(auth[7:] if auth.lower().startswith("bearer ") else None)
        if dev is None:
            await ws.close(code=4401)
            return
        await ws.accept()
        accounts.touch_device(dev.id)
        conn = DeviceConn(dev.id, ws.send_text)

        async def read():
            try:
                while True:
                    conn.feed(await ws.receive_text())
            except (WebSocketDisconnect, RuntimeError):
                pass
            finally:
                conn.close()

        reader = asyncio.create_task(read())
        try:
            await hub.attach(dev.user_id, conn, dev.name)
            log.info("TV %s (%s) connected for subscriber %s", dev.id, dev.name, dev.user_id)
            await reader
        finally:
            reader.cancel()
            conn.close()
            hub.detach(dev.user_id, conn)
            accounts.touch_device(dev.id)

    # --- shared YouTube TV channel codes (anonymous) ---------------------------------

    @app.get("/api/yttv/table")
    async def yttv_table():
        return hub.shared_channels.table()

    @app.post("/api/yttv/report")
    async def yttv_report(body: dict, request: Request):
        install = str(body.get("install", ""))
        if not share_limit.ok(anon(ip(request))) or not share_install_limit.ok(anon(install)):
            return JSONResponse({"ok": False, "message": "Too many reports — try later"}, status_code=429)
        try:
            n = hub.shared_channels.report(install, body.get("codes"))
        except ValueError as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
        return {"ok": True, "taken": n}

    # --- billing -------------------------------------------------------------------

    @app.post("/api/billing/checkout")
    async def checkout(request: Request):
        u = need_user(request)
        try:
            return {"ok": True, "url": await billing.checkout_url(hub.feed.fetcher._client, u, base(request))}
        except billing.BillingError as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)

    @app.post("/api/billing/portal")
    async def portal(request: Request):
        u = need_user(request)
        try:
            return {"ok": True, "url": await billing.portal_url(hub.feed.fetcher._client, u, base(request))}
        except billing.BillingError as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)

    @app.post("/api/billing/webhook")
    async def webhook(request: Request):
        raw = await request.body()
        try:
            event = billing.verify(raw, request.headers.get("stripe-signature", ""),
                                   os.environ.get("STRIPE_WEBHOOK_SECRET", ""))
        except (billing.BillingError, ValueError) as e:
            return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
        what = billing.handle(accounts, event)
        obj = (event.get("data") or {}).get("object") or {}
        for key in (obj.get("client_reference_id"), (obj.get("metadata") or {}).get("user_id")):
            if key and str(key).isdigit():
                hub.forget_entitlement(int(key))
        u = accounts.user_by_customer(obj.get("customer") or "")
        if u:
            hub.forget_entitlement(u.id)
        log.info("stripe %s: %s", event.get("type"), what)
        return {"ok": True, "result": what}

    # --- the phone page + API, scoped to you ---------------------------------------

    build_app(resolve=engine_for, app=app)
    return app
