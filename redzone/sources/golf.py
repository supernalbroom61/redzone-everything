"""PGA Tour golf from ESPN's free scoreboard: site.api.espn.com/apis/site/v2/sports/golf/pga/scoreboard

A tournament is one "game": its GameState carries the leaderboard (`g.leaderboard`) instead of two
teams, the round in `period`, and "playoff" in `period_type` when there's a sudden-death playoff.

Golf has no play-by-play, so `GolfTracker` makes plays out of leaderboard changes between polls:
a player whose score dropped by one as they finished a hole made a birdie, and so on. Those plays
carry the golfer's ESPN id in `athletes`, which is how followed golfers get their banners.

The golf feed's field names were NOT checked against a live response from this sandbox (ESPN is
blocked here). Every lookup is defensive and accepts the shapes ESPN has used (score as a string or
an object; position and holes played under `status` or worked out from the hole-by-hole scores).
Check it against a real tournament before relying on it.
"""
from __future__ import annotations

import time
from collections import deque

from redzone.models import GameState, League, Phase, Play, Stoppage, Team
from redzone.sources.espn import _broadcasts, _get, _int, _phase, _ts

RESULT = {-3: "albatross", -2: "eagle", -1: "birdie", 0: "par", 1: "bogey", 2: "double bogey"}
MAJORS = ("masters", "pga championship", "u.s. open", "open championship", "the players")


def to_par(v) -> int | None:
    """'-12' / 'E' / '+3' / -12 / {'displayValue': '-12'} -> int."""
    if isinstance(v, dict):
        v = v.get("displayValue", v.get("value"))
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip().upper()
    if s in ("E", "EVEN"):
        return 0
    try:
        return int(float(s.replace("+", "")))
    except ValueError:
        return None


def _round_entry(c: dict, rnd: int | None) -> dict:
    ls = c.get("linescores") or []
    for x in ls:
        if rnd is not None and _int(x.get("period")) == rnd:
            return x
    return ls[rnd - 1] if rnd and 0 < rnd <= len(ls) else (ls[-1] if ls else {})


def _player(c: dict, rnd: int | None) -> dict | None:
    a = c.get("athlete") or {}
    pid = str(a.get("id") or c.get("id") or "")
    if not pid:
        return None
    st = c.get("status") or {}
    cur = _round_entry(c, rnd)
    holes = [h for h in (cur.get("linescores") or []) if h.get("value") is not None]
    thru = _int(st.get("thru"))
    if thru is None:
        disp = str(st.get("displayThru") or st.get("displayValue") or "")
        thru = 18 if disp.upper() in ("F", "F*") else _int(disp)
    if thru is None:
        thru = len(holes)
    last = holes[-1] if holes else {}
    hs = a.get("headshot")
    hs = hs.get("href") if isinstance(hs, dict) else hs
    return {
        "id": pid,
        "name": a.get("displayName") or a.get("fullName") or "",
        "short": a.get("shortName") or a.get("lastName") or a.get("displayName") or "",
        "pos": _get(st, "position", "displayName") or "",
        "to_par": to_par(c.get("score")) if c.get("score") is not None else to_par(st.get("score")),
        "thru": max(0, min(18, thru)),
        "today": to_par(cur.get("displayValue")) if cur else None,
        "start_hole": _int(st.get("startHole") or c.get("startHole")),
        "last_hole_strokes": _int(last.get("value")),
        "last_hole_vs_par": to_par(_get(last, "scoreType", "displayValue")),
        "headshot": hs or (f"https://a.espncdn.com/i/headshots/golf/players/full/{pid}.png"),
        "flag": _get(a, "flag", "href") or "",
        "order": _int(c.get("order") or c.get("sortOrder")),
        "cut": str(_get(st, "type", "name") or "").upper() in ("STATUS_CUT", "STATUS_WD", "STATUS_DQ"),
    }


def _positions(board: list[dict]) -> None:
    """Fill in "T3"-style positions where the feed has none, by score."""
    live = [p for p in board if p["to_par"] is not None and not p["cut"]]
    live.sort(key=lambda p: p["to_par"])
    for i, p in enumerate(live):
        ties = sum(1 for q in live if q["to_par"] == p["to_par"])
        first = next(j for j, q in enumerate(live) if q["to_par"] == p["to_par"])
        p["rank"] = first + 1
        if not p["pos"]:
            p["pos"] = f"{'T' if ties > 1 else ''}{first + 1}"
    for p in board:
        p.setdefault("rank", 999)


