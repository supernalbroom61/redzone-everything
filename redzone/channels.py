"""Where can you actually watch a game? Map each game to a tuner target.

Targets look like  "youtubetv:espn"  or  "prime:<gti>"  or  "youtubetv:st"  (Sunday Ticket slot TBD).

Rules (Raleigh-Durham market, YouTube TV + Sunday Ticket + Prime):
- National cable (ESPN, ESPN2, FS1, NFL Network, TNT, truTV, NBA TV, NHL Network, MLB Network, USA)
  -> that YouTube TV channel.
- Broadcast networks: national windows (MNF on ABC, SNF on NBC, national CBS/FOX) -> local affiliate.
- Sunday-afternoon NFL on CBS/FOX: Panthers games and anything shown locally -> local CBS/FOX;
  everything else -> Sunday Ticket. Which games air locally isn't in any free feed, so those are
  marked "likely" and you can correct them on the phone. Corrections are remembered.
- Prime Video, NBA League Pass (via Prime), Monumental (Wizards/Caps local) -> Prime.
- Anything else -> unknown (shown on the phone so you can set it by hand).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from redzone.models import GameState, League, Phase

DATA = Path(__file__).resolve().parent.parent / "data"
# YouTube TV watch codes shipped with Pulse: the fallback when you haven't linked a channel yourself.
BUILTIN = Path(__file__).with_name("yttv_channels.json")
SHARED_NAME = "yttv_shared.json"   # the cached shared table (from the Pulse server), next to channels.json

# ESPN broadcast name (lowercased) -> our channel key
NETWORKS = {
    "espn": "espn", "espn2": "espn2", "espnu": "espnu", "espnews": "espnews", "abc": "abc",
    "espn+": "espnplus", "espn unlimited": "espnplus",
    "fox": "fox", "fs1": "fs1", "fs2": "fs2", "cbs": "cbs", "nbc": "nbc", "cbssn": "cbssn",
    "nfl net": "nflnetwork", "nfl network": "nflnetwork", "nfln": "nflnetwork",
    "tnt": "tnt", "trutv": "trutv", "tbs": "tbs", "nba tv": "nbatv", "nbatv": "nbatv",
    "nhl net": "nhlnetwork", "nhl network": "nhlnetwork", "mlb net": "mlbnetwork", "mlb network": "mlbnetwork",
    "usa net": "usa", "usa": "usa", "nbcsn": "nbcsn", "nbc sports network": "nbcsn",
    "prime video": "prime", "amazon prime video": "prime", "prime": "prime",
    "nba league pass": "leaguepass", "league pass": "leaguepass",
    "monumental": "monumental", "monumental sports network": "monumental", "msn": "monumental",
    "golf channel": "golf", "golf": "golf", "gc": "golf", "pga tour live": "espnplus", "paramount+": "paramount",
    "peacock": "peacock", "netflix": "netflix", "apple tv": "appletv", "max": "max", "hbo max": "max",
    "usa network": "usa", "paramount plus": "paramount", "cbs sports golazo network": "paramount",
    "apple tv+": "appletv", "mls season pass": "appletv", "apple mls season pass": "appletv",
    "peacock premium": "peacock",
    "fox one": "foxone", "nfl+": "nflplus", "nfl plus": "nflplus", "netflix live": "netflix",
    "sec network": "secn", "secn": "secn", "acc network": "accn", "accn": "accn",
    "big ten network": "btn", "btn": "btn", "the cw": "cw", "cw network": "cw", "cw": "cw",
    "pac-12 network": "pac12", "espnu ": "espnu",
}
# Where each channel key is watchable for you.
APP_FOR = {
    "prime": "prime", "leaguepass": "prime", "monumental": "prime",
    "espnplus": "youtubetv_event",
    # Streaming-only (most Premier League on Peacock, Champions League on Paramount+, MLS on Apple TV, live
    # events on Netflix, TNT Sports on HBO Max): tunable once you paste the game's link on the phone, or, on a
    # Fire TV that can read its screen, by finding the game in the app (tuners/screen_nav.py).
    "peacock": "stream", "paramount": "stream", "appletv": "stream", "netflix": "stream", "max": "stream",
    "foxone": "stream", "nflplus": "stream",
}
STREAM_APPS = {"peacock": "Peacock", "paramount": "Paramount+", "appletv": "Apple TV", "netflix": "Netflix",
               "max": "HBO Max", "foxone": "Fox One", "nflplus": "NFL+", "espn": "ESPN"}
# Regional sports networks: blacked out here, so out-of-market games go to League Pass (NBA) / ESPN+ (NHL).
RSN_HINTS = ("sn", "sports net", "sportsnet", "fanduel", "nesn", "msg", "scripps", "dsn", "marquee", "yes",
             "spectrum", "altitude", "root", "bally", "chsn", "kunpd", "victory", "kcop", "kmcc", "gulf coast")
BROADCAST = {"cbs", "fox", "nbc", "abc"}
LOCAL_TEAMS = {League.NFL: {"CAR"}, League.NBA: {"CHA"}, League.NHL: {"CAR"}, League.MLB: set()}
# Wizards/Caps local games are on Monumental, which you watch through Prime Video Channels.
MONUMENTAL_TEAMS = {League.NBA: {"WSH", "WAS"}, League.NHL: {"WSH"}}


@dataclass
class Where:
    target: str | None      # None = unknown
    label: str              # "ESPN on YouTube TV", "Sunday Ticket", ...
    confidence: str         # "sure" | "likely" | "unknown" | "you set it"
    tunable: bool           # can the TV actually be sent there right now?


def load_builtin(path: Path = BUILTIN) -> dict[str, str]:
    """The shipped table: channel key -> watch code. Missing or broken file -> no defaults."""
    try:
        d = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in (d.get("channels") or {}).items():
        code = parse_yttv_link(str((v or {}).get("code") or "")) if isinstance(v, dict) else None
        if code:
            out[str(k)] = code
    return out


# How a saved code came to be: you pasted it, or Pulse noticed it working (tuned / seen playing).
HOW_YOU = "you"


class ChannelMap:
    def __init__(self, path: Path = DATA / "channels.json", builtin: Path | None = BUILTIN):
        self.path = path
        self.codes: dict[str, str] = {}        # channel key -> YouTube TV watch code (yours: pasted or learned)
        self.code_how: dict[str, str] = {}     # channel key -> how that code was saved ("you", "tuned", ...)
        self.confirmed: dict[str, dict] = {}   # channel key -> {code, at, how}: last code seen working
        self.shared_sent: dict[str, str] = {}  # channel key -> code already reported to the shared table
        self.builtin: dict[str, str] = load_builtin(builtin) if builtin else {}
        self.shared: dict[str, str] = {}       # trusted codes from the shared table (cached in yttv_shared.json)
        self.overrides: dict[str, str] = {}    # game_id -> target
        self.team_rules: dict[str, str] = {}   # "nfl:WSH" -> target (sticky preferences)
        self.prime_gti: dict[str, str] = {}    # game_id -> Prime GTI
        self.prime_bare = False                # the TV opens Prime without a link (Samsung): no GTI needed
        self.st_slots: dict[str, str] = {}     # game_id -> Sunday Ticket slot code
        self.espn_ids: dict[str, str] = {}     # game_id -> ESPN watch id (ESPN+ events)
        self.st_codes: list[str] = []          # YouTube TV codes of "NFL Sunday Ticket 1..16" (fixed)
        self.link_notes: dict[str, str] = {}   # game_id -> "blacked out here" etc.
        self.custom: dict[str, str] = {}       # channel key -> name, for channels you added yourself (c-...)
        self.scan_log: dict = {}               # the last "Learn my channels" run on the stick (yttv_learn.py)
        self.game_links: dict[str, dict[str, str]] = {}   # game_id -> {app: the deep link that played it}
        self.nav_apps: set[str] = set()        # apps the TV can find a game in by reading its screen (not saved)
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text())
            except ValueError:
                d = {}
            self.codes = d.get("codes", {})
            self.overrides = d.get("overrides", {})
            self.team_rules = d.get("team_rules", {})
            self.prime_gti = d.get("prime_gti", {})
            self.st_slots = d.get("st_slots", {})
            self.espn_ids = d.get("espn_ids", {})
            self.st_codes = d.get("st_codes", [])
            self.custom = d.get("custom", {})
            self.code_how = d.get("code_how", {})
            self.confirmed = d.get("confirmed", {})
            self.shared_sent = d.get("shared_sent", {})
            self.scan_log = d.get("scan_log", {})
            self.game_links = d.get("game_links", {})
            PRETTY.update(self.custom)
        self.load_shared()

    def load_shared(self) -> None:
        """The shared table as last fetched (see redzone/sharing.py). Only trusted codes are kept there."""
        p = self.path.with_name(SHARED_NAME)
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            return
        self.shared = {k: c for k, c in (d.get("codes") or {}).items() if parse_yttv_link(str(c)) == c}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"codes": self.codes, "overrides": self.overrides,
                                   "team_rules": self.team_rules, "prime_gti": self.prime_gti,
                                   "st_slots": self.st_slots, "espn_ids": self.espn_ids,
                                   "st_codes": self.st_codes, "custom": self.custom,
                                   "code_how": self.code_how, "confirmed": self.confirmed,
                                   "shared_sent": self.shared_sent, "scan_log": self.scan_log,
                                   "game_links": self.game_links,
                                   "saved": time.time()}, indent=1))
        tmp.replace(self.path)

    # --- user input -----------------------------------------------------------

    def set_code_from_link(self, channel: str, link: str) -> str:
        """Paste a YouTube TV link (tv.youtube.com/watch/XXXXXXXXXXX?...) for a channel."""
        code = parse_yttv_link(link)
        if not code:
            raise ValueError("That doesn't look like a YouTube TV watch link")
        self.codes[channel] = code
        self.code_how[channel] = HOW_YOU
        self.save()
        return code

    # --- automatic codes --------------------------------------------------------

    def auto_code(self, key: str) -> str | None:
        """The code Pulse would use without you: the shared table's, else the built-in one."""
        return self.shared.get(key) or self.builtin.get(key)

    def code_for(self, key: str) -> str | None:
        """Your saved code always wins; otherwise the automatic one."""
        return self.codes.get(key) or self.auto_code(key)

    def code_source(self, key: str) -> str | None:
        """Where code_for(key) comes from: "you" (pasted), "learned" (Pulse saw it work), "shared", "builtin"."""
        if key in self.codes:
            return HOW_YOU if self.code_how.get(key, HOW_YOU) == HOW_YOU else "learned"
        if key in self.shared:
            return "shared"
        if key in self.builtin:
            return "builtin"
        return None

    def learn(self, channel_key: str, code: str, how: str = "tuned") -> bool:
        """A code seen working for a channel, found any way: a confirmed tune ("tuned"), what YouTube TV says it
        is playing ("playing"), ... Remembers it as confirmed, and saves it as this channel's code unless that
        changes nothing (it's already the code in use) or you pasted a different one yourself (yours wins).
        Returns True when the saved code changed."""
        code = parse_yttv_link(code or "")
        key = (channel_key or "").strip()
        if not code or not key or key in ("st", "sundayticket", "youtubetv") or key.startswith(("st:", "ev:")):
            return False
        mine = self.codes.get(key)
        if mine and mine != code and self.code_how.get(key, HOW_YOU) == HOW_YOU and how != HOW_YOU:
            return False   # you set this channel by hand: what Pulse notices doesn't overrule you
        self.confirmed[key] = {"code": code, "at": time.time(), "how": how}
        changed = False
        if mine != code and not (mine is None and self.auto_code(key) == code):
            self.codes[key] = code
            self.code_how[key] = how
            changed = True
        self.save()
        return changed

    def shareable(self) -> dict[str, str]:
        """Codes to report to the shared table: confirmed working, saved on this install (pasted or learned,
        never ones that came from the shared or built-in table: those would only vote for themselves), on a
        listed channel (not one you named yourself), and not reported already."""
        out = {}
        for key, c in self.confirmed.items():
            code = (c or {}).get("code")
            if key.startswith("c-") or key not in PRETTY or self.codes.get(key) != code:
                continue
            if self.shared_sent.get(key) != code:
                out[key] = code
        return out

    def mark_shared(self, sent: dict[str, str]) -> None:
        self.shared_sent.update(sent)
        self.save()

    def add_custom(self, name: str, link: str) -> str:
        """A channel that isn't on the list (say your regional sports network): its name as the TV guide
        writes it, and its YouTube TV link. Games whose broadcast names it are sent there."""
        name = re.sub(r"\s+", " ", (name or "").strip())[:40]
        if len(name) < 2:
            raise ValueError("Type the channel's name")
        code = parse_yttv_link(link)
        if not code:
            raise ValueError("That doesn't look like a YouTube TV watch link")
        key = known_key(name) or "c-" + _slug(name)
        if key.startswith("c-"):
            self.custom[key] = name
            PRETTY[key] = name
        self.codes[key] = code
        self.code_how[key] = HOW_YOU
        self.save()
        return key

    def remove(self, key: str) -> None:
        self.codes.pop(key, None)
        self.code_how.pop(key, None)
        self.confirmed.pop(key, None)
        if self.custom.pop(key, None) is not None:
            PRETTY.pop(key, None)
        self.save()

    def match_links(self, items: list[dict]) -> tuple[dict[str, str], list[str]]:
        """Links grabbed from the YouTube TV guide ({code, text}) -> {channel key: code}, and the texts that
        matched no channel. The first link found for a channel wins (the guide lists the channel row first)."""
        found: dict[str, str] = {}
        missed: list[str] = []
        for it in items or []:
            code = parse_yttv_link(str(it.get("code") or it.get("href") or ""))
            text = str(it.get("text") or "")[:300]
            if not code:
                continue
            key = known_key(text, self.custom)
            if key and key not in found:
                found[key] = code
            elif not key and text.strip():
                missed.append(text.strip()[:80])
        return found, missed[:40]

    def save_codes(self, found: dict[str, str]) -> None:
        ok = {k: v for k, v in found.items() if parse_yttv_link(v)}
        self.codes.update(ok)
        self.code_how.update({k: HOW_YOU for k in ok})
        self.save()

    def set_st_codes(self, text: str) -> list[str]:
        """Paste the Sunday Ticket channel links (1..16, any order/format); codes kept in paste order."""
        codes = []
        for m in YTTV_LINK.finditer(text or ""):
            if m.group(1) not in codes:
                codes.append(m.group(1))
        if not codes:
            raise ValueError("No YouTube TV links found — copy them from tv.youtube.com's Live guide")
        self.st_codes = codes[:20]
        self.save()
        return self.st_codes

    def set_override(self, game_id: str, target: str | None) -> None:
        if target:
            self.overrides[game_id] = target
        else:
            self.overrides.pop(game_id, None)
        self.save()

    # --- lookup -----------------------------------------------------------------

    def learn_link(self, game_id: str, app: str, link: str) -> bool:
        """A deep link just played this game in this app: next time, go straight there. True if new."""
        if not (game_id and app and link) or self.game_links.get(game_id, {}).get(app) == link:
            return False
        self.game_links.setdefault(game_id, {})[app] = link
        if len(self.game_links) > 400:              # old games' links are useless: keep the newest
            for old in list(self.game_links)[:-300]:
                self.game_links.pop(old, None)
        return True

    def where(self, g: GameState, sunday_ticket: bool = True, golf_channel: str = "golf") -> Where:
        w = self._where(g, sunday_ticket, golf_channel)
        if w.tunable or g.game_id in self.overrides:
            return w
        nets = {NETWORKS.get(b.lower().strip()) for b in g.broadcasts}
        if g.league == League.NFL and nets & {"cbs", "fox"} and _is_sunday_afternoon(g):
            return w           # regional: the CBS / FOX app shows your local game, not this one
        # Not watchable the usual way (no YouTube TV code, no pasted link): another app on the TV that
        # streams it and where the game can be found on screen, from what the schedule says it's on.
        from redzone.tuners.services import services_for
        for app in services_for(g):
            if app == "prime":
                continue           # Prime has its own rules (_prime): local blackouts, League Pass
            alt = self._stream(g, app)
            if alt.tunable:
                return alt
        return w

    def _stream(self, g: GameState, app: str) -> Where:
        """A streaming app's target for this game: its cached or pasted link, else "find it on screen" when
        the TV can read that app's screen, else a reminder to paste the link."""
        name = STREAM_APPS.get(app, app)
        link = self.game_links.get(g.game_id, {}).get(app)
        if link:
            return Where(f"{app}:{link}", name, "sure", True)
        if app in self.nav_apps:
            return Where(f"{app}:find", f"{name} (finds the game on screen)", "likely", True)
        return Where(f"{app}:", f"{name} (paste the game's link on the phone)", "likely", False)

    def _where(self, g: GameState, sunday_ticket: bool = True, golf_channel: str = "golf") -> Where:
        if g.game_id in self.overrides:
            t = self.overrides[g.game_id]
            return Where(t, describe(t), "you set it", self._tunable(t))
        for b in g.broadcasts:
            ck = "c-" + _slug(b)
            if ck in self.custom and ck in self.codes:
                return self._yttv(ck)
        nets = [NETWORKS.get(b.lower().strip()) for b in g.broadcasts]
        nets = [n for n in nets if n]
        lg = g.league
        teams = {g.home.abbr, g.away.abbr}

        if lg in MONUMENTAL_TEAMS and teams & MONUMENTAL_TEAMS[lg] and not (set(nets) - {"leaguepass", "monumental"}):
            return self._prime(g, "monumental", "Monumental (Prime Video)", "likely")

        # National cable first: it's never blacked out.
        for n in nets:
            if n not in BROADCAST and n in NETWORKS.values() and APP_FOR.get(n, "youtubetv") == "youtubetv":
                return self._yttv(n)
        for n in nets:
            if APP_FOR.get(n) == "prime":
                return self._prime(g, n, describe(f"prime:{n}"), "sure" if n == "prime" else "likely")
        for n in nets:
            if APP_FOR.get(n) == "stream" and not any(APP_FOR.get(x, "youtubetv") == "youtubetv" for x in nets):
                return self._stream(g, n)
        if "espnplus" in nets or (lg == League.NHL and not nets):
            return self._espnplus(g)

        if lg == League.NFL and set(nets) & {"cbs", "fox"} and _is_sunday_afternoon(g):
            if teams & LOCAL_TEAMS[League.NFL]:
                return self._yttv(next(n for n in nets if n in ("cbs", "fox")), "likely")
            if sunday_ticket:
                slot = self.st_slots.get(g.game_id)
                if slot:
                    return Where(f"youtubetv:st:{slot}", "Sunday Ticket", "sure", True)
                return Where("youtubetv:st", "Sunday Ticket (channel not matched yet)", "likely", False)
            return Where(None, "not on in your area", "likely", False)

        for n in nets:
            if n in BROADCAST:
                return self._yttv(n)
        if lg == League.NBA:
            # Out-of-market NBA with no national TV: League Pass through Prime.
            return self._prime(g, "leaguepass", describe("prime:leaguepass"), "likely")
        if lg == League.NHL:
            # Out-of-market NHL with only regional TV: ESPN+ (linked into YouTube TV).
            return self._espnplus(g)
        if lg == League.GOLF and not nets:
            # The golf feed rarely lists TV: Golf Channel (early rounds, weekend mornings) is the usual home;
            # CBS/NBC take the weekend afternoons, so set those by hand on the phone.
            return self._yttv(golf_channel, "likely")
        if any(APP_FOR.get(n, "x") is None for n in nets):
            return Where(None, f"only on {', '.join(g.broadcasts)} (not set up)", "sure", False)
        return Where(None, "unknown — set it on the phone", "unknown", False)

    def _espnplus(self, g: GameState) -> Where:
        if g.game_id in self.st_slots:
            return Where(f"youtubetv:ev:{self.st_slots[g.game_id]}", "ESPN+ · YouTube TV", "sure", True)
        if g.game_id in self.espn_ids:
            return Where(f"espn:{self.espn_ids[g.game_id]}", "ESPN+ · ESPN app", "likely", True)
        return Where("youtubetv:espnplus", "ESPN+ (event link not found yet)", "likely", False)

    def apply_links(self, g: GameState, found: dict, my_teams: set[str]) -> None:
        """Event links found online (Prime GTIs, ESPN+ watch ids) for one game."""
        prime = found.get("prime")
        if prime and prime.get("gti"):
            feeds = [f for f in [prime] + list(prime.get("alts") or []) if f.get("gti")]
            # Apple's per-IP "playable here" flag is only a hint (it judges wherever the Mac is right
            # now, and it's been wrong both ways), so it ranks feeds but never blocks one on its own.
            # Real blackouts for your market are certain, though: local teams' games.
            local = (g.home.abbr in LOCAL_TEAMS.get(g.league, set())
                     or g.away.abbr in LOCAL_TEAMS.get(g.league, set()))
            if local and g.league == League.NBA:
                self.link_notes[g.game_id] = "blacked out here (local team) — on your regional channel"
                return
            ok = [f for f in feeds if f.get("geo_ok") is not False] or feeds
            side = "home" if g.home.abbr in my_teams else "away" if g.away.abbr in my_teams else None
            # Your team's game: prefer your team's own broadcast (e.g. the Wizards' Monumental feed).
            pick = next((f for f in ok if side and f.get("feed") == side), ok[0])
            self.prime_gti[g.game_id] = pick["gti"]
            if all(f.get("geo_ok") is False for f in feeds):
                self.link_notes[g.game_id] = "may be blacked out — check on the TV"
            else:
                self.link_notes.pop(g.game_id, None)
        for prov in ("espnplus", "espn"):
            it = found.get(prov)
            if it and it.get("play_id") and g.game_id not in self.espn_ids:
                self.espn_ids[g.game_id] = str(it["play_id"])

    def _yttv(self, ch: str, conf: str = "sure") -> Where:
        t = f"youtubetv:{ch}"
        return Where(t, describe(t), conf, self._tunable(t))

    def _prime(self, g: GameState, ch: str, label: str, conf: str) -> Where:
        gti = self.prime_gti.get(g.game_id)
        note = self.link_notes.get(g.game_id)
        if gti:
            return Where(f"prime:{gti}", f"{label} — {note}" if note else label, "likely" if note else "sure", True)
        if note:
            return Where(None, f"{label} — {note}", "likely", False)
        if self.prime_bare:
            return Where(f"prime:{ch}", label + " (opens Prime: pick the game with the remote)", conf, True)
        return Where(f"prime:{ch}", label + " (event link not found yet)", conf, False)

    def _tunable(self, target: str) -> bool:
        app, _, rest = target.partition(":")
        if app == "youtubetv":
            if rest.startswith(("st:", "ev:")):
                return True
            return self.code_for(rest) is not None
        if app == "prime":
            return rest.startswith("amzn1.") or (self.prime_bare and bool(rest))
        if app == "espn" or app in STREAM_APPS:
            return bool(rest) and (rest != "find" or app in self.nav_apps)
        return False

    def yttv_code(self, target: str) -> str | None:
        app, _, rest = target.partition(":")
        if app != "youtubetv":
            return None
        if rest.startswith(("st:", "ev:")):
            return rest[3:]
        return self.code_for(rest)


