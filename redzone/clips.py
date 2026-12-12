"""Highlight clips of big plays, from the leagues' and ESPN's own non-DRM video, matched to the play they show.

The director plays these in a box on the TV (POST /clip on the Pulse TV app) between plays: the touchdown
you missed, the goal in the other game. Every clip is tied to one play (ClipBook.for_play(play id)), carries
that play's highlight grade (scoring/plays.py: A / B / C) and the players in it, so the director can prefer
your own players and teams.

Where clips come from (all official, no login, no DRM):
  ESPN  every game summary (site.api.espn.com .../summary?event=) has a "videos" list: single-play clips
        ("Matvei Michkov scores goal for Flyers", coverageType OnePlay) a few minutes after the play, and
        the game recap (coverageType "Final Game Highlight"). The engine already polls the summaries of
        live games, so this costs no extra request. NFL, college, NBA, NHL, MLB (and soccer: unverified).
  NHL   api-web.nhle.com /v1/score/{date} lists each goal with a Brightcove clip id (highlightClip), the
        scorer, period and time. The id is turned into an mp4/HLS link through Brightcove's playback API
        (edge.api.brightcove.com) with the NHL player's public policy key. Only for a goal ESPN has no clip
        for yet, in a live game you care about. (Account/player ids and the policy-key path: unverified.)
  MLB   statsapi.mlb.com /api/v1/game/{pk}/content: highlights.highlights.items[].playbacks[] has mp4
        renditions per play. Polled for live MLB games you care about. (Shape from memory: unverified.)
  Golf  skipped: ESPN golf has no per-shot clips in its feeds.

A clip only counts when it names a player in the play, its kind of play fits (a dunk clip never lands on a
three), and it came out after the play (not more than clips.max_lag_s later). Duplicates of a play already
clipped are dropped. Game recaps are kept apart (kind "recap") for halftime and the end of the game.
Clips older than clips.max_age_s (the replay window) drop out.

What the TV shows is short (owner: "less text, more visuals"): Clip.title is one tag ("TD", "GOAL", "DUNK")
and Clip.sub is a last name and a key number ("Mahomes 12 yd"). The feed's own words stay in Clip.desc.
"""
from __future__ import annotations

import copy
import logging
import re
import time
import unicodedata
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from redzone.models import GameState, League, Phase, Play
from redzone.scoring import plays as highlight_rules
from redzone.sources import espn

log = logging.getLogger(__name__)

GRADE_ORDER = highlight_rules.GRADE_ORDER
FOOTBALL = (League.NFL, League.NCAAF)
HOOPS = (League.NBA, League.NCAAM, League.NCAAW)
MAX_HEIGHT = 1080
ET = ZoneInfo("America/New_York")   # the NHL's and MLB's dates are Eastern

# --- endpoints (see the module docstring for which are verified) --------------------------------------
NHL_SCORE = "https://api-web.nhle.com/v1/score/{date}"
BRIGHTCOVE_CONFIG = "https://players.brightcove.net/{account}/{player}_default/config.json"
BRIGHTCOVE_VIDEO = "https://edge.api.brightcove.com/playback/v1/accounts/{account}/videos/{id}"
NHL_BRIGHTCOVE_ACCOUNT = "6415718365001"
NHL_BRIGHTCOVE_PLAYER = "EXtG1xJ7H"
MLB_SCHEDULE = "https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={date}&hydrate=team"
MLB_CONTENT = "https://statsapi.mlb.com/api/v1/game/{pk}/content"

DEFAULTS = {"enabled": True, "max_age_s": 1800, "max_lag_s": 1200, "typical_lag_s": 300, "poll_s": 30,
            "nhl": True, "nhl_wait_s": 90, "mlb": True, "recap_keep_s": 7200}


@dataclass
class Clip:
    id: str
    game_id: str
    play_key: str          # the play's id (the same id the decider's replays use: Missed.pid); "" for a recap
    url: str               # mp4 or .m3u8, never DRM
    dur_s: float
    title: str             # one tag for the TV: "TD", "GOAL", "HR", "DUNK"
    sub: str               # last name + key number: "Mahomes 12 yd"
    team: str              # abbr of the team that made the play
    color: str             # that team's color, "#RRGGBB"
    players: list[str]     # full names, the play's makers first
    grade: str             # "A" | "B" | "C" (the play's highlight grade); "" for a recap
    t_play: float          # when the play happened (epoch s)
    found_at: float        # when Pulse found the clip (epoch s)
    kind: str = "play"     # "play" | "recap"
    source: str = ""       # "espn" | "nhl" | "mlb"
    published: float = 0.0
    desc: str = ""         # the feed's own headline/description (for the phone and for matching)
    thumb: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Video:
    """One clip as a feed lists it, before it's matched to a play."""
    vid: str
    source: str
    url: str
    dur_s: float
    text: str              # headline + description
    published: float
    recap: bool = False
    thumb: str = ""
    names: list[str] = field(default_factory=list)   # player names the feed tags it with
    kinds: set[str] = field(default_factory=set)     # kinds of play the feed tags it with
    period: int | None = None
    clock_s: float | None = None   # seconds left in the period (NHL goals)
    team: str = ""


