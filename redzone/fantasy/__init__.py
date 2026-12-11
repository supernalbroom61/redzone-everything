"""Fantasy football, basketball and hockey: follow YOUR players (and your opponent's) across every game on TV.

Two jobs:
  1. boosts()     - a game gets a boost while one of the matchup's starters has the ball in the red zone.
  2. tag_plays()  - when a followed player makes a notable play (TD, big gain, turnover), the play is tagged.
                    Tagged plays are "follow" events for the decider: the feed shows them ~30 s before your
                    stream does, so it can switch over and catch the play live, or queue it as a catch-up
                    replay if it can't get there in time.

Providers: ESPN (redzone.fantasy.espn) and Sleeper (redzone.fantasy.sleeper). Both are read-only and both
give each player's ESPN athlete id, which is how a play-by-play line is matched to your roster.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace

from redzone.models import GameState, League, Phase, Play


@dataclass
class Starter:
    name: str
    pos: str
    team: str          # NFL abbr (ESPN style: WSH, not WAS)
    mine: bool
    espn_id: str = ""  # ESPN athlete id; "" = match by name
    league: str = ""   # which of your fantasy leagues (when you follow more than one)
    picked: bool = False  # you chose this player specifically (Settings → Fantasy → Who to follow)
    sport: str = "nfl"    # nfl | nba | nhl
    team_id: str = ""     # ESPN team id when known (ESPN fantasy pro-team ids are ESPN's team ids)
    points: float | None = None   # fantasy points so far this week (live)
    proj: float | None = None     # projected fantasy points for the week (Sleeper / ESPN projections)
    sleeper_id: str = ""

    @property
    def key(self) -> str:
        """Stable id for settings: the ESPN athlete id, else the name."""
        return self.espn_id or self.name


@dataclass
class Matchup:
    me: str = ""
    opponent: str = ""
    my_points: float | None = None
    opp_points: float | None = None
    starters: list[Starter] = field(default_factory=list)
    fetched: float = 0.0
    error: str = ""
    provider: str = ""
    league: str = ""
    key: str = ""      # "sleeper:<league id>" / "espn:<league id>": which team to follow, in settings
    others: list["Matchup"] = field(default_factory=list)   # your other leagues, merged into starters


def merge(ms: list[Matchup]) -> Matchup | None:
    """One Matchup for the engine: the first good league's scoreboard, every league's starters."""
    good = [m for m in ms if not m.error]
    if not ms:
        return None
    if not good:
        return ms[0]
    head = good[0]
    out = Matchup(head.me, head.opponent, head.my_points, head.opp_points, [], head.fetched, "", head.provider,
                  head.league, head.key, good[1:])
    seen: set[tuple] = set()
    for m in good:
        for s in m.starters:
            key = (s.espn_id or s.name, s.mine)
            if key not in seen:
                seen.add(key)
                out.starters.append(s)
    return out


def select(leagues: list[Matchup], teams: list[str] | None = None, only: list[str] | None = None,
           picks: list[Starter] | None = None) -> Matchup | None:
    """Who to follow, from your settings:
      teams - which fantasy teams (Matchup.key); empty = all of them
      only  - which of YOUR starters (Starter.key); empty = all of them. Opponents' starters are unaffected.
      picks - any players you chose to follow, fantasy team or not
    Players you chose (only or picks) are marked picked: they also boost a game while they're on the field."""
    chosen = [m for m in leagues if not teams or m.key in teams]
    base = merge(chosen)
    if base is None and not picks:
        return None
    if base is None:
        base = Matchup(league="your picks")
    else:
        base = Matchup(base.me, base.opponent, base.my_points, base.opp_points, list(base.starters), base.fetched,
                       base.error, base.provider, base.league, base.key, base.others)
    if only:
        want = set(only)
        base.starters = [s if not s.mine else replace(s, picked=True)
                         for s in base.starters if not s.mine or s.key in want]
    have = {s.key: i for i, s in enumerate(base.starters) if s.mine}
    for p in picks or []:
        if p.key in have:
            s = base.starters[have[p.key]]
            base.starters[have[p.key]] = replace(s, picked=True)
        else:
            base.starters.append(replace(p, mine=True, picked=True, league=p.league or "your picks"))
            have[p.key] = len(base.starters) - 1
    if picks and base.error and not chosen:
        base.error = ""
    return base


