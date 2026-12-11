"""Channels with zero effort: the built-in code table, learning codes that work, and the shared table."""
import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient

import redzone.control as ctl
from redzone.channels import BUILTIN, PRETTY, SHARED_NAME, ChannelMap, load_builtin
from redzone.cloud.accounts import Accounts
from redzone.cloud.hub import Hub
from redzone.cloud.server import build_cloud_app
from redzone.cloud.yttv_share import SharedChannels
from redzone.config import Config
from redzone.engine import Engine
from redzone.sharing import ChannelSharing
from redzone.store import Store
from redzone.tuners.tuners import TuneResult
from tests.test_control import FakeStick

A, B, C = "AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"
INST1, INST2, INST3 = "install-one-0000000", "install-two-0000000", "install-three-00000"


# --- the built-in table -----------------------------------------------------------

def test_builtin_table_is_honest():
    d = json.loads(BUILTIN.read_text())
    assert d["channels"], "the shipped table has codes"
    for key, v in d["channels"].items():
        assert key in PRETTY, key
        assert re.fullmatch(r"[A-Za-z0-9_-]{11}", v["code"])
        assert v["verified"] is False                       # nothing in it has been checked on a TV by us
        assert v["source"] and all(u.startswith("https://github.com/") for u in v["source"])
        assert v["name"] and v["updated"]
    # local stations differ by market: never shipped
    assert not {"abc", "cbs", "fox", "nbc", "cw"} & set(d["channels"])
    assert load_builtin() == {k: v["code"] for k, v in d["channels"].items()}


def test_builtin_missing_or_broken_file_means_no_defaults(tmp_path):
    assert load_builtin(tmp_path / "nope.json") == {}
    (tmp_path / "bad.json").write_text("{not json")
    assert load_builtin(tmp_path / "bad.json") == {}


def _table(tmp_path, codes):
    tmp_path.mkdir(parents=True, exist_ok=True)
    p = tmp_path / "builtin.json"
    p.write_text(json.dumps({"channels": {k: {"code": c, "verified": False} for k, c in codes.items()}}))
    return p


def test_your_code_wins_then_shared_then_builtin(tmp_path):
    cm = ChannelMap(tmp_path / "ch.json", builtin=_table(tmp_path, {"espn": A, "tnt": B}))
    assert cm.code_for("espn") == A and cm.code_source("espn") == "builtin"
    assert cm.yttv_code("youtubetv:espn") == A and cm._tunable("youtubetv:espn")
    assert cm.code_for("nhlnetwork") is None and not cm._tunable("youtubetv:nhlnetwork")
    cm.shared = {"espn": C}
    assert cm.code_for("espn") == C and cm.code_source("espn") == "shared"
    cm.set_code_from_link("espn", f"https://tv.youtube.com/watch/{B}?x=1")
    assert cm.code_for("espn") == B and cm.code_source("espn") == "you"
    cm.remove("espn")                                    # removing yours falls back to the automatic code
    assert cm.code_for("espn") == C


def test_shared_cache_is_read_at_startup(tmp_path):
    (tmp_path / SHARED_NAME).write_text(json.dumps({"codes": {"espn": A, "tnt": "short"}}))
    cm = ChannelMap(tmp_path / "ch.json", builtin=None)
    assert cm.shared == {"espn": A}


# --- learning -----------------------------------------------------------------------

def test_learn_saves_a_new_working_code(tmp_path):
    cm = ChannelMap(tmp_path / "ch.json", builtin=None)
    assert cm.learn("espn", f"https://tv.youtube.com/watch/{A}", "playing")
    assert cm.codes["espn"] == A and cm.code_source("espn") == "learned"
    again = ChannelMap(tmp_path / "ch.json", builtin=None)     # kept across restarts
    assert again.codes["espn"] == A and again.code_how["espn"] == "playing" and again.confirmed["espn"]["code"] == A
    assert again.learn("espn", B, "playing")                    # a learned code can be replaced by a newer one
    assert again.codes["espn"] == B


def test_learn_never_overrules_your_own_link(tmp_path):
    cm = ChannelMap(tmp_path / "ch.json", builtin=None)
    cm.set_code_from_link("espn", A)
    assert not cm.learn("espn", B, "playing")
    assert cm.codes["espn"] == A and "espn" not in cm.confirmed
    assert not cm.learn("espn", A, "tuned")                     # same code: nothing changes, but it's confirmed
    assert cm.confirmed["espn"]["code"] == A