@dataclass
class PlayRef:
    """A play a clip could show."""
    key: str
    game_id: str
    t: float
    text: str
    kinds: set[str]
    grade: str
    players: list[str]      # full names, makers first
    primary: int            # how many of `players` made the play (the rest assisted / were the pitcher)
    team: str
    period: int | None
    clock_s: float | None
    yards: int | None = None


# --- text helpers ---------------------------------------------------------------------------------------

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


SUFFIX = {"jr", "sr", "ii", "iii", "iv", "v"}


def surname(full: str) -> str:
    toks = [t for t in (full or "").replace(".", ". ").split() if _norm(t) not in SUFFIX]
    return _norm(toks[-1]) if toks else ""


def _has_name(name: str, text_norm: str) -> bool:
    return len(name) >= 3 and f" {name} " in f" {text_norm} "


def _ts(iso) -> float:
    if not iso:
        return 0.0
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


KIND_WORDS: list[tuple[str, str]] = [
    ("pick6", r"pick[- ]?six|pick 6"),
    ("int", r"intercept|picks? off|pick[- ]?six|\bpicked\b"),
    ("td", r"touchdown|\btd\b|to the house|pick[- ]?six|\bscores?\b"),
    ("fg", r"field goal|\bfg\b"),
    ("safety", r"\bsafety\b"),
    ("sack", r"\bsack"),
    ("fumble", r"fumble|strip[- ]sack"),
    ("goal", r"(?<!field )\bgoal\b|lights the lamp|\bscores\b|\btall(?:y|ies)\b|\bnets\b|buries|snipes|\bpots\b"
             r"|finds the back of the net|\bequali[sz]"),
    ("hr", r"homer|home run|grand slam|solo shot|run shot|goes yard|dinger|\bblast"),
    ("k", r"strikes? out|struck out|strikeout|punch ?out|\bk's\b"),
    ("dp", r"double play|grounded into dp"),
    ("catch", r"\bcatch|\bgrab|\brobs?\b|robbed"),
    ("hit", r"\bsingles?\b|\bdoubles?\b(?! play)|\btripled?\b|\brbi\b|\bdoubled\b|\bsingled\b"),
    ("three", r"\bthree\b|3-pointer|\btrey\b|\bdeep 3\b|from deep|\brange\b|\bfrom 3\b"),
    ("dunk", r"dunk|\bslam|\bjam\b|throws it down|flush|rocks the rim|posteri[sz]"),
    ("alleyoop", r"alley[- ]?oop|\blob\b"),
    ("block", r"\bblock|\bswat|\bstuff|\bdenies\b|\brejects?\b|rejection"),
    ("steal", r"\bsteal|picks? (?:his|the) pocket"),
    ("basket", r"and[- ]1|and[- ]one|plus the foul|bucket|basket|layup|jumper|floater|fadeaway|\bmakes\b"),
    ("save", r"\bsaves?\b|\bstops?\b|denied by"),
    ("penalty", r"penalty"),
    ("red", r"red card|sent off|second yellow"),
]
VOCAB = {
    "football": {"pick6", "int", "td", "fg", "safety", "sack", "fumble", "catch"},
    "hoops": {"three", "dunk", "alleyoop", "block", "steal", "basket"},
    "hockey": {"goal", "save", "penalty"},
    "baseball": {"hr", "k", "dp", "catch", "hit"},
    "soccer": {"goal", "save", "penalty", "red"},
    "golf": set(),
}


def family(lg: League) -> str:
    if lg in FOOTBALL:
        return "football"
    if lg in HOOPS:
        return "hoops"
    return {League.NHL: "hockey", League.MLB: "baseball", League.SOCCER: "soccer"}.get(lg, "golf")


def kinds_in(text: str, lg: League) -> set[str]:
    t = (text or "").lower()
    allowed = VOCAB[family(lg)]
    return {k for k, rx in KIND_WORDS if k in allowed and re.search(rx, t)}


