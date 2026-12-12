"""The big players for your bets: the players in your prop legs, and when they're in the moment.

A prop leg ("Travis Kelce Anytime Touchdown Scorer", "LeBron James Over 27.5 Points") names a player and
a stat. That player matters more to you than anyone else on the field, so Pulse leans toward his game when:

  football   his team is at the goal line or in the red zone and his leg is a touchdown
             (star_goal_line / star_red_zone); a yards or catches leg is close to its line late (star_near_line);
             his team has the ball, or he just made a play (star_involved)
  basketball his leg is close to its line late: "needs 3 pts, 2:10 left" (star_near_line)
  hockey     an anytime-goal or points leg while his team is on the power play or the other net is empty
  soccer     an anytime-goal leg when his team has a penalty coming (star_goal_line)
  baseball   a hits / homer / total-bases leg while he's at the plate late, a strikeouts leg near its line

The live stat comes from ESPN's box score (player_stats). A leg that has already cashed or can't anymore
stops boosting. The last leg of a parlay counts extra (star_last_leg). The label is the TV's lower third:
"Your Kelce TD leg · goal-to-go".
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

from redzone.models import GameState, League, Phase

FOOTBALL = (League.NFL, League.NCAAF)
HOOPS = (League.NBA, League.NCAAM, League.NCAAW)

# (market, words that name it, ESPN box-score keys summed for the live stat, short label, "close" when this near)
# Checked in order: the specific ones first ("passing yards" before "yards", "pts + reb + ast" before "points").
MARKETS: list[tuple[str, tuple[str, ...], tuple[str, ...], str, float]] = [
    ("anytime_td", ("anytime touchdown", "anytime td", "td scorer", "touchdown scorer", "to score a touchdown",
                    "first touchdown", "1st touchdown", "first td", "last touchdown"),
     ("rushingTouchdowns", "receivingTouchdowns"), "TD", 0.5),
    ("pass_tds", ("passing td", "passing touchdown", "pass td"), ("passingTouchdowns",), "pass TDs", 1),
    ("pass_yds", ("passing yard", "pass yds", "passing yds", "pass yards"), ("passingYards",), "pass yds", 30),
    ("rush_rec_yds", ("rush + rec", "rushing + receiving", "rush+rec"), ("rushingYards", "receivingYards"),
     "rush+rec yds", 15),
    ("rush_yds", ("rushing yard", "rush yds", "rushing yds", "rush yards"), ("rushingYards",), "rush yds", 15),
    ("rec_yds", ("receiving yard", "rec yds", "receiving yds", "rec yards"), ("receivingYards",), "rec yds", 15),
    ("receptions", ("receptions", "catches"), ("receptions",), "catches", 1),
    ("pra", ("pts + reb + ast", "pts+reb+ast", "points + rebounds + assists", "pra"), ("points", "rebounds", "assists"),
     "PRA", 5),
    ("threes", ("threes", "3-pointers", "three pointers", "3pt", "3-pt", "made 3"),
     ("threePointFieldGoalsMade-threePointFieldGoalsAttempted",), "3s", 1),
    ("rebounds", ("rebounds", " reb"), ("rebounds",), "reb", 2),
    ("assists", ("assists", " ast"), ("assists",), "ast", 2),
    ("sog", ("shots on goal", " sog", "shots"), ("shotsTotal",), "shots", 1),
    ("saves", ("saves",), ("saves",), "saves", 3),
    ("strikeouts", ("strikeouts", " ks", "pitcher k"), ("strikeouts",), "Ks", 1),
    ("total_bases", ("total bases",), ("totalBases",), "total bases", 1),
    ("home_run", ("home run", "to homer", " hr"), ("homeRuns",), "HR", 0.5),
    ("hits", ("hits",), ("hits",), "hits", 1),
    ("anytime_goal", ("anytime goal", "goal scorer", "goalscorer", "to score", "anytime scorer", "first goal"),
     ("goals",), "goal", 0.5),
    ("points", ("points", " pts"), ("points",), "pts", 4),
]
SCORER_MARKETS = ("anytime_td", "anytime_goal", "home_run")


@dataclass
class Leg:
    player: str          # "Travis Kelce"
    market: str          # "anytime_td"
    line: float | None   # 0.5 for a scorer leg
    side: str            # "over" | "under"
    short: str           # "TD", "pts"
    near: float          # "close to its line" within this

    @property
    def last(self) -> str:
        parts = [x for x in self.player.split() if x.lower().strip(".") not in ("jr", "sr", "ii", "iii", "iv")]
        return parts[-1] if parts else self.player

    @property
    def name(self) -> str:
        """How the lower third names the leg: "Kelce TD", "LeBron 27.5 pts", "Hurts U 1.5 pass TDs"."""
        if self.market in SCORER_MARKETS:
            return f"{self.last} {self.short}"
        side = "" if self.side == "over" else "U "
        line = f"{self.line:g} " if self.line is not None else ""
        return f"{self.last} {side}{line}{self.short}"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def parse_leg(note: str, line: float | None = None, side: str | None = None) -> Leg | None:
    """A prop leg's player and stat, from its slip text. None when it isn't a player prop Pulse understands."""
    text = " " + re.sub(r"\s+", " ", note or "").strip() + " "
    low = text.lower()
    market = next(((k, short, near) for k, words, _, short, near in MARKETS if any(w in low for w in words)), None)
    if market is None:
        return None
    key, short, near = market
    player = re.split(r"\s+(?:over|under|o|u|anytime|to|first|1st|last|\d|\+|-)\b|\s+\d", text.strip(), maxsplit=1,
                      flags=re.I)[0].strip(" .,:")
    if not player or len(player.split()) > 4 or not re.match(r"[A-Za-z]", player):
        return None
    if line is None:
        m = re.search(r"(?:over|under|o|u)\s*(\d+(?:\.\d)?)", low) or re.search(r"(\d+)\+", low)
        if m:
            line = float(m.group(1)) - (0.5 if "+" in m.group(0) else 0.0)
    if key in SCORER_MARKETS:
        line = 0.5 if line is None else line
    sd = (side or "").lower() or ("under" if re.search(r"\b(under|u)\s*\d", low) else "over")
    return Leg(player, key, line, sd, short, near)


# --- live stats from ESPN's box score ------------------------------------------------------------

def _num(v) -> float | None:
    m = re.match(r"-?\d+(?:\.\d+)?", str(v or "").strip())
    return float(m.group(0)) if m else None


def player_stats(summary: dict | None) -> dict[str, dict]:
    """Every player in an ESPN summary's box score: normalized full name -> {"team": abbr, stat key: value}.
    (Split stats like "9-18" keep the first number: 9 made.)"""
    out: dict[str, dict] = {}
    for side in ((summary or {}).get("boxscore") or {}).get("players") or []:
        abbr = ((side.get("team") or {}).get("abbreviation")) or ""
        for group in side.get("statistics") or []:
            keys = group.get("keys") or []
            for a in group.get("athletes") or []:
                name = norm((a.get("athlete") or {}).get("displayName") or "")
                if not name:
                    continue
                row = out.setdefault(name, {"team": abbr})
                for k, v in zip(keys, a.get("stats") or []):
                    n = _num(v)
                    if n is not None:
                        # The same key in two groups (NFL fumbles) keeps the first.
                        row.setdefault(k, n)
    return out


def find(stats: dict[str, dict], player: str) -> dict | None:
    """A player's box-score row by name: the full name, else a unique last-name match."""
    n = norm(player)
    if n in stats:
        return stats[n]
    last = n.split()[-1] if n else ""
    hits = [row for k, row in stats.items() if last and k.split()[-1:] == [last]]
    return hits[0] if len(hits) == 1 else None