def boosts(m: Matchup | None, g: GameState, mine_pts: float, opp_pts: float) -> tuple[float, str] | None:
    """(points, label) when one of the matchup's starters is with the ball in the red zone."""
    if m is None or g.league not in FOOTBALL or g.phase != Phase.LIVE:
        return None
    s = g.situation
    if not s.possession or s.yards_to_goal is None or s.yards_to_goal > 20:
        return None
    best = None
    for st in m.starters:
        if st.sport != SPORT[g.league] or st.team != s.possession or st.pos in ("D/ST", "K"):
            continue
        pts = mine_pts if st.mine else opp_pts
        label = f"{'your' if st.mine else 'their'} {st.pos} {_last(st.name)} in the red zone"
        if best is None or pts > best[0]:
            best = (pts, label)
    return best


# --- following players play by play --------------------------------------------

_PARENS = re.compile(r"\([^)]*\)")
_SUFFIXES = {"jr.", "jr", "sr.", "sr", "ii", "iii", "iv", "v"}


def _last(name: str) -> str:
    parts = [x for x in name.split() if x.lower() not in _SUFFIXES]
    return parts[-1] if parts else name


def pbp_name(full: str) -> str:
    """'Ja'Marr Chase' -> "J.Chase" (how NFL play text names players)."""
    parts = [x for x in full.split() if x.lower() not in _SUFFIXES]
    if len(parts) < 2:
        return ""
    return f"{parts[0][0]}.{''.join(parts[1:])}"


def _named(st: Starter, p: Play) -> bool:
    if st.espn_id and p.athletes:
        return st.espn_id in p.athletes
    if st.sport == "ncaaf":   # college play text spells out full names
        return _in_text(st, _PARENS.sub("", p.text or "")) >= 0
    key = pbp_name(st.name)
    # Tacklers are named in parentheses; they didn't make the play.
    return bool(key) and key in _PARENS.sub("", p.text or "").replace(" ", "")


def _what(p: Play, st: Starter) -> str:
    t = (p.text or "").lower()
    if p.kind == "td" or "touchdown" in t:
        return "TD"
    if p.kind == "fg" or "field goal is good" in t:
        return "FG"
    if p.kind == "turnover" or "intercepted" in t or "fumbles" in t:
        return "turnover"
    if p.yards is not None:
        verb = "catch" if " to " in t and "pass" in t and st.pos in ("WR", "TE", "RB") else \
               "pass" if "pass" in t else "run"
        return f"{p.yards}-yd {verb}"
    return "big play"


def notable(p: Play, st: Starter, min_yards: int, opponent_mode: str) -> bool:
    """Worth leaving another game for? Yours: TDs, turnovers, big gains. Theirs: TDs only (by default)."""
    t = (p.text or "").lower()
    td = p.kind == "td" or "touchdown" in t
    if not st.mine:
        if opponent_mode == "off":
            return False
        if opponent_mode == "td_only":
            return td
    if td:
        return True
    if st.pos == "K":
        return p.kind == "fg" and (p.yards or 0) >= 50
    if p.kind == "turnover" or "intercepted" in t or "fumbles" in t:
        return True
    return p.yards is not None and p.yards >= min_yards


