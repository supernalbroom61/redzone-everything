"""TV graphics for the Pulse app on a Fire TV / Google TV stick: what the viewer sees around each cut.

The brain decides WHAT to show; the stick draws it over YouTube TV in its own overlay window (no split
screen, no second app). These functions only build the words; Controller.graphic() sends them.

Graphics (POST /overlay with a "kind", see android/.../Graphics.kt):
  bumper   goes up BEFORE the switch: covers the picture while the next game loads (no black, no loading
           screen, no "Who's watching") with the card for the game coming up ("RED ZONE · WSH 1st & Goal at
           PHI 4 · Q4 2:11", the score in team colors)
  live     the stream is up: the cover wipes away fast and the card stays a beat as a "next game" lower
           third, then slides out; also ends a REPLAY bug
  replay   corner bug while a rewound play is on screen ("REPLAY · Daniels 35-yd TD to McLaurin")
  scorebug small persistent score + "next up" strip (setting agent.scorebug)
  headsup  countdown card before Auto switches ("Up next · KC @ BUF · 5")
  clear    take graphics down (what: all | replay | scorebug | bumper | headsup)
"""
from __future__ import annotations

import re

from redzone.models import GRIDIRON, REGULATION, GameState, League, Phase

MAX = 90   # characters per line on the card; the stick clips too


def _ord(n: int) -> str:
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")


def _clip(s: str, n: int = MAX) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def clock(g: GameState) -> str:
    """'Q4 2:11', 'OT 0:45', 'P3 5:02', '83\\'', 'Bot 9'; the feed's own text when the clock isn't known."""
    if g.phase != Phase.LIVE:
        return g.status_text
    if g.league == League.SOCCER and g.situation.minute is not None:
        add = f"+{g.situation.added}" if g.situation.added else ""
        return f"{g.situation.minute}{add}'"
    if g.league == League.MLB and g.period:
        return f"{'Top' if g.half == 'top' else 'Bot'} {g.period}"
    if g.period is None or g.league in (League.SOCCER, League.GOLF, League.MLB):
        return g.status_text
    reg = REGULATION.get(g.league, 4)
    prefix = "P" if g.league == League.NHL else ("H" if g.league == League.NCAAM else "Q")
    per = f"OT{g.period - reg if g.period - reg > 1 else ''}" if g.period > reg else f"{prefix}{g.period}"
    if g.clock_s is None:
        return per
    m, s = divmod(int(g.clock_s), 60)
    return f"{per} {m}:{s:02d}"


def score(g: GameState) -> str:
    """'WSH 24 · PHI 27' (away first, like the matchup)."""
    if g.league == League.GOLF:
        return ""
    a, h = g.away, g.home
    if a.score is None or h.score is None:
        return g.matchup
    return f"{a.abbr} {a.score} · {h.abbr} {h.score}"


def situation(g: GameState) -> str:
    """The down and distance in football, the power play in hockey, outs in baseball; '' if nothing special."""
    s = g.situation
    if g.league in GRIDIRON and s.possession and s.down:
        dist = "Goal" if s.goal_to_go else str(s.distance or "")
        line = f"{s.possession} {_ord(s.down)} & {dist}".rstrip(" &")
        if s.yards_to_goal is not None:
            opp = g.home.abbr if s.possession == g.away.abbr else g.away.abbr
            ytg = int(s.yards_to_goal)
            line += f" at {opp} {ytg}" if ytg <= 50 else f" at {s.possession} {100 - ytg}"
        return line
    if g.league == League.NHL:
        if s.empty_net:
            return f"{s.empty_net} goalie pulled"
        if s.power_play:
            return f"{s.power_play} power play" + (f" ({s.strength})" if s.strength else "")
    if g.league == League.MLB and s.outs is not None:
        on = sum(1 for r in (s.runners or ()) if r)
        return f"{s.outs} out" + (f" · {on} on" if on else "")
    return ""


def color(c: str | None) -> str:
    """'#RRGGBB' from a feed's team color ('004c54' or '#004C54'); '' when it isn't one."""
    c = (c or "").strip().lstrip("#")
    return f"#{c.upper()}" if re.fullmatch(r"[0-9a-fA-F]{6}", c) else ""


def teams(g: GameState | None) -> dict:
    """Both teams for the score chips on the TV: abbreviations, scores, team colors and who has the ball.
    Only what's known (the stick falls back to the plain score line)."""
    if g is None or g.league == League.GOLF or not g.away.abbr or not g.home.abbr:
        return {}
    a, h = g.away, g.home
    d: dict = {"away": a.abbr, "home": h.abbr, "away_color": color(a.color), "home_color": color(h.color)}
    if a.score is not None and h.score is not None:
        d.update(away_score=a.score, home_score=h.score)
    if g.phase == Phase.LIVE and g.situation.possession in (a.abbr, h.abbr):
        d["poss"] = g.situation.possession
    return {k: v for k, v in d.items() if v not in (None, "")}


def red_zone(g: GameState) -> bool:
    s = g.situation
    return g.league in GRIDIRON and bool(s.possession) and s.yards_to_goal is not None and s.yards_to_goal <= 20


TITLES = {"crunch": "CRUNCH TIME", "chase": "LIVE LOOK", "must_see": "MUST SEE", "home": "BACK TO THE GAME",
          "return": "BACK TO THE GAME", "break_visit": "LIVE LOOK", "user": "NOW SHOWING", "live": "BACK TO LIVE",
          "replay": "REPLAY", "start": "KICKING OFF", "better": "LIVE"}


def bumper(g: GameState | None, kind: str = "", fallback: str = "", why: str = "") -> dict:
    """The lower-third card for a cut to this game. kind is the decider's switch kind; why is the scorer's
    "why we're here" line ("Your Kelce TD leg · goal-to-go"), shown under it."""
    if g is None:
        name = fallback or "NFL RedZone"
        return {"title": "NFL RED ZONE" if "redzone" in name.lower().replace(" ", "") else "LIVE",
                "line": name, "meta": "", "score": ""}
    title = "REPLAY" if kind == "replay" else ("RED ZONE" if red_zone(g) else TITLES.get(kind, "LIVE"))
    sit = situation(g)
    return {"title": title, "line": _clip(sit or g.matchup), "meta": clock(g),
            "score": score(g) if g.league != League.GOLF else _clip(g.event_name or g.home.name), **teams(g),
            **({"sub": _clip(why, 50)} if why else {})}


def replay(label: str, g: GameState | None, why: str = "") -> dict:
    """The REPLAY corner bug: the play itself, and which game."""
    return {"title": "REPLAY", "line": _clip(label, 70), "meta": g.matchup if g else "", "sub": _clip(why, 50)}


def scorebug(g: GameState | None, nxt: GameState | None = None) -> dict | None:
    if g is None or g.league == League.GOLF:
        return None
    return {"score": score(g), "meta": clock(g), "sub": f"NEXT · {nxt.matchup}" if nxt else "", **teams(g)}


def fallback_text(d: dict) -> str:
    """One line, for anything that only reads text (logs, an older agent app)."""
    return " · ".join(x for x in (d.get("title"), d.get("line"), d.get("meta")) if x)


def multiview_card(games: list) -> dict:
    """The cover card while Pulse builds YouTube TV's Multiview: no words, just a small grid (as many cells
    as boxes) and each game's score chips in team colors. A stick that can't draw it shows a plain
    bumper with the score lines instead."""
    chips = [teams(g) for g in games if g is not None]
    return {"icon": "grid", "cells": len(games), "games": [c for c in chips if c],
            "title": "", "line": "  ".join(score(g) for g in games if g is not None)[:80]}
