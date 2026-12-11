"""Read a bet slip: the text of a sportsbook screenshot or a casino ticket -> bets Pulse can sweat.

How the text gets here:
  * iPhone: open the screenshot (or point the camera at a paper ticket), tap the Live Text button, Select All, Copy,
    and paste it into Pulse. No install, nothing leaves the phone except the text.
  * PC: upload the picture and, if the optional OCR package is installed (pip install rapidocr onnxruntime),
    the PC reads it (ocr_image below).

What it understands (DraftKings, FanDuel, BetMGM, Caesars, ESPN Bet, Fanatics and casino-cage tickets all print
roughly the same things, only laid out differently):
  spread      "Philadelphia Eagles -3.5 -110", "PHI -3.5", team on one line and "-3.5" on the next
  moneyline   "Eagles Moneyline +150", "WAS ML", "Commanders  +150" (a three-digit price alone)
  total       "Over 46.5", "U 221.5", "o46.5"
  prop        "Jalen Hurts Over 1.5 Passing TDs", "A.J. Brown Anytime Touchdown Scorer"
  money       "Wager $25.00", "Risk 110.00", "Stake", "To Win", "To Pay", "Payout", odds like -110 / +150
A parlay comes back as one leg per pick. Each leg is matched to one of today's games by team name, city or
abbreviation; a leg whose game can't be found is still returned (game_id None) so the phone can ask.
"""
from __future__ import annotations

import re

KIND_WORDS = {
    "spread": ("spread", "point spread", "handicap", "run line", "puck line", "runline", "puckline"),
    "moneyline": ("moneyline", "money line", " ml", "to win outright", "match winner", "winner"),
    "total": ("total", "over/under", "o/u", "total points", "total goals", "total runs"),
}
PROP_WORDS = ("yards", "yds", "receptions", "rec ", "passing", "rushing", "receiving", "touchdown", "td scorer",
              "anytime", "points", "pts", "rebounds", "reb", "assists", "ast", "threes", "3-pointers", "shots",
              "saves", "strikeouts", "hits", "home run", "goal scorer", "goals", "pra", "first basket", "sog")
TEAM_TOTAL_HINT = ("team total",)
MONEY = r"\$?\s*([0-9]{1,6}(?:,[0-9]{3})*(?:\.[0-9]{2})?)"
STAKE_RE = re.compile(r"\b(?:wager|stake|risk|bet amount|amount|wagered|total wager|total stake)\b\s*:?\s*" + MONEY, re.I)
WIN_RE = re.compile(r"\b(?:to win|potential win|win)\b\s*:?\s*" + MONEY, re.I)
PAY_RE = re.compile(r"\b(?:to pay|payout|potential payout|returns?|to return|total payout)\b\s*:?\s*" + MONEY, re.I)
TOTAL_RE = re.compile(r"(?<![a-z])(over|under|o|u)\s*([0-9]{1,3}(?:\.[05])?)(?![0-9])", re.I)
SIGNED_RE = re.compile(r"(?<![0-9a-z.])([+-−–])\s?([0-9]{1,4}(?:\.[05])?)(?![0-9])")
PICK_RE = re.compile(r"(?<![0-9a-z.])(pk|pick'?em|even)(?![a-z])", re.I)


def _norm(text: str) -> str:
    t = (text or "").replace("−", "-").replace("–", "-").replace("—", "-").replace("½", ".5")
    t = re.sub(r"(\d)\s*½", r"\1.5", t)
    return re.sub(r"[ \t ]+", " ", t)


