"""Find a live game inside the Prime Video app on a Fire TV stick by reading the screen, no link needed.

Prime only takes a deep link to one game (a "gti"), and nobody pastes those. So when Pulse has no gti for a
Prime game, a stick that can be read over adb gets there the way you would with the remote:

  1. open Prime (force-stopped first if it's playing something else, so we never "confirm" the old game)
  2. read the screen: `uiautomator dump` lists every view with its text, content-desc, bounds and focus
  3. clear the profile picker; find the tile that names both teams (nicknames like "Packers", abbreviations
     like "GB"), or, failing that, the one LIVE tile of the game's brand ("Thursday Night Football")
  4. move focus there one D-pad press at a time, re-reading the screen after each press (TV focus doesn't
     jump by pixels, so this is closed-loop), and press select
  5. on the game's page press "Watch Live" / "Resume from live" (never "from beginning")
  6. done only when the stick's media session says Prime is playing AND we selected the game ourselves

Not found on screen: open the Sports / Live TV tab if one is visible, then scroll down row by row.

The parsing and navigation logic are tested against hand-made XML in tests/fixtures/prime_ui/, written in the
shape uiautomator produces; they are NOT dumps from a real Prime app. What the real app exposes to
uiautomator (tile titles as text or content-desc, or nothing on image-only tiles) is unverified.
"""
from __future__ import annotations

import asyncio
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

SELECT = "KEYCODE_DPAD_CENTER"
DIRS = {"up": "KEYCODE_DPAD_UP", "down": "KEYCODE_DPAD_DOWN", "left": "KEYCODE_DPAD_LEFT",
        "right": "KEYCODE_DPAD_RIGHT"}
BACK = "KEYCODE_BACK"

PROFILE_WORDS = ("who's watching", "who is watching", "choose a profile", "choose your profile", "select a profile")
BLACKOUT_WORDS = ("regional restriction", "not available in your location", "blackout", "isn't available in your area",
                  "not available in your area")
# Buttons on an event's page, best first. "beginning"/"start over"/"trailer" are never pressed.
LIVE_BUTTONS = ("watch live", "resume from live", "join live", "go to live", "watch now live", "live")
PLAY_BUTTONS = ("resume", "watch now", "play")
NEVER = ("beginning", "start over", "restart", "trailer", "episodes", "more details", "watchlist", "record")
NAV_TABS = ("sports", "live tv")
# The game's brand when a tile shows logos but no team names, by league.
BRANDS = {"nfl": ("thursday night football", "tnf", "black friday football", "nfl"),
          "nba": ("nba on prime", "nba"), "nhl": ("nhl",), "mlb": ("mlb",), "wnba": ("wnba",)}
ALIASES = {"76ers": {"sixers"}, "sixers": {"76ers"}, "trail blazers": {"blazers"}, "timberwolves": {"wolves"},
           "commanders": {"washington"}}


@dataclass
class UiNode:
    text: str
    desc: str
    rid: str
    cls: str
    bounds: tuple[int, int, int, int]
    focused: bool = False
    focusable: bool = False
    clickable: bool = False
    selected: bool = False
    parent: int = -1
    idx: int = 0
    children: list[int] = field(default_factory=list)

    @property
    def label(self) -> str:
        return " ".join(x for x in (self.text, self.desc) if x).strip()

    @property
    def center(self) -> tuple[float, float]:
        l, t, r, b = self.bounds
        return (l + r) / 2, (t + b) / 2

    @property
    def area(self) -> int:
        l, t, r, b = self.bounds
        return max(0, r - l) * max(0, b - t)

    def contains(self, pt: tuple[float, float]) -> bool:
        l, t, r, b = self.bounds
        return l <= pt[0] <= r and t <= pt[1] <= b


_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def parse_ui(xml: str) -> list[UiNode]:
    """uiautomator's dump -> flat list of nodes (parent/children by index). [] for anything unparseable."""
    if not xml:
        return []
    start = xml.find("<?xml")
    if start < 0:
        start = xml.find("<hierarchy")
    end = xml.rfind("</hierarchy>")
    if start < 0 or end < 0:
        return []
    try:
        root = ET.fromstring(xml[start:end + len("</hierarchy>")])
    except ET.ParseError:
        return []
    nodes: list[UiNode] = []

    def walk(el, parent: int) -> None:
        for ch in el:
            if ch.tag != "node":
                continue
            m = _BOUNDS.search(ch.get("bounds", ""))
            b = tuple(int(x) for x in m.groups()) if m else (0, 0, 0, 0)
            n = UiNode(text=(ch.get("text") or "").strip(), desc=(ch.get("content-desc") or "").strip(),
                       rid=ch.get("resource-id") or "", cls=ch.get("class") or "", bounds=b,  # type: ignore[arg-type]
                       focused=ch.get("focused") == "true", focusable=ch.get("focusable") == "true",
                       clickable=ch.get("clickable") == "true", selected=ch.get("selected") == "true",
                       parent=parent, idx=len(nodes))
            nodes.append(n)
            if parent >= 0:
                nodes[parent].children.append(n.idx)
            walk(ch, n.idx)

    walk(root, -1)
    return nodes


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9']+", " ", (s or "").lower()).strip()


