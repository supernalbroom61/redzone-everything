"""Set up a Samsung TV from the phone: find it on the home network, pair it, and test switching.

The same steps the samsung-*.bat scripts do in a console window, as small API calls the phone page drives.
What worked on the user's 2023 S90C is the default for every Samsung (Tizen) TV:
  YouTube TV channels: DIAL with Origin https://tv.youtube.com and body v=<code>  ("v+dial:YouTubeTV")
  Prime Video:         open the app over REST                                       ("none+rest")
A TV that needs something else still has the console tests (samsung-test.bat).
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
import time
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

SAMSUNG_DEFAULTS = {"deeplink": {"youtubetv": "v+dial:YouTubeTV", "prime": "none+rest"},
                    "dial_origin": "https://tv.youtube.com"}


def lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 9))      # no packet is sent: this only picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return None


async def tv_info(ip: str) -> dict | None:
    """The Samsung's own description of itself (port 8001), or None if nothing answers like a Samsung."""
    try:
        async with httpx.AsyncClient(timeout=2.5, trust_env=False) as c:
            r = await c.get(f"http://{ip}:8001/api/v2/")
        if r.status_code == 200:
            d = r.json().get("device") or {}
            if d:
                return {"ip": ip, "name": d.get("name") or "Samsung TV", "model": d.get("modelName", ""),
                        "power": d.get("PowerState", "")}
    except (httpx.HTTPError, OSError, ValueError):
        return None
    return None


async def find_tvs(ip: str | None = None, timeout_s: float = 0.6) -> list[dict]:
    """Every Samsung TV on this computer's /24 network (about 10-15 seconds)."""
    ip = ip or lan_ip()
    if not ip:
        return []
    net = ipaddress.ip_network(f"{ip}/24", strict=False)
    sem = asyncio.Semaphore(64)

    async def one(h: str):
        async with sem:
            try:
                _, w = await asyncio.wait_for(asyncio.open_connection(h, 8001), timeout_s)
                w.close()
            except (OSError, asyncio.TimeoutError):
                return None
            return await tv_info(h)
    found = await asyncio.gather(*(one(str(h)) for h in net.hosts()))
    return [x for x in found if x]


def save_samsung(devices_path: Path, ip: str, name: str, model: str, packages: dict) -> dict:
    """Add (or update) this TV in devices.json, keeping anything an earlier test found for it."""
    d = {}
    if devices_path.exists():
        try:
            d = json.loads(devices_path.read_text())
        except ValueError:
            d = {}
    sticks = d.setdefault("sticks", [])
    prev = next((x for x in sticks if x.get("host") == ip), None)
    entry = prev or {"kind": "samsung", "host": ip}
    entry.update({"kind": "samsung", "host": ip, "name": name or entry.get("name", ""), "model": model or entry.get("model", "")})
    if packages:
        entry["packages"] = {**(entry.get("packages") or {}), **packages}
    entry.setdefault("deeplink", {})
    for k, v in SAMSUNG_DEFAULTS["deeplink"].items():
        entry["deeplink"].setdefault(k, v)
    entry.setdefault("dial_origin", SAMSUNG_DEFAULTS["dial_origin"])
    entry["paired_from_phone"] = time.strftime("%Y-%m-%d %H:%M")
    if prev is None:
        sticks.append(entry)
    devices_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = devices_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(devices_path)
    return entry


def set_option(devices_path: Path, ip: str, key: str, value) -> bool:
    """Save one setting for this TV in devices.json (what a phone test found). False if the TV isn't there."""
    if not devices_path.exists():
        return False
    try:
        d = json.loads(devices_path.read_text())
    except ValueError:
        return False
    entry = next((x for x in d.get("sticks", []) if x.get("host") == ip), None)
    if entry is None:
        return False
    entry[key] = value
    tmp = devices_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(devices_path)
    return True


def set_use(devices_path: Path, host: str) -> None:
    """Remember which TV the phone picked, so a restart comes back to it."""
    d = {}
    if devices_path.exists():
        try:
            d = json.loads(devices_path.read_text())
        except ValueError:
            d = {}
    d["use"] = host
    devices_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = devices_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(devices_path)


def set_env(values: dict[str, str], path: Path | None = None) -> None:
    """Set (or, with "", remove) lines in Pulse's .env file, keeping every other line as it was."""
    from redzone.tv import ROOT
    path = path or ROOT / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [ln for ln in lines if ln.split("=", 1)[0].strip() not in values]
    lines += [f"{k}={v}" for k, v in values.items() if v]
    path.write_text("\n".join(lines) + ("\n" if lines else ""))


# ---- Fire TV / Google TV stick with the Pulse app (android/) --------------------------------------
# The app on the stick shows an 8-letter pairing code. The phone sends that code here; Pulse looks for
# the app on the home Wi-Fi and tries the code on each stick it finds, so nobody types an IP address.

AGENT_PORT = 8779
CODE_ALPHABET = set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")    # same as android/.../Pairing.kt
AGENT_PKG = "com.redzone.agent"
# Permissions the stick app needs that Fire TV has no settings screen for: granted over adb (from the PC).
AGENT_GRANTS = [
    f"cmd notification allow_listener {AGENT_PKG}/{AGENT_PKG}.MediaListener",
    f"appops set {AGENT_PKG} SYSTEM_ALERT_WINDOW allow",
    # Appends to any accessibility services already in use instead of replacing them.
    "s=$(settings get secure enabled_accessibility_services); case \"$s\" in *" + AGENT_PKG + "*) ;; "
    "null|'') settings put secure enabled_accessibility_services " + f"{AGENT_PKG}/{AGENT_PKG}.ControlService" + ";; "
    "*) settings put secure enabled_accessibility_services \"$s:" + f"{AGENT_PKG}/{AGENT_PKG}.ControlService" + "\";; esac",
    "settings put secure accessibility_enabled 1",
]
PERM_WORDS = {
    "overlay": "Show over other apps (for highlights and to change channels)",
    "accessibility": "Press buttons in the streaming apps",
    "notifications": "See what's playing (and rewind replays to the exact second)",
}


