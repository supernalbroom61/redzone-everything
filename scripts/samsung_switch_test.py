"""Switch the TV exactly the way Auto does, and check each switch (about 3 minutes, TV on).

    Windows:  samsung-switch-test.bat
    Mac:      .venv/bin/python scripts/samsung_switch_test.py

Uses what the earlier tests saved (data/devices.json) and your saved YouTube TV channels:
  channel A -> channel B (YouTube TV already open) -> Prime Video -> back to channel A, then a rewind check.
With YouTube TV open, Pulse changes channel inside it over the cast link (no close, no restart). When you
confirm that worked, it's saved ("lounge_ok" in data/devices.json) and Pulse never restarts an open YouTube TV.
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
    saved = [(k, v) for k, v in ch.codes.items() if v]
    picked: list[tuple[str, str]] = []
    for k, v in saved:                      # two channels with different links (the same link = the same channel)
        if all(v != pv for _, pv in picked):
            picked.append((k, v))
        if len(picked) == 2:
            break
    if len(picked) < 2:
        say("Save two different YouTube TV channels first (Setup → Channels on the phone).")
        if len(saved) >= 2:
            say("  These channels all have the same link, so they're really one channel:")
            for k, v in saved[:6]:
                say(f"    {PRETTY.get(k, k.upper())}: {v}")
        return
    (a, code_a), (b, code_b) = picked
    pa, pb = PRETTY.get(a, a.upper()), PRETTY.get(b, b.upper())
    dupes = [PRETTY.get(k, k.upper()) for k, v in saved if v in (code_a, code_b) and k not in (a, b)]
    tv.cast = True                          # always try the cast link here, whatever an earlier run saved
    say(f"\nPulse · switching like Auto on {tv.name or tv.host}")
    say(f"  YouTube TV: {tv.deeplink.get('youtubetv', '-')} · Prime: {tv.deeplink.get('prime', '-')}")
    say(f"  {pa} = {code_a} · {pb} = {code_b}")
    if dupes:
        say(f"  Note: {', '.join(dupes)} share a link with one of these; fix them in Setup → Channels.")
    say("")

    steps = [(f"youtubetv:{a}", f"YouTube TV on {pa}", f"YouTube TV on {pa}"),
             (f"youtubetv:{b}", f"YouTube TV on {pb} (changing channel while it's open)", f"YouTube TV on {pb}"),
             ("prime:tnf", "Prime Video", "Prime Video"),
             (f"youtubetv:{a}", f"back to YouTube TV, now on {pa}, from Prime", f"YouTube TV on {pa}")]
    results = []
    cast_tries = []                         # (worked?) for every switch that went over the cast link

    async def step(target, label, shows):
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
            lounge.last_error = ""
        await asyncio.sleep(3)
        ok = yes(f"Is the TV showing {shows}?")
        if "changed channel" in how:
            cast_tries.append(ok)
            if not ok:     # the TV didn't change: don't let Pulse think it's on the new channel
                tv._showing.clear()
        return label, ok, took, how

    for target, label, shows in steps:
        r = await step(target, label, shows)
        if "changed channel" in r[3] and not r[1] and tv.cast_theme == "cl":
            say("  Trying the cast link the other way YouTube TV may want it…")
            tv.cast_theme, tv._lounge = "up", None
            r = await step(target, label + " (second way)", shows)
        results.append(r[:3])

    # Rewind: replays of missed plays happen on the game's own stream, like NFL RedZone's own whiparounds.
    say(f"\n→ Rewind test on {pa}. Watch the game clock or the time bar.")
    rewind = None
    for key in ("KEY_REWIND", "KEY_LEFT"):
        await tv.key(*[key] * 3)
        await asyncio.sleep(0.8)
        await tv.key("KEY_PLAY")         # Pulse presses Play after a rewind, so it doesn't sit paused
        await asyncio.sleep(2)
        if yes(f"Pressed {key.replace('KEY_', '').title()} 3 times, then Play. Did it jump back and keep playing?"):
            while True:
                got = input("  About how many seconds back in total? (e.g. 30) ").strip()
                if got.replace(".", "", 1).isdigit() and float(got) > 0:
                    rewind = (key, float(got) / 3)
                    break
            break
    results.append(("rewinding YouTube TV", rewind is not None, 0.0))

    say("\nResults:")
    for label, ok, took in results:
        say(f"  {'✅' if ok else '❌'} {label}" + (f" ({took:.0f}s)" if took else ""))
    path = c.devices_path
    cast_good = bool(cast_tries) and all(cast_tries)
    if cast_tries:
        tvsetup.set_option(path, tv.host, "lounge_ok", cast_good)
        if cast_good:
            tvsetup.set_option(path, tv.host, "cast_theme", tv.cast_theme)
            say("\nChanging channel inside the open YouTube TV works: saved. Pulse won't restart it anymore.")
        else:
            say("\nThe cast link didn't change the channel: saved, so a channel change restarts YouTube TV.")
    else:
        tvsetup.set_option(path, tv.host, "lounge_ok", False)
        say("\nThe cast link was never used (see the 'cast link:' lines above for why).")
    if rewind:
        tvsetup.set_option(path, tv.host, "can_rewind", True)
        tvsetup.set_option(path, tv.host, "rewind_key", rewind[0])
        tvsetup.set_option(path, tv.host, "rewind_step_s", round(rewind[1], 1))
        say(f"Rewind works ({rewind[1]:.0f} s a press): saved. Missed plays replay on their own YouTube TV stream.")
    else:
        tvsetup.set_option(path, tv.host, "can_rewind", False)
        say("Rewind didn't work: saved. Pulse switches to big plays live instead of replaying them.")
    say("\nRestart Pulse (start-windows.bat) so it uses these. Send Claude everything above this line.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("\nStopped.")
