"""Setting up a Fire TV / Google TV stick from the phone: type the code the TV shows, Pulse finds the stick."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from redzone import tvsetup
from redzone.config import Config
from redzone.engine import Engine
from redzone.store import Store
from redzone.tuners.agent import AgentStick
from redzone.web.server import build_app

CODE = "ABCD2345"


class Sticks:
    """Two sticks on the Wi-Fi with the Pulse app; only 10.0.0.6 has the code the phone types."""

    def __init__(self, perms=None):
        self.perms = perms if perms is not None else {"accessibility": True, "notifications": True, "overlay": True}
        self.calls = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        self.calls.append((host, req.method, path))
        token = {"10.0.0.5": "ZZZZZZZZ", "10.0.0.6": CODE}.get(host)
        if token is None:
            raise httpx.ConnectError("nothing there")
        if req.headers.get("x-rz-token") != token:
            return httpx.Response(401, json={"ok": False, "out": "wrong token"})
        if path == "/info":
            return httpx.Response(200, json={"ok": True, "model": "AFTKM", "os": "Fire OS 8", "name": "Living room",
                                             "packages": {"youtubetv": "com.amazon.firetv.youtube.tv"},
                                             "perms": self.perms})
        return httpx.Response(200, json={"ok": True, "out": ""})


@pytest.fixture
def setup(tmp_path, monkeypatch):
    fake = Sticks(perms={"accessibility": False, "notifications": True, "overlay": False})

    def http(self):
        if self._client is None:
            self._client = httpx.AsyncClient(transport=httpx.MockTransport(fake), headers={"X-RZ-Token": self.token})
        return self._client
    monkeypatch.setattr(AgentStick, "_http", http)

    async def find(ip=None, timeout_s=0.6):
        return [{"ip": "10.0.0.5"}, {"ip": "10.0.0.6"}]
    monkeypatch.setattr(tvsetup, "find_sticks", find)
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.control.devices_path = tmp_path / "devices.json"
    e.control.load_devices()
    return e, TestClient(build_app(e)), fake


def test_code_is_cleaned_and_checked():
    assert tvsetup.clean_code(" abcd-2345 ") == CODE
    assert tvsetup.code_problem(CODE) == ""
    assert "8 letters" in tvsetup.code_problem("ABC")
    assert "never has 0" in tvsetup.code_problem("ABCD0123")


def test_pair_finds_the_stick_that_has_the_code(setup):
    e, c, fake = setup
    r = c.post("/api/tv/stick/pair", json={"code": "abcd-2345"}).json()
    assert r["ok"] is True, r
    assert r["host"] == "10.0.0.6:8779" and r["fire_tv"] is True
    assert [p["key"] for p in r["missing_perms"]] == ["overlay", "accessibility"]
    assert r["missing_apps"] == []
    d = json.loads(e.control.devices_path.read_text())
    assert d["use"] == "10.0.0.6:8779"
    assert d["sticks"][0] == {**d["sticks"][0], "kind": "agent", "token": CODE, "host": "10.0.0.6:8779"}
    assert e.control.main.host == "10.0.0.6:8779" and e.control.main.controllable
    assert ("10.0.0.6", "POST", "/overlay") in fake.calls          # "Pulse is connected" on the TV


def test_wrong_code_says_so_in_plain_words(setup):
    _, c, _ = setup
    r = c.post("/api/tv/stick/pair", json={"code": "QQQQ2345"}).json()
    assert r["ok"] is False and r["why"] == "code" and "doesn't match" in r["message"]
    r = c.post("/api/tv/stick/pair", json={"code": "12"}).json()
    assert r["ok"] is False and r["why"] == "code"


def test_no_stick_on_the_wifi(setup, monkeypatch):
    _, c, _ = setup

    async def none(ip=None, timeout_s=0.6):
        return []
    monkeypatch.setattr(tvsetup, "find_sticks", none)
    r = c.post("/api/tv/stick/pair", json={"code": CODE}).json()
    assert r["ok"] is False and r["why"] == "none" and "Open the Pulse app on the TV" in r["message"]
    assert c.post("/api/tv/stick/find", json={}).json()["found"] == []


def test_pair_by_address_and_refuses_public_ones(setup):
    _, c, fake = setup
    assert c.post("/api/tv/stick/pair", json={"code": CODE, "ip": "8.8.8.8"}).json()["ok"] is False
    assert c.post("/api/tv/stick/pair", json={"code": CODE, "ip": "10.0.0.6"}).json()["ok"] is True
    assert ("10.0.0.5", "GET", "/info") not in fake.calls        # went straight there, no search


def test_pair_address_that_moved_falls_back_to_search(setup):
    _, c, _ = setup
    r = c.post("/api/tv/stick/pair", json={"code": CODE, "ip": "10.0.0.99"}).json()
    assert r["ok"] is True and r["host"] == "10.0.0.6:8779"


def test_find_marks_paired_sticks(setup):
    _, c, _ = setup
    c.post("/api/tv/stick/pair", json={"code": CODE})
    found = c.post("/api/tv/stick/find", json={}).json()["found"]
    assert {f["ip"]: f["paired"] for f in found} == {"10.0.0.5": False, "10.0.0.6": True}


def test_check_again_after_turning_permissions_on(setup):
    _, c, fake = setup
    assert c.post("/api/tv/stick/check", json={}).json()["ok"] is False      # nothing paired yet
    c.post("/api/tv/stick/pair", json={"code": CODE})
    fake.perms.update({"accessibility": True, "overlay": True})
    r = c.post("/api/tv/stick/check", json={}).json()
    assert r["ok"] is True and r["missing_perms"] == []


def test_grant_from_the_computer(setup, monkeypatch):
    _, c, fake = setup
    c.post("/api/tv/stick/pair", json={"code": CODE})
    seen = []

    async def grant(ip):
        seen.append(ip)
        fake.perms.update({"accessibility": True, "overlay": True})
        return True, "Done"
    monkeypatch.setattr(tvsetup, "grant_over_adb", grant)
    r = c.post("/api/tv/stick/grant", json={}).json()
    assert seen == ["10.0.0.6"] and r["ok"] is True and r["missing_perms"] == []


def test_grant_without_adb_explains(monkeypatch):
    import asyncio

    from redzone.tuners import adb

    async def no():
        return False
    monkeypatch.setattr(adb, "adb_available", no)
    ok, msg = asyncio.run(tvsetup.grant_over_adb("10.0.0.6"))
    assert ok is False and "buttons in the Pulse app" in msg


def test_tv_app_download_and_hello(setup, monkeypatch, tmp_path):
    _, c, _ = setup
    assert c.get("/api/hello").json() == {"ok": True, "app": "pulse"}
    monkeypatch.setattr(tvsetup, "apk_path", lambda: None)
    assert c.get("/tv").status_code == 404
    assert c.get("/api/tv").json()["tv_app"] is False
    apk = tmp_path / "Pulse-TV.apk"
    apk.write_bytes(b"PK fake apk")
    monkeypatch.setattr(tvsetup, "apk_path", lambda: apk)
    r = c.get("/tv")
    assert r.status_code == 200 and r.content == b"PK fake apk"
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert c.get("/api/tv").json()["tv_app"] is True
