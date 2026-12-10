"""Fantasy Premier League (fantasy.premierleague.com): follow your squad from match to match.

Read-only and public: your team id is the number in your team's web address
(fantasy.premierleague.com/entry/<id>/event/<gameweek>); no password.

    bootstrap-static/                 every player (id, names, club, position) and the gameweeks
    entry/<id>/                       manager and team name, current gameweek
    entry/<id>/event/<gw>/picks/      your 15: position (12-15 = bench), multiplier (captain 2, triple captain 3)
    event/<gw>/live/                  live FPL points per player

FPL and ESPN share no player ids, so a play is matched to your players by NAME (accents and order
ignored) and CLUB. FPL's data is unofficial, like ESPN's: fine for personal use, not licensed for a
paid product.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from redzone.models import GameState, League, Phase
from redzone.sources.soccer import norm

BASE = "https://fantasy.premierleague.com/api"
POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
# FPL club short names -> ESPN abbreviations that may be used for the same club.
ALIASES = {"MCI": {"MCI", "MNC"}, "MUN": {"MUN", "MAN"}, "NFO": {"NFO", "NOT"}, "BHA": {"BHA", "BRI"},
           "WHU": {"WHU", "WHM"}, "TOT": {"TOT"}, "WOL": {"WOL"}, "LEE": {"LEE"}, "SUN": {"SUN"},
           "BUR": {"BUR"}, "AVL": {"AVL"}, "BOU": {"BOU"}, "BRE": {"BRE"}, "CRY": {"CRY"}, "EVE": {"EVE"},
           "FUL": {"FUL"}, "NEW": {"NEW"}, "LIV": {"LIV"}, "ARS": {"ARS"}, "CHE": {"CHE"},
           "IPS": {"IPS"}, "LEI": {"LEI"}, "SOU": {"SOU"}}


@dataclass
class FplPlayer:
    id: str
    name: str            # "Mohamed Salah"
    web_name: str        # "M.Salah"
    pos: str             # GKP / DEF / MID / FWD
    team: str            # FPL club short name ("LIV")
    team_name: str = ""  # "Liverpool"
    multiplier: int = 1  # 0 bench, 1, 2 captain, 3 triple captain
    captain: bool = False
    vice: bool = False
    bench: bool = False
    picked: bool = False  # you chose to follow this player (not in your squad, or extra)
    points: int | None = None

    def tokens(self) -> set[str]:
        return set(norm(self.name).split())


@dataclass
class Squad:
    manager: str = ""
    team_name: str = ""
    gameweek: int | None = None
    points: int | None = None
    players: list[FplPlayer] = field(default_factory=list)
    error: str = ""
    fetched: float = 0.0


def players_from(boot: dict) -> dict[str, FplPlayer]:
    teams = {t.get("id"): t for t in boot.get("teams") or []}
    out = {}
    for e in boot.get("elements") or []:
        t = teams.get(e.get("team")) or {}
        pid = str(e.get("id"))
        out[pid] = FplPlayer(pid, f"{e.get('first_name', '')} {e.get('second_name', '')}".strip(),
                             e.get("web_name") or "", POS.get(e.get("element_type"), ""),
                             t.get("short_name") or "", t.get("name") or "")
    return out


def current_gw(boot: dict) -> int | None:
    evs = boot.get("events") or []
    cur = next((e for e in evs if e.get("is_current")), None) or next((e for e in evs if e.get("is_next")), None)
    return cur.get("id") if cur else None


def squad_from(entry: dict, picks: dict, live: dict | None, directory: dict[str, FplPlayer], gw: int | None) -> Squad:
    pts = {str(x.get("id")): (x.get("stats") or {}).get("total_points") for x in (live or {}).get("elements") or []}
    s = Squad(manager=f"{entry.get('player_first_name', '')} {entry.get('player_last_name', '')}".strip(),
              team_name=entry.get("name") or "", gameweek=gw, fetched=time.time())
    total = 0
    for p in picks.get("picks") or []:
        base = directory.get(str(p.get("element")))
        if base is None:
            continue
        mult = int(p.get("multiplier") or 0)
        pl = FplPlayer(base.id, base.name, base.web_name, base.pos, base.team, base.team_name, mult,
                       bool(p.get("is_captain")), bool(p.get("is_vice_captain")), (p.get("position") or 0) > 11,
                       points=pts.get(base.id))
        if pl.points is not None:
            total += pl.points * mult
        s.players.append(pl)
    hits = (picks.get("entry_history") or {}).get("event_transfers_cost") or 0
    s.points = total - hits if pts else (picks.get("entry_history") or {}).get("points")
    return s


async def bootstrap(client) -> dict:
    r = await client.get(f"{BASE}/bootstrap-static/", timeout=20)
    r.raise_for_status()
    return r.json()


async def fetch(client, team_id: int, boot: dict) -> Squad:
    """Your squad for the current gameweek (or an error you can show on the phone)."""
    directory = players_from(boot)
    gw = current_gw(boot)
    try:
        er = await client.get(f"{BASE}/entry/{int(team_id)}/", timeout=15)
        if er.status_code == 404:
            return Squad(error=f"No FPL team {team_id} — check the number in your team's web address")
        er.raise_for_status()
        entry = er.json()
        gw = entry.get("current_event") or gw
        if not gw:
            return Squad(manager=entry.get("name") or "", error="The FPL season hasn't started yet")
        pr = await client.get(f"{BASE}/entry/{int(team_id)}/event/{gw}/picks/", timeout=15)
        pr.raise_for_status()
        lr = await client.get(f"{BASE}/event/{gw}/live/", timeout=15)
        live = lr.json() if lr.status_code == 200 else None
        return squad_from(entry, pr.json(), live, directory, gw)
    except Exception as e:   # network, FPL down for the gameweek update, ...
        return Squad(error=f"Couldn't load your FPL team ({type(e).__name__})")


def search(directory: dict[str, FplPlayer], q: str, limit: int = 20) -> list[dict]:
    q = norm(q)
    if len(q) < 2:
        return []
    hits = [p for p in directory.values() if q in norm(p.name) or q in norm(p.web_name)]
    hits.sort(key=lambda p: (not norm(p.web_name).startswith(q), p.web_name))
    return [{"id": p.id, "name": p.name, "pos": p.pos, "team": p.team} for p in hits[:limit]]


def with_picks(squad: Squad | None, directory: dict[str, FplPlayer], ids: list[str], bench: bool) -> Squad | None:
    """The players you follow: your squad's starters (and bench, if you like) plus any you picked."""
    if squad is None and not ids:
        return None
    base = squad or Squad()
    out = Squad(base.manager, base.team_name, base.gameweek, base.points, [], base.error, base.fetched)
    have = set()
    for p in base.players:
        if p.bench and not bench:
            continue
        out.players.append(p)
        have.add(p.id)
    for pid in ids:
        p = directory.get(str(pid))
        if p is not None and p.id not in have:
            out.players.append(FplPlayer(p.id, p.name, p.web_name, p.pos, p.team, p.team_name, picked=True))
            have.add(p.id)
        elif p is not None:
            i = next(i for i, x in enumerate(out.players) if x.id == p.id)
            x = out.players[i]
            out.players[i] = FplPlayer(x.id, x.name, x.web_name, x.pos, x.team, x.team_name, x.multiplier,
                                       x.captain, x.vice, x.bench, True, x.points)
    return out