def _money(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


class TeamIndex:
    """Names that point at a team in today's games: full name, nickname, city, abbreviation."""

    def __init__(self, games: list):
        self.games = games
        self.names: list[tuple[str, str, str]] = []   # (lowercase name, game id, team abbr)
        seen_city: dict[str, int] = {}
        for g in games:
            for t in (g.home, g.away):
                name = (getattr(t, "name", "") or "").strip()
                if name:
                    city = " ".join(name.split()[:-1])
                    seen_city[city.lower()] = seen_city.get(city.lower(), 0) + 1
        for g in games:
            for t in (g.home, g.away):
                abbr = (t.abbr or "").upper()
                name = (getattr(t, "name", "") or "").strip()
                keys = {name.lower()} if name else set()
                if name:
                    words = name.split()
                    keys.add(words[-1].lower())                         # Eagles
                    if len(words) >= 3:
                        keys.add(" ".join(words[-2:]).lower())          # Red Sox, Trail Blazers
                    city = " ".join(words[:-1]).lower()
                    if city and seen_city.get(city, 0) == 1 and len(city) > 3:
                        keys.add(city)                                  # Philadelphia (only if one team plays there today)
                if abbr:
                    keys.add(abbr.lower())
                for k in keys:
                    if k:
                        self.names.append((k, g.game_id, abbr))
        self.names.sort(key=lambda x: -len(x[0]))

    def find(self, text: str) -> list[tuple[int, str, str]]:
        """(position, game id, team abbr) for each team named in text, longest names first, no overlaps."""
        low = text.lower()
        taken: list[tuple[int, int]] = []
        out = []
        for key, gid, abbr in self.names:
            # Abbreviations must match exactly in caps-ish form to avoid "ne" in "one".
            for m in re.finditer(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", low):
                a, b = m.span()
                if len(key) <= 3 and text[a:b] != text[a:b].upper():
                    continue
                if any(a < y and b > x for x, y in taken):
                    continue
                taken.append((a, b))
                out.append((a, gid, abbr))
        out.sort()
        return out


def _kind_hint(text: str) -> str | None:
    low = " " + text.lower() + " "
    for kind, words in KIND_WORDS.items():
        if any(w in low for w in words):
            return kind
    return None


def _is_prop(text: str) -> bool:
    low = " " + re.sub(r"total (points|goals|runs)|team total", " ", text.lower()) + " "
    return any(w in low for w in PROP_WORDS) and not any(w in low for w in TEAM_TOTAL_HINT)


def _odds_in(text: str) -> int | None:
    for sign, num in SIGNED_RE.findall(text):
        v = float(num)
        if v >= 100 and v == int(v):
            return int(v) * (-1 if sign == "-" else 1)
    if re.search(r"(?<![a-z])even(?![a-z])", text, re.I):
        return 100
    return None


def _spread_in(text: str) -> float | None:
    for sign, num in SIGNED_RE.findall(text):
        v = float(num)
        if v < 100 and (v != int(v) or v <= 60):
            return v * (-1 if sign == "-" else 1)
    if PICK_RE.search(text):
        return 0.0
    return None


def parse_slip(text: str, games: list) -> dict:
    """{"legs": [...], "stake", "to_win", "payout", "odds", "parlay"}: each leg a bet dict for /api/bets."""
    t = _norm(text)
    idx = TeamIndex(games)
    lines = [ln.strip() for ln in t.split("\n") if ln.strip()]
    legs: list[dict] = []
    stake = to_win = payout = None
    m = STAKE_RE.search(t)
    if m:
        stake = _money(m.group(1))
    m = WIN_RE.search(t)
    if m:
        to_win = _money(m.group(1))
    m = PAY_RE.search(t)
    if m:
        payout = _money(m.group(1))

    def game_near(i: int, prefer: str | None = None) -> tuple[str | None, list[str]]:
        """The game named closest to line i (a matchup line like 'WAS Commanders @ PHI Eagles' wins)."""
        for d in (0, 1, -1, 2, -2, 3, -3):
            j = i + d
            if 0 <= j < len(lines):
                hits = idx.find(lines[j])
                gids = [g for _, g, _ in hits]
                if prefer and prefer in gids:
                    return prefer, [a for _, g, a in hits if g == prefer]
                if gids:
                    best = max(set(gids), key=gids.count)
                    return best, [a for _, g, a in hits if g == best]
        return None, []

    used: set[int] = set()
    for i, ln in enumerate(lines):
        if i in used or STAKE_RE.search(ln) or WIN_RE.search(ln) or PAY_RE.search(ln):
            continue
        low = ln.lower()
        if re.search(r"\b(parlay|same game|sgp|leg|bet id|ticket|placed|cash ?out|\d{1,2}:\d{2}\s*(am|pm))\b", low) \
                and not TOTAL_RE.search(ln) and not idx.find(ln):
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        nxt_is_pick = bool(idx.find(nxt) or TOTAL_RE.search(nxt))
        if nxt_is_pick:
            nxt = ""
        ctx = (ln + " " + nxt).strip()
        hint = _kind_hint(ln) or (None if nxt_is_pick else _kind_hint(nxt))
        teams = idx.find(ln)
        tot = TOTAL_RE.search(ln)
        leg: dict | None = None
        if tot and (_is_prop(ctx) or (not teams and re.match(r"^[A-Z][a-z.'\-]+ [A-Z]", ln) and not re.match(r"^(over|under)\b", low))):
            # Player prop: "Jalen Hurts Over 1.5 Passing TDs"
            gid, _ = game_near(i)
            leg = {"kind": "prop", "game_id": gid, "team": "", "line": float(tot.group(2)),
                   "side": "over" if tot.group(1).lower().startswith("o") else "under",
                   "note": re.sub(r"\s+", " ", (ln if _is_prop(ln) else ctx))[:120]}
            if _is_prop(nxt) and not _is_prop(ln):
                used.add(i + 1)
        elif tot:
            gid, _ = game_near(i)
            leg = {"kind": "total", "game_id": gid, "team": "", "line": float(tot.group(2)),
                   "side": "over" if tot.group(1).lower().startswith("o") else "under", "note": ""}
        elif (alt := re.search(r"(?<![0-9])(\d{1,3})\+\s*[a-z]", ln, re.I)) and _is_prop(ln):
            # Ladder prop: "Jalen Hurts 50+ Rushing Yards" = over 49.5
            gid, _ = game_near(i)
            leg = {"kind": "prop", "game_id": gid, "team": "", "line": int(alt.group(1)) - 0.5, "side": "over",
                   "note": ln[:120]}
        elif _is_prop(ln) and not teams and re.search(r"anytime|first|last|to score|scorer", low):
            gid, _ = game_near(i)
            leg = {"kind": "prop", "game_id": gid, "team": "", "line": None, "side": "", "note": ln[:120]}
        elif teams:
            # A team pick: spread / moneyline, the number may be on this line or the next.
            _, gid, abbr = teams[0]
            if len(teams) >= 2 and len({g for _, g, _ in teams}) == 1 and not SIGNED_RE.search(ln) \
                    and not re.search(r"\bml\b|moneyline", low):
                continue    # a matchup line ("WAS Commanders @ PHI Eagles"): context, not a pick
            sp = _spread_in(ln)
            src = ln
            if sp is None and not re.search(r"\bml\b|moneyline", low) and _odds_in(ln) is None:
                sp = _spread_in(nxt) if not idx.find(nxt) else None
                src = ctx
            ml_hint = hint == "moneyline" or re.search(r"\bml\b|moneyline|to win", low)
            if sp is not None and not ml_hint and hint != "total":
                leg = {"kind": "spread", "game_id": gid, "team": abbr, "line": sp, "side": "", "note": ""}
                if src is ctx:
                    used.add(i + 1)
            elif ml_hint or _odds_in(ctx) is not None:
                leg = {"kind": "moneyline", "game_id": gid, "team": abbr, "line": None, "side": "", "note": ""}
        if leg is None:
            continue
        leg["odds"] = _odds_in(ln) if _odds_in(ln) is not None else _odds_in(nxt)
        leg["text"] = ln if leg["kind"] != "prop" else leg["note"]
        g = next((x for x in games if x.game_id == leg["game_id"]), None)
        leg["matchup"] = getattr(g, "matchup", "") if g else ""
        if not any(_same(leg, o) for o in legs):
            legs.append(leg)
    odds = None
    if len(legs) == 1:
        odds = legs[0].get("odds")
    else:
        for ln in lines:      # the parlay's price is on its header: "3 Leg Parlay +596", "SGP +450"
            if re.search(r"parlay|same game|\bsgp\b|\d+[- ]?(?:leg|pick)", ln, re.I):
                odds = _odds_in(ln)
                if odds is not None:
                    break
    m = re.search(r"\b(\d{1,2})[- ]?(?:leg|pick|team)\b", t, re.I)
    parlay = len(legs) > 1 or bool(re.search(r"\bparlay|same game|sgp\b", t, re.I))
    if stake and to_win is None and payout:
        to_win = round(payout - stake, 2)
    if stake and to_win is None and odds:
        to_win = round(stake * (odds / 100 if odds > 0 else 100 / -odds), 2)
    return {"legs": legs, "stake": stake, "to_win": to_win, "payout": payout, "odds": odds, "parlay": parlay,
            "legs_said": int(m.group(1)) if m else None}


def _same(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in ("kind", "game_id", "team", "line", "side")) and a.get("note") == b.get("note")


def leg_note(leg: dict, slip: dict) -> str:
    """The note saved with the bet: price and money, so the Bets tab shows what's at stake."""
    bits = []
    if leg.get("kind") == "prop" and leg.get("note"):
        bits.append(leg["note"])
    if leg.get("odds") is not None:
        bits.append(f"{leg['odds']:+d}")
    if slip.get("parlay") and len(slip.get("legs") or []) > 1:
        bits.append(f"{len(slip['legs'])}-leg parlay")
    if slip.get("stake"):
        bits.append(f"${slip['stake']:g} to win ${slip['to_win']:g}" if slip.get("to_win") else f"${slip['stake']:g}")
    return " · ".join(bits)[:120]


def ocr_image(data: bytes) -> tuple[str | None, str]:
    """Text in a picture, if the PC has the optional OCR package. (text, why-not)."""
    try:
        from rapidocr import RapidOCR    # optional: pip install rapidocr onnxruntime
    except Exception:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception:
            return None, ("This PC can't read pictures yet. On iPhone: open the screenshot, tap the Live Text "
                          "button, Select All, Copy, then paste here.")
    try:
        engine = RapidOCR()
        res = engine(data)
        boxes = getattr(res, "boxes", None)
        txts = getattr(res, "txts", None)
        if txts is None and isinstance(res, tuple):      # older rapidocr_onnxruntime: ([box, text, score], ...), elapse
            rows = res[0] or []
            boxes = [r[0] for r in rows]
            txts = [r[1] for r in rows]
        if not txts:
            return None, "Couldn't find any text in that picture"
        return _lines_from_boxes(list(boxes or []), list(txts)), ""
    except Exception as e:
        return None, f"Couldn't read the picture: {e}"


def _lines_from_boxes(boxes: list, txts: list) -> str:
    """OCR gives words in boxes; put boxes on the same row together, top to bottom, left to right."""
    if not boxes or len(boxes) != len(txts):
        return "\n".join(txts)
    items = []
    for b, s in zip(boxes, txts):
        ys = [p[1] for p in b]
        xs = [p[0] for p in b]
        items.append(((min(ys) + max(ys)) / 2, min(xs), max(ys) - min(ys), s))
    items.sort()
    rows: list[list] = []
    for it in items:
        if rows and abs(rows[-1][0][0] - it[0]) < max(8.0, it[2] * 0.5):
            rows[-1].append(it)
        else:
            rows.append([it])
    return "\n".join(" ".join(s for _, _, _, s in sorted(r, key=lambda x: x[1])) for r in rows)
