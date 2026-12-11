"""Sleeper fantasy football and basketball: free public API, no login, no cookies.
(Sleeper has no fantasy hockey; NHL fantasy is ESPN only.)

Setup: Settings → Fantasy → Sleeper: your Sleeper username and the league id (the number in the league's
URL on sleeper.com, or leave it empty to follow every NFL league you're in this season).

Sleeper's player list (~5 MB) is fetched at most once a day and cached in data/sleeper_players.json;
it carries each player's ESPN athlete id, which is how a play-by-play line is matched to your roster.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import httpx

from redzone.fantasy import Matchup, Starter

log = logging.getLogger(__name__)
API = "https://api.sleeper.app/v1"
PLAYERS_CACHE = Path("data/sleeper_players.json")
PLAYERS_MAX_AGE_S = 24 * 3600
TEAM_FIX = {"WAS": "WSH", "JAC": "JAX", "LA": "LAR", "OAK": "LV", "SD": "LAC"}  # Sleeper -> ESPN abbr

_players: dict | None = None
_players_at = 0.0
_nba: dict | None = None
_nba_at = 0.0
NBA_POS = ("PG", "SG", "SF", "PF", "C", "G", "F")


def team_abbr(t: str | None) -> str:
    return TEAM_FIX.get(t or "", t or "")


async def _get(client: httpx.AsyncClient, path: str):
    r = await client.get(API + path, timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"Sleeper HTTP {r.status_code} for {path}")
    return r.json()


async def players(client: httpx.AsyncClient, cache: Path = PLAYERS_CACHE) -> dict:
    """player_id -> {name, pos, team, espn_id}, trimmed from Sleeper's full list and cached for a day."""
    global _players, _players_at
    now = time.time()
    if _players is not None and now - _players_at < PLAYERS_MAX_AGE_S:
        return _players
    if cache.exists() and now - cache.stat().st_mtime < PLAYERS_MAX_AGE_S:
        try:
            _players, _players_at = json.loads(cache.read_text()), cache.stat().st_mtime
            return _players
        except ValueError:
            pass
    try:
        raw = await _get(client, "/players/nfl")
    except Exception:
        if cache.exists():  # stale beats nothing
            _players, _players_at = json.loads(cache.read_text()), now
            return _players
        raise
    _players = trim_players(raw)
    _players_at = now
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(_players))
    except OSError:
        log.warning("couldn't cache Sleeper players")
    return _players


def trim_players(raw: dict) -> dict:
    out = {}
    for pid, p in (raw or {}).items():
        pos = p.get("position") or ""
        if pos == "DEF":
            out[pid] = {"name": f"{p.get('first_name', '')} {p.get('last_name', '')}".strip() or pid,
                        "pos": "D/ST", "team": team_abbr(p.get("team") or pid), "espn_id": ""}
            continue
        if pos not in ("QB", "RB", "WR", "TE", "K"):
            continue
        out[pid] = {"name": p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip(),
                    "pos": pos, "team": team_abbr(p.get("team")),
                    "espn_id": str(p.get("espn_id") or "")}
    return out


async def nba_players(client: httpx.AsyncClient, cache: Path = Path("data/sleeper_nba_players.json")) -> dict:
    """Sleeper's NBA player list, trimmed and cached for a day like the NFL one."""
    global _nba, _nba_at
    now = time.time()
    if _nba is not None and now - _nba_at < PLAYERS_MAX_AGE_S:
        return _nba
    if cache.exists() and now - cache.stat().st_mtime < PLAYERS_MAX_AGE_S:
        try:
            _nba, _nba_at = json.loads(cache.read_text()), cache.stat().st_mtime
            return _nba
        except ValueError:
            pass
    try:
        raw = await _get(client, "/players/nba")
    except Exception:
        if cache.exists():
            _nba, _nba_at = json.loads(cache.read_text()), now
            return _nba
        raise
    _nba, _nba_at = trim_nba(raw), now
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(_nba))
    except OSError:
        log.warning("couldn't cache Sleeper NBA players")
    return _nba