# --- matching plays to your players ---------------------------------------------------------------

def club_in(p: FplPlayer, abbrs: set[str], names: set[str]) -> bool:
    if ALIASES.get(p.team, {p.team}) & abbrs:
        return True
    tn = norm(p.team_name)
    return bool(tn) and any(tn == n or tn in n or n in tn for n in names if n)


def match(p: FplPlayer, espn_name: str, club_ok: bool) -> bool:
    n = norm(espn_name)
    if not n:
        return False
    full = norm(p.name)
    if n == full:
        return True
    if not club_ok:
        return False
    toks = set(n.split())
    if toks and toks <= p.tokens():          # "Gabriel" vs "Gabriel dos Santos Magalhaes"
        return True
    last = n.split()[-1]
    web = norm(p.web_name.split(".")[-1])
    return bool(web) and last == web and (n.split()[0][0] == full[:1] or len(toks) == 1)


def _who(squad: Squad, g: GameState, name: str, team: str) -> FplPlayer | None:
    abbrs = {team} if team else {g.home.abbr, g.away.abbr}
    names = {norm(t.name) for t in (g.home, g.away) if not team or t.abbr == team}
    for p in squad.players:
        if match(p, name, club_in(p, abbrs, names)):
            return p
    return None


def _role(p: FplPlayer) -> str:
    if p.captain:
        return "captain" if p.multiplier < 3 else "triple captain"
    if p.picked and not p.multiplier:
        return "pick"
    return p.pos or "player"


def follow_labels(squad: Squad | None, g: GameState, cards: bool = True) -> dict[str, str]:
    """Play id -> "your captain Salah: goal" for plays by players you follow."""
    if squad is None or not squad.players or g.league != League.SOCCER:
        return {}
    out: dict[str, str] = {}
    for pl in g.recent_plays + ([g.last_play] if g.last_play else []):
        if pl.id in out or not pl.names:
            continue
        what = {"goal": "goal", "penalty_goal": "penalty goal", "own_goal": "own goal",
                "red_card": "red card", "yellow_card": "yellow card", "penalty_missed": "penalty missed"}.get(pl.detail)
        if not what or (not cards and pl.detail in ("yellow_card", "red_card")):
            continue
        bits = []
        scorer = _who(squad, g, pl.names[0], pl.team)
        if scorer:
            bits.append(f"your {_role(scorer)} {scorer.web_name or scorer.name}: {what}")
        if pl.detail == "goal" and len(pl.names) > 1:
            helper = _who(squad, g, pl.names[1], pl.team)
            if helper and helper is not scorer:
                bits.append(f"your {_role(helper)} {helper.web_name or helper.name}: assist")
        if bits:
            out[pl.id] = " · ".join(bits)
    return out


def in_match(squad: Squad | None, g: GameState) -> list[FplPlayer]:
    if squad is None or g.league != League.SOCCER:
        return []
    abbrs = {g.home.abbr, g.away.abbr}
    names = {norm(g.home.name), norm(g.away.name)}
    return [p for p in squad.players if club_in(p, abbrs, names)]


def boost(squad: Squad | None, g: GameState, per_player: float, cap: float) -> tuple[float, str] | None:
    """A live match with your FPL players in it: per player (captain double), capped."""
    if g.phase != Phase.LIVE:
        return None
    ps = in_match(squad, g)
    if not ps:
        return None
    pts = min(cap, sum(per_player * (2 if p.captain else 1) for p in ps))
    names = ", ".join(f"{p.web_name or p.name}{' (C)' if p.captain else ''}" for p in ps[:3])
    return pts, f"your FPL: {names}{' +' + str(len(ps) - 3) if len(ps) > 3 else ''}"
