"""Tuners: one class per streaming app. Add ESPN or Fubo later by writing one more.

Every tune is: send the deep link -> clear any prompts -> confirm video is actually
playing (the stick's own playback report) -> retry once -> report how long it took.

"Playing" has to mean the NEW stream. When YouTube TV changes channel it is often still playing the old
one for a moment, so on a stick that reports media sessions (the Pulse app, adb) we only count it once we
see the change: a gap in playback, a new title, or a playback state the app set after our link went out.
A Samsung TV can't tell us any of that, so there an app on screen still counts as playing.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

from redzone.tuners import prime_nav
from redzone.tuners.adb import Stick

PROMPTS = {
    # on-screen text (lowercase)       -> keys that clear it
    "are you still watching": ["KEYCODE_DPAD_CENTER"],
    "still there": ["KEYCODE_DPAD_CENTER"],
    "continue watching": ["KEYCODE_DPAD_CENTER"],
    "who's watching": ["KEYCODE_DPAD_CENTER"],
    "choose a profile": ["KEYCODE_DPAD_CENTER"],
    "watch live": ["KEYCODE_DPAD_CENTER"],
    "watch from beginning": ["KEYCODE_DPAD_DOWN", "KEYCODE_DPAD_CENTER"],  # pick "live", not restart
}


@dataclass
class TuneResult:
    ok: bool
    target: str
    took: float
    steps: list[str] = field(default_factory=list)
    error: str = ""
    gti: str = ""          # Prime: the game's link, when one was learned while finding it on screen
    how: str = ""          # how we knew the new stream plays (see landed())


STALE_S = 4.0          # a stick that never shows us the change: still playing this long after the link counts
PROMPT_FIRST_S = 2.0   # Pulse app: first look for "Who's watching" and friends (cheap to read there)
PROMPT_EVERY_S = 2.5   # ... and again this often while we wait


def landed(before: dict | None, now: dict, since_s: float, saw_gap: bool, stale_s: float = STALE_S) -> str:
    """Is the NEW stream playing? '' = not yet; otherwise how we know (it goes in the log).

    before: the playback report just before the link went out. since_s: seconds since then. saw_gap: a
    report since then showed the app not playing (it stopped to load the new channel)."""
    if now.get("state") != "playing":
        return ""
    if not before or before.get("state") != "playing" or before.get("pkg") != now.get("pkg"):
        return "started"                 # the app wasn't already playing: this is the new stream
    if saw_gap:
        return "reloaded"
    if before.get("title") and now.get("title") and before["title"] != now["title"]:
        return "new title"
    b_age, n_age = before.get("age_ms"), now.get("age_ms")
    # The app set a fresh playback state after our link (and doesn't refresh it all the time on its own).
    if isinstance(b_age, (int, float)) and isinstance(n_age, (int, float)) and b_age > 3000 \
            and n_age < since_s * 1000:
        return "new state"
    if since_s >= stale_s:
        return "assumed"                 # couldn't see the change; playing well after the link will do
    return ""


class Tuner:
    app = ""
    role = ""
    confirm_timeout = 15.0

    def url(self, ref: str) -> str:
        raise NotImplementedError

    async def tune(self, stick: Stick, ref: str, target: str) -> TuneResult:
        t0 = time.monotonic()
        steps: list[str] = []
        pkg = stick.packages.get(self.role)
        if not pkg:
            return TuneResult(False, target, 0.0, steps, f"{self.app} app not found on {stick.name or stick.host}")
        await stick.key("KEYCODE_WAKEUP")
        # What was playing before the link, so the old channel is never taken for the new one.
        seen = {"before": await stick.playback(pkg) if getattr(stick, "reports_media", False) else None,
                "sent": time.monotonic(), "how": ""}
        for attempt in (1, 2):
            # The link goes to the running app (no restart, never closed first): it changes channel in place.
            r = await stick.view(self.url(ref), pkg)
            steps.append(f"deep link #{attempt}: {('ok, ' + r.out[:80]) if r.ok else r.out[:80]}")
            if await self._confirm(stick, pkg, steps, seen):
                return TuneResult(True, target, time.monotonic() - t0, steps, how=seen["how"] or "playing")
        return TuneResult(False, target, time.monotonic() - t0, steps, "video never started")

    async def _confirm(self, stick: Stick, pkg: str, steps: list[str], seen: dict | None = None) -> bool:
        """seen: {before, sent, how} from tune(); how is filled in when the new stream plays."""
        start = time.monotonic()
        deadline = start + self.confirm_timeout
        watch = getattr(stick, "reports_media", False)
        seen = seen if seen is not None else {}
        before, sent = seen.get("before"), seen.get("sent", start)
        poll = float(getattr(stick, "poll_s", 1.0))
        # The Pulse app reads the screen in a blink: look for prompts early and keep looking. adb's screen dump
        # is slow and a Samsung can't read its screen, so they look once, as before.
        fast = getattr(stick, "kind", "") == "agent"
        next_text = start + (PROMPT_FIRST_S if fast else 4.0)
        saw_gap = bool(seen.get("gap"))
        while time.monotonic() < deadline:
            pb = await stick.playback(pkg)
            if pb["state"] == "playing":
                how = landed(before, pb, time.monotonic() - sent, saw_gap) if watch else "playing"
                if how:
                    seen["how"] = how
                    steps.append(f"playing ({how}, confirmed by stick) after {time.monotonic() - sent:.1f}s")
                    return True
            else:
                saw_gap = True
            if next_text is not None and time.monotonic() >= next_text:
                next_text = time.monotonic() + PROMPT_EVERY_S if fast else None
                text = (await stick.screen_text()).lower()
                for prompt, keys in PROMPTS.items():
                    if prompt in text:
                        steps.append(f"cleared prompt: {prompt}")
                        await stick.key(*keys)
                        break
            await asyncio.sleep(poll)
        return False


class YouTubeTVTuner(Tuner):
    app = "youtubetv"
    role = "youtubetv"

    def url(self, ref: str) -> str:
        return f"https://tv.youtube.com/watch/{ref}"


class PrimeTuner(Tuner):
    app = "prime"
    role = "prime"
    confirm_timeout = 25.0

    def url(self, ref: str) -> str:
        return f"https://app.primevideo.com/detail?gti={ref}"

    async def tune(self, stick: Stick, ref: str, target: str, game=None) -> TuneResult:
        """With the game's link (a gti): open it and press Watch Live. Without one, or if the link fails, a
        stick that can read its screen finds the game inside Prime (prime_nav). Anything else (a Samsung TV)
        just opens Prime, as before."""
        has_link = ref.startswith("amzn1.")
        reader = await prime_nav.reader_for(stick) if game is not None else None
        if reader is not None and reader is not stick and reader.packages.get(self.role):
            stick = reader     # the Pulse TV app drives the stick; adb on the same stick reads Prime's screen
        nav = game is not None and prime_nav.can_navigate(stick) and bool(stick.packages.get(self.role))
        if has_link or not nav:
            res = await super().tune(stick, ref, target)
            if res.ok or not nav or any("blackout" in s for s in res.steps):
                return res
            steps = res.steps + ["the game's link didn't play: looking for it on screen"]
        else:
            steps = ["no link for this game: looking for it on screen"]
        return await self._navigate(stick, target, game, steps)

    async def _navigate(self, stick: Stick, target: str, game, steps: list[str]) -> TuneResult:
        t0 = time.monotonic()
        pkg = stick.packages[self.role]
        await stick.key("KEYCODE_WAKEUP")
        nav = await prime_nav.find_live(stick, pkg, game)
        steps = steps + nav.steps
        if not nav.ok:
            return TuneResult(False, target, time.monotonic() - t0, steps, nav.error)
        gti = ""
        try:
            gti = await prime_nav.playing_gti(stick, pkg) or ""
        except Exception:
            pass
        if gti:
            steps.append(f"learned the game's link {gti}")
        return TuneResult(True, target, time.monotonic() - t0, steps, gti=gti)

    async def _confirm(self, stick: Stick, pkg: str, steps: list[str], seen: dict | None = None) -> bool:
        # Prime opens a detail page; press through profile picker and "Watch Live".
        seen = seen if seen is not None else {}
        watch = getattr(stick, "reports_media", False)
        for _ in range(3):
            await asyncio.sleep(3.0)
            pb = await stick.playback(pkg)
            if pb["state"] == "playing":
                how = landed(seen.get("before"), pb, time.monotonic() - seen.get("sent", time.monotonic()),
                             seen.get("gap", False)) if watch else "playing"
                if how:
                    seen["how"] = how
                    steps.append(f"playing ({how})" if watch else "playing")
                    return True
            else:
                seen["gap"] = True
            text = (await stick.screen_text()).lower()
            if "regional restriction" in text or "not available in your location" in text or "blackout" in text:
                steps.append("blackout: this game isn't available in your area on Prime")
                return False
            pressed = False
            for prompt, keys in PROMPTS.items():
                if prompt in text:
                    steps.append(f"pressed through: {prompt}")
                    await stick.key(*keys)
                    pressed = True
                    break
            if not pressed and re.search(r"\blive\b", text):
                steps.append("pressed the focused Live button")
                await stick.key("KEYCODE_DPAD_CENTER")
        return await super()._confirm(stick, pkg, steps, seen)


class EspnTuner(Tuner):
    """ESPN+ events in the ESPN app (experimental: verify on the stick first)."""
    app = "espn"
    role = "espn"
    confirm_timeout = 20.0

    def url(self, ref: str) -> str:
        return f"https://www.espn.com/watch/player/_/id/{ref}"


class LinkTuner(Tuner):
    """A streaming app opened on the game's own web link (pasted on the phone), which the app claims.
    Experimental: Peacock, Paramount+ and Apple TV don't document their deep links; verify on the stick."""
    confirm_timeout = 25.0

    def __init__(self, app: str, base: str):
        self.app = self.role = app
        self.base = base

    def url(self, ref: str) -> str:
        return ref if ref.startswith("http") else f"{self.base}/{ref.lstrip('/')}"


class YouTubeTuner(Tuner):
    """A highlight clip in the regular YouTube app (ref = the video ID)."""
    app = "youtube"
    role = "youtube"
    confirm_timeout = 12.0

    def url(self, ref: str) -> str:
        return f"https://www.youtube.com/watch?v={ref}"

    async def tune(self, stick: Stick, ref: str, target: str) -> TuneResult:
        if not stick.packages.get(self.role) and hasattr(stick, "identify"):
            await stick.identify()      # older setups saved only YouTube TV and Prime
        return await super().tune(stick, ref, target)


TUNERS: dict[str, Tuner] = {"youtubetv": YouTubeTVTuner(), "youtube": YouTubeTuner(), "prime": PrimeTuner(), "espn": EspnTuner(),
                            "peacock": LinkTuner("peacock", "https://www.peacocktv.com"),
                            "paramount": LinkTuner("paramount", "https://www.paramountplus.com"),
                            "appletv": LinkTuner("appletv", "https://tv.apple.com")}
