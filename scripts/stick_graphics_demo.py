"""Show every Pulse TV graphic on a Fire TV / Google TV stick, over whatever is playing (about 40 s).

    .venv/bin/python scripts/stick_graphics_demo.py              # the agent stick in data/devices.json
    .venv/bin/python scripts/stick_graphics_demo.py 192.168.1.42 ABCD2345   # or its IP and pairing token

Open YouTube TV on a live channel first. Changes nothing: no channel switch, no rewind; it only draws.
Watch for: the heads-up countdown (bottom right), the switch bumper with the picture dimmed (lower third),
the bumper letting go, the REPLAY bug (top left), the score strip (top right), then everything clearing.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone.tuners.agent import AgentStick  # noqa: E402

STEPS = [
    ("Heads-up countdown, 5 s", "overlay", {"text": "Switching to WSH @ PHI in 5s · press Back to stay", "seconds": 5,
                                            "kind": "headsup", "title": "WSH @ PHI", "sub": "Press BACK to stay"}, 5.5),
    ("Bumper held, picture dimmed (the stream would be loading)", "bumper",
     {"seconds": 1.5, "hold": True, "hold_s": 20, "dim": True, "title": "RED ZONE", "line": "WSH 1st & Goal at PHI 4",
      "meta": "Q4 2:11", "score": "WSH 24 · PHI 27"}, 4),
    ("Live: dimming lifts, bumper hangs on 1.5 s and slides out", "live", {}, 3),
    ("Replay cut: bumper", "bumper", {"seconds": 1.5, "hold": True, "hold_s": 20, "dim": True, "title": "REPLAY",
                                      "line": "Daniels 35-yd TD to McLaurin", "meta": "WSH @ PHI"}, 3),
    ("Rewound: REPLAY bug for 8 s", "replay", {"seconds": 8, "title": "REPLAY", "line": "Daniels 35-yd TD to McLaurin",
                                              "meta": "WSH @ PHI", "sub": "go-ahead TD"}, 5),
    ("Score strip", "scorebug", {"seconds": 60, "score": "WSH 24 · PHI 27", "meta": "Q4 2:11", "sub": "NEXT · KC @ BUF"}, 4),
    ("Back to live: REPLAY bug goes", "live", {}, 4),
    ("Plain banner (fantasy alert), as before", "overlay", {"text": "🏈 your WR McLaurin: 35-yd TD · WSH @ PHI",
                                                           "seconds": 5}, 6),
    ("Clear everything", "clear", {"what": "all"}, 1),
]


def _stick(argv: list[str]) -> AgentStick:
    if len(argv) >= 3:
        return AgentStick(argv[1], token=argv[2])
    path = ROOT / "data" / "devices.json"
    d = json.loads(path.read_text()) if path.exists() else {}
    for s in d.get("sticks", []):
        if s.get("kind") == "agent":
            return AgentStick(s["host"], token=s.get("token", ""))
    sys.exit("No agent stick in data/devices.json: pass its IP and pairing token (shown in the Pulse app on the TV).")


async def main(argv: list[str]) -> int:
    st = _stick(argv)
    if not await st.connect():
        print(f"Can't reach the Pulse app at {st.host} ({st.state}). Is it open on the stick, same Wi-Fi?")
        return 1
    if not st.perms.get("overlay"):
        print("⚠ 'Display over other apps' is off for the Pulse app: nothing will show. See docs/STICK_PRODUCTION.md.")
    if not st.graphics:
        print(f"The app on {st.name or st.host} is too old for TV graphics: install the 0.3 build (android/README.md).")
        return 1
    print(f"Drawing on {st.name or st.host} ({st.os}); it draws: {', '.join(sorted(st.graphics))}\n")
    for label, kind, fields, wait in STEPS:
        print(f"  • {label}")
        if kind == "overlay":
            fields = dict(fields)
            ok = await st.overlay(fields.pop("text"), fields.pop("seconds"), capture_back=False, **fields)
        else:
            fields = dict(fields)
            ok = await st.graphic(kind, fields.pop("seconds", 0.0), **fields)
        if not ok:
            print("    (the stick said no)")
        await asyncio.sleep(wait)
    print("\nDone. Did each one slide in and out smoothly, inside the edges of the screen, with no split screen?")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv)))