def clean_code(code: str) -> str:
    """What the phone typed -> the code as the TV shows it: capitals, no spaces or dashes."""
    return "".join(ch for ch in str(code).upper() if ch.isalnum())


def code_problem(code: str) -> str:
    if len(code) != 8:
        return "The code on the TV has 8 letters and numbers. Check it and type it again."
    if not set(code) <= CODE_ALPHABET:
        return "That doesn't look like the code on the TV (it never has 0, O, 1 or I). Check it and type it again."
    return ""


async def agent_ping(ip: str, timeout_s: float = 1.5) -> bool:
    """True if the Pulse app on a stick answers at this address (its /ping needs no code)."""
    try:
        async with httpx.AsyncClient(timeout=timeout_s, trust_env=False) as c:
            r = await c.get(f"http://{ip}:{AGENT_PORT}/ping")
        return r.status_code == 200 and r.json().get("app") == "redzone-agent"
    except (httpx.HTTPError, OSError, ValueError):
        return False


async def find_sticks(ip: str | None = None, timeout_s: float = 0.6) -> list[dict]:
    """Every stick running the Pulse app on this computer's /24 network (a few seconds)."""
    ip = ip or lan_ip()
    if not ip:
        return []
    net = ipaddress.ip_network(f"{ip}/24", strict=False)
    sem = asyncio.Semaphore(64)

    async def one(h: str):
        async with sem:
            try:
                _, w = await asyncio.wait_for(asyncio.open_connection(h, AGENT_PORT), timeout_s)
                w.close()
            except (OSError, asyncio.TimeoutError):
                return None
            return {"ip": h} if await agent_ping(h) else None
    found = await asyncio.gather(*(one(str(h)) for h in net.hosts()))
    return [x for x in found if x]


def save_agent(devices_path: Path, st) -> dict:
    """Add (or replace) this stick in devices.json, with its code, and make it the TV Pulse uses."""
    d = {}
    if devices_path.exists():
        try:
            d = json.loads(devices_path.read_text())
        except ValueError:
            d = {}
    ip = st.host.split(":")[0]
    others = [s for s in d.get("sticks", []) if str(s.get("host", "")).split(":")[0] != ip]
    entry = {"host": st.host, "kind": "agent", "token": st.token, "name": st.name, "model": st.model,
             "os": st.os, "packages": st.packages, "controllable": True,
             "paired_from_phone": time.strftime("%Y-%m-%d %H:%M")}
    d["sticks"] = [entry] + others
    d["use"] = st.host
    devices_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = devices_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(devices_path)
    return entry


def stick_report(st) -> dict:
    """What the phone shows after pairing (or on Check again): missing apps and permissions, in plain words."""
    perms = dict(getattr(st, "perms", None) or {})
    missing_perms = [{"key": k, "label": v} for k, v in PERM_WORDS.items() if not perms.get(k)]
    missing_apps = [n for k, n in (("youtubetv", "YouTube TV"),) if not (st.packages or {}).get(k)]
    return {"host": st.host, "name": st.name or st.model or "Your stick", "os": st.os,
            "apps": sorted(k for k, v in (st.packages or {}).items() if v),
            "missing_apps": missing_apps, "perms": perms, "missing_perms": missing_perms,
            "fire_tv": "fire" in (st.os or "").lower() or (st.model or "").upper().startswith("AFT")}


async def grant_over_adb(ip: str) -> tuple[bool, str]:
    """Turn on the stick app's permissions from this computer over adb (Fire TV has no screen for some).
    Needs ADB debugging on, on the stick. The first time, the TV asks to allow this computer."""
    from redzone.tuners.adb import Stick, adb_available
    if not await adb_available():
        return False, ("This computer can't do it (adb isn't installed). Use the buttons in the Pulse app on "
                       "the TV instead, or reinstall Pulse on the PC from the latest Pulse-Setup.exe.")
    st = Stick(f"{ip}:5555")
    if not await st.connect():
        if st.state == "unauthorized":
            return False, "Look at the TV: choose Allow (tick Always allow), then press this again."
        return False, ("The stick didn't let the computer in. On the stick: Settings, My Fire TV, Developer "
                       "options, turn on ADB debugging. Then press this again.")
    bad = []
    for cmd in AGENT_GRANTS:
        r = await st.shell(cmd, timeout=10)
        if not r.ok:
            bad.append(cmd.split()[0])
    if bad:
        return False, "Some of them didn't turn on. Open the Pulse app on the TV and use its buttons."
    return True, "Done. The stick app has what it needs."


def apk_path() -> Path | None:
    """The stick app this computer can hand to a Fire TV (Downloader: <this computer>:8777/tv), if it has one:
    the copy the Windows installer brings, one dropped in data/, or a local build."""
    from redzone.tv import ROOT
    for p in (ROOT / "stick" / "Pulse-TV.apk", ROOT / "apk" / "pulse-tv.apk", ROOT / "data" / "Pulse-TV.apk",
              ROOT / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"):
        if p.exists():
            return p
    return None
