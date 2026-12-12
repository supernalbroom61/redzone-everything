"""Replays on the game's own live stream: land on the snap, show REPLAY exactly while it runs, then back to live."""
import asyncio
import json
import time

import httpx
import pytest

from redzone import control as ctl
from redzone.channels import ChannelMap
from redzone.config import Config
from redzone.control import Cue
from redzone.decider.decider import Candidate, Decision, Missed, State
from redzone.decider.screen import DelayBook
from redzone.engine import Engine
from redzone.store import Store
from redzone.tuners.adb import RunResult, Stick
from redzone.tuners.agent import AgentStick
from redzone.tuners.samsung import SamsungStick
from redzone.tuners.tuners import TuneResult
from tests.conftest import nfl
from tests.test_decider import calibrate, cands, dec, start_on  # noqa: F401  (dec is a fixture)
from tests.test_production import REPLAY_SHOW, SHOW, FakeAgentStick, FakeTuner

YTTV = "com.amazon.firetv.youtube.tv"


def run(coro):
    return asyncio.run(coro)


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def live(cfg, tmp_path, monkeypatch):
    cfg.update({"mode": {"dry_run": False}})
    ch = ChannelMap(tmp_path / "ch.json")
    ch.codes.update({"espn": "AAAAAAAAAAA", "fox": "BBBBBBBBBBB"})
    c = ctl.Controller(cfg, ch)
    st = FakeAgentStick()
    c.sticks = [st]
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", FakeTuner())
    return c, st


# ---------------------------------------------------------------- landing on the snap

def test_the_rewind_is_worked_out_when_the_stream_is_up_not_when_the_switch_was_decided(live, monkeypatch):
    c, st = live
    clock = Clock()
    monkeypatch.setattr(ctl.time, "time", clock)

    class SlowTuner(FakeTuner):
        async def tune(self, stick, ref, target):
            clock.t += 15          # a 15 s switch: live has moved on 15 s by the time we rewind
            return await super().tune(stick, ref, target)
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", SlowTuner())
    cue = Cue(start=clock.t - 60 - 14, delay=40, length=20)     # the play began 74 s ago (real time)
    assert cue.back_s(clock.t) == 34
    out = run(c.execute("youtubetv:espn", replay_back_s=cue, show=REPLAY_SHOW))
    assert out.ok and ("seek_back", 49) in st.log               # 34 + the 15 s the switch took
    assert out.replay_s == 20                                   # an exact seek plays the cue's length


def test_rewind_presses_that_overshoot_make_the_replay_longer_and_the_bug_matches(live):
    c, st = live
    st.exact = False                   # rewind presses of 10 s: 34 s back takes 4 presses = 40 s
    now = time.time()
    out = run(c.execute("youtubetv:espn", replay_back_s=Cue(now - 74, 40, 20), show=REPLAY_SHOW))
    assert 25.5 <= out.replay_s <= 26.5                         # 20 s + the 6 s it went past
    _, kind, secs, _ = st.log[-1]
    assert kind == "replay" and secs == pytest.approx(out.replay_s + 3)   # REPLAY up exactly while it runs


def test_a_plain_number_of_seconds_still_works_with_the_engines_guess_for_the_bug(live):
    c, st = live
    out = run(c.execute("youtubetv:espn", replay_back_s=95, show=REPLAY_SHOW))
    assert out.ok and out.replay_s is None and st.log[-1][2] == 42.0


# ---------------------------------------------------------------- back to live

def test_staying_on_the_game_after_a_replay_jumps_to_the_live_edge_without_re_tuning(live):
    c, st = live
    run(c.execute("youtubetv:espn", replay_back_s=Cue(time.time() - 74, 40, 20), show=REPLAY_SHOW))
    assert c.replay_on == ("youtubetv:espn", None) and c.on_target is None
    st.log.clear()
    out = run(c.execute("youtubetv:espn", show=SHOW))
    assert out.ok and "live edge" in out.detail
    assert st.kinds() == ["seek_live", "live"]                  # no tune; "live" takes the REPLAY bug down
    assert st.log[0] == ("seek_live", YTTV)
    assert c.on_target == "youtubetv:espn" and c.replay_on is None
    st.log.clear()
    assert run(c.execute("youtubetv:espn", show=SHOW)).detail == "already on it"


