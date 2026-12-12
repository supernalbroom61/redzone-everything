"""Sharing the TV with Auto: back off when you use it, remote shortcuts, and the heads-up before a switch."""
import asyncio
import time

from redzone.config import Config
from redzone.engine import Engine
from redzone.store import Store
from redzone.tvwatch import TvWatch


class FakeAgent:
    """The RedZone app on the stick, as the brain sees it."""
    kind = "agent"
    host = "tv:8779"
    name = "Living room"
    model = "AFTKM"
    os = "Fire OS 8"
    perms: dict = {}
    last_ok = 0.0
    state = "connected"
    controllable = True

    def __init__(self):
        self.packages = {"youtubetv": "com.amazon.firetv.youtube.tv"}
        self.fg = "com.amazon.firetv.youtube.tv/.Main"
        self.title = "ESPN"
        self.events: list[dict] = []
        self.banners: list[tuple[str, bool]] = []
        self.icons: list[str] = []
        self.clock = 1_000

    async def remote_events(self, since_ms=0):
        out = [e for e in self.events if e["t"] > since_ms]
        return self.clock, out

    def press(self, key, long=False, captured=False):
        self.clock += 10
        self.events.append({"t": self.clock, "key": key, "long": long, "captured": captured})

    async def foreground(self):
        return self.fg

    async def playback(self, package=None):
        return {"state": "playing", "pkg": package, "position": 1, "title": self.title}

    async def overlay(self, text, seconds=8.0, capture_back=False, **graphic):
        self.banners.append((text, capture_back))
        self.icons.append(graphic.get("icon", ""))
        return True


def _engine(tmp_path, **remote):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"mode": {"dry_run": False}, "remote": remote} if remote else {"mode": {"dry_run": False}})
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    st = FakeAgent()
    e.control.sticks = [st]
    e.control.on_app = "youtubetv"
    e.tv._next_look = 0
    return e, st


async def _steps(e, n=1):
    for _ in range(n):
        e.tv._next_look = 0
        await e.tv.step()
        await asyncio.sleep(0)


def test_opening_another_app_pauses_auto(tmp_path):
    async def go():
        e, st = _engine(tmp_path)
        await _steps(e)
        assert not e.decider.user.paused
        st.fg = "com.netflix.ninja/.MainActivity"
        await _steps(e)
        assert e.decider.user.paused
        snap = e.snapshot()["mode"]["backed_off"]
        assert snap["why"] == "you opened Netflix"
        assert any("Auto paused: you opened Netflix" in b for b, _ in st.banners)
        e.action("resume")
        assert not e.decider.user.paused and e.snapshot()["mode"]["backed_off"] is None
    asyncio.run(go())


def test_home_screen_and_screensaver(tmp_path):
    async def go():
        e, st = _engine(tmp_path)
        st.fg = "com.amazon.bueller.photos/.Saver"   # the screensaver isn't you
        await _steps(e)
        assert not e.decider.user.paused
        st.fg = "com.amazon.tv.launcher/.ui.HomeActivity"
        await _steps(e)
        assert e.tv.backed_off["why"] == "you went to the home screen"
    asyncio.run(go())


def test_changing_the_channel_vs_the_next_show(tmp_path):
    async def go():
        e, st = _engine(tmp_path)
        await _steps(e, 2)                      # first steps: learn the title, skip old presses
        st.title = "SportsCenter"               # the next show on the same channel: nothing pressed
        await _steps(e)
        assert not e.decider.user.paused
        st.press("DPAD_UP"); st.press("DPAD_CENTER")
        st.title = "Bravo"                      # you went to the guide and picked a channel
        await _steps(e)
        assert e.tv.backed_off["why"] == "you changed the channel"
    asyncio.run(go())


