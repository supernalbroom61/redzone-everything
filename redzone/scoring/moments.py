"""When to be on a game live, sport by sport: the stretches a RedZone producer never misses.

Each moment has a short name for the TV's lower third and the phone ("goal-to-go", "crunch time",
"6-on-5", "RISP, 2 outs", "stoppage time") and, for the ones the league models in engine.py don't
already weigh, a few extra moment points (score.moments in the config). Most of the weight of a red-zone
drive or crunch time is in the league models; this module names the moment and adds what they miss:

  basketball  the last 24 seconds of a quarter (a heave at the buzzer)
  hockey      a penalty shot (score.nhl.penalty_shot)
  baseball    runners in scoring position with two out late, a save situation, the tying run at the plate
  soccer      a VAR check

moments() lists every moment the game is in, most important first; why_here() turns the top one and
your stakes into the line the TV and the phone show: "Your Kelce TD leg · goal-to-go". The reference
table is docs/HIGHLIGHTS_AND_MOMENTS.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from redzone.models import GameState, League, Phase, Stoppage

FOOTBALL = (League.NFL, League.NCAAF)
HOOPS = (League.NBA, League.NCAAM, League.NCAAW)
DEFAULT_POINTS = {"end_of_quarter": 6, "risp_two_outs": 6, "save_situation": 5, "tying_run": 5, "var_review": 15}


@dataclass(frozen=True)
class Moment:
    key: str
    label: str
    points: float = 0.0   # extra moment points on top of the league model (0 = named only)
    lock: bool = False    # a moment not to cut out of


def _ord(n: int | None) -> str:
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n or 0, f"{n}th")


def _pts(c, key: str) -> float:
    conf = (c.get("score.moments") or {}) if c is not None else {}
    return float(conf.get(key, DEFAULT_POINTS.get(key, 0)))


def _football(g: GameState, c) -> list[Moment]:
    out: list[Moment] = []
    q, clk, d, sit = g.period or 0, g.clock_s, g.score_diff, g.situation
    off = None
    if d is not None and sit.possession:
        off = d if sit.possession == g.home.abbr else -d
    if q >= 5:
        out.append(Moment("overtime", "overtime", lock=True))
    if sit.goal_to_go and sit.possession:
        out.append(Moment("goal_to_go", f"{_ord(sit.down)} & goal" if sit.down in (3, 4) else "goal-to-go"))
    if sit.down == 4 and sit.possession and sit.distance is not None and (
            (sit.yards_to_goal is not None and sit.yards_to_goal < 50 and sit.distance <= 3)
            or (q >= 4 and off is not None and off < 0)):
        out.append(Moment("fourth_down", f"4th & {sit.distance}"))
    if clk is not None and clk <= 120 and sit.possession and (
            q == 2 or (q == 4 and off is not None and -8 <= off <= 0)):
        out.append(Moment("two_minute_drill", "two-minute drill" if q == 4 else "two-minute drill before the half"))
    if sit.possession and sit.yards_to_goal is not None and sit.yards_to_goal <= 20 and not sit.goal_to_go:
        out.append(Moment("red_zone", "red zone"))
    if q == 4 and clk is not None and clk <= 300 and d is not None and abs(d) <= 8:
        out.append(Moment("one_score_late", "tied, late" if d == 0 else "one-score game, late"))
    wp = g.home_win_prob
    if q >= 4 and wp is not None and 0.35 <= wp <= 0.65:
        out.append(Moment("coin_flip", "coin-flip game"))
    return out


def _hoops(g: GameState, c) -> list[Moment]:
    from redzone.scoring.engine import hoops_view, upset_alert
    v = hoops_view(g)
    q, clk, d = v.period or 0, v.clock_s, v.score_diff
    out: list[Moment] = []
    if q >= 5:
        out.append(Moment("overtime", "overtime", lock=True))
    final = q >= 4
    if final and clk is not None and d is not None:
        if clk <= 24 and abs(d) <= 3:
            out.append(Moment("last_shot", "last-shot possession", lock=True))
        elif clk <= 60 and abs(d) <= 3:
            out.append(Moment("one_possession", "one-possession game, final minute", lock=True))
        if clk <= 300 and abs(d) <= 5:
            out.append(Moment("crunch_time", "crunch time"))
    if not final and clk is not None and clk <= 24 and g.stoppage in (Stoppage.NONE, Stoppage.UNKNOWN):
        half = (g.league == League.NCAAM and (g.period or 0) == 1) or (g.league != League.NCAAM and q == 2)
        out.append(Moment("end_of_quarter", "end of the half" if half else "end of the quarter",
                          _pts(c, "end_of_quarter")))
    if g.league in (League.NCAAM, League.NCAAW) and upset_alert(g):
        out.append(Moment("upset_watch", "upset watch"))
    return out


def _penalty_shot(g: GameState) -> bool:
    lp = g.last_play
    if lp is None:
        return False
    return "penalty shot" in (lp.text or "").lower() or "penalty_shot" in (lp.kind or "")


def _hockey(g: GameState, c) -> list[Moment]:
    p, clk, d, sit = g.period or 0, g.clock_s, g.score_diff, g.situation
    out: list[Moment] = []
    if _penalty_shot(g):
        pts = float(c.get("score.nhl.penalty_shot", 40)) if c is not None else 40.0
        out.append(Moment("penalty_shot", "penalty shot", pts, lock=True))
    if g.period_type == "SO":
        out.append(Moment("shootout", "shootout", lock=True))
    elif p >= 4:
        out.append(Moment("overtime", "overtime", lock=True))
    if sit.empty_net:
        out.append(Moment("empty_net", f"6-on-5, {sit.empty_net} goalie pulled"))
    if sit.power_play:
        if sit.strength in ("5v3", "3v5"):
            out.append(Moment("five_on_three", f"{sit.power_play} 5-on-3"))
        elif p >= 3 and d is not None and abs(d) <= 1:
            out.append(Moment("power_play_late", f"{sit.power_play} power play, one-goal game"))
        else:
            out.append(Moment("power_play", f"{sit.power_play} power play"))
    if p == 3 and clk is not None and clk <= 300 and d is not None and abs(d) <= 1:
        out.append(Moment("one_goal_late", "tied, late" if d == 0 else "one-goal game, late"))
    return out


def _baseball(g: GameState, c) -> list[Moment]:
    inning, sit = g.period or 1, g.situation
    runners = sit.runners or (False, False, False)
    outs = sit.outs if sit.outs is not None else 0
    out: list[Moment] = []
    if outs >= 3:
        return out   # between half-innings: nothing live to be on
    d = g.score_diff or 0
    bat = d if g.half == "bottom" else -d       # the batting team's margin
    on = sum(runners)
    if inning >= 10:
        out.append(Moment("extra_innings", "extra innings"))
    if g.half == "bottom" and inning >= 9 and bat <= 0 and -bat <= on + 1:
        out.append(Moment("walk_off_spot", "walk-off spot", lock=True))
    if sit.no_hitter_for and inning >= 7:
        out.append(Moment("no_hitter", f"{sit.no_hitter_for} no-hitter watch"))
    if inning >= 8 and bat < 0 and on + 1 >= -bat:
        out.append(Moment("tying_run", "tying run at the plate" if on + 1 == -bat else "tying run on base",
                          _pts(c, "tying_run")))
    if inning >= 7 and all(runners) and abs(bat) <= 3:
        out.append(Moment("bases_loaded", "bases loaded, late"))
    if inning >= 7 and outs == 2 and (runners[1] or runners[2]) and abs(bat) <= 2:
        out.append(Moment("risp_two_outs", "RISP, 2 outs", _pts(c, "risp_two_outs")))
    if inning >= 9 and -3 <= bat <= -1:
        out.append(Moment("save_situation", "save situation", _pts(c, "save_situation")))
    return out


def _var(g: GameState) -> bool:
    if g.stoppage == Stoppage.REVIEW or g.situation.var_check is not None:
        return True
    lp = g.last_play
    return lp is not None and (lp.kind in ("var", "var_review") or bool(re.search(r"\bvar\b", (lp.text or "").lower())))


def _soccer(g: GameState, c) -> list[Moment]:
    p, sit, d = g.period or 0, g.situation, g.score_diff
    minute = sit.minute or 0
    out: list[Moment] = []
    if g.period_type == "SO":
        out.append(Moment("shootout", "penalty shootout", lock=True))
    elif p >= 3:
        out.append(Moment("extra_time", "extra time"))
    if sit.penalty_for:
        out.append(Moment("penalty", f"{sit.penalty_for} penalty", lock=True))
    if _var(g):
        about = g.situation.var_check
        out.append(Moment("var_review", f"VAR check: {about}" if about else "VAR check", _pts(c, "var_review"),
                          lock=True))
    if p == 2 and (minute >= 90 or (g.clock_s is not None and g.clock_s <= 0)):
        out.append(Moment("stoppage_time", "stoppage time"))
    if minute >= 80 and d is not None and abs(d) <= 1 and g.period_type != "SO":
        out.append(Moment("one_goal_late", "level, late" if d == 0 else "one goal in it, late"))
    if sit.men_down:
        out.append(Moment("man_down", f"{sit.men_down} down to 10"))
    return out


def _golf(g: GameState, c) -> list[Moment]:
    out: list[Moment] = []
    if g.period_type == "playoff":
        return [Moment("playoff", "playoff", lock=True)]
    board = [p for p in g.leaderboard if p.get("to_par") is not None and not p.get("cut")][:3]
    if (g.period or 0) >= 4 and board:
        thru = max(p.get("thru") or 0 for p in board)
        if thru >= 15:
            out.append(Moment("closing_holes", "leaders on the closing holes"))
        elif thru >= 10:
            out.append(Moment("back_nine", "Sunday back nine"))
    return out


_BY = {League.NFL: _football, League.NCAAF: _football, League.NBA: _hoops, League.NCAAM: _hoops,
       League.NCAAW: _hoops, League.NHL: _hockey, League.MLB: _baseball, League.SOCCER: _soccer, League.GOLF: _golf}


def moments(g: GameState, c=None) -> list[Moment]:
    """Every key moment the game is in right now, most important first ([] when it's in none)."""
    if g.phase != Phase.LIVE:
        return []
    fn = _BY.get(g.league)
    return fn(g, c) if fn else []


def top(g: GameState, c=None) -> Moment | None:
    ms = moments(g, c)
    return ms[0] if ms else None


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def why_here(moment: str = "", star: str = "", bet: str = "", fantasy: str = "", team: str = "",
             reason: str = "", limit: int = 60) -> str:
    """The "why we're here" line for the TV's lower third and the phone, most personal first:
        your bet player's leg   "Your Kelce TD leg · goal-to-go"
        your bet                "Your bet KC -3.5 · needs 2 · two-minute drill"
        your fantasy player     "Your WR Chase in the red zone"
        your team               "KC · crunch time"
        the moment              "Crunch time · LAL up 2 (101-99)"
    Each piece is optional; the moment is left off when the stake already says it."""
    lead = ""
    if star:
        lead = star
    elif bet:
        lead = re.sub(r"^your bet:\s*", "your bet ", bet)
        lead = re.sub(r"^last leg of your parlay:\s*", "last leg of your parlay: ", lead)
    elif fantasy:
        lead = fantasy
    elif team:
        lead = team
    if lead:
        text = lead if not moment or moment.lower() in lead.lower() else f"{lead} · {moment}"
    else:
        head = (reason or "").split(" · ")[0].split(" — ")[-1]
        text = f"{moment} · {head}" if moment and head and moment.lower() not in head.lower() else (moment or head)
    text = _cap(text.strip(" ·"))
    return text if len(text) <= limit else text[:limit - 1].rstrip(" ·") + "…"
