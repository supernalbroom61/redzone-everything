"""A pretend Fire TV running a pretend streaming app, for the screen navigator's tests.

Screens are the hand-made uiautomator XML in tests/fixtures/ (NOT dumps from the real apps). Focus moves the
way Android's D-pad focus search does (nearest focusable view in that direction); select and back change screens
by a `flow` table; a deep link (`view`) opens the screen `links` maps it to.
"""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from redzone.tuners.adb import RunResult, Stick

FIXTURES = Path(__file__).parent / "fixtures"
PLAYING = "__playing__"


class FakeAppStick(Stick):
    """`flow` maps (screen, focused resource-id) -> next screen on select (PLAYING starts the video)."""

    def __init__(self, start="home", flow=None, back=None, focus=None, playing_before=False, gti_out="",
                 fixtures="prime_ui", pkg="com.amazon.firebat", role="prime", links=None, link_out=""):
        super().__init__("stick:5555", name="Fire TV", os="Fire OS 8")
        self.state = "connected"
        self.pkg = pkg
        self.fix = FIXTURES / fixtures
        self.packages = {role: pkg, "youtubetv": "yttv.pkg"}
        self.flow = flow or {}
        self.back = back or {}
        self.links = links or {}
        self.screen = "closed"
        self.start = start
        self.focus: dict[str, str] = dict(focus or {})
        self.keys: list[str] = []
        self.batches: list[tuple[str, ...]] = []
        self.shells: list[str] = []
        self.views: list[str] = []
        self.playing = playing_before
        self.gti_out = gti_out
        self.link_out = link_out

    def xml_of(self, name: str) -> str:
        if name == PLAYING:
            return (FIXTURES / "prime_ui" / "player.xml").read_text()
        return (self.fix / f"{name}.xml").read_text()

    # -- the stick's surface the tuners use --
    async def shell(self, cmd, timeout=8.0):
        self.shells.append(cmd)
        if cmd.startswith("am force-stop"):
            self.screen, self.playing = "closed", False
        elif cmd.startswith("monkey -p"):
            if self.screen == "closed":
                self.screen = self.start
        elif "amzn1.dv.gti" in cmd:
            return RunResult(True, self.gti_out, 0.01)
        elif "dat=" in cmd:
            return RunResult(True, self.link_out, 0.01)
        return RunResult(True, "Events injected: 1", 0.01)

    async def view(self, url, package):
        self.views.append(url)
        nxt = next((v for k, v in self.links.items() if url.startswith(k)), None)
        if nxt == PLAYING:
            self.screen, self.playing = PLAYING, True
        elif nxt:
            self.screen = nxt
        elif self.screen == "closed":
            self.screen = self.start
        return RunResult(True, "Status: ok", 0.01)

    async def playback(self, package=None):
        return {"state": "playing" if self.playing else "none", "pkg": self.pkg, "position": 0}

    async def ui_xml(self):
        if self.screen == "closed":
            return ""
        return self.xml_of(PLAYING) if self.screen == PLAYING else self._render()

    async def key(self, *codes):
        self.batches.append(tuple(codes))
        for c in codes:
            self.keys.append(c)
            self._press(c)

    # -- pretend app --
    def _nodes(self):
        root = ET.fromstring(self.xml_of(self.screen).split("?>", 1)[1])
        return root, [el for el in root.iter("node") if el.get("focusable") == "true"]

    def _focused_id(self):
        if self.screen in self.focus:
            return self.focus[self.screen]
        _, fs = self._nodes()
        hit = next((el for el in fs if el.get("focused") == "true"), fs[0] if fs else None)
        return hit.get("resource-id") if hit is not None else ""

    def _render(self):
        root, fs = self._nodes()
        fid = self._focused_id()
        for el in root.iter("node"):
            el.set("focused", "true" if el.get("resource-id") == fid and el in fs else "false")
        return "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>" + ET.tostring(root, encoding="unicode")

    @staticmethod
    def _center(el):
        l, t, r, b = map(int, re.findall(r"-?\d+", el.get("bounds")))
        return (l + r) / 2, (t + b) / 2

    def _press(self, c):
        if self.screen in ("closed", PLAYING):
            return
        if c == "KEYCODE_BACK":
            self.screen = self.back.get(self.screen, self.screen)
            return
        if c == "KEYCODE_DPAD_CENTER":
            nxt = self.flow.get((self.screen, self._focused_id()))
            if nxt == PLAYING:
                self.screen, self.playing = PLAYING, True
            elif nxt:
                self.screen = nxt
            return
        d = {"KEYCODE_DPAD_UP": (0, -1), "KEYCODE_DPAD_DOWN": (0, 1), "KEYCODE_DPAD_LEFT": (-1, 0),
             "KEYCODE_DPAD_RIGHT": (1, 0)}.get(c)
        if not d:
            return
        _, fs = self._nodes()
        cur = next(el for el in fs if el.get("resource-id") == self._focused_id())
        cx, cy = self._center(cur)
        best, best_cost = None, None
        for el in fs:
            if el is cur:
                continue
            x, y = self._center(el)
            along = (x - cx) * d[0] + (y - cy) * d[1]
            if along <= 0:
                continue
            across = abs((y - cy) if d[0] else (x - cx))
            cost = along + 3 * across
            if best_cost is None or cost < best_cost:
                best, best_cost = el, cost
        if best is not None:
            self.focus[self.screen] = best.get("resource-id")
