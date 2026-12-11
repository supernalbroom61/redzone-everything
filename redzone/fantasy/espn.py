"""ESPN Fantasy Football, Basketball and Hockey: your matchup's starters (who to follow) and the live score.

Setup (one time, ~5 minutes):
  1. Settings → Fantasy: paste your league ID (the number in your league's URL: ...leagueId=12345).
  2. Private league only: on fantasy.espn.com in your browser, copy the cookies `espn_s2` and `SWID`
     into .env as ESPN_S2=... and ESPN_SWID={...}. They never leave your Mac.

Uses ESPN's unofficial fantasy API (the same one the espn-api project uses). Read-only.
"""
from __future__ import annotations

import logging
import time

import httpx

from redzone.tv import _env

from redzone.fantasy import Matchup, Starter

log = logging.getLogger(__name__)
API = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/{game}/seasons/{season}/segments/0/leagues/{league}"
GAME = {"nfl": "ffl", "nba": "fba", "nhl": "fhl"}
PRO_TEAM = {1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GB", 10: "TEN",
            11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA", 16: "MIN", 17: "NE", 18: "NO", 19: "NYG",
            20: "NYJ", 21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB", 28: "WSH",
            29: "CAR", 30: "JAX", 33: "BAL", 34: "HOU"}
POSITION = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "D/ST"}
BENCH_SLOTS = {20, 21}  # bench, IR
# Basketball and hockey: pro-team ids are ESPN's own team ids (kept with each starter for matching).
NBA_TEAM = {1: "ATL", 2: "BOS", 3: "NO", 4: "CHI", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GS", 10: "HOU",
            11: "IND", 12: "LAC", 13: "LAL", 14: "MIA", 15: "MIL", 16: "MIN", 17: "BKN", 18: "NY", 19: "ORL",
            20: "PHI", 21: "PHX", 22: "POR", 23: "SAC", 24: "SA", 25: "OKC", 26: "UTAH", 27: "WSH", 28: "TOR",
            29: "MEM", 30: "CHA"}
NHL_TEAM = {1: "BOS", 2: "BUF", 3: "CGY", 4: "CHI", 5: "DET", 6: "EDM", 7: "CAR", 8: "LA", 9: "DAL", 10: "MTL",
            11: "NJ", 12: "NYI", 13: "NYR", 14: "OTT", 15: "PHI", 16: "PIT", 17: "COL", 18: "SJ", 19: "STL",
            20: "TB", 21: "TOR", 22: "VAN", 23: "WSH", 25: "ANA", 26: "FLA", 27: "NSH", 28: "WPG", 29: "CBJ",
            30: "MIN", 37: "VGK", 124292: "SEA", 129764: "UTAH"}
SPORTS = {
    "nfl": (PRO_TEAM, POSITION, BENCH_SLOTS),
    "nba": (NBA_TEAM, {1: "PG", 2: "SG", 3: "SF", 4: "PF", 5: "C"}, {12, 13}),
    "nhl": (NHL_TEAM, {1: "C", 2: "LW", 3: "RW", 4: "D", 5: "G"}, {7, 8}),
}


def season_for(sport: str, today=None) -> int:
    """ESPN names basketball and hockey seasons by the year they end (2026-27 is 2027)."""
    import datetime as _dt
    d = today or _dt.date.today()
    return d.year + 1 if d.month >= 8 else d.year