YTTV_LINK = re.compile(r"tv\.youtube\.com/watch/([A-Za-z0-9_-]{11})")


def parse_yttv_link(link: str) -> str | None:
    m = YTTV_LINK.search(link or "")
    if m:
        return m.group(1)
    link = (link or "").strip()
    return link if re.fullmatch(r"[A-Za-z0-9_-]{11}", link) else None


PRETTY = {"espn": "ESPN", "espn2": "ESPN2", "espnu": "ESPNU", "abc": "ABC", "fox": "FOX", "fs1": "FS1",
          "cbs": "CBS", "nbc": "NBC", "nflnetwork": "NFL Network", "tnt": "TNT", "trutv": "truTV",
          "tbs": "TBS", "nbatv": "NBA TV", "nhlnetwork": "NHL Network", "mlbnetwork": "MLB Network",
          "usa": "USA", "redzone": "NFL RedZone", "st": "Sunday Ticket", "cbssn": "CBS Sports Net",
          "fs2": "FS2", "espnews": "ESPNews", "nbcsn": "NBCSN", "golf": "Golf Channel",
          "secn": "SEC Network", "accn": "ACC Network", "btn": "Big Ten Network", "cw": "The CW"}

# Channels to ask for in the setup helper, most useful first.
SETUP_CHANNELS = ["espn", "espn2", "abc", "cbs", "fox", "nbc", "nflnetwork", "redzone", "nbcsn", "tnt", "trutv",
                  "tbs", "nbatv", "nhlnetwork", "fs1", "mlbnetwork", "usa", "espnu", "cbssn", "golf",
                  "secn", "btn", "accn", "cw"]