def test_legacy_codes_count_as_yours(tmp_path):
    (tmp_path / "ch.json").write_text(json.dumps({"codes": {"espn": A}}))
    cm = ChannelMap(tmp_path / "ch.json", builtin=None)
    assert cm.code_source("espn") == "you" and not cm.learn("espn", B, "tuned")


def test_learning_the_automatic_code_saves_nothing(tmp_path):
    cm = ChannelMap(tmp_path / "ch.json", builtin=_table(tmp_path, {"espn": A}))
    assert not cm.learn("espn", A, "tuned")
    assert "espn" not in cm.codes and cm.confirmed["espn"]["code"] == A
    assert cm.code_source("espn") == "builtin"                  # still shown as linked automatically


def test_learn_ignores_junk(tmp_path):
    cm = ChannelMap(tmp_path / "ch.json", builtin=None)
    for key, code in (("espn", "nope"), ("", A), ("st", A), ("st:1", A), ("ev:x", A), ("sundayticket", A)):
        assert not cm.learn(key, code)
    assert cm.codes == {} and cm.confirmed == {}


def test_only_your_own_confirmed_codes_are_shareable(tmp_path):
    cm = ChannelMap(tmp_path / "ch.json", builtin=_table(tmp_path, {"tnt": C}))
    cm.set_code_from_link("espn", A)                 # yours, not yet seen working
    assert cm.shareable() == {}
    cm.learn("espn", A, "tuned")
    cm.learn("tnt", C, "tuned")                      # the built-in code: would only vote for itself
    key = cm.add_custom("FanDuel SN SE", B)          # a channel you named yourself: never sent
    cm.learn(key, B, "tuned")
    assert cm.shareable() == {"espn": A}
    cm.mark_shared({"espn": A})
    assert cm.shareable() == {}
    assert ChannelMap(tmp_path / "ch.json", builtin=None).shared_sent == {"espn": A}


# --- learning from playback (the tuner) ---------------------------------------------

class FakeTuner:
    def __init__(self, ok=True):
        self.ok = ok

    async def tune(self, stick, ref, target):
        return TuneResult(self.ok, target, 1.0, ["playing"], "" if self.ok else "video never started")


def _controller(cfg, tmp_path, monkeypatch, ok=True, dry=False):
    cfg.update({"mode": {"dry_run": dry}})
    cm = ChannelMap(tmp_path / "ch.json", builtin=_table(tmp_path, {"espn": A}))
    c = ctl.Controller(cfg, cm)
    c.sticks = [FakeStick("a:5555")]
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", FakeTuner(ok))
    return c, cm


def test_a_confirmed_tune_is_learned(cfg, tmp_path, monkeypatch):
    c, cm = _controller(cfg, tmp_path, monkeypatch)
    cm.codes["tnt"] = B
    assert asyncio.run(c.execute("youtubetv:espn")).ok
    assert cm.confirmed["espn"]["code"] == A and cm.confirmed["espn"]["how"] == "tuned"
    assert asyncio.run(c.execute("youtubetv:tnt")).ok
    assert cm.confirmed["tnt"]["code"] == B
    assert asyncio.run(c.execute("youtubetv:st:" + C)).ok          # Sunday Ticket slots aren't channels
    assert set(cm.confirmed) == {"espn", "tnt"}


def test_a_failed_or_dry_tune_teaches_nothing(cfg, tmp_path, monkeypatch):
    c, cm = _controller(cfg, tmp_path, monkeypatch, ok=False)
    assert not asyncio.run(c.execute("youtubetv:espn")).ok
    assert cm.confirmed == {}
    c, cm = _controller(cfg, tmp_path / "dry", monkeypatch, dry=True)
    assert asyncio.run(c.execute("youtubetv:espn")).dry_run and cm.confirmed == {}


# --- the shared table on the server -------------------------------------------------

def test_a_code_is_trusted_only_when_two_installs_agree(tmp_path):
    t = SharedChannels(tmp_path / "s.db")
    t.report(INST1, {"espn": A}, now=1000)
    t.report(INST1, {"espn": A}, now=1001)                  # the same install twice is still one vote
    assert t.table(now=1002)["channels"] == {}
    t.report(INST2, {"espn": A}, now=1003)
    got = t.table(now=1004)["channels"]["espn"]
    assert got["code"] == A and got["installs"] == 2 and got["trusted"]