def parse_scoreboard(data: dict) -> list[GameState]:
    out = []
    for ev in _get(data, "events") or []:
        try:
            g = parse_event(ev)
        except Exception:
            continue
        if g:
            out.append(g)
    return out


def parse_event(ev: dict) -> GameState | None:
    if not ev.get("id"):
        return None
    comp = _get(ev, "competitions", 0) or {}
    status = comp.get("status") or ev.get("status") or {}
    name = ev.get("name") or ev.get("shortName") or "PGA Tour"
    g = GameState(league=League.GOLF, game_id=f"pga-{ev['id']}",
                  home=Team(abbr="PGA", name=ev.get("shortName") or name),
                  away=Team(abbr="", name=""))
    g.event_name = name
    g.phase = _phase(_get(status, "type", "state"))
    g.period = _int(status.get("period")) or None
    detail = _get(status, "type", "detail") or ""
    g.status_text = _get(status, "type", "shortDetail") or detail
    if "playoff" in detail.lower():
        g.period_type = "playoff"
    g.start_time = _ts(ev.get("date"))
    g.venue = _get(comp, "venue", "fullName") or _get(ev, "venues", 0, "fullName") or ""
    g.broadcasts, g.national_tv = _broadcasts(comp)
    board = [p for p in (_player(c, g.period) for c in comp.get("competitors") or []) if p]
    _positions(board)
    board.sort(key=lambda p: (p["cut"], p["rank"], p["order"] or 999))
    g.leaderboard = board
    on_course = [p for p in board if 0 < p["thru"] < 18 and not p["cut"]]
    if g.phase == Phase.LIVE and not on_course and g.period_type != "playoff":
        # Between rounds (or before the day's first tee time): nothing to watch yet.
        g.phase = Phase.PRE
    g.stoppage = Stoppage.NONE if g.phase == Phase.LIVE else Stoppage.UNKNOWN
    if board and board[0]["to_par"] is not None:
        lead = board[0]
        g.away = Team(abbr=lead["short"][:14], name=lead["name"], id=lead["id"])
    g.updated_at = time.time()
    return g


def hole_of(p: dict) -> int | None:
    """Which hole they just finished, if we know where they started."""
    if not p.get("thru"):
        return None
    start = p.get("start_hole") or None
    if start is None:
        return None
    return (start - 1 + p["thru"] - 1) % 18 + 1


class GolfTracker:
    """Turns leaderboard changes into plays (birdies, eagles, bogeys) for each tournament."""

    def __init__(self, clock=time.time, keep: int = 40):
        self._clock = clock
        self._prev: dict[str, dict[str, tuple]] = {}      # game -> player -> (round, thru, to_par)
        self._plays: dict[str, deque] = {}                 # game -> recent plays
        self._keep = keep

    def apply(self, g: GameState) -> GameState:
        now = self._clock()
        prev = self._prev.setdefault(g.game_id, {})
        plays = self._plays.setdefault(g.game_id, deque(maxlen=self._keep))
        first = not prev
        for p in g.leaderboard:
            if p["to_par"] is None:
                continue
            key = (g.period or 0, p["thru"], p["to_par"])
            old = prev.get(p["id"])
            prev[p["id"]] = key
            if first or old is None or old == key:
                continue
            rnd, thru, score = key
            o_rnd, o_thru, o_score = old
            if rnd != o_rnd or thru <= o_thru or thru - o_thru > 2:
                continue   # a new round, or we missed too much to say what happened
            delta = score - o_score
            if thru - o_thru == 1:
                vs = p.get("last_hole_vs_par")
                delta = vs if vs is not None else delta
                if p.get("last_hole_strokes") == 1:
                    kind = "ace"
                else:
                    kind = RESULT.get(delta, "triple bogey+" if delta > 2 else "")
            else:
                kind = "birdie" if delta < 0 else "bogey" if delta > 0 else ""
            if not kind or kind == "par":
                continue
            hole = hole_of(p)
            where = f"on {hole}" if hole else f"(thru {thru})"
            pos = p.get("pos") or ""
            text = f"{p['short'] or p['name']} {kind} {where} → {fmt_par(score)}{f', {pos}' if pos else ''}"
            plays.append(Play(id=f"{g.game_id}:{p['id']}:{rnd}:{thru}", text=text, kind=kind.replace(" ", "_"),
                              scoring=delta < 0, seen_at=now, source="espn_golf", athletes=[p["id"]]))
        g.recent_plays = list(plays)[-12:]
        g.last_play = g.recent_plays[-1] if g.recent_plays else None
        return g


def fmt_par(v: int | None) -> str:
    if v is None:
        return ""
    return "E" if v == 0 else f"{v:+d}"
