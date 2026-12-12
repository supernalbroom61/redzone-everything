"""Talk to a Fire TV stick over the network with the adb command-line tool.

Guardrails:
- Every command has a timeout; a hung adb never freezes the app.
- Lost connection -> reconnect with backoff (10s, 20s, ... 60s), forever, quietly.
- "unauthorized" -> stop and tell you to approve the prompt on the TV.
- Package names are discovered with `pm list packages`, never assumed.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

def _find_adb() -> str:
    """adb on the PATH, Pulse's own copy, or (Windows) Google's platform-tools fetched once on first use."""
    import os
    import sys
    found = shutil.which("adb")
    if found:
        return found
    bundled = Path(__file__).resolve().parents[2] / "adb" / "adb.exe"    # the Windows installer's copy
    if bundled.exists():
        return str(bundled)
    if sys.platform != "win32":
        return "/opt/homebrew/bin/adb"
    home = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Pulse" / "platform-tools"
    exe = home / "adb.exe"
    if exe.exists():
        return str(exe)
    try:
        import io
        import zipfile
        import httpx
        log.info("adb: downloading Google's platform-tools (one time, about 7 MB)")
        r = httpx.get(PLATFORM_TOOLS, timeout=60, follow_redirects=True)
        r.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            for name in z.namelist():     # platform-tools/adb.exe, AdbWinApi.dll, AdbWinUsbApi.dll
                if name.startswith("platform-tools/") and name.lower().endswith((".exe", ".dll")) \
                        and "/" not in name[len("platform-tools/"):]:
                    home.mkdir(parents=True, exist_ok=True)
                    (home / name.rsplit("/", 1)[1]).write_bytes(z.read(name))
    except Exception as e:
        log.info("adb: couldn't download platform-tools: %s", e)
    return str(exe) if exe.exists() else "adb"


PLATFORM_TOOLS = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
ADB = _find_adb()

YTTV_PACKAGES = ["com.amazon.firetv.youtube.tv", "com.google.android.youtube.tvunplugged"]
PRIME_PACKAGES = ["com.amazon.firebat", "com.amazon.avod.thirdpartyclient", "com.amazon.amazonvideo.livingroom",
                  "com.amazon.avod"]
YOUTUBE_PACKAGES = ["com.amazon.firetv.youtube", "com.google.android.youtube.tv"]
PEACOCK_PACKAGES = ["com.peacock.peacockfiretv", "com.peacocktv.peacockandroid", "com.peacock.firetv"]
PARAMOUNT_PACKAGES = ["com.cbs.ott", "com.cbs.app", "com.cbs.tve"]
APPLETV_PACKAGES = ["com.apple.atve.amazon.appletv", "com.apple.atve.androidtv.appletv"]
ESPN_PACKAGES = ["com.espn.gtv", "com.espn.score_center", "com.espn.androidtv", "com.espn.espnplus"]

# Model code -> (name, os). From Amazon's device table; Vega sticks can't be controlled.
MODELS = {
    "AFTMM": ("Fire TV Stick 4K (2018)", "Fire OS 6"), "AFTKA": ("Fire TV Stick 4K Max (2021)", "Fire OS 7"),
    "AFTSS": ("Fire TV Stick Lite / HD", "Fire OS 7"), "AFTSSS": ("Fire TV Stick (3rd gen)", "Fire OS 7"),
    "AFTKM": ("Fire TV Stick 4K (2023)", "Fire OS 8"), "AFTKRT": ("Fire TV Stick 4K Max (2023)", "Fire OS 8"),
    "AFTMA08C15": ("Fire TV Stick 4K Plus", "Fire OS 8"), "AFTGAZL": ("Fire TV Cube (3rd gen)", "Fire OS 7"),
    "AFTCA002": ("Fire TV Stick 4K Select", "Vega OS"), "AFTCL001": ("Fire TV Stick HD (2026)", "Vega OS"),
    "AFTCR001": ("Fire TV Stick 4K (2026)", "Vega OS"), "AFTT": ("Fire TV Stick (2nd gen)", "Fire OS 5"),
    "AFTM": ("Fire TV Stick (1st gen)", "Fire OS 5"),
}


@dataclass
class RunResult:
    ok: bool
    out: str
    took: float


@dataclass
class Stick:
    host: str                      # ip:port
    name: str = ""
    model: str = ""
    os: str = ""
    packages: dict[str, str] = field(default_factory=dict)  # role -> package
    state: str = "unknown"         # connected | offline | unauthorized | unknown
    last_ok: float = 0.0
    kind: str = "adb"
    reports_media = True           # `dumpsys media_session`: state, title and when the app last set it
    poll_s = 0.5                   # a dumpsys takes a few hundred ms anyway
    last_seek: dict = field(default_factory=dict)   # the last rewind: {exact, moved_s}
    _next_retry: float = 0.0
    _backoff: float = 10.0

    @property
    def controllable(self) -> bool:
        return self.state == "connected" and "Vega" not in self.os

    async def run(self, *args: str, timeout: float = 8.0) -> RunResult:
        t0 = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                ADB, "-s", self.host, *args,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
            text = out.decode("utf-8", "replace")
            ok = proc.returncode == 0 and "error:" not in text[:200]
            if "unauthorized" in text:
                self.state = "unauthorized"
                ok = False
            elif "offline" in text[:200] or "not found" in text[:200]:
                self.state = "offline"
                ok = False
            elif ok:
                self.last_ok = time.time()
            return RunResult(ok, text, time.monotonic() - t0)
        except (asyncio.TimeoutError, OSError) as e:
            try:
                proc.kill()  # type: ignore[possibly-undefined]
            except Exception:
                pass
            return RunResult(False, f"timeout/error: {e}", time.monotonic() - t0)

    async def shell(self, cmd: str, timeout: float = 8.0) -> RunResult:
        return await self.run("shell", cmd, timeout=timeout)

    async def connect(self) -> bool:
        now = time.time()
        if now < self._next_retry:
            return self.state == "connected"
        r = await _adb("connect", self.host, timeout=6)
        text = r.out.lower()
        if "connected to" in text or "already connected" in text:
            probe = await self.shell("echo ok", timeout=5)
            if probe.ok and "ok" in probe.out:
                self.state = "connected"
                self._backoff = 10.0
                return True
        if "unauthorized" in text:
            self.state = "unauthorized"
        else:
            self.state = "offline"
        self._next_retry = now + self._backoff
        self._backoff = min(60.0, self._backoff * 2)
        return False

    async def identify(self) -> None:
        r = await self.shell("getprop ro.product.model; getprop ro.build.version.release; "
                             "getprop ro.build.version.name; settings get global device_name", timeout=6)
        lines = [x.strip() for x in r.out.splitlines()]
        if lines:
            self.model = lines[0]
            known = MODELS.get(self.model)
            if known:
                self.name, self.os = known
            else:
                self.name = lines[3] if len(lines) > 3 and lines[3] != "null" else self.model
                self.os = f"Fire OS (Android {lines[1]})" if len(lines) > 1 and lines[1] else "unknown"
            if len(lines) > 2 and lines[2] and "Fire" in lines[2]:
                self.os = lines[2].split("(")[0].strip()
        pk = await self.shell("pm list packages", timeout=10)
        installed = set(re.findall(r"package:([\w.]+)", pk.out))
        for role, cands in (("youtubetv", YTTV_PACKAGES), ("prime", PRIME_PACKAGES), ("youtube", YOUTUBE_PACKAGES),
                            ("espn", ESPN_PACKAGES), ("peacock", PEACOCK_PACKAGES),
                            ("paramount", PARAMOUNT_PACKAGES), ("appletv", APPLETV_PACKAGES)):
            hit = next((p for p in cands if p in installed), None)
            if hit is None and role == "espn":
                hit = next((p for p in sorted(installed) if "espn" in p), None)
            if hit:
                self.packages[role] = hit
        from redzone.tuners.services import find_packages   # the other streaming apps (Netflix, Max, NFL+...)
        for role, hit in find_packages(installed).items():
            self.packages.setdefault(role, hit)

    # --- playback ground truth ---------------------------------------------------

    async def playback(self, package: str | None = None) -> dict:
        """What the stick says is playing: {state: playing|paused|buffering|stopped|none, pkg, position},
        plus title and age_ms (ms since the app last set its playback state) when the stick says."""
        r = await self.shell("dumpsys media_session; echo RZ_UPTIME; cat /proc/uptime", timeout=6)
        return parse_media_sessions(r.out, package)

    async def foreground(self) -> str:
        r = await self.shell("dumpsys activity activities | grep -m1 -E 'mResumedActivity|topResumedActivity'",
                             timeout=6)
        m = re.search(r"([\w.]+)/([\w.$]+)", r.out)
        return f"{m.group(1)}/{m.group(2)}" if m else ""

    async def ui_xml(self) -> str:
        """The current UI as uiautomator's XML (every view's text, content-desc, bounds and focus).
        Empty when the dump fails (some screens never go idle, e.g. autoplaying previews)."""
        r = await self.shell("rm -f /sdcard/rz_ui.xml; uiautomator dump /sdcard/rz_ui.xml >/dev/null 2>&1; "
                             "cat /sdcard/rz_ui.xml", timeout=12)
        return r.out if "<hierarchy" in r.out else ""

    async def screen_text(self) -> str:
        """All visible text in the current UI (menus, buttons, prompts). Video itself isn't text."""
        texts = re.findall(r'(?:text|content-desc)="([^"]+)"', await self.ui_xml())
        return " | ".join(t for t in texts if t.strip())

    async def hdmi_port(self) -> str | None:
        """Which TV input this stick is plugged into, from its HDMI-CEC physical address
        (1.0.0.0 = HDMI1, 2.0.0.0 = HDMI2...). None if CEC is off or the stick won't say."""
        r = await self.shell("dumpsys hdmi_control | grep -i -m3 -E 'physical ?address'", timeout=6)
        m = re.search(r"(?:0x)?([1-9])[0.]?0{2,3}\b|\b([1-9])\.0\.0\.0\b", r.out)
        if not m:
            return None
        return f"HDMI{m.group(1) or m.group(2)}"

    async def key(self, *codes: str) -> None:
        """Press keys in order. Several go in one adb call (one round trip), each its own `input` so the app
        has a moment to move focus between them."""
        if codes:
            await self.shell("; ".join(f"input keyevent {c}" for c in codes), timeout=4 + 1.5 * len(codes))

    async def seek_back(self, seconds: float, key: str, step_s: float, package: str | None = None) -> bool:
        """Rewind live TV with the remote's rewind key, `step_s` a press. Presses round up, so it lands just
        before the play, never after. adb can't seek a player exactly; the Pulse TV app can (agent.py)."""
        import math
        presses = min(60, math.ceil(max(0.0, seconds) / step_s))
        r = await self.shell("; ".join([f"input keyevent {key}"] * presses), timeout=20) if presses else \
            RunResult(True, "", 0.0)
        await self.key("KEYCODE_MEDIA_PLAY")
        self.last_seek = {"exact": False, "moved_s": presses * step_s if r.ok else None}
        return r.ok

    async def seek_to_live(self, package: str | None = None) -> bool:
        return False   # no exact seek over adb: the caller re-sends the channel, which opens it live

    async def cec_wake(self) -> bool:
        r = await self.shell("cmd hdmi_control onetouchplay", timeout=5)
        return r.ok and "unknown" not in r.out.lower() and "error" not in r.out.lower()

    async def overlay(self, text: str, seconds: float = 8.0, capture_back: bool = False, **graphic) -> bool:
        return False   # only the on-stick agent can draw over the video

    async def graphic(self, kind: str, seconds: float = 0.0, **fields) -> bool:
        return False   # TV graphics (bumper, REPLAY bug): only the on-stick agent

    clips = False      # only the Pulse TV app has the clip box

    async def clip(self, spec: dict) -> bool:
        return False

    async def clip_stop(self, id: str, exit: str = "slide") -> bool:
        return False

    async def clip_state(self) -> dict:
        return {"id": None, "state": "idle", "pos_s": 0.0, "dur_s": 0.0, "err": ""}

    async def remote_events(self, since_ms: int = 0) -> tuple[int, list[dict]]:
        return since_ms, []   # only the on-stick agent sees the remote

    async def view(self, url: str, package: str) -> RunResult:
        """The link goes to the app that's already running (single top): it changes channel in place, with no
        restart and no loading screen. Never force-stopped first."""
        url = url.replace("'", "")
        return await self.shell(f"am start -W --activity-single-top --activity-clear-top "
                                f"-a android.intent.action.VIEW -d '{url}' {package}", timeout=15)


