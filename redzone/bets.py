"""How much is a bet sweating right now? 0 = decided or calm, 1 = on the knife's edge.

    margin m  = how far the bet is from flipping, in points
    unit u    = one typical score (NFL 7, NBA 4, NHL 1, MLB 1.5)
    sweat     = exp(-|m| / u) x lateness, and ~0 once it's out of reach

Kinds: moneyline, spread, total (over/under), prop (no live stat: flat medium sweat).
"""
from __future__ import annotations

import math

from redzone.models import GameState, League, Phase

UNIT = {League.NFL: 7.0, League.NCAAF: 7.0, League.NBA: 4.0, League.NHL: 1.0, League.MLB: 1.5, League.NCAAM: 4.0, League.NCAAW: 4.0, League.SOCCER: 0.8}
REGULATION = {League.NFL: 4, League.NCAAF: 4, League.NBA: 4, League.NHL: 3, League.MLB: 9, League.NCAAM: 2, League.NCAAW: 4, League.SOCCER: 2}
PERIOD_S = {League.NFL: 900, League.NCAAF: 900, League.NBA: 720, League.NHL: 1200, League.NCAAM: 1200, League.NCAAW: 600, League.SOCCER: 2700}


def progress(g: GameState) -> float:
    """0 at kickoff, 1 at the end of regulation."""
    regs = REGULATION[g.league]
    p = g.period or 1
    if g.league == League.MLB:
        return min(1.0, (p - 1 + (0.5 if g.half == "bottom" else 0)) / regs)
    length = PERIOD_S[g.league]
    left = g.clock_s if g.clock_s is not None else length / 2
    return min(1.0, ((min(p, regs) - 1) * length + (length - left)) / (regs * length))


def margin(g: GameState, bet: dict) -> float | None:
    """Points by which the bet is currently winning (+) or losing (-)."""
    hs, as_ = g.home.score, g.away.score
    if hs is None or as_ is None:
        return None
    kind = bet.get("kind")
    team = (bet.get("team") or "").upper()
    line = float(bet.get("line") or 0.0)
    if kind in ("moneyline", "spread"):
        if team == g.home.abbr:
            diff = hs - as_
        elif team == g.away.abbr:
            diff = as_ - hs
        else:
            return None
        return diff + (line if kind == "spread" else 0.0)
    if kind == "total":
        over = (bet.get("side") or "over").lower() == "over"
        return (hs + as_ - line) * (1 if over else -1)
    return None


def sweat(g: GameState, bet: dict) -> float:
    if g.phase != Phase.LIVE:
        return 0.0
    if bet.get("kind") == "prop":
        return 0.5
    m = margin(g, bet)
    if m is None:
        return 0.0
    u = UNIT[g.league]
    prog = progress(g)
    # Late in the game a 3-score gap is effectively decided.
    reachable = u * max(1.0, 6.0 * (1.0 - prog))
    if abs(m) > reachable:
        return 0.0
    if bet.get("kind") == "total" and m > 0:
        return 0.0  # an over that's already cashed can't lose
    return math.exp(-abs(m) / u) * (0.35 + 0.65 * prog)


def label(g: GameState, bet: dict) -> str:
    kind = bet.get("kind")
    team = bet.get("team") or ""
    line = bet.get("line")
    m = margin(g, bet)
    status = "" if m is None else (" · covering" if m > 0 else " · push" if m == 0 else f" · needs {abs(m):g}")
    if kind == "spread":
        return f"your bet: {team} {float(line):+g}{status}"
    if kind == "moneyline":
        return f"your bet: {team} ML{status}"
    if kind == "total":
        return f"your bet: {(bet.get('side') or 'over').title()} {line:g}{status}"
    return f"your bet: {bet.get('note') or 'prop'}"


# --- where each bet stands, and its chance to cash --------------------------------------
#
# A plain-numbers model, no odds feed needed: the final margin (or total) is the current one plus what's
# expected in the time left, give or take a normal spread that shrinks as the clock runs out.
#   expected rest = pre-game line x time left   (the spread for margins, the O/U for totals)
#   spread        = full-game spread of outcomes x sqrt(time left)
# ESPN's own live win probability is used for moneylines when the feed has it.

MARGIN_SD = {League.NFL: 13.5, League.NCAAF: 16.0, League.NBA: 12.0, League.NCAAM: 11.0, League.NCAAW: 12.0,
             League.NHL: 2.2, League.MLB: 4.3, League.SOCCER: 1.7}