def test_majority_wins_then_the_newest(tmp_path):
    t = SharedChannels(tmp_path / "s.db")
    t.report(INST1, {"espn": A, "tnt": A}, now=1000)
    t.report(INST2, {"espn": A, "tnt": A}, now=1001)
    t.report(INST3, {"espn": B}, now=1002)
    t.report("install-four-000000", {"espn": B, "tnt": B}, now=1003)
    t.report("install-five-000000", {"espn": A, "tnt": B}, now=1004)
    ch = t.table(now=1005)["channels"]
    assert ch["espn"]["code"] == A                          # 3 installs beat 2
    assert ch["tnt"]["code"] == B and ch["tnt"]["installs"] == 2   # 2 vs 2: the most recent report wins


def test_an_install_changing_its_code_moves_its_vote(tmp_path):
    t = SharedChannels(tmp_path / "s.db")
    t.report(INST1, {"espn": A}, now=1000)
    t.report(INST2, {"espn": A}, now=1000)
    t.report(INST1, {"espn": B}, now=1001)
    assert t.table(now=1002)["channels"] == {}


def test_old_votes_expire(tmp_path):
    t = SharedChannels(tmp_path / "s.db", max_age_days=10)
    t.report(INST1, {"espn": A}, now=0)
    t.report(INST2, {"espn": A}, now=0)
    assert t.table(now=5 * 86400)["channels"]
    t._cache = None
    assert t.table(now=11 * 86400)["channels"] == {}


def test_reports_are_checked_and_anonymous(tmp_path):
    t = SharedChannels(tmp_path / "s.db")
    for bad in (("short", {"espn": A}), (INST1, {}), (INST1, "espn"), (INST1, {f"k{i}": A for i in range(61)})):
        with pytest.raises(ValueError):
            t.report(*bad)
    # junk pairs are dropped: bad codes, channels someone named themselves, unknown channels, Sunday Ticket
    assert t.report(INST1, {"espn": "nope", "c-my-rsn": A, "madeup": A, "st": A, "tnt": A}) == 1
    rows = t.db.execute("SELECT * FROM votes").fetchall()
    assert len(rows) == 1 and INST1 not in json.dumps(rows)     # only a salted hash of the install id
    assert SharedChannels(tmp_path / "s.db").salt == t.salt    # stable across restarts
    assert t.min_installs == 2 and SharedChannels(tmp_path / "t.db", min_installs=1).min_installs == 2


@pytest.fixture
def cloud(tmp_path):
    hub = Hub(tmp_path, Accounts(tmp_path / "accounts.db"))
    with TestClient(build_cloud_app(hub, "http://testserver")) as c:
        yield c, hub


def test_cloud_endpoints(cloud):
    c, hub = cloud
    assert c.get("/api/yttv/table").json()["channels"] == {}       # no sign-in needed
    assert c.post("/api/yttv/report", json={"install": INST1, "codes": {"espn": A}}).json() == {"ok": True, "taken": 1}
    assert c.post("/api/yttv/report", json={"install": INST2, "codes": {"espn": A}}).json()["ok"]
    hub.shared_channels._cache = None
    assert c.get("/api/yttv/table").json()["channels"]["espn"]["code"] == A
    assert c.post("/api/yttv/report", json={"install": "x", "codes": {"espn": A}}).status_code == 400
    assert "testclient" not in json.dumps(hub.shared_channels.db.execute("SELECT * FROM votes").fetchall())


def test_cloud_report_is_rate_limited(cloud):
    c, _ = cloud
    codes = [c.post("/api/yttv/report", json={"install": INST1, "codes": {"espn": A}}).status_code for _ in range(14)]
    assert codes[0] == 200 and codes[-1] == 429


def test_cloud_subscribers_share_into_the_table(cloud):
    _, hub = cloud
    t = hub.tenant(1)
    assert t.engine.sharing.local is hub.shared_channels and t.engine.sharing.active


# --- the brain's side ---------------------------------------------------------------

