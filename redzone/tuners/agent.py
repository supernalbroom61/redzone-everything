"""Talk to the RedZone agent app running ON the Fire TV stick (android/), instead of over adb.

Same interface as tuners.adb.Stick, so the tuners and the controller don't care which one they drive.
Why use it:
  - no adb pairing, no "Allow USB debugging?" prompts after reboots, no dropped adb connections
  - tunes are local intents on the stick (faster), playback comes from the stick's own media sessions
  - it can draw a banner over the video: "🏈 your WR Chase: 34-yd catch · CIN @ BAL"

The agent listens on port 8779 on your home Wi-Fi and only answers requests that carry its pairing
token (shown on the TV when you open the app). Add it with `scripts/doctor.py --agent <ip> <token>`.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

import httpx

from redzone.tuners.adb import MODELS, RunResult

log = logging.getLogger(__name__)
PORT = 8779
BANNER_ICONS = ("phone", "remote", "auto")   # small pictures the Pulse TV app draws by a banner (no emoji)
# Emoji and dingbats (🏈 📱 ⚽ ▶ ❚ ...): the stick's fonts may draw them as empty boxes, so banners leave them out.
_NO_TV_GLYPHS = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u25A0-\u25FF\uFE0F\u200D]")


def tv_text(text: str) -> str:
    """A banner's words as the TV can draw them: no emoji, no doubled spaces."""
    return re.sub(r"\s{2,}", " ", _NO_TV_GLYPHS.sub("", str(text))).strip()


