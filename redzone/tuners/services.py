"""The streaming services sports fans use, as a Fire TV stick sees them: package names, deep links, and the
words their screens use for live games, profile pickers and "watch live" buttons.

How sure each fact is matters, so it's written next to it:
  - "known"      : widely documented or already working in Pulse (Prime's gti link, Netflix's package)
  - "reported"   : seen in community tuning setups (ADBTuner / Channels DVR forums), not in any official doc
  - "unverified" : our best guess; the screen navigator is the fallback when it's wrong

Most of these apps publish no deep-link format for live events on Fire TV, so Pulse doesn't rely on links: a
stick that can read its screen over adb finds the game the way you would with the remote (screen_nav.py), and
remembers the link that worked for that game, if any did, so the next switch is direct.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from redzone.tuners.adb import (APPLETV_PACKAGES, ESPN_PACKAGES, PARAMOUNT_PACKAGES, PEACOCK_PACKAGES,
                                PRIME_PACKAGES)


@dataclass(frozen=True)
class Service:
    key: str                        # the tuner / target name: "peacock" in "peacock:find"
    name: str                       # what the phone says: "Peacock"
    packages: tuple[str, ...]       # Fire TV / Android TV package names, best first
    hints: tuple[str, ...] = ()     # pieces of a package name we don't know yet ("peacock" in com.peacock.x)
    links: tuple[str, ...] = ()     # deep-link templates for a game's id, best first ("{ref}" = the id)
    base: str = ""                  # a pasted path that isn't a whole link is put after this
    learn: str = ""                 # regex for a game's link in what the stick reports while it plays
    brands: dict[str, tuple[str, ...]] = field(default_factory=dict)   # league -> the show's name on a tile
    tabs: tuple[str, ...] = ("sports", "live tv", "live")               # tabs that list live sports
    live_buttons: tuple[str, ...] = ()        # this app's own "watch live" wording, tried first
    channels: dict[str, tuple[str, ...]] = field(default_factory=dict)  # channel key -> its tile's words
    note: str = ""                  # what's special about it, in plain words


# NFL Sunday Ticket isn't here: it plays through YouTube TV's own channel codes (channels.py st_slots).
SERVICES: dict[str, Service] = {s.key: s for s in (
    Service("prime", "Prime Video", tuple(PRIME_PACKAGES), ("primevideo", "avod", "firebat"),
            links=("https://app.primevideo.com/detail?gti={ref}",),                       # known
            learn=r"amzn1\.dv\.gti\.[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            brands={"nfl": ("thursday night football", "tnf", "black friday football", "nfl"),
                    "nba": ("nba on prime", "nba"), "nhl": ("nhl",), "mlb": ("mlb",), "wnba": ("wnba",),
                    "nascar": ("nascar on prime", "nascar")},
            tabs=("sports", "live tv"),
            note="TNF, NBA, NASCAR. A game's gti link opens its page; Watch Live starts it."),
    Service("peacock", "Peacock", tuple(PEACOCK_PACKAGES), ("peacock",),                 # reported
            base="https://www.peacocktv.com",
            # Peacock's web links (watch/playback/...) are reported to work on Android TV but not on the Fire TV
            # build, which exposes no public deep link: the screen navigator is the main way in.
            learn=r"https://www\.peacocktv\.com/(?:watch|deeplink)/[^\s}'\"]+",
            brands={"nfl": ("sunday night football", "snf", "nfl on nbc"),
                    "nba": ("nba on peacock", "nba on nbc", "peacock nba monday", "nba"),
                    "soccer": ("premier league", "epl"), "ncaaf": ("big ten", "notre dame football"),
                    "mlb": ("sunday night baseball", "mlb sunday leadoff")},
            tabs=("sports", "live", "channels"),
            note="SNF, NBA, Premier League. Fire TV link support is reported missing: found on screen."),
    Service("paramount", "Paramount+", tuple(PARAMOUNT_PACKAGES), ("paramount", "com.cbs"),
            base="https://www.paramountplus.com",
            # The live CBS station page (reported, needs the Premium plan); a game's own link is pasted or learned.
            learn=r"(?:https|pplus)://www\.paramountplus\.com/(?:live-tv|shows|video|sports)/[^\s}'\"]+",
            brands={"nfl": ("nfl on cbs", "the nfl today", "cbs sports"),
                    "soccer": ("uefa champions league", "champions league", "ucl", "europa league", "serie a"),
                    "ncaam": ("march madness",), "ncaaf": ("sec on cbs", "big ten on cbs")},
            tabs=("live tv", "sports", "live"),
            channels={"cbs": ("cbs", "live tv cbs"), "cbssn": ("cbs sports network",),
                      "golazo": ("cbs sports golazo",)},
            note="CBS NFL, Champions League. CBS's live station plays from Live TV."),
    Service("espn", "ESPN", tuple(ESPN_PACKAGES), ("espn",),
            # Reported working with adb on Android TV (Nov 2025); the web player link is the older way.
            links=("sportscenter://x-callback-url/showWatchStream?playID={ref}",
                   "https://www.espn.com/watch/player/_/id/{ref}"),
            learn=r"(?:sportscenter://x-callback-url/showWatchStream\?playID=|/watch/player/_/id/)[0-9a-f-]{8,}",
            brands={"nfl": ("monday night football", "mnf"), "nba": ("nba on espn", "nba"),
                    "nhl": ("nhl on espn", "nhl"), "ncaaf": ("college football",), "ncaam": ("college basketball",)},
            tabs=("live", "sports", "watch"),
            channels={"espn": ("espn",), "espn2": ("espn2",), "espnu": ("espnu",), "secn": ("sec network",),
                      "accn": ("acc network",), "espnplus": ("espn+",)},
            note="ESPN, ESPN+ and the ESPN channels you sign in to."),
    Service("nflplus", "NFL+", ("com.gotv.nflgamecenter.us.lite",), ("nflgamecenter", "nfl"),   # reported
            # NFL+ plays live local and primetime games on phones and tablets only. On a TV it carries
            # NFL Network and (with Premium) NFL RedZone, so channels are what it's good for here.
            channels={"redzone": ("nfl redzone", "redzone"), "nflnetwork": ("nfl network",)},
            tabs=("live", "watch"),
            note="NFL RedZone and NFL Network (live games are phone-only on NFL+)."),
    Service("max", "HBO Max", ("com.wbd.stream", "com.hbo.hbonow"), ("hbomax", "wbd.stream", "hbo"),  # unverified
            base="https://play.hbomax.com",
            learn=r"https://play\.(?:hbo)?max\.com/[^\s}'\"]+",
            brands={"nhl": ("nhl on tnt", "nhl"), "mlb": ("mlb on tbs", "mlb"), "ncaam": ("march madness",),
                    "nba": ("nba",)},
            tabs=("sports", "live"),
            note="TNT Sports: NHL, MLB, March Madness."),
    Service("foxone", "Fox One", (), ("foxone", "fox.one"),   # package unverified: found by name on the stick
            brands={"nfl": ("fox nfl", "america's game of the week", "nfl on fox"),
                    "ncaaf": ("big noon kickoff", "big noon saturday"), "mlb": ("mlb on fox", "baseball night")},
            tabs=("live", "sports", "live tv"),
            channels={"fox": ("fox",), "fs1": ("fs1",), "fs2": ("fs2",), "btn": ("big ten network", "btn")},
            note="FOX, FS1, Big Ten Network. Replaced the Fox Sports app on Fire TV in 2026."),
    Service("netflix", "Netflix", ("com.netflix.ninja", "com.netflix.mediaclient"), ("netflix",),   # known
            links=("https://www.netflix.com/watch/{ref}",),                                         # known
            learn=r"netflix\.com/(?:watch|title)/\d+",
            brands={"nfl": ("nfl christmas", "christmas gameday", "nfl on netflix"), "mlb": ("home run derby",)},
            tabs=("live", "home"),
            note="Live events (NFL on Christmas). A title link plays it."),
    Service("appletv", "Apple TV", tuple(APPLETV_PACKAGES), ("appletv", "atve"),
            base="https://tv.apple.com",
            learn=r"https://tv\.apple\.com/[^\s}'\"]+",
            brands={"soccer": ("mls", "mls season pass", "major league soccer"), "f1": ("formula 1", "f1")},
            tabs=("sports", "mls", "live"),
            live_buttons=("play live",),
            note="MLS (and F1). Game links are pasted on the phone or found on screen."),
)}

# Our channel keys (channels.NETWORKS values) -> the streaming services that carry that channel live.
# Your YouTube TV stays first for these (channels.where); this is the fallback when it can't be used.
NETWORK_SERVICES: dict[str, tuple[str, ...]] = {
    "prime": ("prime",), "leaguepass": ("prime",), "monumental": ("prime",),
    "peacock": ("peacock",), "nbc": ("peacock",), "usa": ("peacock",),
    "paramount": ("paramount",), "cbs": ("paramount",), "cbssn": ("paramount",),
    "espn": ("espn",), "espn2": ("espn",), "espnu": ("espn",), "espnews": ("espn",), "abc": ("espn",),
    "espnplus": ("espn",), "secn": ("espn",), "accn": ("espn",),
    "fox": ("foxone",), "fs1": ("foxone",), "fs2": ("foxone",), "btn": ("foxone",), "foxone": ("foxone",),
    "tnt": ("max",), "tbs": ("max",), "trutv": ("max",), "max": ("max",),
    "nflnetwork": ("nflplus",), "redzone": ("nflplus",), "nflplus": ("nflplus",),
    "netflix": ("netflix",), "appletv": ("appletv",),
}
# Soccer games often list no TV at all: the competition says where it streams in the US.
COMPETITION_SERVICES = {"eng.1": ("peacock",), "uefa.champions": ("paramount",), "uefa.europa": ("paramount",),
                        "ita.1": ("paramount",), "usa.1": ("appletv",), "esp.1": ("espn",), "ger.1": ("espn",)}


def services_for(game) -> list[str]:
    """Every streaming service that could show this game live, best guess first, from the schedule's own
    broadcast names (and, for soccer with none, its competition)."""
    from redzone.channels import NETWORKS
    out: list[str] = []
    for b in getattr(game, "broadcasts", None) or []:
        n = NETWORKS.get(str(b).lower().strip())
        for s in NETWORK_SERVICES.get(n or "", ()):
            if s not in out:
                out.append(s)
    if not out:
        for s in COMPETITION_SERVICES.get(getattr(game, "competition", "") or "", ()):
            out.append(s)
    return out


def find_packages(installed: set[str]) -> dict[str, str]:
    """service key -> its package on this stick: a known name first, else one whose name has a hint in it."""
    found: dict[str, str] = {}
    for key, svc in SERVICES.items():
        hit = next((p for p in svc.packages if p in installed), None)
        if hit is None:
            hit = next((p for p in sorted(installed) if any(h in p.lower() for h in svc.hints)), None)
        if hit:
            found[key] = hit
    return found


def link_candidates(svc: Service, ref: str) -> list[str]:
    """The deep links to try for a ref, best first: a whole link as is; a path under the service's site;
    an id through each template. [] when there's nothing to link to ("find", a channel word, empty)."""
    ref = (ref or "").strip()
    if not ref or ref == "find":
        return []
    if re.match(r"^[a-z][a-z0-9+.-]*://", ref):
        return [ref]
    if ref.startswith("/") and svc.base:
        return [f"{svc.base}{ref}"]
    if svc.links:
        return [t.format(ref=ref) for t in svc.links]
    if svc.base and "/" in ref:
        return [f"{svc.base}/{ref.lstrip('/')}"]
    return []
