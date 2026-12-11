"""Switch the TV exactly the way Auto does, and check each switch (about 3 minutes, TV on).

    Windows:  samsung-switch-test.bat
    Mac:      .venv/bin/python scripts/samsung_switch_test.py

Uses what the earlier tests saved (data/devices.json) and your saved YouTube TV channels:
  channel A -> channel B (YouTube TV already open) -> Prime Video -> back to channel A
  -> a highlight clip in YouTube -> back to channel A.
With YouTube TV open, Pulse changes channel inside it over the cast link (no close, no restart). When you
confirm that worked, it's saved ("cast_ok" in data/devices.json) and Pulse never restarts an open YouTube TV.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone.channels import PRETTY, ChannelMap  # noqa: E402
from redzone.config import Config  # noqa: E402
from redzone.control import Controller  # noqa: E402
from redzone.tuners.tuners import TUNERS  # noqa: E402
from redzone import tvsetup  # noqa: E402

CLIP = "jNQXAC9IVRw"   # any public YouTube video works as a stand-in for a highlight clip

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


async def main() -> None:
    ch = ChannelMap()
    c = Controller(Config(), ch)
    c.load_devices()
    tv = next((s for s in c.sticks if s.kind == "samsung"), None)
    if tv is None:
        say("No Samsung TV saved: run samsung-test.bat first.")
        return
    await tv.connect()
    if not tv.packages:
        await tv.identify()
    names = [k for k, v in ch.codes.items() if v][:2]
    if len(names) < 2:
        say("Save two YouTube TV channels first (samsung-test.bat asks for them).")
        return
    a, b = names
    pa, pb = PRETTY.get(a, a.upper()), PRETTY.get(b, b.upper())
    say(f"\nPulse · switching like Auto on {tv.name or tv.host}")
    say(f"  YouTube TV: {tv.deeplink.get('youtubetv', '-')} · Prime: {tv.deeplink.get('prime', '-')}\n")

    steps = [(f"youtubetv:{a}", f"YouTube TV on {pa}", f"YouTube TV on {pa}"),
             (f"youtubetv:{b}", f"YouTube TV on {pb} (switching while it's open)", f"YouTube TV on {pb}"),
             ("prime:tnf", "Prime Video", "Prime Video"),
             (f"youtubetv:{a}", f"back to YouTube TV on {pa}, from Prime", f"YouTube TV on {pa}"),
             (f"youtube:{CLIP}", "a highlight clip in the YouTube app", "a YouTube video"),
             (f"youtubetv:{a}", f"back to YouTube TV on {pa}, from the clip", f"YouTube TV on {pa}")]
    results = []
    cast_seen, cast_good = False, True

    async def step(target, label, shows):
        nonlocal cast_seen, cast_good
        app, ref = c._ref(target)
        if app == "prime":
            ref = "test"
        say(f"→ {label}…")
        t0 = time.monotonic()
        res = await TUNERS[app].tune(tv, ref, target)
        took = time.monotonic() - t0
        how = "; ".join(res.steps[-2:])
        say(f"  Pulse: {'ok' if res.ok else 'FAILED: ' + res.error} in {took:.0f}s ({how})")
        if "picked the last-used account" in how:
            say("  (a full start of the app, with Who's watching?)")
        lounge = getattr(tv, "_lounge", None)
        if lounge is not None and lounge.last_error:
            say(f"  cast link: {lounge.last_error}")
        await asyncio.sleep(3)
        ok = yes(f"Is the TV showing {shows}?")
        if "changed channel" in how:
            cast_seen = True
            cast_good = cast_good and ok
        return label, ok, took, how

    for target, label, shows in steps:
        r = await step(target, label, shows)
        if "changed channel" in r[3] and not r[1] and tv.cast_theme == "cl":
            say("  Trying the cast link the other way YouTube TV may want it…")
            tv.cast_theme, tv._lounge = "up", None
            cast_good = True
            r = await step(target, label + " (second way)", shows)
        results.append(r[:3])
    say("\nResults:")
    for label, ok, took in results:
        say(f"  {'✅' if ok else '❌'} {label} ({took:.0f}s)")
    if cast_seen:
        path = c.devices_path
        tvsetup.set_option(path, tv.host, "cast_ok", cast_good)
        tvsetup.set_option(path, tv.host, "cast", cast_good)
        if cast_good:
            tvsetup.set_option(path, tv.host, "cast_theme", tv.cast_theme)
            say("\nChanging channel inside the open YouTube TV works: saved. Pulse won't restart it anymore.")
        else:
            say("\nThe cast link didn't change the channel: saved, so Pulse restarts YouTube TV as before.")
    else:
        say("\nThe cast link was never used (see the 'cast link:' lines above for why).")
    say("\nSend Claude everything above this line.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("\nStopped.")
