"""Samsung TV test: can RedZone drive YouTube TV and Prime Video on your Samsung, with no stick?

Run it with the TV ON and this computer on the same Wi-Fi:

    Windows:  samsung-test.bat                       (or: .venv\\Scripts\\python scripts\\samsung_probe.py)
    Mac:      .venv/bin/python scripts/samsung_probe.py
    Add --ip 192.168.1.50 if it can't find the TV.

What it does, asking you at each step:
  1. finds the TV and pairs (the TV asks you to Allow "RedZone Everything" once)
  2. checks that YouTube TV and Prime Video are installed, and whether the TV says which app is on screen
  3. opens YouTube TV on two channels you pick, a few different ways, and asks if it landed on each
  4. opens Prime Video
Then it saves what worked to data/devices.json, so `python -m redzone` drives this TV.
It only opens apps and changes channels; it never changes a setting on the TV.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import socket
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone.channels import PRETTY, ChannelMap, parse_yttv_link  # noqa: E402
from redzone.tuners.samsung import TIZEN_APPS, SamsungStick, deep_link_meta  # noqa: E402

DEVICES = ROOT / "data" / "devices.json"
STYLES = ["url", "path", "v"]     # deep-link formats to try, most likely first
for _f in (sys.stdout, sys.stderr):
    try:
        _f.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def say(text: str = "") -> None:
    print(text, flush=True)


def ask(q: str, choices: str = "yn") -> str:
    while True:
        a = input(f"  {q} [{'/'.join(choices)}] ").strip().lower()[:1]
        if a in choices:
            return a
        say(f"  Please type one of: {', '.join(choices)}")


def lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 9))
            return s.getsockname()[0]
    except OSError:
        return None


async def tv_info(ip: str) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=2.5, trust_env=False) as c:
            r = await c.get(f"http://{ip}:8001/api/v2/")
        if r.status_code == 200:
            return r.json().get("device") or None
    except (httpx.HTTPError, OSError, ValueError):
        return None
    return None


async def find_tv() -> tuple[str, dict] | None:
    ip = lan_ip()
    if not ip:
        return None
    net = ipaddress.ip_network(f"{ip}/24", strict=False)
    say(f"  Looking for the TV on {net} (about 15 seconds)…")
    sem = asyncio.Semaphore(64)

    async def one(h: str):
        async with sem:
            try:
                _, w = await asyncio.wait_for(asyncio.open_connection(h, 8001), 0.6)
                w.close()
            except (OSError, asyncio.TimeoutError):
                return None
            d = await tv_info(h)
            return (h, d) if d else None
    found = [x for x in await asyncio.gather(*(one(str(h)) for h in net.hosts())) if x]
    return found[0] if found else None


def get_links(ch: ChannelMap) -> list[tuple[str, str]]:
    """Two YouTube TV channels to test with: from saved links, or pasted now."""
    have = [(k, v) for k, v in ch.codes.items() if v]
    if len(have) >= 2 and ask(f"Use your saved channels {PRETTY.get(have[0][0], have[0][0])} and "
                              f"{PRETTY.get(have[1][0], have[1][0])} for the test?") == "y":
        return have[:2]
    say("""
  I need two YouTube TV channel links. On this computer:
    1. Open tv.youtube.com in a browser and sign in.
    2. Click LIVE at the top. Click a channel's logo (say ESPN): it starts playing.
    3. Copy the address from the address bar (it looks like tv.youtube.com/watch/AbCdEfGhIjK?…).
  Do that for two different channels.""")
    out = []
    while len(out) < 2:
        name = input(f"\n  Channel {len(out) + 1} name (e.g. espn, cbs, fox, nbc, tnt): ").strip().lower().replace(" ", "")
        link = input("  Paste its link: ").strip()
        code = parse_yttv_link(link)
        if not name or not code:
            say("  That doesn't look like a YouTube TV watch link. Try again.")
            continue
        ch.codes[name] = code
        ch.save()
        out.append((name, code))
    return out


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", help="the TV's IP address (Settings → General → Network → Network Status)")
    a = ap.parse_args()

    say("\nRedZone · Samsung TV test\n")
    say("1. Finding your TV")
    if a.ip:
        info = await tv_info(a.ip)
        found = (a.ip, info) if info else None
    else:
        found = await find_tv()
    if not found:
        say("  ❌ No Samsung TV answered. Check: the TV is ON (not standby), this computer is on the same Wi-Fi,\n"
            "     and no VPN is on. Or find the TV's address (TV: Settings → General → Network → Network Status)\n"
            "     and run this again with --ip <that address>.")
        return
    ip, info = found
    say(f"  ✅ {info.get('name')} · model {info.get('modelName')} · {ip}")
    if str(info.get("TokenAuthSupport")).lower() != "true":
        say("  ⚠️  This TV is older than 2016: launching apps may not work.")

    tv = SamsungStick(ip, name=info.get("name") or "Samsung TV", model=info.get("modelName") or "")
    tv.state = "connected"

    say("\n2. Pairing")
    say("  Watch the TV: a box asks to allow \"RedZone Everything\". Pick ALLOW with the TV remote.")
    paired = False
    for _ in range(3):
        if await tv.pair():
            paired = True
            break
        say("  … no answer yet." if tv.state != "unauthorized" else "  … the TV said no (Deny).")
        if ask("Try again?") != "y":
            break
    if paired:
        say("  ✅ Paired. The TV won't ask again.")
    else:
        say("  ❌ Not paired. On the TV: Settings → General → External Device Manager → Device Connection Manager\n"
            "     → Access Notification: First Time Only, and make sure RedZone isn't in the Deny list. Then rerun.")
        return

    say("\n3. Apps")
    await tv.identify()
    for role, label in (("youtubetv", "YouTube TV"), ("prime", "Prime Video")):
        say(f"  {'✅' if tv.packages.get(role) else '❌'} {label}: "
            f"{'installed' if tv.packages.get(role) else 'not found under its usual ID'}")
    if not tv.packages.get("youtubetv") or not tv.packages.get("prime"):
        try:
            apps = await tv._ws_call(lambda w: w.app_list(), timeout=15) or []
        except Exception:
            apps = []
        for x in apps:
            n = (x.get("name") or "").lower()
            if "youtube tv" in n and not tv.packages.get("youtubetv"):
                tv.packages["youtubetv"] = x.get("appId")
            if "prime" in n and not tv.packages.get("prime"):
                tv.packages["prime"] = x.get("appId")
        if apps:
            say(f"  Found by name: YouTube TV {tv.packages.get('youtubetv') or '-'}, Prime {tv.packages.get('prime') or '-'}")
    if not tv.packages.get("youtubetv"):
        say("  Install YouTube TV from the TV's Apps store, then run this again.")

    results: dict[str, str] = {}
    if tv.packages.get("youtubetv"):
        say("\n4. YouTube TV channels")
        ch = ChannelMap()
        (n1, c1), (n2, c2) = get_links(ch)
        p1, p2 = PRETTY.get(n1, n1.upper()), PRETTY.get(n2, n2.upper())
        app = tv.packages["youtubetv"]
        style_ok = None
        for i, style in enumerate(STYLES, 1):
            say(f"\n  Try {i} of {len(STYLES)}: opening YouTube TV on {p1}…")
            r = await tv.view(f"https://tv.youtube.com/watch/{c1}", app, style=style)
            if not r.ok:
                say(f"    couldn't open it: {r.out}")
                continue
            await asyncio.sleep(9)
            a1 = ask(f"Is YouTube TV playing {p1} now? (n = some other channel or a menu)", "yn")
            if a1 != "y":
                continue
            say(f"  Now switching to {p2}…")
            await tv.view(f"https://tv.youtube.com/watch/{c2}", app, style=style)
            await asyncio.sleep(9)
            if ask(f"Did it switch to {p2}?", "yn") == "y":
                style_ok = style
                break
        if style_ok:
            say(f"  ✅ Channel jumps work ({style_ok}). Auto can switch YouTube TV channels on this TV.")
        else:
            say("  ⚠️  None of the jumps landed. Auto can still open YouTube TV and Prime, but can't pick the\n"
                "     channel inside YouTube TV on this TV. Tell Claude what you saw on each try.")
        results["youtubetv"] = style_ok or "none"

        say("\n5. Which app is on screen")
        st = await tv.app_status(app)
        vis = (st or {}).get("visible")
        say(f"  The TV reports YouTube TV: running={st and st.get('running')}, on screen={vis}")
        if vis:
            say("  ✅ Auto can tell when you leave for another app or the home screen, and pause itself.")
        else:
            say("  ⚠️  This TV doesn't say which app is on screen: Auto can't notice you took over the TV.\n"
                "     Use Pause on the phone when you want the TV to yourself.")

    if tv.packages.get("prime"):
        say("\n6. Prime Video")
        await tv.view("https://app.primevideo.com", tv.packages["prime"], style="none")
        await asyncio.sleep(8)
        if ask("Did Prime Video open?", "yn") == "y":
            say("  ✅ For Thursday Night Football, Auto opens Prime; pick the game once with the remote.\n"
                "     Going back to Prime later usually picks up where it was.")
        results["prime"] = "none"

    d = json.loads(DEVICES.read_text()) if DEVICES.exists() else {}
    others = [s for s in d.get("sticks", []) if s.get("host") != ip]
    d["sticks"] = [{"kind": "samsung", "host": ip, "name": tv.name, "model": tv.model,
                    "packages": tv.packages, "deeplink": results, "tested": time.strftime("%Y-%m-%d %H:%M")}] + others
    d["tv"] = {"ip": ip, "name": info.get("name"), "model": info.get("modelName"), "os": info.get("OS")}
    DEVICES.parent.mkdir(parents=True, exist_ok=True)
    DEVICES.write_text(json.dumps(d, indent=1))
    say(f"\nSaved to {DEVICES}. Start RedZone (start-windows.bat, or python -m redzone):\n"
        "it will drive this TV. It starts in dry run: on the phone, Settings → turn TV control on.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("\nStopped.")