def test_a_stick_that_cant_jump_to_live_re_opens_the_channel(live):
    c, st = live
    st.exact = False                   # adb, an older app, a Samsung: no seek to live
    run(c.execute("youtubetv:espn", replay_back_s=Cue(time.time() - 74, 40, 20), show=REPLAY_SHOW))
    st.log.clear()
    out = run(c.execute("youtubetv:espn", show=SHOW))
    assert out.ok and st.kinds() == ["seek_live", "bumper", "tune", "live"]
    assert c.replay_on is None


def test_going_to_another_game_after_a_replay_never_seeks(live):
    c, st = live
    run(c.execute("youtubetv:espn", replay_back_s=Cue(time.time() - 74, 40, 20), show=REPLAY_SHOW))
    st.log.clear()
    run(c.execute("youtubetv:fox", show=SHOW))
    assert st.kinds() == ["bumper", "tune", "live"] and c.replay_on is None


def test_two_sticks_rewind_only_once_the_replay_is_on_screen(cfg, tmp_path, monkeypatch):
    cfg.update({"mode": {"dry_run": False}})
    ch = ChannelMap(tmp_path / "ch.json")
    ch.codes.update({"espn": "AAAAAAAAAAA"})
    c = ctl.Controller(cfg, ch)
    a, b = FakeAgentStick("a:8779"), FakeAgentStick("b:8779")
    c.sticks = [a, b]
    c.hdmi = {"a:8779": "HDMI1", "b:8779": "HDMI2"}
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", FakeTuner())
    # The hidden stick already has the game loaded: the replay reuses it, rewinding after the flip.
    c.hidden_target, c.hidden_ready = "youtubetv:espn", True
    out = run(c.execute("youtubetv:espn", replay_back_s=Cue(time.time() - 74, 40, 20), may_cut=lambda: True,
                        show=REPLAY_SHOW))
    assert out.ok and c.main is b and out.replay_s == 20
    assert b.kinds() == ["bumper", "cec", "seek_back", "replay"]
    assert c.replay_on == ("youtubetv:espn", None)


# ---------------------------------------------------------------- the stick's side (agent, adb, Samsung)

class SeekAgent:
    def __init__(self, seek_reply=None, live_status=200):
        self.calls = []
        self.seek_reply = seek_reply if seek_reply is not None else {"ok": True, "exact": True, "moved_s": 34.0}
        self.live_status = live_status

    def __call__(self, req):
        self.calls.append((req.url.path, json.loads(req.content or b"{}")))
        if req.url.path == "/seek_back":
            return httpx.Response(200, json={**self.seek_reply, "out": ""})
        if req.url.path == "/seek_live":
            if self.live_status != 200:
                return httpx.Response(self.live_status, json={"ok": False, "out": "no such endpoint"})
            return httpx.Response(200, json={"ok": True, "out": ""})
        return httpx.Response(200, json={"ok": True, "out": ""})


def _agent(agent):
    st = AgentStick("192.168.1.50", token="T")
    st._client = httpx.AsyncClient(transport=httpx.MockTransport(agent), headers={"X-RZ-Token": "T"})
    return st


def test_agent_seeks_the_streaming_apps_own_player_and_says_how_far_it_went():
    agent = SeekAgent()
    st = _agent(agent)
    assert run(st.seek_back(34, "KEYCODE_MEDIA_REWIND", 10, package=YTTV))
    assert agent.calls[-1] == ("/seek_back", {"seconds": 34, "key": "KEYCODE_MEDIA_REWIND", "step_s": 10,
                                              "package": YTTV})
    assert st.last_seek == {"exact": True, "moved_s": 34.0}
    assert run(st.seek_to_live(YTTV)) and agent.calls[-1] == ("/seek_live", {"package": YTTV})


def test_an_older_agent_app_still_rewinds_and_falls_back_to_re_tuning():
    agent = SeekAgent(seek_reply={"ok": True}, live_status=404)
    st = _agent(agent)
    assert run(st.seek_back(34, "KEYCODE_MEDIA_REWIND", 10))
    assert st.last_seek == {"exact": False, "moved_s": None}     # how far isn't known
    assert run(st.seek_to_live(YTTV)) is False