TOTAL_SD = {League.NFL: 13.5, League.NCAAF: 16.0, League.NBA: 18.0, League.NCAAM: 15.0, League.NCAAW: 14.0,
            League.NHL: 2.3, League.MLB: 4.4, League.SOCCER: 1.6}
AVG_TOTAL = {League.NFL: 45.0, League.NCAAF: 55.0, League.NBA: 228.0, League.NCAAM: 142.0, League.NCAAW: 135.0,
             League.NHL: 6.2, League.MLB: 8.8, League.SOCCER: 2.7}


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def pregame_total(g: GameState) -> float | None:
    import re
    m = re.search(r"O/U\s+(\d+(?:\.\d+)?)", g.odds_text or "")
    return float(m.group(1)) if m else None


def _left(g: GameState) -> float:
    """Share of the game still to play: 1 before it starts, 0 at the end."""
    if g.phase == Phase.PRE or g.phase == Phase.UNKNOWN:
        return 1.0
    if g.phase == Phase.POST:
        return 0.0
    try:
        return max(0.02, 1.0 - progress(g))   # overtime: still a little left
    except (KeyError, TypeError):
        return 0.5


def chance(g: GameState, bet: dict) -> float | None:
    """0..1: how likely this bet cashes from here. None = can't say (props, unknown sport)."""
    kind = bet.get("kind")
    if kind not in ("spread", "moneyline", "total") or g.league not in MARGIN_SD:
        return None
    if g.phase == Phase.POST:
        r = result(g, bet)
        return 1.0 if r == "won" else 0.0 if r == "lost" else None
    hs, as_ = g.home.score or 0, g.away.score or 0
    left = _left(g)
    line = float(bet.get("line") or 0.0)
    if kind == "total":
        now = hs + as_
        pre = pregame_total(g)
        p = progress(g) if g.phase == Phase.LIVE else 0.0
        if pre is None:
            pre = now / p if p >= 0.25 else AVG_TOTAL[g.league]
        mu = now + pre * left - line
        sd = TOTAL_SD[g.league] * math.sqrt(left)
        over = _phi(mu / sd) if sd > 0 else (1.0 if mu > 0 else 0.0)
        return over if (bet.get("side") or "over").lower() == "over" else 1.0 - over
    team = (bet.get("team") or "").upper()
    if team not in (g.home.abbr, g.away.abbr):
        return None
    home = team == g.home.abbr
    if kind == "moneyline" and g.phase == Phase.LIVE and g.home_win_prob is not None:
        return g.home_win_prob if home else 1.0 - g.home_win_prob
    exp_home = -(g.spread or 0.0)            # spread is the home line: -3.5 = home by 3.5
    mu_home = (hs - as_) + exp_home * left
    mu = (mu_home if home else -mu_home) + (line if kind == "spread" else 0.0)
    sd = MARGIN_SD[g.league] * math.sqrt(left)
    return _phi(mu / sd) if sd > 0 else (1.0 if mu > 0 else 0.0)


def result(g: GameState | None, bet: dict) -> str:
    """won / lost / push once the game is over; winning / losing / even while live; pending before.
    A result you set yourself (props) wins."""
    if bet.get("result") in ("won", "lost", "push"):
        return bet["result"]
    if g is None:
        return "pending"
    m = margin(g, bet)
    if g.phase == Phase.POST:
        if m is None:
            return "final"            # a prop: tap Hit or Miss
        return "won" if m > 0 else "lost" if m < 0 else "push"
    if g.phase != Phase.LIVE or m is None:
        return "pending"
    return "winning" if m > 0 else "losing" if m < 0 else "even"


def american(p: float | None) -> str:
    """Fair price for a chance: 0.6 -> -150, 0.25 -> +300."""
    if p is None:
        return ""
    p = min(0.99, max(0.01, p))
    return f"-{round(100 * p / (1 - p))}" if p >= 0.5 else f"+{round(100 * (1 - p) / p)}"


