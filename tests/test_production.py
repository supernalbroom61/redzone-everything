"""TV graphics on a stick with the Pulse app: the bumper around each cut, the REPLAY bug, the score strip.

None of this can split the screen: the stick draws over YouTube TV in its own overlay window, and replays
on a stick rewind the game's own stream (never the YouTube app). A Samsung TV gets none of it."""
import asyncio
import json
import time

import httpx
import pytest

from redzone import control as ctl
from redzone import production
from redzone.channels import ChannelMap
from redzone.config import Config
from redzone.decider.decider import Decision, Missed, State
from redzone.engine import Engine
from redzone.models import League, Phase, Situation
from redzone.store import Store
from redzone.tuners.agent import AgentStick
from redzone.tuners.tuners import TuneResult
from tests.conftest import nfl

ALL = ["bumper", "live", "replay", "clear", "scorebug", "headsup"]


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- the words on the card

def test_red_zone_bumper_reads_like_a_broadcast():
    g = nfl(home="PHI", away="WSH", hs=27, as_=24, q=4, clock=131, pos="WSH", down=1, ytg=4, gtg=True)
    b = production.bumper(g, "better")
    assert b == {"title": "RED ZONE", "line": "WSH 1st & Goal at PHI 4", "meta": "Q4 2:11", "score": "WSH 24 · PHI 27",
                 "away": "WSH", "home": "PHI", "away_score": 24, "home_score": 27, "poss": "WSH"}
    assert production.fallback_text(b) == "RED ZONE · WSH 1st & Goal at PHI 4 · Q4 2:11"


def test_score_chips_carry_team_colors_when_the_feed_has_them():
    g = nfl(home="PHI", away="WSH", hs=27, as_=24)
    g.home.color, g.away.color = "004c54", "#5a1414"
    t = production.teams(g)
    assert t["home_color"] == "#004C54" and t["away_color"] == "#5A1414"
    assert "poss" not in t                                  # nobody has the ball: no dot
    g.away.color = "not a color"
    assert "away_color" not in production.teams(g)          # junk never reaches the TV
    assert production.color("FFF") == "" and production.color(None) == ""
    golf = nfl()
    golf.league = League.GOLF
    assert production.teams(golf) == {} and production.teams(None) == {}


def test_bumper_titles_follow_why_pulse_cut():
    g = nfl(home="KC", away="BUF", q=2, clock=605, pos="KC", down=3, dist=7, ytg=68)
    assert production.bumper(g, "crunch")["title"] == "CRUNCH TIME"
    assert production.bumper(g, "home")["title"] == "BACK TO THE GAME"
    assert production.bumper(g, "whatever")["title"] == "LIVE"
    assert production.bumper(g, "crunch")["line"] == "KC 3rd & 7 at KC 32"   # own side of the field
    nflrz = production.bumper(None, "break_visit", "NFL RedZone")
    assert nflrz["title"] == "NFL RED ZONE" and nflrz["line"] == "NFL RedZone"


def test_clock_and_situation_for_other_sports():
    g = nfl(q=5, clock=45)
    assert production.clock(g) == "OT 0:45"
    hockey = nfl(home="NYR", away="NJD", q=3, clock=302)
    hockey.league = League.NHL
    hockey.situation = Situation(power_play="NYR", strength="5v4")
    assert production.clock(hockey) == "P3 5:02"
    assert production.situation(hockey) == "NYR power play (5v4)"
    done = nfl()
    done.phase, done.status_text = Phase.POST, "Final/OT"
    assert production.clock(done) == "Final/OT"


def test_replay_bug_text_is_clipped_for_the_corner():
    g = nfl(home="PHI", away="WSH")
    r = production.replay("Jayden Daniels pass deep right to Terry McLaurin for 35 yards, TOUCHDOWN " * 2, g,
                          "go-ahead TD")
    assert r["title"] == "REPLAY" and r["meta"] == "WSH @ PHI" and r["sub"] == "go-ahead TD"
    assert len(r["line"]) <= 70 and r["line"].endswith("…")


# ---------------------------------------------------------------- the stick's HTTP protocol

class FakeAgentHttp:
    def __init__(self, graphics):
        self.graphics, self.calls = graphics, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append((req.url.path, json.loads(req.content or b"{}")))
        if req.url.path == "/info":
            d = {"ok": True, "model": "AFTKM", "packages": {"youtubetv": "com.amazon.firetv.youtube.tv"}}
            if self.graphics is not None:
                d["graphics"] = self.graphics
            return httpx.Response(200, json=d)
        return httpx.Response(200, json={"ok": True, "out": ""})


