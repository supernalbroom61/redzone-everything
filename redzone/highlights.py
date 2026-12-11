"""Highlight clips of big plays, for TVs that can't rewind live TV (a Samsung driven over the network).

RedZone shows you the touchdown you missed while the game you were on was in commercial. A Fire TV stick
does that by rewinding the live stream. A Samsung TV can't be told to rewind reliably, so instead Pulse
plays the play's highlight clip in the YouTube app, then goes back to live.

Where clips come from (no API key needed), checked in this order:
  1. The leagues' own YouTube channels, through YouTube's public RSS feed (the newest ~15 uploads each).
     The leagues post single-play clips within minutes ("Jayden Daniels 35-yard TD to Terry McLaurin").
  2. YouTube search, read from the results page (a fallback: the page's layout isn't a documented API).
A clip has to name the player in the play or both teams, and be newer than the play, or it isn't used.
Channel IDs are settable in config (highlights.channels) in case a league moves.
"""
from __future__ import annotations

import calendar
import html
import logging
import re
import time
import urllib.parse
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)

# League -> YouTube channel IDs to watch for single-play clips.
CHANNELS = {
    "nfl": ["UCDVYQ4Zhbm3S2dlz7P1GBDg"],            # NFL
    "nba": ["UCWJ2lWNubArHWmf3FIHbfcQ"],            # NBA
    "nhl": ["UCqFMzb-4AUf6WAIbl132QKA"],            # NHL
    "mlb": ["UCoLrcjPV5PbUrUyXq5mjc_A"],            # MLB
    "ncaaf": ["UCiWLfSweyRNmLpgEHekhoAg"],          # ESPN
    "ncaam": ["UCiWLfSweyRNmLpgEHekhoAg"],
    "ncaaw": ["UCiWLfSweyRNmLpgEHekhoAg"],
    "soccer": [],
}
RSS = "https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
WATCH = "https://www.youtube.com/watch?v={vid}"
SEARCH = "https://www.youtube.com/results?search_query={q}&sp=CAI%253D"   # sorted by upload date
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Pulse/1.0", "Accept-Language": "en-US,en;q=0.9"}
STOP = {"the", "and", "for", "with", "from", "yard", "yd", "pass", "run", "td", "touchdown", "goal", "score", "game",
        "play", "his", "her", "their", "first", "second", "third", "fourth", "quarter", "period", "half", "of",
        "to", "in", "on", "at", "a", "an", "up", "vs", "highlights", "highlight"}


@dataclass
class Clip:
    video_id: str
    title: str
    published: float
    source: str           # "rss" | "search"
    seconds: float = 0.0  # how long the video is (0 = unknown)

    @property
    def target(self) -> str:
        return f"youtube:{self.video_id}"


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z'\.]+", (text or "").lower()) if len(w) > 2 and w not in STOP}


def names_in(label: str) -> set[str]:
    """Probable player surnames in a play's text: capitalized words that aren't team-ish or play words."""
    caps = re.findall(r"\b([A-Z][a-zA-Z'\-]{2,})\b", label or "")
    return {c.lower() for c in caps if c.lower() not in STOP}