KIND_FROM_FEED = {"td": "td", "goal": "goal", "hr": "hr", "fg": "fg", "safety": "safety", "sack": "sack",
                  "turnover": "fumble"}


def play_kinds(lg: League, text: str, kind: str, scoring: bool) -> set[str]:
    """What kind of play this is, in the same words clips use. Empty = not a play anyone clips."""
    t = (text or "").lower()
    fam = family(lg)
    if fam == "hoops":
        if " misses " in f" {t} " or "free throw" in t and "1 of 1" not in t:
            return set()
        if " blocks " in f" {t} ":
            return {"block"}
        if " steals" in t or "steal" in (kind or ""):
            return {"steal"}
    if fam == "baseball" and t.startswith("pitch "):
        return set()   # ESPN logs the pitch and the result: the result names it
    if fam == "football" and ("extra point" in t and "touchdown" not in t or "kicks" in t and "touchdown" not in t):
        return set()
    out = kinds_in(t, lg)
    if fam == "football" and "touchdown" not in t:
        out.discard("td")   # "scores" in a clip means a TD; in a play's text only TOUCHDOWN does
    if fam == "hockey" and not (scoring or kind == "goal"):
        out.discard("goal")
    k = KIND_FROM_FEED.get((kind or "").lower())
    if k and k in VOCAB[fam]:
        out.add(k)
    return out


TAGS = [  # (kind, tag) most specific first: the title is one word or tag
    ("pick6", "PICK 6"), ("int", "INT"), ("fumble", "FUMBLE"), ("safety", "SAFETY"), ("td", "TD"),
    ("fg", "FG"), ("sack", "SACK"), ("red", "RED CARD"), ("goal", "GOAL"), ("hr", "HR"), ("k", "K"),
    ("dp", "DP"), ("catch", "CATCH"), ("hit", "HIT"), ("alleyoop", "ALLEY-OOP"), ("dunk", "DUNK"),
    ("block", "BLOCK"), ("steal", "STEAL"), ("three", "3PT"), ("basket", "BUCKET"), ("save", "SAVE"),
    ("penalty", "PEN"),
]


def tag_for(kinds: set[str], text: str = "") -> str:
    t = (text or "").lower()
    if re.search(r"and[- ]1\b|and[- ]one\b|plus the foul", t):
        return "AND-1"
    if "grand slam" in t:
        return "SLAM"
    if "walk-off" in t or "walk off" in t:
        return "WALK-OFF"
    for k, tag in TAGS:
        if k in kinds:
            return tag
    return "PLAY"


def key_number(text: str) -> str:
    """The number that says the most about a play: '12 yd', '442 ft', '27 ft'."""
    t = (text or "").lower()
    m = re.search(r"for (-?\d+) (?:yards|yds?)\b", t) or re.search(r"(\d+)[- ](?:yard|yd)s?\b", t)
    if m:
        return f"{m.group(1)} yd"
    m = re.search(r"\((\d{3}) feet\)", t) or re.search(r"(\d+)[- ](?:foot|feet|ft)\b", t)
    if m and int(m.group(1)) >= 20:   # a 27-ft three, a 442-ft homer; not a 1-ft dunk
        return f"{m.group(1)} ft"
    return ""


# --- renditions ------------------------------------------------------------------------------------------

DRM_MARKS = ("/auth/", "watch.auth", "drm", "widevine", "playready", "fairplay", "shield", ".mpd", ".f4m")


def _clear(url: str) -> bool:
    u = (url or "").lower()
    return u.startswith("https://") and not any(m in u for m in DRM_MARKS) and (".mp4" in u or ".m3u8" in u)


def _height(url: str, height=None) -> int:
    try:
        if height:
            return int(height)
    except (TypeError, ValueError):
        pass
    m = re.search(r"[_/](\d{3,4})x(\d{3,4})[_.]", url or "")
    return int(m.group(2)) if m else 0


def pick_rendition(cands: list[dict]) -> str:
    """The best non-DRM rendition at or below 1080p: the tallest mp4, else an HLS playlist.
    cands: {"url", "height"?, "drm"?}. Unknown heights count as fine (ESPN's mp4 is 720p)."""
    ok = [c for c in cands if c.get("url") and not c.get("drm") and _clear(c["url"])]
    ok = [c for c in ok if _height(c["url"], c.get("height")) <= MAX_HEIGHT]
    mp4 = sorted((c for c in ok if ".mp4" in c["url"].lower()),
                 key=lambda c: -_height(c["url"], c.get("height")))
    if mp4:
        return mp4[0]["url"]
    hls = [c for c in ok if ".m3u8" in c["url"].lower()]
    return hls[0]["url"] if hls else ""