@dataclass
class AgentStick:
    host: str                      # ip:port of the agent (port defaults to 8779)
    token: str = ""
    name: str = ""
    model: str = ""
    os: str = ""
    packages: dict[str, str] = field(default_factory=dict)
    perms: dict[str, bool] = field(default_factory=dict)  # accessibility / notifications / overlay
    graphics: set[str] = field(default_factory=set)        # TV graphics the app draws (bumper, replay, ...)
    features: set[str] = field(default_factory=set)        # other things it can do ("ui": the screen with positions)
    state: str = "unknown"         # connected | offline | unauthorized | unknown
    version: str = ""              # the Pulse TV app's version (e.g. "0.5.0"), as it reports itself
    last_ok: float = 0.0
    kind: str = "agent"
    can_rewind: bool = True        # replays rewind the game's own live stream (never the YouTube app)
    reports_media = True           # playback comes from the stick's media sessions (title, state age)
    poll_s = 0.3                   # a playback check is one quick local request: look often, cut sooner
    last_seek: dict = field(default_factory=dict)   # the last rewind: {exact, moved_s} (see seek_back)
    _next_retry: float = 0.0
    _backoff: float = 10.0
    _client: httpx.AsyncClient | None = None

    def __post_init__(self):
        if ":" not in self.host:
            self.host = f"{self.host}:{PORT}"

    @property
    def controllable(self) -> bool:
        return self.state == "connected"

    @property
    def clips(self) -> bool:
        """The app plays highlight clips in its own box over the game (it lists "clip" in its features)."""
        return "clip" in self.features

    @property
    def base(self) -> str:
        return f"http://{self.host}"

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(headers={"X-RZ-Token": self.token}, trust_env=False)
        return self._client

    async def _call(self, method: str, path: str, timeout: float = 8.0, **kw) -> dict | None:
        try:
            r = await self._http().request(method, self.base + path, timeout=timeout, **kw)
        except (httpx.HTTPError, OSError) as e:
            self.state = "offline"
            log.debug("agent %s %s failed: %s", self.host, path, e)
            return None
        if r.status_code == 401:
            self.state = "unauthorized"
            return None
        if r.status_code != 200:
            return {"ok": False, "out": f"HTTP {r.status_code}: {r.text[:120]}"}
        self.last_ok = time.time()
        try:
            return r.json()
        except ValueError:
            return {"ok": False, "out": "not JSON"}

    # --- same surface as adb.Stick -------------------------------------------------

    async def connect(self) -> bool:
        now = time.time()
        if now < self._next_retry:
            return self.state == "connected"
        d = await self._call("GET", "/info", timeout=5)
        if d and d.get("ok", True) and d.get("model") is not None:
            self.state = "connected"
            self._backoff = 10.0
            self._apply_info(d)
            return True
        if self.state != "unauthorized":
            self.state = "offline"
        self._next_retry = now + self._backoff
        self._backoff = min(60.0, self._backoff * 2)
        return False

    def _apply_info(self, d: dict) -> None:
        self.model = d.get("model") or self.model
        known = MODELS.get(self.model)
        self.name, self.os = known if known else (d.get("name") or self.model, d.get("os") or "")
        self.packages = {k: v for k, v in (d.get("packages") or {}).items() if v} or self.packages
        self.perms = d.get("perms") or {}
        self.version = str(d.get("agent") or self.version)
        # Agent apps from before the TV graphics don't list any: they only draw the plain banner.
        self.graphics = {str(k) for k in (d.get("graphics") or []) if isinstance(k, str)}
        self.features = {str(k) for k in (d.get("features") or []) if isinstance(k, str)}

    async def identify(self) -> None:
        d = await self._call("GET", "/info", timeout=6)
        if d:
            self._apply_info(d)

    async def run(self, *args: str, timeout: float = 8.0) -> RunResult:
        return RunResult(False, "the agent doesn't run shell commands", 0.0)

    async def shell(self, cmd: str, timeout: float = 8.0) -> RunResult:
        return RunResult(False, "the agent doesn't run shell commands", 0.0)

    async def playback(self, package: str | None = None) -> dict:
        d = await self._call("GET", "/playback", params={"package": package} if package else None, timeout=4)
        if not d or "state" not in d:
            return {"state": "none", "pkg": None, "position": None}
        out = {"state": d.get("state", "none"), "pkg": d.get("pkg"), "position": d.get("position"),
               "title": d.get("title"), "meta": d.get("meta") if isinstance(d.get("meta"), dict) else {}}
        if isinstance(d.get("age_ms"), (int, float)):
            out["age_ms"] = d["age_ms"]    # ms since the app last set its playback state (Pulse TV 0.5+)
        return out

    async def foreground(self) -> str:
        d = await self._call("GET", "/foreground", timeout=4)
        return (d or {}).get("activity", "")

    async def screen_text(self) -> str:
        d = await self._call("GET", "/screen_text", timeout=6)
        return (d or {}).get("text", "")

    async def hdmi_port(self) -> str | None:
        return None   # apps can't read the CEC address; set it in devices.json if you use two sticks

    async def key(self, *codes: str) -> None:
        if codes:
            await self._call("POST", "/keys", json={"codes": list(codes)}, timeout=6)

    async def view(self, url: str, package: str) -> RunResult:
        t0 = time.monotonic()
        d = await self._call("POST", "/view", json={"url": url, "package": package}, timeout=15)
        return RunResult(bool(d and d.get("ok")), (d or {}).get("out", "agent unreachable"), time.monotonic() - t0)

    async def seek_back(self, seconds: float, key: str, step_s: float, package: str | None = None) -> bool:
        """Rewind live TV to `seconds` before the live edge: the app seeks the streaming app's own player
        (exact), else presses rewind. last_seek says which, and how far it really went."""
        body = {"seconds": seconds, "key": key, "step_s": step_s}
        if package:
            body["package"] = package
        d = await self._call("POST", "/seek_back", json=body, timeout=20)
        ok = bool(d and d.get("ok"))
        moved = (d or {}).get("moved_s")
        # Apps from before exact seeking only say ok: how far they went isn't known.
        self.last_seek = {"exact": bool((d or {}).get("exact")),
                          "moved_s": float(moved) if ok and isinstance(moved, (int, float)) else None}
        return ok

    async def seek_to_live(self, package: str | None = None) -> bool:
        """After a replay: jump the player back to the live edge. False = it can't (an older app, or no
        media session), so the caller re-sends the channel instead."""
        d = await self._call("POST", "/seek_live", json={"package": package} if package else {}, timeout=8)
        return bool(d and d.get("ok"))

    async def cec_wake(self) -> bool:
        d = await self._call("POST", "/cec_wake", timeout=5)
        return bool(d and d.get("ok"))

    async def overlay(self, text: str, seconds: float = 8.0, capture_back: bool = False, kind: str = "",
                      **fields) -> bool:
        """A banner over the video. capture_back: while it shows, Back is kept from the app and reported.
        kind (e.g. "headsup"): draw it as that TV graphic instead, if this app has it; else the plain banner."""
        body = {"text": tv_text(text), "seconds": seconds, "capture_back": capture_back}
        icon = fields.pop("icon", "")
        if icon in BANNER_ICONS:      # the small picture by a plain banner (phone / remote / auto)
            body["icon"] = icon
        if kind and kind in self.graphics:
            body.update(_fields(fields), kind=kind)
        d = await self._call("POST", "/overlay", json=body, timeout=4)
        return bool(d and d.get("ok"))

    async def graphic(self, kind: str, seconds: float = 0.0, **fields) -> bool:
        """A TV graphic drawn over the video (see redzone/production.py). False if this app can't draw it,
        so an older agent app never shows a half-made banner instead."""
        if kind not in self.graphics:
            return False
        body = {"kind": kind, "seconds": seconds, **_fields(fields)}
        games = fields.get("games")
        if isinstance(games, list):      # the Multiview cover card: each game's score chips (Pulse TV 0.7+)
            body["games"] = [_fields(x) for x in games[:4] if isinstance(x, dict)]
        d = await self._call("POST", "/overlay", json=body, timeout=4)
        return bool(d and d.get("ok"))

    async def multiview_labels(self, boxes: list[dict]) -> bool:
        """Labels on each box of YouTube TV's Multiview (Pulse TV 0.6+ lists "multiview" in its graphics).
        boxes: [{x, y, w, h (fractions of the screen), line, meta, tag, score, away, home, ..., audio}]."""
        if "multiview" not in self.graphics:
            return False
        clean = [{k: v for k, v in _fields(b).items()} for b in boxes[:4] if isinstance(b, dict)]
        d = await self._call("POST", "/overlay", json={"kind": "multiview", "seconds": 0, "boxes": clean}, timeout=4)
        return bool(d and d.get("ok"))

    # --- the clip box (Pulse TV app with "clip" in its features; see docs/STICK_PRODUCTION.md) -----------

    async def clip(self, spec: dict) -> bool:
        """Play a highlight in Pulse's own box over the full-screen game. spec: {id, url, start_s, dur_s, title,
        sub, color, team, game, chip, box: {x, y, w, h}, audio, enter, exit}. A new clip while one plays
        crossfades. False if this app has no clip box, or the spec has no id or http(s) link."""
        if not self.clips:
            return False
        body = clip_body(spec)
        if body is None:
            return False
        d = await self._call("POST", "/clip", json=body, timeout=4)
        return bool(d and d.get("ok"))

    async def clip_stop(self, id: str, exit: str = "slide") -> bool:
        """Take clip `id` away (a no-op on the TV if it isn't the one up)."""
        if not self.clips:
            return False
        d = await self._call("POST", "/clip/stop", json={"id": str(id), "exit": exit if exit in CLIP_MOTIONS else "slide"},
                             timeout=4)
        return bool(d and d.get("ok"))

    async def clip_state(self) -> dict:
        """{id, state: idle|loading|playing|ended|error, pos_s, dur_s, err}; idle if unknown."""
        if not self.clips:
            return dict(CLIP_IDLE)
        d = await self._call("GET", "/clip", timeout=3)
        if not d or d.get("state") not in CLIP_STATES:
            return dict(CLIP_IDLE)
        num = lambda k: float(d[k]) if isinstance(d.get(k), (int, float)) else 0.0  # noqa: E731
        return {"id": d.get("id") if isinstance(d.get("id"), str) else None, "state": d["state"],
                "pos_s": num("pos_s"), "dur_s": num("dur_s"), "err": str(d.get("err") or "")}

    async def ui_xml(self) -> str:
        """The screen with positions, in uiautomator's shape (Pulse TV 0.6+, from its accessibility service):
        what the screen navigators read. '' when this app can't (older app, or accessibility off)."""
        if "ui" not in self.features:
            return ""
        d = await self._call("GET", "/ui", timeout=6)
        return (d or {}).get("xml", "") if d and d.get("ok", True) else ""

    async def remote_events(self, since_ms: int = 0, wait_ms: int = 0) -> tuple[int, list[dict]]:
        """Remote presses after since_ms: (the stick's clock now, [{t, key, long, captured}]).
        wait_ms: the Pulse app holds the request open until a key comes in (or this long), so a press reaches
        the brain at once; older apps ignore it and answer straight away.
        Older agent apps don't have this; they answer 404 and we get (since_ms, [])."""
        params = {"since": str(int(since_ms))}
        if wait_ms > 0:
            params["wait_ms"] = str(int(wait_ms))
        d = await self._call("GET", "/remote_events", params=params, timeout=3 + wait_ms / 1000.0)
        if not d or "events" not in d:
            return since_ms, []
        return int(d.get("now") or since_ms), [e for e in d["events"] if isinstance(e, dict)]


