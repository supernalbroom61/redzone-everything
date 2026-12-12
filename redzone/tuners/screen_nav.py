"""Get to a live game inside any streaming app on a Fire TV stick by reading the screen, no link needed.

Most apps take no public deep link to a live game on Fire TV, and nobody pastes those. So when Pulse has no
link (or the link didn't play), a stick that can be read over adb gets there the way you would with the remote:

  1. open the app (force-stopped first if it's playing something else, so we never "confirm" the old game)
  2. read the screen: `uiautomator dump` lists every view with its text, content-desc, bounds and focus
  3. clear the profile picker ("Who's watching?"); find the tile that names both teams (nicknames like
     "Packers", abbreviations like "GB"), or, failing that, the one LIVE tile of the game's show
     ("Thursday Night Football", "Sunday Night Football", "Premier League"); for a channel (NFL RedZone),
     the tile with the channel's name
  4. move focus there with the D-pad (several presses in one go when the tiles in between can be counted,
     then re-read: TV focus doesn't jump by pixels, so this stays closed-loop), and press select
  5. on the game's page press "Watch Live" / "Resume from live" / "Play Live" (never "from beginning")
  6. done only when the stick's media session says the app is playing AND we selected the game ourselves

Not found on screen: open the app's Sports / Live tab if one is visible, then scroll down row by row.
After a deep link, `land_live` does steps 3 and 5 only: get past the profile picker and pick Live.

What each app calls things lives in services.py. The parsing and navigation logic are tested against hand-made
XML in tests/fixtures/prime_ui/ and tests/fixtures/service_ui/, written in the shape uiautomator produces; they
are NOT dumps from the real apps. What the real apps expose to uiautomator (tile titles as text or
content-desc, or nothing on image-only tiles) is unverified.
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

PROFILE_WORDS = ("who's watching", "who is watching", "choose a profile", "choose your profile", "select a profile",
                 "select your profile", "pick a profile", "switch profile")
STILL_WORDS = ("are you still watching", "still watching?", "still there?")   # select = keep watching
BLACKOUT_WORDS = ("regional restriction", "not available in your location", "blackout", "isn't available in your area",
                  "not available in your area")
# Buttons on an event's page, best first. "beginning"/"start over"/"trailer" are never pressed.
LIVE_BUTTONS = ("watch live", "resume from live", "join live", "go to live", "jump to live", "play live",
                "watch now live", "live")
PLAY_BUTTONS = ("resume", "watch now", "play")
NEVER = ("beginning", "start over", "from start", "from the start", "restart", "trailer", "episodes", "more details",
         "watchlist", "record", "replay", "highlights", "condensed", "recap", "subscribe", "upgrade", "sign up",
         "add-on", "free trial")    # also: never buy anything
NAV_TABS = ("sports", "live tv")
# The game's brand when a tile shows logos but no team names, by league.
BRANDS = {"nfl": ("thursday night football", "tnf", "black friday football", "nfl"),
          "nba": ("nba on prime", "nba"), "nhl": ("nhl",), "mlb": ("mlb",), "wnba": ("wnba",)}
ALIASES = {"76ers": {"sixers"}, "sixers": {"76ers"}, "trail blazers": {"blazers"}, "timberwolves": {"wolves"},
           "commanders": {"washington"},
           # soccer: tiles use the short names
           "manchester united": {"man utd", "man united"}, "manchester city": {"man city"},
           "tottenham hotspur": {"tottenham", "spurs"}, "wolverhampton wanderers": {"wolves"},
           "brighton hove albion": {"brighton"}, "nottingham forest": {"nott'm forest", "forest"},
           "newcastle united": {"newcastle"}, "west ham united": {"west ham"}, "paris saint germain": {"psg"},
           "inter miami cf": {"inter miami", "miami"}, "la galaxy": {"galaxy"}}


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
    return re.sub(r"[^a-z0-9'+]+", " ", (s or "").lower().replace("\u2019", "'")).strip()


def screen_text(nodes: list[UiNode]) -> str:
    return " | ".join(n.label for n in nodes if n.label).lower().replace("\u2019", "'")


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

# Last words many teams share ("Leeds United", "Ohio State"): never enough on their own.
GENERIC_LAST = {"united", "city", "athletic", "county", "town", "rovers", "wanderers", "albion", "hotspur",
                "state", "tech", "football", "club"}


def team_terms(team) -> tuple[set[str], set[str]]:
    """(strong, weak) words for a team: strong = nickname phrases ("packers", "red wings"), weak = abbreviation."""
    strong: set[str] = set()
    name = _norm(getattr(team, "name", "") or "")
    if name:
        strong.add(name)
        strong |= ALIASES.get(name, set())
        last = name.split()[-1]
        if len(last) > 3 and last != name and last not in GENERIC_LAST:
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


def find_game_tile(nodes: list[UiNode], game, brands: dict | None = None) -> UiNode | None:
    """The focusable tile for this game on screen, or None. brands: league -> the show's name in this app."""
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
    shows = (BRANDS if brands is None else brands).get(league, ())
    cands = []
    for ti in sorted({tile_of(nodes, n.idx) for n in nodes if n.label}):
        txt = _norm(subtree_text(nodes, ti))
        if not (nodes[ti].focusable or nodes[ti].clickable) or nodes[ti].area <= 0 or _MATCHUP.search(txt):
            continue
        if _is_live(txt) and any(re.search(rf"\b{re.escape(b)}\b", txt) for b in shows):
            cands.append(nodes[ti])
    return cands[0] if len(cands) == 1 else None