# --- ESPN ------------------------------------------------------------------------------------------------

RECAP_WORDS = ("game highlights", "highlights", "recap", "condensed", "full game")


def _href(d, *path) -> str:
    for p in path:
        d = d.get(p) if isinstance(d, dict) else None
    return d.get("href", "") if isinstance(d, dict) else ""


def espn_videos(summary: dict | None, lg: League, now: float | None = None) -> list[Video]:
    """The clips in an ESPN summary's "videos" list (also a scoreboard competition's "highlights")."""
    out = []
    now = time.time() if now is None else now
    for v in (summary or {}).get("videos") or []:
        try:
            links = v.get("links") or {}
            src = links.get("source") or {}
            url = pick_rendition([{"url": _href(src, "HD")}, {"url": _href(src, "full")},
                                  {"url": src.get("href", "") if isinstance(src, dict) else ""},
                                  {"url": _href(src, "HLS", "HD")}, {"url": _href(src, "HLS")}])
            if not url:
                continue
            tr = v.get("timeRestrictions") or {}
            if _ts(tr.get("expirationDate")) and _ts(tr.get("expirationDate")) < now:
                continue
            head = v.get("headline") or ""
            text = f"{head}. {v.get('description') or ''}"
            cov = ((v.get("tracking") or {}).get("coverageType") or "").lower()
            if cov in ("interview", "press conference", "analysis", "news", "studio"):
                continue
            recap = "game highlight" in cov or "recap" in cov or any(w in head.lower() for w in RECAP_WORDS)
            out.append(Video(f"espn-{v.get('id')}", "espn", url, float(v.get("duration") or 0), text,
                             _ts(v.get("originalPublishDate") or v.get("lastModified")), recap,
                             v.get("thumbnail") or "", kinds=set() if recap else kinds_in(head, lg)))
        except Exception:
            log.debug("bad espn video", exc_info=True)
    return out


# --- NHL -------------------------------------------------------------------------------------------------

NHL_TO_ESPN = {"LAK": "LA", "NJD": "NJ", "SJS": "SJ", "TBL": "TB", "MTL": "MON"}
ESPN_TO_NHL = {v: k for k, v in NHL_TO_ESPN.items()} | {"UTAH": "UTA"}


def _loc(d) -> str:
    return (d or {}).get("default", "") if isinstance(d, dict) else str(d or "")


