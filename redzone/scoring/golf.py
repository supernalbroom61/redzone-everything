"""How worth watching is a golf tournament right now? Same 0-100 scale as games.

    moment = round weight x (0.4 + 0.6 x how tight the top is) + closing holes + playoff

Tight at the top: tied for the lead = 1.0, a one-shot lead 0.85, two 0.6, three 0.35, more 0.15,
plus a little for every extra player within two shots. The closing holes count when the leaders
are on the back nine of the last round. A playoff is the golf version of overtime.

Followed golfers: a golfer you follow who is on the course adds a little; one in contention
(within 3 of the lead) on the weekend adds a lot.
"""
from __future__ import annotations

from redzone.models import GameState
from redzone.sources.golf import MAJORS, fmt_par


def _board(g: GameState) -> list[dict]:
    return [p for p in g.leaderboard if p.get("to_par") is not None and not p.get("cut")]


def tightness(g: GameState) -> float:
    b = _board(g)
    if len(b) < 2:
        return 0.5
    lead = b[0]["to_par"]
    margin = b[1]["to_par"] - lead
    base = {0: 1.0, 1: 0.85, 2: 0.6, 3: 0.35}.get(margin, 0.15)
    close = sum(1 for p in b[1:] if p["to_par"] - lead <= 2)
    return min(1.0, base + 0.03 * max(0, close - 1))


def moment(g: GameState, c) -> tuple[float, list[tuple[float, str]], str | None]:
    w = c.get("score.golf.round") or {}
    rnd = g.period or 1
    b = _board(g)
    playoff = g.period_type == "playoff"
    rw = w.get("playoff", 80) if playoff else w.get(f"r{min(4, rnd)}", 20)
    k = tightness(g)
    m = rw * (0.4 + 0.6 * k)
    parts: list[tuple[float, str]] = []
    if b:
        lead = b[0]
        margin = (b[1]["to_par"] - lead["to_par"]) if len(b) > 1 else None
        if margin == 0:
            n = sum(1 for p in b if p["to_par"] == lead["to_par"])
            head = f"{n}-way tie for the lead at {fmt_par(lead['to_par'])}" if n > 2 else \
                f"{lead['short']} and {b[1]['short']} tied at {fmt_par(lead['to_par'])}"
        elif margin is not None:
            head = f"{lead['short']} leads by {margin} at {fmt_par(lead['to_par'])}"
        else:
            head = f"{lead['short']} leads at {fmt_par(lead['to_par'])}"
        parts.append((rw, head))
    when = "playoff" if playoff else ("final round" if rnd >= 4 else f"round {rnd}")
    parts.append((rw, when))
    closing = 0.0
    leaders = b[:3]
    if rnd >= 4 and leaders and not playoff:
        thru = max(p["thru"] for p in leaders)
        if thru >= 15:
            closing = c.get("score.golf.closing_holes", 15)
        elif thru >= 10:
            closing = c.get("score.golf.back_nine", 8)
        if closing:
            m += closing * k
            parts.append((closing + 15, "leaders on the closing holes" if thru >= 15 else "leaders on the back nine"))
    close = sum(1 for p in b[1:] if b and p["to_par"] - b[0]["to_par"] <= 2)
    if close >= 3:
        parts.append((12, f"{close} within two shots"))
    pre = "playoff" if playoff else None
    return max(0.0, min(100.0, m)), parts, pre


def stakes(g: GameState, c) -> float:
    s = 1.0
    if any(x in (g.event_name or "").lower() for x in MAJORS):
        s += c.get("score.golf.major", 0.1)
    return max(c.get("score.stakes.min"), min(c.get("score.stakes.max"), s))


def followed(g: GameState, golfers: set[str]) -> list[dict]:
    return [p for p in g.leaderboard if p.get("id") in golfers]


def personal(g: GameState, golfers: set[str], c) -> tuple[float, list[str]]:
    if not golfers:
        return 0.0, []
    b = _board(g)
    lead = b[0]["to_par"] if b else None
    rnd = g.period or 1
    pts, tags = 0.0, []
    for p in followed(g, golfers):
        if p.get("cut") or p.get("to_par") is None:
            continue
        on_course = 0 < p.get("thru", 0) < 18
        back = (p["to_par"] - lead) if lead is not None else 99
        if back <= 3 and rnd >= 3:
            pts += c.get("score.personal.golfer_contending", 20)
        elif on_course:
            pts += c.get("score.personal.golfer", 6)
        else:
            continue
        tags.append(f"your golfer {p['short']} {p.get('pos') or ''} ({fmt_par(p['to_par'])})".replace("  ", " "))
    return pts, tags
