"""ESPN's free site API: the backbone for all four leagues.

    scoreboard: site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard
    summary:    .../summary?event={id}   (play-by-play with wallclock, win probability)

Field names verified against saved responses in tests/fixtures (Nov 2026).
Every lookup goes through _get(), so a missing field is None, never a crash.

The same summary parser serves live games and the backtester: `parse_summary(..., upto=i)`
rebuilds the game exactly as it stood after play i.
"""
from __future__ import annotations

import re
from datetime import datetime

from redzone.models import GRIDIRON, HOOPS, REGULATION, GameState, League, Phase, Play, Situation, Stoppage, Team

BASE = "https://site.api.espn.com/apis/site/v2/sports"
PATH = {League.NFL: "football/nfl", League.NCAAF: "football/college-football", League.NBA: "basketball/nba",
        League.NHL: "hockey/nhl", League.MLB: "baseball/mlb",
        League.NCAAM: "basketball/mens-college-basketball",
        League.NCAAW: "basketball/womens-college-basketball", League.GOLF: "golf/pga",
        League.SOCCER: "soccer/eng.1"}   # soccer: per competition, see sources/soccer.py
PERIOD_S = {League.NFL: 900, League.NCAAF: 900, League.NBA: 720, League.NHL: 1200, League.MLB: 0, League.NCAAM: 1200, League.NCAAW: 600,
            League.GOLF: 0, League.SOCCER: 2700}
OT_S = {League.NFL: 600, League.NCAAF: 0, League.NBA: 300, League.NHL: 300, League.MLB: 0, League.NCAAM: 300, League.NCAAW: 300, League.GOLF: 0, League.SOCCER: 900}
# ESPN's image folders for college use "ncaa"; golf headshots are under "golf".
IMG = {League.NCAAM: "ncaa", League.NCAAW: "ncaa", League.NCAAF: "ncaa"}


# College football is two ESPN groups: FBS (80) and FCS (81). Both together are all of Division I.
NCAAF_GROUPS = ("80", "81")


def scoreboard_url(league: League, date: str | None = None, group: str | None = None) -> str:
    q = []
    if league in (League.NCAAM, League.NCAAW):
        q.append("groups=50&limit=400")   # all of Division I, not just ESPN's featured games
    if league == League.NCAAF:
        q.append(f"groups={group or NCAAF_GROUPS[0]}&limit=400")   # FBS or FCS: see NCAAF_GROUPS
    if date:
        q.append(f"dates={date}")
    return f"{BASE}/{PATH[league]}/scoreboard" + ("?" + "&".join(q) if q else "")


def summary_url(league: League, event_id: str) -> str:
    return f"{BASE}/{PATH[league]}/summary?event={event_id}"


def logo_url(league: League, abbr: str) -> str:
    return f"https://a.espncdn.com/i/teamlogos/{IMG.get(league, league.value)}/500/{abbr.lower()}.png"


# --- safe access -------------------------------------------------------------