def test_lots_of_presses_mean_youre_using_it(tmp_path):
    async def go():
        e, st = _engine(tmp_path, back_off_keys=3)
        await _steps(e)
        for k in ("DPAD_DOWN", "DPAD_DOWN", "DPAD_RIGHT"):
            st.press(k)
        await _steps(e)
        assert e.tv.backed_off["why"] == "you're using the remote"
    asyncio.run(go())


def test_presses_right_after_our_own_tune_dont_count(tmp_path):
    async def go():
        e, st = _engine(tmp_path, back_off_keys=2)
        await _steps(e)
        e.control.busy_until = time.time() + 5
        st.press("DPAD_DOWN"); st.press("DPAD_DOWN"); st.press("DPAD_DOWN")
        st.fg = "com.amazon.firetv.youtube/.Main"   # mid-tune focus wandering
        await _steps(e)
        assert not e.decider.user.paused
    asyncio.run(go())


def test_back_off_can_be_turned_off(tmp_path):
    async def go():
        e, st = _engine(tmp_path, back_off=False)
        st.fg = "com.netflix.ninja/.MainActivity"
        await _steps(e)
        assert not e.decider.user.paused
    asyncio.run(go())


def test_hold_play_pause_and_fast_forward(tmp_path):
    async def go():
        e, st = _engine(tmp_path)
        await _steps(e)
        st.press("PLAY_PAUSE", long=True)
        await _steps(e)
        assert e.decider.user.paused and e.tv.backed_off is None
        st.press("PLAY_PAUSE", long=True)
        await _steps(e)
        assert not e.decider.user.paused
        assert [b for b, _ in st.banners][-1] == "Auto is back on"
        e.decider.current = "g1"
        st.press("FAST_FORWARD", long=True)
        await _steps(e)
        assert "g1" in e.decider.user.muted
        assert st.banners[-1][0].startswith("Skipping")
    asyncio.run(go())


def test_auto_resume_after_you_are_back_on_a_game(tmp_path):
    async def go():
        e, st = _engine(tmp_path, resume_after_min=1)
        st.fg = "com.netflix.ninja/.MainActivity"
        await _steps(e)
        assert e.decider.user.paused
        st.fg = "com.amazon.firetv.youtube.tv/.Main"
        await _steps(e)
        e.tv._on_game_since -= 61
        await _steps(e)
        assert not e.decider.user.paused
    asyncio.run(go())


def test_heads_up_then_switch_or_stay(tmp_path):
    async def go():
        e, st = _engine(tmp_path, heads_up_s=3)
        await _steps(e)
        fired = []
        e.decider.current = "b"
        e.decider.stack.append("a")
        assert e.tv.hold("b", "a", lambda: fired.append("b"))
        await asyncio.sleep(0)
        assert st.banners[-1][1] is True and "press Back to stay" in st.banners[-1][0]
        assert e.snapshot()["mode"]["pending_switch"]["game_id"] == "b"
        await _steps(e)
        assert fired == []                       # still counting down
        st.press("BACK", captured=True)          # Back on the remote
        await _steps(e)
        assert fired == [] and e.decider.current == "a" and e.tv.pending is None
        assert e.decider.user.manual_until > time.time()
        await asyncio.sleep(0)
        assert st.banners[-1][0].startswith("Staying on") and st.icons[-1] == "remote"   # a drawn remote, no emoji
        # and when nobody presses Back, the switch goes ahead
        assert e.tv.hold("c", "a", lambda: fired.append("c"))
        e.tv.pending["at"] = time.time() - 1
        await _steps(e)
        assert fired == ["c"]
        # the phone's Stay button
        e.decider.current = "d"
        e.tv.hold("d", "a", lambda: fired.append("d"))
        ok, msg = e.action("stay")
        assert ok and e.decider.current == "a" and fired == ["c"]
    asyncio.run(go())


