"""Fantasy football: follow YOUR players (and your opponent's) across every game on TV.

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
from dataclasses import dataclass, field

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
        base.starters = [s if not s.mine else Starter(s.name, s.pos, s.team, True, s.espn_id, s.league, True)
                         for s in base.starters if not s.mine or s.key in want]
    have = {s.key: i for i, s in enumerate(base.starters) if s.mine}
    for p in picks or []:
        if p.key in have:
            s = base.starters[have[p.key]]
            base.starters[have[p.key]] = Starter(s.name, s.pos, s.team, True, s.espn_id, s.league, True)
        else:
            base.starters.append(Starter(p.name, p.pos, p.team, True, p.espn_id, p.league or "your picks", True))
            have[p.key] = len(base.starters) - 1
    if picks and base.error and not chosen:
        base.error = ""
    return base


def boosts(m: Matchup | None, g: GameState, mine_pts: float, opp_pts: float) -> tuple[float, str] | None:
    """(points, label) when one of the matchup's starters is with the ball in the red zone."""
    if m is None or g.league != League.NFL or g.phase != Phase.LIVE:
        return None
    s = g.situation
    if not s.possession or s.yards_to_goal is None or s.yards_to_goal > 20:
        return None
    best = None
    for st in m.starters:
        if st.team != s.possession or st.pos in ("D/ST", "K"):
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
                  ) -> dict[str, str]:
    """play id -> label ("your WR Chase: 34-yd catch") for recent plays a followed player made.
    Pure: never touches the Play objects, which the cloud shares between subscribers."""
    if m is None or not m.starters or g.league != League.NFL:
        return {}
    teams = {g.home.abbr, g.away.abbr}
    here = [s for s in m.starters if s.team in teams and s.pos != "D/ST"]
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
        out[p.id] = f"{'your' if s.mine else 'their'} {s.pos} {_last(s.name)}: {_what(p, s)}"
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
    if m is None or g.league != League.NFL or g.phase != Phase.LIVE or not g.situation.possession:
        return []
    return [s for s in m.starters if s.mine and (s.picked or not picked_only)
            and s.team == g.situation.possession and s.pos not in ("D/ST", "K")]


def picked_boost(m: Matchup | None, g: GameState, pts: float) -> tuple[float, str] | None:
    """A small, steady boost while a player you chose has the ball: the TV leans toward following them."""
    here = on_field(m, g, picked_only=True)
    if not here or pts <= 0:
        return None
    names = ", ".join(_last(s.name) for s in here[:2])
    return pts, f"{names} on the field"


# Back-compat: `fantasy.parse` / `fantasy.fetch` are ESPN's.
from redzone.fantasy.espn import fetch, parse  # noqa: E402,F401