def match_score(title: str, teams: list[str], players: set[str]) -> float:
    """How surely this video is the play: a player's name counts most, teams help."""
    t = (title or "").lower()
    w = _words(t)
    p = sum(1 for n in players if n in w)
    tm = sum(1 for n in {x.lower() for x in teams if x and len(x) >= 2}
             if re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", t))
    if p == 0 and tm < 2:
        return 0.0
    return p * 2.0 + tm


def parse_rss(xml: str) -> list[tuple[str, str, float]]:
    out = []
    for e in re.finditer(r"<entry>(.*?)</entry>", xml or "", re.S):
        body = e.group(1)
        vid = re.search(r"<yt:videoId>([\w-]{11})</yt:videoId>", body)
        title = re.search(r"<title>(.*?)</title>", body, re.S)
        pub = re.search(r"<published>([^<]+)</published>", body)
        if not vid or not title:
            continue
        ts = 0.0
        if pub:
            try:
                ts = float(calendar.timegm(time.strptime(pub.group(1)[:19], "%Y-%m-%dT%H:%M:%S")))
            except ValueError:
                ts = 0.0
        out.append((vid.group(1), html.unescape(title.group(1)).strip(), ts))
    return out


def parse_search(page: str) -> list[tuple[str, str]]:
    out = []
    for m in re.finditer(r'"videoRenderer":\{"videoId":"([\w-]{11})".{0,1500}?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', page or "", re.S):
        try:
            title = bytes(m.group(2), "utf-8").decode("unicode_escape", errors="ignore")
        except Exception:
            title = m.group(2)
        out.append((m.group(1), title))
    return out


def _clock_s(text: str) -> float:
    secs = 0.0
    for part in text.split(":"):
        if not part.strip().isdigit():
            return 0.0
        secs = secs * 60 + int(part)
    return float(secs)


def parse_lengths(page: str) -> dict[str, float]:
    """Video id -> length in seconds, from a search results page ("lengthText": "1:02")."""
    out = {}
    chunks = re.split(r'"videoRenderer":\{"videoId":"', page or "")[1:]
    for c in chunks:
        vid = c[:11]
        m = re.search(r'"lengthText":\{.{0,400}?"simpleText":"([\d:]+)"', c, re.S)
        if m and re.fullmatch(r"[\w-]{11}", vid) and _clock_s(m.group(1)):
            out[vid] = _clock_s(m.group(1))
    return out


def parse_length_seconds(page: str) -> float:
    """A watch page's video length ("lengthSeconds":"42"), 0 if it isn't there."""
    m = re.search(r'"lengthSeconds":"(\d+)"', page or "")
    return float(m.group(1)) if m else 0.0


class HighlightFinder:
    def __init__(self, cfg=None, client: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self.client = client
        self._rss: dict[str, tuple[float, list]] = {}      # channel id -> (fetched at, entries)
        self._found: dict[str, Clip | None] = {}           # play id -> clip (or None: looked, nothing)
        self._looked: dict[str, float] = {}                # play id -> when we last looked
        self.last_error = ""

    def _channels(self, league: str) -> list[str]:
        conf = (self.cfg.get(f"highlights.channels.{league}") if self.cfg else None)
        return list(conf) if conf else CHANNELS.get(league, [])

    async def _get(self, url: str) -> str:
        c = self.client or httpx.AsyncClient(timeout=8, headers=UA, follow_redirects=True)
        try:
            r = await c.get(url, headers=UA)
            r.raise_for_status()
            return r.text
        finally:
            if self.client is None:
                await c.aclose()

    async def _feed(self, cid: str) -> list:
        at, entries = self._rss.get(cid, (0.0, []))
        if time.time() - at < 60:
            return entries
        try:
            entries = parse_rss(await self._get(RSS.format(cid=cid)))
            self._rss[cid] = (time.time(), entries)
        except Exception as e:   # offline, blocked, moved: fall back to search
            self.last_error = f"rss {cid}: {e}"
            log.info("highlights: %s", self.last_error)
        return entries

    async def find(self, pid: str, league: str, label: str, teams: list[str], play_ts: float) -> Clip | None:
        """The clip of this play, or None. Remembers the answer per play (a miss is retried after 2 minutes)."""
        if pid in self._found and (self._found[pid] or time.time() - self._looked.get(pid, 0) < 120):
            return self._found[pid]
        players = names_in(label)
        best: tuple[float, Clip] | None = None
        for cid in self._channels(league):
            for vid, title, ts in await self._feed(cid):
                if ts and ts < play_ts - 300:
                    continue
                s = match_score(title, teams, players)
                if s and (best is None or s > best[0]):
                    best = (s, Clip(vid, title, ts, "rss"))
        if best is None and players:
            q = " ".join(sorted(players)[:2] + teams[:2])
            try:
                page = await self._get(SEARCH.format(q=urllib.parse.quote_plus(q)))
                lengths = parse_lengths(page)
                for vid, title in parse_search(page)[:8]:
                    s = match_score(title, teams, players)
                    if s >= 2 and (best is None or s > best[0]):
                        best = (s, Clip(vid, title, time.time(), "search", lengths.get(vid, 0.0)))
            except Exception as e:
                self.last_error = f"search: {e}"
                log.info("highlights: %s", self.last_error)
        clip = best[1] if best else None
        if clip is not None and not clip.seconds:
            # The feed doesn't say how long it is: the TV should leave when the clip ends, not on a guess.
            try:
                clip.seconds = parse_length_seconds(await self._get(WATCH.format(vid=clip.video_id)))
            except Exception as e:
                self.last_error = f"length: {e}"
        self._found[pid] = clip
        self._looked[pid] = time.time()
        return clip
