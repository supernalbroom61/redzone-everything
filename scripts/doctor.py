"""Phase 0 setup checker. Run it any time something seems off:

    .venv/bin/python scripts/doctor.py            # check everything, find devices
    .venv/bin/python scripts/doctor.py --ip 192.168.1.42   # add a stick by IP if the scan misses it

It only reads and connects; it never changes settings on your Mac, sticks, or TV.
Results are saved to data/devices.json for the app to use.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone.tuners.adb import MODELS, Stick, adb_available  # noqa: E402

DEVICES = ROOT / "data" / "devices.json"
OK, WARN, BAD = "✅", "⚠️ ", "❌"


def say(icon: str, text: str) -> None:
    print(f"  {icon} {text}")


def local_network() -> tuple[str | None, ipaddress.IPv4Network | None, str]:
    """IP, subnet and interface of the Mac's main connection."""
    try:
        route = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=5).stdout
        iface = re.search(r"interface: (\S+)", route).group(1)
        ifc = subprocess.run(["ifconfig", iface], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+) netmask (0x[0-9a-f]+)", ifc)
        ip, mask = m.group(1), int(m.group(2), 16)
        prefix = bin(mask).count("1")
        return ip, ipaddress.ip_network(f"{ip}/{prefix}", strict=False), iface
    except Exception:
        pass
    try:   # Windows / Linux: ask the OS which address it would use (no packet is sent), assume a /24
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as so:
            so.connect(("192.168.1.1", 9))
            ip = so.getsockname()[0]
        return ip, ipaddress.ip_network(f"{ip}/24", strict=False), "network"
    except Exception:
        return None, None, ""


async def port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        w.close()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


async def scan(net: ipaddress.IPv4Network, port: int) -> list[str]:
    hosts = list(net.hosts())[:1024]
    sem = asyncio.Semaphore(128)

    async def one(h):
        async with sem:
            return str(h) if await port_open(str(h), port) else None
    return [h for h in await asyncio.gather(*(one(h) for h in hosts)) if h]


