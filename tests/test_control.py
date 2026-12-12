"""The TV machine with fake sticks: single stick, two-stick hot standby, safe flips, fallbacks."""
import asyncio

import pytest

from redzone import control as ctl
from redzone.channels import ChannelMap
from redzone.tuners.adb import RunResult, Stick
from redzone.tuners.tuners import TuneResult


class FakeStick(Stick):
    def __init__(self, host, cec_ok=True):
        super().__init__(host, name=host, os="Fire OS 8")
        self.state = "connected"
        self.packages = {"youtubetv": "yttv.pkg", "prime": "prime.pkg"}
        self.log = []
        self.cec_ok = cec_ok

    async def shell(self, cmd, timeout=8.0):
        self.log.append(cmd)
        if "onetouchplay" in cmd:
            return RunResult(self.cec_ok, "" if self.cec_ok else "Error: unknown command", 0.01)
        return RunResult(True, "", 0.01)

    async def key(self, *codes):
        self.log.extend(codes)


class FakeTuner:
    def __init__(self, ok=True):
        self.ok, self.calls = ok, []

    async def tune(self, stick, ref, target):
        self.calls.append((stick.host, target))
        return TuneResult(self.ok, target, 0.01, ["playing"], "" if self.ok else "video never started")


@pytest.fixture
def two(cfg, tmp_path, monkeypatch):
    cfg.update({"mode": {"dry_run": False}})
    ch = ChannelMap(tmp_path / "ch.json", builtin=None)    # only the codes set here
    ch.codes.update({"espn": "AAAAAAAAAAA", "fox": "BBBBBBBBBBB"})
    c = ctl.Controller(cfg, ch)
    c.sticks = [FakeStick("a:5555"), FakeStick("b:5555")]
    c.hdmi = {"a:5555": "HDMI1", "b:5555": "HDMI2"}
    tuner = FakeTuner()
    monkeypatch.setitem(ctl.TUNERS, "youtubetv", tuner)
    return c, tuner


def run(coro):
    return asyncio.run(coro)


def test_dry_run_never_touches_sticks(cfg, tmp_path):
    c = ctl.Controller(cfg, ChannelMap(tmp_path / "ch.json"))
    c.sticks = [FakeStick("a:5555")]
    out = run(c.execute("youtubetv:espn"))
    assert out.ok and out.dry_run and c.sticks[0].log == []


def test_two_stick_tunes_hidden_then_flips(two):
    c, tuner = two
    assert c.two_stick and c.main.host == "a:5555" and c.hidden.host == "b:5555"
    out = run(c.execute("youtubetv:espn", may_cut=lambda: True))
    assert out.ok and "flipped to HDMI2" in out.detail
    assert tuner.calls == [("b:5555", "youtubetv:espn")]      # the hidden stick did the work
    assert c.main.host == "b:5555"                              # roles swapped
    assert any("onetouchplay" in x for x in c.sticks[1].log)


def test_preloaded_standby_flips_instantly(two):
    c, tuner = two
    c.hidden_target, c.hidden_ready = "youtubetv:fox", True
    out = run(c.execute("youtubetv:fox", may_cut=lambda: True))
    assert out.ok and tuner.calls == []                         # no tuning needed


def test_flip_waits_for_safe_moment(two, monkeypatch):
    c, _ = two
    monkeypatch.setattr(ctl, "MAX_SAFE_WAIT_S", 1.0)
    calls = {"n": 0}

    def may_cut():
        calls["n"] += 1
        return calls["n"] > 2   # unsafe twice, then safe
    out = run(c.execute("youtubetv:espn", may_cut=may_cut))
    assert out.ok and calls["n"] >= 3


def test_never_flips_mid_play(two, monkeypatch):
    c, _ = two
    monkeypatch.setattr(ctl, "MAX_SAFE_WAIT_S", 1.0)
    out = run(c.execute("youtubetv:espn", may_cut=lambda: False))
    assert not out.ok and "no safe moment" in out.detail
    assert c.main.host == "a:5555"                              # still on the original stick


