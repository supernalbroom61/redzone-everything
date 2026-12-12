"""YouTube TV's own Multiview on a Fire TV / Google TV stick, driven by reading the screen.

How YouTube TV's Multiview works (from YouTube's help pages and coverage of the feature; not yet watched on
the user's stick):
  * up to four live streams in one player. Some groups are ready-made ("Multiview" tiles on Home); "Build a
    multiview" lets you pick the games yourself. While a live game plays, pressing down shows the player's
    panel with a "Multiview" / "Watch in multiview" button, which opens the builder with this game in it.
  * the D-pad moves a white highlight between the boxes, and **the highlighted box is the one you hear**
    (the sound can take a second or two to follow). Newer versions fade the highlight after a few seconds.
  * Select on a box plays it full screen; Back returns to the boxes. Back from the boxes leaves Multiview.
  * there's no public link that opens a chosen set of games, so Pulse gets there the way you would.

What Pulse does here:
  open:  tune the first game with its normal link (the reliable part), press down, find and press the
         Multiview button, pick each other game's tile in the builder (matched by team names, like the Prime
         navigator in screen_nav.py), press Watch, and wait for the stick to report playing. Then it reads where
         the boxes are (tiles_from_ui) so the labels line up; failing that, the stock LAYOUTS.
  focus: D-pad to a box (grid_path works out the presses from the boxes' positions), then checks the highlight
         on screen when it can be seen and corrects once.
  full:  focus, then select. back: Back. leave: Back (twice from full screen).

Reading the screen needs the Pulse TV app 0.6+ (its /ui call) or ADB debugging on the stick
(screen_nav.reader_for). Without either, Multiview isn't attempted: pressing keys blind could buy something or
land on whatever YouTube promotes.

UNVERIFIED on a real stick (the tests use hand-made screens in tests/fixtures/yttv_mv/): the button and tile
wording, whether the boxes and their highlight are visible to uiautomator / accessibility at all, whether the
first press after the highlight fades moves it or only wakes it (`multiview.wake_key`), and the order of the
boxes after Watch (assumed: the order the games were added, the first game top left).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from redzone.tuners import screen_nav as nav
from redzone.tuners.screen_nav import BACK, DIRS, SELECT, UiNode, parse_ui

log = logging.getLogger(__name__)

MV_BUTTONS = ("watch in multiview", "multiview", "build a multiview", "build multiview")
START_BUTTONS = ("watch multiview", "start multiview", "watch", "done", "start")


@dataclass
class MvResult:
    ok: bool
    steps: list[str] = field(default_factory=list)
    error: str = ""
    rects: list | None = None      # each game's box (x, y, w, h fractions), in the order of the games given


async def reader(stick):
    """Who can read this stick's screen with positions: the Pulse TV app itself (0.6+), else adb."""
    if getattr(stick, "kind", "") in ("agent", "relay") and "ui" in (getattr(stick, "features", None) or ()):
        return stick
    return await nav.reader_for(stick)


def _screen(nodes: list[UiNode]) -> tuple[int, int]:
    w = max((n.bounds[2] for n in nodes), default=0)
    h = max((n.bounds[3] for n in nodes), default=0)
    return (w or 1920), (h or 1080)


def tiles_from_ui(nodes: list[UiNode], n: int) -> list[tuple[float, float, float, float]] | None:
    """The n video boxes on screen, in reading order (top-left first), as fractions of the screen; None if
    the screen doesn't show exactly n of them. A box = a big view (6-70% of the screen) that isn't inside
    another one and doesn't hold one."""
    if not nodes:
        return None
    W, H = _screen(nodes)
    area = W * H
    big = [x for x in nodes if 0.06 * area <= x.area <= 0.7 * area]
    boxes = [x for x in big if not any(o is not x and o.area > x.area and o.contains(x.center) for o in big)]
    if len(boxes) != n:
        return None
    boxes.sort(key=lambda b: (round(b.center[1] / H, 1), b.center[0]))
    return [(b.bounds[0] / W, b.bounds[1] / H, (b.bounds[2] - b.bounds[0]) / W, (b.bounds[3] - b.bounds[1]) / H)
            for b in boxes]


def order_by_text(nodes: list[UiNode], rects, games) -> list | None:
    """If each box names its game (title or content-desc), rects reordered to match the games' order."""
    if not rects or len(rects) != len(games):
        return None
    W, H = _screen(nodes)
    out: list = [None] * len(games)
    for r in rects:
        cx, cy = (r[0] + r[2] / 2) * W, (r[1] + r[3] / 2) * H
        holder = [x for x in nodes if x.contains((cx, cy)) and x.area >= r[2] * r[3] * W * H * 0.9]
        if not holder:
            return None
        txt = nav.subtree_text(nodes, min(holder, key=lambda x: x.area).idx)
        hits = [i for i, g in enumerate(games) if g is not None and nav.match_score(txt, g) > 0]
        if len(hits) != 1 or out[hits[0]] is not None:
            return None
        out[hits[0]] = r
    return out