def _get(o, *path, default=None):
    for p in path:
        if isinstance(o, dict):
            o = o.get(p)
        elif isinstance(o, list) and isinstance(p, int):
            o = o[p] if -len(o) <= p < len(o) else None
        else:
            return default
        if o is None:
            return default
    return o


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _ts(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _clock_s(display: str | None) -> float | None:
    if not display or ":" not in display:
        try:
            return float(display) if display else None
        except ValueError:
            return None
    try:
        m, s = display.split(":", 1)
        return int(m) * 60 + float(s)
    except ValueError:
        return None


def _record(comp: dict) -> tuple[int | None, int | None, int | None]:
    recs = _get(comp, "records") or _get(comp, "record") or []
    summary = None
    for r in recs if isinstance(recs, list) else []:
        if r.get("type") in ("total", None) or r.get("name") == "overall":
            summary = r.get("summary")
            break
    if not summary:
        return None, None, None
    parts = [_int(x) for x in summary.split("-")]
    parts += [None] * (3 - len(parts))
    return parts[0], parts[1], parts[2]


def _team(league: League, comp: dict) -> Team:
    t = comp.get("team") or {}
    abbr = t.get("abbreviation") or "?"
    w, l, ties = _record(comp)
    logo = t.get("logo") or _get(t, "logos", 0, "href") or logo_url(league, abbr)
    dark = t.get("logoDark") or next((x.get("href") for x in t.get("logos") or []
                                      if "dark" in (x.get("rel") or [])), "") or logo.replace("/500/", "/500-dark/")
    rank = _int(_get(comp, "curatedRank", "current"))
    seed = _int(comp.get("seed") or comp.get("tournamentSeed") or _get(comp, "tournamentMatchUpSeed"))
    return Team(abbr=abbr, name=t.get("shortDisplayName") or t.get("name") or t.get("displayName") or abbr,
                score=_int(comp.get("score")), id=str(t.get("id") or ""), logo=logo,
                color=t.get("color") or "", wins=w, losses=l, ties=ties, logo_dark=dark,
                alt_color=t.get("alternateColor") or "",
                seed=seed if seed and 1 <= seed <= 16 else None, rank=rank if rank and 1 <= rank <= 25 else None)


NCAA_TOURNAMENT = re.compile(r"men's basketball championship|ncaa tournament|first four|march madness|"
                             r"college football playoff|cfp\b|national championship|"
                             r"fcs (?:championship|playoffs?)|division i football championship", re.I)


def _notes(g: GameState, comp: dict, ev: dict) -> None:
    """College: which tournament and round this is ("South Region - 1st Round")."""
    head = _get(comp, "notes", 0, "headline") or _get(ev, "notes", 0, "headline") or ""
    if not head:
        return
    g.tournament = bool(NCAA_TOURNAMENT.search(head))
    parts = [p.strip() for p in head.split(" - ") if p.strip()]
    if g.tournament and parts and NCAA_TOURNAMENT.search(parts[0]):
        parts = parts[1:]
    g.round_name = " · ".join(parts) or head


def _phase(state: str | None) -> Phase:
    return {"pre": Phase.PRE, "in": Phase.LIVE, "post": Phase.POST}.get(state or "", Phase.UNKNOWN)


def _broadcasts(comp: dict) -> tuple[list[str], bool]:
    names, national = [], False
    for b in comp.get("broadcasts") or []:
        for n in b.get("names") or []:
            if n not in names:
                names.append(n)
        if b.get("market") == "national":
            national = True
    for gb in comp.get("geoBroadcasts") or []:
        n = _get(gb, "media", "shortName")
        if n and n not in names:
            names.append(n)
        if _get(gb, "market", "type") == "National":
            national = True
    return names, national


# --- pictures: headshots, leaders, venues ----------------------------------------

def headshot_url(league: League, athlete_id) -> str:
    folder = {League.NCAAM: "mens-college-basketball", League.NCAAW: "womens-college-basketball"}.get(league, league.value)
    return f"https://a.espncdn.com/i/headshots/{folder}/players/full/{athlete_id}.png"


def venue_image(league: League, venue_id) -> str:
    return f"https://a.espncdn.com/i/venues/{league.value}/day/{venue_id}.jpg" if venue_id else ""


def _leader(league: League, cat: dict, entry: dict, team_abbr: str) -> dict | None:
    a = entry.get("athlete") or {}
    if not a.get("id"):
        return None
    hs = a.get("headshot")
    hs = hs.get("href") if isinstance(hs, dict) else hs
    return {"label": cat.get("shortDisplayName") or cat.get("abbreviation") or cat.get("displayName") or "",
            "name": a.get("displayName") or a.get("fullName") or "", "short": a.get("shortName") or "",
            "headshot": hs or headshot_url(league, a["id"]), "stat": entry.get("displayValue") or "",
            "team": team_abbr, "id": str(a["id"])}


def _leaders_from(league: League, per_team: list[tuple[str, list]], limit: int = 3) -> list[dict]:
    """Top performers: each team's first category leader, then second categories, up to `limit`."""
    out: list[dict] = []
    for rank in range(3):
        for abbr, cats in per_team:
            cat = cats[rank] if isinstance(cats, list) and rank < len(cats) else None
            entry = _get(cat, "leaders", 0) if cat else None
            if entry:
                ld = _leader(league, cat, entry, abbr)
                if ld and all(x["id"] != ld["id"] for x in out):
                    out.append(ld)
            if len(out) >= limit:
                return out
    return out


def _venue(league: League, v: dict | None) -> dict:
    if not v:
        return {}
    img = _get(v, "images", 0, "href") or venue_image(league, v.get("id"))
    return {"id": str(v.get("id") or ""), "name": v.get("fullName") or "",
            "city": ", ".join(x for x in (_get(v, "address", "city"), _get(v, "address", "state")) if x),
            "image": img, "indoor": v.get("indoor")}


# --- scoreboard ----------------------------------------------------------------

def parse_scoreboard(league: League, data: dict) -> list[GameState]:
    out = []
    for ev in _get(data, "events") or []:
        try:
            g = _parse_event(league, ev)
        except Exception:  # one weird game never sinks the rest
            continue
        if g:
            out.append(g)
    return out


def _parse_event(league: League, ev: dict) -> GameState | None:
    comp = _get(ev, "competitions", 0) or {}
    comps = comp.get("competitors") or []
    home = next((c for c in comps if c.get("homeAway") == "home"), None)
    away = next((c for c in comps if c.get("homeAway") == "away"), None)
    if not home or not away or not ev.get("id"):
        return None
    status = comp.get("status") or ev.get("status") or {}
    g = GameState(league=league, game_id=str(ev["id"]), home=_team(league, home), away=_team(league, away))
    g.phase = _phase(_get(status, "type", "state"))
    g.period = _int(status.get("period")) or None
    disp = status.get("displayClock")
    g.clock_s = _clock_s(disp) if g.phase == Phase.LIVE and league != League.MLB else None
    if league in (League.NCAAM, League.NCAAW, League.NCAAF):
        _notes(g, comp, ev)
    g.status_text = _get(status, "type", "shortDetail") or _get(status, "type", "detail") or ""
    g.start_time = _ts(ev.get("date"))
    g.venue = _get(comp, "venue", "fullName") or ""
    g.venue_info = _venue(league, comp.get("venue"))
    g.leaders = _leaders_from(league, [(g.home.abbr, home.get("leaders") or []),
                                       (g.away.abbr, away.get("leaders") or [])])
    g.broadcasts, g.national_tv = _broadcasts(comp)
    odds = _get(comp, "odds", 0) or {}
    g.spread = _float(odds.get("spread"))
    if odds.get("details"):
        g.odds_text = odds["details"] + (f" · O/U {odds['overUnder']}" if odds.get("overUnder") else "")
    detail = (_get(status, "type", "detail") or "").lower()
    if "halftime" in detail:
        g.stoppage = Stoppage.HALFTIME
    elif "end of" in detail or "intermission" in detail or detail.startswith("end "):
        g.stoppage = Stoppage.END_PERIOD
    elif g.phase == Phase.LIVE:
        g.stoppage = Stoppage.UNKNOWN

    sit = comp.get("situation") or {}
    if league in GRIDIRON and sit:
        poss_id = str(sit.get("possession") or "")
        g.situation.possession = (g.home.abbr if poss_id == g.home.id else
                                  g.away.abbr if poss_id == g.away.id else None)
        g.situation.down = _int(sit.get("down")) if (_int(sit.get("down")) or 0) > 0 else None
        g.situation.distance = _int(sit.get("distance"))
        ytg = _int(sit.get("yardsToEndzone"))
        g.situation.yards_to_goal = ytg if ytg and ytg > 0 else None
        if g.situation.distance is not None and g.situation.yards_to_goal is not None:
            g.situation.goal_to_go = g.situation.distance >= g.situation.yards_to_goal
        g.situation.timeouts_home = _int(sit.get("homeTimeouts"))
        g.situation.timeouts_away = _int(sit.get("awayTimeouts"))
        lp = sit.get("lastPlay") or {}
        if lp.get("id"):
            g.last_play = Play(str(lp["id"]), lp.get("text") or "", _kind(league, lp), bool(lp.get("scoringPlay")))
        wp = _float(_get(sit, "lastPlay", "probability", "homeWinPercentage"))
        if wp is not None:
            g.home_win_prob = wp
    if league == League.MLB and sit:
        g.situation.outs = _int(sit.get("outs"))
        g.situation.runners = (bool(sit.get("onFirst")), bool(sit.get("onSecond")), bool(sit.get("onThird")))
        if g.status_text.lower().startswith("bot"):
            g.half = "bottom"
        elif g.status_text.lower().startswith("top"):
            g.half = "top"
    return g


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# --- summary / play-by-play ---------------------------------------------------

def flatten_plays(league: League, data: dict) -> list[dict]:
    if league in GRIDIRON:
        plays = []
        for dr in _get(data, "drives", "previous") or []:
            plays.extend(dr.get("plays") or [])
        cur = _get(data, "drives", "current")
        if cur:
            seen = {p.get("id") for p in plays}
            plays.extend(p for p in cur.get("plays") or [] if p.get("id") not in seen)
        plays.sort(key=lambda p: _int(p.get("sequenceNumber")) or 0)
        return plays
    return list(_get(data, "plays") or [])


_SCORE_KINDS = ("touchdown", "field goal good", "safety")


def _kind(league: League, p: dict) -> str:
    t = (_get(p, "type", "text") or "").lower()
    if league in HOOPS and "team rebound" in (p.get("text") or "").lower():
        return "team_rebound"  # ball out of bounds / between free throws: a dead ball, not live play
    if league in GRIDIRON:
        if "touchdown" in t:
            return "td"
        if "field goal good" in t:
            return "fg"
        if "interception" in t or "fumble recovery (opponent)" in t or p.get("isTurnover"):
            return "turnover"
        if "sack" in t:
            return "sack"
    if league == League.NHL and t == "goal":
        return "goal"
    if league == League.MLB and "home run" in t:
        return "hr"
    if league in HOOPS and p.get("scoringPlay") and (_int(p.get("scoreValue")) or 0) == 3:
        return "three"
    return t.replace(" ", "_")[:30]


def stoppage_for(league: League, p: dict) -> Stoppage:
    """What the game is doing right AFTER this play."""
    t = (_get(p, "type", "text") or "").lower()
    text = (p.get("text") or "").lower()
    if league in GRIDIRON:
        if t in ("timeout", "official timeout"):
            return Stoppage.TIMEOUT
        if t.startswith("two-minute warning"):
            return Stoppage.TWO_MINUTE_WARNING
        if t == "end of half":
            return Stoppage.HALFTIME
        if t in ("end period", "end of regulation"):
            return Stoppage.END_PERIOD
        if p.get("scoringPlay") or any(k in t for k in _SCORE_KINDS):
            return Stoppage.SCORE_BREAK
        if "challenged" in text or "review" in text:
            return Stoppage.REVIEW
        if "injur" in text:
            return Stoppage.INJURY
        return Stoppage.NONE
    if league in HOOPS:
        if "timeout" in t:
            return Stoppage.TIMEOUT
        if t in ("end period", "end game", "end of game", "end of half", "end half"):
            per = _int(_get(p, "period", "number")) or 0
            half = 1 if league == League.NCAAM else 2
            return Stoppage.HALFTIME if per == half and t != "end game" and t != "end of game" else Stoppage.END_PERIOD
        if "challenge" in t or "review" in t:
            return Stoppage.REVIEW
        if "team rebound" in (p.get("text") or "").lower():
            return Stoppage.WHISTLE
        if "free throw" in t:
            # The ball is dead between free throws; after the LAST one play resumes
            # (made: quick inbound; missed: live rebound), so that one ends the whistle.
            return Stoppage.NONE if _last_free_throw(t) else Stoppage.WHISTLE
        if ("foul" in t or "violation" in t or "out of bounds" in t or "substitution" in t
                or "kicked ball" in t or "delay" in t):
            return Stoppage.WHISTLE
        return Stoppage.NONE
    if league == League.NHL:
        if t == "stoppage":
            if "tv timeout" in text:
                return Stoppage.TIMEOUT
            if "challenge" in text or "review" in text:
                return Stoppage.REVIEW
            return Stoppage.WHISTLE
        if t in ("period end", "end of game", "game end"):
            per = _int(_get(p, "period", "number")) or 0
            return Stoppage.INTERMISSION if t == "period end" and per in (1, 2) else Stoppage.END_PERIOD
        if t == "goal":
            return Stoppage.SCORE_BREAK
        if t in ("hooking", "holding", "tripping", "roughing", "interference", "slashing", "high-sticking",
                 "fighting", "unsportsmanlike conduct", "cross-checking", "delay of game", "too many men"):
            return Stoppage.WHISTLE
        return Stoppage.NONE
    if league == League.MLB:
        if "end inning" in t:
            return Stoppage.END_PERIOD
        if "pitching change" in t or "pitcher change" in text:
            return Stoppage.PITCHING_CHANGE
        if "end batter" in t:
            return Stoppage.WHISTLE  # between plate appearances
        return Stoppage.NONE
    return Stoppage.NONE


def _last_free_throw(t: str) -> bool:
    """'free throw - 2 of 2' is the last one; technicals/flagrants keep the ball dead (inbound after)."""
    if "technical" in t or "flagrant" in t:
        return False
    m = re.search(r"(\d) of (\d)", t)
    return bool(m) and m.group(1) == m.group(2)


def parse_summary(league: League, data: dict, upto: int | None = None,
                  plays: list[dict] | None = None) -> GameState | None:
    """Game state from a summary. `upto` = index of the last play to include (backtesting)."""
    comp = _get(data, "header", "competitions", 0) or {}
    comps = comp.get("competitors") or []
    home = next((c for c in comps if c.get("homeAway") == "home"), None)
    away = next((c for c in comps if c.get("homeAway") == "away"), None)
    if not home or not away:
        return None
    g = GameState(league=league, game_id=str(comp.get("id") or _get(data, "header", "id") or ""),
                  home=_team(league, home), away=_team(league, away))
    ids = {g.home.id: g.home.abbr, g.away.id: g.away.abbr}
    g.broadcasts, g.national_tv = _broadcasts(comp)
    if league in (League.NCAAM, League.NCAAW, League.NCAAF):
        _notes(g, comp, _get(data, "header") or {})
    pc = _get(data, "pickcenter", 0) or {}
    g.spread = _float(pc.get("spread"))
    if pc.get("details"):
        g.odds_text = pc["details"] + (f" · O/U {pc['overUnder']}" if pc.get("overUnder") else "")
    g.start_time = _ts(comp.get("date"))
    plays = plays if plays is not None else flatten_plays(league, data)
    status = comp.get("status") or {}
    live_phase = _phase(_get(status, "type", "state"))

    if upto is None:
        g.phase = live_phase
        g.status_text = _get(status, "type", "shortDetail") or ""
        cut = plays
    else:
        cut = plays[: upto + 1]
        last_t = (_get(cut[-1], "type", "text") or "").lower() if cut else ""
        # Baseball often has no "end of game" entry (e.g. home team leads after the top of the 9th),
        # so the last play of a game the header says is over also counts as the end.
        over = last_t in ("end of game", "end game") or (
            upto >= len(plays) - 1 and _get(status, "type", "state") == "post")
        g.phase = Phase.POST if over else Phase.LIVE if cut else Phase.PRE
    if not cut:
        if upto is None and live_phase == Phase.LIVE:
            g.period = _int(status.get("period"))
        return g

    p = cut[-1]
    g.period = _int(_get(p, "period", "number"))
    g.home.score = _int(p.get("homeScore"))
    g.away.score = _int(p.get("awayScore"))
    if upto is not None:
        # Records in a backtest should be what they were going in, not final.
        pass
    clock = _clock_s(_get(p, "clock", "displayValue"))
    if league == League.NHL and clock is not None:
        length = OT_S[league] if (g.period or 0) >= 4 else PERIOD_S[league]
        clock = max(0.0, length - clock)  # ESPN NHL play clocks count up
    g.clock_s = clock if league != League.MLB else None
    g.stoppage = stoppage_for(league, p)
    if league == League.NHL and (g.period or 0) >= 5:
        g.period_type = "SO"
    elif league != League.MLB and (g.period or 0) > REGULATION[league]:
        g.period_type = "OT"

    seen = _ts(p.get("wallclock"))
    g.last_play = Play(str(p.get("id") or len(cut)), p.get("text") or _get(p, "type", "text") or "",
                       _kind(league, p), bool(p.get("scoringPlay")), seen, seen, "espn")
    g.recent_plays = [Play(str(x.get("id")), x.get("text") or "", _kind(league, x), bool(x.get("scoringPlay")),
                           _ts(x.get("wallclock"))) for x in cut[-8:]]
    roster = athletes(league, data)
    if roster:
        for raw, pl in zip(cut[-8:], g.recent_plays):
            pl.athletes = play_athlete_ids(raw, roster)
            pl.yards = _int(raw.get("statYardage")) if league in GRIDIRON else None
        if g.recent_plays and g.recent_plays[-1].id == g.last_play.id:
            g.last_play.athletes, g.last_play.yards = g.recent_plays[-1].athletes, g.recent_plays[-1].yards
    for raw, pl in zip(cut[-8:], g.recent_plays):
        _play_context(league, raw, pl)
    if cut:
        _play_context(league, cut[-1], g.last_play)

    if league in GRIDIRON:
        _nfl_situation(g, p, ids)
    elif league == League.MLB:
        _mlb_situation(g, p, cut)

    wp_by_play = {w.get("playId"): w.get("homeWinPercentage") for w in data.get("winprobability") or []}
    for pl in g.recent_plays + [g.last_play]:   # each play keeps its own (smart highlights use the swing)
        pl.wp = _float(wp_by_play.get(pl.id))
    for x in reversed(cut[-20:]):
        v = _float(wp_by_play.get(x.get("id")))
        if v is not None:
            g.home_win_prob = v
            break
    if upto is None:
        _live_overrides(g, data, comp, ids)
    g.venue_info = _venue(league, _get(data, "gameInfo", "venue"))
    g.venue = g.venue_info.get("name", "")
    by_team = {str(_get(x, "team", "id") or ""): x.get("leaders") or [] for x in data.get("leaders") or []}
    g.leaders = _leaders_from(league, [(g.home.abbr, by_team.get(g.home.id, [])),
                                       (g.away.abbr, by_team.get(g.away.id, []))])
    g.spotlight = spotlight(league, data, cut, ids)
    return g


def _play_context(league: League, raw: dict, pl: Play) -> None:
    """Where a play happened (period, clock, down & distance, shot value), for grading highlights."""
    pl.period = _int(_get(raw, "period", "number"))
    clk = _clock_s(_get(raw, "clock", "displayValue"))
    if league == League.NHL and clk is not None:
        length = OT_S[league] if (pl.period or 0) >= 4 else PERIOD_S[league]
        clk = max(0.0, length - clk)   # ESPN NHL play clocks count up
    pl.clock_s = clk if league != League.MLB else None
    if league in GRIDIRON:
        pl.down = _int(_get(raw, "start", "down")) or None
        pl.distance = _int(_get(raw, "start", "distance"))
        if pl.yards is None:
            pl.yards = _int(raw.get("statYardage"))
    elif league in HOOPS:
        pl.score_value = _int(raw.get("scoreValue"))


def athletes(league: League, data: dict) -> dict[str, dict]:
    """Every player in the box score: id -> {name, short, headshot, team}."""
    out = {}
    for side in _get(data, "boxscore", "players") or []:
        abbr = _get(side, "team", "abbreviation") or ""
        for stat in side.get("statistics") or []:
            for a in stat.get("athletes") or []:
                ath = a.get("athlete") or {}
                if ath.get("id") and ath["id"] not in out:
                    hs = ath.get("headshot")
                    out[str(ath["id"])] = {"name": ath.get("displayName") or "", "short": ath.get("shortName") or "",
                                           "headshot": (hs.get("href") if isinstance(hs, dict) else hs)
                                           or headshot_url(league, ath["id"]), "team": abbr}
    return out


def play_athlete(league: League, p: dict, roster: dict[str, dict]) -> dict | None:
    """Who made this play? Uses participants when the feed has them, else names in the text."""
    for part in p.get("participants") or []:
        aid = str(_get(part, "athlete", "id") or "")
        if aid in roster:
            return roster[aid]
    text = p.get("text") or ""
    if not text or not roster:
        return None
    squashed = text.replace(" ", "")
    hits = []
    for a in roster.values():
        key = (a.get("short") or "").replace(" ", "") or _pbp_name(a.get("name") or "")
        if len(key) > 3:
            i = squashed.find(key)
            if i >= 0:
                hits.append((i, a))
    if not hits:
        return None
    hits.sort(key=lambda x: x[0])
    up = squashed.upper()
    if "INTERCEPTEDBY" in up:
        cut = up.index("INTERCEPTEDBY")
        after = [a for i, a in hits if i > cut]
        return after[0] if after else hits[-1][1]
    if "TOUCHDOWN" in up:
        cut = up.index("TOUCHDOWN")
        before = [a for i, a in hits if i < cut]
        return before[-1] if before else hits[0][1]
    return hits[0][1]


def play_athlete_ids(p: dict, roster: dict[str, dict]) -> list[str]:
    """Every rostered player who made this play, in the order the play names them (passer, then receiver...).
    Tacklers, named in parentheses, are left out."""
    out = [str(_get(x, "athlete", "id") or "") for x in p.get("participants") or []]
    out = [a for a in out if a]
    squashed = re.sub(r"\([^)]*\)", "", p.get("text") or "").replace(" ", "")
    if squashed:
        hits = []
        for aid, a in roster.items():
            key = (a.get("short") or "").replace(" ", "") or _pbp_name(a.get("name") or "")
            if len(key) > 3:
                i = squashed.find(key)
                if i >= 0:
                    hits.append((i, aid))
        out += [aid for _, aid in sorted(hits) if aid not in out]
    return out


_SUFFIXES = {"jr.", "jr", "sr.", "sr", "ii", "iii", "iv", "v"}


def _pbp_name(full: str) -> str:
    """'Bo Nix' -> 'B.Nix', 'Marvin Harrison Jr.' -> 'M.Harrison' (how NFL play text names players)."""
    parts = [x for x in full.split() if x.lower() not in _SUFFIXES]
    if len(parts) < 2:
        return ""
    return f"{parts[0][0]}.{''.join(parts[1:])}"


def spotlight(league: League, data: dict, cut: list[dict], ids: dict) -> dict | None:
    """The player behind the latest big play (score or turnover) in the last 15 plays."""
    roster = athletes(league, data)
    for p in reversed(cut[-15:]):
        t = (_get(p, "type", "text") or "").lower()
        big = p.get("scoringPlay") or "interception" in t or "fumble recovery (opponent)" in t or t == "goal" \
            or "home run" in t
        if league in HOOPS:
            big = bool(p.get("scoringPlay")) and (_int(p.get("scoreValue")) or 0) >= 3
        if not big:
            continue
        a = play_athlete(league, p, roster)
        if a:
            return {**a, "text": (p.get("text") or "")[:140], "play_id": str(p.get("id") or "")}
    return None


def _nfl_situation(g: GameState, p: dict, ids: dict) -> None:
    end = p.get("end") or {}
    team = ids.get(str(_get(end, "team", "id") or ""))
    down = _int(end.get("down"))
    ytg = _int(end.get("yardsToEndzone"))
    s = g.situation
    if team and down and down > 0 and ytg and ytg > 0:
        s.possession, s.down, s.distance, s.yards_to_goal = team, down, _int(end.get("distance")), ytg
        s.goal_to_go = s.distance is not None and s.distance >= ytg
    elif team:
        s.possession = team


def _mlb_situation(g: GameState, p: dict, cut: list[dict]) -> None:
    half = (_get(p, "period", "type") or "").lower()
    g.half = "bottom" if half.startswith("bot") else "top" if half.startswith("top") else None
    s = g.situation
    s.outs = _int(p.get("outs"))
    roles = {x.get("type") for x in p.get("participants") or []}
    s.runners = ("onFirst" in roles, "onSecond" in roles, "onThird" in roles)
    if (_get(p, "type", "text") or "").lower() == "end inning":
        s.runners, s.outs = (False, False, False), 0


def _live_overrides(g: GameState, data: dict, comp: dict, ids: dict) -> None:
    """Live summaries carry a richer `situation` and current possession; prefer them."""
    sit = data.get("situation") or {}
    s = g.situation
    if g.league in GRIDIRON and sit:
        down = _int(sit.get("down"))
        ytg = _int(sit.get("yardsToEndzone") or (100 - _int(sit.get("yardLine")) if _int(sit.get("yardLine")) else None))
        if down and down > 0:
            s.down, s.distance = down, _int(sit.get("distance"))
            if ytg and ytg > 0:
                s.yards_to_goal = ytg
            s.goal_to_go = s.distance is not None and s.yards_to_goal is not None and s.distance >= s.yards_to_goal
        s.timeouts_home = _int(sit.get("homeTimeouts"))
        s.timeouts_away = _int(sit.get("awayTimeouts"))
    for c in comp.get("competitors") or []:
        if c.get("possession") is True:
            s.possession = ids.get(str(_get(c, "team", "id") or ""), s.possession)
    status = comp.get("status") or {}
    clock = _clock_s(status.get("displayClock"))
    if clock is not None and g.league != League.MLB and g.phase == Phase.LIVE:
        g.clock_s = clock
    detail = (_get(status, "type", "detail") or "").lower()
    if "halftime" in detail:
        g.stoppage = Stoppage.HALFTIME
    elif "end of" in detail or "intermission" in detail:
        g.stoppage = Stoppage.END_PERIOD