def _http_stick(graphics):
    agent = FakeAgentHttp(graphics)
    st = AgentStick("192.168.1.50", token="T")
    st._client = httpx.AsyncClient(transport=httpx.MockTransport(agent), headers={"X-RZ-Token": "T"})
    return st, agent


def test_graphics_go_to_overlay_with_a_kind():
    st, agent = _http_stick(ALL)

    async def go():
        await st.connect()
        ok = await st.graphic("bumper", 1.5, title="RED ZONE", line="WSH 1st & Goal", meta="", hold=True)
        await st.overlay("Switching to KC @ BUF in 5s", 5, capture_back=True, kind="headsup", title="KC @ BUF")
        return ok
    assert run(go())
    body = agent.calls[1][1]
    assert agent.calls[1][0] == "/overlay"
    assert body == {"kind": "bumper", "seconds": 1.5, "title": "RED ZONE", "line": "WSH 1st & Goal", "hold": True}
    head = agent.calls[2][1]
    assert head["kind"] == "headsup" and head["capture_back"] and head["text"].startswith("Switching")


def test_an_older_agent_app_never_gets_graphics_it_cant_draw():
    st, agent = _http_stick(None)

    async def go():
        await st.connect()
        ok = await st.graphic("bumper", 1.5, title="RED ZONE")
        await st.overlay("Switching to KC @ BUF in 5s", 5, capture_back=True, kind="headsup", title="KC @ BUF")
        return ok
    assert run(go()) is False
    assert [p for p, _ in agent.calls] == ["/info", "/overlay"]
    assert "kind" not in agent.calls[1][1]          # the plain banner, as before
    assert st.can_rewind


# ---------------------------------------------------------------- around each cut