def trim_nba(raw: dict) -> dict:
    out = {}
    for pid, p in (raw or {}).items():
        pos = p.get("position") or next(iter(p.get("fantasy_positions") or []), "")
        if pos not in NBA_POS or not p.get("team"):
            continue
        out[pid] = {"name": p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip(),
                    "pos": pos, "team": p.get("team") or "", "espn_id": str(p.get("espn_id") or "")}
    return out


async def user_id(client: httpx.AsyncClient, username: str) -> str:
    u = await _get(client, f"/user/{username.strip()}")
    if not u or not u.get("user_id"):
        raise RuntimeError(f"no Sleeper user named {username!r}")
    return str(u["user_id"])


async def fetch(client: httpx.AsyncClient, username: str, league_id: str = "", sport: str = "nfl") -> list[Matchup]:
    """Your matchup in one league (league_id) or in every league of that sport you're in this season."""
    try:
        state = await _get(client, f"/state/{sport}")
        week = int(state.get("week") or state.get("display_week") or 1)
        season = str(state.get("league_season") or state.get("season") or "")
        uid = await user_id(client, username)
        if league_id:
            leagues = [await _get(client, f"/league/{league_id.strip()}")]
        else:
            leagues = await _get(client, f"/user/{uid}/leagues/{sport}/{season}") or []
        if sport != "nfl" and not leagues:
            return []    # no basketball leagues: nothing to say
        pmap = await (players(client) if sport == "nfl" else nba_players(client))
    except (httpx.HTTPError, RuntimeError, ValueError) as e:
        return [Matchup(fetched=time.time(), error=f"Sleeper {sport.upper()}: {e}", provider="sleeper")]
    out = []
    proj_cache: dict[str, dict[str, float]] = {}
    for lg in leagues:
        lid = str(lg.get("league_id") or "")
        try:
            rosters = await _get(client, f"/league/{lid}/rosters")
            users = await _get(client, f"/league/{lid}/users")
            matchups = await _get(client, f"/league/{lid}/matchups/{week}")
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            out.append(Matchup(fetched=time.time(), error=f"Sleeper league {lid}: {e}", provider="sleeper"))
            continue
        m = parse(rosters, users, matchups, uid, pmap)
        m.provider, m.league, m.key = "sleeper", lg.get("name") or f"Sleeper {lid}", f"sleeper:{lid}"
        if sport == "nfl" and m.starters:
            key = scoring_key(lg)
            if key not in proj_cache:
                proj_cache[key] = await projections(client, sport, season, week,
                                                    str(state.get("season_type") or "regular"), key)
            for s in m.starters:
                s.proj = proj_cache[key].get(s.sleeper_id)
        for s in m.starters:
            s.league = m.league
            s.sport = sport
        out.append(m)
    return out or [Matchup(fetched=time.time(), error="Sleeper: no NFL leagues this season", provider="sleeper")]


def parse(rosters: list, users: list, matchups: list, uid: str, pmap: dict) -> Matchup:
    m = Matchup(fetched=time.time())
    names = {}
    for u in users or []:
        names[str(u.get("user_id"))] = (u.get("metadata") or {}).get("team_name") or u.get("display_name") or ""
    mine = next((r for r in rosters or [] if str(r.get("owner_id")) == uid or
                 uid in [str(x) for x in r.get("co_owners") or []]), None)
    if mine is None:
        m.error = "Sleeper: you don't have a team in this league"
        return m
    by_roster = {r.get("roster_id"): r for r in rosters or []}
    me_mu = next((x for x in matchups or [] if x.get("roster_id") == mine.get("roster_id")), None)
    opp_mu = None
    if me_mu and me_mu.get("matchup_id") is not None:
        opp_mu = next((x for x in matchups if x.get("matchup_id") == me_mu["matchup_id"]
                       and x.get("roster_id") != mine.get("roster_id")), None)
    opp = by_roster.get(opp_mu.get("roster_id")) if opp_mu else None
    m.me = names.get(str(mine.get("owner_id")), "") or "You"
    m.opponent = names.get(str(opp.get("owner_id")), "") if opp else ""
    m.my_points = _pts(me_mu)
    m.opp_points = _pts(opp_mu)
    for roster, mu, is_mine in ((mine, me_mu, True), (opp, opp_mu, False)):
        if roster is None:
            continue
        starters = (mu or {}).get("starters") or roster.get("starters") or []
        pts = (mu or {}).get("players_points") or {}
        for pid in starters:
            p = pmap.get(str(pid))
            if not p or not p.get("team"):
                continue
            st = Starter(p["name"], p["pos"], p["team"], is_mine, p.get("espn_id", ""))
            st.points = _num(pts.get(str(pid)))
            st.sleeper_id = str(pid)
            m.starters.append(st)
    return m