def find_channel_tile(nodes: list[UiNode], words: tuple[str, ...]) -> UiNode | None:
    """The tile of a live channel ("NFL RedZone", "CBS"): one of its lines is the channel's name (best), or its
    text starts with it. Earlier words beat later ones; a LIVE badge breaks ties."""
    badges = {"live", "now", "on now", "live now"}
    best: tuple[int, int, int] | None = None
    pick = None
    for ti in sorted({tile_of(nodes, n.idx) for n in nodes if n.label}):
        t = nodes[ti]
        if not (t.focusable or t.clickable) or t.area <= 0:
            continue
        lines, stack = [], [ti]
        while stack:
            n = nodes[stack.pop()]
            lines += [x for x in (_norm(n.text), _norm(n.desc)) if x and x not in badges]
            stack.extend(reversed(n.children))
        whole = " ".join(lines)
        for rank, w in enumerate(words):
            w = _norm(w)
            score = 2 if w in lines else 1 if whole.startswith(w + " ") else 0
            if not score:
                continue
            key = (score, -rank, 1 if _is_live(_norm(subtree_text(nodes, ti))) else 0)
            if best is None or key > best:
                best, pick = key, t
    return pick


def page_is_game(nodes: list[UiNode], game) -> bool:
    return match_score(" ".join(n.label for n in nodes), game) > 0


def _in_menu(n: UiNode) -> bool:
    """On the app's top bar or left rail, where tabs live (a "Live" tab there is not a Watch Live button)."""
    x, y = n.center
    return y < 110 or x < 110


def find_button(nodes: list[UiNode], words=LIVE_BUTTONS, tabs: tuple[str, ...] = NAV_TABS) -> UiNode | None:
    """A Watch Live style button (focusable), best wording first. A tile that merely carries a LIVE badge
    next to its title isn't a button: the button's whole text must be (about) the wording. A menu tab that
    reads like a button ("Live" on the top bar) isn't one either."""
    tab_words = {_norm(t) for t in tabs}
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
            if (w == "live" and whole != "live") or len(whole) > 40 or (whole in tab_words and _in_menu(t)):
                continue
            return t
    return None


def find_tab(nodes: list[UiNode], tried: set[str], tabs: tuple[str, ...] = NAV_TABS) -> tuple[str, UiNode] | None:
    for w in tabs:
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


def _outer_tiles(nodes: list[UiNode]) -> list[UiNode]:
    """Focusable views that aren't inside another focusable view (the cards, not the bits on them)."""
    out = []
    for n in nodes:
        if not n.focusable or n.area <= 0:
            continue
        p = n.parent
        while p >= 0 and not nodes[p].focusable:
            p = nodes[p].parent
        if p < 0:
            out.append(n)
    return out


