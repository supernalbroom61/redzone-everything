"""Drive a Samsung smart TV's own apps (YouTube TV, Prime Video) with no stick plugged in.

The computer running RedZone talks to the TV over your home Wi-Fi:
  - launch an app, with a deep link where the app takes one (websocket on port 8002; the TV asks you
    to "Allow" RedZone once, and the token is saved in data/tv_token.txt)
  - press remote keys (same websocket)
  - see which app is on screen (REST on port 8001: /api/v2/applications/<id> says running/visible)

Same surface as tuners.adb.Stick, so the tuners and the controller don't care which one they drive.

What a Samsung can't do (Tizen doesn't let other devices see this): banners over the video, read your
remote presses, report what a video is playing or whether it's paused. So:
  - playback() is "playing" when the app is on screen: a tune is confirmed by the app opening, not the video
  - heads-up and Stay are on the phone only; back-off works on "you opened another app / went home"

Which deep-link format each app accepts on YOUR TV is found by scripts/samsung_probe.py and saved in
data/devices.json ("deeplink": {"youtubetv": "path+close", "prime": "none+rest"}; see view()).
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import httpx

from redzone.tuners.adb import RunResult

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent.parent
TOKEN_FILE = ROOT / "data" / "tv_token.txt"

# Tizen app IDs. Several apps have more than one (older and newer TVs); the probe keeps the installed one.
TIZEN_APPS: dict[str, list[str]] = {
    "youtubetv": ["PvWgqxV3Xa.YouTubeTV"],
    "prime": ["3201512006785", "org.tizen.ignition", "3201910019365"],
    "youtube": ["111299001912"],
    "espn": ["3201708014618"],
    "peacock": ["3202006020991"],
    "paramount": ["3201710015037"],
    "appletv": ["3201807016597"],
}
OTHER_APPS: dict[str, str] = {   # apps that aren't games: opening one means you're using the TV
    "3201907018807": "Netflix", "11101200001": "Netflix", "3201901017640": "Disney+",
    "3201601007625": "Hulu", "3202301029760": "Max", "3201601007230": "Max", "3201606009684": "Spotify",
    "3201512006963": "Plex", "org.tizen.browser": "the web browser",
}
# How to open each app when devices.json says nothing for it (the plain YouTube app takes "v=<id>" over DIAL).
ROLE_STYLE = {"youtube": "v+dial:YouTube"}
DIAL_ORIGINS = {"YouTube": ["https://www.youtube.com", "", "package:com.google.android.youtube"]}
PICKER_ROLES = {"youtubetv", "prime"}   # ask "Who's watching?" from closed; "youtube" too if picker_youtube
OK_AGAIN_ROLES = {"youtubetv", "youtube"}  # roles that may get a second OK (picker_ok_again_s, off by default)
SAMSUNG_HOME = "samsung.home"    # what foreground() says when no known app is on screen

# Fire TV key names (what the tuners and the phone send) -> Samsung remote keys.
KEYMAP = {
    "KEYCODE_DPAD_UP": "KEY_UP", "KEYCODE_DPAD_DOWN": "KEY_DOWN", "KEYCODE_DPAD_LEFT": "KEY_LEFT",
    "KEYCODE_DPAD_RIGHT": "KEY_RIGHT", "KEYCODE_DPAD_CENTER": "KEY_ENTER", "KEYCODE_ENTER": "KEY_ENTER",
    "KEYCODE_BACK": "KEY_RETURN", "KEYCODE_HOME": "KEY_HOME", "KEYCODE_MENU": "KEY_MENU",
    "KEYCODE_MEDIA_PLAY_PAUSE": "KEY_PLAY", "KEYCODE_MEDIA_PLAY": "KEY_PLAY", "KEYCODE_MEDIA_PAUSE": "KEY_PAUSE",
    "KEYCODE_MEDIA_REWIND": "KEY_REWIND", "KEYCODE_MEDIA_FAST_FORWARD": "KEY_FF",
    "KEYCODE_VOLUME_UP": "KEY_VOLUP", "KEYCODE_VOLUME_DOWN": "KEY_VOLDOWN", "KEYCODE_VOLUME_MUTE": "KEY_MUTE",
    "KEYCODE_WAKEUP": None,   # a TV that's off has no Wi-Fi to hear it; turn it on with its own remote
}


def deep_link_meta(style: str, url: str) -> str | None:
    """The meta_tag to send for a deep link, by the style the probe found works. None = just open the app."""
    if style == "url":
        return url
    p = urlparse(url)
    if style == "path":
        return p.path.lstrip("/") + (f"?{p.query}" if p.query else "")
    if style == "v":
        code = p.path.rstrip("/").rsplit("/", 1)[-1]
        if "gti=" in p.query:
            code = p.query.split("gti=", 1)[1].split("&", 1)[0]
        return f"v={code}"
    return None


@dataclass
class SamsungStick:
    host: str                       # the TV's IP
    name: str = ""
    model: str = ""
    os: str = "Tizen"
    packages: dict[str, str] = field(default_factory=dict)    # role -> Tizen app ID
    deeplink: dict[str, str] = field(default_factory=dict)    # role -> url | path | v | none
    state: str = "unknown"          # connected | offline | unauthorized | unknown
    last_ok: float = 0.0
    kind: str = "samsung"
    perms: dict = field(default_factory=dict)
    picker_ok_s: float = 9.0        # after opening YouTube TV from closed, wait this long then press OK (0 = never).
                                    # The page waits for us, so late is safe; early misses it and the app sits there.
    picker_extra_s: float = 3.0     # ...and this much longer when another app (Prime) had to be closed first
    prime_ok_s: float = 11.0        # the same for Prime's profile page (Prime starts slower)
    picker_ok_again_s: float = 0.0  # YouTube: press OK once more this long after (off: on a playing video it pauses)
    dial_restart: bool = True       # DIAL channel jumps: close the app first if it's open (an open app ignores them)
    dial_body: str = ""             # DIAL body template, "{code}" = the channel code (default "v={code}")
    dial_origin: str = ""           # the Origin header this TV's DIAL accepts (found by samsung_keys_test.py)
    token_file: Path = TOKEN_FILE
    picker_youtube: bool = False    # the plain YouTube app shows "Who's watching?" too: press OK after it starts
    can_rewind: bool = False        # rewinding live YouTube TV with the remote keys, once the switch test saw it work:
                                    # then a missed play is replayed on its own game's stream (switch there, rewind)
    rewind_key: str = "KEY_LEFT"    # the key that jumps back in YouTube TV (the test tries Left, then Rewind)
    rewind_step_s: float = 10.0     # how far back one press goes (the test asks you)
    rewind_play: bool = True        # press Play after rewinding: YouTube TV can sit paused on the scrubber
    dial_origins_ok: dict = field(default_factory=dict)
    resume: bool = False            # keep other apps open behind, and going back to what an app was showing just
                                    # brings it to the front (about 3 s instead of a 15-20 s restart). Turned on by the
                                    # phone's "Faster switching" test once you've seen it work on your TV.
    resume_after_clip: bool = True  # coming back from a highlight clip (YouTube TV left open behind it) is always a
                                    # quick resume, checked on screen, with a fresh start if the TV doesn't show it
    resume_check_s: float = 2.5     # how long a resume gets to show the app before we start it fresh instead
    _showing: dict[str, str] = field(default_factory=dict)  # app ID -> the link it was last opened on
    cast: bool = False              # change channel inside an open YouTube TV over the cast link (see lounge.py);
                                    # on the S90C YouTube takes the command but the TV ignores it, so it's off
                                    # unless the switch test sees it work ("lounge_ok" in devices.json)
    cast_ok: bool = False           # the cast test saw it work here: then an open YouTube TV is never restarted
    cast_theme: str = "cl"
    _lounge: object = None
    _last_role: str = ""            # the role of the app we last opened (a "youtube" clip, a game channel...)
    close_wait_s: float = 1.5       # after asking an app to close, wait this long before checking it did
    last_resumed: float = 0.0       # when the last switch was a quick resume (for the phone's test)
    ws_idle_s: float = 3.0          # reconnect before sending if the websocket sat idle this long
    _ws: object = None
    _ws_last: float = 0.0
    _next_retry: float = 0.0
    _backoff: float = 10.0
    _launched: dict[str, float] = field(default_factory=dict)  # app ID -> when we opened it
    _visible_ok: bool | None = None  # does this TV report "visible"? (some firmware always says False)

    @property
    def controllable(self) -> bool:
        return self.state == "connected"

    # --- plumbing ------------------------------------------------------------------

    def _remote(self):
        if self._ws is None:
            from samsungtvws import SamsungTVWS
            self.token_file.parent.mkdir(parents=True, exist_ok=True)
            self._ws = SamsungTVWS(host=self.host, port=8002, token_file=str(self.token_file),
                                   name="Pulse", timeout=8)
        return self._ws

    def _drop_ws(self) -> None:
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass
        self._ws = None

    async def _ws_call(self, fn, timeout: float = 15.0):
        """Run fn(client) on the websocket. The TV drops idle connections, and a key sent on a dropped one
        can vanish without an error, so a connection idle for more than a few seconds is replaced first."""
        if self._ws is not None and time.monotonic() - self._ws_last > self.ws_idle_s:
            self._drop_ws()
        for attempt in (1, 2):
            try:
                out = await asyncio.wait_for(asyncio.to_thread(fn, self._remote()), timeout)
                self._ws_last = time.monotonic()
                return out
            except Exception as e:
                log.debug("samsung %s websocket failed: %s", self.host, e)
                try:
                    if self._ws is not None:
                        self._ws.close()
                except Exception:
                    pass
                self._ws = None
                if "unauthorized" in type(e).__name__.lower() or "unauthorized" in str(e).lower():
                    self.state = "unauthorized"
                    raise
                if attempt == 2:
                    raise

    async def pair(self, wait_s: float = 45.0) -> bool:
        """Open the websocket and wait while the TV asks you to Allow RedZone. Saves the token."""
        from samsungtvws import SamsungTVWS
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        tv = SamsungTVWS(host=self.host, port=8002, token_file=str(self.token_file),
                         name="Pulse", timeout=wait_s)
        try:
            await asyncio.wait_for(asyncio.to_thread(tv.open), wait_s + 5)
        except Exception as e:
            log.info("samsung pairing failed: %s", e)
            if "unauthorized" in type(e).__name__.lower():
                self.state = "unauthorized"
            return False
        finally:
            try:
                tv.close()
            except Exception:
                pass
        self.state = "connected"
        return True

    async def _rest(self, method: str, path: str, timeout: float = 4.0) -> dict | None:
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as c:
                r = await c.request(method, f"http://{self.host}:8001{path}")
        except (httpx.HTTPError, OSError):
            return None
        if r.status_code != 200:
            return {"_status": r.status_code}
        self.last_ok = time.time()
        try:
            d = r.json()
        except ValueError:
            return {}
        return d if isinstance(d, dict) else {"_value": d}   # some TVs answer a launch with plain true

    async def dial(self, name: str, body: str = "", origin: str | None = None) -> int | None:
        """Start an app the way a phone does (DIAL, port 8080). Returns the HTTP status (201 = started)."""
        headers = {"Content-Type": "text/plain; charset=utf-8"}
        o = self.dial_origin if origin is None else origin
        if o:
            headers["Origin"] = o
        try:
            async with httpx.AsyncClient(timeout=6, trust_env=False) as c:
                r = await c.post(f"http://{self.host}:8080/ws/apps/{name}", content=body.encode(), headers=headers)
            return r.status_code
        except (httpx.HTTPError, OSError):
            return None

    async def dial_info(self, name: str) -> str:
        """What the TV's DIAL server says about an app (state, options), as text."""
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
                r = await c.get(f"http://{self.host}:8080/ws/apps/{name}")
            return f"HTTP {r.status_code} {r.text[:400]}"
        except (httpx.HTTPError, OSError) as e:
            return f"no answer: {e}"

    async def app_status(self, app_id: str) -> dict | None:
        """{"running": bool, "visible": bool} or None if the app isn't installed / the TV didn't answer."""
        d = await self._rest("GET", f"/api/v2/applications/{app_id}")
        if not d or "_status" in d:
            return None
        if d.get("visible"):
            self._visible_ok = True     # this TV does say what's on screen
        return d

    # --- same surface as adb.Stick ----------------------------------------------------

    async def connect(self) -> bool:
        now = time.time()
        if now < self._next_retry:
            return self.state == "connected"
        d = await self._rest("GET", "/api/v2/", timeout=3)
        dev = (d or {}).get("device") if d else None
        if dev:
            self.name = self.name or dev.get("name") or "Samsung TV"
            self.model = dev.get("modelName") or self.model
            if dev.get("PowerState", "on") not in ("on", None):
                self.state = "offline"   # standby: answers REST but can't open apps
            else:
                self.state = "connected" if self.state != "unauthorized" else "unauthorized"
                self._backoff = 10.0
                return self.state == "connected"
        else:
            self.state = "offline"
        self._next_retry = now + self._backoff
        self._backoff = min(60.0, self._backoff * 2)
        return False

    async def identify(self) -> None:
        """Find which of the known app IDs are installed (keeps any already saved)."""
        for role, ids in TIZEN_APPS.items():
            if self.packages.get(role):
                continue
            for app_id in ids:
                if await self.app_status(app_id) is not None:
                    self.packages[role] = app_id
                    break

    async def run(self, *args: str, timeout: float = 8.0) -> RunResult:
        return RunResult(False, "a Samsung TV doesn't run shell commands", 0.0)

    async def shell(self, cmd: str, timeout: float = 8.0) -> RunResult:
        return RunResult(False, "a Samsung TV doesn't run shell commands", 0.0)

    async def foreground(self) -> str:
        """The Tizen app ID on screen, SAMSUNG_HOME if none of the apps we know is, "" if we can't tell."""
        ids = list(dict.fromkeys(list(self.packages.values()) + list(OTHER_APPS)))
        statuses = await asyncio.gather(*(self.app_status(i) for i in ids))
        if all(s is None for s in statuses) and self.state != "connected":
            return ""
        seen = {i: s for i, s in zip(ids, statuses) if s}
        if any(s.get("visible") for s in seen.values()):
            self._visible_ok = True
        if not self._visible_ok:
            return ""    # this TV never says "visible": don't guess, or Auto would back off for nothing
        for i, s in seen.items():
            if s.get("visible"):
                return i
        return SAMSUNG_HOME

    async def playback(self, package: str | None = None) -> dict:
        """The TV can't tell us about the video itself: an app on screen counts as playing."""
        if not package:
            fg = await self.foreground()
            return {"state": "none", "pkg": fg or None, "position": None}
        s = await self.app_status(package)
        if not s:
            return {"state": "none", "pkg": None, "position": None}
        visible = s.get("visible")
        if visible is False and s.get("running") and time.time() - self._launched.get(package, 0) < 60 \
                and self._visible_ok and not await self._other_visible(package):
            # Brought to the front from behind another app, this TV can go on saying "not visible"
            # though it's on screen. Running, just brought up by us, and nothing else on screen: it's playing.
            visible = True
        if visible is None or (visible is False and not self._visible_ok):
            # firmware that doesn't report visibility: running and opened by us in the last minute will do
            visible = s.get("running") and time.time() - self._launched.get(package, 0) < 60
        return {"state": "playing" if visible else "none", "pkg": package if visible else None, "position": None}

    async def _other_visible(self, package: str) -> bool:
        others = [p for p in dict.fromkeys(list(self.packages.values()) + list(OTHER_APPS)) if p and p != package]
        statuses = await asyncio.gather(*(self.app_status(p) for p in others))
        return any((st or {}).get("visible") for st in statuses)

    async def screen_text(self) -> str:
        return ""

    async def hdmi_port(self) -> str | None:
        return None

    async def key(self, *codes: str) -> None:
        keys = [k for k in (KEYMAP.get(c, c if c.startswith("KEY_") else None) for c in codes) if k]
        if not keys:
            return

        def send(tv):
            for k in keys:
                tv.send_key(k)
                time.sleep(0.25)
        try:
            await self._ws_call(send)
        except Exception:
            pass

    async def close_app(self, app_id: str) -> bool:
        """Ask the TV to close an app (so the next deep link starts it fresh). False if it's still running."""
        await self._rest("DELETE", f"/api/v2/applications/{app_id}", timeout=6)
        self._showing.pop(app_id, None)
        await asyncio.sleep(self.close_wait_s)
        st = await self.app_status(app_id)
        return not (st or {}).get("running")

    async def view(self, url: str, package: str, style: str | None = None) -> RunResult:
        """Open the app (see _open), then get past YouTube's "Who's watching?" page: with several Google accounts
        on the TV it shows whenever the app starts from closed, with the last-used account highlighted, so
        pressing OK picks that one. If the app was already open there's no such page, and nothing is pressed."""
        role = next((r for r, p in self.packages.items() if p == package), "")
        style = style or self.deeplink.get(role) or ROLE_STYLE.get(role, "url")
        tokens = style.split("+")
        picker = (role in PICKER_ROLES or (role == "youtube" and self.picker_youtube)) and self.picker_ok_s > 0
        from_clip = self._last_role == "youtube" and role != "youtube"
        self._last_role = role
        keep = self._keeps(package)
        if (keep or (self.resume_after_clip and from_clip)) and self._showing.get(package) == url:
            r = await self._resume(package)     # still open on this channel: just bring it to the front
            if r is not None:
                return r
        was_open = False
        if ("close" not in tokens or (role == "youtubetv" and self.cast)) and (picker or self.dial_restart):
            was_open = bool((await self.app_status(package) or {}).get("running"))
        if was_open and role == "youtubetv" and self.cast and tokens[0] != "none":
            # YouTube TV is open: change the channel inside it, like a phone casting. No close, no restart.
            r = await self._cast_channel(url, package)
            if r is not None:
                return r
        if was_open and self.dial_restart and any(t.startswith("dial:") for t in tokens) and tokens[0] != "none":
            # The cast link isn't working on this TV (yet): a channel sent to the open app over DIAL is
            # ignored, but a fresh start takes it.
            if await self.close_app(package):
                was_open = False
        others_closed = 0
        if picker and not was_open:
            # Coming from another app (say Prime), YouTube TV loads slower and the OK can land before the
            # account page is up: wait longer. YouTube TV (and, with quick resume, every app) is left open
            # behind, so going back to it is quick; other apps are closed so this one starts the same way.
            others = [p for p in dict.fromkeys(self.packages.values()) if p and p != package]
            statuses = await asyncio.gather(*(self.app_status(p) for p in others))
            for p, st in zip(others, statuses):
                if (st or {}).get("running"):
                    if not self._keeps(p):
                        await self.close_app(p)
                    others_closed += 1
        r = await self._open(url, package, style)
        if r.ok:
            self._showing[package] = url
        if r.ok and picker and not was_open:
            base = self.prime_ok_s if role == "prime" else self.picker_ok_s
            wait = base + (self.picker_extra_s if others_closed else 0.0)
            await asyncio.sleep(wait)
            await self.key("KEY_ENTER")
            if role in OK_AGAIN_ROLES and self.picker_ok_again_s > 0:
                await asyncio.sleep(self.picker_ok_again_s)
                await self.key("KEY_ENTER")
                wait += self.picker_ok_again_s
            r = RunResult(True, r.out + "; picked the last-used account", r.took + wait)
        return r

    def _keeps(self, package: str) -> bool:
        """Is this app left open behind others (and brought back instead of restarted)? YouTube TV always is
        (coming back is a quick bring-to-front); every app is with quick resume on."""
        return self.resume or package == self.packages.get("youtubetv")

    @staticmethod
    def _code(url: str) -> str:
        u = urlparse(url)
        return u.query.split("v=", 1)[1].split("&", 1)[0] if "v=" in u.query else u.path.rstrip("/").rsplit("/", 1)[-1]

    async def _cast(self, code: str) -> bool:
        from redzone.tuners.lounge import Lounge
        if self._lounge is None:
            self._lounge = Lounge(self.host, "YouTubeTV", theme=self.cast_theme)
        return await self._lounge.play(code)

    async def _cast_channel(self, url: str, package: str) -> RunResult | None:
        """Change channel in the open YouTube TV. None = the cast link didn't work and it's not known to work
        here, so the caller may restart the app instead."""
        t0 = time.monotonic()
        st = await self.app_status(package) or {}
        if not st.get("visible"):
            await self._rest("POST", f"/api/v2/applications/{package}", timeout=6)   # to the front, no restart
        if await self._cast(self._code(url)):
            self._showing[package] = url
            self._launched[package] = time.time()
            self.last_resumed = time.time()
            return RunResult(True, "changed channel in the open YouTube TV", time.monotonic() - t0)
        err = getattr(self._lounge, "last_error", "") or "the cast link didn't answer"
        log.info("samsung cast failed: %s", err)
        if self.cast_ok:
            return RunResult(False, f"couldn't change channel in the open YouTube TV: {err}", time.monotonic() - t0)
        return None

    async def _resume(self, package: str) -> RunResult | None:
        """Bring an app that's still open behind back to the front, on what it was showing. None = it isn't open."""
        t0 = time.monotonic()
        st = await self.app_status(package)
        if not (st or {}).get("running"):
            self._showing.pop(package, None)
            return None
        d = await self._rest("POST", f"/api/v2/applications/{package}", timeout=6)
        if d is None or "_status" in d:
            return None
        if not await self._shows(package):
            log.info("samsung: %s didn't come to the front, starting it fresh", package)
            return None
        self._launched[package] = time.time()
        self.last_resumed = time.time()
        return RunResult(True, "resumed (it was still open behind)", time.monotonic() - t0)

    async def _shows(self, package: str) -> bool:
        """After a resume: is the app on screen? A TV that never reports what's on screen is taken at its word."""
        end = time.monotonic() + self.resume_check_s
        while True:
            st = await self.app_status(package) or {}
            if st.get("visible"):
                return True
            if time.monotonic() >= end:
                return not self._visible_ok
            await asyncio.sleep(0.2)

    async def _open(self, url: str, package: str, style: str | None = None) -> RunResult:
        """Open the app on this link. style is what the probe found works on this TV, tokens joined by "+":
        the link format (url | path | v | none), then optionally "close" (close the app first: some TVs ignore
        a link sent to an app that's already open) or "home" (press Home first), and for "none" the way to
        open the app: rest | deep | native."""
        t0 = time.monotonic()
        role = next((r for r, p in self.packages.items() if p == package), "")
        style = style or self.deeplink.get(role) or ROLE_STYLE.get(role, "url")
        tokens = style.split("+")
        meta = deep_link_meta(tokens[0], url)
        if meta is None and role == "youtubetv" and not any(t.startswith("dial:") for t in tokens):
            # the probe found this TV can't jump to a channel: don't pretend we switched
            return RunResult(False, "this TV can't jump YouTube TV channels (see scripts/samsung_probe.py)",
                             time.monotonic() - t0)
        if "close" in tokens:
            await self.close_app(package)
        elif "home" in tokens:
            await self.key("KEY_HOME")
            await asyncio.sleep(1.5)
        opener = next((t for t in tokens[1:] if t in ("rest", "deep", "native", "start") or t.startswith("dial:")), "rest")
        if opener.startswith("dial:"):
            # DIAL: the app's own launch link; for YouTube-style apps the body "v=<code>" picks the video
            u = urlparse(url)
            code = u.query.split("v=", 1)[1].split("&", 1)[0] if "v=" in u.query else u.path.rstrip("/").rsplit("/", 1)[-1]
            name = opener[5:]
            tmpl = self.dial_body if (self.dial_body and name == "YouTubeTV") else "v={code}"
            body = tmpl.format(code=code) if tokens[0] != "none" else ""
            if name in DIAL_ORIGINS:
                origins = ([self.dial_origins_ok[name]] if name in self.dial_origins_ok else []) + DIAL_ORIGINS[name]
                status = None
                for o in dict.fromkeys(origins):
                    status = await self.dial(name, body, origin=o)
                    if status in (200, 201):
                        self.dial_origins_ok[name] = o
                        break
            else:
                status = await self.dial(name, body)
            if status not in (200, 201):
                return RunResult(False, f"DIAL {opener[5:]} answered {status}", time.monotonic() - t0)
            self._launched[package] = time.time()
            return RunResult(True, f"launched {style}", time.monotonic() - t0)
        try:
            if opener == "start":
                await self._ws_call(lambda tv: tv.send_command({"method": "ms.application.start",
                                                                "params": {"id": package}}))
            elif meta:
                await self._ws_call(lambda tv: tv.run_app(package, "DEEP_LINK", meta))
            elif opener == "deep":
                await self._ws_call(lambda tv: tv.run_app(package, "DEEP_LINK", ""))
            elif opener == "native":
                await self._ws_call(lambda tv: tv.run_app(package, "NATIVE_LAUNCH", ""))
            else:
                raise RuntimeError("open over REST")
        except Exception as e:
            # REST opens the app too (no link); it's also the fallback when the websocket refuses
            d = await self._rest("POST", f"/api/v2/applications/{package}", timeout=6)
            if d is None or "_status" in d:
                return RunResult(False, f"couldn't open the app: {e}", time.monotonic() - t0)
            self._launched[package] = time.time()
            return RunResult(True, "opened the app" + (" (no deep link)" if meta else ""), time.monotonic() - t0)
        self._launched[package] = time.time()
        return RunResult(True, f"launched {style}", time.monotonic() - t0)

    async def seek_back(self, seconds: float, key: str, step_s: float) -> bool:
        """Jump back in the live stream with this TV's own rewind key and step (found by the switch test)."""
        step = self.rewind_step_s or step_s
        presses = max(1, int(-(-seconds // max(step, 1))))     # round up: start just before the play
        await self.key(*[self.rewind_key or "KEY_LEFT"] * min(presses, 18))
        if self.rewind_play:
            await asyncio.sleep(0.8)
            await self.key("KEY_PLAY")
        return True

    async def cec_wake(self) -> bool:
        return False

    async def overlay(self, text: str, seconds: float = 8.0, capture_back: bool = False) -> bool:
        return False    # Tizen has no way for another device to draw over the video

    async def remote_events(self, since_ms: int = 0) -> tuple[int, list[dict]]:
        return since_ms, []