_STATES = {3: "playing", 2: "paused", 6: "buffering", 8: "connecting", 1: "stopped", 0: "none", 7: "error"}


def parse_media_sessions(out: str, package: str | None = None) -> dict:
    """`dumpsys media_session` (+ /proc/uptime after RZ_UPTIME) -> the best session for this package."""
    uptime_ms = None
    if "RZ_UPTIME" in out:
        out, _, tail = out.partition("RZ_UPTIME")
        m = re.search(r"(\d+(?:\.\d+)?)", tail)
        uptime_ms = float(m.group(1)) * 1000 if m else None
    best = {"state": "none", "pkg": None, "position": None}
    block_pkg = None
    titles: dict[str, str] = {}
    for line in out.splitlines():
        m = re.search(r"package=([\w.]+)", line)
        if m:
            block_pkg = m.group(1)
        m = re.search(r"metadata:.*?description=([^,\n]*)", line)
        if m and block_pkg and m.group(1).strip() not in ("", "null"):
            titles.setdefault(block_pkg, m.group(1).strip())
            if best.get("pkg") == block_pkg and not best.get("title"):
                best["title"] = titles[block_pkg]
        m = re.search(r"state=PlaybackState \{state=(\d+), position=(-?\d+)", line)
        if m and (package is None or block_pkg == package):
            if best["state"] == "playing":
                continue      # the first playing session wins
            code = int(m.group(1))
            best = {"state": _STATES.get(code, f"state{code}"), "pkg": block_pkg, "position": int(m.group(2))}
            if block_pkg in titles:
                best["title"] = titles[block_pkg]
            u = re.search(r"updated=(\d+)", line)
            if u and uptime_ms is not None:
                best["age_ms"] = max(0, int(uptime_ms - int(u.group(1))))
    return best


async def _adb(*args: str, timeout: float = 8.0) -> RunResult:
    t0 = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(ADB, *args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        return RunResult(proc.returncode == 0, out.decode("utf-8", "replace"), time.monotonic() - t0)
    except (asyncio.TimeoutError, OSError) as e:
        return RunResult(False, str(e), time.monotonic() - t0)


async def adb_available() -> bool:
    r = await _adb("version", timeout=5)
    return r.ok