def menus_up(nodes: list[UiNode], games) -> bool:
    """YouTube TV's own Multiview menus on screen: the panel's Multiview button, the builder's Watch button,
    or a game tile to pick. What Pulse never lets the viewer see."""
    if not nodes:
        return False
    if nav.find_button(nodes, MV_BUTTONS, ()) is not None or nav.find_button(nodes, START_BUTTONS, ()) is not None:
        return True
    return any(g is not None and nav.find_game_tile(nodes, g, {}) is not None for g in games)


def _center(r) -> tuple[float, float]:
    return r[0] + r[2] / 2, r[1] + r[3] / 2


def neighbor(rects, i: int, key: str, cost: bool = False):
    """Where a D-pad press goes from box i: the nearest box that way (the way Android's focus search
    weighs it: along the press, plus the sideways offset counted extra). cost=True: (box, that weight)."""
    cx, cy = _center(rects[i])
    sx, sy, sw, sh = rects[i]
    best = None
    for j, r in enumerate(rects):
        if j == i:
            continue
        x, y = _center(r)
        dx, dy = x - cx, y - cy
        # Only boxes whose middle is past this box's edge that way count (Android's "in that direction").
        beyond = {DIRS["right"]: x > sx + sw - 0.01, DIRS["left"]: x < sx + 0.01,
                  DIRS["down"]: y > sy + sh - 0.01, DIRS["up"]: y < sy + 0.01}[key]
        major, minor = {DIRS["right"]: (dx, dy), DIRS["left"]: (-dx, dy),
                        DIRS["down"]: (dy, dx), DIRS["up"]: (-dy, dx)}[key]
        if not beyond or major <= 0.01:
            continue
        d = (round(major + 3 * abs(minor), 3), y, x)      # equals: the upper (then left) one, like focus search
        if best is None or d < best[0]:
            best = (d, j)
    if cost:
        return (best[1], best[0][0]) if best else (None, 0.0)
    return best[1] if best else None


def grid_path(rects, a: int, b: int, most: int = 6) -> list[str]:
    """The D-pad presses from box a to box b."""
    keys: list[str] = []
    cur = a
    while cur != b and len(keys) < most:
        tx, ty = _center(rects[b])
        options = []
        for k in DIRS.values():
            j, w = neighbor(rects, cur, k, cost=True)
            if j is not None:
                x, y = _center(rects[j])
                # closest to the target first; between equals, the straighter press
                options.append((round(abs(tx - x) + abs(ty - y), 3), w, k, j))
        if not options:
            break
        x0, y0 = _center(rects[cur])
        d, _, k, j = min(options)
        if d >= abs(tx - x0) + abs(ty - y0):
            break
        keys.append(k)
        cur = j
    return keys


