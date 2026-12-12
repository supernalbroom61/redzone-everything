"""Sharing the TV with Auto.

Auto should never fight you for the remote. Every second this looks at the stick on screen:

- Remote shortcuts (RedZone app on the stick): hold Play/Pause to pause or resume Auto, hold Fast-forward
  to skip the game. Short presses still go to the video as usual.
- Backing off: if you open another app, go to the home screen, change the channel, or keep pressing
  buttons, Auto pauses itself ("Paused: you're using the TV") until you resume it, or, if you chose that
  in Settings, until you've been back on a game for a while.
- Heads-up: before Auto switches, a banner on the TV says where it's going; press Back (or tap Stay on the
  phone) within a few seconds and it stays put.

Nothing here runs in dry run or with no stick: there's no TV to share.
"""
from __future__ import annotations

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

    def hold(self, gid: str, before: str | None, submit) -> bool:
        """Show the heads-up and switch when it runs out. False = switch now (no heads-up)."""
        s = self.heads_up_s()
        if s <= 0 or not before or before == gid:
            if self.pending:
                self.pending = None
            return False
        name = self.e._name(gid)
        self.pending = {"game_id": gid, "before": before, "at": time.time() + s, "submit": submit, "matchup": name}
        # The Pulse app draws this as a countdown card; older apps show the same words as a plain banner.
        self._banner(f"Switching to {name} in {int(s)}s · press Back to stay", s, capture_back=True,
                     kind="headsup", title=name, sub="Press BACK to stay")
        return True

    def stay(self, by: str = "phone") -> tuple[bool, str]:
        """Call off the switch the banner announced."""
        p = self.pending
        if not p:
            return False, "Nothing to call off"
        self.pending = None
        dec = self.e.decider
        if dec.replaying is not None and dec.replaying.game_id == p["game_id"]:
            dec.replaying, dec.replay_until = None, 0.0     # the replay it announced is off too, not "playing" unseen
        dec.cancel_switch(p["before"])
        name = self.e._name(p["before"])
        self._banner(f"Staying on {name}", 4)
        self.e.broadcast()
        return True, f"Staying on {name}"

    def pending_view(self) -> dict | None:
        p = self.pending
        if not p:
            return None
        return {"game_id": p["game_id"], "matchup": p["matchup"], "at": p["at"], "stay_on": self.e._name(p["before"])}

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
        hint = " Hold ▶❚❚ to turn it back on." if self._on("shortcuts") else ""
        self._banner(f"Auto paused: {why}.{hint}", 8)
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
        if self.pending and now >= self.pending["at"]:
            p, self.pending = self.pending, None
            p["submit"]()
        await self._remote(st, now)
        if now >= self._next_look and now >= self.e.control.busy_until:
            self._next_look = now + LOOK_EVERY_S
            await self._look(st, now)

    async def _remote(self, st, now: float) -> None:
        get = getattr(st, "remote_events", None)
        if get is None:
            return
        first = self._since_ms == 0
        stamp, events = await get(self._since_ms)
        self._since_ms = max(self._since_ms, stamp)
        if first:
            return   # presses from before we started watching aren't news
        for ev in events:
            key, long_, captured = ev.get("key", ""), bool(ev.get("long")), bool(ev.get("captured"))
            if captured and key == "BACK":
                if self.pending:
                    self.stay(by="remote")
                continue
            if long_ and self._on("shortcuts"):
                self._shortcut(key)
                continue
            if key in NAV_KEYS and now >= self.e.control.busy_until:
                self._keys.append(now)
        self._keys = [t for t in self._keys if now - t <= CHANNEL_KEYS_S]
        recent = sum(1 for t in self._keys if now - t <= KEY_WINDOW_S)
        if recent >= int(self._on("back_off_keys", 4)) and not self.e.decider.user.paused:
            self.back_off("you're using the remote")

    def _shortcut(self, key: str) -> None:
        e, u = self.e, self.e.decider.user
        if key == "PLAY_PAUSE":
            if u.paused:
                e.action("resume")
                self._banner("Auto is back on", 4)
            else:
                e.action("pause")
                self.backed_off = None
                self._banner("Auto paused · hold ▶❚❚ again to turn it back on", 6)
            e.broadcast()
        elif key == "FAST_FORWARD":
            ok, msg = e.action("skip")
            self._banner(msg if ok else "Nothing to skip", 4)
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
                self._banner("Auto is back on", 5)
                self.e.toast("Auto is back on: you've been on a game for a while", "info")
                self.e.broadcast()
        else:
            self._on_game_since = 0.0

    def _banner(self, text: str, seconds: float, capture_back: bool = False, **graphic) -> None:
        st = self.stick
        if st is None or st.kind not in ("agent", "relay") or not self.e.cfg.get("agent.overlay", True):
            return
        import asyncio
        asyncio.get_running_loop().create_task(st.overlay(text, seconds, capture_back=capture_back, **graphic))