def follow_labels(m: Matchup | None, g: GameState, min_yards: int = 15, opponent_mode: str = "td_only",
                  nba_mode: str = "clutch") -> dict[str, str]:
    """play id -> label ("your WR Chase: 34-yd catch") for recent plays a followed player made.
    Pure: never touches the Play objects, which the cloud shares between subscribers."""
    if m is None or not m.starters:
        return {}
    if g.league in (League.NBA, League.NHL):
        return _hoops_hockey_labels(m, g, opponent_mode, nba_mode)
    if g.league not in FOOTBALL:
        return {}
    teams = {g.home.abbr, g.away.abbr}
    here = [s for s in m.starters if s.sport == SPORT[g.league] and s.team in teams and s.pos != "D/ST"]
    if not here:
        return {}
    out: dict[str, str] = {}
    plays = list(g.recent_plays)
    if g.last_play and all(p.id != g.last_play.id for p in plays):
        plays.append(g.last_play)
    for p in plays:
        if not p.id or p.id in out:
            continue
        hits = [s for s in here if _named(s, p) and notable(p, s, min_yards, opponent_mode)]
        if not hits:
            continue
        hits.sort(key=lambda s: not s.mine)   # your guy first
        s = hits[0]
        who = f"{'your' if s.mine else 'their'} {s.pos} {_last(s.name)}" if s.pos else f"{s.name}"
        out[p.id] = f"{who}: {_what(p, s)}"
    return out


def tag_plays(m: Matchup | None, g: GameState, min_yards: int = 15, opponent_mode: str = "td_only") -> list[str]:
    """Single-user convenience: set Play.follow on new tagged plays and return their labels."""
    labels = follow_labels(m, g, min_yards, opponent_mode)
    out = []
    plays = list(g.recent_plays) + ([g.last_play] if g.last_play else [])
    done = set()
    for p in plays:
        lab = labels.get(p.id)
        if lab and not p.follow:
            p.follow = lab
            if p.id not in done:
                out.append(lab)
        done.add(p.id)
    return out


def on_field(m: Matchup | None, g: GameState, picked_only: bool = False) -> list[Starter]:
    """Your starters in this game whose team has the ball right now (with picked_only: just the ones you chose)."""
    if m is None or g.league not in FOOTBALL or g.phase != Phase.LIVE or not g.situation.possession:
        return []
    return [s for s in m.starters if s.mine and s.sport == SPORT[g.league] and (s.picked or not picked_only)
            and s.team == g.situation.possession and s.pos not in ("D/ST", "K")]


def picked_boost(m: Matchup | None, g: GameState, pts: float) -> tuple[float, str] | None:
    """A small, steady boost while a player you chose has the ball: the TV leans toward following them."""
    here = on_field(m, g, picked_only=True)
    if not here or pts <= 0:
        return None
    names = ", ".join(_last(s.name) for s in here[:2])
    return pts, f"{names} on the field"


# --- basketball and hockey ---------------------------------------------------------

SPORT = {League.NFL: "nfl", League.NBA: "nba", League.NHL: "nhl", League.NCAAF: "ncaaf"}
FOOTBALL = (League.NFL, League.NCAAF)
# The same team, spelled differently by ESPN's scoreboard, ESPN fantasy and Sleeper.
_TEAM_ALIASES = [{"GS", "GSW"}, {"NY", "NYK"}, {"NO", "NOP", "NOR"}, {"SA", "SAS"}, {"UTAH", "UTA", "UTH"},
                 {"WSH", "WAS"}, {"PHX", "PHO"}, {"BKN", "BRK", "BKO"}, {"PHI", "PHL"}, {"LA", "LAK"},
                 {"NJ", "NJD"}, {"SJ", "SJS"}, {"TB", "TBL"}, {"VGK", "VEG", "VGS"}, {"MTL", "MON"},
                 {"CBJ", "CLS"}, {"CHA", "CHO"}]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def team_match(abbr: str, team_abbr: str) -> bool:
    a, b = (abbr or "").upper(), (team_abbr or "").upper()
    if not a or not b:
        return False
    return a == b or any(a in grp and b in grp for grp in _TEAM_ALIASES)


def in_game(st: Starter, g: GameState) -> bool:
    if st.sport != SPORT.get(g.league):
        return False
    if st.team_id and st.team_id in (g.home.id, g.away.id):
        return True
    return team_match(st.team, g.home.abbr) or team_match(st.team, g.away.abbr)