def _mmss(s: str) -> float | None:
    m = re.fullmatch(r"(\d+):(\d\d)", s or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def nhl_game(score_json: dict | None, g: GameState) -> dict | None:
    a = ESPN_TO_NHL.get(g.away.abbr, g.away.abbr)
    h = ESPN_TO_NHL.get(g.home.abbr, g.home.abbr)
    for gm in (score_json or {}).get("games") or []:
        if _loc((gm.get("awayTeam") or {}).get("abbrev")) == a and _loc((gm.get("homeTeam") or {}).get("abbrev")) == h:
            return gm
    return None


def nhl_goal_stubs(score_game: dict | None) -> list[Video]:
    """Each goal with a highlight clip, as a Video still missing its url (resolve with brightcove_video)."""
    out = []
    for goal in (score_game or {}).get("goals") or []:
        cid = goal.get("highlightClip")
        if not cid:
            continue
        name = " ".join(x for x in (_loc(goal.get("firstName")), _loc(goal.get("lastName"))) if x)
        period = (goal.get("periodDescriptor") or {}).get("number") or goal.get("period")
        el = _mmss(goal.get("timeInPeriod") or "")
        length = 300 if (period or 0) == 4 and (score_game.get("gameType") == 2) else 1200
        left = max(0.0, length - el) if el is not None else None
        team = _loc(goal.get("teamAbbrev"))
        out.append(Video(f"nhl-{cid}", "nhl", "", 0.0, f"{name} goal", 0.0, names=[name] if name else [],
                         kinds={"goal"}, period=period, clock_s=left, team=NHL_TO_ESPN.get(team, team)))
    return out


def brightcove_video(payload: dict | None) -> tuple[str, float, str]:
    """(url, seconds, thumbnail) from a Brightcove playback API answer; DRM sources (key_systems) skipped."""
    if not isinstance(payload, dict):
        return "", 0.0, ""
    cands = []
    for s in payload.get("sources") or []:
        src = s.get("src") or ""
        drm = bool(s.get("key_systems")) or "dash" in (s.get("type") or "")
        if (s.get("container") or "").upper() == "MP4" or ".mp4" in src.lower() or "mpegurl" in (s.get("type") or "").lower():
            cands.append({"url": src, "height": s.get("height"), "drm": drm})
    dur = float(payload.get("duration") or 0) / 1000.0
    return pick_rendition(cands), dur, payload.get("poster") or ""


# --- MLB -------------------------------------------------------------------------------------------------

def mlb_game_pk(schedule: dict | None, g: GameState) -> int | None:
    """The MLB gamePk of an ESPN game, by team names ("Los Angeles Dodgers" ends with ESPN's "Dodgers")."""
    def same(t: dict, team) -> bool:
        name = _norm(t.get("name") or "")
        return bool(name) and (name.endswith(_norm(team.name)) or _norm(t.get("teamName") or "") == _norm(team.name)
                               or (t.get("abbreviation") or "").upper() == team.abbr.upper())
    for d in (schedule or {}).get("dates") or []:
        for gm in d.get("games") or []:
            ta, th = (gm.get("teams") or {}).get("away", {}).get("team", {}), (gm.get("teams") or {}).get("home", {}).get("team", {})
            if same(ta, g.away) and same(th, g.home):
                return gm.get("gamePk")
    return None


def _hms(s: str) -> float:
    parts = [p for p in (s or "").split(":") if p.isdigit()]
    secs = 0.0
    for p in parts:
        secs = secs * 60 + int(p)
    return secs


MLB_TAXONOMY = {"home-run": "hr", "strikeout": "k", "double-play": "dp", "defense": "catch", "web-gem": "catch",
                "single": "hit", "double": "hit", "triple": "hit"}


def mlb_videos(content: dict | None) -> list[Video]:
    out = []
    items = (((content or {}).get("highlights") or {}).get("highlights") or {}).get("items") or []
    for it in items:
        if it.get("type", "video") != "video":
            continue
        url = pick_rendition([{"url": p.get("url"), "height": p.get("height"),
                               "drm": "drm" in (p.get("name") or "").lower()} for p in it.get("playbacks") or []])
        if not url:
            continue
        kw = it.get("keywordsAll") or []
        tax = {str(k.get("value")) for k in kw if k.get("type") == "taxonomy"}
        names = [k.get("displayName") for k in kw if k.get("type") == "player_id" and k.get("displayName")]
        head = it.get("headline") or it.get("title") or ""
        text = f"{head}. {it.get('blurb') or it.get('description') or ''}"
        recap = bool(tax & {"game-recap", "condensed-game", "highlight-reel"}) or any(
            w in head.lower() for w in RECAP_WORDS)
        kinds = set() if recap else ({MLB_TAXONOMY[t] for t in tax if t in MLB_TAXONOMY} | kinds_in(head, League.MLB))
        img = ((it.get("image") or {}).get("cuts") or [{}])
        out.append(Video(f"mlb-{it.get('id') or it.get('guid')}", "mlb", url, _hms(it.get("duration") or ""), text,
                         _ts(it.get("date")), recap, (img[0] or {}).get("src", "") if isinstance(img, list) else "",
                         names=names, kinds=kinds))
    return out


# --- plays a clip could show ------------------------------------------------------------------------------

def _primary_count(lg: League) -> int:
    return 2 if family(lg) in ("football", "baseball") else 1


def refs_from_summary(g: GameState, summary: dict | None, seen: set[str], cfg=None) -> list[PlayRef]:
    """New plays (not in `seen`) from an ESPN summary, graded the way the decider grades them."""
    if not summary:
        return []
    if g.league == League.SOCCER or g.league == League.GOLF:
        return refs_from_plays(g, list(g.recent_plays) + ([g.last_play] if g.last_play else []), seen, cfg)
    raw = espn.flatten_plays(g.league, summary)
    roster = espn.athletes(g.league, summary)
    out, prev = [], None
    for x in raw:
        h, a = espn._int(x.get("homeScore")), espn._int(x.get("awayScore"))
        diff = h - a if h is not None and a is not None else None
        pid = str(x.get("id") or "")
        if not pid or pid in seen:
            prev = diff if diff is not None else prev
            continue
        seen.add(pid)
        text = x.get("text") or ""
        p = Play(pid, text, espn._kind(g.league, x), bool(x.get("scoringPlay")), espn._ts(x.get("wallclock")))
        p.athletes = espn.play_athlete_ids(x, roster) if roster else []
        if g.league in FOOTBALL:
            p.yards = espn._int(x.get("statYardage"))
        espn._play_context(g.league, x, p)
        gg = copy.copy(g)
        gg.home, gg.away = copy.copy(g.home), copy.copy(g.away)
        if diff is not None:
            gg.home.score, gg.away.score = h, a
        ref = _ref(gg, p, prev, roster, cfg)
        if ref:
            out.append(ref)
        prev = diff if diff is not None else prev
    return out


def refs_from_plays(g: GameState, plays: list[Play], seen: set[str], cfg=None) -> list[PlayRef]:
    out = []
    for p in plays:
        if not p or not p.id or p.id in seen:
            continue
        seen.add(p.id)
        ref = _ref(g, p, None, {}, cfg)
        if ref:
            out.append(ref)
    return out


def _ref(g: GameState, p: Play, prev_diff, roster: dict, cfg) -> PlayRef | None:
    kinds = play_kinds(g.league, p.text, p.kind, p.scoring)
    big_run = family(g.league) == "football" and (p.yards or 0) >= 15
    if not kinds and not big_run and not p.scoring:
        return None
    players = [roster[a]["name"] for a in p.athletes if a in roster and roster[a].get("name")]
    if not players:
        players = list(p.names)
    # Makers first, in the order the play names them ("Kessler blocks Murray-Boyles's dunk": Kessler made it).
    low = _norm(p.text)

    pos, taken = {}, set()
    for name in players:   # two Youngs on one play: the first named in the feed's list keeps the spot
        i = f" {low} ".find(f" {surname(name)} ") if surname(name) else -1
        pos[name] = i if i >= 0 and i not in taken else 10 ** 6
        taken.add(i)
    players.sort(key=lambda n: pos[n])
    teams = {roster[a].get("name"): roster[a].get("team", "") for a in p.athletes if a in roster}
    team = (teams.get(players[0], "") if players else "") or p.team
    try:
        hl = highlight_rules.classify(g, p, prev_diff, cfg)
    except Exception:
        hl = None
    return PlayRef(p.id, g.game_id, p.wallclock or p.seen_at or 0.0, p.text, kinds, hl.grade if hl else "",
                   players, _primary_count(g.league), team, p.period, p.clock_s, p.yards)


# --- the book ----------------------------------------------------------------------------------------------

class ClipBook:
    """Every clip found today, by game and by play. One per feed: subscribers share it (engine.clips).

    Read it with latest(), for_play() and recaps(); refresh() is the engine's (once per poll)."""

    def __init__(self, cfg=None, fetcher=None, clock=time.time):
        self.cfg = cfg
        self.fetcher = fetcher
        self._clock = clock
        self._clips: OrderedDict[str, Clip] = OrderedDict()   # clip id -> clip
        self._by_play: dict[str, str] = {}                    # play key -> clip id
        self._recaps: dict[str, list[Clip]] = {}              # game -> recaps
        self._plays: dict[str, OrderedDict[str, PlayRef]] = {}   # game -> play key -> ref
        self._seen_plays: dict[str, set[str]] = {}
        self._seen_videos: set[str] = set()
        self._summary_seen: dict[str, int] = {}               # game -> id() of the last summary read
        self._mlb_pk: dict[str, int] = {}
        self._games: dict[str, GameState] = {}
        self._nhl_pending: dict[str, float] = {}              # NHL clip id -> when first seen without a clip
        self.fetches = 0

    # ---- settings
    def opt(self, key: str):
        v = self.cfg.get(f"clips.{key}") if self.cfg is not None else None
        return DEFAULTS[key] if v is None else v

    # ---- reading (other agents)
    def latest(self, game_id: str | None = None, since: float = 0.0, min_grade: str = "B") -> list[Clip]:
        """Play clips found since `since` (epoch s), at or above min_grade, newest first."""
        need = GRADE_ORDER.get((min_grade or "").upper(), 0)
        out = [c for c in self._clips.values()
               if c.kind == "play" and (game_id is None or c.game_id == game_id) and c.found_at >= since
               and GRADE_ORDER.get(c.grade, 0) >= need]
        return sorted(out, key=lambda c: -c.found_at)

    def for_play(self, play_key: str) -> Clip | None:
        cid = self._by_play.get(str(play_key))
        return self._clips.get(cid) if cid else None

    def recaps(self, game_id: str | None = None) -> list[Clip]:
        lists = [self._recaps.get(game_id, [])] if game_id else list(self._recaps.values())
        return sorted((c for lst in lists for c in lst), key=lambda c: -c.found_at)

    def view(self, game_id: str | None = None, since: float = 0.0, min_grade: str = "C", limit: int = 20) -> dict:
        """For the phone: recent play clips and recaps, as plain dicts."""
        return {"clips": [c.to_dict() for c in self.latest(game_id, since, min_grade)[:limit]],
                "recaps": [c.to_dict() for c in self.recaps(game_id)[:limit]]}

    # ---- feeding (the engine)
    def observe(self, g: GameState, summary: dict | None) -> list[Clip]:
        """Read a game's latest ESPN summary: new plays, then any new clips in it. No network."""
        if not self.opt("enabled"):
            return []
        self._games[g.game_id] = g
        if summary is None or self._summary_seen.get(g.game_id) == id(summary):
            return []
        self._summary_seen[g.game_id] = id(summary)
        self.add_plays(g.game_id, refs_from_summary(g, summary, self._seen_plays.setdefault(g.game_id, set()), self.cfg))
        found = [c for v in espn_videos(summary, g.league, self._clock()) if (c := self.add_video(g, v))]
        self.prune()
        return found

    def add_plays(self, game_id: str, refs: list[PlayRef]) -> None:
        book = self._plays.setdefault(game_id, OrderedDict())
        for r in refs:
            book[r.key] = r
        while len(book) > 600:
            book.popitem(last=False)

    def match(self, g: GameState, v: Video) -> tuple[PlayRef | None, bool]:
        """The play this clip shows, and whether that play already has a clip (a duplicate)."""
        text = _norm(v.text)
        tagged = [surname(n) for n in v.names]
        typical, max_lag = float(self.opt("typical_lag_s")), float(self.opt("max_lag_s"))
        best, best_score = None, 0.0
        for r in self._plays.get(g.game_id, {}).values():
            makers = [surname(n) for n in r.players[:r.primary]] or []
            hits = [s for s in makers if _has_name(s, text) or s in tagged]
            if not hits:
                continue
            if v.kinds and not (v.kinds & r.kinds):
                continue                       # a dunk clip never lands on a three
            if v.team and r.team and v.team != r.team:
                continue
            score = 3.0 * len(hits) + len(v.kinds & r.kinds)
            if v.period is not None and r.period is not None:
                if v.period != r.period:
                    continue
                if v.clock_s is not None and r.clock_s is not None:
                    if abs(v.clock_s - r.clock_s) > 8:
                        continue
                    score += 5.0
            if v.published and r.t:
                lag = v.published - r.t
                if lag < -60 or lag > max_lag:
                    continue                   # out before the play, or long after it: another play
                score -= abs(lag - typical) / 600.0
            if score > best_score:
                best, best_score = r, score
        return best, bool(best and best.key in self._by_play)

    def add_video(self, g: GameState, v: Video) -> Clip | None:
        if v.vid in self._seen_videos or not v.url:
            return None
        self._seen_videos.add(v.vid)
        now = self._clock()
        if v.published and g.start_time and v.published < g.start_time - 3600:
            return None                        # an older game's clip
        if any(c.url == v.url for c in self._clips.values()) or \
                any(c.url == v.url for lst in self._recaps.values() for c in lst):
            return None
        if v.recap:
            c = Clip(v.vid, g.game_id, "", v.url, v.dur_s, "RECAP", g.matchup, "", "", [], "",
                     v.published or now, now, kind="recap", source=v.source, published=v.published,
                     desc=v.text.strip(" ."), thumb=v.thumb)
            self._recaps.setdefault(g.game_id, []).append(c)
            return c
        ref, dup = self.match(g, v)
        if ref is None or dup:
            return None
        if ref.t and now - ref.t > float(self.opt("max_age_s")):
            return None                        # older than the replay window
        team = ref.team or v.team
        color = next((t.color for t in (g.home, g.away) if t.abbr == team and t.color), "")
        name = surname(ref.players[0]) if ref.players else ""
        last = (ref.players[0].split()[-1] if ref.players else "").strip()
        sub = " ".join(x for x in (last if name else "", key_number(ref.text)) if x)
        c = Clip(v.vid, g.game_id, ref.key, v.url, v.dur_s, tag_for(ref.kinds or v.kinds, f"{ref.text} {v.text}"), sub, team,
                 f"#{color.lstrip('#')}" if color else "", list(ref.players), ref.grade or "C", ref.t, now,
                 source=v.source, published=v.published, desc=v.text.strip(" ."), thumb=v.thumb)
        # An editor clipped it, so an ungraded play still counts as nice to have (C).
        self._clips[c.id] = c
        self._by_play[ref.key] = c.id
        return c

    def prune(self) -> None:
        now = self._clock()
        age = float(self.opt("max_age_s"))
        for cid, c in list(self._clips.items()):
            if now - (c.t_play or c.found_at) > age:
                self._clips.pop(cid)
                if self._by_play.get(c.play_key) == cid:
                    self._by_play.pop(c.play_key, None)
        keep = float(self.opt("recap_keep_s"))
        for gid in list(self._recaps):
            self._recaps[gid] = [c for c in self._recaps[gid] if now - c.found_at <= keep]
            if not self._recaps[gid]:
                self._recaps.pop(gid)
        horizon = age + float(self.opt("max_lag_s"))
        for gid, book in self._plays.items():
            for k in [k for k, r in book.items() if r.t and now - r.t > horizon]:
                book.pop(k)

    async def refresh(self, games: list[GameState], summaries: dict[str, dict], care: set[str]) -> int:
        """Once per poll: ESPN clips from the summaries already fetched (every live game; free), then the
        NHL and MLB feeds, only for live games you care about. Returns how many clips were found."""
        if not self.opt("enabled"):
            return 0
        n = 0
        for g in games:
            if g.phase == Phase.LIVE or g.game_id in summaries:
                n += len(self.observe(g, summaries.get(g.game_id)))
        live_care = [g for g in games if g.phase == Phase.LIVE and g.game_id in care]
        if self.fetcher is None or not live_care:
            return n
        try:
            if self.opt("nhl"):
                n += await self._nhl([g for g in live_care if g.league == League.NHL])
            if self.opt("mlb"):
                n += await self._mlb([g for g in live_care if g.league == League.MLB])
        except Exception:
            log.exception("clip feeds failed")
        return n

    async def _get(self, url: str, min_interval: float, headers: dict | None = None):
        self.fetches += 1
        return await self.fetcher.get_json(url, headers=headers, min_interval=min_interval)

    async def _nhl(self, games: list[GameState]) -> int:
        if not games:
            return 0
        today = datetime.fromtimestamp(self._clock(), ET).strftime("%Y-%m-%d")
        score = await self._get(NHL_SCORE.format(date=today), 8)   # the engine fetched it this poll: cached
        n, budget = 0, 2
        now = self._clock()
        for g in games:
            for stub in nhl_goal_stubs(nhl_game(score, g)):
                if budget <= 0 or stub.vid in self._seen_videos:
                    continue
                ref, dup = self.match(g, stub)
                if ref is None or dup:
                    continue
                first = self._nhl_pending.setdefault(stub.vid, now)
                if now - first < float(self.opt("nhl_wait_s")):
                    continue                   # give ESPN's clip a minute and a half first
                budget -= 1
                url, dur, thumb = await self._brightcove(stub.vid.split("-", 1)[1])
                if url:
                    stub.url, stub.dur_s, stub.thumb = url, dur, thumb   # matched on period + clock, not time
                    if self.add_video(g, stub):
                        n += 1
        return n

    async def _brightcove(self, clip_id: str) -> tuple[str, float, str]:
        acct = str(self.cfg.get("clips.nhl_account") or NHL_BRIGHTCOVE_ACCOUNT) if self.cfg else NHL_BRIGHTCOVE_ACCOUNT
        player = str(self.cfg.get("clips.nhl_player") or NHL_BRIGHTCOVE_PLAYER) if self.cfg else NHL_BRIGHTCOVE_PLAYER
        conf = await self._get(BRIGHTCOVE_CONFIG.format(account=acct, player=player), 6 * 3600)
        pk = ((conf or {}).get("video_cloud") or {}).get("policy_key") if isinstance(conf, dict) else None
        if not pk:
            return "", 0.0, ""
        data = await self._get(BRIGHTCOVE_VIDEO.format(account=acct, id=clip_id), 3600,
                               headers={"Accept": f"application/json;pk={pk}"})
        return brightcove_video(data)

    async def _mlb(self, games: list[GameState]) -> int:
        n = 0
        for g in games:
            pk = self._mlb_pk.get(g.game_id)
            if pk is None:
                day = datetime.fromtimestamp(g.start_time or self._clock(), ET).strftime("%Y-%m-%d")
                pk = mlb_game_pk(await self._get(MLB_SCHEDULE.format(date=day), 600), g)
                if pk is None:
                    continue
                self._mlb_pk[g.game_id] = pk
            content = await self._get(MLB_CONTENT.format(pk=pk), float(self.opt("poll_s")))
            n += sum(1 for v in mlb_videos(content) if self.add_video(g, v))
        return n
