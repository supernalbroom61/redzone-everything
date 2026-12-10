"""Everything you follow, in one place: teams in every sport and players (NFL, college football, golf,
Premier League). The phone's Follow tab lists, searches and toggles them here; each kind is stored
where the rest of the app already reads it:

  team                  teams.<league>             ESPN abbreviations
  player, nfl           fantasy.follow.players     Sleeper player ids
  player, ncaaf         ncaaf.players              "espn id|Name|TEAM|POS"
  player, nba / nhl     nba.players / nhl.players  "espn id|Name|TEAM|POS" (outside fantasy)
  player, golf          golf.players               "espn id|Name"
  player, soccer        fantasy.fpl.players        FPL player ids
"""
from __future__ import annotations

import asyncio
import logging

from redzone.models import League

log = logging.getLogger(__name__)

NAMES = {"nfl": "NFL", "nba": "NBA", "nhl": "NHL", "mlb": "MLB", "ncaaf": "College Football",
         "ncaam": "Men's NCAA", "ncaaw": "Women's NCAA", "soccer": "Soccer", "golf": "Golf"}
TEAM_LEAGUES = [lg.value for lg in League if lg != League.GOLF]
PLAYER_KEYS = {"nfl": "fantasy.follow.players", "ncaaf": "ncaaf.players", "golf": "golf.players",
               "soccer": "fantasy.fpl.players", "nba": "nba.players", "nhl": "nhl.players"}
ROSTER_KEYS = ("ncaaf", "nba", "nhl")   # stored as "id|Name|TEAM|POS"


def _split(x, n: int) -> list[str]:
    return (str(x).split("|") + [""] * n)[:n]


def _team_names(e) -> dict[tuple[str, str], str]:
    out = {}
    for g in e.merger.games.values():
        for t in (g.home, g.away):
            if t.abbr:
                out[(g.league.value, t.abbr)] = t.name or t.abbr
    return out


def following(e) -> list[dict]:
    """Every team and player you follow, sport by sport."""
    c = e.cfg
    names = _team_names(e)
    out = []
    for lg in TEAM_LEAGUES:
        for abbr in c.get(f"teams.{lg}") or []:
            out.append({"kind": "team", "league": lg, "id": abbr, "name": names.get((lg, abbr), abbr),
                        "sub": f"{NAMES[lg]} team"})
    pd = e.player_dir or {}
    for pid in c.get("fantasy.follow.players") or []:
        p = pd.get(str(pid)) or {}
        out.append({"kind": "player", "league": "nfl", "id": str(pid), "name": p.get("name") or f"Player {pid}",
                    "sub": " · ".join(x for x in (p.get("pos"), p.get("team"), "NFL") if x)})
    for lg in ROSTER_KEYS:
        for x in c.get(f"{lg}.players") or []:
            pid, name, team, pos = _split(x, 4)
            out.append({"kind": "player", "league": lg, "id": pid, "name": name or pid, "team": team, "pos": pos,
                        "sub": " · ".join(v for v in (pos, team, NAMES[lg]) if v)})
    for x in c.get("golf.players") or []:
        pid, name = _split(x, 2)
        out.append({"kind": "player", "league": "golf", "id": pid, "name": name or pid, "sub": "Golf"})
    fd = e.fpl_dir or {}
    for pid in c.get("fantasy.fpl.players") or []:
        p = fd.get(str(pid))
        out.append({"kind": "player", "league": "soccer", "id": str(pid), "name": p.name if p else f"Player {pid}",
                    "sub": " · ".join(v for v in ((p.pos, p.team) if p else ()) if v) + " · Premier League"})
    return out


def _followed_ids(e) -> set[tuple]:
    return {(x["kind"], x["league"], x["id"]) for x in following(e)}


