"""How much a play matters, worked out from the game around it (smart highlights).

A play's importance (0-100) starts from its type, then:
  - the win-chance swing: how much it moved either team's chance of winning (ESPN gives the home team's
    chance after each play in football and basketball). A swing of 15 points adds 30;
  - rules for what the win chance misses, or where there is none (hockey, soccer): lead changes,
    go-ahead and tying scores late, game-winners, long touchdowns, defensive scores, late goals;
  - less for garbage time, extra points, early field goals, empty-net goals and ordinary baskets.
It also gives a short reason ("go-ahead TD, 0:40 left") for the phone and the TV banner.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from redzone.models import GameState, League, Play
from redzone.scoring import garbage, plays

REPLAY_BASE = {"td": 75, "goal": 75, "safety": 70, "turnover": 65, "hr": 60, "fg": 35}
OTHER = 40.0
BASKET = 20.0
HOOPS = (League.NBA, League.NCAAM, League.NCAAW)
FOOTBALL = (League.NFL, League.NCAAF)
SWING_PER_POINT = 200.0   # 0.15 of win chance -> +30
SWING_MAX = 45.0
REGULATION = {League.NFL: 4, League.NCAAF: 4, League.NBA: 4, League.NCAAM: 2, League.NCAAW: 4, League.NHL: 3}


def _overtime(g: GameState) -> bool:
    if g.league == League.MLB:
        return (g.period or 0) > 9
    if g.league == League.SOCCER:
        return (g.situation.minute or 0) > 90 and (g.period or 0) > 2
    reg = REGULATION.get(g.league)
    return bool(reg and (g.period or 0) > reg) or (g.period_type or "") in ("OT", "SO")


def is_late(g: GameState) -> bool:
    """The last part of a game, where a score changes everything. Overtime is always late."""
    if _overtime(g):
        return True
    per, clock = g.period or 0, g.clock_s
    if g.league in FOOTBALL:
        return per >= 4 and clock is not None and clock <= 300
    if g.league in HOOPS:
        last = 2 if g.league == League.NCAAM else 4
        return per >= last and clock is not None and clock <= 180
    if g.league == League.NHL:
        return per >= 3 and clock is not None and clock <= 300
    if g.league == League.SOCCER:
        return (g.situation.minute or 0) >= 80
    if g.league == League.MLB:
        return per >= 8
    return False


def _clock(g: GameState) -> str:
    if g.league == League.SOCCER and g.situation.minute:
        return f"{g.situation.minute}'"
    if g.league == League.MLB:
        return f"inning {g.period}" if g.period else ""
    if g.clock_s is None:
        return ""
    s = int(g.clock_s)
    return f"{s // 60}:{s % 60:02d} left"


def _short(kind: str, league: League) -> str:
    return {"td": "TD", "goal": "goal", "hr": "homer", "fg": "field goal", "safety": "safety",
            "turnover": "takeaway"}.get(kind, "basket" if league in HOOPS else "score")


@dataclass
class Verdict:
    """The judge's full answer: importance and why, plus the highlight grade and replay length."""
    importance: float
    why: str
    grade: str = ""        # A / B / C (scoring/plays.py), "" = not a highlight
    replay_s: float = 0.0  # how long its replay should run (0 = the decider's default)
    key: str = ""          # which highlight rule ("pick_six")


def judge(g: GameState, play: Play, prev_diff: int | None, prev_wp: float | None, cfg=None) -> tuple[float, str]:
    """How much this play matters (0-100) and why, in a few words. g is the game right after the play."""
    v = assess(g, play, prev_diff, prev_wp, cfg)
    return v.importance, v.why