def plan_keys(nodes: list[UiNode], target: UiNode, blocked: "set[str] | frozenset[str]" = frozenset(),
              most: int = 6) -> list[str]:
    """The presses to send in one go toward target: [SELECT] when focus is on it; several of the same D-pad
    key when the tiles in between can be counted (same row: one press per tile; rows between: one per row);
    one press otherwise; [] when focus can't be seen. The caller re-reads the screen after each batch."""
    k = step_toward(nodes, target, blocked)
    if k is None:
        return []
    if k == SELECT:
        return [SELECT]
    f = focused(nodes)
    assert f is not None
    fl, ft, fr, fb = f.bounds
    tl, tt, tr, tb = target.bounds
    (fx, fy), (tx, ty) = f.center, target.center
    others = [n for n in _outer_tiles(nodes) if n.idx not in (f.idx, target.idx)
              and not n.contains(f.center) and not f.contains(n.center) and not n.contains(target.center)]
    if k in (DIRS["left"], DIRS["right"]):
        if not (tt < fb and ft < tb):
            return [k]                     # not on the same row: one press, then look again
        lo, hi = sorted((fx, tx))
        between = [n for n in others if lo < n.center[0] < hi and n.bounds[1] < fb and ft < n.bounds[3]]
        return [k] * min(most, len(between) + 1)
    lo, hi = sorted((fy, ty))
    ys = sorted(n.center[1] for n in others if lo < n.center[1] < hi
                and not (n.bounds[1] < fb and ft < n.bounds[3]) and not (n.bounds[1] < tb and tt < n.bounds[3]))
    rows = 0
    last = None
    for y in ys:
        if last is None or y - last > 20:
            rows += 1
        last = y
    return [k] * min(most, rows + 1)


# --- the navigator ----------------------------------------------------------------------------------------

@dataclass
class NavResult:
    ok: bool
    steps: list[str] = field(default_factory=list)
    error: str = ""
    blackout: bool = False
    tab: str = ""          # the tab the game was found under, if any (try it first next time)


async def open_app(stick, pkg: str) -> bool:
    for cat in ("android.intent.category.LAUNCHER", "android.intent.category.LEANBACK_LAUNCHER"):
        r = await stick.shell(f"monkey -p {pkg} -c {cat} 1", timeout=10)
        if r.ok and "no activities found" not in r.out.lower() and "aborted" not in r.out.lower():
            return True
    return False


async def playing_link(stick, pkg: str, pattern: str) -> str | None:
    """Best effort: the deep link of what this app is playing, if the stick lets it show (the player
    activity's intent). Android usually hides a link's path in what it reports ("dat=https://host/..."),
    so None is the expected answer; a cut-short link is never returned."""
    if not pattern:
        return None
    r = await stick.shell(f"dumpsys activity activities | grep -A40 {pkg} | grep -o -m5 'dat=[^ }}]*'", timeout=8)
    hits = {m.group(0) for line in (getattr(r, "out", "") or "").splitlines() if "..." not in line
            for m in [re.search(pattern, line)] if m}
    return hits.pop() if len(hits) == 1 else None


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


def never_close(pkg: str) -> bool:
    """YouTube TV is never force-stopped: it's the app every switch and replay goes back to (and closing it
    means a cold start, the profile picker and a lost rewind buffer). Only the app we're navigating gets closed."""
    from redzone.tuners.adb import YTTV_PACKAGES
    return not pkg or pkg in YTTV_PACKAGES


def can_navigate(stick) -> bool:
    """Only an adb stick can read the screen with bounds (the agent app and a Samsung TV can't, yet)."""
    return getattr(stick, "kind", "") == "adb" and callable(getattr(stick, "ui_xml", None))


def _prime():
    from redzone.tuners.services import SERVICES
    return SERVICES["prime"]