def describe(target: str | None) -> str:
    if not target:
        return "unknown"
    app, _, rest = target.partition(":")
    if app == "youtubetv":
        if rest.startswith("st"):
            return "Sunday Ticket"
        return f"{PRETTY.get(rest, rest.upper())} · YouTube TV"
    if app == "prime":
        return {"leaguepass": "NBA League Pass · Prime", "monumental": "Monumental · Prime"}.get(rest, "Prime Video")
    if app == "espn" and rest != "find":
        return "ESPN+ · ESPN app"
    if app in STREAM_APPS:
        return STREAM_APPS[app]
    return target


def channel_key(target: str | None) -> str:
    """The channel a tuner target is on, as Settings names it: espn, fox, redzone, sundayticket, peacock..."""
    if not target:
        return ""
    app, _, rest = target.partition(":")
    if app == "youtubetv":
        if rest.startswith("st"):
            return "sundayticket"
        if rest.startswith("ev:") or not rest:
            return "youtubetv"
        return rest
    if app == "prime":
        return rest or "prime"
    return app


def channel_label(key: str) -> str:
    if key == "sundayticket":
        return "Sunday Ticket"
    if key == "youtubetv":
        return "YouTube TV"
    if key in ("leaguepass", "monumental", "prime"):
        return {"leaguepass": "NBA League Pass", "monumental": "Monumental", "prime": "Prime Video"}[key]
    if key in STREAM_APPS:
        return STREAM_APPS[key]
    return PRETTY.get(key, key.upper())