class FakeResp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class FakeClient:
    def __init__(self, table=None):
        self.table = table or {"channels": {}}
        self.gets, self.posts = [], []

    async def get(self, url, **kw):
        self.gets.append(url)
        return FakeResp(self.table)

    async def post(self, url, json=None, **kw):
        self.posts.append((url, json))
        return FakeResp({"ok": True})


def _sharing(tmp_path, **over):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"channel_sharing": {"url": "https://pulse.example/", **over}})
    cm = ChannelMap(tmp_path / "ch.json", builtin=None)
    return ChannelSharing(cfg, cm), cm


def test_defaults_are_on_but_go_nowhere_without_a_server(cfg):
    assert cfg.get("channel_sharing.enabled") is True and cfg.get("channel_sharing.url") == ""


def test_fetch_caches_and_uses_trusted_codes(tmp_path):
    s, cm = _sharing(tmp_path)
    fc = FakeClient({"channels": {"espn": {"code": A, "installs": 3, "trusted": True},
                                  "tnt": {"code": "bad"}, "Bad Key": {"code": B}, "fs1": {"code": C, "trusted": False}},
                     "min_installs": 2})
    assert asyncio.run(s.refresh(fc)) == 1
    assert fc.gets == ["https://pulse.example/api/yttv/table"]
    assert cm.shared == {"espn": A} and cm.code_source("espn") == "shared"
    assert ChannelMap(tmp_path / "ch.json", builtin=None).shared == {"espn": A}   # cached in data/


def test_contribute_sends_only_new_working_codes(tmp_path):
    s, cm = _sharing(tmp_path)
    fc = FakeClient()
    assert asyncio.run(s.contribute(fc)) == 0 and fc.posts == []     # nothing confirmed yet: nothing sent
    cm.learn("espn", A, "playing")
    assert asyncio.run(s.contribute(fc)) == 1
    url, body = fc.posts[0]
    assert url == "https://pulse.example/api/yttv/report" and body["codes"] == {"espn": A}
    assert set(body) == {"install", "codes"} and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", body["install"])
    assert s.install_id() == body["install"]                         # the same random id every time
    assert asyncio.run(s.contribute(fc)) == 0 and len(fc.posts) == 1   # already sent


def test_turned_off_means_nothing_sent_or_fetched(tmp_path):
    (tmp_path / SHARED_NAME).write_text(json.dumps({"codes": {"espn": A}}))
    s, cm = _sharing(tmp_path, enabled=False)
    assert cm.shared == {}                                           # the cached table isn't used either
    cm.learn("espn", B, "playing")
    fc = FakeClient({"channels": {"espn": {"code": A}}})
    assert asyncio.run(s.refresh(fc)) == 0 and asyncio.run(s.contribute(fc)) == 0
    assert fc.gets == [] and fc.posts == [] and not s.active


def test_no_server_set_is_a_no_op(tmp_path):
    s, cm = _sharing(tmp_path, url="")
    cm.learn("espn", A, "playing")
    fc = FakeClient()
    assert asyncio.run(s.refresh(fc)) == 0 and asyncio.run(s.contribute(fc)) == 0 and not fc.posts


def test_local_table_round_trip(tmp_path):
    table = SharedChannels(tmp_path / "s.db")
    table.report(INST1, {"espn": A})
    s, cm = _sharing(tmp_path / "me", url="")
    s.local = table
    cm.learn("espn", A, "playing")
    assert asyncio.run(s.contribute()) == 1
    table._cache = None
    assert asyncio.run(s.refresh()) == 1 and cm.shared == {"espn": A}


def test_phone_shows_automatic_channels(tmp_path):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"), home=tmp_path)
    e.channels.builtin = {"espn": A}
    e.channels.shared = {"tnt": B}
    e.channels.set_code_from_link("fox", C)
    e.channels.learn("nbc", C, "playing")
    v = {c["key"]: c for c in e.channels_view()["channels"]}
    assert (v["espn"]["code"], v["espn"]["source"], v["espn"]["auto"]) == (A, "builtin", True)
    assert (v["tnt"]["source"], v["tnt"]["auto"]) == ("shared", True)
    assert (v["fox"]["source"], v["fox"]["auto"]) == ("you", False)
    assert (v["nbc"]["source"], v["nbc"]["auto"]) == ("learned", True)
    assert v["nhlnetwork"]["code"] is None and v["nhlnetwork"]["auto"] is False
    assert e.channels_view()["sharing"] == {"on": True, "connected": False}
