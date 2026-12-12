"""Field test for "Show several games at once" (docs/MULTIVIEW.md). Writes data/multiview_report.txt.

    .venv/bin/python scripts/multiview_test.py                  # YouTube TV's Multiview on the Fire TV stick
    .venv/bin/python scripts/multiview_test.py --samsung        # the Samsung's own Multi View keys

YouTube TV (stick): put a live game on in YouTube TV first, then run it and answer the questions. It never buys or
changes anything: it reads the screen, presses down / the Multiview button / arrows / Back, and saves each
screen it reads to data/mv_*.xml so the wording and box positions can be checked. It answers:
  1. can Pulse read the stick's screen (Pulse TV 0.6 /ui, or ADB debugging)?
  2. is there a Multiview button under a live game, and what is it called?
  3. (you build a Multiview with 2+ games by hand, then press Enter) where are the boxes, and can the
     highlight be seen?
  4. does a right press move the highlight AND the sound? after the highlight fades, does the first press move it
     or only show it (then `multiview.wake_key` is needed)?
  5. does Select go full screen and Back return to the boxes?
Samsung: presses each key that might open Multi View (one at a time), asks whether it opened, and prints the
setting to save. Pulse can't see the Samsung's screen, so your answers are the only check.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone.tuners import screen_nav as nav  # noqa: E402
from redzone.tuners import yttv_multiview as ym  # noqa: E402
from redzone.tuners.samsung_multiview import TRY_KEYS  # noqa: E402

DATA = ROOT / "data"
OUT: list[str] = []


def say(s: str = "") -> None:
    print(s)
    OUT.append(s)


def ask(q: str) -> bool:
    a = input(f"{q} [y/n] ").strip().lower()
    OUT.append(f"{q} -> {a}")
    return a.startswith("y")


def devices() -> list[dict]:
    p = DATA / "devices.json"
    return (json.loads(p.read_text()) if p.exists() else {}).get("sticks", [])


async def stick_from_devices():
    from redzone.tuners.adb import Stick
    from redzone.tuners.agent import AgentStick
    for s in devices():
        if s.get("kind") == "agent":
            return AgentStick(s["host"], token=s.get("token", ""))
    for s in devices():
        if s.get("kind") in (None, "", "adb"):
            return Stick(s["host"])
    return None


async def save(rd, name: str):
    xml = await rd.ui_xml()
    (DATA / f"mv_{name}.xml").write_text(xml or "")
    return nav.parse_ui(xml)


async def youtube_tv() -> None:
    st = await stick_from_devices()
    if st is None or not await st.connect():
        say("No Fire TV stick found in data/devices.json (or it isn't answering). Run scripts/doctor.py first.")
        return
    if not getattr(st, "packages", None):
        await st.identify()
    say(f"Stick: {st.name or st.host} ({st.kind}, Pulse TV {getattr(st, 'version', '') or '-'})")
    rd = await ym.reader(st)
    if rd is None:
        say("1. Can't read the screen: install Pulse TV 0.6 (android/) or turn on ADB debugging. Multiview needs one.")
        return
    say(f"1. Screen readable through {'the Pulse TV app' if rd is st else 'adb'}.")
    input("Put a live game on in YouTube TV, then press Enter… ")
    await st.key(nav.DIRS["down"])
    await asyncio.sleep(1.2)
    nodes = await save(rd, "panel")
    btn = nav.find_button(nodes, ym.MV_BUTTONS, ())
    say(f"2. Multiview button under the game: {repr(btn.label or nav.subtree_text(nodes, btn.idx)) if btn else 'NOT FOUND'}")
    if btn is None:
        say("   Saved the screen to data/mv_panel.xml. Words on it: " + nav.screen_text(nodes)[:300])
    input("Now build a Multiview by hand with 2 to 4 games (or pick a ready-made one), let it play, press Enter… ")
    nodes = await save(rd, "boxes")
    found = {n: ym.tiles_from_ui(nodes, n) for n in (2, 3, 4)}
    hit = next(((n, r) for n, r in found.items() if r), None)
    say(f"3. Boxes on screen: {hit[0]} at {[tuple(round(v, 3) for v in r) for r in hit[1]]}" if hit
        else "3. Boxes NOT readable: labels will use the stock layout. Saved data/mv_boxes.xml")
    f = nav.focused(nodes)
    say(f"   Highlight visible to Pulse: {'yes ' + str(f.bounds) if f else 'no'}")
    await st.key(nav.DIRS["right"])
    await asyncio.sleep(2.0)
    nodes = await save(rd, "after_right")
    f2 = nav.focused(nodes)
    say(f"4. After one right press the highlight is at: {f2.bounds if f2 else 'not visible'}")
    ask("   Did the white highlight move to another box?")
    ask("   Did the sound follow it (within a couple of seconds)?")
    say("   Waiting 10 s for the highlight to fade…")
    time.sleep(10)
    await st.key(nav.DIRS["left"])
    moved = ask("   One left press: did the highlight MOVE (say n if it only appeared where it was)?")
    if not moved:
        say("   -> set multiview.wake_key to a key that only shows the highlight. Pulse will press it before moving.")
    await st.key(nav.SELECT)
    await asyncio.sleep(2.0)
    await save(rd, "full")
    ask("5. Select: did that box go full screen?")
    await st.key(nav.BACK)
    await asyncio.sleep(2.0)
    nodes = await save(rd, "back")
    say(f"   Back: boxes readable again: {bool(any(ym.tiles_from_ui(nodes, n) for n in (2, 3, 4)))}")
    ask("   Back: are you in the boxes again?")
    await st.key(nav.BACK)
    ask("   Back once more: did it leave Multiview (one game, or the guide)?")


async def samsung() -> None:
    from redzone.tv import SamsungTV
    from redzone.tuners.samsung import SamsungStick
    tv = None
    for s in devices():
        if s.get("kind") == "samsung":
            tv = SamsungStick(s["host"], name=s.get("name", ""))
            await tv.connect()
            break
    remote = (lambda k: tv.key(k)) if tv else (lambda k: SamsungTV.from_devices().key(k))
    say("Samsung Multi View keys. Pulse can't see the TV's screen: watch the TV and answer.")
    worked = []
    for k in TRY_KEYS:
        input(f"Pressing {k}. Watch the TV, press Enter… ")
        await remote(k)
        await asyncio.sleep(2.0)
        if ask(f"Did {k} open Multi View (or picture-in-picture)?"):
            worked.append(k)
            await remote(k)
            ask("Pressed it again: did Multi View close?")
            break
        await remote("KEY_RETURN")
    if worked:
        say(f"Save this in data/config.yaml:\nmultiview:\n  route: samsung\n  samsung_keys: [{worked[0]}]")
        say("Pulse still can't pick which side you hear on the Samsung: that's in Multi View's own menu.")
    else:
        say("No key opened Multi View. The Samsung route can't be used from the network on this TV; "
            "YouTube TV's Multiview on the Fire TV stick is the way.")


def main() -> int:
    DATA.mkdir(exist_ok=True)
    try:
        asyncio.run(samsung() if "--samsung" in sys.argv else youtube_tv())
    except (KeyboardInterrupt, EOFError):
        say("stopped")
    (DATA / "multiview_report.txt").write_text("\n".join(OUT) + "\n")
    print(f"\nSaved {DATA / 'multiview_report.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