def _is_sunday_afternoon(g: GameState) -> bool:
    if not g.start_time:
        return False
    lt = time.localtime(g.start_time)
    return lt.tm_wday == 6 and 12 <= lt.tm_hour < 19


ET = ZoneInfo("America/New_York")
REDZONE_TARGET = "youtubetv:redzone"


def in_redzone_window(g: GameState) -> bool:
    """RedZone covers the Sunday 1pm and 4pm ET NFL windows, not night games or London mornings."""
    if g.league != League.NFL or not g.start_time:
        return False
    kick = datetime.fromtimestamp(g.start_time, tz=ET)
    return kick.weekday() == 6 and 12 <= kick.hour < 17


def redzone_on(games) -> bool:
    """NFL RedZone is worth tuning only while it whips around: two or more afternoon games live."""
    return sum(1 for g in games if g.phase == Phase.LIVE and in_redzone_window(g)) >= 2


def _team_words(t) -> set[str]:
    words = {t.abbr.lower()}
    for part in (t.name or "").lower().replace(".", "").split():
        if len(part) > 2:
            words.add(part)
    return words


def match_title(text: str, games: list[GameState]) -> GameState | None:
    """Which game is this on-screen title about? Both teams must be mentioned; best score wins."""
    import re as _re
    words = set(_re.findall(r"[a-z0-9]+", (text or "").lower()))
    best, best_score = None, 0
    for g in games:
        h, a = _team_words(g.home) & words, _team_words(g.away) & words
        if h and a:
            score = len(h) + len(a)
            if score > best_score:
                best, best_score = g, score
    return best


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40]


def known_key(text: str, custom: dict[str, str] | None = None) -> str | None:
    """The channel a name (or a line of guide text) is about: the longest channel name found in it as whole
    words. "ESPN2 · College Basketball" -> espn2, "FOX Sports 1" -> fs1."""
    t = " " + re.sub(r"[^a-z0-9+]+", " ", (text or "").lower()) + " "
    names: dict[str, str] = {}
    for alias, key in NETWORKS.items():
        if key in PRETTY and key not in ("prime", "golf") or key in ("golf",):
            names[alias] = key
    for key, label in PRETTY.items():
        if not key.startswith("c-") and key != "st":
            names[label.lower()] = key
    names.update({"fox sports 1": "fs1", "fox sports 2": "fs2", "nfl redzone": "redzone", "golf channel": "golf",
                  "cbs sports network": "cbssn", "espnews": "espnews", "usa network": "usa"})
    for key, label in (custom or {}).items():
        names[label.lower()] = key
    best = None
    for name, key in names.items():
        n = " " + re.sub(r"[^a-z0-9+]+", " ", name).strip() + " "
        if len(n) > 2 and n in t and (best is None or len(n) > len(best[0])):
            best = (n, key)
    return best[1] if best else None
