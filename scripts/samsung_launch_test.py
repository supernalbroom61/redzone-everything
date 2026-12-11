"""Which way of opening an app does YOUR Samsung TV accept? (About 5 minutes, TV on.)

    Windows:  samsung-launch-test.bat
    Mac:      .venv/bin/python scripts/samsung_launch_test.py

Run scripts/samsung_probe.py first (it pairs and finds the TV). For YouTube TV, then Prime Video, this
goes home, tries one way to open the app, prints exactly what the TV answered, and asks if it opened.
What works is saved to data/devices.json and Pulse uses it from then on. Last, it tries the "phone" way
(DIAL) to jump YouTube TV to a channel.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone.channels import ChannelMap  # noqa: E402
from redzone.tuners.samsung import TIZEN_APPS, TOKEN_FILE, SamsungStick  # noqa: E402

DEVICES = ROOT / "data" / "devices.json"
DIAL_NAMES = {"youtubetv": ["YouTubeTV", "YouTube TV", "YTTV", "YouTubeUnplugged"],
              "prime": ["AmazonInstantVideo", "PrimeVideo", "Amazon"]}
LABEL = {"youtubetv": "YouTube TV", "prime": "Prime Video"}
for _f in (sys.stdout, sys.stderr):
    try:
        _f.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def say(t: str = "") -> None:
    print(t, flush=True)


def yes(q: str) -> bool:
    while True:
        a = input(f"  {q} [y/n] ").strip().lower()[:1]
        if a in ("y", "n"):
            return a == "y"


def ws_raw(ip: str, message: dict, listen_s: float = 4.0) -> list[str]:
    """Send one message on the TV's websocket and return everything it says back for a few seconds."""
    from samsungtvws import SamsungTVWS
    tv = SamsungTVWS(host=ip, port=8002, token_file=str(TOKEN_FILE), name="Pulse", timeout=8)
    out: list[str] = []
    try:
        conn = tv.open()
        conn.send(json.dumps(message))
        conn.settimeout(listen_s)
        end = time.time() + listen_s
        while time.time() < end:
            try:
                msg = conn.recv()
            except Exception:
                break
            if msg:
                out.append(msg[:220])
    except Exception as e:
        out.append(f"error: {type(e).__name__}: {e}")
    finally:
        try:
            tv.close()
        except Exception:
            pass
    return out


def launch_msg(app_id: str, action: str) -> dict:
    return {"method": "ms.channel.emit", "params": {"event": "ed.apps.launch", "to": "host",
            "data": {"appId": app_id, "action_type": action, "metaTag": ""}}}


async def reset(tv: SamsungStick, app_id: str) -> None:
    await tv.close_app(app_id)
    await tv.key("KEY_HOME")
    await asyncio.sleep(2.5)


async def main() -> None:
    d = json.loads(DEVICES.read_text()) if DEVICES.exists() else {}
    dev = next((x for x in d.get("sticks", []) if x.get("kind") == "samsung"), None)
    if not dev:
        say("Run samsung-test.bat first: it finds and pairs the TV.")
        return
    ip = dev["host"]
    tv = SamsungStick(ip, name=dev.get("name", ""), packages=dict(dev.get("packages") or {}))
    tv.state = "connected"
    say(f"\nPulse · which way opens apps on {dev.get('name') or ip} ({dev.get('model', '')})\n")

    try:
        ids = await tv._ws_call(lambda w: w.app_list(), timeout=15)
    except Exception:
        ids = None
    say(f"The TV's own app list: {'available' if ids else 'not available (normal on newer TVs)'}")
    for x in ids or []:
        n = (x.get("name") or "").lower()
        if "youtube tv" in n:
            tv.packages["youtubetv"] = x.get("appId")
        elif "prime" in n:
            tv.packages["prime"] = x.get("appId")

    works: dict[str, str] = {}
    openers: dict[str, str] = {}
    for role in ("youtubetv", "prime"):
        label = LABEL[role]
        cands = [tv.packages.get(role)] + [i for i in TIZEN_APPS[role] if i != tv.packages.get(role)]
        cands = [c for c in cands if c and await tv.app_status(c) is not None]
        say(f"\n=== {label}: installed as {', '.join(cands) or 'not found'}")
        if not cands:
            continue
        found = None
        for app_id in cands:
            tries = [("websocket DEEP_LINK", lambda a=app_id: ws_raw(ip, launch_msg(a, "DEEP_LINK")), "none+deep"),
                     ("websocket NATIVE_LAUNCH", lambda a=app_id: ws_raw(ip, launch_msg(a, "NATIVE_LAUNCH")), "none+native"),
                     ("websocket application.start", lambda a=app_id: ws_raw(ip, {"method": "ms.application.start",
                                                                                   "params": {"id": a}}), "none+start")]
            for name, fn, style in tries:
                await reset(tv, app_id)
                say(f"\n  {name} ({app_id})…")
                for line in await asyncio.to_thread(fn):
                    say(f"    TV said: {line}")
                await asyncio.sleep(7)
                if yes(f"Did {label} open?"):
                    found = (app_id, style)
                    break
            if found:
                break
            await reset(tv, app_id)
            say(f"\n  REST open ({app_id})…")
            try:
                async with httpx.AsyncClient(timeout=6, trust_env=False) as c:
                    r = await c.post(f"http://{ip}:8001/api/v2/applications/{app_id}")
                say(f"    TV said: HTTP {r.status_code} {r.text[:120]}")
            except (httpx.HTTPError, OSError) as e:
                say(f"    TV said: {e}")
            await asyncio.sleep(7)
            if yes(f"Did {label} open?"):
                found = (app_id, "none+rest")
                break
        if not found:
            for dn in DIAL_NAMES[role]:
                await reset(tv, cands[0])
                st = await tv.dial(dn)
                say(f"\n  DIAL '{dn}': TV said {st}")
                if st in (200, 201):
                    await asyncio.sleep(7)
                    if yes(f"Did {label} open?"):
                        found = (cands[0], f"none+dial:{dn}")
                        break
        if found:
            tv.packages[role] = found[0]
            openers[role] = found[1]
            if role != "youtubetv":   # YouTube TV only counts once it can pick the channel too (below)
                works[role] = found[1]
            say(f"  ✅ {label} opens with: {found[1]}")
        else:
            say(f"  ❌ Nothing opened {label}.")

    # The phone way to pick a YouTube TV channel: DIAL with the channel's code.
    ch = ChannelMap()
    codes = [(k, v) for k, v in ch.codes.items() if v][:2]
    if codes:
        say("\n=== YouTube TV channel by DIAL (the way a phone starts YouTube)")
        for dn in DIAL_NAMES["youtubetv"]:
            st = await tv.dial(dn, f"v={codes[0][1]}")
            say(f"  DIAL '{dn}' with {codes[0][0].upper()}: TV said {st}")
            if st in (200, 201):
                await asyncio.sleep(9)
                if yes(f"Is YouTube TV on {codes[0][0].upper()}?"):
                    works["youtubetv"] = f"v+dial:{dn}"
                    say("  ✅ Channel jumps work this way.")
                break

    dev["packages"] = tv.packages
    dev.setdefault("deeplink", {}).update(works)
    dev["openers"] = openers
    dev["launch_tested"] = time.strftime("%Y-%m-%d %H:%M")
    DEVICES.write_text(json.dumps(d, indent=1))
    say(f"\nSaved: {works or 'nothing worked'}. Send Claude everything above this line.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("\nStopped.")