def screen_text(nodes: list[UiNode]) -> str:
    return " | ".join(n.label for n in nodes if n.label).lower()


def subtree_text(nodes: list[UiNode], i: int) -> str:
    out, stack = [], [i]
    while stack:
        n = nodes[stack.pop()]
        if n.label:
            out.append(n.label)
        stack.extend(reversed(n.children))
    return " ".join(out)


def tile_of(nodes: list[UiNode], i: int) -> int:
    """The focusable view a text belongs to (a tile's title is usually a TextView inside the focusable card)."""
    j = i
    while j >= 0:
        if nodes[j].focusable or nodes[j].clickable:
            return j
        j = nodes[j].parent
    return i


def focused(nodes: list[UiNode]) -> UiNode | None:
    """The view with focus: the smallest focused one, else the smallest selected one."""
    for flag in ("focused", "selected"):
        hits = [n for n in nodes if getattr(n, flag) and n.area > 0]
        if hits:
            return min(hits, key=lambda n: n.area)
    return None


# --- which tile is the game -------------------------------------------------------------------------------

def team_terms(team) -> tuple[set[str], set[str]]:
    """(strong, weak) words for a team: strong = nickname phrases ("packers", "red wings"), weak = abbreviation."""
    strong: set[str] = set()
    name = _norm(getattr(team, "name", "") or "")
    if name:
        strong.add(name)
        strong |= ALIASES.get(name, set())
        last = name.split()[-1]
        if len(last) > 3 and last != name:
            strong.add(last)
    abbr = _norm(getattr(team, "abbr", "") or "")
    weak = {abbr} if len(abbr) >= 2 else set()
    return strong, weak


def _side_score(text: str, terms: tuple[set[str], set[str]]) -> int:
    t = f" {text} "
    if any(f" {w} " in t for w in terms[0]):
        return 2
    if any(f" {w} " in t for w in terms[1]):
        return 1
    return 0


def _is_live(text: str) -> bool:
    return bool(re.search(r"\blive\b", text)) and "live tv" not in text


def match_score(text: str, game) -> int:
    """How surely this text names the game: 0 = not it. Both teams named: 3-5 (+1 if marked LIVE)."""
    t = _norm(text)
    a = _side_score(t, team_terms(game.away))
    h = _side_score(t, team_terms(game.home))
    if not (a and h):
        return 0
    if a + h == 2 and not _is_live(t):
        return 0          # two bare abbreviations ("sea", "min") with no LIVE badge is too weak
    return a + h + (1 if _is_live(t) else 0)


_MATCHUP = re.compile(r"\w \b(?:at|vs|v)\b \w")


def find_game_tile(nodes: list[UiNode], game) -> UiNode | None:
    """The focusable tile for this game on screen, or None."""
    best: tuple[int, int] | None = None   # (score, -area)
    pick = None
    seen: set[int] = set()
    for n in nodes:
        if not n.label:
            continue
        ti = tile_of(nodes, n.idx)
        if ti in seen:
            continue
        seen.add(ti)
        tile = nodes[ti]
        if tile.area <= 0 or not (tile.focusable or tile.clickable):
            continue
        score = match_score(subtree_text(nodes, ti), game)
        if score and (best is None or (score, -tile.area) > best):
            best, pick = (score, -tile.area), tile
    if pick is not None:
        return pick
    # No tile names the teams (logo-only artwork): the one LIVE tile of the game's brand, if exactly one,
    # and only a tile that names no matchup at all (one that says "Packers at Lions" is about those teams).
    league = str(getattr(getattr(game, "league", ""), "value", getattr(game, "league", "")) or "").lower()
    brands = BRANDS.get(league, ())
    cands = []
    for ti in sorted({tile_of(nodes, n.idx) for n in nodes if n.label}):
        txt = _norm(subtree_text(nodes, ti))
        if not (nodes[ti].focusable or nodes[ti].clickable) or nodes[ti].area <= 0 or _MATCHUP.search(txt):
            continue
        if _is_live(txt) and any(re.search(rf"\b{re.escape(b)}\b", txt) for b in brands):
            cands.append(nodes[ti])
    return cands[0] if len(cands) == 1 else None


def page_is_game(nodes: list[UiNode], game) -> bool:
    return match_score(" ".join(n.label for n in nodes), game) > 0