def test_staying_put_calls_off_the_replay_it_announced(tmp_path):
    from redzone.decider.decider import Missed

    async def go():
        e, st = _engine(tmp_path, heads_up_s=3)
        m = Missed("b", "p1", "TD", "td", time.time() - 60, 90, replayed=True)
        e.decider.current, e.decider.replaying, e.decider.replay_until = "b", m, time.time() + 40
        assert e.tv.hold("b", "a", lambda: None)
        ok, _ = e.action("stay")
        assert ok and e.decider.current == "a" and e.decider.replaying is None
    asyncio.run(go())


def test_no_heads_up_without_the_agent_or_in_dry_run(tmp_path):
    async def go():
        e, st = _engine(tmp_path)
        st.kind = "adb"
        assert e.tv.heads_up_s() == 0 and not e.tv.hold("b", "a", lambda: None)
        st.kind = "agent"
        e.cfg.update({"mode": {"dry_run": True}})
        assert e.tv.stick is None and not e.tv.hold("b", "a", lambda: None)
    asyncio.run(go())


def test_older_agent_apps_without_remote_events(tmp_path):
    async def go():
        e, st = _engine(tmp_path)

        async def old(since_ms=0):
            return since_ms, []
        st.remote_events = old
        await _steps(e, 2)
        assert not e.decider.user.paused
    asyncio.run(go())


def test_tvwatch_names_apps():
    from redzone.tvwatch import app_name
    assert app_name("com.netflix.ninja") == "Netflix"
    assert app_name("com.example.coolapp") == "Coolapp"
    assert isinstance(TvWatch, type)


def test_the_countdown_starts_only_once_it_can_end_on_a_safe_moment(tmp_path):
    """A play we know of will be on screen when a countdown started now would end: wait (no card, the old game
    just plays on), then count down so 0 is the cut."""
    async def go():
        e, st = _engine(tmp_path)
        now = time.time()
        clear_at = now + 8                                   # the known play is over on screen at +8 s
        fired = []
        assert e.tv.hold("b", "a", lambda: fired.append(time.time()), safe=lambda: True,
                         safe_at=lambda t: t >= clear_at)
        assert e.tv.pending["at"] is None and st.banners == []           # no countdown yet
        assert e.tv.pending_view()["after_play"] and e.tv.tv_game() == "a"
        e.tv.due(now + 2)                                    # +2: a countdown would end at +7, still mid-play
        assert e.tv.pending["at"] is None
        e.tv.due(now + 3.5)                                  # +3.5: it would end at +8.5, after the play
        await asyncio.sleep(0)
        assert e.tv.pending["at"] == now + 3.5 + 5 and "Switching to" in st.banners[-1][0]
        assert e.tv.due(now + 8.5) and fired
    asyncio.run(go())


def test_a_play_on_screen_when_the_countdown_ends_holds_the_card_after_this_play(tmp_path):
    async def go():
        e, st = _engine(tmp_path)
        safe = {"now": True}
        fired = []
        e.tv.hold("b", "a", lambda: fired.append(1), safe=lambda: safe["now"], safe_at=lambda t: True)
        at = e.tv.pending["at"]
        safe["now"] = False                                  # a play we didn't know of is on screen at 0
        assert not e.tv.due(at)
        await asyncio.sleep(0)
        assert "after this play" in st.banners[-1][0] and st.banners[-1][1]   # Back still works
        assert not e.tv.due(at + 3) and not fired
        safe["now"] = True
        assert e.tv.due(at + 4) and fired == [1]
    asyncio.run(go())


def test_no_safe_moment_calls_the_switch_off(tmp_path):
    async def go():
        e, st = _engine(tmp_path)
        off, fired = [], []
        e.tv.hold("b", "a", lambda: fired.append(1), safe=lambda: False, safe_at=lambda t: False,
                  call_off=lambda: off.append(1), max_wait_s=10)
        now = time.time()
        e.tv.due(now + 5)
        assert e.tv.pending is not None and not off
        e.tv.due(now + 10.5)
        assert e.tv.pending is None and off == [1] and not fired
        assert e.tv.stay()[0] is False                       # nothing left to call off
    asyncio.run(go())
