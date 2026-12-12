"""The cloud server: accounts, TV sign-in, the relay, billing, and keeping subscribers apart."""
import asyncio
import hashlib
import hmac
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from redzone.cloud import billing
from redzone.cloud.accounts import AccountError, Accounts
from redzone.cloud.hub import Hub
from redzone.cloud.server import build_cloud_app


# --- accounts ----------------------------------------------------------------------

def test_signup_login_and_trial(tmp_path):
    now = [1_000_000.0]
    a = Accounts(tmp_path / "a.db", trial_days=7, clock=lambda: now[0])
    u = a.signup("Fan@Example.com", "correct horse")
    assert u.email == "fan@example.com" and u.status_at(now[0]) == "trial" and u.entitled(now[0])
    assert a.login("fan@example.com", "correct horse").id == u.id
    for bad in (("fan@example.com", "wrong pass"), ("nobody@example.com", "correct horse")):
        with pytest.raises(AccountError):
            a.login(*bad)
    with pytest.raises(AccountError):
        a.signup("fan@example.com", "another one")
    with pytest.raises(AccountError):
        a.signup("not-an-email", "longenough")
    with pytest.raises(AccountError):
        a.signup("x@example.com", "short")
    assert not a.user(u.id).entitled(now[0] + 8 * 86400)   # trial over
    row = a.db.execute("SELECT pw FROM users").fetchone()[0]
    assert row.startswith("scrypt$") and "correct horse" not in row


def test_sessions_are_hashed_and_end(tmp_path):
    a = Accounts(tmp_path / "a.db")
    u = a.signup("a@example.com", "password1")
    tok = a.new_session(u.id)
    assert a.session_user(tok).id == u.id
    assert tok not in json.dumps(a.db.execute("SELECT * FROM sessions").fetchall())
    a.end_session(tok)
    assert a.session_user(tok) is None


def test_device_code_flow(tmp_path):
    a = Accounts(tmp_path / "a.db")
    u = a.signup("a@example.com", "password1")
    dc, uc = a.start_device("Living room")
    assert a.poll_device(dc) is None                       # not linked yet
    assert a.link_code(uc.lower().replace("-", " "), u.id) == "Living room"   # forgiving about typing
    did, tok = a.poll_device(dc)
    assert a.device_by_token(tok).user_id == u.id
    with pytest.raises(AccountError):
        a.poll_device(dc)                                  # the token is handed out once
    other = a.signup("b@example.com", "password2")
    assert not a.remove_device(other.id, did)              # can't remove someone else's TV
    assert a.remove_device(u.id, did) and a.device_by_token(tok) is None


# --- billing -----------------------------------------------------------------------

def _sign(payload: bytes, secret: str, t: int | None = None) -> str:
    t = t or int(time.time())
    return f"t={t},v1=" + hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()


def test_webhook_signature():
    body = b'{"id":"evt_1","type":"ping"}'
    assert billing.verify(body, _sign(body, "whsec_x"), "whsec_x")["id"] == "evt_1"
    for header in (_sign(body, "whsec_other"), _sign(body, "whsec_x", int(time.time()) - 3600), "garbage"):
        with pytest.raises(billing.BillingError):
            billing.verify(body, header, "whsec_x")
    with pytest.raises(billing.BillingError):
        billing.verify(body + b" ", _sign(body, "whsec_x"), "whsec_x")


def test_subscription_lifecycle(tmp_path):
    a = Accounts(tmp_path / "a.db", trial_days=0)
    u = a.signup("a@example.com", "password1")
    assert u.status == "inactive"
    now = time.time()
    assert billing.handle(a, {"id": "e1", "type": "checkout.session.completed", "data": {"object": {
        "client_reference_id": str(u.id), "customer": "cus_1", "subscription": "sub_1", "mode": "subscription"}}}) \
        == "linked customer"
    sub = {"id": "sub_1", "customer": "cus_1", "status": "active", "metadata": {"user_id": str(u.id)},
           "items": {"data": [{"current_period_end": now + 30 * 86400}]}}   # newer API: period on the item
    assert billing.handle(a, {"id": "e2", "type": "customer.subscription.created", "data": {"object": sub}}) == "active"
    assert a.user(u.id).status == "active" and a.user(u.id).paid_until > now + 29 * 86400
    assert billing.handle(a, {"id": "e2", "type": "customer.subscription.created", "data": {"object": sub}}) \
        == "duplicate"
    gone = {**sub, "status": "canceled"}
    assert billing.handle(a, {"id": "e3", "type": "customer.subscription.deleted", "data": {"object": gone}}) == "ended"
    assert a.user(u.id).status == "inactive"