class FakeAgentStick:
    """The Pulse app on a stick as the controller sees it."""
    kind = "agent"
    state = "connected"
    controllable = True
    last_ok = 0.0
    os = "Fire OS 8"
    can_rewind = True

    def __init__(self, host="tv:8779", graphics=ALL):
        self.host = self.name = host
        self.model = "AFTKM"
        self.graphics = set(graphics)
        self.packages = {"youtubetv": "com.amazon.firetv.youtube.tv"}
        self.log: list = []
        self.exact = True          # the app seeks the player itself (False: rewind presses, like adb)
        self.last_seek: dict = {}

    async def graphic(self, kind, seconds=0.0, **f):
        self.log.append(("graphic", kind, seconds, f))
        return True

    async def seek_back(self, seconds, key, step_s, package=None):
        self.log.append(("seek_back", round(seconds)))
        self.last_seek = {"exact": self.exact, "moved_s": seconds if self.exact else -(-seconds // step_s) * step_s}
        return True

    async def seek_to_live(self, package=None):
        self.log.append(("seek_live", package))
        return self.exact

    async def cec_wake(self):
        self.log.append(("cec",))
        return True

    async def overlay(self, text, seconds=8.0, capture_back=False, **g):
        self.log.append(("overlay", text))
        return True

    def kinds(self):
        return [x[1] if x[0] == "graphic" else x[0] for x in self.log]


class FakeTuner:
    def __init__(self, ok=True, log=None):
        self.ok, self.log = ok, log

    async def tune(self, stick, ref, target):
        stick.log.append(("tune", target))
        return TuneResult(self.ok, target, 0.01, ["playing"], "" if self.ok else "video never started")


@pytest.fixture
def live(cfg, tmp_path, monkeypatch):
    cfg.update({"mode": {"dry_run": False}})
    ch = ChannelMap(tmp_path / "ch.json")
    ch.codes.update({"espn": "AAAAAAAAAAA", "fox": "BBBBBBBBBBB"})
    c = ctl.Controller(cfg, ch)
    st = FakeAgentStick()
    c.sticks = [st]
    tuner = FakeTuner()
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", tuner)
    return c, st, tuner


SHOW = {"bumper": {"title": "RED ZONE", "line": "WSH 1st & Goal at PHI 4", "meta": "Q4 2:11"}}
REPLAY_SHOW = {"bumper": {"title": "REPLAY", "line": "Daniels 35-yd TD to McLaurin"},
               "replay": {"title": "REPLAY", "line": "Daniels 35-yd TD to McLaurin", "meta": "WSH @ PHI"},
               "replay_s": 42.0}


def test_bumper_covers_the_load_then_lets_go_when_the_game_plays(live):
    c, st, _ = live
    out = run(c.execute("youtubetv:espn", show=SHOW))
    assert out.ok and not out.dry_run
    assert st.kinds() == ["bumper", "tune", "live"]
    _, _, secs, f = st.log[0]
    assert secs == 3.0 and f["hold"] and f["dim"] and f["line"] == "WSH 1st & Goal at PHI 4"
    # The switch is timed from the bumper going up to the new stream playing, and logged.
    assert out.switch_s is not None and 0 <= out.switch_s < 1
    assert c.switch_stats()["n"] == 1 and c.switch_stats()["last"] == out.switch_s


def test_switch_time_is_logged_and_kept(live, caplog):
    c, st, _ = live
    caplog.set_level("INFO", logger="redzone.control")
    run(c.execute("youtubetv:espn", show=SHOW))
    run(c.execute("youtubetv:fox", show=SHOW))
    assert c.switch_stats()["n"] == 2 and c.switch_stats()["avg"] is not None
    assert any("bumper up -> playing in" in r.getMessage() and "youtubetv:fox" in r.getMessage()
               for r in caplog.records)


def test_a_failed_switch_is_not_timed(live, monkeypatch):
    c, st, _ = live
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", FakeTuner(ok=False))
    out = run(c.execute("youtubetv:espn", show=SHOW))
    assert out.switch_s is None and c.switch_stats()["n"] == 0


def test_stick_replay_rewinds_the_live_stream_under_a_replay_bug(live):
    c, st, _ = live
    out = run(c.execute("youtubetv:espn", replay_back_s=95, show=REPLAY_SHOW))
    assert out.ok
    assert st.kinds() == ["bumper", "tune", "seek_back", "replay"]
    assert ("tune", "youtubetv:espn") in st.log          # the game's own channel, not a YouTube clip
    _, kind, secs, f = st.log[-1]
    assert secs == 42.0 and f["line"] == "Daniels 35-yd TD to McLaurin"
    # Back to live afterwards: the player jumps to the live edge and "live" takes the REPLAY bug down.
    st.log.clear()
    run(c.execute("youtubetv:espn", show=SHOW))
    assert st.kinds() == ["seek_live", "live"]


def test_a_failed_switch_takes_the_bumper_down(live, monkeypatch):
    c, st, _ = live
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", FakeTuner(ok=False))
    out = run(c.execute("youtubetv:espn", show=SHOW))
    assert not out.ok
    assert st.kinds() == ["bumper", "tune", "clear"] and st.log[-1][3] == {"what": "bumper"}


def test_no_graphics_in_dry_run_or_when_turned_off(live, cfg):
    c, st, _ = live
    cfg.update({"agent": {"overlay": False}})
    run(c.execute("youtubetv:espn", show=SHOW))
    assert st.kinds() == ["tune"]
    cfg.update({"agent": {"overlay": True}, "mode": {"dry_run": True}})
    st.log.clear()
    out = run(c.execute("youtubetv:fox", show=SHOW))
    assert out.dry_run and st.log == []


def test_an_older_app_or_a_samsung_gets_no_graphics(live):
    c, st, _ = live
    st.graphics = set()
    run(c.execute("youtubetv:espn", show=SHOW))
    assert st.kinds() == ["tune"]
    st.kind = "samsung"
    st.graphics = set(ALL)
    assert not c.graphics_on(st)


def test_a_newer_command_never_leaves_a_bumper_held_up(live, monkeypatch):
    c, st, _ = live

    class SlowTuner(FakeTuner):
        async def tune(self, stick, ref, target):
            stick.log.append(("tune", target))
            await asyncio.sleep(5)
            return TuneResult(True, target, 5, [], "")
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", SlowTuner())

    async def go():
        c.submit("youtubetv:espn", show=SHOW)
        await asyncio.sleep(0.05)
        c._task.cancel()
        await asyncio.sleep(0.05)
    run(go())
    assert st.kinds() == ["bumper", "tune", "clear"]


def test_two_sticks_draw_on_the_one_coming_on_screen(cfg, tmp_path, monkeypatch):
    cfg.update({"mode": {"dry_run": False}})
    ch = ChannelMap(tmp_path / "ch.json")
    ch.codes.update({"espn": "AAAAAAAAAAA"})
    c = ctl.Controller(cfg, ch)
    a, b = FakeAgentStick("a:8779"), FakeAgentStick("b:8779")
    c.sticks = [a, b]
    c.hdmi = {"a:8779": "HDMI1", "b:8779": "HDMI2"}
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", FakeTuner())
    out = run(c.execute("youtubetv:espn", may_cut=lambda: True, show=SHOW))
    assert out.ok and c.main is b
    assert b.kinds() == ["tune", "bumper", "cec", "live"]
    assert a.kinds() == ["clear"] and a.log[0][3] == {"what": "all"}


# ---------------------------------------------------------------- the engine's side

def _engine(tmp_path, stick, **agent):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"mode": {"dry_run": False}, "remote": {"heads_up_s": 0}, **({"agent": agent} if agent else {})})
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.control.sticks = [stick]
    g = nfl("g1", home="PHI", away="WSH", hs=27, as_=24, q=4, clock=131, pos="WSH", down=1, ytg=4, gtg=True)
    e.merger.games["g1"] = g
    e.where["g1"] = type("W", (), {"target": "youtubetv:fox"})()
    return e, g


