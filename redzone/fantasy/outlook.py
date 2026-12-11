"""Your fantasy matchup, live: projected final score for both sides and your chance to win.

  projected final = points so far + each starter's projection x the share of their game still to play
  give or take    = about 70% of what's still to come, per player (fantasy scores swing a lot)
  win chance      = normal chance that your projected final beats theirs

Projections come from Sleeper (or ESPN for ESPN leagues). Without one, a typical number for the position
is used, so the chance still moves with the score and the clock.
"""
from __future__ import annotations

import math

from redzone import bets as betlib
from redzone.fantasy import Matchup, Starter, in_game
from redzone.models import GameState, Phase

TYPICAL = {"QB": 18.0, "RB": 11.0, "WR": 11.0, "TE": 8.0, "K": 8.0, "D/ST": 7.0, "DEF": 7.0, "FLEX": 10.0}
SWING = 0.7     # one player's remaining points, give or take


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def left_in(st: Starter, games: list[GameState]) -> tuple[float, GameState | None]:
    """Share of this player's game still to play (1 = not started, 0 = done or no game this week)."""
    g = next((x for x in games if in_game(st, x)), None)
    if g is None:
        return 0.0, None
    if g.phase == Phase.POST:
        return 0.0, g
    if g.phase != Phase.LIVE:
        return 1.0, g
    try:
        return max(0.0, 1.0 - betlib.progress(g)), g
    except (KeyError, TypeError):
        return 0.5, g


def outlook(m: Matchup | None, games: list[GameState]) -> dict | None:
    """The phone's matchup card: points, projected finals, win chance and the players who'll swing it."""
    if m is None or m.error or not m.starters or not any(not s.mine for s in m.starters):
        return None
    side = {True: {"live": 0.0, "rest": 0.0, "var": 0.0, "left": 0}, False: {"live": 0.0, "rest": 0.0, "var": 0.0, "left": 0}}
    swing = []
    have_proj = any(s.proj is not None for s in m.starters)
    for st in m.starters:
        if st.sport != "nfl":
            continue
        frac, g = left_in(st, games)
        proj = st.proj if st.proj is not None else TYPICAL.get(st.pos, 9.0)
        pts = st.points or 0.0
        # What's still to come: the projection's unplayed share (a player already past it still has upside).
        rest = proj * frac
        s = side[st.mine]
        s["live"] += pts
        s["rest"] += rest
        s["var"] += (SWING * rest) ** 2
        if frac > 0:
            s["left"] += 1
        if rest >= 1.0:
            swing.append({"name": st.name, "pos": st.pos, "team": st.team, "mine": st.mine, "left": round(rest, 1),
                          "points": st.points, "proj": st.proj, "game_id": g.game_id if g else None,
                          "live": bool(g and g.phase == Phase.LIVE)})
    me, opp = side[True], side[False]
    # The provider's own totals are surer than adding up players (bench, scoring quirks).
    my_live = m.my_points if m.my_points is not None else me["live"]
    opp_live = m.opp_points if m.opp_points is not None else opp["live"]
    my_final = my_live + me["rest"]
    opp_final = opp_live + opp["rest"]
    sd = math.sqrt(me["var"] + opp["var"])
    diff = my_final - opp_final
    win = _phi(diff / sd) if sd > 0.05 else (1.0 if diff > 0 else 0.0 if diff < 0 else 0.5)
    swing.sort(key=lambda x: (-x["live"], -x["left"]))
    mine_left = [x for x in swing if x["mine"]]
    if not me["left"] and not opp["left"]:
        need = "Final" if sd == 0 else ""
    elif diff < 0 and mine_left:
        need = f"You need {abs(diff):.1f} more than projected — {mine_left[0]['name']} has {mine_left[0]['left']:.1f} to come"
    elif diff < 0:
        need = f"Behind by {abs(diff):.1f} projected, nobody left to play"
    else:
        need = f"Projected to win by {diff:.1f}"
    return {"me": m.me, "opponent": m.opponent, "league": m.league, "key": m.key,
            "my_points": round(my_live, 1), "opp_points": round(opp_live, 1),
            "my_proj": round(my_final, 1), "opp_proj": round(opp_final, 1),
            "win": round(win, 3), "my_left": me["left"], "opp_left": opp["left"], "need": need,
            "swing": swing[:6], "projections": have_proj}


def swing_boosts(look: dict | None, per: float = 6.0) -> dict[str, tuple[float, str]]:
    """Boost the live games that decide a close matchup: most for the closest matchups and the players with
    the most still to come. Nothing once it's a blowout either way."""
    if not look:
        return {}
    close = 1.0 - abs(look["win"] - 0.5) * 2.0       # 1 at a coin flip, 0 when it's decided
    if close < 0.2:
        return {}
    out: dict[str, tuple[float, str]] = {}
    total = sum(x["left"] for x in look["swing"] if x["live"]) or 1.0
    for x in look["swing"]:
        if not x["live"] or not x["game_id"]:
            continue
        pts = per * close * min(1.0, 0.4 + x["left"] / total)
        who = f"{'your' if x['mine'] else 'their'} {x['pos']} {x['name'].split()[-1]}"
        lab = f"fantasy matchup {round(look['win'] * 100)}% — {who} decides it"
        cur = out.get(x["game_id"])
        if cur is None or pts > cur[0]:
            out[x["game_id"]] = (round(pts, 2), lab)
    return out
