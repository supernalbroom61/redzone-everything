"""A pretend YouTube TV on a pretend Fire TV stick, for the Multiview tests.

The screens are made up here in the shape uiautomator dumps (NOT dumps from the real app): a playing game; the
player's panel (press down) with a Multiview button; the builder with one tile per game and a Watch button;
Multiview itself with one box per game (the focused box is the one you hear); a box full screen. Focus moves
like Android's D-pad focus search (nearest focusable view that way); select and back change screens.
"""
import re
from xml.sax.saxutils import quoteattr

from redzone.tuners.adb import RunResult

W, H = 1920, 1080
QUAD = [(0, 0, 960, 540), (960, 0, 1920, 540), (0, 540, 960, 1080), (960, 540, 1920, 1080)]
SIDE = [(0, 270, 960, 810), (960, 270, 1920, 810)]


class FakeMvStick:
    kind = "agent"

    def __init__(self, games, offered=True, show_focus=True, mv_names=True, features=("ui",), watch_fails=False):
        self.games = games                  # GameStates in the builder, in order
        self.offered = offered              # False: this game has no Multiview button
        self.show_focus = show_focus        # False: the highlight is invisible to the screen reader
        self.mv_names = mv_names            # the boxes carry the games' names
        self.features = set(features)
        self.watch_fails = watch_fails      # True: Watch in the builder does nothing (YouTube TV refused)
        self.covered = False                # Pulse's cover is up over the picture
        self.log: list = []                 # ("key"|"view", what, screen, covered) / ("cover", on, screen) /
                                            # ("labels", boxes, screen, covered), in order
        self.graphics = {"multiview", "bumper", "live", "clear"}
        self.packages = {"youtubetv": "com.amazon.firetv.youtube.tv"}
        self.host = "stick:8779"
        self.state = "connected"
        self.screen = "home"
        self.focus = 0
        self.added: list[int] = []
        self.in_mv: list = []
        self.keys: list[str] = []
        self.views: list[str] = []
        self.playing = False
        self.now = 0                        # which game the player plays (its builder tile is pre-added)
        self.labels: list = []
        self.os = "Fire OS 8"
        self.name = "Fire TV"

    @property
    def controllable(self):
        return self.state == "connected"

    # --- what's on screen -------------------------------------------------------------
    def items(self):
        """[(text, desc, bounds, focusable)] for the current screen."""
        if self.screen in ("home", "player"):
            return [("", "video", (0, 0, W, H), False)]
        if self.screen == "panel":
            row = [("Live guide", "", (200, 940, 420, 1010), True), ("Captions", "", (440, 940, 660, 1010), True)]
            if self.offered:
                row.insert(1, ("Multiview", "", (680, 940, 900, 1010), True))
            return [("", "video", (0, 0, W, 900), False)] + row
        if self.screen == "builder":
            out = [("Build a multiview", "", (100, 60, 900, 120), False)]
            for i, g in enumerate(self.games):
                x = 100 + i * 420
                added = " Added" if i in self.added or i == self.now else ""
                out.append((f"{g.away.name} at {g.home.name}", f"LIVE{added}", (x, 300, x + 400, 525), True))
            out.append(("Watch", "", (100, 800, 400, 880), True))
            return out
        if self.screen == "multi":
            rects = SIDE if len(self.in_mv) == 2 else QUAD[:len(self.in_mv)] if len(self.in_mv) != 3 else \
                [(0, 180, 1280, 900), (1280, 180, 1920, 540), (1280, 540, 1920, 900)]
            return [("", f"{g.away.name} at {g.home.name}" if self.mv_names else "", r, True)
                    for g, r in zip(self.in_mv, rects)]
        if self.screen == "full":
            return [("", "video", (0, 0, W, H), False)]
        return []

    def _focusables(self):
        return [i for i, it in enumerate(self.items()) if it[3]]

    async def ui_xml(self):
        items = self.items()
        fs = self._focusables()
        nodes = []
        for i, (text, desc, (l, t, r, b), foc) in enumerate(items):
            focused = foc and self.show_focus and fs and fs[min(self.focus, len(fs) - 1)] == i
            nodes.append(f'<node index="{i}" text={quoteattr(text)} resource-id="" class="android.view.View" '
                         f'content-desc={quoteattr(desc)} focusable="{str(foc).lower()}" '
                         f'focused="{str(bool(focused)).lower()}" clickable="{str(foc).lower()}" '
                         f'bounds="[{l},{t}][{r},{b}]" />')
        return ('<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
                f'<node index="0" text="" resource-id="" class="android.widget.FrameLayout" content-desc="" '
                f'focusable="false" focused="false" clickable="false" bounds="[0,0][{W},{H}]">'
                + "".join(nodes) + "</node></hierarchy>")

    # --- the remote ----------------------------------------------------------------------
    def _move(self, key):
        items = self.items()
        fs = self._focusables()
        if not fs:
            return
        cur = items[fs[min(self.focus, len(fs) - 1)]][2]
        cx, cy = (cur[0] + cur[2]) / 2, (cur[1] + cur[3]) / 2
        best = None
        for k, i in enumerate(fs):
            b = items[i][2]
            x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            dx, dy = x - cx, y - cy
            major, minor = {"KEYCODE_DPAD_RIGHT": (dx, dy), "KEYCODE_DPAD_LEFT": (-dx, dy),
                            "KEYCODE_DPAD_DOWN": (dy, dx), "KEYCODE_DPAD_UP": (-dy, dx)}[key]
            if major <= 1:
                continue
            d = major + 3 * abs(minor)
            if best is None or d < best[0]:
                best = (d, k)
        if best:
            self.focus = best[1]

    async def key(self, *codes):
        for c in codes:
            self.keys.append(c)
            self.log.append(("key", c, self.screen, self.covered))
            if c == "KEYCODE_DPAD_DOWN" and self.screen == "player":
                self.screen, self.focus = "panel", 0
            elif c.startswith("KEYCODE_DPAD_") and c != "KEYCODE_DPAD_CENTER":
                self._move(c)
            elif c == "KEYCODE_DPAD_CENTER":
                self._select()
            elif c == "KEYCODE_BACK":
                self.screen = {"full": "multi", "multi": "player", "builder": "player", "panel": "player"}.get(
                    self.screen, self.screen)

    def _select(self):
        items = self.items()
        fs = self._focusables()
        if not fs:
            return
        text = items[fs[min(self.focus, len(fs) - 1)]][0]
        if self.screen == "panel" and text == "Multiview":
            self.screen, self.focus, self.added = "builder", 0, []
        elif self.screen == "builder":
            if text == "Watch" and self.watch_fails:
                return
            if text == "Watch":
                self.in_mv = [self.games[self.now]] + [self.games[i] for i in self.added if i != self.now]
                self.screen, self.focus, self.playing = "multi", 0, True
            else:
                i = self.focus
                if i not in self.added:
                    self.added.append(i)
        elif self.screen == "multi":
            self.screen = "full"

    async def playback(self, package=None):
        return {"state": "playing" if self.playing else "none", "pkg": package, "position": 0}

    async def view(self, url, package):
        self.views.append(url)
        m = re.search(r"ch(\d+)$", url)
        if m and int(m.group(1)) < len(self.games):
            self.now = int(m.group(1))
        self.log.append(("view", url, self.screen, self.covered))
        self.screen, self.playing = "player", True
        return RunResult(True, "ok", 0.0)

    async def graphic(self, kind, seconds=0.0, **fields):
        self.labels.append((kind, fields))
        was = self.covered
        if kind == "bumper" and fields.get("hold") and fields.get("dim"):
            self.covered = True
        elif kind in ("live", "replay") or (kind == "clear" and fields.get("what") in ("bumper", "all")):
            self.covered = False
        if self.covered != was:
            self.log.append(("cover", self.covered, self.screen))
        return True

    async def multiview_labels(self, boxes):
        self.labels.append(("multiview", boxes))
        self.log.append(("labels", boxes, self.screen, self.covered))
        return True

    def tv_moves(self):
        """Every key press and channel link, with whether the cover was up: the viewer must never see one."""
        return [e for e in self.log if e[0] in ("key", "view")]