def test_season_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("RZ_SEASON_END", "2099-02-15")
    a = Accounts(tmp_path / "a.db", trial_days=0)
    u = a.signup("a@example.com", "password1")
    billing.handle(a, {"id": "e1", "type": "checkout.session.completed", "data": {"object": {
        "client_reference_id": str(u.id), "customer": "cus_9", "mode": "payment", "payment_status": "paid"}}})
    assert a.user(u.id).plan == "season" and a.user(u.id).status == "active"


# --- the server --------------------------------------------------------------------

@pytest.fixture
def cloud(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    accounts = Accounts(tmp_path / "accounts.db", trial_days=7)
    hub = Hub(tmp_path, accounts)
    with TestClient(build_cloud_app(hub, "http://testserver")) as c:
        yield c, hub
        # Stop every subscriber's engine on its own event loop while that loop still runs: nothing of this
        # test keeps going (or fetching) after it ends.
        c.portal.call(_stop_tenants, hub)
    for t in hub.tenants.values():
        if t.task:
            t.task.cancel()


async def _stop_tenants(hub):
    loop = asyncio.get_running_loop()
    mine = [t.task for t in hub.tenants.values() if t.task and t.task.get_loop() is loop]
    for task in mine:
        task.cancel()
    await asyncio.gather(*mine, return_exceptions=True)


def _user(client, email):
    c = TestClient(client.app)
    r = c.post("/api/auth/signup", json={"email": email, "password": "password123"})
    assert r.status_code == 200, r.text
    return c


def test_sign_in_required(cloud):
    client, _ = cloud
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/api/state").status_code == 401
    assert client.get("/login").status_code == 200


def test_subscribers_are_separate(cloud):
    client, hub = cloud
    a = _user(client, "a@example.com")
    b = _user(client, "b@example.com")
    assert a.post("/api/settings", json={"changes": {"teams": {"nfl": ["DAL"]}}}).json()["ok"]
    assert a.get("/api/settings").json()["config"]["teams"]["nfl"] == ["DAL"]
    assert b.get("/api/settings").json()["config"]["teams"]["nfl"] == []      # new subscribers start neutral
    assert a.get("/api/state").status_code == 200 and b.get("/api/state").status_code == 200
    assert len(hub.tenants) == 2
    me = a.get("/api/me").json()
    assert me["email"] == "a@example.com" and me["status"] == "trial"


def test_cross_site_posts_refused(cloud):
    client, _ = cloud
    a = _user(client, "a@example.com")
    r = a.post("/api/settings", json={"changes": {}}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert a.post("/api/settings", json={"changes": {}}, headers={"Origin": "http://testserver"}).status_code == 200


def test_login_rate_limited(cloud):
    client, _ = cloud
    _user(client, "a@example.com")
    codes = [client.post("/api/auth/login", json={"email": "a@example.com", "password": "nope"}).status_code
             for _ in range(12)]
    assert codes[0] == 400 and codes[-1] == 429


class FakeTV:
    """Answers the server's relay requests the way android/.../Router.kt does."""

    def __init__(self, ws):
        self.ws, self.calls, self.stop = ws, [], False

    def run(self):
        self.ws.send_text(json.dumps({"type": "hello", "model": "AFTKM"}))
        while not self.stop:
            try:
                m = json.loads(self.ws.receive_text())
            except Exception:
                return
            self.calls.append((m["method"], m["path"], m["body"]))
            body = {"/info": {"ok": True, "model": "AFTKM", "os": "Fire OS 8", "name": "Den",
                              "packages": {"youtubetv": "com.amazon.firetv.youtube.tv"},
                              "perms": {"accessibility": True, "notifications": True, "overlay": True}},
                    "/playback": {"state": "playing", "pkg": "com.amazon.firetv.youtube.tv", "position": 1},
                    }.get(m["path"], {"ok": True, "out": "opened"})
            self.ws.send_text(json.dumps({"id": m["id"], "status": 200, "body": json.dumps(body)}))


def test_tv_signs_in_and_is_driven_over_the_relay(cloud):
    client, hub = cloud
    a = _user(client, "a@example.com")
    start = client.post("/api/device/start", json={"name": "Den TV"}).json()
    assert client.post("/api/device/poll", json={"device_code": start["device_code"]}).json()["pending"]
    assert a.post("/api/devices/link", json={"code": start["user_code"]}).json()["ok"]
    got = client.post("/api/device/poll", json={"device_code": start["device_code"]}).json()
    assert not got["pending"] and got["token"]

    with pytest.raises(Exception):
        with client.websocket_connect("/ws/device", headers={"Authorization": "Bearer wrong"}) as ws:
            ws.receive_text()

    with client.websocket_connect("/ws/device", headers={"Authorization": f"Bearer {got['token']}"}) as ws:
        tv = FakeTV(ws)
        th = threading.Thread(target=tv.run, daemon=True)
        th.start()
        uid = next(iter(hub.tenants))
        for _ in range(50):
            sticks = hub.tenants[uid].engine.control.sticks
            if sticks and sticks[0].state == "connected":
                break
            time.sleep(0.05)
        st = hub.tenants[uid].engine.control.sticks[0]
        assert st.state == "connected" and st.name == "Fire TV Stick 4K (2023)" and st.kind == "relay"
        # A real tune, through the normal YouTube TV tuner, down the TV's own connection.
        from redzone.tuners.tuners import TUNERS
        res = client.portal.call(TUNERS["youtubetv"].tune, st, "espn-code", "youtubetv:espn")
        assert res.ok, res
        assert ("POST", "/view", json.dumps({"url": "https://tv.youtube.com/watch/espn-code",
                                             "package": "com.amazon.firetv.youtube.tv"})) in tv.calls
        me = a.get("/api/me").json()
        assert me["devices"][0]["online"] and me["devices"][0]["name"] == "Den TV"
        tv.stop = True
    for _ in range(50):
        if not hub.tenants[uid].engine.control.sticks:
            break
        time.sleep(0.05)
    assert hub.tenants[uid].engine.control.sticks == []      # disconnect detaches the TV


def test_webhook_updates_plan(cloud):
    client, hub = cloud
    a = _user(client, "a@example.com")
    uid = hub.accounts.user_by_email("a@example.com").id
    evt = {"id": "evt_9", "type": "customer.subscription.updated", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "active", "metadata": {"user_id": str(uid)},
        "current_period_end": time.time() + 30 * 86400}}}
    body = json.dumps(evt).encode()
    bad = client.post("/api/billing/webhook", content=body, headers={"Stripe-Signature": "t=1,v1=00"})
    assert bad.status_code == 400
    ok = client.post("/api/billing/webhook", content=body,
                     headers={"Stripe-Signature": _sign(body, "whsec_test"), "Content-Type": "application/json"})
    assert ok.json()["result"] == "active"
    assert a.get("/api/me").json()["status"] == "active"


def test_inactive_plan_means_no_tv_control(cloud):
    client, hub = cloud
    a = _user(client, "a@example.com")
    uid = hub.accounts.user_by_email("a@example.com").id
    a.get("/api/state")
    assert hub.entitled(uid)
    hub.accounts.db.execute("UPDATE users SET trial_until=0 WHERE id=?", (uid,))
    hub.forget_entitlement(uid)
    assert not hub.entitled(uid)
    assert not hub.tenants[uid].engine.control.allowed()