async def fetch(client: httpx.AsyncClient, league_id: str, season: int, team_id: int | None = None,
                sport: str = "nfl") -> Matchup:
    m = Matchup(fetched=time.time())
    cookies = {}
    if _env("ESPN_S2") and _env("ESPN_SWID"):
        cookies = {"espn_s2": _env("ESPN_S2"), "SWID": _env("ESPN_SWID")}
    try:
        r = await client.get(API.format(game=GAME[sport], season=season, league=league_id),
                             params=[("view", "mTeam"), ("view", "mRoster"), ("view", "mMatchupScore"),
                                     ("view", "mStatus")], cookies=cookies, timeout=10)
    except httpx.HTTPError as e:
        m.error = f"fantasy unreachable: {e}"
        return m
    if r.status_code in (401, 403):
        m.error = "private ESPN league: add your ESPN sign-in in Setup → Fantasy"
        return m
    if r.status_code != 200:
        m.error = f"fantasy HTTP {r.status_code}"
        return m
    try:
        d = r.json()
    except ValueError:
        m.error = "fantasy returned something that isn't JSON"
        return m
    m = parse(d, team_id, (_env("ESPN_SWID") or "").upper(), sport)
    m.provider = "espn"
    m.league = (d.get("settings") or {}).get("name") or f"ESPN {sport.upper()} {league_id}"
    m.key = f"espn:{league_id}" if sport == "nfl" else f"espn-{sport}:{league_id}"
    for st in m.starters:
        st.league = m.league
    return m


def parse(d: dict, team_id: int | None, swid: str, sport: str = "nfl") -> Matchup:
    pro, positions, bench = SPORTS[sport]
    m = Matchup(fetched=time.time())
    teams = {t.get("id"): t for t in d.get("teams") or []}
    me = teams.get(team_id) if team_id else None
    if me is None and swid:
        me = next((t for t in teams.values() if swid in [o.upper() for o in t.get("owners") or []]), None)
    if me is None:
        m.error = "couldn't tell which team is yours — set fantasy.team_id in Settings"
        return m
    period = (d.get("status") or {}).get("currentMatchupPeriod") or d.get("scoringPeriodId")
    game = next((g for g in d.get("schedule") or [] if g.get("matchupPeriodId") == period and
                 me["id"] in (g.get("home", {}).get("teamId"), g.get("away", {}).get("teamId"))), None)
    opp = None
    if game:
        my_side, opp_side = ("home", "away") if game.get("home", {}).get("teamId") == me["id"] else ("away", "home")
        opp = teams.get(game.get(opp_side, {}).get("teamId"))
        m.my_points = _pts(game.get(my_side, {}))
        m.opp_points = _pts(game.get(opp_side, {}))
    m.me = _name(me)
    m.opponent = _name(opp) if opp else ""
    for team, mine in ((me, True), (opp, False)):
        for e in ((team or {}).get("roster") or {}).get("entries") or []:
            if e.get("lineupSlotId") in bench:
                continue
            p = (e.get("playerPoolEntry") or {}).get("player") or {}
            abbr = pro.get(p.get("proTeamId"))
            if abbr:
                # ESPN fantasy player ids are ESPN athlete ids.
                st = Starter(p.get("fullName") or "", positions.get(p.get("defaultPositionId"), ""),
                             abbr, mine, str(p.get("id") or "") if (p.get("id") or 0) > 0 else "",
                             sport=sport, team_id="" if sport == "nfl" else str(p.get("proTeamId")))
                st.points, st.proj = _week_stats(p, d.get("scoringPeriodId"))
                m.starters.append(st)
    return m


def _week_stats(p: dict, period) -> tuple[float | None, float | None]:
    """(points so far, projected) for this scoring period: ESPN stat rows, source 0 = actual, 1 = projected."""
    pts = proj = None
    for row in p.get("stats") or []:
        if period is not None and row.get("scoringPeriodId") != period:
            continue
        try:
            v = round(float(row.get("appliedTotal")), 2)
        except (TypeError, ValueError):
            continue
        if row.get("statSourceId") == 0:
            pts = v
        elif row.get("statSourceId") == 1:
            proj = v
    return pts, proj


def _pts(side: dict) -> float | None:
    v = side.get("totalPointsLive", side.get("totalPoints"))
    try:
        return round(float(v), 1)
    except (TypeError, ValueError):
        return None


def _name(t: dict) -> str:
    return t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip() or t.get("abbrev", "")
