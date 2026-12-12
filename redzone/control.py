"""Turns decisions into TV actions. Dry-run by default.

Single stick: tune the stick, confirm video is playing.
Two sticks ("hot standby"): the hidden stick is ALWAYS the one that gets tuned. When it's
confirmed playing, we wait for a safe moment on the visible game (no play on screen) and only
then flip the TV input (1-2s). Result: no black screens, and the cut lands exactly when it's safe.
Between switches, the hidden stick pre-loads the most likely next game.

Guardrails:
- One command at a time; a newer command cancels an older one still running.
- Every tune is confirmed by the stick's own playback report; a failed tune is retried once,
  then reported (3 errors in 5 min = safe mode in the decider).
- Two-stick mode drops to single-stick automatically if an input flip fails.
- No stick reachable -> behaves like dry-run and says so on the phone.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from redzone.channels import ChannelMap
from redzone.tuners.adb import Stick, adb_available
from redzone.tuners.agent import AgentStick
from redzone.tuners.samsung import SamsungStick
from redzone.tuners.services import SERVICES
from redzone.tuners.tuners import TUNERS, NavTuner, TuneResult
from redzone.tv import SamsungTV

log = logging.getLogger(__name__)


def kind_supported(st) -> bool:
    """The stick draws TV graphics (a Pulse app new enough to list them; Samsung and adb never do)."""
    return bool(getattr(st, "graphics", None)) and hasattr(st, "graphic")
DEVICES = Path(__file__).resolve().parent.parent / "data" / "devices.json"
MAX_SAFE_WAIT_S = 25.0   # how long a flip may wait for a safe moment before giving up (and keeping the game)
NO_SAFE_MOMENT = "no safe moment to cut — kept the current game"


SETTLE_S = 8.0   # after a tune, apps are still opening and moving focus: that isn't you using the TV


@dataclass
class Outcome:
    ok: bool
    target: str | None
    took: float
    detail: str
    dry_run: bool
    confirmed_at: float | None = None
    switch_s: float | None = None   # bumper up -> new stream playing (what the viewer waited), when measured
    replay_s: float | None = None    # a replay: how long it plays from confirmed_at (None = not known)
    cut_at: float | None = None      # when the cover really went up (the old game was on screen until then)


@dataclass
class Cue:
    """A replay: which moment of the game to land on, and for how long.

    The rewind is worked out at the moment it happens, not when the switch was decided: the live edge keeps
    moving while the channel loads, so a fixed number of seconds would land a whole tune late (3 s on a stick,
    15 s or more on a Samsung) and miss the snap."""
    start: float      # the real-world time to land on: the play's start minus a few seconds' lead
    delay: float      # how far this channel's picture runs behind real life (the delay book)
    length: float     # seconds to play from there: the lead, the play itself and a beat after it

    def back_s(self, now: float) -> float:
        """How far behind the live edge (which shows real time now - delay) that moment is."""
        return max(0.0, (now - self.delay) - self.start)


class Controller:
    def __init__(self, cfg, channels: ChannelMap, devices_path: Path | None = None):
        self.cfg = cfg
        self.channels = channels
        self.devices_path = devices_path or DEVICES
        self.allowed: Callable[[], bool] = lambda: True   # cloud: is this subscriber's plan active?
        self.blocked_note = "Your Pulse subscription isn't active"
        self.sticks: list[Stick | AgentStick] = []
        self.hdmi: dict[str, str] = {}          # stick host -> "HDMI1"
        self.tune_s: dict[tuple[str, str], float] = {}   # (TV kind, app) -> seconds a switch really takes
        self.tv = SamsungTV()
        self.on_target: str | None = None
        self.active = 0                          # index of the stick on screen
        self.hidden_target: str | None = None    # what the hidden stick is playing
        # A Prime target with no link ("prime:prime") is the same for every such game: which game it was.
        self.on_game: str | None = None
        self.hidden_game: str | None = None
        self.hidden_ready = False
        self.two_stick_ok = True                 # flips to False if an input flip ever fails
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._preload_task: asyncio.Task | None = None
        self._last_preload = 0.0
        self.adb_ok = False
        self.last: Outcome | None = None
        self.on_app: str | None = None           # the app the TV is on after our last tune (youtubetv, prime, ...)
        self.busy_until = 0.0                    # tuning, or just finished: the stick's screen is ours to move
        self.note = ""
        self._held = None                        # the stick holding a bumper up while its stream loads
        self._cut_t0: float | None = None        # when the bumper went up for the switch in progress
        self._cut_wall: float | None = None      # ...the same moment on the wall clock, for the decider
        self._on_cover: Callable[[float], None] | None = None   # told the moment the cover goes up
        self._next_show: dict | None = None      # the graphics of the newest command (does it bring a cover?)
        self._cmd_n = 0                          # commands submitted so far (which one is the newest)
        self.switch_times: deque[float] = deque(maxlen=30)   # recent bumper-up -> playing times (seconds)
        self.replay_on: tuple[str, str | None] | None = None   # (target, game) the TV shows rewound right now
        self._replay_s: float | None = None      # the last rewind: how long that replay plays from when it landed

    # --- devices -----------------------------------------------------------------

    def load_devices(self) -> None:
        # TVs connected to the cloud relay aren't in devices.json: keep them.
        self.sticks, self.hdmi = [s for s in self.sticks if s.kind == "relay"], {}
        d = {}
        if self.devices_path.exists():
            try:
                d = json.loads(self.devices_path.read_text())
            except ValueError:
                d = {}
        for s in d.get("sticks", []):
            if s.get("kind") == "samsung":
                st = SamsungStick(s["host"], name=s.get("name", ""), model=s.get("model", ""),
                                  deeplink=s.get("deeplink") or {}, dial_origin=s.get("dial_origin", ""), dial_body=s.get("dial_body", ""),
                                  picker_ok_s=float(s.get("picker_ok_s", 9.0)),
                                  prime_ok_s=float(s.get("prime_ok_s", 11.0)),
                                  picker_extra_s=float(s.get("picker_extra_s", 3.0)),
                                  picker_ok_again_s=float(s.get("picker_ok_again_s", 0.0)),
                                  dial_restart=bool(s.get("dial_restart", True)),
                                  picker_youtube=bool(s.get("picker_youtube", False)),
                                  resume=bool(s.get("resume", False)),
                                  can_rewind=bool(s.get("can_rewind", False)),
                                  rewind_key=str(s.get("rewind_key", "KEY_REWIND")),
                                  rewind_step_s=float(s.get("rewind_step_s", 10.0)),
                                  rewind_play=bool(s.get("rewind_play", True)))
            elif s.get("kind") == "agent":
                st = AgentStick(s["host"], token=s.get("token", ""), name=s.get("name", ""),
                                model=s.get("model", ""), os=s.get("os", ""))
            else:
                st = Stick(s["host"], name=s.get("name", ""), model=s.get("model", ""), os=s.get("os", ""))
            st.packages = s.get("packages", {})
            self.sticks.append(st)
            if s.get("hdmi"):
                self.hdmi[st.host] = s["hdmi"]
        self.tv = SamsungTV.from_devices()
        # The TV picked last on the phone's cast button (a TV that's gone falls back to the first one).
        use = d.get("use")
        self.active = next((i for i, st in enumerate(self.sticks) if st.host == use), 0)
        # A Samsung that opens Prime with no link can go to any Prime game: don't wait for the game's link.
        # Neither does a Fire TV stick over adb: it finds the game on Prime's screen (tuners/prime_nav.py).
        self.channels.prime_bare = any((getattr(s, "kind", "") == "samsung"
                                        and str(s.deeplink.get("prime", "")).startswith("none"))
                                       or getattr(s, "kind", "") == "adb" for s in self.sticks)
        # The same goes for the other streaming apps on a stick that can read its screen (over adb, or the
        # Pulse TV app with ADB debugging on): Peacock, Paramount+, ESPN, NFL+, HBO Max, Fox One, Netflix...
        self.channels.nav_apps = {role for s in self.sticks if getattr(s, "kind", "") in ("adb", "agent")
                                  for role in (s.packages or {}) if role in SERVICES and role != "prime"}

    async def start(self) -> None:
        self.adb_ok = await adb_available()
        self.load_devices()
        await self.keepalive()

    async def keepalive(self) -> None:
        """Reconnect any stick that dropped (reboots, Wi-Fi blips). Called every ~10s."""
        for s in self.sticks:
            if s.kind == "adb" and not self.adb_ok:
                continue
            if s.state != "connected" or time.time() - s.last_ok > (20 if s.kind == "samsung" else 60):
                if await s.connect() and not s.packages:
                    await s.identify()

    @property
    def usable(self) -> list[Stick]:
        return [s for s in self.sticks if s.controllable]

    @property
    def main(self) -> Stick | None:
        u = self.usable
        if not u:
            return None
        return self.sticks[self.active] if self.sticks[self.active] in u else u[0]

    @property
    def two_stick(self) -> bool:
        u = self.usable
        return (self.cfg.get("two_stick.enabled", True) and self.two_stick_ok and len(u) >= 2
                and all(s.host in self.hdmi for s in u[:2]))

    @property
    def hidden(self) -> Stick | None:
        if not self.two_stick:
            return None
        u = self.usable[:2]
        return u[1] if self.main is u[0] else u[0]

    @property
    def tuning(self) -> bool:
        """A switch is on its way to the TV right now (the phone shows "Switching...")."""
        return bool(self._task and not self._task.done())

    @property
    def live_control(self) -> bool:
        return not self.cfg.get("mode.dry_run", True) and self.main is not None and self.allowed()

    def attach(self, stick) -> None:
        """A stick that connected to us (cloud relay). Replaces an older connection from the same device."""
        self.sticks = [s for s in self.sticks if s.host != stick.host] + [stick]

    def use(self, host: str) -> bool:
        """Drive this TV from now on (the phone's cast button), and remember it. False if Pulse doesn't know it."""
        i = next((i for i, st in enumerate(self.sticks) if st.host == host), None)
        if i is None:
            return False
        self.active = i
        self.on_target = self.on_app = self.on_game = None      # this TV hasn't been tuned by us yet
        from redzone.tvsetup import set_use
        set_use(self.devices_path, host)
        return True

    def detach(self, host: str) -> None:
        self.sticks = [s for s in self.sticks if s.host != host]
        self.active = min(self.active, max(0, len(self.sticks) - 1))

    # --- actions -----------------------------------------------------------------

    def submit(self, target: str | None, replay_back_s: float | None = None, on_done=None,
               may_cut: Callable[[], bool] | None = None, show: dict | None = None, game=None,
               wait_safe: bool = False, max_wait_s: float | None = None,
               on_cover: Callable[[float], None] | None = None, prep: Callable | None = None) -> None:
        """Fire-and-forget; the newest command wins. show: the TV graphics for this cut (see _show_cut).
        game (the GameState) lets a Prime game with no link be found on screen. wait_safe: one stick too waits
        for may_cut before the cut. max_wait_s: how long a wait for a safe moment may last (then the cut is called
        off and the game kept). on_cover(t): called the moment the cover goes up, i.e. when the old game really
        leaves the screen. prep(): a coroutine run once the cover is up, before the tune (leaving YouTube TV's
        Multiview, so the menus and boxes are never seen)."""
        if self._task and not self._task.done():
            self._task.cancel()
        self.busy_until = float("inf")
        self._next_show = show
        self._cmd_n += 1
        self._task = asyncio.create_task(self._run(target, replay_back_s, on_done, may_cut, show, game, wait_safe,
                                                   max_wait_s, on_cover, self._cmd_n, prep))

    async def _run(self, target, replay_back_s, on_done, may_cut, show=None, game=None, wait_safe=False,
                   max_wait_s=None, on_cover=None, n: int = 0, prep=None) -> None:
        async with self._lock:
            self._on_cover = on_cover
            try:
                out = await self.execute(target, replay_back_s, may_cut, show=show, game=game, wait_safe=wait_safe,
                                         max_wait_s=max_wait_s, prep=prep)
            except asyncio.CancelledError:
                # A newer command took over. If it brings its own cover, this one stays up for it to replace (the
                # viewer never sees the half-tuned picture in between); otherwise never leave it held up.
                handoff = self._cmd_n != n and bool((self._next_show or {}).get("bumper"))
                if show and self._held is not None and not handoff:
                    asyncio.get_running_loop().create_task(self._graphic(self._held, "clear", what="bumper"))
                if self._cut_t0 is not None:
                    # Cancelled mid-tune: the stick may be anywhere between the two channels now. Forget what it
                    # was on, so going back to the old game really tunes it.
                    self.on_target = self.on_game = None
                    self._cut_t0 = None
                self._held = None
                raise
            except Exception as e:  # never let a tuner bug kill the app
                log.exception("tune crashed")
                out = Outcome(False, target, 0.0, f"crashed: {e}", False)
            self.last = out
            self.busy_until = time.time() + SETTLE_S
            if out.ok and not out.dry_run and target:
                self.on_app = target.partition(":")[0]
            if on_done:
                on_done(out)

    def exclusive(self, work: Callable, on_done=None) -> None:
        """Run something on the TV that isn't a tune (Multiview's moves: open it, move the audio box, full
        screen, back). Same rules as submit: one thing at a time, the newest wins. work() returns a coroutine;
        on_done gets what it returned, or (False, why) if it crashed or was cancelled."""
        if self._task and not self._task.done():
            self._task.cancel()
        self.busy_until = float("inf")

        async def run():
            res = (False, "cancelled")
            try:
                async with self._lock:
                    try:
                        res = await work()
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:     # never let a Multiview bug kill the app
                        log.exception("multiview step crashed")
                        res = (False, f"crashed: {e}")
            finally:
                self.busy_until = time.time() + SETTLE_S
                if on_done:
                    on_done(res)
        self._task = asyncio.create_task(run())

    def multiview_labels(self, boxes: list[dict]) -> None:
        """Labels over YouTube TV's Multiview boxes (Pulse app 0.6+); fire-and-forget like graphic()."""
        st = self.main
        if not self.live_control or not self.graphics_on(st) or not hasattr(st, "multiview_labels"):
            return
        asyncio.get_running_loop().create_task(st.multiview_labels(boxes))

    # Typical seconds from "switch" to the new game on screen, by TV kind, until real switches teach us.
    TUNE_GUESS = {"samsung": {"youtubetv": 17.0, "prime": 13.0, "youtube": 13.0}, "agent": {}, "adb": {}}

    def _learn(self, stick, app: str, took: float) -> None:
        if took <= 0 or took > 90:
            return
        key = (getattr(stick, "kind", ""), app)
        old = self.tune_s.get(key)
        self.tune_s[key] = took if old is None else old * 0.7 + took * 0.3

    def _learn_code(self, target: str, code: str) -> None:
        """A YouTube TV channel just started playing from this code: remember it as working (and shareable)."""
        key = target.partition(":")[2]
        if not key or key == "st" or key.startswith(("st:", "ev:")):
            return
        try:
            self.channels.learn(key, code, "tuned")
        except Exception:   # never let bookkeeping break a switch
            log.exception("couldn't record the working channel code")

    def tune_cost(self, app: str) -> float | None:
        """Measured (or, for a Samsung, typical) switch time to this app on the TV in use; None = use the config."""
        st = self.main
        if st is None:
            return None
        kind = getattr(st, "kind", "")
        return self.tune_s.get((kind, app)) or self.TUNE_GUESS.get(kind, {}).get(app)

    def _ref(self, target: str) -> tuple[str, str]:
        app, _, ref = target.partition(":")
        if app == "youtubetv":
            ref = self.channels.yttv_code(target) or ""
        return app, ref

    @staticmethod
    def _gid(target: str | None, game) -> str | None:
        """Which game a linkless target is for ("prime:prime", "peacock:find": the same words for every game).
        None for every other target: the target says it all."""
        if game is None or not target:
            return None
        app, _, ref = target.partition(":")
        if app == "prime" and not ref.startswith("amzn1."):
            return getattr(game, "game_id", None)
        if app in SERVICES and app != "prime" and ref in ("", "find"):
            return getattr(game, "game_id", None)
        return None

    async def _tune(self, stick: Stick, target: str, replay_back_s: float | None, game=None) -> TuneResult:
        app, ref = self._ref(target)
        tuner = TUNERS.get(app)
        if tuner is None or not ref:
            return TuneResult(False, target, 0.0, [], "channel link not set up yet" if tuner else f"no tuner for {app}")
        gid = getattr(game, "game_id", None) if game is not None else None
        if gid and ref == "find":
            ref = self.channels.game_links.get(gid, {}).get(app) or ref    # the link that played last time
        if game is not None and (app == "prime" or isinstance(tuner, NavTuner)):
            res = await tuner.tune(stick, ref, target, game=game)
        else:
            res = await tuner.tune(stick, ref, target)
        if res.ok and app == "prime" and gid and getattr(res, "gti", ""):
            # Found on screen and the stick showed its link: next time, open it straight away.
            if self.channels.prime_gti.get(gid) != res.gti:
                self.channels.prime_gti[gid] = res.gti
                self.channels.save()
        elif res.ok and app != "prime" and gid and getattr(res, "link", ""):
            try:      # the link that played this game: the next switch to it is direct
                if self.channels.learn_link(gid, app, res.link):
                    self.channels.save()
            except Exception:
                log.exception("couldn't save the game's link")
        if res.ok:
            self._learn(stick, app, res.took)
            if app == "youtubetv":
                self._learn_code(target, ref)
        self._replay_s = None
        if res.ok and replay_back_s:
            self._replay_s = await self._rewind(stick, replay_back_s, stick.packages.get(app))
        return res

    def _showing(self, target: str, game=None) -> bool:
        """The TV is on this game's stream already (live, or rewound for a replay just now)."""
        gid = self._gid(target, game)
        return (self.on_target == target and self.on_game == gid) or self.replay_on == (target, gid)

    async def _replay_here(self, stick: Stick, target: str, back: "float | Cue") -> TuneResult:
        """A replay of the game already on screen: rewind its stream under the cover, no second tune (re-sending
        the same channel would only sit through a reload for nothing)."""
        app = target.partition(":")[0]
        self._replay_s = await self._rewind(stick, back, stick.packages.get(app))
        return TuneResult(True, target, 0.0, ["already on it: rewound in place"], how="rewound in place")

    async def _rewind(self, stick: Stick, back: "float | Cue", package: str | None = None) -> float | None:
        """Jump back to the play. Returns how long the replay should play from now: the cue's length, moved by
        however far the rewind really went past (rewind presses round up) or short of the play."""
        want = back.back_s(time.time()) if isinstance(back, Cue) else float(back)
        ok = await stick.seek_back(want, self.cfg.get("replay.seek_key", "KEYCODE_MEDIA_REWIND"),
                                   float(self.cfg.get("replay.seek_step_s", 10)), package=package)
        if not isinstance(back, Cue):
            return None
        moved = (getattr(stick, "last_seek", None) or {}).get("moved_s") if ok else None
        extra = float(moved) - want if isinstance(moved, (int, float)) else 0.0
        return max(4.0, back.length + extra)

    async def execute(self, target: str | None, replay_back_s: float | None = None,
                      may_cut: Callable[[], bool] | None = None, show: dict | None = None, game=None,
                      wait_safe: bool = False, max_wait_s: float | None = None, prep: Callable | None = None) -> Outcome:
        t0 = time.time()
        self._cut_wall = None
        limit = MAX_SAFE_WAIT_S if max_wait_s is None else max_wait_s
        if not target:
            return Outcome(False, None, 0.0, "no channel for this game", True)
        if not self.live_control:
            why = ("dry run" if self.cfg.get("mode.dry_run", True) else
                   self.blocked_note if not self.allowed() else "no stick connected")
            self.on_target, self.on_game = target, self._gid(target, game)
            return Outcome(True, target, 0.0, why, True, time.time())
        if prep is not None:     # leaving Multiview: one stick, everything under one cover
            return await self._execute_one(target, None, t0, show, game, may_cut if wait_safe else None, limit, prep)
        if replay_back_s is None and self.replay_on is not None and self.replay_on == (target, self._gid(target, game)):
            out = await self._back_to_live(target, t0, show)
            if out is not None:
                return out
        if self.two_stick and not (replay_back_s and self._showing(target, game)):
            out = await self._execute_two(target, replay_back_s, may_cut, t0, show, game, limit)
            if out is not None:
                return out
        return await self._execute_one(target, replay_back_s, t0, show, game, may_cut if wait_safe else None, limit)

    async def _execute_one(self, target, replay_back_s, t0, show=None, game=None, may_cut=None,
                           limit: float = MAX_SAFE_WAIT_S, prep: Callable | None = None) -> Outcome:
        gid = self._gid(target, game)
        if self.on_target == target and self.on_game == gid and replay_back_s is None and prep is None:
            return Outcome(True, target, 0.0, "already on it", False, time.time())
        st = self.main
        if may_cut is not None and not await self._wait_safe(may_cut, limit):
            return Outcome(False, target, time.time() - t0, NO_SAFE_MOMENT, False)
        await self._show_cut(st, show, target)
        if prep is not None:
            try:
                await prep()
            except asyncio.CancelledError:
                raise
            except Exception:     # the tune still goes: a channel link normally leaves Multiview too
                log.exception("prep before the tune failed")
        if replay_back_s and self._showing(target, game):
            res = await self._replay_here(st, target, replay_back_s)
        else:
            res = await self._tune(st, target, replay_back_s, game)
        if not res.ok:
            await self._cut_failed(st, show)
            self._blackout_check(target, res)
            return Outcome(False, target, time.time() - t0, res.error + " | " + "; ".join(res.steps[-3:]), False)
        sw = await self._cut_landed(st, show, replay_back_s, target, res.how)
        self.on_target = None if replay_back_s else target
        self.on_game = gid
        self.replay_on = (target, gid) if replay_back_s else None
        return Outcome(True, target, time.time() - t0, "; ".join(res.steps[-2:]), False, time.time(), sw,
                       replay_s=self._replay_s if replay_back_s else None, cut_at=self._cut_wall)

    async def _back_to_live(self, target: str, t0: float, show: dict | None) -> Outcome | None:
        """A replay just ended and we're staying on that game: jump its player to the live edge (about a second
        on a stick with the Pulse app) instead of re-opening the channel. None = can't here: re-open it."""
        st = self.main
        on, self.replay_on = self.replay_on, None
        seek = getattr(st, "seek_to_live", None)
        if st is None or seek is None:
            return None
        try:
            ok = await seek(st.packages.get(target.partition(":")[0]))
        except Exception as e:     # never let a seek get in the way of getting back to live
            log.debug("seek to live failed: %s", e)
            ok = False
        if not ok:
            return None
        if show:
            await self._cut_landed(st, show, None)    # "live": the REPLAY bug comes down
        else:
            await self._graphic(st, "live")
        self.on_target, self.on_game = on
        return Outcome(True, target, time.time() - t0, "back to live (jumped to the live edge)", False, time.time())

    async def _execute_two(self, target, replay_back_s, may_cut, t0, show=None, game=None,
                           limit: float = MAX_SAFE_WAIT_S) -> Outcome | None:
        hid = self.hidden
        if hid is None:
            return None
        gid = self._gid(target, game)
        # A replay rewinds only once it's on screen (below): rewound while hidden, the play would run unseen
        # during the wait for a safe cut. So a hidden stick already on that game serves a replay too.
        if not (self.hidden_target == target and self.hidden_game == gid and self.hidden_ready):
            self.hidden_target, self.hidden_game, self.hidden_ready = target, gid, False
            res = await self._tune(hid, target, None, game)
            if not res.ok:
                self._blackout_check(target, res)
                return Outcome(False, target, time.time() - t0, res.error, False)
            self.hidden_ready = True
        # Wait for a safe moment on what's visible, THEN flip. This is where "never mid-play" is enforced
        # to the second, because the cut happens at the flip.
        waited = 0.0
        while may_cut is not None and not may_cut() and waited < limit:
            await asyncio.sleep(0.5)
            waited += 0.5
        if may_cut is not None and not may_cut():
            return Outcome(False, target, time.time() - t0, NO_SAFE_MOMENT, False)
        old = self.main
        await self._show_cut(hid, show, target)     # drawn on the stick that's about to be on screen
        if not await self._flip_to(hid):
            await self._cut_failed(hid, show)
            self.two_stick_ok = False
            self.note = f"Two-stick mode off: couldn't switch TV input ({self.tv.last_error or 'unknown'})"
            log.warning(self.note)
            return None  # fall back to single-stick for this command
        self._replay_s = None
        if replay_back_s:
            self._replay_s = await self._rewind(hid, replay_back_s, hid.packages.get(target.partition(":")[0]))
        sw = await self._cut_landed(hid, show, replay_back_s, target, "flipped")
        self.replay_on = (target, gid) if replay_back_s else None
        if show and old is not None and old is not hid:
            await self._graphic(old, "clear", what="all")   # it goes on standby: nothing left over for next time
        old_target, old_game = self.on_target, self.on_game
        self.active = self.sticks.index(hid)
        self.on_target = None if replay_back_s else target
        self.on_game = gid
        self.hidden_target, self.hidden_game, self.hidden_ready = old_target, old_game, old_target is not None
        return Outcome(True, target, time.time() - t0, f"flipped to {self.hdmi.get(hid.host)}", False, time.time(), sw,
                       replay_s=self._replay_s if replay_back_s else None, cut_at=self._cut_wall)

    async def _wait_safe(self, may_cut: Callable[[], bool], limit: float = MAX_SAFE_WAIT_S) -> bool:
        """One stick: the decider judged the moment safe when it decided, but a play may have started since. Wait
        for it to end (as two sticks wait before their flip), at most `limit`. True = safe now; False = none came:
        the cut is called off (never a cut in the middle of a play)."""
        waited = 0.0
        while not may_cut() and waited < limit:
            await asyncio.sleep(0.5)
            waited += 0.5
        ok = may_cut()
        if waited:
            log.info("cut waited %.1fs for a safe moment%s", waited, "" if ok else " (none came: kept the game)")
        return ok

    async def _flip_to(self, stick: Stick) -> bool:
        """Make the TV show this stick. CEC one-touch-play from the stick first (no tokens needed),
        then the TV's own network remote, then SmartThings."""
        if await stick.cec_wake():
            return True
        return await self.tv.set_input(self.hdmi.get(stick.host, "HDMI1"))

    # --- TV graphics (the Pulse app on a stick draws them over the video; see redzone/production.py) ------

    def graphics_on(self, st=None) -> bool:
        st = st if st is not None else self.main
        return (st is not None and getattr(st, "kind", "") in ("agent", "relay") and bool(self.cfg.get("agent.overlay", True))
                and kind_supported(st))

    async def _graphic(self, st, kind: str, seconds: float = 0.0, **fields) -> bool:
        if not self.graphics_on(st):
            return False
        try:
            return await st.graphic(kind, seconds, **fields)
        except Exception as e:     # a graphic never gets in the way of a switch
            log.debug("graphic %s failed: %s", kind, e)
            return False

    def graphic(self, kind: str, seconds: float = 0.0, **fields) -> None:
        """Fire-and-forget, on the TV in use; only when Pulse is really driving it (not in dry run)."""
        st = self.main
        if not self.live_control or not self.graphics_on(st):
            return
        asyncio.get_running_loop().create_task(self._graphic(st, kind, seconds, **fields))

    # How long the cover may stay up waiting for the stream (the app keeps it at most 60 s). YouTube TV's two links
    # take 30 s at worst; another streaming app can spend up to a minute finding the game on its screen, and a
    # cover that drops halfway shows the menus being worked through.
    HOLD_S = {"youtubetv": 45.0}
    HOLD_MAX_S = 60.0

    async def _show_cut(self, st, show: dict | None, target: str = "") -> None:
        """The bumper goes up BEFORE the switch and stays (covering the picture: no black, no loading screen, no
        "Who's watching") until the new stream plays. The switch time is measured from here."""
        self._cut_t0 = time.monotonic()
        self._cut_wall = time.time()
        if self._on_cover is not None:
            try:
                self._on_cover(self._cut_wall)
            except Exception:    # the decider's bookkeeping never gets in the way of a switch
                log.exception("on_cover failed")
        b = (show or {}).get("bumper")
        if not b or not self.graphics_on(st):
            return
        hold_s = self.HOLD_S.get((target or "").partition(":")[0], self.HOLD_MAX_S)
        if await self._graphic(st, "bumper", float(self.cfg.get("agent.bumper_s", 3.0)), hold=True,
                               hold_s=hold_s, dim=bool(self.cfg.get("agent.dim", True)), **b):
            self._held = st

    async def _cut_landed(self, st, show: dict | None, replay_back_s: float | None, target: str = "",
                          how: str = "") -> float | None:
        """The stream is up (and rewound, for a replay): the cover wipes away, the "next game" lower third stays
        a beat, and the REPLAY bug goes up or comes down. Returns the switch time (bumper up -> playing)."""
        sw = None
        if self._cut_t0 is not None:
            sw = round(time.monotonic() - self._cut_t0, 2)
            self._cut_t0 = None
            self.switch_times.append(sw)
            log.info("switch to %s: bumper up -> playing in %.2fs (%s)", target or "?", sw, how or "confirmed")
        if not show or not self.graphics_on(st):
            return sw
        self._held = None
        r = show.get("replay")
        if replay_back_s and r:
            # Exactly as long as the replay plays (a beat more, so it never drops off before the cut back to live,
            # which takes it down); the engine's own guess only when the length isn't known.
            secs = self._replay_s + 3 if isinstance(replay_back_s, Cue) and self._replay_s else show.get("replay_s")
            await self._graphic(st, "replay", float(secs or 30), **r)
        else:
            await self._graphic(st, "live")      # also ends any REPLAY bug: we're back to live
        return sw

    async def _cut_failed(self, st, show: dict | None) -> None:
        self._cut_t0 = None
        if show and self.graphics_on(st):
            self._held = None
            await self._graphic(st, "clear", what="bumper")

    def switch_stats(self) -> dict:
        """Recent switch times on the TV (bumper up -> playing): for the log, the phone and tests."""
        t = list(self.switch_times)
        if not t:
            return {"n": 0, "last": None, "avg": None, "worst": None}
        return {"n": len(t), "last": t[-1], "avg": round(sum(t) / len(t), 2), "worst": max(t)}

    def announce(self, text: str, seconds: float = 8.0) -> None:
        """A banner over the video (agent sticks only; dry run too, it doesn't change the channel)."""
        st = self.main
        if st is None or not self.cfg.get("agent.overlay", True) or st.kind not in ("agent", "relay"):
            return
        asyncio.get_running_loop().create_task(st.overlay(text, seconds))

    def preload(self, target: str | None, game=None) -> None:
        """Keep the hidden stick on the most likely next game (at most every 30s)."""
        gid = self._gid(target, game)
        if not (self.live_control and self.two_stick and target) or (target == self.on_target and gid == self.on_game):
            return
        if (target == self.hidden_target and gid == self.hidden_game) or time.time() - self._last_preload < 30:
            return
        if (self._task and not self._task.done()) or (self._preload_task and not self._preload_task.done()):
            return
        self._last_preload = time.time()
        self._preload_task = asyncio.create_task(self._preload(target, game))

    async def _preload(self, target: str, game=None) -> None:
        async with self._lock:
            hid = self.hidden
            if hid is None:
                return
            self.hidden_target, self.hidden_game, self.hidden_ready = target, self._gid(target, game), False
            res = await self._tune(hid, target, None, game)
            self.hidden_ready = res.ok

    async def scan_sunday_ticket(self, codes: list[str], games: list, on_found=None) -> dict[str, str]:
        """Flip through the Sunday Ticket channels and read each one's game title off the screen.
        Uses the hidden stick in two-stick mode (you never see it), else the main stick (you will)."""
        from redzone.channels import match_title
        stick = self.hidden or self.main
        found: dict[str, str] = {}
        if stick is None or not codes:
            return found
        tuner = TUNERS["youtubetv"]
        async with self._lock:
            for code in codes:
                res = await tuner.tune(stick, code, f"youtubetv:st:{code}")
                text = ""
                for keys in ((), ("KEYCODE_DPAD_DOWN",)):  # the title shows with the player overlay
                    if keys:
                        await stick.key(*keys)
                        await asyncio.sleep(1.0)
                    text = await stick.screen_text()
                    g = match_title(text, games)
                    if g:
                        found[g.game_id] = code
                        if on_found:
                            on_found(g, code)
                        break
                log.info("ST scan %s -> %s (%s)", code, found and list(found)[-1], "ok" if res.ok else res.error)
            if stick is self.hidden:
                self.hidden_target, self.hidden_game, self.hidden_ready = None, None, False
            else:
                self.on_target = None
        return found

    def _blackout_check(self, target: str, res: TuneResult) -> None:
        text = " ".join(res.steps).lower() + res.error.lower()
        if "regional" in text or "blackout" in text or "not available in your location" in text:
            self.note = f"{target} is blacked out here"

    def status(self) -> list[dict]:
        out = []
        for i, s in enumerate(self.sticks):
            role = "on screen" if self.two_stick and s is self.main else (
                "standby" if self.two_stick and s is self.hidden else ("main" if s is self.main else "spare"))
            out.append({"host": s.host, "name": s.name or s.model or s.host, "os": s.os, "state": s.state,
                        "kind": s.kind, "perms": getattr(s, "perms", None),
                        "role": role, "hdmi": self.hdmi.get(s.host), "in_use": s is self.main,
                        "standby_for": self.hidden_target if s is self.hidden else None,
                        "ready": self.hidden_ready if s is self.hidden else None})
        return out