def find_button(nodes: list[UiNode], words=LIVE_BUTTONS) -> UiNode | None:
    """A Watch Live style button (focusable), best wording first. A tile that merely carries a LIVE badge
    next to its title isn't a button: the button's whole text must be (about) the wording."""
    for w in words:
        for n in nodes:
            lab = _norm(n.label)
            if not lab or any(x in lab for x in NEVER) or len(lab) > 40:
                continue
            if not (lab == w or lab.startswith(w + " ") or (w != "live" and w in lab)):
                continue
            t = nodes[tile_of(nodes, n.idx)]
            whole = _norm(subtree_text(nodes, t.idx))
            if t.area <= 0 or not (t.focusable or t.clickable) or any(x in whole for x in NEVER):
                continue
            if (w == "live" and whole != "live") or len(whole) > 40:
                continue
            return t
    return None


def find_tab(nodes: list[UiNode], tried: set[str]) -> tuple[str, UiNode] | None:
    for w in NAV_TABS:
        if w in tried:
            continue
        for n in nodes:
            if _norm(n.label) == w:
                t = nodes[tile_of(nodes, n.idx)]
                if t.area > 0:
                    return w, t
    return None


# --- moving focus -----------------------------------------------------------------------------------------

def step_toward(nodes: list[UiNode], target: UiNode, blocked: "set[str] | frozenset[str]" = frozenset()) -> str | None:
    """The next key to press to bring focus onto target: SELECT when it's there, a D-pad key, or None
    when focus can't be seen (the app doesn't report it) or every useful direction is blocked."""
    f = focused(nodes)
    if f is None:
        return None
    if f.idx == target.idx or target.contains(f.center) or f.contains(target.center):
        return SELECT
    (fx, fy), (tx, ty) = f.center, target.center
    dx, dy = tx - fx, ty - fy
    tol_y = max(10.0, min(f.bounds[3] - f.bounds[1], target.bounds[3] - target.bounds[1]) / 2)
    tol_x = max(10.0, min(f.bounds[2] - f.bounds[0], target.bounds[2] - target.bounds[0]) / 2)
    order = []
    if abs(dy) > tol_y:
        order.append(DIRS["down" if dy > 0 else "up"])
    if abs(dx) > tol_x:
        order.append(DIRS["right" if dx > 0 else "left"])
    if not order:   # overlapping but not containing: nudge along the larger offset
        order = [DIRS["down" if dy > 0 else "up"] if abs(dy) >= abs(dx) else DIRS["right" if dx > 0 else "left"]]
    for k in order:
        if k not in blocked:
            return k
    return None


# --- the navigator ----------------------------------------------------------------------------------------

@dataclass
class NavResult:
    ok: bool
    steps: list[str] = field(default_factory=list)
    error: str = ""
    blackout: bool = False


async def open_app(stick, pkg: str) -> bool:
    for cat in ("android.intent.category.LAUNCHER", "android.intent.category.LEANBACK_LAUNCHER"):
        r = await stick.shell(f"monkey -p {pkg} -c {cat} 1", timeout=10)
        if r.ok and "no activities found" not in r.out.lower() and "aborted" not in r.out.lower():
            return True
    return False