def test_engine_sends_a_red_zone_bumper_with_the_switch(tmp_path):
    e, _ = _engine(tmp_path, FakeAgentStick())
    sent = []
    e.control.submit = lambda target, back=None, done=None, **kw: sent.append((target, back, kw.get("show")))
    d = Decision(time.time(), "switch", "g1", "crunch time", State.WATCHING, kind="better")
    e._act(d, "g0", {"g1": type("C", (), {"target": "youtubetv:fox"})()})
    target, back, show = sent[0]
    assert target == "youtubetv:fox" and back is None
    assert show == {"bumper": {"title": "RED ZONE", "line": "WSH 1st & Goal at PHI 4", "meta": "Q4 2:11",
                               "score": "WSH 24 · PHI 27", "away": "WSH", "home": "PHI",
                               "away_score": 24, "home_score": 27, "poss": "WSH"}}


def test_engine_replay_on_a_stick_rewinds_with_a_replay_bug(tmp_path):
    e, _ = _engine(tmp_path, FakeAgentStick())
    sent = []
    e.control.submit = lambda target, back=None, done=None, **kw: sent.append((target, back, kw.get("show")))
    m = Missed("g1", "p1", "Daniels 35-yd TD to McLaurin", "td", time.time() - 60, 90, why="go-ahead TD")
    e.decider.replaying, e.decider.replay_until = m, time.time() + 30
    d = Decision(time.time(), "replay", "g1", "WSH @ PHI: Daniels TD", State.REPLAY, kind="replay", replay=m)
    e._act(d, "g0", {"g1": type("C", (), {"target": "youtubetv:fox"})()})
    assert e._rewinds()
    target, back, show = sent[0]
    assert target == "youtubetv:fox" and back.back_s(time.time()) > 10      # the game's own stream, rewound
    assert show["bumper"]["title"] == "REPLAY" and show["bumper"]["line"] == "Daniels 35-yd TD to McLaurin"
    assert show["replay"] == {"title": "REPLAY", "line": "Daniels 35-yd TD to McLaurin", "meta": "WSH @ PHI",
                              "sub": "go-ahead TD"}
    assert 30 <= show["replay_s"] <= 36
    # Manual replays from the phone too.
    sent.clear()
    e._act_manual("g1", replay=m)
    assert sent[0][0] == "youtubetv:fox" and sent[0][2]["replay"]["line"].startswith("Daniels")


def test_engine_graphics_can_be_turned_off_one_by_one(tmp_path):
    e, _ = _engine(tmp_path, FakeAgentStick(), bumper=False, replay_bug=False)
    m = Missed("g1", "p1", "Daniels TD", "td", time.time() - 60, 90)
    assert e._show("g1", "replay", m) is None


def test_engine_gives_a_samsung_no_graphics(tmp_path):
    st = FakeAgentStick()
    st.kind, st.graphics = "samsung", set()
    e, _ = _engine(tmp_path, st)
    assert e._show("g1", "better") is None


def test_score_strip_only_when_asked_and_cleared_when_turned_off(tmp_path):
    async def go():
        st = FakeAgentStick()
        e, g = _engine(tmp_path, st, scorebug=True)
        e.decider.current = "g1"
        e._scorebug()
        e._scorebug()                         # unchanged: not sent again
        await asyncio.sleep(0)
        assert st.kinds() == ["scorebug"]
        assert st.log[0][3] == {"score": "WSH 24 · PHI 27", "meta": "Q4 2:11", "sub": "", "away": "WSH",
                                "home": "PHI", "away_score": 24, "home_score": 27, "poss": "WSH"}
        g.home.score = 34
        e._scorebug()
        await asyncio.sleep(0)
        assert st.log[-1][3]["score"] == "WSH 24 · PHI 34"
        e.cfg.update({"agent": {"scorebug": False}})
        e._scorebug()
        await asyncio.sleep(0)
        assert st.log[-1][1] == "clear" and st.log[-1][3] == {"what": "scorebug"}
    run(go())
