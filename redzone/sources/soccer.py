"""Soccer from ESPN's free site API (Premier League, Champions League, MLS, ...), one League.SOCCER.

    scoreboard: site.api.espn.com/apis/site/v2/sports/soccer/{competition}/scoreboard
    summary:    .../soccer/{competition}/summary?event={id}   (key events + minute-by-minute commentary)

Competitions are ESPN slugs (eng.1 = Premier League, uefa.champions, usa.1 = MLS); each game keeps
its slug in `g.competition`, because the summary URL needs it.

Soccer's clock counts UP (83'); the rest of RedZone reads `clock_s` as time LEFT in the period, so
we store that (45:00 per half, 15:00 per extra-time period, 0 in stoppage time) and keep the match
minute in `situation.minute` / `situation.added`.

Plays come from the scoreboard's `details` and the summary's `keyEvents` (goals, cards, penalties),
with the same ids from both. A penalty that has been AWARDED but not yet taken is read from the
commentary: the kick is usually a minute or two away, which is enough time to switch and see it live.

Field names follow ESPN's usual soccer responses but were NOT checked against a live response from
this sandbox (ESPN is blocked here). Every lookup is defensive.
"""
from __future__ import annotations

import re
import unicodedata

from redzone.models import GameState, League, Phase, Play, Stoppage
from redzone.sources.espn import BASE, _broadcasts, _float, _get, _int, _phase, _team, _ts, _venue

NAMES = {"eng.1": "Premier League", "uefa.champions": "Champions League", "usa.1": "MLS",
         "esp.1": "LaLiga", "ger.1": "Bundesliga", "ita.1": "Serie A", "fra.1": "Ligue 1",
         "uefa.europa": "Europa League", "eng.fa": "FA Cup", "eng.league_cup": "Carabao Cup"}
PERIOD_END_S = {1: 2700, 2: 5400, 3: 6300, 4: 7200}   # elapsed seconds at the end of each period


def scoreboard_url(comp: str, date: str | None = None) -> str:
    return f"{BASE}/soccer/{comp}/scoreboard" + (f"?dates={date}" if date else "")


def summary_url(comp: str, event_id: str) -> str:
    return f"{BASE}/soccer/{comp}/summary?event={event_id}"


def norm(name: str) -> str:
    """'Martin Ødegaard' -> 'martin odegaard' (for matching names across feeds)."""
    s = unicodedata.normalize("NFKD", name or "").replace("ø", "o").replace("Ø", "O").replace("ß", "ss")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z ]", "", s.lower().replace("-", " ")).strip()


MINUTE = re.compile(r"(\d+)'?\s*(?:\+\s*(\d+))?")


def minute_of(display: str | None) -> tuple[int | None, int | None]:
    m = MINUTE.match((display or "").strip())
    if not m:
        return None, None
    return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)


def _clock(g: GameState, status: dict) -> None:
    disp = status.get("displayClock") or _get(status, "type", "shortDetail") or ""
    g.situation.minute, g.situation.added = minute_of(disp)
    elapsed = _float(status.get("clock"))
    if elapsed is None and g.situation.minute is not None:
        elapsed = (g.situation.minute + (g.situation.added or 0)) * 60.0
    per = g.period or 0
    if g.phase == Phase.LIVE and elapsed is not None and per in PERIOD_END_S:
        g.clock_s = max(0.0, PERIOD_END_S[per] - elapsed)
    name = str(_get(status, "type", "name") or "").upper()
    detail = str(_get(status, "type", "detail") or "").lower()
    if "HALFTIME" in name or detail == "halftime" or detail == "ht":
        g.stoppage = Stoppage.HALFTIME
    elif "END_OF_REGULATION" in name or "END_OF_EXTRATIME" in name or "end of regular" in detail:
        g.stoppage = Stoppage.END_PERIOD
    elif g.phase == Phase.LIVE:
        g.stoppage = Stoppage.NONE
    if per >= 5 or "SHOOTOUT" in name or "penalties" in detail:
        g.period_type = "SO"
    elif per >= 3:
        g.period_type = "OT"


def _event_kind(t: dict, e: dict) -> str:
    text = " ".join(str(x) for x in (_get(t, "text"), _get(t, "type"), _get(t, "name")) if x).lower()
    if e.get("shootout"):
        return "shootout"
    if e.get("ownGoal") or "own goal" in text or "own-goal" in text:
        return "own_goal"
    if (e.get("penaltyKick") and e.get("scoringPlay")) or ("penalty" in text and "scored" in text):
        return "penalty_goal"
    if "penalty" in text and ("miss" in text or "saved" in text):
        return "penalty_missed"
    if e.get("scoringPlay") or text.strip() == "goal" or text.startswith("goal"):
        return "goal"
    if e.get("redCard") or "red card" in text or "red-card" in text:
        return "red_card"
    if e.get("yellowCard") or "yellow card" in text or "yellow-card" in text:
        return "yellow_card"
    if "substitution" in text:
        return "substitution"
    return ""