async def find_live(stick, pkg: str, game=None, *, svc=None, channel: tuple[str, ...] = (), linked: bool = False,
                    tab_first: str = "", timeout_s: float = 45.0, settle_s: float = 0.5, max_keys: int = 45,
                    max_scrolls: int = 8, select_wait_s: float = 4.0, idle_reads: int = 4) -> NavResult:
    """Open the app on this stick and start the game's (or channel's) live stream by reading the screen.
    See the module doc. svc = the app (services.Service; Prime when not given). channel = a channel's tile
    words instead of a game. linked = a deep link already opened the app: don't reopen it, just get past the
    profile picker and press Live; give up after idle_reads screens with nothing to do (the link didn't land
    on the game), so the caller can look for it instead."""
    svc = svc or _prime()
    name = svc.name
    live_words = tuple(svc.live_buttons) + LIVE_BUTTONS
    tabs = tuple(dict.fromkeys(((tab_first,) if tab_first else ()) + tuple(svc.tabs)))
    res = NavResult(False)
    steps = res.steps
    if not linked:
        pb = await stick.playback(pkg)
        if pb.get("state") in ("playing", "paused", "buffering", "connecting") and not never_close(pkg):
            await stick.shell(f"am force-stop {pkg}", timeout=6)   # don't mistake the old game for the new one
            steps.append(f"closed {name} (it was playing something else)")
        if not await open_app(stick, pkg):
            res.error = f"couldn't open {name}"
            return res
        steps.append(f"opened {name}")
    deadline = time.monotonic() + timeout_s
    chose = linked            # we pressed select on the game (or its Watch Live); a link counts as choosing
    keys = scrolls = empties = profiles = stills = idle = 0
    tabs_tried: set[str] = set()
    blocked: set[str] = set()
    last_focus = last_key = None
    last_select: tuple[tuple, float] | None = None   # (bounds pressed, when)
    resumed = False

    async def press(*ks: str, why: str = "") -> None:
        nonlocal keys, last_key
        await stick.key(*ks)
        keys += len(ks)
        last_key = ks[-1]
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
            await press("KEYCODE_MEDIA_PLAY", why="pressed play (the stream was paused)")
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
            steps.append(f"blackout: this game isn't available in your area on {name}")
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
            """Presses toward target (select once there). False = can't see the focus."""
            nonlocal chose, last_select
            ks = plan_keys(nodes, target, blocked)
            if not ks:
                return False
            if ks == [SELECT]:
                if last_select and last_select[0] == target.bounds and time.monotonic() - last_select[1] < select_wait_s:
                    return True        # pressed it a moment ago: give the next screen time to load
                chose = True
                last_select = (target.bounds, time.monotonic())
                await press(SELECT, why=why)
            else:
                await press(*ks)
            return True

        if any(w in text for w in PROFILE_WORDS) and profiles < 2:
            profiles += 1
            await press(SELECT, why="picked the profile")
            await asyncio.sleep(settle_s * 2)
            continue
        if any(w in text for w in STILL_WORDS) and stills < 2:
            stills += 1
            await press(SELECT, why="answered 'still watching?'")
            continue
        on_page = game is not None and page_is_game(nodes, game)
        btn = find_button(nodes, live_words, tabs)
        if btn is None and chose and (last_select or on_page or game is None):
            btn = find_button(nodes, PLAY_BUTTONS, tabs)     # never a "Watch now" on some other show's banner
        on_it = chose or on_page
        if btn is not None and on_it:
            if not await go_to(btn, f"pressed {btn.label or subtree_text(nodes, btn.idx) or 'Watch Live'!r}"):
                res.error = "can't move focus to the Watch Live button"
                return res
            idle = 0
            continue
        if linked:
            tile = None    # a link opened the game's page: only its buttons count, not other games' tiles
        elif channel:
            tile = find_channel_tile(nodes, channel)
        else:
            tile = find_game_tile(nodes, game, svc.brands) if game is not None else None
        if tile is not None:
            if not await go_to(tile, f"selected {subtree_text(nodes, tile.idx)[:60]!r}"):
                res.error = "found the game but can't move focus to its tile"
                return res
            idle = 0
            continue
        if chose:
            idle += 1
            if linked and idle >= idle_reads and last_select is None:
                res.error = "the link opened the app but not the game"
                return res
            continue           # the page after select is still loading
        if btn is not None:
            await press(BACK, why="left another event's page")
            continue
        tab = find_tab(nodes, tabs_tried, tabs) if scrolls == 0 else None
        if tab is not None:
            word, node = tab
            k = step_toward(nodes, node, blocked)
            if k == SELECT:
                tabs_tried.add(word)
                res.tab = word
                await press(k, why=f"opened the {word!r} tab")
                continue
            if k is not None:
                await press(k)
                continue
            tabs_tried.add(word)
        if scrolls < max_scrolls:
            scrolls += 1
            await press(DIRS["down"], why=f"scrolled down ({scrolls})")
            continue
        res.error = f"couldn't find the {'channel' if channel else 'game'} in {name}"
        return res
    res.error = res.error or ("pressed Watch Live but video never started" if chose else
                              f"ran out of time looking for the game in {name}")
    return res
