"""A pretend living room for end-to-end tests: a Fire TV stick running the Pulse TV app, and a clock that
runs a whole Sunday window in a blink.

  VirtualLoop   an asyncio loop on a pretend clock: sleeping 30 s takes no time, and time.time() /
                time.monotonic() follow the same clock (see `virtual_time`), so the engine's loops, the
                tuners' polling and the graphics' hold times all run exactly as they would, only faster
  PulseTV       the Pulse TV app's HTTP API (android/.../Router.kt) behind httpx.MockTransport. It plays
                streams like the real apps do: YouTube TV keeps the old channel a moment after a link,
                buffers, then plays the new one; an app in the background resumes its old stream first;
                rewinds and jumps back to live; the media session's id lags its title. Graphics follow the
                same rules as the app's own rundown (Graphics.kt Program). Every request, every picture
                change and every graphic is recorded with its time, so a test can ask what the viewer saw
                at any moment. The clip box (POST /clip, /clip/stop, GET /clip) plays like the app's
                (ClipBox.kt ClipMachine): loading, playing after `clip_load_s`, ended at dur_s, error on a
                link in `clip_fail` (after `clip_fail_s`); `clip_at(t)` says which clip showed when.

Nothing here talks to a network or a real stick.
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx

BASE = 1_765_000_000.0    # the pretend wall clock at virtual 0


# ---------------------------------------------------------------- the clock

class _Selector:
    """Real selector, but waiting for a timer just moves the pretend clock to it."""

    def __init__(self, loop, real):
        self.loop, self.real = loop, real

    def select(self, timeout=None):
        ev = self.real.select(0)
        if ev or timeout == 0:
            return ev
        if timeout is None:
            raise RuntimeError("nothing scheduled and nothing to wait for: the test would hang")
        self.loop.vt += timeout
        return []

    def __getattr__(self, k):
        return getattr(self.real, k)


class VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        super().__init__()
        self.vt = 0.0
        self._selector = _Selector(self, self._selector)

    def time(self) -> float:
        return self.vt


@contextmanager
def virtual_time(monkeypatch):
    """A VirtualLoop, with time.time()/time.monotonic() on its clock for everything that imports time."""
    loop = VirtualLoop()
    monkeypatch.setattr(time, "time", lambda: BASE + loop.vt)
    monkeypatch.setattr(time, "monotonic", lambda: loop.vt)
    try:
        yield loop
    finally:
        loop.close()


# ---------------------------------------------------------------- graphics, as the app draws them

@dataclass
class Frame:
    bumper: dict | None = None
    dim: bool = False
    replay: dict | None = None
    scorebug: dict | None = None
    headsup: dict | None = None
    banner: str = ""
    clip: str | None = None         # the clip box's clip id while it shows (loading, playing or holding)


class Program:
    """Same rules as Graphics.kt Program (seconds instead of ms)."""

    def __init__(self):
        self.bumper = None          # [graphic, until]
        self.held = False
        self.dim_until = 0.0
        self.replay = None
        self.scorebug = None
        self.headsup = None
        self.banner = None          # [text, until]

    def apply(self, g: dict, now: float) -> None:
        k = g.get("kind") or "banner"
        if k == "bumper":
            self.headsup = None
            self.replay = None
            self.held = bool(g.get("hold"))
            hold_s = min(60.0, max(1.0, float(g.get("hold_s", 45.0))))
            until = now + (hold_s if self.held else max(0.5, float(g.get("seconds", 0))))
            self.bumper = [g, until]
            self.dim_until = until if (g.get("dim") and self.held) else 0.0
        elif k == "live":
            self._release(now)
            self.replay = None
        elif k == "replay":
            self._release(now)
            secs = float(g.get("seconds", 0)) or 30.0
            self.replay = [g, now + min(120.0, secs)]
        elif k == "scorebug":
            secs = float(g.get("seconds", 0))
            self.scorebug = [g, now + secs if secs > 0 else math.inf]
        elif k == "headsup":
            self.headsup = [g, now + max(1.0, float(g.get("seconds", 0)))]
        elif k == "banner":
            self.headsup = None
            self.banner = [g.get("text", ""), now + min(30.0, max(1.0, float(g.get("seconds", 8))))]
        elif k == "clear":
            w = g.get("what", "all")
            if w in ("all", "bumper"):
                self.bumper, self.held, self.dim_until = None, False, 0.0
            if w in ("all", "replay"):
                self.replay = None
            if w in ("all", "scorebug"):
                self.scorebug = None
            if w in ("all", "headsup"):
                self.headsup = None

    def _release(self, now: float) -> None:
        if self.bumper is None:
            return
        if self.held:
            self.held = False
            self.bumper[1] = now + max(0.3, float(self.bumper[0].get("seconds", 0)))
        self.dim_until = 0.0

    def frame(self, now: float) -> Frame:
        for name in ("bumper", "replay", "scorebug", "headsup", "banner"):
            slot = getattr(self, name)
            if slot is not None and now >= slot[1]:
                setattr(self, name, None)
                if name == "bumper":
                    self.held = False
        cover = now < self.dim_until
        return Frame(self.bumper[0] if self.bumper else None, cover, self.replay[0] if self.replay else None,
                     None if cover else (self.scorebug[0] if self.scorebug else None),
                     self.headsup[0] if self.headsup else None, self.banner[0] if self.banner else "")


# ---------------------------------------------------------------- the app and the streaming apps

YTTV = "com.amazon.firetv.youtube.tv"


@dataclass
class Player:
    state: str = "none"
    title: str | None = None
    media_id: str = ""              # what the media session says it plays (lags the title on a change)
    set_at: float = 0.0             # when the app last set its playback state (age_ms)
    behind: float = 0.0             # seconds behind the live edge (a replay)


@dataclass
class Picture:
    at: float
    pkg: str | None
    state: str
    title: str | None
    behind: float


@dataclass
class PulseTV:
    """The Pulse TV app on a stick. streams: link (or YouTube TV code) -> what plays (a title)."""
    streams: dict[str, str]
    packages: dict[str, str] = field(default_factory=lambda: {"youtubetv": YTTV})
    allowed: set[str] | None = None            # what the app's /view opens (None = every package above)
    old_s: float = 0.8                         # YouTube TV: the old channel plays this long after a link
    load_s: float = 1.4                        # then buffers this long
    meta_lag_s: float = 3.0                    # the media id names the old stream this long after the change
    graphics: tuple = ("bumper", "live", "replay", "scorebug", "headsup", "clear")
    calls: list = field(default_factory=list)          # (t, method, path, body or query)
    pictures: list = field(default_factory=list)       # Picture, in time order
    overlays: list = field(default_factory=list)       # (t, body)
    remote: list = field(default_factory=list)         # scripted presses: (t, key, long, captured)
    fg: str | None = None
    clips: bool = True                         # the app has the clip box ("clip" in its features)
    clip_load_s: float = 0.6                   # a clip's first frame comes this long after POST /clip
    clip_fail: set = field(default_factory=set)   # clip links that never play (404, bad file)
    clip_fail_s: float = 1.0                   # ... reported as an error this long after (6.0 = the timeout)
    clip_hold_s: float = 0.5                   # the last frame holds this long, then the box exits
    clip_log: list = field(default_factory=list)  # (t, "start" | "stop", body)

    def __post_init__(self):
        self.players: dict[str, Player] = {}
        self._pending: list[tuple[float, str, dict]] = []
        self.allowed = set(self.allowed) if self.allowed is not None else set(self.packages.values())
        self._clip: dict | None = None     # {spec, at, stopped}

    # -- the clip box (same states as ClipBox.kt ClipMachine) --
    def _clip_status(self, now: float) -> dict:
        c = self._clip
        if c is None:
            return {"id": None, "state": "idle", "pos_s": 0.0, "dur_s": 0.0, "err": ""}
        spec, t = c["spec"], now - c["at"]
        dur = float(spec.get("dur_s") or 0.0) or 30.0
        out = {"id": spec["id"], "pos_s": 0.0, "dur_s": float(spec.get("dur_s") or 0.0), "err": ""}
        if spec["url"] in self.clip_fail:
            if t < self.clip_fail_s:
                return {**out, "state": "loading"}
            return {**out, "state": "error", "err": "ERROR_CODE_IO_BAD_HTTP_STATUS"}
        if t < self.clip_load_s:
            return {**out, "state": "loading"}
        pos = t - self.clip_load_s
        if pos < dur:
            return {**out, "state": "playing", "pos_s": round(pos, 1), "dur_s": dur}
        return {**out, "state": "ended", "pos_s": dur, "dur_s": dur}

    def clip_at(self, t: float) -> str | None:
        """The id of the clip in the box at time t (loading, playing or holding its last frame), or None."""
        cur = None
        for at, what, body in self.clip_log:
            if at > t:
                break
            cur = (at, body) if what == "start" else (None if cur is None or body.get("id") in ("", cur[1]["id"]) else cur)
        if cur is None:
            return None
        at, spec = cur
        dt = t - at
        if spec["url"] in self.clip_fail:
            return spec["id"] if dt < self.clip_fail_s else None
        dur = float(spec.get("dur_s") or 0.0) or 30.0
        return spec["id"] if dt < self.clip_load_s + dur + self.clip_hold_s else None

    # -- clock --
    @staticmethod
    def now() -> float:
        return time.monotonic()

    # -- the stream model --
    def _set(self, pkg: str, at: float, **kw) -> None:
        p = self.players.setdefault(pkg, Player())
        changed_state = "state" in kw and kw["state"] != p.state
        for k, v in kw.items():
            setattr(p, k, v)
        if changed_state or "title" in kw:
            p.set_at = at
        if pkg == self.fg:
            self._picture(at)

    def _picture(self, at: float) -> None:
        p = self.players.get(self.fg or "", Player())
        pic = Picture(at, self.fg, p.state, p.title, p.behind)
        last = self.pictures[-1] if self.pictures else None
        if last is None or (last.pkg, last.state, last.title, last.behind) != (pic.pkg, pic.state, pic.title, pic.behind):
            self.pictures.append(pic)

    def _advance(self, now: float) -> None:
        self._pending.sort(key=lambda x: x[0])
        while self._pending and self._pending[0][0] <= now:
            at, pkg, kw = self._pending.pop(0)
            self._set(pkg, at, **kw)

    def _view(self, url: str, pkg: str, now: float) -> None:
        title = next((v for k, v in self.streams.items() if k in url), "Some other show")
        mid = next((k for k, v in self.streams.items() if k in url), url)
        self._pending = [x for x in self._pending if x[1] != pkg]       # a newer link wins
        old_fg, self.fg = self.fg, pkg
        for other, pl in self.players.items():
            if other != pkg and pl.state == "playing":
                self._set(other, now, state="paused")                    # sent to the background
        p = self.players.setdefault(pkg, Player())
        t = now
        if p.state in ("playing", "paused"):
            # In place (or brought back from the background): the old stream plays on a moment first.
            if p.state == "paused":
                self._set(pkg, t, state="playing", behind=0.0)
            elif old_fg != pkg:
                self._picture(t)
            t += self.old_s
        else:
            self._picture(t)
        self._pending.append((t, pkg, {"state": "buffering"}))
        t += self.load_s
        self._pending.append((t, pkg, {"state": "playing", "title": title, "behind": 0.0}))
        self._pending.append((t + self.meta_lag_s, pkg, {"media_id": mid}))

    def playing_now(self) -> Picture:
        self._advance(self.now())
        return self.pictures[-1] if self.pictures else Picture(0, None, "none", None, 0)

    # -- what the viewer saw --
    def picture_at(self, t: float) -> Picture | None:
        hit = None
        for p in self.pictures:
            if p.at <= t:
                hit = p
            else:
                break
        return hit

    def frame_at(self, t: float) -> Frame:
        prog = Program()
        for at, body in self.overlays:
            if at > t:
                break
            prog.frame(at)
            prog.apply(body, at)
        f = prog.frame(t)
        f.clip = self.clip_at(t)
        return f

    def graphics_log(self) -> list[tuple[float, str]]:
        return [(at, b.get("kind") or "banner") for at, b in self.overlays]

    def views(self) -> list[tuple[float, str, str]]:
        return [(t, b["url"], b["package"]) for t, m, p, b in self.calls if p == "/view"]

    def paths(self, path: str) -> list[tuple[float, dict]]:
        return [(t, b) for t, m, p, b in self.calls if p == path]

    # How long the app takes to answer (seconds): a link goes out, a rewind seeks, the cover is drawn before the
    # app answers a covering bumper (Graphics.kt Cut.waitsForCover). Everything else answers at once.
    TAKES = {"/view": 0.3, "/seek_back": 0.4, "/seek_live": 0.3}
    COVER_S = 0.25

    # -- HTTP --
    async def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        body = json.loads(req.content) if req.content else dict(req.url.params)
        self.calls.append((self.now(), req.method, path, body))
        wait = self.TAKES.get(path, 0.0)
        if path == "/overlay" and body.get("kind") == "bumper" and body.get("hold") and body.get("dim"):
            self.overlays.append((self.now(), body))     # drawn now; the answer comes once the cover is up
            await asyncio.sleep(self.COVER_S)
            return httpx.Response(200, json={"ok": True, "out": ""})
        if wait:
            await asyncio.sleep(wait)
        now = self.now()
        self._advance(now)
        if req.headers.get("x-rz-token") != "T":
            return httpx.Response(401, json={"ok": False})
        if path == "/info":
            return httpx.Response(200, json={"ok": True, "model": "AFTKM", "name": "Living Room",
                                             "packages": self.packages, "graphics": list(self.graphics),
                                             "features": ["ui"] + (["clip"] if self.clips else []),
                                             "perms": {"accessibility": True, "notifications": True}})
        if path == "/view":
            if body.get("package") not in self.allowed:
                return httpx.Response(403, json={"ok": False, "out": "not a streaming app this agent opens"})
            if not str(body.get("url", "")).startswith("https://"):
                return httpx.Response(400, json={"ok": False, "out": "bad link"})
            self._view(body["url"], body["package"], now)
            return httpx.Response(200, json={"ok": True, "out": f"opened {body['package']}"})
        if path == "/playback":
            pkg = body.get("package") or self.fg
            p = self.players.get(pkg or "")
            if p is None or p.state == "none":
                return httpx.Response(200, json={"state": "none", "pkg": None, "position": None})
            meta = {"android.media.metadata.TITLE": p.title or ""}
            if pkg == YTTV and p.media_id:
                meta.update({"android.media.metadata.ARTIST": p.title or "",
                             "android.media.metadata.MEDIA_ID": p.media_id})
            return httpx.Response(200, json={"state": p.state, "pkg": pkg, "position": 1000, "title": p.title,
                                             "meta": meta, "age_ms": int((now - p.set_at) * 1000)})
        if path == "/foreground":
            return httpx.Response(200, json={"activity": f"{self.fg}/.Main" if self.fg else ""})
        if path == "/screen_text":
            return httpx.Response(200, json={"text": ""})
        if path == "/keys":
            return httpx.Response(200, json={"ok": True, "out": ""})
        if path == "/seek_back":
            pkg = body.get("package") or self.fg
            p = self.players.get(pkg or "")
            if p is None or p.state != "playing":
                return httpx.Response(200, json={"ok": False, "out": "nothing playing"})
            self._set(pkg, now, behind=float(body["seconds"]))
            return httpx.Response(200, json={"ok": True, "exact": True, "moved_s": float(body["seconds"]), "out": ""})
        if path == "/seek_live":
            pkg = body.get("package") or self.fg
            p = self.players.get(pkg or "")
            if p is None or p.state != "playing":
                return httpx.Response(200, json={"ok": False, "out": ""})
            self._set(pkg, now, behind=0.0)
            return httpx.Response(200, json={"ok": True, "out": ""})
        if path == "/overlay":
            kind = body.get("kind") or ""
            if kind and kind not in self.graphics and kind != "banner":
                return httpx.Response(400, json={"ok": False, "out": "not a graphic this app draws"})
            self.overlays.append((now, body))
            return httpx.Response(200, json={"ok": True, "out": ""})
        if path == "/remote_events":
            since = int(body.get("since", 0))
            ms = int((BASE + now) * 1000)
            evs = [{"t": int((BASE + t) * 1000), "key": k, "long": lg, "captured": cap}
                   for t, k, lg, cap in self.remote if since < int((BASE + t) * 1000) <= ms]
            return httpx.Response(200, json={"now": ms, "events": evs})
        if path.startswith("/clip") and not self.clips:
            return httpx.Response(404, json={"ok": False, "out": f"no such endpoint: {path}"})
        if path == "/clip" and req.method == "POST":
            url = str(body.get("url", ""))
            if not body.get("id") or not url.startswith(("https://", "http://")):
                return httpx.Response(400, json={"ok": False, "out": "a clip needs an id and an http(s) link"})
            self._clip = {"spec": body, "at": now}
            self.clip_log.append((now, "start", body))
            return httpx.Response(200, json={"ok": True, "out": ""})
        if path == "/clip/stop":
            st = self._clip_status(now)
            cid = str(body.get("id", ""))
            if st["state"] in ("loading", "playing") and cid in ("", st["id"]):
                self._clip = None
                self.clip_log.append((now, "stop", body))
            return httpx.Response(200, json={"ok": True, "out": ""})
        if path == "/clip" and req.method == "GET":
            return httpx.Response(200, json=self._clip_status(now))
        if path == "/cec_wake":
            return httpx.Response(200, json={"ok": False, "out": "apps can't send HDMI-CEC"})
        return httpx.Response(404, json={"ok": False, "out": f"no such endpoint: {path}"})