def assess(g: GameState, play: Play, prev_diff: int | None, prev_wp: float | None, cfg=None) -> Verdict:
    """judge(), with the highlight's grade and replay length (scoring/plays.py)."""
    text = (play.text or "").lower()
    kind = play.kind or ""
    hoops = g.league in HOOPS
    scored = play.scoring or kind in ("td", "goal", "hr", "fg", "safety")
    if hoops:
        v = BASKET if scored else (30.0 if kind == "turnover" else 10.0)
    else:
        v = float(REPLAY_BASE.get(kind, OTHER if scored or kind == "turnover" else 25.0))
    why = ""
    late = is_late(g)

    # extra points are routine (ESPN's touchdown text names the extra point after it: that's still a TD)
    td = kind == "td" or "touchdown" in text
    if g.league in FOOTBALL and not td and ("extra point" in text or "two-point" in text or "two point" in text
                                            or "extra_point" in kind):
        return Verdict(15.0, "extra point")
    hl = plays.classify(g, play, prev_diff, cfg)

    # win-chance swing
    if play.wp is not None and prev_wp is not None:
        swing = abs(play.wp - prev_wp)
        v += min(SWING_MAX, swing * SWING_PER_POINT)
        if swing >= 0.15:
            why = f"swung the game {round(swing * 100)} pts"

    # the score before and after
    diff = g.score_diff
    if scored and diff is not None and prev_diff is not None and diff != prev_diff:
        lead_change = prev_diff != 0 and diff != 0 and (prev_diff > 0) != (diff > 0)
        go_ahead = diff != 0 and (prev_diff == 0 or lead_change)
        tying = diff == 0
        if lead_change:
            v += 25
        if late and (go_ahead or tying):
            v += 15 if not hoops else 45
            if g.league in (League.SOCCER, League.NHL):
                v += 20
            why = f"{'go-ahead' if go_ahead else 'tying'} {_short(kind, g.league)}, {_clock(g)}".strip(", ")
        elif lead_change and not why:
            why = f"lead change: {_short(kind, g.league)}"
        # game-winner: a deciding score at the very end, a walk-off, any overtime goal
        final_secs = g.clock_s is not None and g.clock_s <= 10 and (g.period or 0) >= REGULATION.get(g.league, 99)
        walk_off = g.league == League.MLB and (g.period or 0) >= 9 and (g.half or "") == "bottom" and diff > 0 >= prev_diff
        ot_goal = g.league in (League.NHL, League.SOCCER) and _overtime(g) and diff != 0
        if (go_ahead and final_secs) or walk_off or ot_goal:
            v += 30
            why = "walk-off" if walk_off else "game-winner"

    # spectacle the win chance misses
    if kind == "td" and (play.yards or 0) >= 40:
        v += 15
        why = why or f"{play.yards}-yd TD"
    elif (play.yards or 0) >= 50:
        v += 10
        why = why or f"{play.yards}-yd gain"
    if kind == "td" and any(k in text for k in ("intercept", "fumble", "punt", "kickoff", "blocked")):
        v += 15
        why = why or ("pick-six" if "intercept" in text else "return TD" if ("punt" in text or "kickoff" in text) else "defensive TD")
    if "blocked" in text and kind != "td":
        v += 10
        why = why or "blocked kick"
    if ("4th" in text or "fourth" in text) and ("turnover on downs" in text or kind == "turnover_on_downs"):
        v += 10
        why = why or "fourth-down stop"
    if "red card" in text or kind == "red_card":
        v += 10
        why = why or "red card"

    # the highlight's grade sets a floor (a 4th-down stop, a clutch three, a pick-six), never in garbage time:
    # once a game is decided only what the play itself shows counts
    # (golf: its plays reach the feed after they've aired, so they're graded for the banner, never chased)
    junk = garbage.is_garbage(g)
    if hl is not None and not junk and g.league != League.GOLF:
        v = max(v, plays.floor(hl, cfg))
    # the highlight's own name beats a generic one ("pick-six" over "48-yd TD"); the score's story
    # ("go-ahead TD, 0:40 left", "walk-off", "game-winner", "lead change") beats both
    generic = not why or why.startswith("swung") or bool(re.match(r"\d+-yd (TD|gain)$", why)) or why in (
        "pick-six", "return TD", "defensive TD", "blocked kick", "fourth-down stop", "red card")
    if hl is not None and generic:
        why = hl.label

    # less: garbage time, empty nets
    if "empty net" in text or "empty-net" in text:
        v -= 25
        why = why or "empty-net goal"
    if junk:
        v -= 30
    if kind == "fg" and not late and not (hl and hl.key == "long_fg"):
        v = min(v, 30.0)   # an early field goal stays routine whatever else it did (a 50-yarder is a B)
    if not why and scored:
        why = f"{_short(kind, g.league)}{', ' + _clock(g) if late else ''}"
    return Verdict(max(0.0, min(100.0, v)), why[:40], hl.grade if hl else "", plays.replay_s(hl, cfg),
                   hl.key if hl else "")


CLOSE = {League.NFL: 8, League.NCAAF: 8, League.NBA: 7, League.NCAAM: 7, League.NCAAW: 7,
         League.NHL: 1, League.MLB: 2, League.SOCCER: 1}


def close_late(g: GameState) -> str:
    """For the phone's flame: "wire" when it's down to the wire (crunch time: the moment Pulse won't
    leave), "close" when it's late and within one score, "" otherwise. A game worth putting on."""
    from redzone.scoring.engine import crunch_time
    if g.phase.value != "live":
        return ""
    if crunch_time(g):
        return "wire"
    d, close = g.score_diff, CLOSE.get(g.league)
    if d is None or close is None or not is_late(g):
        return ""
    return "close" if abs(d) <= close else ""
