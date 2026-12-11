"""Switch the TV exactly the way Auto does, and check each switch (about 3 minutes, TV on).

    Windows:  samsung-switch-test.bat
    Mac:      .venv/bin/python scripts/samsung_switch_test.py

Uses what the earlier tests saved (data/devices.json) and your saved YouTube TV channels:
  channel A -> channel B (YouTube TV already open) -> Prime Video -> back to channel A.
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
             (f"youtubetv:{a}", f"back to YouTube TV on {pa}", f"YouTube TV on {pa}")]
    results = []
    for target, label, shows in steps:
        app, ref = c._ref(target)
        if app == "prime":
            ref = "test"
        say(f"→ {label}…")
        t0 = time.monotonic()
        res = await TUNERS[app].tune(tv, ref, target)
        took = time.monotonic() - t0
        say(f"  Pulse: {'ok' if res.ok else 'FAILED: ' + res.error} in {took:.0f}s ({'; '.join(res.steps[-2:])})")
        await asyncio.sleep(3)
        ok = yes(f"Is the TV showing {shows}?")
        results.append((label, ok, took))
    say("\nResults:")
    for label, ok, took in results:
        say(f"  {'✅' if ok else '❌'} {label} ({took:.0f}s)")
    say("\nSend Claude everything above this line.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("\nStopped.")