CLIP_STATES = ("idle", "loading", "playing", "ended", "error")
CLIP_MOTIONS = ("slide", "scale", "fade", "cut")
CLIP_IDLE = {"id": None, "state": "idle", "pos_s": 0.0, "dur_s": 0.0, "err": ""}
_CLIP_TEXT = ("title", "sub", "color", "team", "game", "chip")


def clip_body(spec: dict) -> dict | None:
    """The POST /clip body for a spec, cleaned: None without an id or an http(s) link."""
    if not isinstance(spec, dict):
        return None
    cid, url = str(spec.get("id") or "").strip(), str(spec.get("url") or "").strip()
    if not cid or not url.startswith(("https://", "http://")):
        return None
    body: dict = {"id": cid, "url": url, "audio": bool(spec.get("audio", False))}
    for k in ("start_s", "dur_s"):
        if isinstance(spec.get(k), (int, float)) and not isinstance(spec.get(k), bool):
            body[k] = float(spec[k])
    for k in _CLIP_TEXT:
        if spec.get(k) not in (None, ""):
            body[k] = tv_text(spec[k])
    for k in ("enter", "exit"):
        if spec.get(k) in CLIP_MOTIONS:
            body[k] = spec[k]
    box = spec.get("box")
    if isinstance(box, dict):
        b = {k: float(box[k]) for k in ("x", "y", "w", "h")
             if isinstance(box.get(k), (int, float)) and not isinstance(box.get(k), bool)}
        if b:
            body["box"] = b
    return body


def _fields(fields: dict) -> dict:
    """Only plain values go to the stick, and nothing empty."""
    return {k: v for k, v in fields.items() if v not in (None, "") and isinstance(v, (str, int, float, bool))}