def current(leg: Leg, row: dict | None) -> float | None:
    """The leg's live stat (None when the box score doesn't have it)."""
    if not row:
        return None
    keys = next((ks for k, _, ks, _, _ in MARKETS if k == leg.market), ())
    vals = [row.get(k) for k in keys if row.get(k) is not None]
    return float(sum(vals)) if vals else (0.0 if keys and any(k in row for k in ("minutes", "rushingAttempts",
                                                                                  "receptions", "timeOnIce")) else None)


def status(leg: Leg, cur: float | None) -> str:
    """"hit" (cashed), "dead" (can't win now), "live", or "unknown" (no live stat)."""
    if cur is None or leg.line is None:
        return "unknown"
    if leg.side == "over":
        return "hit" if cur > leg.line else "live"
    return "dead" if cur > leg.line else "live"


def need(leg: Leg, cur: float | None) -> float | None:
    """How much more the leg needs (over), or how much room it has left (under)."""
    if cur is None or leg.line is None:
        return None
    if leg.side == "over":
        return math.floor(leg.line) + 1 - cur          # over 27.5 (or 27) with 25: needs 3
    return math.ceil(leg.line) - 1 - cur               # under 27.5 with 25: 2 more is still a win


def _progress(g: GameState) -> float:
    from redzone.bets import progress
    try:
        return progress(g)
    except (KeyError, TypeError):
        return 0.5