class Navigator:
    def __init__(self, cfg=None, settle_s: float | None = None):
        self.cfg = cfg
        g = (lambda k, d: cfg.get(f"multiview.{k}", d)) if cfg is not None else (lambda k, d: d)
        self.settle_s = float(settle_s if settle_s is not None else g("settle_s", 0.7))
        self.wake_key = str(g("wake_key", "") or "")
        self.reads = int(g("max_reads", 12))
        self.focus_idx = 0
        self._reader = None

    async def _nodes(self, rd) -> list[UiNode]:
        await asyncio.sleep(self.settle_s)
        return parse_ui(await rd.ui_xml()) if rd is not None else []

    async def _press_to(self, stick, rd, find, why: str, steps: list[str], reveal: str | None = None) -> bool:
        """Read, move toward what find(nodes) returns, press select on it. reveal: a key that may bring the
        thing up when it isn't on screen (down shows the player's panel)."""
        revealed = 0
        for _ in range(self.reads):
            nodes = await self._nodes(rd)
            t = find(nodes) if nodes else None
            if t is None:
                if reveal and revealed < 2:
                    revealed += 1
                    await stick.key(reveal)
                continue
            ks = nav.plan_keys(nodes, t)
            if not ks:
                steps.append(f"can't see where focus is ({why})")
                return False
            await stick.key(*ks)
            if ks == [SELECT]:
                steps.append(why)
                return True
        return False

    async def open(self, stick, games: list, targets: list, tune, tuned: bool = False) -> MvResult:
        """tuned=True: the first game is already playing (the game on screen), so it isn't tuned again."""
        res = MvResult(False)
        if len(games) < 2 or any(g is None for g in games) or not all(targets):
            res.error = "needs two to four games on YouTube TV"
            return res
        rd = self._reader = await reader(stick)
        if rd is None:
            res.error = "can't read the stick's screen (update the Pulse TV app, or turn on ADB debugging)"
            return res
        if tuned:
            res.steps.append(f"on {games[0].matchup} already")
        else:
            first = await tune(targets[0], games[0])
            if not getattr(first, "ok", False):
                res.error = f"couldn't tune {games[0].matchup}: {getattr(first, 'error', '')}"
                return res
            res.steps.append(f"tuned {games[0].matchup}")
        if not await self._press_to(stick, rd, lambda ns: nav.find_button(ns, MV_BUTTONS, ()),
                                    "pressed Multiview", res.steps, reveal=DIRS["down"]):
            res.error = "no Multiview button under this game (YouTube TV may not offer it for this one)"
            return res
        for g in games[1:]:
            if not await self._press_to(stick, rd, lambda ns, g=g: nav.find_game_tile(ns, g, {}),
                                        f"added {g.matchup}", res.steps):
                res.error = f"{g.matchup} isn't in the Multiview builder"
                await stick.key(BACK)
                return res
        if not await self._press_to(stick, rd, lambda ns: nav.find_button(ns, START_BUTTONS, ()),
                                    "pressed Watch", res.steps):
            res.error = "couldn't find the Watch button in the builder"
            await stick.key(BACK)
            return res
        how, nodes, rects = await self.landed(stick, games)
        if not how:
            res.error = "pressed Watch but Multiview never showed"
            return res
        res.rects = order_by_text(nodes, rects, games) or rects
        res.steps.append("multiview showing" + ("" if rects else " (boxes not readable: stock layout)"))
        self.focus_idx = 0
        res.ok = True
        return res

    async def landed(self, stick, games: list) -> tuple[str, list, list | None]:
        """Is Multiview really on screen? Like tuners.landed for a channel: not "the player says playing" (it
        said so for the one game before), but what the screen shows. ("boxes", nodes, rects): the boxes are
        there; ("playing", nodes, None): the boxes can't be read, but the player plays and no builder or
        panel is left on screen, twice in a row; ("", ...): neither, within max_reads."""
        rd = self._reader
        pkg = (getattr(stick, "packages", None) or {}).get("youtubetv")
        clear = 0
        nodes: list = []
        for _ in range(max(2, self.reads)):
            nodes = await self._nodes(rd)
            rects = tiles_from_ui(nodes, len(games)) if nodes else None
            if rects:
                return "boxes", nodes, rects
            playing = (await stick.playback(pkg)).get("state") == "playing"
            clear = clear + 1 if playing and not menus_up(nodes, games) else 0
            if clear >= 2:
                return "playing", nodes, None
        return "", nodes, None

    async def back_out(self, stick, most: int = 3) -> bool:
        """A Multiview build went wrong: Back out of the builder / the player's panel (never past the player).
        True once nothing of it is left on screen."""
        rd = self._reader
        for _ in range(most):
            nodes = await self._nodes(rd)
            if not nodes or not menus_up(nodes, ()):
                return True
            await stick.key(BACK)
        nodes = await self._nodes(rd)
        return not nodes or not menus_up(nodes, ())

    def _focused_box(self, nodes: list[UiNode], rects) -> int | None:
        f = nav.focused(nodes)
        if f is None or not rects:
            return None
        W, H = _screen(nodes)
        fx, fy = f.center[0] / W, f.center[1] / H
        for i, r in enumerate(rects):
            if r[0] <= fx <= r[0] + r[2] and r[1] <= fy <= r[1] + r[3]:
                return i
        return None

    async def focus(self, stick, rects, idx: int) -> bool:
        """Highlight box idx (= hear it). Checked on screen when the highlight can be seen."""
        if not rects or not 0 <= idx < len(rects):
            return False
        rd = self._reader
        if self.wake_key:
            await stick.key(self.wake_key)
        if rd is not None:
            seen = self._focused_box(await self._nodes(rd), rects)
            if seen is not None:
                self.focus_idx = seen
        keys = grid_path(rects, self.focus_idx, idx)
        if keys:
            await stick.key(*keys)
        self.focus_idx = idx
        if rd is not None:
            seen = self._focused_box(await self._nodes(rd), rects)
            if seen is not None and seen != idx:
                fix = grid_path(rects, seen, idx)
                if fix:
                    await stick.key(*fix)
                seen = self._focused_box(await self._nodes(rd), rects)
                if seen is not None and seen != idx:
                    self.focus_idx = seen
                    return False
        return True

    async def full_screen(self, stick, rects, idx: int) -> bool:
        await self.focus(stick, rects, idx)
        await stick.key(SELECT)
        if self._reader is None:
            return True
        nodes = await self._nodes(self._reader)
        return not nodes or tiles_from_ui(nodes, len(rects)) is None

    async def back_to_boxes(self, stick) -> bool:
        await stick.key(BACK)
        if self._reader is None:
            return True
        nodes = await self._nodes(self._reader)
        if not nodes:
            return True
        return any(tiles_from_ui(nodes, n) for n in (2, 3, 4))

    async def leave(self, stick, full: bool = False) -> bool:
        """Out of Multiview, so a channel link plays one game normally. Back from the boxes leaves it."""
        await stick.key(*([BACK, BACK] if full else [BACK]))
        return True