def _who(e: dict) -> list[dict]:
    """[{id, name}], scorer first (then the assist)."""
    out = []
    for a in (e.get("athletesInvolved") or []) + [p.get("athlete") or {} for p in e.get("participants") or []]:
        aid = str(a.get("id") or "")
        if aid and all(x["id"] != aid for x in out):
            out.append({"id": aid, "name": a.get("displayName") or a.get("fullName") or a.get("shortName") or ""})
    return out


def event_play(g: GameState, e: dict, ids: dict[str, str], now: float | None = None) -> Play | None:
    kind = _event_kind(e.get("type") or {}, e)
    if not kind or kind in ("substitution", "shootout"):
        return None
    clk = _get(e, "clock", "displayValue") or ""
    sec = _int(_get(e, "clock", "value"))
    who = _who(e)
    team = ids.get(str(_get(e, "team", "id") or ""), "") or _get(e, "team", "abbreviation") or ""
    if not team:
        nm = norm(_get(e, "team", "displayName") or "")
        team = next((t.abbr for t in (g.home, g.away) if nm and nm == norm(t.name)), "")
    pid = f"{g.game_id}:{kind}:{sec if sec is not None else clk}:{who[0]['id'] if who else team}"
    name = who[0]["name"] if who else ""
    what = {"goal": "goal", "penalty_goal": "penalty goal", "own_goal": "own goal", "red_card": "red card",
            "yellow_card": "yellow card", "penalty_missed": "penalty missed"}[kind]
    assist = f" (assist {who[1]['name']})" if kind == "goal" and len(who) > 1 else ""
    text = f"{clk} {name} {what}{assist} — {team}".replace("  ", " ").strip()
    wall = _ts(e.get("wallclock"))
    p = Play(id=pid, text=text, kind="goal" if kind in ("goal", "penalty_goal", "own_goal") else kind,
             scoring=kind in ("goal", "penalty_goal", "own_goal"), wallclock=wall, seen_at=wall or now,
             source="espn_soccer", athletes=[w["id"] for w in who], names=[w["name"] for w in who],
             detail=kind, team=team)
    return p


def _cards(g: GameState) -> None:
    reds: dict[str, int] = {}
    for p in g.recent_plays:
        if getattr(p, "detail", "") == "red_card" and getattr(p, "team", ""):
            reds[p.team] = reds.get(p.team, 0) + 1
    h, a = reds.get(g.home.abbr, 0), reds.get(g.away.abbr, 0)
    g.situation.men_down = g.home.abbr if h > a else g.away.abbr if a > h else None


def _base(comp_key: str, comp: dict, eid: str) -> GameState | None:
    comps = comp.get("competitors") or []
    home = next((c for c in comps if c.get("homeAway") == "home"), None)
    away = next((c for c in comps if c.get("homeAway") == "away"), None)
    if not home or not away or not eid:
        return None
    g = GameState(league=League.SOCCER, game_id=str(eid), home=_team(League.SOCCER, home),
                  away=_team(League.SOCCER, away))
    # ESPN soccer records read W-D-L; Team keeps (wins, losses, ties).
    for t in (g.home, g.away):
        if t.losses is not None and t.ties is not None:
            t.losses, t.ties = t.ties, t.losses
    g.competition = comp_key
    g.round_name = NAMES.get(comp_key, comp_key)
    note = _get(comp, "notes", 0, "headline") or ""
    if note:
        g.round_name += f" · {note}"
    return g


def parse_scoreboard(comp_key: str, data: dict, now: float | None = None) -> list[GameState]:
    out = []
    for ev in _get(data, "events") or []:
        try:
            comp = _get(ev, "competitions", 0) or {}
            g = _base(comp_key, comp, ev.get("id"))
            if g is None:
                continue
            status = comp.get("status") or ev.get("status") or {}
            g.phase = _phase(_get(status, "type", "state"))
            g.period = _int(status.get("period")) or None
            g.status_text = _get(status, "type", "shortDetail") or _get(status, "type", "detail") or ""
            g.start_time = _ts(ev.get("date"))
            g.venue = _get(comp, "venue", "fullName") or ""
            g.venue_info = _venue(League.SOCCER, comp.get("venue"))
            g.broadcasts, g.national_tv = _broadcasts(comp)
            odds = _get(comp, "odds", 0) or {}
            if odds.get("details"):
                g.odds_text = odds["details"]
            _clock(g, status)
            ids = {g.home.id: g.home.abbr, g.away.id: g.away.abbr}
            plays = [p for p in (event_play(g, e, ids, now) for e in comp.get("details") or []) if p]
            g.recent_plays = plays[-12:]
            g.last_play = plays[-1] if plays else None
            _cards(g)
            out.append(g)
        except Exception:   # one odd match never sinks the rest
            continue
    return out