def _clock(g: GameState) -> str:
    if g.league == League.MLB:
        return f"{'bot' if g.half == 'bottom' else 'top'} {g.period}" if g.period else ""
    if g.league == League.SOCCER and g.situation.minute:
        return f"{g.situation.minute}'"
    if g.clock_s is None:
        return ""
    s = int(g.clock_s)
    return f"{s // 60}:{s % 60:02d} left"


def _named(leg: Leg, g: GameState, n: int = 2) -> bool:
    """He's in one of the last n plays. Football text says "T.Kelce", basketball the full name, baseball
    just the last name ("Judge homered")."""
    plays = list(g.recent_plays[-n:]) or ([g.last_play] if g.last_play else [])
    last = norm(leg.last)
    first = norm(leg.player)[:1]
    pat = rf"\b{re.escape(last)}\b" if g.league == League.MLB else rf"\b{first} ?{re.escape(last)}\b"
    for p in plays:
        t = norm(p.text or "")
        if norm(leg.player) in t or (last and re.search(pat, t)) or \
                any(norm(x) == norm(leg.player) for x in getattr(p, "names", []) or []):
            return True
    return False


def stake(leg: Leg, g: GameState, row: dict | None = None, team: str = "", c=None,
          last_leg: bool = False) -> tuple[float, str] | None:
    """(points, label) while this leg's player is in the moment, None otherwise. row: his box-score row
    (player_stats/find); team: his team's abbreviation when known (else the box score's)."""
    if g.phase != Phase.LIVE:
        return None
    cur = current(leg, row)
    st = status(leg, cur)
    if st in ("hit", "dead"):
        return None
    team = (team or (row or {}).get("team") or "").upper()
    get = (lambda k, d: float(c.get(f"score.personal.{k}", d))) if c is not None else (lambda k, d: float(d))
    sit = g.situation
    prog = _progress(g)
    late = 0.4 + 0.6 * prog
    need_v = need(leg, cur)
    pts, what = 0.0, ""

    if g.league in FOOTBALL:
        has_ball = bool(team) and sit.possession == team
        if not team and _named(leg, g, 1) and sit.possession:
            has_ball = True     # he just touched it: his team has the ball
        ytg = sit.yards_to_goal
        if leg.market in ("anytime_td", "anytime_goal"):   # "Kelce To Score" reads as a goal scorer
            if has_ball and ytg is not None and (ytg <= 5 or sit.goal_to_go):
                pts, what = get("star_goal_line", 18), ("goal-to-go" if sit.goal_to_go else f"at the {ytg}")
            elif has_ball and ytg is not None and ytg <= 20:
                pts, what = get("star_red_zone", 12), "red zone"
            elif has_ball:
                pts, what = get("star_involved", 5), "his team has the ball"
        elif need_v is not None and leg.side == "over" and 0 < need_v <= leg.near and prog >= 0.5:
            pts, what = get("star_near_line", 14) * late, f"needs {need_v:g} {leg.short}"
            if not has_ball:
                pts *= 0.5
        elif leg.side == "under" and need_v is not None and need_v <= leg.near and has_ball and prog >= 0.5:
            pts, what = get("star_near_line", 14) * late * 0.6, f"{need_v:g} {leg.short} of room"
        elif has_ball:
            pts, what = get("star_involved", 5), "his team has the ball"
        if pts and _named(leg, g, 1):
            pts += get("star_involved", 5) * 0.5   # and he just touched the ball
    elif g.league in HOOPS:
        if need_v is not None and prog >= 0.6 and (
                (leg.side == "over" and 0 < need_v <= leg.near) or (leg.side == "under" and need_v <= leg.near)):
            pts = get("star_near_line", 14) * late
            what = f"needs {need_v:g} {leg.short}" if leg.side == "over" else f"{need_v:g} {leg.short} of room"
        elif cur is None and prog >= 0.75 and _named(leg, g, 3):
            pts, what = get("star_involved", 5), "he's involved late"
    elif g.league == League.NHL:
        scorer = leg.market in ("anytime_goal", "points", "sog")
        if scorer and team and sit.power_play == team:
            pts, what = get("star_red_zone", 12), "on the power play"
        elif scorer and team and sit.empty_net and sit.empty_net != team:
            pts, what = get("star_red_zone", 12) * 0.8, "empty net to shoot at"
        elif need_v is not None and leg.side == "over" and 0 < need_v <= leg.near and prog >= 0.6:
            pts, what = get("star_near_line", 14) * late, f"needs {need_v:g} {leg.short}"
        elif leg.market == "saves" and team and sit.power_play and sit.power_play != team:
            pts, what = get("star_involved", 5), "facing a power play"
    elif g.league == League.SOCCER:
        if leg.market in ("anytime_goal", "sog") and team and sit.penalty_for == team:
            pts, what = get("star_goal_line", 18), "penalty coming"
        elif leg.market == "anytime_goal" and prog >= 0.75 and team and g.score_diff is not None:
            mine = g.score_diff if team == g.home.abbr else -g.score_diff
            if mine <= 0:
                pts, what = get("star_involved", 5), "chasing a goal late"
    elif g.league == League.MLB:
        at_bat = _named(leg, g, 1)
        if leg.market in ("hits", "home_run", "total_bases") and at_bat and (g.period or 0) >= 6:
            pts, what = get("star_red_zone", 12) * late, "at the plate"
        elif leg.market == "strikeouts" and need_v is not None and 0 < need_v <= leg.near and leg.side == "over":
            pts, what = get("star_near_line", 14) * late, f"needs {need_v:g} K"
    if pts <= 0:
        return None
    if last_leg:
        pts *= get("star_last_leg", 1.3)
    who = f"Last leg: {leg.name}" if last_leg else f"Your {leg.name} leg"
    when = _clock(g) if what.startswith(("needs", "chasing")) or "room" in what else ""
    label = f"{who} · {what}" + (f", {when}" if when else "")
    return round(pts, 1), label


def best(stakes: list[tuple[float, str]], cap: float = 30.0) -> tuple[float, str] | None:
    """Several of your players in one game: their points add up (to cap); the biggest one names it."""
    stakes = [s for s in stakes if s]
    if not stakes:
        return None
    stakes.sort(key=lambda s: -s[0])
    return min(cap, sum(s[0] for s in stakes)), stakes[0][1]


def prop_sweat(leg: Leg, g: GameState, row: dict | None) -> float | None:
    """0..1 how much a prop leg is sweating, from its live stat (None: no stat, use the flat default)."""
    if g.phase != Phase.LIVE:
        return 0.0
    cur = current(leg, row)
    st = status(leg, cur)
    if st == "unknown":
        return None
    if st in ("hit", "dead"):
        return 0.0
    n = need(leg, cur) or 0.0
    near = max(leg.near, 0.5)
    closeness = max(0.0, 1.0 - max(0.0, n) / (near * 3))
    return round(min(1.0, closeness * (0.35 + 0.65 * _progress(g))), 3)