def test_adb_rewinds_with_whole_presses_and_never_seeks_to_live(monkeypatch):
    st = Stick("1.2.3.4:5555")
    sent = []

    async def shell(cmd, timeout=8.0):
        sent.append(cmd)
        return RunResult(True, "", 0.0)
    monkeypatch.setattr(st, "shell", shell)
    assert run(st.seek_back(34, "KEYCODE_MEDIA_REWIND", 10, package=YTTV))
    assert sent[0].count("KEYCODE_MEDIA_REWIND") == 4 and sent[-1] == "input keyevent KEYCODE_MEDIA_PLAY"
    assert st.last_seek == {"exact": False, "moved_s": 40}
    assert run(st.seek_to_live(YTTV)) is False


def test_samsung_reports_its_presses_and_re_opens_for_live(tmp_path, monkeypatch):
    tv = SamsungStick("10.0.0.2", token_file=tmp_path / "tok", can_rewind=True, rewind_step_s=10, rewind_play=False)
    keys = []

    async def key(*codes):
        keys.extend(codes)
    monkeypatch.setattr(tv, "key", key)
    assert run(tv.seek_back(25, "KEYCODE_MEDIA_REWIND", 10, package="x"))
    assert keys == ["KEY_REWIND"] * 3 and tv.last_seek == {"exact": False, "moved_s": 30}
    assert run(tv.seek_to_live()) is False


# ---------------------------------------------------------------- the engine's side

def _engine(tmp_path, stick=None, store=None, **cfg_extra):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"mode": {"dry_run": False}, "remote": {"heads_up_s": 0}, **cfg_extra})
    e = Engine(cfg, store or Store(tmp_path / "rz.db"))
    e.control.sticks = [stick or FakeAgentStick()]
    e.merger.games["g1"] = nfl("g1", home="PHI", away="WSH", hs=27, as_=24, q=4, clock=131)
    e.merger.games["g2"] = nfl("g2", home="DAL", away="NYG", hs=7, as_=3, q=2, clock=400)
    return e


def test_the_cue_starts_before_the_snap_by_the_lead_and_the_delay_doubt(tmp_path):
    e = _engine(tmp_path)
    for v in (41, 42, 43):
        e.delays.calibrate("youtubetv:fox", v)               # sure of this channel: sigma 2
    t = time.time() - 60
    m = Missed("g1", "p1", "TD", "td", t, 90)
    cue = e._replay_cue(m, "youtubetv:fox")
    assert cue.delay == 42
    assert cue.start == pytest.approx(t - 10 - 4 - 2)        # NFL play 10 s, lead 4 s, doubt 2 s
    assert cue.length == pytest.approx(4 + 2 + 10 + 3)
    unsure = e._replay_cue(m, "youtubetv:unmeasured")       # default doubt 15 s: at most 5 s more lead
    assert unsure.start == pytest.approx(t - 10 - 4 - 5)


def test_plays_close_together_in_one_game_share_one_replay(tmp_path):
    e = _engine(tmp_path)
    t = time.time() - 120
    first = Missed("g1", "p1", "Sack-fumble", "turnover", t, 80)
    recovery_td = Missed("g1", "p2", "Fumble return TD", "td", t + 8, 95)
    much_later = Missed("g1", "p3", "FG", "fg", t + 90, 40)
    elsewhere = Missed("g2", "p4", "TD", "td", t + 5, 70)
    e.decider.queue = [first, much_later, elsewhere]          # the decider took the TD off when it picked it
    e.decider.replaying = recovery_td
    cue = e._replay_cue(recovery_td, "youtubetv:fox")
    assert first.replayed and first not in e.decider.queue    # shown in the same rewind: never replayed again
    assert e.decider.queue == [much_later, elsewhere]
    lead = 4 + 5
    assert cue.start == pytest.approx(t - 10 - lead)          # from the first play's snap
    assert cue.length == pytest.approx(8 + lead + 10 + 3)     # through the second play
    assert not much_later.replayed and not elsewhere.replayed


def test_a_replay_is_never_longer_than_max_s(tmp_path):
    e = _engine(tmp_path, replay={"max_s": 20})
    t = time.time() - 120
    a, b = Missed("g1", "p1", "INT", "turnover", t, 80), Missed("g1", "p2", "TD", "td", t + 8, 90)
    e.decider.queue = [b]
    cue = e._replay_cue(a, "youtubetv:fox")
    assert cue.length <= 20 and not b.replayed                # doesn't fit: replayed on its own later