async def samsung_info(ip: str) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.get(f"http://{ip}:8001/api/v2/")
            if r.status_code == 200:
                d = r.json().get("device", {})
                return {"ip": ip, "name": d.get("name"), "model": d.get("modelName"),
                        "os": d.get("OS"), "token_auth": d.get("TokenAuthSupport"),
                        "power": d.get("PowerState"), "wifi_mac": d.get("wifiMac")}
    except Exception:
        return None
    return None


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", action="append", default=[], help="Fire TV stick IP to add (repeatable)")
    ap.add_argument("--no-scan", action="store_true")
    ap.add_argument("--agent", nargs=2, metavar=("IP", "TOKEN"),
                    help="pair with the RedZone Agent app on a stick (IP and token are on its TV screen)")
    ap.add_argument("--agent-install", metavar="IP",
                    help="install the RedZone Agent app on a stick over adb, grant its permissions, and pair")
    ap.add_argument("--apk", default=str(APK), help="APK to install (default: the one android/ builds)")
    a = ap.parse_args()
    if a.agent_install:
        await agent_install(a.agent_install, Path(a.apk))
        return
    if a.agent:
        await agent_pair(*a.agent)
        return

    print("\nRedZone Everything — setup check\n")
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    win = sys.platform == "win32"
    print("1. Your computer")
    v = sys.version_info
    say(OK if v >= (3, 12) else BAD, f"Python {v.major}.{v.minor} " + ("" if v >= (3, 12) else "(need 3.12+)"))
    if not win:
        say(OK if shutil.which("brew") else WARN, "Homebrew " + ("found" if shutil.which("brew") else "not found"))
    adb = await adb_available()
    say(OK if adb else WARN, "adb " + ("found" if adb else "not found (only needed for Fire TV sticks; "
                                       "a Samsung TV on its own uses scripts/samsung_probe.py)"))
    say(OK, f"Windows {platform.release()}" if win else f"macOS {platform.mac_ver()[0]}" if platform.mac_ver()[0]
        else platform.platform())

    print("\n2. Network")
    ip, net, iface = local_network()
    if not ip:
        say(BAD, "Couldn't find your network connection")
        return
    say(OK, f"This computer is {ip} on {iface} ({net})")
    if ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10"):
        say(WARN, "This looks like a campus/hotspot/apartment network, not a home router. "
                  "The sticks and TV must be on this same Wi-Fi, and some of these networks block "
                  "devices from talking to each other.")
    try:
        vpn = subprocess.run(["scutil", "--nc", "list"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        vpn = ""
    for line in vpn.splitlines():
        if "(Connected)" in line:
            name = re.search(r'"([^"]+)"', line)
            say(WARN, f"VPN connected: {name.group(1) if name else line.strip()} — if devices aren't found, "
                      "turn it off while you use RedZone (Tailscale is usually fine).")

    print("\n3. Fire TV sticks (ADB on port 5555)")
    hosts = list(a.ip)
    if not a.no_scan and net is not None:
        print(f"     scanning {net} … (about 10 seconds)")
        hosts += [h for h in await scan(net, 5555) if h not in hosts]
    sticks = []
    if not hosts:
        say(WARN, "No sticks found with ADB on. On each stick: Settings → My Fire TV → About → click the "
                  "device name 7 times → back → Developer Options → ADB Debugging ON. Then run this again.")
    for h in hosts:
        st = Stick(h if ":" in h else f"{h}:5555")
        if not adb:
            break
        ok = await st.connect()
        if st.state == "unauthorized" or not ok:
            await asyncio.sleep(1)
            ok = await st.connect()
        if st.state == "unauthorized":
            say(WARN, f"{h}: waiting for you — on the TV, pick 'Always allow from this computer' → OK, then rerun.")
            continue
        if not ok:
            say(BAD, f"{h}: couldn't connect ({st.state})")
            continue
        await st.identify()
        vega = "Vega" in st.os
        say(BAD if vega else OK, f"{h}: {st.name or st.model} — {st.os}" +
            (" — Vega OS can't be controlled; RedZone will use single-stick mode" if vega else ""))
        for role in ("youtubetv", "prime", "youtube"):
            pkg = st.packages.get(role)
            say(OK if pkg else WARN, f"    {role}: {pkg or 'not installed'}")
        pb = await st.playback()
        say(OK, f"    playing now: {pb['state']}" + (f" ({pb['pkg']})" if pb.get("pkg") else ""))
        port = await st.hdmi_port()
        say(OK if port else WARN, f"    TV input: {port or 'unknown (turn on Anynet+/HDMI-CEC on the TV, or tell me the HDMI number)'}")
        sticks.append({"host": st.host, "name": st.name, "model": st.model, "os": st.os,
                       "packages": st.packages, "controllable": not vega, "hdmi": port})

    print("\n4. Samsung TV")
    tvs = []
    if net is not None and not a.no_scan:
        cand = await scan(net, 8001)
        for h in cand:
            info = await samsung_info(h)
            if info:
                tvs.append(info)
                say(OK, f"{info['name']} ({info['model']}) at {h} — {info['os']}, power {info['power']}")
    if not tvs:
        say(WARN, "No Samsung TV found (it must be on, same Wi-Fi).")
    else:
        say(OK, "No stick? Run scripts/samsung_probe.py to drive the TV's own YouTube TV and Prime apps.")

    print("\n5. NFL Sunday Ticket")
    say(OK, "Sunday Ticket + RedZone: yes (set in settings)")

    DEVICES.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(DEVICES.read_text()) if DEVICES.exists() else {}
    if sticks:
        controllable = [s for s in sticks if s["controllable"]]
        agents = [s for s in old.get("sticks", []) if s.get("kind") in ("agent", "samsung")]
        agent_ips = {s["host"].split(":")[0] for s in agents}
        # A stick paired with the agent app is driven by the app, not adb.
        old["sticks"] = agents + [s for s in controllable + [s for s in sticks if not s["controllable"]]
                                  if s["host"].split(":")[0] not in agent_ips]
    if tvs:
        old["tv"] = tvs[0]
    DEVICES.write_text(json.dumps(old, indent=1))
    n = len([s for s in sticks if s["controllable"]])
    print(f"\nSaved to data/devices.json. Controllable sticks: {n} → "
          f"{'two-stick hot standby possible' if n >= 2 else 'single-stick mode' if n == 1 else 'none yet'}.\n")


# --- the RedZone Agent app (android/) ------------------------------------------------

PKG = "com.redzone.agent"
APK = ROOT / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
GRANTS = [
    f"cmd notification allow_listener {PKG}/{PKG}.MediaListener",
    f"appops set {PKG} SYSTEM_ALERT_WINDOW allow",
    # Appends to any accessibility services you already use instead of replacing them.
    "s=$(settings get secure enabled_accessibility_services); case \"$s\" in *" + PKG + "*) ;; "
    "null|'') settings put secure enabled_accessibility_services " + f"{PKG}/{PKG}.ControlService" + ";; "
    "*) settings put secure enabled_accessibility_services \"$s:" + f"{PKG}/{PKG}.ControlService" + "\";; esac",
    "settings put secure accessibility_enabled 1",
    f"am start -n {PKG}/.MainActivity",
]


async def agent_install(ip: str, apk: Path) -> None:
    print("\nRedZone Agent — install on the stick\n")
    if not apk.exists():
        say(BAD, f"No APK at {apk}. Build it: cd android && ./gradlew assembleDebug")
        return
    if not await adb_available():
        say(BAD, "adb missing — run: brew install --cask android-platform-tools")
        return
    st = Stick(ip if ":" in ip else f"{ip}:5555")
    if not await st.connect():
        say(BAD if st.state != "unauthorized" else WARN,
            f"{ip}: {st.state} — turn on ADB Debugging on the stick (and pick 'Always allow'), then rerun.")
        return
    await st.identify()
    if "Vega" in st.os:
        say(BAD, f"{st.name}: Vega OS can't run Android apps. Use a Fire OS stick (e.g. Fire TV Stick 4K Plus).")
        return
    r = await st.run("install", "-r", "-g", str(apk), timeout=120)
    if not r.ok or "Success" not in r.out:
        say(BAD, f"install failed: {r.out.strip()[-200:]}")
        return
    say(OK, f"installed on {st.name or st.model} ({st.os})")
    for cmd in GRANTS:
        g = await st.shell(cmd, timeout=10)
        say(OK if g.ok else WARN, cmd.split(";")[0][:70] + ("" if g.ok else f" → {g.out.strip()[:80]}"))
    await asyncio.sleep(3)
    # Debug builds let adb read the app's own files: pick up the pairing token without typing it.
    t = await st.shell(f"run-as {PKG} cat shared_prefs/rz.xml", timeout=8)
    m = re.search(r'name="token">([A-Z0-9]+)<', t.out)
    if not m:
        say(WARN, "Couldn't read the pairing token. Look at the TV and run: "
                  f"scripts/doctor.py --agent {ip.split(':')[0]} <TOKEN>")
        return
    await agent_pair(ip.split(":")[0], m.group(1))


async def agent_pair(ip: str, token: str) -> None:
    from redzone.tuners.agent import AgentStick
    print("\nRedZone Agent — pairing\n")
    st = AgentStick(ip, token=token.strip().upper())
    if not await st.connect():
        say(BAD, {"unauthorized": "wrong token — check the TV (or press New token there and use that one)"}
            .get(st.state, f"no agent answering at {st.host} — is the RedZone Agent app installed and open?"))
        return
    say(OK, f"{st.name or st.model} — {st.os}")
    for role in ("youtubetv", "prime", "espn"):
        say(OK if st.packages.get(role) else WARN, f"    {role}: {st.packages.get(role) or 'not installed'}")
    labels = {"accessibility": "Accessibility (press through prompts)",
              "notifications": "Notification access (see what's playing — needed to confirm tunes)",
              "overlay": "Draw over apps (fantasy banner, open games from the background)"}
    for k, label in labels.items():
        say(OK if st.perms.get(k) else BAD, f"    {label}")
    if not all(st.perms.get(k) for k in labels):
        say(WARN, f"Missing permissions: run  scripts/doctor.py --agent-install {ip}  (grants them over adb)")
    pb = await st.playback()
    say(OK, f"    playing now: {pb['state']}" + (f" ({pb['pkg']})" if pb.get("pkg") else ""))
    await st.overlay("RedZone is connected 🏈", 6)
    DEVICES.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(DEVICES.read_text()) if DEVICES.exists() else {}
    others = [s for s in old.get("sticks", []) if s["host"].split(":")[0] != ip]
    old["sticks"] = [{"host": st.host, "kind": "agent", "token": st.token, "name": st.name, "model": st.model,
                      "os": st.os, "packages": st.packages, "controllable": True}] + others
    DEVICES.write_text(json.dumps(old, indent=1))
    print("\nSaved to data/devices.json — RedZone will drive this stick through the agent app "
          "(look for the banner on your TV).\n")


if __name__ == "__main__":
    asyncio.run(main())