AWARD = re.compile(r"^penalty\s+(?!conceded|saved|missed)([^.]+)\.|penalty (?:awarded|given) to ([^.]+)|var decision:\s*penalty\s+([^.]+)", re.I)
OUTCOME = re.compile(r"\bgoal!|penalty (?:saved|missed)|misses the penalty|saved by|hits the (?:bar|post)|"
                     r"var decision:\s*no penalty|penalty overturned|converts the penalty", re.I)
PENALTY_WINDOW_S = 240.0


def penalty_pending(g: GameState, commentary: list[dict]) -> str | None:
    """The team about to take a penalty, if one was awarded and not yet taken (by match time)."""
    items = sorted((c for c in commentary or [] if isinstance(c, dict)),
                   key=lambda c: (_int(c.get("sequence")) or 0, _float(_get(c, "time", "value")) or 0))
    for i in range(len(items) - 1, -1, -1):
        text = str(items[i].get("text") or "")
        m = AWARD.search(text)
        if not m:
            continue
        if any(OUTCOME.search(str(x.get("text") or "")) for x in items[i + 1:]):
            return None
        t = _float(_get(items[i], "time", "value"))
        if t is not None and g.situation.minute is not None:
            now_s = (g.situation.minute + (g.situation.added or 0)) * 60.0
            if t < 200 and now_s > 200:
                t *= 60.0          # some feeds give the minute, not seconds
            if now_s - t > PENALTY_WINDOW_S:
                return None
        who = norm(next(x for x in m.groups() if x))
        for team in (g.home, g.away):
            if who and (who == norm(team.name) or who in norm(team.name) or norm(team.name) in who
                        or who == team.abbr.lower()):
                return team.abbr
        continue   # couldn't tell whose penalty: look further back
    return None


VAR_CHECK = re.compile(r"\bVAR\b", re.I)
VAR_DONE = re.compile(r"var decision|decision (?:stands|overturned)|goal (?:confirmed|awarded|disallowed)|"
                      r"penalty (?:confirmed|cancelled|overturned)|no penalty|no red card|play resumes", re.I)
VAR_WINDOW_S = 150.0


def var_check(g: GameState, commentary: list[dict]) -> str | None:
    """A VAR check under way (the latest commentary line is about VAR, with no decision yet, in the last
    couple of minutes of match time): what it's about, or None. "" when it doesn't say."""
    items = sorted((c for c in commentary or [] if isinstance(c, dict)),
                   key=lambda c: (_int(c.get("sequence")) or 0, _float(_get(c, "time", "value")) or 0))
    if not items:
        return None
    last = items[-1]
    text = str(last.get("text") or "")
    if not VAR_CHECK.search(text) or VAR_DONE.search(text):
        return None
    t = _float(_get(last, "time", "value"))
    if t is not None and g.situation.minute is not None:
        now_s = (g.situation.minute + (g.situation.added or 0)) * 60.0
        if t < 200 and now_s > 200:
            t *= 60.0
        if now_s - t > VAR_WINDOW_S:
            return None
    low = text.lower()
    return next((w for w in ("penalty", "red card", "offside", "goal") if w in low), "")


def parse_summary(comp_key: str, data: dict, now: float | None = None) -> GameState | None:
    comp = _get(data, "header", "competitions", 0) or {}
    g = _base(comp_key, comp, comp.get("id") or _get(data, "header", "id"))
    if g is None:
        return None
    status = comp.get("status") or {}
    g.phase = _phase(_get(status, "type", "state"))
    g.period = _int(status.get("period")) or None
    g.status_text = _get(status, "type", "shortDetail") or ""
    g.broadcasts, g.national_tv = _broadcasts(comp)
    g.start_time = _ts(comp.get("date"))
    _clock(g, status)
    ids = {g.home.id: g.home.abbr, g.away.id: g.away.abbr}
    plays = [p for p in (event_play(g, e, ids, now) for e in data.get("keyEvents") or []) if p]
    g.recent_plays = plays[-12:]
    g.last_play = plays[-1] if plays else None
    _cards(g)
    if g.phase == Phase.LIVE:
        g.situation.penalty_for = penalty_pending(g, data.get("commentary") or [])
        g.situation.var_check = var_check(g, data.get("commentary") or [])
    g.venue_info = _venue(League.SOCCER, _get(data, "gameInfo", "venue"))
    g.venue = g.venue_info.get("name", "")
    return g