def test_the_replay_ends_when_the_stick_says_the_play_has_run(tmp_path):
    e = _engine(tmp_path)
    m = Missed("g1", "p1", "TD", "td", time.time() - 60, 90)
    e.decider.replaying, e.decider.replay_until = m, time.time() + 99
    e._replay_landed(m, ctl.Outcome(True, "youtubetv:fox", 3, "", False, 5000.0, replay_s=21.0))
    assert e.decider.replay_until == 5021.0
    e._replay_landed(m, ctl.Outcome(True, "youtubetv:fox", 0, "dry run", True, 6000.0))
    assert e.decider.replay_until == 5021.0                   # dry run: nothing really played
    e._replay_landed(m, ctl.Outcome(False, "youtubetv:fox", 9, "video never started", False))
    assert e.decider.replay_until <= time.time()               # never started: move on now
    other = Missed("g2", "p2", "TD", "td", time.time() - 60, 90)
    e.decider.replay_until = 7000.0
    e._replay_landed(other, ctl.Outcome(True, "x", 1, "", False, 1.0, replay_s=5.0))
    assert e.decider.replay_until == 7000.0                   # an old replay's answer never moves the current one


def test_engine_replays_send_a_cue_and_end_on_the_landing(tmp_path):
    e = _engine(tmp_path)
    sent = []
    e.control.submit = lambda target, back=None, done=None, **kw: sent.append((target, back, done))
    m = Missed("g1", "p1", "TD", "td", time.time() - 60, 90)
    e.decider.replaying, e.decider.replay_until = m, time.time() + 30
    d = Decision(time.time(), "replay", "g1", "TD", State.REPLAY, kind="replay", replay=m)
    e._act(d, "g0", {"g1": Candidate(None, "youtubetv:fox")})
    target, cue, done = sent[0]
    assert target == "youtubetv:fox" and isinstance(cue, Cue)
    done(ctl.Outcome(True, target, 3, "", False, 8000.0, replay_s=19.0))
    assert e.decider.replay_until == 8019.0


# ---------------------------------------------------------------- each channel's delay, kept

def test_measured_delays_come_back_after_a_restart(tmp_path):
    store = Store(tmp_path / "rz.db")
    store.calibration("youtubetv:espn", 38.0, 38.0, 6.0)
    store.calibration("youtubetv:espn", 40.0, 39.0, 2.0)
    store.calibration("youtubetv:espn", 39.0, 39.0, 2.0)
    store.calibration("youtubetv:fox", 51.0, 51.0, 6.0)
    store.calibration("unknown", 20.0, 20.0, 6.0)
    e = _engine(tmp_path, store=store)
    assert e.delays.get("youtubetv:espn").mu == 39.0 and e.delays.get("youtubetv:espn").sigma == 2.0
    assert e.delays.get("youtubetv:fox").mu == 51.0
    assert e.delays.get("youtubetv:espn").calibrated_at is not None
    assert e.delays.get("youtubetv:abc").mu == 45.0           # never measured: the app's default


def test_old_or_turned_off_delay_memory_is_ignored(tmp_path):
    store = Store(tmp_path / "rz.db")
    store.calibration("youtubetv:espn", 30.0, 30.0, 6.0)
    assert _engine(tmp_path, store=store, delay={"remember_days": 0}).delays.get("youtubetv:espn").mu == 45.0
    book = DelayBook({"youtubetv": 45.0}, 15.0)
    book.restore([(1.0, "youtubetv:espn", 500.0), (2.0, "youtubetv:espn", 33.0)])   # nonsense is skipped
    assert book.get("youtubetv:espn").mu == 33.0 and book.get("youtubetv:espn").calibrated_at == 2.0


# ---------------------------------------------------------------- never a play you saw live

def test_a_play_you_saw_live_is_never_replayed_unless_you_turn_instant_replays_on(dec, clock, cfg):  # noqa: F811
    for g in "ab":
        calibrate(dec, f"youtubetv:{g}")
    start_on(dec, clock, "a", {"b": 20})
    seen = Missed("a", "td1", "TD", "td", clock.t - 60, 90, seen_live=True)
    dec.done_replays.append(seen)
    cs = cands(a=10, b=10)
    assert dec._best_replay(cs, clock.t, None, allow_seen=True) is None
    cfg.update({"replay": {"instant": True}})
    assert dec._best_replay(cs, clock.t, None, allow_seen=True) is seen
