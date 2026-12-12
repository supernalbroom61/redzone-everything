"""Sharing the TV with Auto.

Auto should never fight you for the remote. Every second this looks at the stick on screen:

- Remote shortcuts (RedZone app on the stick): hold Play/Pause to pause or resume Auto, hold Fast-forward
  to skip the game. Short presses still go to the video as usual.
- Backing off: if you open another app, go to the home screen, change the channel, or keep pressing
  buttons, Auto pauses itself ("Paused: you're using the TV") until you resume it, or, if you chose that
  in Settings, until you've been back on a game for a while.
- Heads-up: before Auto switches, a banner on the TV says where it's going; press Back (or tap Stay on the
  phone) within a few seconds and it stays put. The countdown only starts once it can end on a safe moment (no
  play we know of on screen then), so it ends exactly on the cut; if a play we didn't know of is on screen when it
  runs out, the card says "after this play" and the cut goes the moment it's over. No safe moment in time: the
  switch is called off and the game kept (never a cut in the middle of a play).
- Urgent cuts (a score about to air elsewhere) don't ask: no countdown, just the cover (engine._act).
- A Stay that lands just after the switch went out still counts: if the new channel hasn't come up yet, it's
  called off under the cover and the old game comes back (one cut, not two); if it has, the TV goes back only
  within a short grace window.
- The phone and the remote never fight: remote presses are read as soon as they happen (the Pulse app holds
  the request open until a key comes in), and a remote toggle pressed before a phone change landed was meant
  for the old state, so it isn't applied a second time (and the other way round for Skip).

Nothing here runs in dry run or with no stick: there's no TV to share.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import time
from typing import TYPE_CHECKING

from redzone.tuners.adb import (APPLETV_PACKAGES, ESPN_PACKAGES, PARAMOUNT_PACKAGES, PEACOCK_PACKAGES,
                                PRIME_PACKAGES, YOUTUBE_PACKAGES, YTTV_PACKAGES)
from redzone.tuners.samsung import OTHER_APPS, SAMSUNG_HOME, TIZEN_APPS

if TYPE_CHECKING:
    from redzone.engine import Engine

log = logging.getLogger(__name__)

SPORTS_PKGS = set(YTTV_PACKAGES + PRIME_PACKAGES + YOUTUBE_PACKAGES + ESPN_PACKAGES + PEACOCK_PACKAGES
                  + PARAMOUNT_PACKAGES + APPLETV_PACKAGES) | {i for ids in TIZEN_APPS.values() for i in ids}
HOME_PKGS = {"com.amazon.tv.launcher", "com.amazon.firehomestarter", "com.amazon.tv.leanbacklauncher", SAMSUNG_HOME}
# Things that pop up over the video without you leaving it: our own banner, system bars, the screensaver.
IGNORE_PKGS = {"com.redzone.agent", "com.android.systemui", "android", "com.amazon.tv.notificationcenter",
               "com.amazon.bueller.photos", "com.amazon.ftv.screensaver", "com.amazon.tv.settings.v2.overlay",
               "com.amazon.vizzini", "com.amazon.alexa.tv"}
APP_NAMES = {"com.netflix.ninja": "Netflix", "com.disney.disneyplus": "Disney+", "com.hulu.plus": "Hulu",
             "com.amazon.firetv.youtube": "YouTube", "com.google.android.youtube.tv": "YouTube",
             "com.amazon.tv.settings.v2": "Settings", "com.amazon.venezia": "the Appstore",
             "com.wbd.stream": "Max", "com.spotify.tv.android": "Spotify", "com.plexapp.android": "Plex",
             **OTHER_APPS}
NAV_KEYS = {"DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT", "DPAD_CENTER", "ENTER", "MENU", "BACK",
            "CHANNEL_UP", "CHANNEL_DOWN", "GUIDE", "HOME"}
KEY_WINDOW_S = 20.0       # back_off_keys presses within this many seconds = you're using the TV
CHANNEL_KEYS_S = 45.0     # a new title this soon after you pressed buttons = you changed the channel
LOOK_EVERY_S = 3.0        # foreground app and playback: every few seconds is plenty
REMOTE_WAIT_MS = 1500     # the Pulse app answers a remote-events request as soon as a key comes in, or after this
REMOTE_EVERY_S = 0.25     # older apps answer at once: ask this often instead
SAME_INTENT_S = 5.0       # a press this soon before a phone change of the same thing was meant for the old state
LATE_STAY_S = 3.0         # Stay this soon after the new game came up: go back to the game you were on
SAFE_WAIT_S = 25.0        # a heads-up waits at most this long for a safe moment, then the switch is called off


def app_name(pkg: str) -> str:
    if pkg in APP_NAMES:
        return APP_NAMES[pkg]
    tail = pkg.rsplit(".", 1)[-1] if pkg else "another app"
    return tail[:1].upper() + tail[1:] if tail else "another app"


class TvWatch:
    def __init__(self, engine: "Engine"):
        self.e = engine
        self.backed_off: dict | None = None     # {since, why}: Auto paused itself because you used the TV
        self.pending: dict | None = None        # a switch waiting out its heads-up banner
        self._since_ms = 0                      # remote presses already read (the stick's clock)
        self._keys: list[float] = []            # when you pressed navigation keys (our clock)
        self._title: str | None = None          # what was playing after our last tune
        self._title_app: str | None = None
        self._next_look = 0.0
        self._on_game_since = 0.0               # for resume_after_min: when you came back to a game
        self.fast = False                       # the engine reads the remote in its own quick loop (remote_poll)
        self.changed: dict[str, float] = {}     # "pause" / "skip": when it last changed (our clock), from anywhere
        self._fired: dict | None = None         # the last heads-up that ran out: {game_id, before, at}
        self._stayed: tuple[float, str] | None = None   # (when, game) of the last Stay

    # ------------------------------------------------------------------ settings
    def _on(self, key: str, default=True):
        return self.e.cfg.get(f"remote.{key}", default)

    @property
    def stick(self):
        c = self.e.control
        return c.main if c.live_control else None

    # ------------------------------------------------------------------ heads-up before a switch
    def heads_up_s(self) -> float:
        st = self.stick
        if st is None or st.kind not in ("agent", "relay", "samsung"):
            return 0.0   # no banner and no Back button to read: switch straight away
        # A Samsung TV can't show the banner, but the phone shows it with a Stay button.
        return float(self._on("heads_up_s", 5) or 0)

    def hold(self, gid: str, before: str | None, submit, secs: float | None = None, safe=None, safe_at=None,
             call_off=None, max_wait_s: float = SAFE_WAIT_S) -> bool:
        """Show the heads-up and switch when it runs out. False = switch now (no heads-up).

        safe(): is it safe to leave `before` right now? safe_at(t): will no play we already know of be on screen
        at t? The countdown starts only once it would end on a safe moment (the wait comes BEFORE the countdown,
        with the old game simply playing on), so the countdown ends on the cut; safe() has the last word then. call_off(): no
        safe moment came within max_wait_s: keep the game and let the decider look again."""
        s = self.heads_up_s() if secs is None else secs
        if s <= 0 or not before or before == gid:
            if self.pending:
                self.pending = None
            return False
        now = time.time()
        self.pending = {"game_id": gid, "before": before, "at": None, "submit": submit, "matchup": self.e._name(gid),
                        "secs": s, "safe": safe, "safe_at": safe_at, "call_off": call_off, "since": now,
                        "give_up": now + max_wait_s, "after_play": False}
        self._arm(now)
        return True

    def _arm(self, now: float) -> bool:
        """Start the countdown if it would end on a safe moment."""
        p = self.pending
        s = p["secs"]
        # Known plays air well after they reach the data, so we can tell now whether the countdown would end in
        # the middle of one: start it only when it will end after it (it may run while that play finishes).
        ok = p["safe_at"](now + s) if p["safe_at"] is not None else (p["safe"] is None or p["safe"]())
        if not ok:
            return False
        p["at"] = now + s
        name = p["matchup"]
        # The Pulse app draws this as a countdown card; older apps show the same words as a plain banner.
        self._banner(f"Switching to {name} in {int(s)}s · press Back to stay", s, capture_back=True,
                     kind="headsup", title=name, sub="Press BACK to stay")
        self.e.broadcast()
        return True

    def stay(self, by: str = "phone") -> tuple[bool, str]:
        """Call off the switch the banner announced. Safe to send twice (phone and remote at once): the second
        one just says so. A Stay that arrives a moment after the switch went out takes the TV back."""
        now = time.time()
        p = self.pending
        if not p:
            if self._stayed and now - self._stayed[0] < SAME_INTENT_S:
                return True, f"Staying on {self.e._name(self._stayed[1])}"
            f = self._fired
            if f and self.e.decider.current == f["game_id"]:
                name = self.e._name(f["before"])
                if f["landed"] is None and self.e.control.tuning:
                    # The new channel isn't up yet: the cover is. Call the tune off under it and bring the old game
                    # back; the viewer sees one cover, wiping back to where they were.
                    self._fired = None
                    self._stayed = (now, f["before"])
                    self.e.decider.cancel_switch(f["before"])
                    self.e._act_manual(f["before"], kind="stay")
                    self.e.broadcast()
                    return True, f"Staying on {name}"
                if f["landed"] is not None and now - f["landed"] <= LATE_STAY_S:
                    # It's on, but only just: one more cut, under the cover, back to where you were.
                    self._fired = None
                    self._stayed = (now, f["before"])
                    self.e.decider.manual_switch(f["before"])
                    self.e._act_manual(f["before"], kind="stay")
                    return True, f"Going back to {name}"
            return False, "Nothing to call off"
        self.pending = None
        dec = self.e.decider
        if dec.replaying is not None and dec.replaying.game_id == p["game_id"]:
            dec.replaying, dec.replay_until = None, 0.0     # the replay it announced is off too, not "playing" unseen
        self._stayed = (now, p["before"])
        dec.cancel_switch(p["before"])
        name = self.e._name(p["before"])
        self._banner(f"Staying on {name}", 4, icon="phone" if by == "phone" else "remote")
        self.e.broadcast()
        return True, f"Staying on {name}"

    def due(self, now: float | None = None) -> bool:
        """Switch when the heads-up runs out (checked several times a second, so the TV and the phone countdowns
        end together)."""
        now = time.time() if now is None else now
        p = self.pending
        if not p:
            return False
        if p["at"] is None:                 # waiting for a moment the countdown can end on
            if now >= p["give_up"]:
                self._call_off(p, now)
            else:
                self._arm(now)
            return False
        if now < p["at"]:
            return False
        if p["safe"] is not None and not p["safe"]():
            # A play we didn't know of when the countdown started is on screen: the card says so and the cut goes
            # the moment it's over. Still no cut in the middle of it.
            if now >= p["give_up"] + p["secs"]:
                self._call_off(p, now)
            elif not p["after_play"]:
                p["after_play"] = True
                self._banner(f"Switching to {p['matchup']} after this play · press Back to stay",
                             max(1.0, p["give_up"] + p["secs"] - now), capture_back=True, kind="headsup",
                             title=p["matchup"], sub="After this play · press BACK to stay")
            return False
        self.pending = None
        self._fired = {"game_id": p["game_id"], "before": p["before"], "at": now, "landed": None}
        p["submit"]()
        self.e.broadcast()
        return True

    def _call_off(self, p: dict, now: float) -> None:
        """No safe moment came: keep the game on screen and let the decider look again (quietly: nothing changed
        on the TV but the card going away)."""
        self.pending = None
        if p["at"] is not None:
            self.e.control.graphic("clear", what="headsup")
        if p["call_off"] is not None:
            p["call_off"]()
        log.info("heads-up for %s called off: no safe moment in %.0fs", p["matchup"], now - p["since"])
        self.e.broadcast()

    def landed(self, gid: str, ok: bool) -> None:
        """The switch the heads-up announced is on screen (or failed): a late Stay now means a second cut."""
        f = self._fired
        if f and f["game_id"] == gid:
            if ok:
                f["landed"] = time.time()
            else:
                self._fired = None

    def tv_game(self) -> str | None:
        """The game on the TV right now: during a heads-up that's still the one we're about to leave."""
        p = self.pending
        return p["before"] if p else self.e.decider.current

    def confirm(self, text: str) -> None:
        """A short note on the TV for something done on the phone, so the room sees it took. Never over the
        heads-up card (a banner would take it down)."""
        if self.pending or not text:
            return
        self._banner(text, 3, icon="phone")

    def pending_view(self) -> dict | None:
        p = self.pending
        if not p:
            return None
        # Still waiting for a moment the countdown can end on: no countdown on the phone yet either.
        return {"game_id": p["game_id"], "matchup": p["matchup"], "at": p["at"], "stay_on": self.e._name(p["before"]),
                "after_play": p["at"] is None or p["after_play"]}

    # ------------------------------------------------------------------ backing off
    def back_off(self, why: str) -> None:
        u = self.e.decider.user
        if u.paused or not self._on("back_off"):
            return
        u.paused = True
        if self.pending:   # the TV never left the old game
            self.e.decider.cancel_switch(self.pending["before"])
            self.pending = None
        self.backed_off = {"since": time.time(), "why": why}
        self._on_game_since = 0.0
        self.e.toast(f"Auto paused: {why}", "info")
        hint = " Hold Play/Pause to turn it back on." if self._on("shortcuts") else ""
        self._banner(f"Auto paused: {why}.{hint}", 8, icon="auto")
        self.e.broadcast()
        log.info("backed off: %s", why)

    def resumed(self) -> None:
        """Auto is back on (Resume tapped, or the remote): forget the back-off and start fresh."""
        self.backed_off = None
        self._keys.clear()
        self._title = None

    def view(self) -> dict | None:
        b = self.backed_off
        if not b or not self.e.decider.user.paused:
            return None
        mins = int(self._on("resume_after_min", 0) or 0)
        return {"since": b["since"], "why": b["why"], "resume_after_min": mins}

    # ------------------------------------------------------------------ the loop
    async def step(self) -> None:
        now = time.time()
        st = self.stick
        if st is None:
            self.pending = None
            return
        self.due(now)
        if not self.fast:
            await self._remote(st, now)
        if now >= self._next_look and now >= self.e.control.busy_until:
            self._next_look = now + LOOK_EVERY_S
            await self._look(st, now)

    async def remote_poll(self) -> bool:
        """One read of the remote for the engine's quick loop. True = the stick held the request open (the
        Pulse app answers the moment a key comes in), so there's no need to wait before asking again."""
        st = self.stick
        get = getattr(st, "remote_events", None) if st is not None else None
        if get is None or st.kind not in ("agent", "relay"):   # a Samsung or plain adb stick can't see the remote
            await asyncio.sleep(1.0)
            return True
        t0 = time.time()
        await self._remote(st, t0, wait_ms=REMOTE_WAIT_MS)
        return time.time() - t0 >= REMOTE_EVERY_S

    async def _remote(self, st, now: float, wait_ms: int = 0) -> None:
        get = getattr(st, "remote_events", None)
        if get is None:
            return
        first = self._since_ms == 0
        if wait_ms and not first and _takes_wait(get):
            stamp, events = await get(self._since_ms, wait_ms=wait_ms)
        else:
            stamp, events = await get(self._since_ms)
        events = [e for e in events if int(e.get("t", 0) or 0) > self._since_ms]   # never the same press twice
        self._since_ms = max(self._since_ms, stamp, *(int(e.get("t", 0) or 0) for e in events)) if events \
            else max(self._since_ms, stamp)
        if first:
            return   # presses from before we started watching aren't news
        now = time.time()
        for ev in events:
            key, long_, captured = ev.get("key", ""), bool(ev.get("long")), bool(ev.get("captured"))
            # when it was pressed, on our clock (the stick's clock only ever compared with itself)
            at = now - max(0.0, (stamp - int(ev.get("t", stamp) or stamp)) / 1000.0)
            if captured and key == "BACK":
                self.stay(by="remote")
                continue
            if long_ and self._on("shortcuts"):
                self._shortcut(key, at)
                continue
            if key in NAV_KEYS and now >= self.e.control.busy_until:
                self._keys.append(now)
        self._keys = [t for t in self._keys if now - t <= CHANNEL_KEYS_S]
        recent = sum(1 for t in self._keys if now - t <= KEY_WINDOW_S)
        if recent >= int(self._on("back_off_keys", 4)) and not self.e.decider.user.paused:
            self.back_off("you're using the remote")

    def _same_intent(self, what: str, at: float) -> bool:
        """This press happened before the latest change of the same thing landed (someone on the phone got there
        first): it was meant for the old state, which is already gone."""
        t = self.changed.get(what, 0.0)
        return at < t and t - at <= SAME_INTENT_S

    def _shortcut(self, key: str, at: float | None = None) -> None:
        e, u = self.e, self.e.decider.user
        at = time.time() if at is None else at
        if key == "PLAY_PAUSE" and self._same_intent("pause", at):
            self._banner("Auto is already " + ("off" if u.paused else "on"), 3, icon="remote")
            return
        if key == "FAST_FORWARD" and self._same_intent("skip", at):
            self._banner("Already skipped", 3, icon="remote")
            return
        e.note_remote(key)
        if key == "PLAY_PAUSE":
            if u.paused:
                e.action("resume")
                self._banner("Auto is back on", 4, icon="remote")
            else:
                e.action("pause")
                self.backed_off = None
                self._banner("Auto paused · hold Play/Pause again to turn it back on", 6, icon="remote")
            e.broadcast()
        elif key == "FAST_FORWARD":
            ok, msg = e.action("skip")
            self._banner(msg if ok else "Nothing to skip", 4, icon="remote")
            e.broadcast()

    async def _look(self, st, now: float) -> None:
        """Which app is on screen, and what it's playing."""
        u = self.e.decider.user
        fg = (await st.foreground() or "").split("/")[0]
        if not fg or fg in IGNORE_PKGS:
            return
        if fg in YTTV_PACKAGES:      # whoever tuned it: if YouTube TV says which channel and its code, keep them
            await self.e.yttv.passive(st, fg, now)
        c = self.e.control
        ours = st.packages.get(c.on_app) if c.on_app else None
        on_game = (fg == ours) if ours else fg in SPORTS_PKGS
        if u.paused:
            self._maybe_resume(st, fg, on_game, now)
            return
        if fg in HOME_PKGS:
            self.back_off("you went to the home screen")
            return
        if not on_game:
            self.back_off(f"you opened {app_name(fg)}")
            return
        pb = await st.playback(fg)
        title = (pb or {}).get("title")
        if not title:
            return
        if self._title is None or self._title_app != fg:
            self._title, self._title_app = title, fg
            return
        if title != self._title:
            if any(now - t <= CHANNEL_KEYS_S for t in self._keys):
                self.back_off("you changed the channel")
            self._title = title   # no buttons pressed: just the next show on the same channel

    def _maybe_resume(self, st, fg: str, on_game: bool, now: float) -> None:
        mins = float(self._on("resume_after_min", 0) or 0)
        if not self.backed_off or mins <= 0:
            return
        quiet = not any(now - t <= 60 for t in self._keys)
        if fg in SPORTS_PKGS and quiet:
            if not self._on_game_since:
                self._on_game_since = now
            elif now - self._on_game_since >= mins * 60:
                self.e.action("resume")
                self._banner("Auto is back on", 5, icon="auto")
                self.e.toast("Auto is back on: you've been on a game for a while", "info")
                self.e.broadcast()
        else:
            self._on_game_since = 0.0

    def _banner(self, text: str, seconds: float, capture_back: bool = False, icon: str = "", **graphic) -> None:
        """A note on the TV. icon: "phone" (done on the phone), "remote" (done with the TV remote) or "auto"
        (Auto did it), drawn by the Pulse TV app as a small picture next to the text. No emoji: the stick's
        fonts may draw them as empty boxes. An older Pulse TV app ignores the icon and shows just the text."""
        if icon:
            graphic["icon"] = icon
        st = self.stick
        if st is None or st.kind not in ("agent", "relay") or not self.e.cfg.get("agent.overlay", True):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return   # no event loop (a plain call from a test or a script): nothing to draw on
        loop.create_task(st.overlay(text, seconds, capture_back=capture_back, **graphic))


def _takes_wait(fn) -> bool:
    """Does this stick's remote_events take wait_ms (the Pulse app holds the request open until a key)?"""
    try:
        return "wait_ms" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