def test_failed_flip_falls_back_to_single_stick(two, monkeypatch):
    c, tuner = two
    for s in c.sticks:
        s.cec_ok = False

    async def no_tv(hdmi):
        return False
    monkeypatch.setattr(c.tv, "set_input", no_tv)
    out = run(c.execute("youtubetv:espn", may_cut=lambda: True))
    assert out.ok                                               # single-stick tune still happened
    assert not c.two_stick and "Two-stick mode off" in c.note
    assert tuner.calls[-1] == ("a:5555", "youtubetv:espn")


def test_unknown_channel_is_a_clear_error(two):
    c, _ = two
    out = run(c.execute("youtubetv:nbatv", may_cut=lambda: True))
    assert not out.ok and "not set up" in out.detail


def _one(two):
    c, tuner = two
    c.sticks = c.sticks[:1]
    c.hdmi = {}
    return c, tuner


def test_one_stick_never_cuts_anyway_mid_play(two, monkeypatch):
    """No safe moment within the wait: the cut is called off (the game kept), not forced through mid-play."""
    c, tuner = _one(two)
    monkeypatch.setattr(ctl, "MAX_SAFE_WAIT_S", 1.0)
    covered = []
    c._on_cover = covered.append
    out = run(c.execute("youtubetv:espn", may_cut=lambda: False, wait_safe=True))
    assert not out.ok and out.detail == ctl.NO_SAFE_MOMENT
    assert tuner.calls == [] and covered == []                 # nothing touched the TV


def test_the_wait_limit_is_per_cut(two):
    """An urgent cut waits only a moment (max_wait_s), a score cut not at all (no may_cut)."""
    c, tuner = _one(two)
    out = run(c.execute("youtubetv:espn", may_cut=lambda: False, wait_safe=True, max_wait_s=0))
    assert not out.ok and tuner.calls == []
    out = run(c.execute("youtubetv:espn"))
    assert out.ok and tuner.calls == [("a:5555", "youtubetv:espn")]


def test_the_cover_time_is_reported(two):
    """The engine tells the decider the old game was on screen until the cover really went up."""
    c, _ = _one(two)
    seen = []

    async def go():
        c.submit("youtubetv:espn", on_done=seen.append, on_cover=seen.append)
        await c._task
    run(go())
    t, out = seen
    assert isinstance(t, float) and out.ok and out.cut_at == t


def test_a_newer_command_with_a_cover_keeps_the_old_cover_up(two):
    """A tune called off mid-way by one that brings its own cover (a late Stay going back): the old cover isn't
    taken down first, so the half-tuned picture is never seen, and the stick is re-tuned (not "already on it")."""
    c, _ = _one(two)
    sent = []

    async def go():
        c.on_target, c.on_game = "youtubetv:espn", None
        gate = asyncio.Event()

        class Slow(FakeTuner):
            async def tune(self, stick, ref, target):
                self.calls.append((stick.host, target))
                if target == "youtubetv:fox":
                    await gate.wait()
                return TuneResult(True, target, 0.01, ["playing"], "")
        slow = Slow()
        ctl.TUNERS["youtubetv"] = slow

        async def graphic(st, kind, seconds=0.0, **f):
            sent.append((kind, f.get("what")))
            return True
        c._graphic = graphic
        c._held = None
        show = {"bumper": {"title": "LIVE"}}
        c.submit("youtubetv:fox", show=show)
        await asyncio.sleep(0.01)
        c._cut_t0 = c._cut_t0 or 1.0                          # mid-tune
        c._held = c.main
        c.submit("youtubetv:espn", show=show)
        await asyncio.sleep(0.01)
        await c._task
        return slow
    slow = run(go())
    assert ("clear", "bumper") not in sent
    assert slow.calls == [("a:5555", "youtubetv:fox"), ("a:5555", "youtubetv:espn")]