_GTI = re.compile(r"amzn1\.dv\.gti\.[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


async def playing_gti(stick, pkg: str) -> str | None:
    """Best effort: the gti of what Prime is playing, if the stick lets it show (the player activity's
    intent or the media session's metadata). Unverified on a real stick: None is the expected answer."""
    r = await stick.shell(f"dumpsys activity activities | grep -A40 {pkg} | grep -o -m3 'amzn1.dv.gti.[0-9a-f-]*'; "
                          "dumpsys media_session | grep -o -m3 'amzn1.dv.gti.[0-9a-f-]*'", timeout=8)
    hits = _GTI.findall(getattr(r, "out", "") or "")
    return hits[0] if hits and len(set(hits)) == 1 else None


_helpers: dict[str, object] = {}


async def reader_for(stick):
    """A stick that can read the screen for this one: itself over adb, or, for a stick driven by the Pulse TV
    app (which can't hand over the screen with positions), an adb connection to the same stick, if ADB
    debugging is on. None if neither."""
    if can_navigate(stick):
        return stick
    if getattr(stick, "kind", "") not in ("agent",):
        return None
    host = stick.host.split(":")[0]
    helper = _helpers.get(host)
    if helper is None:
        from redzone.tuners.adb import Stick as AdbStick
        helper = _helpers[host] = AdbStick(f"{host}:5555")
    if not await helper.connect():
        return None
    if not helper.packages:
        await helper.identify()
    return helper


def can_navigate(stick) -> bool:
    """Only an adb stick can read the screen with bounds (the agent app and a Samsung TV can't, yet)."""
    return getattr(stick, "kind", "") == "adb" and callable(getattr(stick, "ui_xml", None))


async def find_live(stick, pkg: str, game, *, timeout_s: float = 75.0, settle_s: float = 0.8,
                    max_keys: int = 45, max_scrolls: int = 8, select_wait_s: float = 4.0) -> NavResult:
    """Open Prime on this stick and start the game's live stream by reading the screen. See the module doc."""
    res = NavResult(False)
    steps = res.steps
    pb = await stick.playback(pkg)
    if pb.get("state") in ("playing", "paused", "buffering", "connecting"):
        await stick.shell(f"am force-stop {pkg}", timeout=6)   # don't mistake the old game for the new one
        steps.append("closed Prime (it was playing something else)")
    if not await open_app(stick, pkg):
        res.error = "couldn't open Prime Video"
        return res
    steps.append("opened Prime")
    deadline = time.monotonic() + timeout_s
    chose = False             # we pressed select on the game (or its Watch Live)
    keys = scrolls = empties = profiles = 0
    tabs_tried: set[str] = set()
    blocked: set[str] = set()
    last_focus = last_key = None
    last_select: tuple[tuple, float] | None = None   # (bounds pressed, when)
    resumed = False

    async def press(k: str, why: str = "") -> None:
        nonlocal keys, last_key
        await stick.key(k)
        keys += 1
        last_key = k
        if why:
            steps.append(why)

    while time.monotonic() < deadline and keys < max_keys:
        await asyncio.sleep(settle_s)
        pb = await stick.playback(pkg)
        state = pb.get("state")
        if state == "playing" and chose:
            steps.append("playing (confirmed by stick)")
            res.ok = True
            return res
        if chose and state in ("buffering", "connecting"):
            continue
        if chose and state == "paused" and not resumed:
            resumed = True
            await press("KEYCODE_MEDIA_PLAY", "pressed play (the stream was paused)")
            continue
        nodes = parse_ui(await stick.ui_xml())
        if not nodes:
            empties += 1
            if empties >= (12 if chose else 5):
                res.error = "couldn't read the screen (uiautomator dump failed)"
                return res
            continue
        empties = 0
        text = screen_text(nodes)
        if any(w in text for w in BLACKOUT_WORDS):
            steps.append("blackout: this game isn't available in your area on Prime")
            res.error, res.blackout = "blacked out", True
            return res
        f = focused(nodes)
        fkey = f.bounds if f else None
        if last_key and last_key != SELECT and fkey == last_focus:
            blocked.add(last_key)      # that press didn't move focus: try another way
        elif fkey != last_focus:
            blocked = set()
        last_focus = fkey

        async def go_to(target: UiNode, why: str) -> bool:
            """One press toward target (select once there). False = can't see the focus."""
            nonlocal chose, last_select
            k = step_toward(nodes, target, blocked)
            if k is None:
                return False
            if k == SELECT:
                if last_select and last_select[0] == target.bounds and time.monotonic() - last_select[1] < select_wait_s:
                    return True        # pressed it a moment ago: give the next screen time to load
                chose = True
                last_select = (target.bounds, time.monotonic())
                await press(k, why)
            else:
                await press(k)
            return True

        if any(w in text for w in PROFILE_WORDS) and profiles < 2:
            profiles += 1
            await press(SELECT, "picked the profile")
            await asyncio.sleep(settle_s * 2)
            continue
        btn = find_button(nodes)
        if btn is None and chose:
            btn = find_button(nodes, PLAY_BUTTONS)
        if btn is not None and (chose or page_is_game(nodes, game)):
            if not await go_to(btn, f"pressed {btn.label or subtree_text(nodes, btn.idx) or 'Watch Live'!r}"):
                res.error = "can't move focus to the Watch Live button"
                return res
            continue
        tile = find_game_tile(nodes, game)
        if tile is not None:
            if not await go_to(tile, f"selected {subtree_text(nodes, tile.idx)[:60]!r}"):
                res.error = "found the game but can't move focus to its tile"
                return res
            continue
        if chose:
            continue           # the page after select is still loading
        if btn is not None:
            await press(BACK, "left another event's page")
            continue
        tab = find_tab(nodes, tabs_tried) if scrolls == 0 else None
        if tab is not None:
            word, node = tab
            k = step_toward(nodes, node, blocked)
            if k == SELECT:
                tabs_tried.add(word)
                await press(k, f"opened the {word!r} tab")
                continue
            if k is not None:
                await press(k)
                continue
            tabs_tried.add(word)
        if scrolls < max_scrolls:
            scrolls += 1
            await press(DIRS["down"], f"scrolled down ({scrolls})")
            continue
        res.error = "couldn't find the game in Prime Video"
        return res
    res.error = res.error or ("pressed Watch Live but video never started" if chose else
                              "ran out of time looking for the game in Prime Video")
    return res
