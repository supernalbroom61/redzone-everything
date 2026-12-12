"""Tuners: one class per streaming app (NavTuner covers most: see services.py for what each app calls things).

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

from redzone.tuners import prime_nav, screen_nav
from redzone.tuners.adb import Stick
from redzone.tuners.services import SERVICES, link_candidates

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
    link: str = ""         # the deep link that played (or was learned on screen): cached per game


STALE_S = 4.0          # a stick that never shows us the change: still playing this long after the link counts
PROMPT_FIRST_S = 2.0   # Pulse app: first look for "Who's watching" and friends (cheap to read there)
PROMPT_EVERY_S = 2.5   # ... and again this often while we wait


def landed(before: dict | None, now: dict, since_s: float, saw_gap: bool, stale_s: float = STALE_S) -> str:
    """Is the NEW stream playing? '' = not yet; otherwise how we know (it goes in the log).

    before: the playback report just before the link went out. since_s: seconds since then. saw_gap: a
    report since then showed the app not playing (it stopped to load the new channel)."""
    if now.get("state") != "playing":
        return ""
    if not before or before.get("state") not in ("playing", "paused") or before.get("pkg") != now.get("pkg"):
        return "started"                 # the app wasn't already playing: this is the new stream
    if saw_gap:
        return "reloaded"
    if before.get("title") and now.get("title") and before["title"] != now["title"]:
        return "new title"
    if before.get("state") == "paused":
        # The app was in the background (another streaming app was on) with the old stream: brought back by the
        # link, it plays that one again first, with a fresh playback state. Only a gap or a new title is the cut.
        return "assumed" if since_s >= stale_s else ""
    b_age, n_age = before.get("age_ms"), now.get("age_ms")
    # The app set a fresh playback state after our link (and doesn't refresh it all the time on its own).
    if isinstance(b_age, (int, float)) and isinstance(n_age, (int, float)) and b_age > 3000 \
            and n_age < since_s * 1000:
        return "new state"
    if since_s >= stale_s:
        return "assumed"                 # couldn't see the change; playing well after the link will do
    return ""


def is_gap(before: dict | None, now: dict) -> bool:
    """A report that shows the app stopped to load something new. Still paused, as it was in the background before
    the link, isn't one: that's the old stream not resumed yet."""
    if now.get("state") == "playing":
        return False
    return not (before and before.get("state") == "paused" and now.get("state") == "paused")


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

    async def _confirm(self, stick: Stick, pkg: str, steps: list[str], seen: dict | None = None,
                       game=None) -> bool:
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
            elif is_gap(before, pb):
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


class NavTuner(Tuner):
    """A streaming app where Pulse lands on the live game itself (Peacock, Paramount+, ESPN, NFL+, HBO Max, Fox
    One, Netflix, Apple TV; Prime below). ref is one of:
      - a link (pasted on the phone, learned last time, or an id that a known link format turns into one)
      - "find": no link, look for the game on screen (needs the game, and a stick that can read its screen)
      - a channel key this app carries ("redzone" in NFL+, "cbs" in Paramount+): find that channel's tile
    With a link: open it, then get past the profile picker and press Live (never "from beginning"). No link, or
    the link didn't play: find the game on screen (screen_nav). The link that played comes back in the result so
    the controller can cache it per game; the link format and the tab that worked are remembered here, so the
    next switch tries them first. What each app calls things: services.py."""
    confirm_timeout = 20.0
    timing: dict = {}             # screen_nav timings to override (tests make them instant)

    def __init__(self, key: str):
        self.svc = SERVICES[key]
        self.app = self.role = key
        self.base = self.svc.base
        self.good_format = 0      # which of the service's link templates played last
        self.tab_hint = ""        # which tab the last game was found under

    def links(self, ref: str) -> list[str]:
        cands = link_candidates(self.svc, ref)
        if len(cands) > 1 and 0 < self.good_format < len(cands):
            cands.insert(0, cands.pop(self.good_format))
        return cands

    def url(self, ref: str) -> str:
        cands = self.links(ref)
        return cands[0] if cands else ref

    def has_link(self, ref: str) -> bool:
        return bool(self.links(ref)) and ref not in self.svc.channels

    def _remember(self, ref: str, link: str) -> None:
        cands = link_candidates(self.svc, ref)
        if link in cands and len(cands) > 1:
            self.good_format = cands.index(link)

    async def _find(self, stick, pkg: str, game, **kw) -> screen_nav.NavResult:
        return await screen_nav.find_live(stick, pkg, game, svc=self.svc, **{**self.timing, **kw})

    async def _learn_link(self, stick, pkg: str) -> str:
        try:
            return await screen_nav.playing_link(stick, pkg, self.svc.learn) or ""
        except Exception:
            return ""

    async def tune(self, stick: Stick, ref: str, target: str, game=None) -> TuneResult:
        t0 = time.monotonic()
        channel = self.svc.channels.get(ref, ())
        if game is not None or channel:
            reader = await screen_nav.reader_for(stick)
            if reader is not None and reader is not stick and reader.packages.get(self.role):
                stick = reader     # the Pulse TV app drives the stick; adb on the same stick reads the screen
        pkg = stick.packages.get(self.role)
        if not pkg:
            return TuneResult(False, target, 0.0, [], f"{self.svc.name} app not found on {stick.name or stick.host}")
        readable = screen_nav.can_navigate(stick)
        can_find = readable and (game is not None or bool(channel))
        links = [] if channel else self.links(ref)     # Prime: its gti link even for "prime" (a Samsung opens it bare)
        steps: list[str] = []
        await stick.key("KEYCODE_WAKEUP")
        if links and (self.has_link(ref) or not can_find):
            before = await stick.playback(pkg) if readable or getattr(stick, "reports_media", False) else None
            if readable and (before or {}).get("state") in ("playing", "paused", "buffering") \
                    and not screen_nav.never_close(pkg):
                await stick.shell(f"am force-stop {pkg}", timeout=6)   # never mistake the old game for this one
                steps.append(f"closed {self.svc.name} (it was playing something else)")
                before = None
            # What the app was playing before the link (the Pulse TV app can't close it): the old game is never
            # taken for the new one, the same rule as a YouTube TV channel change (landed()).
            seen = {"before": before, "sent": time.monotonic(), "how": ""}
            tries = links[:2] if len(links) > 1 else links * 2
            for attempt, link in enumerate(tries, 1):
                r = await stick.view(link, pkg)
                steps.append(f"deep link #{attempt}: {('ok, ' + r.out[:80]) if r.ok else r.out[:80]}")
                if await self._confirm(stick, pkg, steps, seen, game=game):
                    self._remember(ref, link)
                    return TuneResult(True, target, time.monotonic() - t0, steps, link=link,
                                      how=seen["how"] or "playing")
                if any("blackout" in x for x in steps):
                    return TuneResult(False, target, time.monotonic() - t0, steps, "blacked out")
                if can_find and any("not the game" in x for x in steps[-3:]):
                    break          # the app opened somewhere else: look for the game from here
            if not can_find:
                return TuneResult(False, target, time.monotonic() - t0, steps, "video never started")
            steps.append("the game's link didn't play: looking for it on screen")
        elif not can_find:
            why = "no link for this game yet" + ("" if readable else " (paste it on the phone)")
            return TuneResult(False, target, 0.0, steps, why)
        else:
            steps.append("no link for this game: looking for it on screen")
        return await self._navigate(stick, pkg, target, game, channel, steps, t0)

    async def _navigate(self, stick, pkg, target, game, channel, steps, t0) -> TuneResult:
        kw = {"tab_first": self.tab_hint} if self.tab_hint else {}
        if channel:
            kw["channel"] = channel
        nav = await self._find(stick, pkg, game, **kw)
        steps = steps + nav.steps
        if not nav.ok:
            return TuneResult(False, target, time.monotonic() - t0, steps, nav.error)
        if nav.tab:
            self.tab_hint = nav.tab
        link = await self._learn_link(stick, pkg) if game is not None else ""
        if link:
            steps.append(f"learned the game's link {link}")
        return TuneResult(True, target, time.monotonic() - t0, steps, link=link)

    async def _confirm(self, stick: Stick, pkg: str, steps: list[str], seen: dict | None = None,
                       game=None) -> bool:
        """After a deep link: a stick that can read its screen gets past prompts by looking (and picks Live on
        purpose); anything else presses through the usual prompts blind."""
        if not screen_nav.can_navigate(stick):
            return await super()._confirm(stick, pkg, steps, seen)
        nav = await screen_nav.find_live(stick, pkg, game, svc=self.svc, linked=True,
                                         **{"timeout_s": self.confirm_timeout, **self.timing})
        steps.extend(nav.steps)
        if not nav.ok and nav.error and not nav.blackout:
            steps.append(nav.error)
        return nav.ok


class PrimeTuner(NavTuner):
    confirm_timeout = 25.0

    def __init__(self):
        super().__init__("prime")

    def url(self, ref: str) -> str:
        return f"https://app.primevideo.com/detail?gti={ref}"

    def links(self, ref: str) -> list[str]:
        return [self.url(ref)]

    def has_link(self, ref: str) -> bool:
        return ref.startswith("amzn1.")

    async def tune(self, stick: Stick, ref: str, target: str, game=None) -> TuneResult:
        """With the game's link (a gti): open it and press Watch Live. Without one, or if the link fails, a
        stick that can read its screen finds the game inside Prime (prime_nav). Anything else (a Samsung TV)
        just opens Prime, as before."""
        return await super().tune(stick, ref, target, game)

    async def _find(self, stick, pkg: str, game, **kw) -> screen_nav.NavResult:
        kw.pop("channel", None)
        return await prime_nav.find_live(stick, pkg, game, **{**self.timing, **kw})

    async def _navigate(self, stick, pkg, target, game, channel, steps, t0) -> TuneResult:
        res = await super()._navigate(stick, pkg, target, game, channel, steps, t0)
        if res.ok:
            try:
                res.gti = await prime_nav.playing_gti(stick, pkg) or ""
            except Exception:
                res.gti = ""
            if res.gti:
                res.link = self.url(res.gti)
                res.steps.append(f"learned the game's link {res.gti}")
        return res

    async def _learn_link(self, stick, pkg: str) -> str:
        return ""      # Prime's link is its gti (above)

    async def _confirm(self, stick: Stick, pkg: str, steps: list[str], seen: dict | None = None,
                       game=None) -> bool:
        if screen_nav.can_navigate(stick):
            return await super()._confirm(stick, pkg, steps, seen, game)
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
            elif is_gap(seen.get("before"), pb):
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
        return await Tuner._confirm(self, stick, pkg, steps, seen)


class EspnTuner(NavTuner):
    """ESPN, ESPN+ and the ESPN channels in the ESPN app. ref = the event's watch id (from ESPN's schedule),
    a channel key ("espn2"), or "find". Link formats are community-reported: the screen is the fallback."""

    def __init__(self):
        super().__init__("espn")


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


TUNERS: dict[str, Tuner] = {"youtubetv": YouTubeTVTuner(), "youtube": YouTubeTuner(), "prime": PrimeTuner(),
                            "espn": EspnTuner(), "peacock": NavTuner("peacock"), "paramount": NavTuner("paramount"),
                            "appletv": NavTuner("appletv"), "netflix": NavTuner("netflix"), "max": NavTuner("max"),
                            "foxone": NavTuner("foxone"), "nflplus": NavTuner("nflplus")}