async def search(e, q: str, limit: int = 30, league: str = "") -> list[dict]:
    """Teams and players matching q, across every sport (best first); league narrows it to one sport
    ("ncaa" means both college basketball tournaments)."""
    q = " ".join((q or "").lower().split())
    if len(q) < 2:
        return []
    mine = _followed_ids(e)
    out: list[dict] = []

    async def teams():
        try:
            d = await e.teams()
        except Exception:
            log.exception("teams directory failed")
            return []
        res = []
        for lg, rows in (d or {}).items():
            for t in rows or []:
                name, abbr = (t.get("name") or ""), (t.get("abbr") or "")
                if q in name.lower() or q == abbr.lower() or q in (t.get("short") or "").lower():
                    res.append({"kind": "team", "league": lg, "id": abbr, "name": name or abbr, "team": abbr,
                                "sub": f"{NAMES.get(lg, lg)} team", "logo": t.get("logo") or "",
                                "color": t.get("color") or "", "rank": 0 if name.lower().startswith(q) else 1})
        return res

    async def nfl():
        from redzone.fantasy import sleeper
        try:
            pd = e.player_dir or await e.load_player_dir()
        except Exception:
            return []
        return [{"kind": "player", "league": "nfl", "id": p["id"], "name": p["name"], "team": p["team"],
                 "pos": p["pos"], "sub": f"{p['pos']} · {p['team']} · NFL", "rank": 1}
                for p in sleeper.search(pd or {}, q, 8)]

    async def college():
        if len(q) < 3:
            return []
        try:
            rows = await e.ncaaf_players(q, 8)
        except Exception:
            return []
        return [{"kind": "player", "league": "ncaaf", "id": p["id"], "name": p["name"], "team": p["team"],
                 "pos": p["pos"], "sub": " · ".join(v for v in (p["pos"], p["team"], "College Football") if v),
                 "rank": 1} for p in rows]

    async def pros(lg):
        if len(q) < 3 or (league and league != lg):
            return []
        try:
            rows = await e.pro_players(lg, q, 8)
        except Exception:
            return []
        return [{"kind": "player", "league": lg, "id": p["id"], "name": p["name"], "team": p["team"],
                 "pos": p["pos"], "sub": " · ".join(v for v in (p["pos"], p["team"], NAMES[lg]) if v),
                 "rank": 1} for p in rows]

    async def golfers():
        return [{"kind": "player", "league": "golf", "id": p["id"], "name": p["name"], "team": "", "pos": "",
                 "sub": " · ".join(v for v in ("Golf", p.get("event")) if v), "rank": 1}
                for p in e.golf_players(q, 8)]

    async def fpl_players():
        from redzone.fantasy import fpl
        try:
            if await e.load_fpl_dir() is None:
                return []
        except Exception:
            return []
        return [{"kind": "player", "league": "soccer", "id": p["id"], "name": p["name"], "team": p["team"],
                 "pos": p["pos"], "sub": f"{p['pos']} · {p['team']} · Premier League", "rank": 1}
                for p in fpl.search(e.fpl_dir or {}, q, 8)]

    want = {"ncaa": {"ncaam", "ncaaw"}}.get(league, {league}) if league else None
    jobs = [teams(), pros("nba"), pros("nhl")]
    if not want or "nfl" in want:
        jobs.append(nfl())
    if not want or "ncaaf" in want:
        jobs.append(college())
    if not want or "golf" in want:
        jobs.append(golfers())
    if not want or "soccer" in want:
        jobs.append(fpl_players())
    for chunk in await asyncio.gather(*jobs, return_exceptions=True):
        if isinstance(chunk, list):
            out += [r for r in chunk if not want or r["league"] in want]
    for r in out:
        r["following"] = (r["kind"], r["league"], r["id"]) in mine
        if r["name"].lower().startswith(q):
            r["rank"] = 0
    out.sort(key=lambda r: (r.pop("rank", 1), r["kind"] != "team", r["name"]))
    return out[:limit]


def set_follow(e, item: dict, on: bool) -> str:
    """Follow or unfollow one team or player. Returns a message for the phone; raises ValueError."""
    kind, lg, pid = str(item.get("kind") or ""), str(item.get("league") or ""), str(item.get("id") or "").strip()
    name = str(item.get("name") or pid).replace("|", " ").strip()
    if not pid:
        raise ValueError("Nothing to follow")
    c = e.cfg
    if kind == "team":
        if lg not in TEAM_LEAGUES:
            raise ValueError(f"Unknown league {lg!r}")
        cur = [x for x in (c.get(f"teams.{lg}") or []) if x != pid]
        c.update({"teams": {lg: cur + [pid] if on else cur}})
    elif kind == "player" and lg in PLAYER_KEYS:
        path = PLAYER_KEYS[lg]
        cur = [str(x) for x in c.get(path) or []]
        keep = [x for x in cur if x.split("|", 1)[0] != pid]
        if on:
            team = str(item.get("team") or "").replace("|", " ")
            pos = str(item.get("pos") or "").replace("|", " ")
            keep.append(f"{pid}|{name}|{team}|{pos}" if lg in ROSTER_KEYS else f"{pid}|{name}" if lg == "golf" else pid)
        head, _, leaf = path.rpartition(".")
        change: dict = {leaf: keep}
        for part in reversed(head.split(".")):
            change = {part: change}
        c.update(change)
    else:
        raise ValueError("Can't follow that")
    if lg in ("nfl", "soccer") and kind == "player":
        e.refresh_fantasy()
    return f"Following {name}" if on else f"Stopped following {name}"


def clear(e, leagues: list[str]) -> str:
    """Deselect all: stop following every team and player in these sports ("ncaa" = both tournaments)."""
    want = set()
    for lg in leagues:
        want |= {"ncaam", "ncaaw"} if lg == "ncaa" else {str(lg)}
    teams = {lg: [] for lg in want if lg in TEAM_LEAGUES}
    change: dict = {"teams": teams} if teams else {}
    for lg in want & set(PLAYER_KEYS):
        node = change
        parts = PLAYER_KEYS[lg].split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = []
    if not change:
        raise ValueError("Nothing to clear")
    e.cfg.update(change)
    if want & {"nfl", "soccer"}:
        e.refresh_fantasy()
    return "Cleared: following nobody there now"
