"""Picking which TV Pulse drives (the phone's cast button)."""
import json

from fastapi.testclient import TestClient

from redzone.channels import ChannelMap
from redzone.config import Config
from redzone.control import Controller
from redzone.engine import Engine
from redzone.store import Store
from redzone.web.server import build_app


def _devices(path, use=None):
    d = {"sticks": [{"kind": "samsung", "host": "10.0.0.1", "name": "Big Dom"},
                    {"kind": "samsung", "host": "10.0.0.2", "name": "Bedroom TV"}]}
    if use:
        d["use"] = use
    path.write_text(json.dumps(d))


def _ctl(tmp_path):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    c = Controller(cfg, ChannelMap(tmp_path / "channels.json"), devices_path=tmp_path / "devices.json")
    c.load_devices()
    for s in c.sticks:
        s.state = "connected"
    return c


def test_use_sets_main_and_persists(tmp_path):
    _devices(tmp_path / "devices.json")
    c = _ctl(tmp_path)
    assert c.main.host == "10.0.0.1"
    assert c.use("10.0.0.2") is True
    assert c.main.host == "10.0.0.2"
    assert json.loads((tmp_path / "devices.json").read_text())["use"] == "10.0.0.2"
    c2 = _ctl(tmp_path)
    assert c2.main.host == "10.0.0.2"
    assert [r["in_use"] for r in c2.status()] == [False, True]


def test_use_unknown_host_falls_back(tmp_path):
    _devices(tmp_path / "devices.json", use="9.9.9.9")
    c = _ctl(tmp_path)
    assert c.main.host == "10.0.0.1"
    assert c.use("9.9.9.9") is False
    assert c.main.host == "10.0.0.1"


def test_two_tvs_in_different_rooms_are_not_a_standby_pair(tmp_path):
    _devices(tmp_path / "devices.json")
    c = _ctl(tmp_path)
    assert c.two_stick is False


def test_api_tv_use(tmp_path):
    _devices(tmp_path / "devices.json")
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.control.devices_path = tmp_path / "devices.json"
    e.control.load_devices()
    for s in e.control.sticks:
        s.state = "connected"
    client = TestClient(build_app(e))
    r = client.post("/api/tv/use", json={"host": "10.0.0.2"}).json()
    assert r["ok"] is True and "Bedroom TV" in r["message"]
    assert e.control.main.host == "10.0.0.2"
    assert client.post("/api/tv/use", json={"host": "1.2.3.4"}).json()["ok"] is False