def _num(v) -> float | None:
    try:
        return round(float(v), 2) if v is not None else None
    except (TypeError, ValueError):
        return None


def scoring_key(league: dict) -> str:
    """Which projection column matches the league's scoring: full PPR, half PPR or standard."""
    rec = (league.get("scoring_settings") or {}).get("rec", 1.0)
    try:
        rec = float(rec)
    except (TypeError, ValueError):
        rec = 1.0
    return "pts_ppr" if rec >= 0.75 else "pts_half_ppr" if rec >= 0.25 else "pts_std"


def parse_projections(data, key: str = "pts_ppr") -> dict[str, float]:
    """Sleeper projections (either shape it serves) -> player id -> projected points."""
    out: dict[str, float] = {}
    rows = data.items() if isinstance(data, dict) else ((str(r.get("player_id")), r.get("stats") or {})
                                                        for r in (data or []) if isinstance(r, dict))
    for pid, st in rows:
        if not isinstance(st, dict):
            continue
        v = st.get(key, st.get("pts_ppr", st.get("pts_half_ppr", st.get("pts_std"))))
        n = _num(v)
        if n is not None:
            out[str(pid)] = n
    return out


async def projections(client: httpx.AsyncClient, sport: str, season: str, week: int, season_type: str = "regular",
                      key: str = "pts_ppr") -> dict[str, float]:
    """This week's projected points per player. Unofficial endpoints; empty if Sleeper doesn't answer."""
    urls = [f"https://api.sleeper.com/projections/{sport}/{season}/{week}?season_type={season_type}",
            f"{API}/projections/{sport}/{season_type}/{season}/{week}"]
    for u in urls:
        try:
            r = await client.get(u, timeout=10)
            if r.status_code == 200:
                got = parse_projections(r.json(), key)
                if got:
                    return got
        except (httpx.HTTPError, ValueError):
            continue
    return {}


def _pts(mu: dict | None) -> float | None:
    if not mu or mu.get("points") is None:
        return None
    try:
        return round(float(mu["points"]), 1)
    except (TypeError, ValueError):
        return None


# --- any player, fantasy team or not ------------------------------------------------

def search(pmap: dict, q: str, limit: int = 12) -> list[dict]:
    """Players whose name matches q (best first): [{id, name, pos, team}]. Only players on an NFL team."""
    q = " ".join(q.lower().split())
    if len(q) < 2:
        return []
    hits = []
    for pid, p in pmap.items():
        if not p.get("team") or p.get("pos") == "D/ST":
            continue
        name = (p.get("name") or "").lower()
        last = name.split()[-1] if name else ""
        if name.startswith(q) or last.startswith(q):
            rank = 0
        elif q in name:
            rank = 1
        else:
            continue
        hits.append((rank, len(name), name, pid, p))
    hits.sort(key=lambda h: h[:3])
    return [{"id": pid, "name": p["name"], "pos": p["pos"], "team": p["team"]} for *_, pid, p in hits[:limit]]


def resolve(pmap: dict, ids: list[str]) -> list[Starter]:
    """Your picked players (Sleeper player ids) as followable Starters, with their current team."""
    out = []
    for pid in ids or []:
        p = pmap.get(str(pid))
        if p and p.get("team"):
            out.append(Starter(p["name"], p["pos"], p["team"], True, p.get("espn_id", ""), "your picks", True))
    return out