def slip_view(legs: list[dict]) -> dict:
    """One parlay: how many legs hit, which are still going, the chance it all cashes."""
    st = [l["status"] for l in legs]
    lost = st.count("lost")
    hit = st.count("won")
    push = st.count("push")
    going = [l for l in legs if l["status"] not in ("won", "lost", "push")]
    if lost:
        p, state = 0.0, "lost"
    elif not going:
        p, state = 1.0, "won"
    else:
        ps = [l["chance"] for l in going]
        p = math.prod(ps) if all(x is not None for x in ps) else None
        state = "last leg" if len(going) == 1 and hit else "live" if any(l["live"] for l in going) else "pending"
    first = legs[0]
    return {"slip": first.get("slip"), "legs": [l["id"] for l in legs], "n": len(legs), "hit": hit, "lost": lost,
            "push": push, "left": len(going), "state": state, "chance": None if p is None else round(p, 3),
            "fair": american(p) if p not in (None, 0.0, 1.0) else "", "stake": first.get("stake"),
            "to_win": first.get("to_win"), "odds": first.get("slip_odds")}


# ---------- which plays in a game you bet on are worth the TV (bets.follow) ----------
HOOPS = (League.NBA, League.NCAAM, League.NCAAW)
BIG_KINDS = ("td", "turnover", "goal", "hr", "red_card")


def _big(p, league) -> bool:
    return (p.kind in BIG_KINDS or (p.scoring and league not in HOOPS)
            or (p.yards is not None and p.yards >= 20))


def _prop_name(note: str) -> str:
    """'A.J. Brown Anytime Touchdown Scorer' -> 'brown' (the player's last name, to find in play text)."""
    import re
    words = re.split(r"\s+(?:over|under|anytime|to|\d)", note or "", maxsplit=1, flags=re.I)[0].split()
    return words[-1].lower().strip(".,") if words else ""


def bet_play_labels(g: GameState, bets: list[dict], mode: str, last_score: tuple | None,
                    hot: bool = True) -> dict[str, str]:
    """play id -> "your bet: ..." for the plays in this game worth switching for.

    mode "helps": only plays that move your bet the right way (your side scores or takes the ball away;
                  any score for an over, a takeaway for an under; your prop player's plays).
    mode "big":   every big play in the game (scores, turnovers, 20+ yard gains).
    mode "off":   none (the bet still ranks the game higher; it just doesn't chase single plays).
    last_score:   (away, home) at the previous poll, to tell who scored. hot: the bet is close and late,
                  which basketball needs (every basket scores there). Pure: plays are never changed."""
    if mode not in ("helps", "big") or not bets:
        return {}
    if g.league in HOOPS and not hot:
        return {}
    plays = list(g.recent_plays)
    if g.last_play and all(p.id != g.last_play.id for p in plays):
        plays.append(g.last_play)
    scorer = None
    if last_score and None not in last_score and g.away.score is not None and g.home.score is not None:
        up_a, up_h = g.away.score > last_score[0], g.home.score > last_score[1]
        scorer = g.away.abbr if up_a and not up_h else g.home.abbr if up_h and not up_a else None
    poss = g.situation.possession if g.situation else None
    out: dict[str, str] = {}
    for p in plays:
        if not p.id or p.id in out:
            continue
        what = "TD" if p.kind == "td" else "takeaway" if p.kind == "turnover" else "score" if p.scoring else \
            f"{p.yards}-yd play" if p.yards else "big play"
        if mode == "big":
            if _big(p, g.league) or (g.league in HOOPS and p.scoring):
                out[p.id] = f"your bet: {what} in {g.matchup}"
            continue
        for b in bets:
            kind, team = b.get("kind"), (b.get("team") or "").upper()
            take = p.kind == "turnover" or "intercepted" in (p.text or "").lower()
            if kind in ("spread", "moneyline") and team:
                who = p.team.upper() if p.team else (scorer if p.scoring else poss if take else None)
                if who == team and (p.scoring or take):
                    out[p.id] = f"your bet: {team} {what}"
                    break
            elif kind == "total":
                over = (b.get("side") or "over").lower() == "over"
                if (over and p.scoring) or (not over and take):
                    out[p.id] = f"your bet: {'Over' if over else 'Under'} · {what}"
                    break
            elif kind == "prop":
                name = _prop_name(b.get("note") or b.get("team") or "")
                if name and name in (p.text or "").lower() and (p.scoring or (p.yards or 0) >= 10):
                    from redzone.scoring.players import parse_leg
                    leg = parse_leg(b.get("note") or "")
                    out[p.id] = f"your {leg.name} leg: {what}" if leg else f"your prop: {what}"
                    break
    return out
