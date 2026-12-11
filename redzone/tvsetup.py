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