def _in_text(st: Starter, text: str) -> int:
    """Where the player's full name is in the play text (-1 if not)."""
    n = _norm(st.name)
    return _norm(text).find(n) if n else -1


def _hoops_hockey_labels(m: Matchup, g: GameState, opponent_mode: str, nba_mode: str) -> dict[str, str]:
    """NHL: your players' goals and assists (rare, and the biggest fantasy swing in hockey).
    NBA: by default only clutch buckets (last 2:00 of the 4th or OT, within 5): every made basket
    would be dozens a night; "threes" adds made threes and dunks any time; "off" turns it off."""
    here = [s for s in m.starters if in_game(s, g)]
    if not here or (g.league == League.NBA and nba_mode == "off"):
        return {}
    out: dict[str, str] = {}
    plays = list(g.recent_plays)
    if g.last_play and all(p.id != g.last_play.id for p in plays):
        plays.append(g.last_play)
    for p in plays:
        if not p.id or p.id in out:
            continue
        text = p.text or ""
        if g.league == League.NHL:
            if p.kind != "goal":
                continue
            low = _norm(text)
            cut = low.find("assist")
            hits = []
            for s in here:
                if not s.mine and opponent_mode == "off":
                    continue
                at = s.espn_id and p.athletes and s.espn_id in p.athletes
                i = _in_text(s, text)
                if not at and i < 0:
                    continue
                first = (p.athletes and p.athletes[0] == s.espn_id) if at else (cut < 0 or i < cut)
                if not s.mine and not first and opponent_mode != "all":
                    continue    # your opponent's players: their goals, not their assists (unless "all")
                hits.append((not s.mine, not first, s, "goal" if first else "assist"))
            if hits:
                hits.sort(key=lambda h: h[:2])
                _, _, s, what = hits[0]
                out[p.id] = f"{'your' if s.mine else 'their'} {s.pos} {_last(s.name)}: {what}"
            continue
        # NBA
        if not p.scoring:
            continue
        late = (g.period or 0) >= 4 and g.clock_s is not None and g.clock_s <= 120 \
            and abs((g.home.score or 0) - (g.away.score or 0)) <= 5
        big = p.kind == "three" or "dunk" in text.lower()
        if not (late or (nba_mode == "threes" and big)):
            continue
        for s in sorted(here, key=lambda s: not s.mine):
            if not s.mine and opponent_mode != "all":
                continue
            # The scorer comes first: in the play's athletes, and at the start of ESPN's text.
            if (p.athletes[0] == s.espn_id) if (s.espn_id and p.athletes) else _in_text(s, text) == 0:
                what = ("clutch three" if p.kind == "three" else "clutch bucket") if late else \
                       ("three" if p.kind == "three" else "dunk")
                out[p.id] = f"{'your' if s.mine else 'their'} {s.pos} {_last(s.name)}: {what}"
                break
    return out


def live_boost(m: Matchup | None, g: GameState, mine_each: float, opp_each: float, cap: float
               ) -> tuple[float, str] | None:
    """NBA/NHL: a live game with your fantasy players in it, per player (your opponent's count less), capped.
    Basketball and hockey have no red zone: every minute your players are on the floor is points."""
    if m is None or g.league not in (League.NBA, League.NHL) or g.phase != Phase.LIVE:
        return None
    here = [s for s in m.starters if in_game(s, g)]
    if not here:
        return None
    mine = [s for s in here if s.mine]
    pts = min(cap, mine_each * len(mine) + opp_each * (len(here) - len(mine)))
    if pts <= 0:
        return None
    who = mine or here
    names = ", ".join(_last(s.name) for s in who[:3]) + (f" +{len(who) - 3}" if len(who) > 3 else "")
    return pts, f"{'your' if mine else 'their'} {SPORT[g.league].upper()} fantasy: {names}"


# Back-compat: `fantasy.parse` / `fantasy.fetch` are ESPN's.
from redzone.fantasy.espn import fetch, parse  # noqa: E402,F401
