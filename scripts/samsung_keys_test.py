"""Two more things to learn about YOUR Samsung TV (about 3 minutes, TV on):

    Windows:  samsung-keys-test.bat
    Mac:      .venv/bin/python scripts/samsung_keys_test.py

1. Do remote buttons sent from this computer reach the TV? (volume up/down, then Home)
   If yes, Pulse can always get to a channel by pressing through YouTube TV's live guide.
2. Will YouTube TV take a channel the way a phone sends it (DIAL)? Your TV answered 403 ("not allowed")
   last time, which means the app is listening; phones say who they are, so this tries that.
What works is saved to data/devices.json.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone.channels import ChannelMap  # noqa: E402
from redzone.tuners.samsung import SamsungStick  # noqa: E402

DEVICES = ROOT / "data" / "devices.json"
# Who a phone says it is when it casts. Tried in order; "" = say nothing.
ORIGINS = ["https://tv.youtube.com", "https://www.youtube.com", "package:com.google.android.apps.youtube.unplugged",
           "package:com.google.ios.youtubeunplugged", "https://m.youtube.com", ""]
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


async def pick_account(tv: SamsungStick, keys_ok: bool) -> None:
    """YouTube TV starting from closed shows "Who's watching?" with the last-used account highlighted."""
    await asyncio.sleep(6)
    if keys_ok:
        say("    (pressing OK on the account page, if it's showing)")
        await tv.key("KEY_ENTER")
    else:
        say("    If the account page shows, pick your account with the remote now.")
    await asyncio.sleep(8)


async def main() -> None:
    d = json.loads(DEVICES.read_text()) if DEVICES.exists() else {}
    dev = next((x for x in d.get("sticks", []) if x.get("kind") == "samsung"), None)
    if not dev:
        say("Run samsung-test.bat first: it finds and pairs the TV.")
        return
    tv = SamsungStick(dev["host"], name=dev.get("name", ""), packages=dict(dev.get("packages") or {}))
    tv.state = "connected"
    yttv = tv.packages.get("youtubetv", "PvWgqxV3Xa.YouTubeTV")
    say(f"\nPulse · buttons and phone-style channels on {dev.get('name') or dev['host']}\n")

    say("1. Remote buttons from this computer")
    say("  Watch the TV: the volume goes up two steps, then back down.")
    await tv.key("KEY_VOLUP", "KEY_VOLUP")
    await asyncio.sleep(1.5)
    await tv.key("KEY_VOLDOWN", "KEY_VOLDOWN")
    keys_ok = yes("Did you see the volume bar move?")
    if keys_ok:
        say("  Now it goes to the TV's home screen.")
        await tv.key("KEY_HOME")
        await asyncio.sleep(3)
        keys_ok = yes("Did it go to the home screen?")
    dev["keys"] = keys_ok
    say("  ✅ Buttons work." if keys_ok else "  ❌ Buttons don't reach the TV.")

    say("\n2. YouTube TV channel, the way a phone sends it")
    say(f"  What the TV says about YouTube TV: {await tv.dial_info('YouTubeTV')}")
    codes = [(k, v) for k, v in ChannelMap().codes.items() if v][:2]
    if not codes:
        say("  No saved channel links: run samsung-test.bat first.")
    else:
        name, code = codes[0]
        found = None
        for origin in ORIGINS:
            await tv.close_app(yttv)
            st = await tv.dial("YouTubeTV", f"v={code}", origin=origin)
            say(f"  As '{origin or 'nobody'}': TV said {st}")
            if st in (200, 201):
                await pick_account(tv, keys_ok)
                if yes(f"Is YouTube TV playing {name.upper()}?"):
                    found = origin
                    break
                if yes("Did YouTube TV at least open?"):
                    say("  (It opened but not on the channel: trying the link a different way.)")
                    for body in (f"url=https://tv.youtube.com/watch/{code}", f"https://tv.youtube.com/watch/{code}",
                                 f"watch/{code}"):
                        await tv.close_app(yttv)
                        st2 = await tv.dial("YouTubeTV", body, origin=origin)
                        say(f"    body '{body[:40]}': TV said {st2}")
                        if st2 in (200, 201):
                            await pick_account(tv, keys_ok)
                            if yes(f"Is it on {name.upper()} now?"):
                                found = origin
                                dev["dial_body"] = body.replace(code, "{code}")
                                break
                    if found is not None:
                        break
        if found is not None:
            dev["dial_origin"] = found
            dev.setdefault("deeplink", {})["youtubetv"] = "v+dial:YouTubeTV"
            say("  ✅ Channel jumps work the phone way. Pulse will use it.")
        else:
            say("  ❌ YouTube TV won't take a channel this way.")

    dev["keys_tested"] = time.strftime("%Y-%m-%d %H:%M")
    DEVICES.write_text(json.dumps(d, indent=1))
    say("\nSaved. Send Claude everything above this line.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("\nStopped.")
