"""Find the Fire TV stick, connect, and switch it the way Auto does (about 3 minutes, TV on, on the stick's input).

    Windows:  firetv-test.bat
    Mac:      .venv/bin/python scripts/firetv_switch_test.py

Before: on the stick, Settings → My Fire TV → About → click the device name 7 times → back → Developer
Options → ADB Debugging ON. The first time, the TV asks to allow this computer: tick "Always allow", OK.
Steps: channel A → channel B (YouTube TV open) → Prime Video → back to A → a rewind check.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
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
    say("Pulse · Fire TV stick test\n\nLooking for the stick (finds it, connects, saves it)…")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "doctor.py")], check=False)
    ch = ChannelMap()
    c = Controller(Config(), ch)
    c.load_devices()
    st = next((s for s in c.sticks if s.kind == "adb"), None)
    if st is None:
        say("\nNo Fire TV stick found. Turn on ADB Debugging on the stick (see the top of this window), "
            "keep the TV on the stick's input, and run this again.")
        return
    await st.connect()
    if st.state != "connected":
        say(f"\nThe stick at {st.host} is {st.state}. On the TV, tick 'Always allow from this computer' → OK, "
            "then run this again.")
        return
    await st.identify()
    if "Vega" in (st.os or ""):
        say(f"\n{st.model}: this is a Vega OS stick, which can't be controlled by other devices. Pulse needs a "
            "Fire OS stick (most Fire TV Sticks before 2025).")
        return
    say(f"\nStick: {st.name or st.model} ({st.os}) at {st.host}")
    apk = ROOT / "apk" / "pulse-tv.apk"
    if apk.exists():
        # The Pulse TV app draws the game cards and REPLAY tag over YouTube TV, and switches faster than adb.
        say("\nInstalling the Pulse TV app on the stick and pairing it (about a minute)…")
        import importlib.util
        spec = importlib.util.spec_from_file_location("pulse_doctor", ROOT / "scripts" / "doctor.py")
        doctor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(doctor)
        await doctor.agent_install(st.host, apk)
        c = Controller(Config(), ch)
        c.load_devices()
        agent = next((s for s in c.sticks if s.kind == "agent" and s.host.split(":")[0] == st.host.split(":")[0]),
                     None)
        if agent is not None and await agent.connect():
            st = agent
            say("Pulse TV app paired: switching through it.")
        else:
            say("The Pulse TV app didn't pair; testing over adb instead (no on-screen graphics).")
    tvsetup.set_use(c.devices_path, st.host)      # Pulse drives the stick now, not the TV's own apps
    picked = []
    for k, v in ch.codes.items():
        if v and all(v != pv for _, pv in picked):
            picked.append((k, v))
    if len(picked) < 2:
        say("Save two different YouTube TV channels first (Setup → Channels on the phone).")
        return
    (a, _), (b, _) = picked[:2]
    pa, pb = PRETTY.get(a, a.upper()), PRETTY.get(b, b.upper())
    steps = [(f"youtubetv:{a}", f"YouTube TV on {pa}"), (f"youtubetv:{b}", f"YouTube TV on {pb} (while it's open)"),
             ("prime:tnf", "Prime Video"), (f"youtubetv:{a}", f"back to YouTube TV on {pa}")]
    results = []
    for target, label in steps:
        app, ref = c._ref(target)
        if app == "prime":
            ref = "test"
        say(f"→ {label}…")
        t0 = time.monotonic()
        res = await TUNERS[app].tune(st, ref, target)
        took = time.monotonic() - t0
        say(f"  Pulse: {'ok' if res.ok else 'FAILED: ' + res.error} in {took:.0f}s ({'; '.join(res.steps[-2:])})")
        await asyncio.sleep(2)
        results.append((label, yes(f"Is the TV showing {label.split(' (')[0].replace('back to ', '')}?"), took))

    say(f"\n→ Rewind test on {pa}. Watch the game clock or the time bar.")
    key, step_s = c.cfg.get("replay.seek_key", "KEYCODE_MEDIA_REWIND"), 10.0
    await st.seek_back(30, key, step_s)
    rewound = yes("Pulse asked for 30 seconds back. Did it jump back and keep playing?")
    results.append(("rewinding YouTube TV", rewound, 0.0))
    if st.kind == "agent":
        say("\n→ The TV graphics: game card, REPLAY tag, score strip (about 40 s, the channel doesn't change).")
        import importlib.util
        spec = importlib.util.spec_from_file_location("pulse_demo", ROOT / "scripts" / "stick_graphics_demo.py")
        demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(demo)
        await demo.main([])
        results.append(("graphics over YouTube TV",
                        yes("Did you see the game card, the REPLAY tag and the score strip over the video?"), 0.0))
    say("\nResults:")
    for label, ok, took in results:
        say(f"  {'✅' if ok else '❌'} {label}" + (f" ({took:.0f}s)" if took else ""))
    say("\nRestart Pulse (start-windows.bat) so it drives the stick. Send Claude everything above this line.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("\nStopped.")
