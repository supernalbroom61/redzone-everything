"""The producer loop: poll every feed -> merge -> score -> decide -> act -> tell the phone.

Runs forever. Every stage is wrapped so one failure (a feed down, a bad game, a stick
offline) degrades that piece and keeps everything else running.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

from redzone import firstnight
from redzone import bets as betlib
from redzone import production
from redzone import views
from redzone.channels import (REDZONE_TARGET, SETUP_CHANNELS, ChannelMap, channel_key, channel_label, describe,
                              redzone_on)
from redzone.config import Config
from redzone.sharing import ChannelSharing
from redzone.clips import ClipBook
from redzone.highlights import HighlightFinder
from redzone.scoring import plays as highlight_rules
from redzone.scoring import players as bigplayers
from redzone.scoring.importance import close_late
from redzone.control import MAX_SAFE_WAIT_S, NO_SAFE_MOMENT, Controller, Cue
from redzone.decider.decider import REDZONE, TUNE_SLACK_S, Candidate, Decider, Decision, FocusMode, Missed
from redzone.decider.screen import AFTER_PLAY_BUFFER_S, PLAY_LEN_S, DelayBook, leave_gate
from redzone.multiview import Multiview
from redzone.models import COLLEGE, GameState, League, Phase
from redzone.scoring.engine import Personal, Scored, Scorer
from redzone.sources import espn, leagues
from redzone.sources import golf as golfsrc
from redzone.sources import soccer as soccersrc
from redzone.sources.http import Fetcher
from redzone.sources.merge import Merger
from redzone.recorder import Recorder
from redzone.store import Store
from redzone.tvwatch import TvWatch
from redzone.yttv_learn import ChannelLearner

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
URGENT_WAIT_S = 4.0   # an urgent cut that finds a play on screen waits this long for it to end, then is called off


class Engine:
    """One viewer's RedZone.

    At home there's one Engine and it polls the feeds itself. In the cloud (redzone/cloud) one "feed" Engine
    polls every game once, and each subscriber's Engine borrows its games (feed=...) and only scores,
    decides and drives that subscriber's TV. Per-viewer files live under home/ when given."""

    def __init__(self, cfg: Config | None = None, store: Store | None = None, feed: "Engine | None" = None,
                 home: Path | None = None, mac: bool = True):
        self.cfg = cfg or Config()
        highlight_rules.use_config(self.cfg)   # highlight grades and regrades (highlights.* settings) for every judge
        self.store = store or Store()
        self.feed = feed
        self.home = home
        self.mac = mac and feed is None          # caffeinate etc. only for the app on your Mac
        self.channels = ChannelMap(home / "channels.json") if home else ChannelMap()
        self.fetcher = feed.fetcher if feed else Fetcher()
        self.merger = feed.merger if feed else Merger()
        self.scorer = Scorer(self.cfg)
        self.delays = DelayBook(self.cfg.get("delay.default"), self.cfg.get("delay.sigma_default"))
        self._restore_delays()
        self.decider = Decider(self.cfg, self.delays)
        self.control = Controller(self.cfg, self.channels, devices_path=home / "devices.json" if home else None)
        self.sharing = ChannelSharing(self.cfg, self.channels)   # channel codes that link themselves
        self.decider.learned_cost = self.control.tune_cost
        self.highlights = HighlightFinder(self.cfg)
        # Official highlight clips matched to their plays (clips.py): one book per feed, shared by subscribers.
        self._clipbook = feed._clipbook if feed is not None else ClipBook(self.cfg, self.fetcher)
        self.highlight_now: dict | None = None   # the clip on the TV right now (for the phone)
        self._bet_score: dict[str, tuple] = {}   # game -> (away, home) at the last poll, to tell who scored
        self._box: dict[str, tuple[dict, dict]] = {}  # game -> (the summary, its players' live stats)
        self.popins: list[dict] = []             # big plays elsewhere, shown on the phone while your game finishes
        self._popped: set[str] = set()
        self._clips: dict[str, object] = {}     # play id -> its found highlight clip (TVs that can't rewind)
        self._clip_hunts: set[str] = set()      # play ids being looked for now
        self.tv = TvWatch(self)          # sharing the TV: back off when you use it, remote shortcuts, heads-up
        self.yttv = ChannelLearner(self)  # YouTube TV channel codes read off the stick (no typing)
        self.multiview = Multiview(self)  # several games at once (opt-in: multiview.enabled)
        self.extra_hot = lambda: set()   # feed engine: games some subscriber is watching (poll them fast)
        self.extra_college = lambda: set()   # feed engine: college teams some subscriber follows
        self.golf = feed.golf if feed is not None else golfsrc.GolfTracker()
        self._fpl_boot = None        # (fetched at, bootstrap-static)
        self.fpl_squad = None        # fantasy.fpl.Squad: your FPL team this gameweek
        self.fpl_dir: dict = {}      # FPL player id -> FplPlayer (shared directory, from bootstrap-static)
        self._fpl_memo = None
        self._follow_seen: deque = deque(maxlen=600)   # (game, play) already announced
        self._scorebug_sent: tuple[dict | None, float] = (None, 0.0)   # the TV score strip as last sent
        self._follow_memo: dict[str, str] = {}         # play id -> label, kept so a play stays tagged
        self.boosted: set[str] = set()
        self.skipped: dict[str, float] = {}   # game -> skip expires at
        self.live_since: dict[str, float] = {}   # game -> when we first saw it live (for "just started")
        self.suggest_seen: set[str] = set()      # "add to Auto?" prompts you answered or dismissed
        self.scored: dict[str, Scored] = {}
        self.where: dict[str, object] = {}
        self.last_decision = None
        self.subscribers: set[asyncio.Queue] = set()
        # Phone <-> TV: every pushed state has a number (rev) so a phone never goes back to an older one, and
        # boot changes when Pulse restarts. Commands carry an id: a retry after a Wi-Fi blip is answered from
        # here instead of being done twice.
        self.rev = 0
        self.boot = uuid.uuid4().hex[:8]
        self._cmds: OrderedDict[str, dict] = OrderedDict()
        self.last_cmd: dict | None = None        # {id, action, by, at, text, game_id}: the last thing someone did
        self._shown: tuple[str | None, float] = (None, 0.0)   # (game, since) as the TV last showed it
        self._last_payload: str | None = None    # the last pushed state (JSON)
        self.source_status: dict[str, dict] = feed.source_status if feed else {}
        self._caffeinate: subprocess.Popen | None = None
        self._last_logged_reason = ""
        self._tick = 0
        self.started = time.time()
        self.summaries: dict[str, dict] = feed.summaries if feed else {}  # latest raw summary per live game
        self.recorder = feed.recorder if feed else Recorder()
        self._last_snapshot = 0.0
        self.mic = None
        self.player_dir: dict | None = None   # Sleeper's NFL player list (search + your picked players)
        self._fan_memo: tuple = ((), None)
        self.fantasy_leagues: list = []   # one fantasy.Matchup per league, for the phone page
        self.fantasy_feed: deque = deque(maxlen=30)   # (time, game_id, label): your players' recent plays
        self._suspended_focus: tuple | None = None   # (game, mode) paused for garbage time
        self._mic_used: set[tuple[str, float]] = set()
        self._replay_due = None      # the replay sent to the TV that hasn't landed yet
        # First night on the stick: one line per switch in data/first_night_log.txt (only while it's on).
        self.night = firstnight.NightLog(self.cfg, home / firstnight.LOG_NAME if home else None)
        self._last_mic = 0.0

    @property
    def clips(self) -> ClipBook:
        """Highlight clips matched to plays (read it: latest(), for_play(), recaps(); the poll feeds it)."""
        return self._clipbook

    # ------------------------------------------------------------------ loop

    async def run(self) -> None:
        """Three loops: data (adaptive 3-10s), decisions (every second), housekeeping."""
        await self.control.start()
        if self.cfg.get("screen.mic_calibration", False):
            self.set_mic(True)
        loops = [self._decide_loop(), self._house_loop(), self._links_loop(), self._fantasy_loop(), self._tv_loop(),
                 self._remote_loop(), self._due_loop(), self.sharing.loop(lambda: self.fetcher._client)]
        if self.feed is None:
            loops.append(self._poll_loop())
        await asyncio.gather(*loops)

    async def _poll_loop(self) -> None:
        while True:
            t0 = time.time()
            try:
                await self.poll()
            except Exception:
                log.exception("poll failed")
                self.decider.note_error()
            live = any(g.phase == Phase.LIVE for g in self.merger.games.values())
            soon = any(g.phase == Phase.PRE and g.start_time and 0 < g.start_time - time.time() < 900
                       for g in self.merger.games.values())
            self._keep_awake(live)
            if live:
                interval = self.cfg.get("polling.hot_s", 3)
            else:
                interval = self.cfg.get("polling.live_s") if soon else self.cfg.get("polling.idle_s")
            await asyncio.sleep(max(1.0, interval - (time.time() - t0)))

    async def _decide_loop(self) -> None:
        """Decide every second: gates open and close within seconds, so a 10s cadence
        would miss the moment a play ends on screen or a big play becomes catchable."""
        last_push = 0.0
        while True:
            try:
                self._mic_calibrate()
                changed = self.decide()
                if changed or time.time() - last_push > 5:
                    self.broadcast()
                    last_push = time.time()
            except Exception:
                log.exception("decide failed")
                self.decider.note_error()
            await asyncio.sleep(1.0)

    async def _tv_loop(self) -> None:
        """Every second: the remote, what's on screen, and any switch waiting out its heads-up."""
        while True:
            try:
                await self.tv.step()
            except Exception:
                log.exception("tv watch failed")
            await asyncio.sleep(1.0)

    async def _remote_loop(self) -> None:
        """The TV remote, read as soon as a key comes in (the Pulse app holds the request open), so the phone
        mirrors a remote shortcut at once instead of up to a second later."""
        self.tv.fast = True
        while True:
            try:
                waited = await self.tv.remote_poll()
            except Exception:
                log.exception("remote read failed")
                waited = False
            if not waited:
                await asyncio.sleep(0.25)

    async def _due_loop(self) -> None:
        """A heads-up ends on time (to a tenth of a second), so the TV card and the phone countdown agree."""
        while True:
            try:
                self.tv.due()
            except Exception:
                log.exception("heads-up switch failed")
            await asyncio.sleep(0.1)

    async def _links_loop(self) -> None:
        """Every 5 minutes: find exact Prime Video / ESPN+ event links for today's games."""
        from redzone.sources import eventlinks
        while True:
            try:
                await self.refresh_links(eventlinks)
            except Exception:
                log.exception("event links failed")
            await asyncio.sleep(300)

    async def refresh_links(self, eventlinks) -> int:
        today = datetime.now(ET).strftime("%Y-%m-%d")
        links = await eventlinks.fetch_event_links(self.fetcher._client, today)
        mine = set().union(*[set(v) for v in (self.cfg.get("teams") or {}).values()])
        n = 0
        for g in list(self.merger.games.values()):
            if g.phase == Phase.POST:
                continue
            names_a = {g.away.abbr, g.away.name}
            names_h = {g.home.abbr, g.home.name}
            found = eventlinks.match(links, g.league.value, names_a, names_h, espn_event_id=g.game_id)
            if found:
                self.channels.apply_links(g, found, mine)
                n += 1
        if n:
            self.channels.save()
        return n

    async def _fantasy_loop(self) -> None:
        """Your fantasy lineups (ESPN and/or Sleeper) + live matchup scores, every 5 minutes."""
        from redzone import fantasy
        from redzone.fantasy import sleeper
        while True:
            got = []
            lid = str(self.cfg.get("fantasy.league_id", "") or "").strip()
            user = str(self.cfg.get("fantasy.sleeper.username", "") or "").strip()
            if lid:
                try:
                    tid = self.cfg.get("fantasy.team_id", 0) or None
                    got.append(await fantasy.fetch(self.fetcher._client, lid,
                                                   int(self.cfg.get("fantasy.season", 2026)), tid))
                except Exception:
                    log.exception("ESPN fantasy failed")
            if user:
                try:
                    got += await sleeper.fetch(self.fetcher._client, user,
                                               str(self.cfg.get("fantasy.sleeper.league_id", "") or ""))
                except Exception:
                    log.exception("Sleeper fantasy failed")
                if self.cfg.get("fantasy.nba.sleeper", True):
                    try:
                        got += await sleeper.fetch(self.fetcher._client, user, "", sport="nba")
                    except Exception:
                        log.exception("Sleeper basketball failed")
            from redzone.fantasy import espn as espn_fan
            for sport in ("nba", "nhl"):
                slid = str(self.cfg.get(f"fantasy.{sport}.league_id", "") or "").strip()
                if not slid:
                    continue
                try:
                    got.append(await espn_fan.fetch(self.fetcher._client, slid, espn_fan.season_for(sport),
                                                    self.cfg.get(f"fantasy.{sport}.team_id", 0) or None, sport))
                except Exception:
                    log.exception("ESPN fantasy %s failed", sport)
            self.fantasy_leagues = got
            await self._load_fpl()
            if self.cfg.get("fantasy.follow.players") or user:
                await self.load_player_dir()
            wait = 300 if any(g.phase == Phase.LIVE for g in self.merger.games.values()) or not got else 900
            self._fantasy_wake = asyncio.Event()
            try:
                await asyncio.wait_for(self._fantasy_wake.wait(), wait)
            except asyncio.TimeoutError:
                pass

    def refresh_fantasy(self) -> None:
        """Settings changed (a new FPL team id, say): reload fantasy now instead of at the next poll."""
        ev = getattr(self, "_fantasy_wake", None)
        if ev is not None:
            ev.set()

    async def _load_fpl(self) -> None:
        """Your Fantasy Premier League squad (and the player list, for searching and picks)."""
        from redzone.fantasy import fpl
        tid = int(self.cfg.get("fantasy.fpl.team_id", 0) or 0)
        if not tid and not self.cfg.get("fantasy.fpl.players"):
            self.fpl_squad = None
            return
        boot = await self.load_fpl_dir()
        if boot is None:
            self.fpl_squad = fpl.Squad(error="Couldn't reach Fantasy Premier League")
            return
        self.fpl_squad = await fpl.fetch(self.fetcher._client, tid, boot) if tid else None

    async def load_fpl_dir(self) -> dict | None:
        from redzone.fantasy import fpl
        src = self.feed if self.feed is not None else self
        if src._fpl_boot is None or time.time() - src._fpl_boot[0] > 6 * 3600:
            try:
                boot = await fpl.bootstrap(self.fetcher._client)
                src._fpl_boot = (time.time(), boot)
                src.fpl_dir = fpl.players_from(boot)
            except Exception as e:
                log.warning("FPL player list unavailable: %s", e)
                if src._fpl_boot is None:
                    return None
        self.fpl_dir = src.fpl_dir
        return src._fpl_boot[1]

    @property
    def fpl(self):
        """The FPL players you follow: your squad (bench optional) plus any you picked."""
        from redzone.fantasy import fpl
        ids = tuple(str(x) for x in self.cfg.get("fantasy.fpl.players") or ())
        bench = bool(self.cfg.get("fantasy.fpl.bench", False))
        key = (id(self.fpl_squad), id(self.fpl_dir), ids, bench)
        if self._fpl_memo is None or self._fpl_memo[0] != key:
            self._fpl_memo = (key, fpl.with_picks(self.fpl_squad, self.fpl_dir, list(ids), bench))
        return self._fpl_memo[1]

    async def load_player_dir(self) -> dict:
        from redzone.fantasy import sleeper
        try:
            self.player_dir = await sleeper.players(self.fetcher._client)
        except Exception as e:
            log.warning("Sleeper player list unavailable: %s", e)
        return self.player_dir or {}

    @property
    def fantasy(self):
        """Who you follow right now: your chosen fantasy teams, your chosen starters, and your picks."""
        from redzone import fantasy
        from redzone.fantasy import sleeper
        teams = tuple(self.cfg.get("fantasy.follow.teams") or ())
        only = tuple(self.cfg.get("fantasy.follow.only") or ())
        picks = tuple(self.cfg.get("fantasy.follow.players") or ())
        key = (id(self.fantasy_leagues), id(self.player_dir), teams, only, picks)
        if self._fan_memo[0] != key:
            resolved = sleeper.resolve(self.player_dir or {}, list(picks))
            self._fan_memo = (key, fantasy.select(self.fantasy_leagues, list(teams), list(only), resolved))
        return self._fan_memo[1]

    def fantasy_roster(self) -> list[dict]:
        """Every starter on your chosen teams (before 'only' narrows them): the phone's player checklist."""
        teams = set(self.cfg.get("fantasy.follow.teams") or ())
        only = set(self.cfg.get("fantasy.follow.only") or ())
        out, seen = [], set()
        for m in self.fantasy_leagues:
            if m.error or (teams and m.key not in teams):
                continue
            for st in m.starters:
                if st.mine and st.key not in seen:
                    seen.add(st.key)
                    out.append({"key": st.key, "name": st.name, "pos": st.pos, "team": st.team, "league": m.league, "sport": st.sport,
                                "team_key": m.key,
                                "on": not only or st.key in only})
        return out

    def _follow_labels(self, g) -> dict[str, str]:
        """Plays made by players you follow -> labels, for the timeline (they become chase/replay events).
        Computed per viewer; the shared Play objects are never changed."""
        if g.league == League.GOLF:
            self._golf_banners(g)
            return {}   # golf plays reach the feed after they've aired: banners only, nothing to chase
        if not self.cfg.get("fantasy.follow.enabled", True):
            return {}
        if g.league == League.SOCCER:
            from redzone.fantasy import fpl
            labels, emoji = fpl.follow_labels(self.fpl, g, bool(self.cfg.get("fantasy.fpl.cards", True))), "⚽"
        elif g.league == League.NCAAF:
            from redzone import fantasy
            labels = fantasy.follow_labels(self.college_players(), g,
                                           int(self.cfg.get("fantasy.follow.min_yards", 15)), "off")
            emoji = "🏈"
        else:
            from redzone import fantasy
            nba_mode = str(self.cfg.get("fantasy.follow.nba_plays", "clutch"))
            labels = fantasy.follow_labels(self.fantasy, g, int(self.cfg.get("fantasy.follow.min_yards", 15)),
                                           str(self.cfg.get("fantasy.follow.opponent", "td_only")), nba_mode) \
                if self.fantasy is not None else {}
            if g.league in (League.NBA, League.NHL):   # players you picked outside fantasy, too
                picked = fantasy.follow_labels(self.picked_players(g.league.value), g, 15, "off", nba_mode)
                labels = {**picked, **labels}
            if not labels:
                return {}
            emoji = {League.NBA: "🏀", League.NHL: "🏒"}.get(g.league, "🏈")
        for pid, label in labels.items():
            if (g.game_id, pid) in self._follow_seen:
                continue
            self._follow_seen.append((g.game_id, pid))
            self._follow_memo[pid] = label
            self.fantasy_feed.append((time.time(), g.game_id, label))
            log.info("fantasy: %s (%s)", label, g.matchup)
            # The feed is ~30 s ahead of your stream: hold the banner until the play has aired, no spoilers.
            w = self.where.get(g.game_id)
            wait = self.delays.get(getattr(w, "target", None) or "unknown").mu + 8.0
            try:
                asyncio.get_running_loop().call_later(
                    max(0.0, wait - (time.time() - (g.last_play.wallclock if g.last_play and g.last_play.wallclock
                                                     else time.time()))),
                    self.control.announce, f"{emoji} {label} · {g.matchup}")
            except RuntimeError:
                pass   # no event loop (tests, one-shot tools)
        if len(self._follow_memo) > 2000:
            self._follow_memo = dict(list(self._follow_memo.items())[-1000:])
        return {**{p.id: self._follow_memo[p.id] for p in g.recent_plays if p.id in self._follow_memo}, **labels}

    def _golf_banners(self, g) -> None:
        """A golfer you follow made a birdie (or better): say so on the TV, whatever is on."""
        golfers = self.personal_golfers()
        if not golfers:
            return
        kinds = {k.replace(" ", "_") for k in self.cfg.get("golf.announce") or ()}
        now = time.time()
        for p in g.recent_plays:
            if p.kind not in kinds or not set(p.athletes) & golfers or (g.game_id, p.id) in self._follow_seen:
                continue
            self._follow_seen.append((g.game_id, p.id))
            if p.seen_at and now - p.seen_at > 180:
                continue   # old news (just loaded): don't flood the screen
            label = f"your golfer {p.text}"
            self.fantasy_feed.append((now, g.game_id, label))
            log.info("golf: %s (%s)", label, g.matchup)
            try:
                self.control.announce(f"⛳ {label} · {g.matchup}")
            except RuntimeError:
                pass   # no event loop (tests, one-shot tools)

    def golf_players(self, q: str = "", limit: int = 20) -> list[dict]:
        """Search the golfers in the tournaments we know about (this week's fields)."""
        q = q.strip().lower()
        seen, out = set(), []
        for g in self.merger.games.values():
            if g.league != League.GOLF:
                continue
            for p in g.leaderboard:
                if p["id"] in seen or (q and q not in p["name"].lower()):
                    continue
                seen.add(p["id"])
                out.append({"id": p["id"], "name": p["name"], "pos": p.get("pos") or "",
                            "to_par": golfsrc.fmt_par(p.get("to_par")), "event": g.event_name,
                            "headshot": p.get("headshot") or ""})
        out.sort(key=lambda x: x["name"])
        return out[:limit]

    def picked_players(self, sport: str):
        """Players you follow outside fantasy (<sport>.players: "espn id|Name|TEAM|POS"), as followable starters.
        sport: ncaaf | nba | nhl."""
        from redzone import fantasy
        out = []
        for x in self.cfg.get(f"{sport}.players") or []:
            pid, name, team, pos = (str(x).split("|") + ["", "", "", ""])[:4]
            if pid and team:
                out.append(fantasy.Starter(name or pid, pos, team, True, pid, f"{sport} players", True, sport=sport))
        return fantasy.Matchup(league=f"{sport} players", starters=out) if out else None

    def college_players(self):
        """College football players you follow (ncaaf.players), as followable starters."""
        return self.picked_players("ncaaf")

    async def ncaaf_players(self, q: str = "", limit: int = 25) -> list[dict]:
        """Search the rosters of college teams in this week's games you'd see, and of teams you follow."""
        q = " ".join(q.lower().split())
        if len(q) < 2:
            return []
        mine = set(self.cfg.get("teams.ncaaf") or ())
        teams: dict[str, str] = {}
        for g in self.merger.games.values():
            if g.league == League.NCAAF and (self.in_scope(g) or g.involves(mine)):
                for t in (g.home, g.away):
                    if t.id:
                        teams[t.id] = t.abbr
        return await self._roster_search(League.NCAAF, teams, q, limit)

    async def pro_players(self, league: str, q: str = "", limit: int = 25) -> list[dict]:
        """Search every NBA or NHL roster (ESPN), to follow players outside fantasy."""
        q = " ".join(q.lower().split())
        lg = League(league)
        if len(q) < 2 or lg not in (League.NBA, League.NHL):
            return []
        try:
            rows = (await self.teams()).get(lg.value) or []
        except Exception:
            log.exception("teams directory failed")
            rows = []
        teams = {str(r["id"]): r["abbr"] for r in rows if r.get("id") and r.get("abbr")}
        return await self._roster_search(lg, teams, q, limit)

    async def _roster_search(self, lg: League, teams: dict[str, str], q: str, limit: int) -> list[dict]:
        ids = list(teams)[:60]
        datas = await asyncio.gather(*(self.fetcher.get_json(views.ROSTER_URL.format(espn.PATH[lg], tid),
                                                             min_interval=21600) for tid in ids), return_exceptions=True)
        out, seen = [], set()
        for tid, data in zip(ids, datas):
            if isinstance(data, Exception) or not data:
                continue
            for grp in espn._get(data, "athletes") or []:
                items = grp.get("items") if isinstance(grp, dict) and "items" in grp else [grp]
                for a in items or []:
                    if not isinstance(a, dict) or not a.get("id") or str(a["id"]) in seen:
                        continue
                    name = a.get("displayName") or a.get("fullName") or ""
                    if q not in name.lower():
                        continue
                    seen.add(str(a["id"]))
                    out.append({"id": str(a["id"]), "name": name, "team": teams[tid],
                                "pos": espn._get(a, "position", "abbreviation") or "",
                                "jersey": a.get("jersey") or ""})
        out.sort(key=lambda x: (not x["name"].lower().startswith(q), x["name"]))
        return out[:limit]

    def personal_golfers(self) -> set[str]:
        return {str(x).split("|", 1)[0] for x in self.cfg.get("golf.players") or [] if x}

    def observe(self) -> None:
        """Feed the latest games to this viewer's timelines (after every poll)."""
        for g in self.merger.games.values():
            # [mid-play guard] Also the polls after a game we were following goes Final, so the decider
            # knows it ENDED (and stays for the last play to air) instead of seeing it vanish.
            if g.phase == Phase.LIVE or (g.phase == Phase.POST and g.game_id in self.decider.timelines):
                self.decider.timeline(g.game_id, g.league).observe(g, {**self._bet_labels(g), **self._follow_labels(g)})

    def _bet_labels(self, g) -> dict[str, str]:
        """Plays in a game you bet on that are worth the TV (Bets tab: plays that help your bet / every big play)."""
        last = self._bet_score.get(g.game_id)
        self._bet_score[g.game_id] = (g.away.score, g.home.score)
        mode = str(self.cfg.get("bets.follow", "helps"))
        if mode == "off":
            return {}
        mine = [b for b in self.store.bets() if b.get("game") == g.game_id and not b.get("result")]
        if not mine:
            return {}
        hot = max((self._bet_sweat(g, b) for b in mine), default=0.0) >= 0.5
        return betlib.bet_play_labels(g, mine, mode, last, hot=hot)

    async def _house_loop(self) -> None:
        while True:
            await asyncio.sleep(10)
            try:
                await self.control.keepalive()
                self._tick += 1
                if self._tick % 360 == 0:
                    self.store.prune()
            except Exception:
                log.exception("housekeeping failed")

    async def tick(self) -> None:
        """One full cycle (used by tests and one-shot tools)."""
        self._tick += 1
        if self.feed is None:
            await self.poll()
        else:
            self.observe()
        await self.control.keepalive()
        self.decide()
        self.broadcast()

    # ------------------------------------------------------------------ data

    def _leagues(self) -> list[League]:
        on = self.cfg.get("mode.leagues", {})
        return [lg for lg in League if on.get(lg.value, True)]

    async def poll(self) -> None:
        lgs = self._leagues()
        boards = await asyncio.gather(*(self._scoreboard(lg) for lg in lgs), return_exceptions=True)
        for lg, games in zip(lgs, boards):
            if isinstance(games, Exception) or games is None:
                self.merger.record_error(f"espn:{lg.value}")
                continue
            for g in games:
                self.merger.update("espn_scoreboard", g)
        # Golf has no play-by-play (its plays come from the leaderboard), and of the many college games
        # only the ones someone could be watching get the full play-by-play.
        live = [g for g in self.merger.games.values() if g.phase == Phase.LIVE and g.league in lgs
                and g.league != League.GOLF and (g.league not in COLLEGE or self._college_polled(g))]
        sem = asyncio.Semaphore(6)
        hot = self._hot_games(live)

        async def one(g: GameState):
            every = self.cfg.get("polling.hot_s", 3) if g.game_id in hot else self.cfg.get("polling.live_s", 10)
            async with sem:
                data = await self.fetcher.get_json(self.summary_url(g), min_interval=every - 0.5)
            if not data:
                self.merger.record_error("espn_summary")
                return
            if data is self.summaries.get(g.game_id):
                return  # cached copy, nothing new
            try:
                if g.league == League.SOCCER:
                    s = soccersrc.parse_summary(g.competition, data, time.time())
                else:
                    plays = espn.flatten_plays(g.league, data)
                    s = espn.parse_summary(g.league, data, plays=plays)
                    self.recorder.plays(g, plays, "espn_summary")
            except Exception:
                log.exception("summary parse failed %s", g.game_id)
                s = None
            if s and s.game_id:
                self.summaries[s.game_id] = data
                self.merger.update("espn_summary", s)
        await asyncio.gather(*(one(g) for g in live))
        await self._league_feeds(live)
        try:
            await self._clipbook.refresh(list(self.merger.games.values()), self.summaries, hot)
        except Exception:
            log.exception("clips failed")
        self._source_health()
        self.recorder.race(self.merger)
        await self._archive_finished()
        self.observe()

    async def _archive_finished(self) -> None:
        """A game we watched just ended: save its final play-by-play for future backtests."""
        for gid in [gid for gid in self.summaries
                    if self.merger.games.get(gid) and self.merger.games[gid].phase == Phase.POST]:
            g = self.merger.games[gid]
            data = await self.fetcher.get_json(self.summary_url(g), min_interval=0)
            if data:
                try:
                    self.recorder.archive(g, data)
                except OSError:
                    log.exception("archive failed")
            self.summaries.pop(gid, None)

    def _garbage_focus(self) -> None:
        """Focused game turned into a blowout: roam instead (even for your team), and come back
        automatically if it gets close again. A game you LOCKED stays locked — that was explicit."""
        u = self.decider.user
        if self._suspended_focus:
            gid, mode = self._suspended_focus
            if u.focus_game != gid or u.focus_mode != FocusMode.AUTOPILOT:
                self._suspended_focus = None  # you changed focus yourself meanwhile
                return
            g, s = self.merger.games.get(gid), self.scored.get(gid)
            if g is None or g.phase != Phase.LIVE:
                self._suspended_focus = None
            elif s and not s.garbage:
                u.focus_mode = mode
                self._suspended_focus = None
                self.toast(f"It's close again — back to focusing on {self._name(gid)}")
            return
        gid = u.focus_game
        s = self.scored.get(gid or "")
        if gid and u.focus_mode != FocusMode.AUTOPILOT and s and s.garbage:
            self._suspended_focus = (gid, u.focus_mode)
            u.focus_mode = FocusMode.AUTOPILOT
            self.toast(f"{self._name(gid)} is garbage time — roaming until it's close again")

    def _hot_games(self, live: list[GameState]) -> set[str]:
        """Games worth polling every few seconds: what's on, what's next, anything tense or personal."""
        dec = self.decider
        hot = {dec.current, dec.home_break_visit, dec.user.focus_game} - {None}
        ranked = sorted((self.scored[g.game_id] for g in live if g.game_id in self.scored),
                        key=lambda s: -s.score)
        hot |= {s.game_id for s in ranked[:4]}
        hot |= {s.game_id for s in ranked if s.lock or s.pre_moment or s.personal > 0}
        try:
            hot |= set(self.extra_hot())
        except Exception:
            log.exception("extra_hot failed")
        return hot

    def soccer_comps(self) -> list[str]:
        return [str(c) for c in self.cfg.get("soccer.competitions") or []] or ["eng.1"]

    def summary_url(self, g: GameState) -> str:
        if g.league == League.SOCCER:
            return soccersrc.summary_url(g.competition or "eng.1", g.game_id)
        return espn.summary_url(g.league, g.game_id)

    async def _scoreboard(self, lg: League) -> list[GameState] | None:
        if lg == League.SOCCER:
            comps = self.soccer_comps()
            boards = await asyncio.gather(*(self.fetcher.get_json(soccersrc.scoreboard_url(c), min_interval=10)
                                            for c in comps), return_exceptions=True)
            if all(isinstance(b, Exception) or not b for b in boards):
                return None
            return [g for c, b in zip(comps, boards) if b and not isinstance(b, Exception)
                    for g in soccersrc.parse_scoreboard(c, b, time.time())]
        if lg == League.NCAAF:   # all of Division I: FBS and FCS boards, one list
            boards = await asyncio.gather(*(self.fetcher.get_json(espn.scoreboard_url(lg, group=gr), min_interval=8)
                                            for gr in espn.NCAAF_GROUPS), return_exceptions=True)
            if all(isinstance(b, Exception) or not b for b in boards):
                return None
            seen, out = set(), []
            for b in boards:
                if b and not isinstance(b, Exception):
                    for g in espn.parse_scoreboard(lg, b):
                        if g.game_id not in seen:   # an FBS-vs-FCS game is on both boards
                            seen.add(g.game_id)
                            out.append(g)
            return out
        golf = lg == League.GOLF
        data = await self.fetcher.get_json(espn.scoreboard_url(lg), min_interval=20 if golf else 8)
        if not data:
            return None
        if golf:
            return [self.golf.apply(g) for g in golfsrc.parse_scoreboard(data)]
        return espn.parse_scoreboard(lg, data)

    def in_scope(self, g: GameState) -> bool:
        """College basketball has hundreds of teams: count only the games this viewer would want.
        The NCAA tournament and teams you follow always count; then ncaam.scope decides the rest."""
        if g.league == League.NCAAW:
            return g.tournament   # women's college: March Madness only
        if g.league == League.NCAAF:
            scope = self.cfg.get("ncaaf.scope", "all")
            if scope == "all" or g.tournament or "bowl" in (g.round_name or "").lower():
                return True
            mine = set(self.cfg.get("teams.ncaaf") or ()) | self.college_player_teams()
            if g.involves(mine):
                return True
            return scope != "playoff" and bool(g.home.rank or g.away.rank)
        if g.league != League.NCAAM:
            return True
        scope = self.cfg.get("ncaam.scope", "ranked")
        if scope == "all" or g.tournament:
            return True
        if g.involves(set(self.cfg.get("teams.ncaam") or ())):
            return True
        return scope != "tournament" and bool(g.home.rank or g.away.rank)

    def college_player_teams(self) -> set[str]:
        return {(str(x).split("|") + ["", "", ""])[2] for x in self.cfg.get("ncaaf.players") or []} - {""}

    def _college_polled(self, g: GameState) -> bool:
        if self.in_scope(g):
            return True
        if g.league == League.NCAAW:
            return False   # tournament games only
        try:
            return g.involves(set(self.extra_college()))
        except Exception:
            log.exception("extra_college failed")
            return False

    async def _league_feeds(self, live: list[GameState]) -> None:
        today = datetime.now(ET).strftime("%Y-%m-%d")
        nhl = [g for g in live if g.league == League.NHL]
        if nhl:
            sc = await self.fetcher.get_json(leagues.NHL_SCORE.format(date=today), min_interval=8)
            if sc:
                idx = leagues.nhl_index(sc)
                for g in nhl:
                    gm = leagues.nhl_match(g, idx)
                    if not gm:
                        continue
                    pbp = await self.fetcher.get_json(leagues.NHL_PBP.format(id=gm.get("id")), min_interval=8)
                    try:
                        self.merger.update("nhl", leagues.enrich_nhl(self.merger.games[g.game_id], gm, pbp))
                    except Exception:
                        log.exception("nhl enrich")
        nba = [g for g in live if g.league == League.NBA]
        if nba:
            sb = await self.fetcher.get_json(leagues.NBA_SCOREBOARD, min_interval=5)
            if sb:
                idx = leagues.nba_index(sb)
                for g in nba:
                    gm = leagues.nba_match(g, idx)
                    if gm:
                        try:
                            self.merger.update("nba", leagues.enrich_nba(self.merger.games[g.game_id], gm))
                        except Exception:
                            log.exception("nba enrich")

    def _source_health(self) -> None:
        now = time.time()
        for name, h in self.merger.health.items():
            self.source_status[name] = {"name": name, "ok": (now - h.last_ok) < 120 and not h.benched,
                                        "age_s": round(now - h.last_ok) if h.last_ok else None,
                                        "errors": h.errors, "benched": h.benched}

    # ------------------------------------------------------------------ decide

    def personal(self) -> Personal:
        teams = {League(k): set(v) for k, v in (self.cfg.get("teams") or {}).items() if k in League._value2member_map_}
        sweat, labels = {}, {}
        for b in self.store.bets():
            g = self.merger.games.get(b["game"])
            if not g:
                continue
            s = self._bet_sweat(g, b)
            if s >= sweat.get(g.game_id, 0):
                sweat[g.game_id] = s
                lab = betlib.label(g, b)
                if b.get("slip") and s > 0 and len(self._slip_mates(b)) > 1:
                    others = [o for o in self._slip_mates(b) if o["id"] != b["id"]]
                    if all(betlib.result(self.merger.games.get(o["game"]), o) in ("won", "push") for o in others):
                        lab = lab.replace("your bet:", "last leg of your parlay:")
                labels[g.game_id] = lab
        fan = {}
        fm = self.fantasy
        if fm is not None and fm.starters:
            from redzone import fantasy
            for g in self.merger.games.values():
                b = fantasy.boosts(fm, g, self.cfg.get("score.personal.fantasy_mine"),
                                   self.cfg.get("score.personal.fantasy_opponent"))
                pb = fantasy.picked_boost(fm, g, self.cfg.get("score.personal.picked_on_field", 0)) \
                    or fantasy.live_boost(fm, g, self.cfg.get("score.personal.fantasy_live_player", 3),
                                          self.cfg.get("score.personal.fantasy_live_opponent", 1.5),
                                          self.cfg.get("score.personal.fantasy_live_cap", 12))
                if b and pb:
                    b = (b[0] + pb[0], f"{b[1]} · {pb[1]}")
                if b or pb:
                    fan[g.game_id] = b or pb
        cm = self.college_players()
        if cm is not None:
            from redzone import fantasy
            for g in self.merger.games.values():
                if g.league != League.NCAAF:
                    continue
                b = fantasy.boosts(cm, g, self.cfg.get("score.personal.fantasy_mine"), 0)
                pb = fantasy.picked_boost(cm, g, self.cfg.get("score.personal.picked_on_field", 0))
                if b and pb:
                    b = (b[0] + pb[0], f"{b[1]} · {pb[1]}")
                if b or pb:
                    fan[g.game_id] = b or pb
        for sport in ("nba", "nhl"):   # players you picked outside fantasy: a boost while they're playing
            pm = self.picked_players(sport)
            if pm is None:
                continue
            from redzone import fantasy
            for g in self.merger.games.values():
                if g.league.value != sport:
                    continue
                pb = fantasy.live_boost(pm, g, self.cfg.get("score.personal.fantasy_live_player", 3), 0,
                                        self.cfg.get("score.personal.fantasy_live_cap", 12))
                if pb:
                    cur = fan.get(g.game_id)
                    fan[g.game_id] = (cur[0] + pb[0], f"{cur[1]} · {pb[1]}") if cur else pb
        squad = self.fpl
        if squad is not None and squad.players:
            from redzone.fantasy import fpl
            per, cap = self.cfg.get("score.personal.fpl_player", 4), self.cfg.get("score.personal.fpl_cap", 16)
            for g in self.merger.games.values():
                if g.league == League.SOCCER:
                    b = fpl.boost(squad, g, per, cap)
                    if b:
                        fan[g.game_id] = b
        # A close fantasy matchup: the live games with the players who'll decide it get a boost.
        per = float(self.cfg.get("score.personal.fantasy_swing", 6) or 0)
        if per > 0:
            from redzone.fantasy.outlook import swing_boosts
            for look in self.fantasy_outlooks(followed_only=True):
                for gid, (pts, lab) in swing_boosts(look, per).items():
                    cur = fan.get(gid)
                    fan[gid] = (cur[0] + pts, f"{cur[1]} · {lab}") if cur else (pts, lab)
        golfers = self.personal_golfers()
        return Personal(my_teams=teams, bet_sweat=sweat, bet_labels=labels, fantasy=fan, boosted=set(self.boosted),
                        golfers=golfers, stars=self._stars())

    def _prop_leg(self, b: dict):
        """A prop bet's player and stat, with his live box-score row: (leg, row) or (None, None)."""
        if b.get("kind") != "prop":
            return None, None
        leg = bigplayers.parse_leg(b.get("note") or b.get("team") or "", b.get("line"), b.get("side"))
        if leg is None:
            return None, None
        return leg, bigplayers.find(self._box_stats(b.get("game") or ""), leg.player)

    def _box_stats(self, gid: str) -> dict:
        """Players' live stats in a game (from its latest summary), parsed once per new summary."""
        data = self.summaries.get(gid)
        if data is None:
            return {}
        at = self._box.get(gid)
        if at is None or at[0] is not data:
            at = (data, bigplayers.player_stats(data))
            self._box[gid] = at
        return at[1]

    def _stars(self) -> dict[str, tuple[float, str]]:
        """The big players for your bets: game_id -> (points, label) while a player in one of your prop legs is in
        the moment ("Your Kelce TD leg · goal-to-go"). See scoring/players.py."""
        per: dict[str, list] = {}
        for b in self.store.bets():
            g = self.merger.games.get(b.get("game") or "")
            if g is None or g.phase != Phase.LIVE or b.get("result"):
                continue
            leg, row = self._prop_leg(b)
            if leg is None:
                continue
            last = False
            if b.get("slip"):
                others = [o for o in self._slip_mates(b) if o["id"] != b["id"]]
                st = [betlib.result(self.merger.games.get(o["game"]), o) for o in others]
                if "lost" in st:
                    continue    # a dead parlay
                last = bool(others) and all(x in ("won", "push") for x in st)
            r = bigplayers.stake(leg, g, row, c=self.cfg, last_leg=last)
            if r:
                per.setdefault(g.game_id, []).append(r)
        cap = float(self.cfg.get("score.personal_cap", 30))
        return {gid: bigplayers.best(rs, cap) for gid, rs in per.items()}

    def decide(self) -> bool:
        now = time.time()
        for gid, until in list(self.skipped.items()):
            if now >= until:
                self.skipped.pop(gid)
                self.decider.user.muted.discard(gid)
        me = self.personal()
        cands: dict[str, Candidate] = {}
        off: set[str] = set()
        groups = set(self.cfg.get("autopilot.groups") or [])
        picked = bool(self.cfg.get("autopilot.picked", False))   # "Only games I pick": nothing picked = no game
        self.decider.user.pool_groups = bool(groups) or picked
        dry = self.cfg.get("mode.dry_run", True)
        st = self.cfg.get("sunday_ticket", True)
        for gid, g in self.merger.games.items():
            if g.league not in self._leagues() or not self.in_scope(g):
                continue
            try:
                sc = self.scorer.score(g, me)
            except Exception:
                log.exception("score failed %s", gid)
                continue
            self.scored[gid] = sc
            w = self.channels.where(g, sunday_ticket=st, golf_channel=self.cfg.get("golf.channel", "golf"))
            self.where[gid] = w
            if g.phase != Phase.LIVE:
                continue
            self.live_since.setdefault(gid, min(now, g.start_time or now))   # kickoff, not when we noticed
            # In dry run, "likely" targets count so you can see what it would do.
            target = w.target if (w.tunable or dry) else None
            if target and not self.channel_ok(target):
                off.add(gid)   # not one of the channels you let Auto use: like muting it
            elif (groups or picked) and gid not in self.decider.user.only and not (groups and self.in_groups(g, groups)):
                off.add(gid)   # outside the groups you picked for Auto
            cands[gid] = Candidate(sc, target, stale=self.merger.is_stale(gid))
        self._garbage_focus()
        before = self.decider.current
        self.decider.user.off_channel = off
        rz = self._redzone_target(st, dry)
        due = self._replay_due
        if due is not None and self.decider.replaying is due["m"]:
            task, p = due["task"], self.tv.pending
            if (task is not None and not task.done()) or (task is None and p is not None and p["submit"] is due["go"]):
                # The replay's switch hasn't landed yet (heads-up, a slow tune): its end is set when it does.
                self.decider.replay_until = max(self.decider.replay_until, now + 2.0)
        self.decider.clip_mode = not self._rewinds()   # a Samsung replays found clips, not live TV rewound
        d = self.decider.decide(cands, rz if rz and self.channel_ok(rz) else None)
        mv_owns, prep = self.multiview.tick(cands), None
        if mv_owns:
            d, prep = self._multiview_holds(d, before, cands)
        self.last_decision = d
        self._prefetch_clips()
        changed = d.reason != self._last_logged_reason or d.action != "stay"
        if changed:
            self.store.decision(d)
            self._last_logged_reason = d.reason
        self._check_popins()
        if mv_owns and prep is not None:
            self._act(d, before, cands, prep=prep)    # an urgent cut ends Multiview under its own cover
        elif mv_owns:
            pass   # several games are on screen: Multiview has the TV, the one-game switch waits
        elif d.action in ("switch", "replay") and d.target:
            self._act(d, before, cands)
        else:
            self._preload_standby(cands)
        self._scorebug()          # after the switch is under way: a heads-up keeps the old game's score up
        if time.time() - self._last_snapshot > 60:
            self._last_snapshot = time.time()
            self.store.snapshot([(time.time(), gid, s.league.value, s.score, s.moment, s.reason,
                                  "now" if gid == self.decider.current else "")
                                 for gid, s in self.scored.items() if s.raw > 0])
        return changed

    def _multiview_holds(self, d, before, cands):
        """Multiview has the TV: one owner at a time. The one-game Auto's switches and replays are called off
        (the decider takes them back as if never decided: a replay goes back in the queue), except an urgent or
        score cut: to a game in the boxes, that box gets the sound; elsewhere, Multiview ends and the cut goes,
        leaving Multiview under the cut's own cover. Returns (the decision to act on, the leave step or None)."""
        if d.action not in ("switch", "replay") or not d.target:
            return d, None
        mv = self.multiview
        urgent = d.action == "switch" and getattr(d, "urgency", "") in ("cut", "urgent")
        if urgent and not mv.busy and mv.owns_tv:
            if d.target in mv.director.games and d.kind != "crunch" and mv.hear(d.target):
                pass        # the box gets the sound; the one-game switch is called off below
            else:
                prep = mv.hand_over(f"{d.reason} (leaving several games)")
                return d, prep or (lambda: asyncio.sleep(0))
        dec = self.decider
        decided = dec.history[-1][0] if dec.history else time.time()
        dec.call_off(before, d.target, decided)
        return Decision(d.at, "stay", before, "several games on screen", d.state), None

    AUTO_GROUPS = ("fantasy", "myteams", "bets", "nfl", "ncaaf", "nba", "nhl", "ncaa", "golf", "soccer", "mlb")

    def in_groups(self, g: GameState, groups: set[str]) -> bool:
        """Is this game in one of the groups you let Auto switch between (autopilot.groups)?"""
        lg = g.league.value
        if lg in groups or ("ncaa" in groups and g.league in (League.NCAAM, League.NCAAW)):
            return True
        if "myteams" in groups:
            mine = set(self.cfg.get(f"teams.{lg}") or ())
            if lg == "ncaaf":
                mine |= self.college_player_teams()
            golfers = self.personal_golfers() if g.league == League.GOLF else set()
            if g.involves(mine) or (golfers and any(str(p.get("id")) in golfers for p in g.leaderboard or [])):
                return True
        if "bets" in groups and any(b["game"] == g.game_id for b in self.store.bets()):
            return True
        if "fantasy" in groups:
            from redzone import fantasy
            from redzone.fantasy import fpl
            for m in (self.fantasy, self.picked_players("nba"), self.picked_players("nhl"), self.college_players()):
                if m is not None and any(st.mine and fantasy.in_game(st, g) for st in m.starters):
                    return True
            if fpl.in_match(self.fpl, g):
                return True
        return False

    def auto_on(self, gid: str, g: GameState | None = None) -> bool:
        """Would Auto switch to this game on its own? (Not skipped, on an allowed channel, in what you picked.)"""
        g = g or self.merger.games.get(gid)
        u = self.decider.user
        if g is None or gid in u.muted:
            return False
        if not self.channel_ok(getattr(self.where.get(gid), "target", None)):
            return False
        groups = set(self.cfg.get("autopilot.groups") or [])
        if not (u.only or groups):
            return not self.cfg.get("autopilot.picked", False)   # nothing picked: every game (or none, in "Only games I pick")
        return gid in u.only or bool(groups and self.in_groups(g, groups))

    SUGGEST_FOR_S = 900   # a game counts as "just started" for its first 15 minutes live

    def _suggest_view(self) -> list[dict]:
        """Games that just went live, that you'd likely want, but that Auto won't switch to: ask first."""
        now, out = time.time(), []
        for gid, at in self.live_since.items():
            g = self.merger.games.get(gid)
            if (g is None or g.phase != Phase.LIVE or now - at > self.SUGGEST_FOR_S or gid in self.suggest_seen
                    or g.league not in self._leagues() or not self.in_scope(g) or self.auto_on(gid, g)):
                continue
            why = ("your fantasy players are in it" if self.in_groups(g, {"fantasy"}) else
                   "you follow this team" if self.in_groups(g, {"myteams"}) else
                   "you have a bet on it" if self.in_groups(g, {"bets"}) else "")
            if not why:
                continue
            out.append({"game_id": gid, "matchup": g.matchup, "league": g.league.value, "why": why, "since": at,
                        "home": views.team(g.home), "away": views.team(g.away)})
        return sorted(out, key=lambda x: -x["since"])[:3]

    def set_auto(self, gid: str, on: bool) -> tuple[bool, str]:
        """One game's Auto switch. On: Auto may go there. Off: it won't (you can still pick it yourself)."""
        g = self.merger.games.get(gid)
        if g is None:
            return False, "That game isn't on today's list"
        u = self.decider.user
        name = self._name(gid)
        if on:
            u.muted.discard(gid)
            self.skipped.pop(gid, None)
            if not self.auto_on(gid, g):
                u.only.add(gid)   # you've narrowed Auto down: add this one to it
            if not self.auto_on(gid, g):
                return True, f"{name} is on a channel Auto doesn't use. Allow its channel under What Auto switches between"
            return True, f"Auto can switch to {name}"
        u.only.discard(gid)
        self.boosted.discard(gid)
        self.skipped.pop(gid, None)   # a 5-minute skip mustn't turn it back on later
        if self.auto_on(gid, g):
            u.muted.add(gid)      # still covered by "every game" or one of your groups: skip it
        return True, f"Auto won't switch to {name}"

    def channel_ok(self, target: str | None) -> bool:
        """autopilot.channels: the channels Auto may switch to (empty = any)."""
        allowed = self.cfg.get("autopilot.channels") or []
        return not allowed or channel_key(target) in allowed

    def _autopilot_view(self) -> dict:
        """What Auto switches between: your picked games, your allowed channels, and today's channels."""
        u = self.decider.user
        allowed = list(self.cfg.get("autopilot.channels") or [])
        today: dict[str, dict] = {}
        for gid, g in self.merger.games.items():
            if g.phase == Phase.POST or g.league not in self._leagues() or not self.in_scope(g):
                continue
            k = channel_key(getattr(self.where.get(gid), "target", None))
            if k:
                c = today.setdefault(k, {"key": k, "label": channel_label(k), "games": 0, "live": 0})
                c["games"] += 1
                c["live"] += g.phase == Phase.LIVE
        if self._redzone_target(bool(self.cfg.get("sunday_ticket", True)), True):
            today.setdefault("redzone", {"key": "redzone", "label": "NFL RedZone", "games": 0, "live": 1})
        for k in allowed:   # keep the ones you picked listed even with nothing on them today
            today.setdefault(k, {"key": k, "label": channel_label(k), "games": 0, "live": 0})
        chans = sorted(today.values(), key=lambda c: (-c["live"], -c["games"], c["label"]))
        groups = list(self.cfg.get("autopilot.groups") or [])
        live = [g for g in self.merger.games.values() if g.phase == Phase.LIVE and g.league in self._leagues()
                and self.in_scope(g)]
        counts = {k: sum(self.in_groups(g, {k}) for g in live) for k in self.AUTO_GROUPS}
        on_live = [g.game_id for g in live if self.auto_on(g.game_id, g)]
        return {"only": sorted(u.only), "channels": allowed, "channels_today": chans,
                "groups": groups, "group_live": counts, "live": len(live), "live_on": len(on_live),
                "picked": bool(self.cfg.get("autopilot.picked", False)),
                "everything": not (u.only or groups or allowed or u.muted or self.cfg.get("autopilot.picked", False))}

    def _redzone_target(self, sunday_ticket: bool, dry: bool) -> str | None:
        """NFL RedZone's tuner target while it's on the air (and you've pasted its link)."""
        if not sunday_ticket or not redzone_on(self.merger.games.values()):
            return None
        return REDZONE_TARGET if dry or self.channels.yttv_code(REDZONE_TARGET) else None

    # --- pop-ins: a big play elsewhere while your game is in its finish ------------------------
    POPIN_KEEP_S = 15 * 60

    def _protected(self) -> str:
        """Why Auto won't leave the game on now ("final two minutes", "crunch time"), or "" if it would."""
        cur = self.decider.current
        sc = self.scored.get(cur or "")
        if sc is None:
            return ""
        return sc.lock or ("crunch time" if getattr(sc, "crunch", False) else "")

    def _check_popins(self) -> None:
        mode = str(self.cfg.get("popin.mode", "finish") or "finish")
        now = time.time()
        self.popins = [p for p in self.popins if now - p["at"] < self.POPIN_KEEP_S]
        if mode == "off":
            return
        why = self._protected()
        if mode == "finish" and not why:
            return
        cur = self.decider.current
        for m in list(self.decider.queue):
            key = f"{m.game_id}:{m.pid}"
            if key in self._popped or m.game_id == cur or m.seen_live or now - m.t > 600:
                continue
            self._popped.add(key)
            item = {**self._queue_item(m), "id": m.pid, "at": now, "why": why, "video": None, "title": "",
                    "state": "finding"}
            self.popins.insert(0, item)
            del self.popins[4:]
            self._find_popin_clip(item, m)
            self.broadcast()

    def _find_popin_clip(self, item: dict, m: Missed) -> None:
        """Look for the play's clip now and then every minute: the leagues post them a few minutes after."""
        g = self.merger.games.get(m.game_id)
        if g is None:
            item["state"] = "none"
            return
        teams = self._team_names(g)

        async def run():
            for _ in range(12):
                if item not in self.popins:
                    return
                try:
                    clip = await self.highlights.find(m.pid, g.league.value, m.label, teams, m.t)
                except Exception:
                    clip = None
                if clip is not None:
                    item.update(video=clip.video_id, title=clip.title, state="ready")
                    self.broadcast()
                    return
                await asyncio.sleep(60)
            item["state"] = "none"
            self.broadcast()
        try:
            asyncio.get_running_loop().create_task(run())
        except RuntimeError:     # no event loop (tests calling decide() directly)
            pass

    @staticmethod
    def _team_names(g) -> list[str]:
        teams = []
        for t in (g.home, g.away):
            name = getattr(t, "name", "") or ""
            teams += [x for x in (name, name.split()[-1] if name else "", getattr(t, "abbr", "")) if x]
        return teams

    def _prefetch_clips(self) -> None:
        """A TV that can't rewind: look for each missed play's clip as soon as it's queued, and every
        minute after (the leagues post them a few minutes late), so a break only plays clips that are
        ready and doesn't spend its time looking."""
        dec = self.decider
        dec.clip_mode = not self._rewinds()
        if not dec.clip_mode or not self.cfg.get("highlights.youtube_app", False):
            return     # replays happen on the game's own stream (rewind), or not at all: no YouTube app
        for m in list(dec.queue):
            g = self.merger.games.get(m.game_id)
            if m.pid in dec.clips_ready or m.pid in self._clip_hunts or g is None:
                continue
            self._clip_hunts.add(m.pid)
            teams = self._team_names(g)

            async def hunt(m=m, league=g.league.value, teams=teams):
                try:
                    while m in dec.queue and not m.replayed:
                        try:
                            clip = await self.highlights.find(m.pid, league, m.label, teams, m.t)
                        except Exception:
                            clip = None
                        if clip is not None:
                            self._clips[m.pid] = clip
                            dec.clip_len[m.pid] = self._clip_play_s(clip)
                            dec.clips_ready.add(m.pid)
                            return
                        await asyncio.sleep(60)
                finally:
                    self._clip_hunts.discard(m.pid)
            try:
                asyncio.get_running_loop().create_task(hunt())
            except RuntimeError:     # no event loop (tests calling decide() directly)
                self._clip_hunts.discard(m.pid)
        # forget clips for plays that have left the queue
        queued = {m.pid for m in dec.queue} | ({dec.replaying.pid} if dec.replaying else set())
        for pid in [p for p in self._clips if p not in queued]:
            self._clips.pop(pid, None)
            dec.clips_ready.discard(pid)
            dec.clip_len.pop(pid, None)

    def _clip_play_s(self, clip) -> float:
        """How long the TV stays on a clip: its own length and a beat, so YouTube's end screen never
        sits there; a fixed guess when the length isn't known; a long package is cut at clip_max_s."""
        secs = float(getattr(clip, "seconds", 0) or 0)
        if secs <= 0:
            return float(self.cfg.get("highlights.clip_s", 35))
        return max(8.0, min(secs + 1.5, float(self.cfg.get("highlights.clip_max_s", 60))))

    def _rewinds(self) -> bool:
        c = self.control
        st = c.main or (c.sticks[0] if c.sticks else None)
        return st is None or getattr(st, "can_rewind", True)

    def _play_highlight(self, m: Missed, on_done=None) -> None:
        """A TV that can't rewind (Samsung): play the missed play's clip in YouTube instead, then go back."""
        g = self.merger.games.get(m.game_id)
        if g is None:
            return
        teams = self._team_names(g)
        if not self.cfg.get("highlights.youtube_app", False):
            # YouTube's clips aren't live or recent enough, and opening the YouTube app over YouTube TV starts
            # the Samsung's split screen. Replays need rewind on the game's own stream (samsung-switch-test).
            m.replayed = True
            if self.decider.replaying is m:
                self.decider.replaying = None
                self.decider.replay_until = 0.0
            self.toast("Replays on this TV need rewind: run samsung-switch-test.bat once")
            self.broadcast()
            return

        async def run():
            # Found ahead of the break (see _prefetch_clips), or look now.
            clip = self._clips.pop(m.pid, None) or await self.highlights.find(m.pid, g.league.value, m.label, teams, m.t)
            self.decider.clips_ready.discard(m.pid)
            dec = self.decider
            if clip is None:
                m.replayed = True
                if dec.replaying is m:      # no clip: stay where we are instead of "replaying" nothing
                    dec.replaying = None
                    dec.replay_until = 0.0
                log.info("highlight: no clip yet for %s", m.label)
                self.broadcast()
                return
            self.highlight_now = {"title": clip.title, "label": m.label, "game_id": m.game_id, "video": clip.video_id,
                                  "reason": getattr(m, "why", "")}
            tune = self.control.tune_cost("youtube") or 12.0
            dec.replay_until = time.time() + tune + self._clip_play_s(clip)   # back the moment the clip ends
            dec.clip_len.pop(m.pid, None)

            def done(out):
                if not out.ok and not out.dry_run:
                    self.highlight_now = None
                if on_done:
                    on_done(out)
                self.broadcast()
            self.control.submit(clip.target, None, done)
            self.broadcast()
        asyncio.create_task(run())

    def _act(self, d, before, cands, prep=None) -> None:
        if d.action == "replay" and d.replay and not self._rewinds():
            self._play_highlight(d.replay)
            return
        if d.action == "switch":
            self.highlight_now = None
        # A catch-up replay can be of a game that just ended (no longer a live candidate).
        target = cands[d.target].target if d.target in cands else self.decider.target_of(d.target)
        back = None
        if d.action == "replay" and d.replay:
            back = self._replay_cue(d.replay, target)
        cmd_ts = time.time()
        event_ts = d.replay.t if d.replay else None
        dec = self.decider
        decided = dec.history[-1][0] if dec.history else cmd_ts    # when the decider took the TV off `before`
        was = dec.on_screen_at(decided - 0.001)                     # what the screen showed until then
        label = "replay" if d.action == "replay" else d.target
        cost = dec._cost(target) if hasattr(dec, "_cost") else 5.0
        urgency = getattr(d, "urgency", "")
        due = {"m": d.replay, "task": None} if d.action == "replay" and d.replay else None
        heads_up: dict = {}     # did a heads-up keep `before` on screen first? (for the first-night log)
        # Until the cover goes up, the old picture is still on screen: the decider hears so (a play you watched
        # while the switch waited is never offered back to you as a "catch-up" replay).
        self._screen_was(decided, decided, (decided, was))

        def cover(t):     # the cover is up: the old game has left the screen, the new one plays after the tune
            self._screen_was(decided, decided, (decided, was), (t, None), (t + cost + TUNE_SLACK_S, label))

        def called_off():   # no safe moment came: still on `before`, nothing happened on the TV, decide again
            if due is not None and self._replay_due is due:
                self._replay_due = None
            dec.call_off(before, d.target, decided)
            log.info("switch to %s called off: no safe moment to leave %s", d.target, before)
            self.broadcast()

        def done(out):
            if due is not None:
                if self._replay_due is due:
                    self._replay_due = None
                if out.ok or out.detail != NO_SAFE_MOMENT:
                    self._replay_landed(d.replay, out)
            self.tv.landed(d.target, out.ok)
            if not out.ok and out.detail == NO_SAFE_MOMENT:
                called_off()
                return
            if out.ok and not out.dry_run and out.confirmed_at and out.cut_at:
                self._screen_was(decided, decided, (decided, was), (out.cut_at, None), (out.confirmed_at, label))
            self.night.switch(by="auto", frm=before, to=label if d.action == "replay" else d.target, kind=d.kind,
                              reason=d.reason, decided=decided, out=out, replay=d.replay if due is not None else None,
                              held=bool(heads_up.get("on")))
            self.store.switch(ts=cmd_ts, frm=before, to_game=d.target, target=target, kind=d.kind, reason=d.reason,
                              event_ts=event_ts, cmd_ts=cmd_ts, confirmed_ts=out.confirmed_at, ok=out.ok,
                              dry_run=out.dry_run,
                              detail={"took": out.took, "detail": out.detail, "switch_s": out.switch_s,
                                      "urgency": urgency})
            if not out.ok and not out.dry_run:
                self.decider.note_error()
                self.toast(f"Couldn't switch: {out.detail[:80]}", "error")
            self.broadcast()

        def go(wait_s: float = 0.0):
            # A score cut leaves the play on screen on purpose: no check. Every other cut checks once more right
            # before the cover goes up (and two sticks before their flip): never in the middle of a play.
            # Leaving Multiview (prep) has no single game to wait on and can't be called off half way.
            may_cut = None if urgency == "cut" or prep is not None else (lambda: self.safe_to_leave(before))
            self.control.submit(target, back, done, may_cut=may_cut,
                                show=self._show(d.target, d.kind, d.replay if d.action == "replay" else None),
                                game=self.merger.games.get(d.target), wait_safe=may_cut is not None,
                                max_wait_s=wait_s, on_cover=cover, prep=prep)
            if due is not None:
                due["task"] = self.control._task
        if due is not None:
            due["go"] = go
            self._replay_due = due      # until it lands, the decider's own timer can't end it (decide())
        # Leaving a replay is no time to ask "stay?": staying would leave the TV on old footage. Go live now.
        # Urgent cuts don't ask either: the score won't wait for a countdown. The cover still goes up.
        if self.control.replay_on is not None or urgency == "cut" or prep is not None:
            go()
            return
        if urgency == "urgent":
            secs = float(self.cfg.get("remote.heads_up_urgent_s", 0) or 0)
            heads_up["on"] = self.tv.hold(d.target, before, go, secs=secs, safe=lambda: self.safe_to_leave(before),
                                          call_off=called_off, max_wait_s=URGENT_WAIT_S)
            if not heads_up["on"]:
                go(URGENT_WAIT_S)
            return
        heads_up["on"] = self.tv.hold(d.target, before, go, safe=lambda: self.safe_to_leave(before),
                                      safe_at=lambda t: not self._known_play_on_screen(before, t), call_off=called_off)
        if not heads_up["on"]:
            go(MAX_SAFE_WAIT_S)

    def _screen_was(self, decided: float, since: float, *entries) -> None:
        """Tell the decider what the screen really showed from `since` on. It assumes a cut starts the moment it
        decides and takes the usual time; a heads-up keeps the old game on (you SEE its plays: never replay them)
        and the stick says when the new stream really played. Only while no newer decision has come since."""
        dec = self.decider
        log_ = getattr(dec, "_screen_log", None)
        if log_ is None or not dec.history or dec.history[-1][0] != decided:
            return
        keep = [x for x in log_ if x[0] < since]
        log_.clear()
        log_.extend(keep + list(entries))

    def _restore_delays(self) -> None:
        """Each channel's delay from earlier nights ("I just saw it" taps, the mic): replays land right from
        the first one instead of on the app's guess."""
        days = float(self.cfg.get("delay.remember_days", 7) or 0)
        if days <= 0:
            return
        try:
            self.delays.restore(self.store.calibrations(time.time() - days * 86400))
        except Exception:     # an old or broken database never stops Pulse from starting
            log.exception("couldn't load earlier delay measurements")

    def _replay_cue(self, m: Missed, target: str | None) -> Cue:
        """Where a replay lands and how long it runs: from a few seconds before the snap (more when we're unsure
        of this channel's delay) to a beat after the play, capped at replay.max_s. Other missed plays of the same
        game that fit in that stretch ride along, so they're never replayed again one by one (no ping-pong)."""
        dec = self.decider
        now = time.time()
        g = self.merger.games.get(m.game_id)
        play_len = PLAY_LEN_S.get(g.league, 8.0) if g else 8.0
        delay = self.delays.get(target or "unknown")
        lead = float(self.cfg.get("replay.lead_s", 4)) + min(delay.current_sigma(now), 5.0)
        tail = 3.0
        cap = float(self.cfg.get("replay.max_s", 30))
        group = [m]
        same = [q for q in dec.queue if q is not m and q.game_id == m.game_id and not q.replayed]
        for q in sorted(same, key=lambda q: abs(q.t - m.t)):
            lo, hi = min(x.t for x in group + [q]), max(x.t for x in group + [q])
            if hi - lo + lead + play_len + tail <= cap:
                group.append(q)
        for q in group[1:]:
            q.replayed = True
            if q in dec.queue:
                dec.queue.remove(q)
            dec.done_replays.append(q)
        lo, hi = min(x.t for x in group), max(x.t for x in group)
        length = min(cap, max(float(self.cfg.get("replay.min_s", 12)), hi - lo + lead + play_len + tail))
        return Cue(start=lo - play_len - lead, delay=delay.mu, length=length)

    def _replay_landed(self, m: Missed, out) -> None:
        """The stick says where the replay really landed: it ends exactly when the replayed play has run, then
        Pulse goes back to live. A replay that never started ends now instead of holding the TV."""
        dec = self.decider
        if dec.replaying is not m or out.dry_run:
            return
        if not out.ok:
            dec.replay_until = time.time()
        elif out.replay_s and out.confirmed_at:
            dec.replay_until = out.confirmed_at + out.replay_s

    def _show(self, gid: str | None, kind: str = "", replay: Missed | None = None) -> dict | None:
        """The TV graphics for a cut to this game (a stick with the Pulse app only; see redzone/production.py):
        the bumper while it loads and, for a rewound replay, the REPLAY bug for as long as the replay runs."""
        if not self.control.graphics_on():
            return None
        g = self.merger.games.get(gid or "")
        show: dict = {}
        if self.cfg.get("agent.bumper", True):
            sc = self.scored.get(gid or "")
            b = production.bumper(g, kind, self._name(gid), getattr(sc, "why", "") if kind != "replay" else "")
            if replay is not None:     # the cut itself: which play is coming
                b.update(title="REPLAY", line=production._clip(replay.label), meta=g.matchup if g else "")
            show["bumper"] = b
        if replay is not None and self.cfg.get("agent.replay_bug", True):
            show["replay"] = production.replay(replay.label, g, getattr(replay, "why", ""))
            left = self.decider.replay_until - time.time() if self.decider.replaying is replay else 0
            show["replay_s"] = max(8.0, min(left + 5, 120.0)) if left > 0 else 40.0
        return show or None

    def _scorebug(self) -> None:
        """The optional score strip on the TV (agent.scorebug): sent when it changes, refreshed every minute."""
        want = None
        if self.cfg.get("agent.scorebug", False) and self.control.live_control and self.control.graphics_on():
            d = self.last_decision
            nxt = self.merger.games.get(getattr(d, "want", None) or "") if d else None
            # The game on screen: during a heads-up that's still the one we're leaving.
            on = self.tv.pending["before"] if self.tv.pending else self.decider.current
            want = production.scorebug(self.merger.games.get(on or ""), nxt)
        last, at = self._scorebug_sent
        if want == last and (want is None or time.time() - at < 60):
            return
        self._scorebug_sent = (want, time.time())
        if want is None:
            self.control.graphic("clear", what="scorebug")
        else:
            self.control.graphic("scorebug", 90, **want)

    def _start_st_scan(self) -> tuple[bool, str]:
        codes = self.channels.st_codes
        if not codes:
            return False, "Paste your Sunday Ticket channel links in Settings → Channels first"
        if not self.control.live_control:
            return False, "Turn on TV control first (the scan uses the stick)"
        games = [g for g in self.merger.games.values() if g.league == League.NFL and g.phase != Phase.POST]

        def found(g, code):
            self.channels.st_slots[g.game_id] = code
            self.channels.save()
            self.toast(f"Sunday Ticket: {g.matchup} found")

        async def run():
            got = await self.control.scan_sunday_ticket(codes, games, found)
            self.toast(f"Sunday Ticket scan done: matched {len(got)} games")
        asyncio.create_task(run())
        where = "on the hidden stick" if self.control.two_stick else "— your TV will flip channels for ~2 minutes"
        return True, f"Scanning {len(codes)} Sunday Ticket channels {where}"

    def set_mic(self, on: bool) -> tuple[bool, str]:
        from redzone.screen.audio import MicWatcher
        if on and self.mic is None:
            m = MicWatcher()
            if not m.start():
                return False, f"Couldn't use the microphone: {m.error}"
            self.mic = m
            return True, "Listening for crowd noise to measure your delay (nothing is recorded)"
        if not on and self.mic is not None:
            self.mic.stop()
            self.mic = None
        return True, "Microphone off"

    def _mic_calibrate(self) -> None:
        """Every few seconds: match recent big plays in the game on screen to loudness surges."""
        from redzone.screen.audio import match_delay
        now = time.time()
        if self.mic is None or now - self._last_mic < 5 or self.decider.replaying:
            return
        self._last_mic = now
        gid = self.decider.current
        tl = self.decider.timelines.get(gid or "")
        target = getattr(self.where.get(gid or ""), "target", None)
        if not tl or not target:
            return
        d = self.delays.get(target)
        for e in tl.events:
            key = (gid, e.seen)
            if e.kind != "play" or not e.big or key in self._mic_used or not (now - 150 < e.seen < now - 25):
                continue
            # Only plays we were actually watching when they aired.
            if self.decider.on_screen_at(e.seen + d.mu) != gid:
                continue
            sample = match_delay(e.seen, self.mic.surges(e.seen), expected=d.mu)
            if sample is not None and now > e.seen + sample + 3:
                self._mic_used.add(key)
                d = self.delays.calibrate(target, sample)
                self.store.calibration(target, sample, d.mu, d.sigma)
                log.info("mic calibration %s: %.1fs -> %.1f±%.1f", target, sample, d.mu, d.sigma)

    def safe_to_leave(self, gid: str | None) -> bool:
        """Re-checked right before a two-stick input flip: is a play on screen in the game we're leaving?"""
        if not gid or gid not in self.decider.timelines:
            return True
        if self.decider._ending_still_airing(gid, time.time()) > 0:
            return False
        target = getattr(self.where.get(gid), "target", None) or "unknown"
        gate = leave_gate(self.decider.timelines[gid], self.delays.get(target), time.time(),
                          self.cfg.get("decider.uncalibrated_sigma_s"))
        return gate.safe

    def _known_play_on_screen(self, gid: str | None, t: float) -> bool:
        """Will a play we already know of in this game be on screen at t (a moment soon)? Plays reach the data
        well before they air, so this tells whether a heads-up started now would run out in the middle of one."""
        tl = self.decider.timelines.get(gid or "")
        if tl is None:
            return False
        if self.decider._ending_still_airing(gid, time.time()) > t - time.time():
            return True
        d = self.delays.get(getattr(self.where.get(gid), "target", None) or "unknown")
        margin, play_len = 2 * d.current_sigma(t), PLAY_LEN_S.get(tl.league, 0.0)
        return any(e.lo + d.mu - play_len - margin - 1.0 <= t <= e.seen + d.mu + margin + AFTER_PLAY_BUFFER_S
                   for e in list(tl.events)[-30:] if e.kind == "play")

    def _preload_standby(self, cands: dict) -> None:
        """Two sticks: keep the hidden one on the most likely next game."""
        cur = self.decider.current
        best = max(((gid, x) for gid, x in cands.items() if gid != cur and x.target and not x.stale
                    and not self.decider.user.excluded(gid) and not x.scored.is_break),
                   key=lambda p: p[1].scored.score, default=None)
        if best:
            self.control.preload(best[1].target, self.merger.games.get(best[0]))

    # ------------------------------------------------------------------ user actions

    # Phone actions that change what's on the TV: the bumper (or the heads-up card) already says so there.
    SWITCHES = {"watch", "focus", "back", "replay"}
    # Phone actions the room doesn't need to see on the TV.
    QUIET = {"vote", "label", "saw_it", "popin_seen", "popin_close", "suggest_dismiss", "dry_run", "mic", "scan_st",
             "stay", "boost", "unboost"}

    def command(self, action: str, game_id: str | None = None, value=None, cmd_id: str | None = None,
                by: str = "phone") -> dict:
        """One tap on the phone, end to end: do it, show a short note on the TV, decide again and push the new
        state to every phone. Sending the same cmd_id again (a retry after the phone lost Wi-Fi) gives the same
        answer without doing it twice."""
        cmd_id = str(cmd_id)[:64] if cmd_id else None
        if cmd_id and cmd_id in self._cmds:
            return {**self._cmds[cmd_id], "dup": True}
        t0 = time.time()
        try:
            ok, msg = self.action(action, game_id, value)
        except Exception as e:  # a bad tap never crashes the server
            log.exception("action %s failed", action)
            ok, msg = False, f"Something went wrong: {e}"
        if ok:
            self.last_cmd = {"id": cmd_id, "action": action, "by": by, "at": t0, "text": msg,
                             "game_id": game_id or self.decider.current}
            if by == "phone" and action not in self.QUIET:
                if action not in self.SWITCHES or not self.control.graphics_on():
                    self.tv.confirm(msg)
        try:
            self.decide()
        except Exception:
            log.exception("decide after %s failed", action)
        self.broadcast(force=True)
        res = {"ok": ok, "message": msg, "id": cmd_id, "rev": self.rev, "took_ms": round((time.time() - t0) * 1000, 1)}
        if cmd_id:
            self._cmds[cmd_id] = res
            while len(self._cmds) > 128:
                self._cmds.popitem(last=False)
        return res

    def note_remote(self, key: str) -> None:
        """A remote shortcut on the TV: the phone says so ("Paused from the TV remote")."""
        what = {"PLAY_PAUSE": "resume" if self.decider.user.paused else "pause", "FAST_FORWARD": "skip"}.get(key, key)
        self.last_cmd = {"id": None, "action": what, "by": "remote", "at": time.time(), "text": "",
                         "game_id": self.decider.current}

    def action(self, action: str, game_id: str | None = None, value=None) -> tuple[bool, str]:
        dec, u = self.decider, self.decider.user
        gid = game_id or dec.current
        if action == "focus":
            if not gid:
                return False, "Pick a game to focus on"
            u.focus_game = gid
            u.focus_mode = FocusMode(value or "focus")
            if dec.current != gid:
                dec.manual_switch(gid)
                self._act_manual(gid)
            return True, f"Focused on {self._name(gid)}"
        if action == "autopilot":
            u.focus_game, u.focus_mode = None, FocusMode.AUTOPILOT
            return True, "Autopilot on"
        if action in ("boost", "unboost"):
            (self.boosted.add if action == "boost" else self.boosted.discard)(gid)
            return True, f"{'Boosted' if action == 'boost' else 'Unboosted'} {self._name(gid)}"
        if action in ("only", "unonly"):   # the games Auto switches between
            (u.only.add if action == "only" else u.only.discard)(gid)
            if action == "only":
                u.muted.discard(gid)
            n = len(u.only)
            return True, (f"Auto switches between {n} game{'s' if n != 1 else ''}" if n
                          else "Auto switches between all games again")
        if action == "auto":    # a game's Auto switch
            if not gid:
                return False, "Pick a game"
            self.suggest_seen.add(gid)
            return self.set_auto(gid, bool(value))
        if action == "suggest_dismiss":   # "Not now" on an "add to Auto?" prompt
            if gid:
                self.suggest_seen.add(gid)
            return True, "OK, not adding it"
        if action == "must":    # the star: Must watch (also turns its Auto switch on)
            if not gid:
                return False, "Pick a game"
            if value:
                self.set_auto(gid, True)
                self.boosted.add(gid)
                return True, f"Must watch: {self._name(gid)}"
            self.boosted.discard(gid)
            return True, f"{self._name(gid)} is a normal game again"
        if action == "auto_all":   # every game, every group: back to the start
            u.only.clear()
            u.muted.clear()
            self.skipped.clear()
            self.cfg.update({"autopilot": {"groups": [], "picked": False}})
            return True, "Auto can switch to every game"
        if action == "auto_mine":  # only what's yours: fantasy players, teams/players you follow, your bets
            u.only.clear()
            u.muted.clear()
            self.skipped.clear()
            self.cfg.update({"autopilot": {"groups": ["fantasy", "myteams", "bets"], "picked": False}})
            return True, "Auto follows your teams, fantasy players and bets"
        if action == "auto_none":  # "Only games I pick": start from zero, then turn on just the ones you want
            u.only.clear()
            u.muted.clear()
            self.skipped.clear()
            self.boosted.clear()
            self.cfg.update({"autopilot": {"groups": [], "picked": True}})
            return True, "Auto is off for every game: turn on the ones you want"
        if action == "only_clear":
            u.only.clear()
            return True, "Auto switches between all games again"
        if action in ("mute", "unmute"):
            (u.muted.add if action == "mute" else u.muted.discard)(gid)
            return True, f"{'Muted' if action == 'mute' else 'Unmuted'} {self._name(gid)}"
        if action == "lock":
            u.locked_game = gid
            return True, f"Staying on {self._name(gid)}"
        if action == "unlock":
            u.locked_game = None
            return True, "Pulse can move again"
        if action == "pause":
            if not u.paused:
                self.tv.changed["pause"] = time.time()
            u.paused = True
            self.tv.backed_off = None   # you paused it, not "you're using the TV"
            if self.tv.pending:
                self.tv.stay()
            return True, "Auto-switching paused"
        if action == "resume":
            if u.paused:
                self.tv.changed["pause"] = time.time()
            dec.resume()
            self.tv.resumed()
            return True, "Back on autopilot"
        if action == "stay":   # "press Back to stay": call off the switch the TV banner announced
            return self.tv.stay()
        if action == "skip":
            if not dec.current:
                return False, "Nothing to skip"
            self.tv.changed["skip"] = time.time()
            self.skipped[dec.current] = time.time() + 300
            u.muted.add(dec.current)
            dec.user.manual_until = 0
            return True, f"Skipping {self._name(dec.current)} for 5 minutes"
        if action == "back":
            if not dec.stack:
                return False, "Nowhere to go back to"
            prev = dec.stack.pop()
            dec.manual_switch(prev)
            self._act_manual(prev)
            return True, f"Back to {self._name(prev)}"
        if action == "watch":
            if not gid:
                return False, "Pick a game"
            dec.manual_switch(gid)
            self._act_manual(gid)
            return True, f"Switching to {self._name(gid)}"
        if action == "saw_it":
            return self._calibrate()
        if action == "vote":
            self.store.feedback(dec.current, int(value or 0), context={"reason": getattr(self.last_decision, "reason", "")})
            return True, "Thanks — logged for training"
        if action == "dry_run":
            self.cfg.update({"mode": {"dry_run": bool(value)}})
            return True, "Dry run on: the TV won't be touched" if value else "TV control ON"
        if action == "popin_seen":
            # You watched it on the phone: don't replay it on the TV too.
            pid = str(value)
            self.popins = [p for p in self.popins if p["id"] != pid]
            for m in dec.queue:
                if m.pid == pid:
                    m.replayed = True
            dec.queue = [m for m in dec.queue if not m.replayed]
            return True, "Got it — it won't replay on the TV"
        if action == "popin_close":
            self.popins = [p for p in self.popins if p["id"] != str(value)]
            return True, "Closed — it can still replay on the TV at the next break"
        if action == "replay":
            self.popins = [p for p in self.popins if p["id"] != str(value)]
            m = next((m for m in dec.queue if m.pid == str(value)), None)
            if not m:
                return False, "That replay isn't available anymore"
            x = self.where.get(m.game_id)
            dec._start_replay(m, {m.game_id: Candidate(self.scored[m.game_id], getattr(x, "target", None))},
                              time.time())
            self._act_manual(m.game_id, replay=m)
            return True, f"Replaying: {m.label[:60]}"
        if action == "scan_st":
            return self._start_st_scan()
        if action == "mic":
            ok, msg = self.set_mic(bool(value))
            if ok:
                self.cfg.update({"screen": {"mic_calibration": bool(value) and self.mic is not None}})
            return ok, msg
        if action == "label":
            self.store.label(str(value), dec.current, {"decision": getattr(self.last_decision, "reason", "")})
            return True, f"Labeled: {value}"
        return False, f"Unknown action {action}"

    def _act_manual(self, gid: str, replay: Missed | None = None, kind: str = "user") -> None:
        self.tv.pending = None   # you picked something yourself: that beats the switch Auto announced
        w = self.where.get(gid)
        target = getattr(w, "target", None)
        back = None
        if replay and not self._rewinds():
            self._play_highlight(replay)
            return
        self.highlight_now = None
        if replay:
            back = self._replay_cue(replay, target)

        asked = time.time()

        def done(out):
            if replay:
                self._replay_landed(replay, out)
            self.night.switch(by="you", frm=self.decider.current, to=gid, kind="replay" if replay else "user",
                              decided=asked, out=out, replay=replay)
            self.broadcast()
        # You picked a game while several were on screen: Multiview ends, left under this cut's cover.
        prep = self.multiview.hand_over("you picked a game")
        self.control.submit(target, back, done, prep=prep,
                            show=self._show(gid, "replay" if replay else kind, replay), game=self.merger.games.get(gid))

    def _calibrate(self) -> tuple[bool, str]:
        """You tapped "I just saw it": match the tap to the play that just aired on your screen."""
        dec = self.decider
        gid = dec.current
        tl = dec.timelines.get(gid or "")
        w = self.where.get(gid or "")
        target = getattr(w, "target", None)
        if not tl or not target:
            return False, "Nothing on to calibrate against"
        tap = time.time() - 0.7  # typical reaction time
        d = self.delays.get(target)
        plays = [e for e in tl.events if e.kind == "play" and tap - 150 < e.seen < tap - 3]
        if not plays:
            return False, "No recent play to match — tap right as a play ends"
        e = min(plays, key=lambda e: abs(e.seen + d.mu - tap))
        sample = tap - e.seen
        d = self.delays.calibrate(target, sample)
        self.store.calibration(target, sample, d.mu, d.sigma)
        return True, f"Delay {d.mu:.0f}s (±{d.sigma:.0f}) for {describe(target)}"

    def _picked_by(self, gid: str) -> str:
        """Who put this game on: "phone" or "remote" when someone did it by hand, else "auto"."""
        c = self.last_cmd
        if c and c.get("game_id") == gid and c.get("action") in ("watch", "focus", "back", "replay", "stay"):
            return c.get("by") or "phone"
        return "auto"

    def _name(self, gid: str | None) -> str:
        if gid == REDZONE:
            return "NFL RedZone"
        g = self.merger.games.get(gid or "")
        return g.matchup if g else "that game"

    # ------------------------------------------------------------------ phone

    def game_item(self, gid: str) -> dict | None:
        g = self.merger.games.get(gid)
        if g is None:
            return None
        dec = self.decider
        s = self.scored.get(gid)
        w = self.where.get(gid)
        live = g.phase == Phase.LIVE
        return {
            "id": gid, "league": g.league.value, "league_logo": views.LEAGUE_LOGO.format(g.league.value),
            "matchup": g.matchup, "phase": g.phase.value,
            "status_text": g.status_text or _status(g), "home": views.team(g.home), "away": views.team(g.away),
            "period": g.period, "clock": views.clock_text(g) if live else "",
            "score": s.display if s else 0, "moment": round(s.moment) if s else 0,
            "stakes": round(s.stakes, 2) if s else 1.0, "personal": round(s.personal) if s else 0,
            "reason": s.reason if s else "", "tags": s.tags if s else [],
            "why": s.why if s else "",                 # "why we're here" for the lower third ("Your Kelce TD leg · goal-to-go")
            "key_moment": s.key_moment if s and live else "",   # "goal-to-go", "crunch time", "6-on-5"...
            "is_break": bool(s and s.is_break and live),
            "lock": s.lock if s and live else None, "pre_moment": s.pre_moment if s and live else None,
            "hot": close_late(g),   # flame on the phone: "close" (late, one score) | "wire" (crunch time) | ""
            "where": {"label": getattr(w, "label", "unknown"), "confidence": getattr(w, "confidence", "unknown"),
                      "tunable": getattr(w, "tunable", False), "target": getattr(w, "target", None)},
            "odds": g.odds_text, "mine": g.involves(set((self.cfg.get("teams") or {}).get(g.league.value, []))),
            "boosted": gid in self.boosted, "muted": gid in dec.user.muted, "focus": gid == dec.user.focus_game,
            "in_auto": gid in dec.user.only, "auto_on": self.auto_on(gid, g), "channel": channel_key(getattr(self.where.get(gid), "target", None)),
            "stale": self.merger.is_stale(gid), "start_time": g.start_time, "on_now": gid == self.tv.tv_game(),
            "wp": g.home_win_prob, "situation": views.situation(g), "leaders": g.leaders,
            "spotlight": g.spotlight, "venue": g.venue_info,
            "round": g.round_name, "tournament": g.tournament, "event": g.event_name,
            "leaderboard": views.leaderboard(g, self.personal_golfers()) if g.league == League.GOLF else [],
        }

    async def game_detail(self, gid: str) -> dict | None:
        g = self.merger.games.get(gid)
        if g is None:
            return None
        if g.league == League.GOLF:
            return views.golf_detail(g, self.game_item(gid), self.personal_golfers())
        summary = self.summaries.get(gid)
        if summary is None:
            summary = await self.fetcher.get_json(self.summary_url(g), min_interval=60)
        if g.league == League.SOCCER:
            return views.soccer_detail(g, summary, self.game_item(gid), self.fpl)
        return views.game_detail(g, summary, self.game_item(gid))

    async def teams(self) -> dict:
        return await views.teams(self.fetcher, self.cfg.get("teams") or {}, self.soccer_comps())

    async def team_detail(self, league: str, team_id: str) -> dict:
        lg = League(league)
        gid = next((x.game_id for x in self.merger.games.values()
                    if x.league == lg and team_id in (x.home.id, x.away.id)), None)
        path = None
        if lg == League.SOCCER:
            g = self.merger.games.get(gid) if gid else None
            path = f"soccer/{(g.competition if g and g.competition else self.soccer_comps()[0])}"
        return await views.team_detail(self.fetcher, lg, team_id, self.cfg.get("teams") or {},
                                       self.game_item(gid) if gid else None, path)

    def snapshot(self) -> dict:
        dec = self.decider
        d = self.last_decision
        games = [self.game_item(gid) for gid, g in self.merger.games.items()
                 if g.league in self._leagues() and self.in_scope(g)]
        order = {"live": 0, "pre": 1, "unknown": 2, "post": 3}
        games.sort(key=lambda x: (order.get(x["phase"], 2), -x["score"], x["start_time"] or 0))
        # What the TV shows: during a heads-up that's still the game we're about to leave.
        pend = self.tv.pending
        on_tv = pend["before"] if pend else dec.current
        if pend:
            since = self._shown[1] if self._shown[0] == on_tv else 0.0
        else:
            since = dec.since
            self._shown = (on_tv, dec.since)
        cur = self.merger.games.get(on_tv or "")
        now = None
        if cur:
            s = self.scored.get(cur.game_id)
            replaying = dec.replaying if not pend else None
            now = {**self.game_item(cur.game_id), "game_id": cur.game_id,
                   "where": getattr(self.where.get(cur.game_id), "label", ""),
                   "reason": (d.reason if d and d.action != "stay" and not pend else (s.reason if s else "")) or "",
                   "since": since or None, "kind": "replay" if replaying else "live",
                   "switching": self.control.tuning, "picked_by": self._picked_by(cur.game_id),
                   "replay": {"label": dec.replaying.label, "game_id": dec.replaying.game_id,
                              "play_id": dec.replaying.pid,
                              "clip": (self.highlight_now or {}).get("title")
                              if (self.highlight_now or {}).get("label") == dec.replaying.label else None}
                   if replaying else None}
        if on_tv == REDZONE:
            now = {"game_id": REDZONE, "id": REDZONE, "matchup": "NFL RedZone", "league": "nfl",
                   "league_logo": views.LEAGUE_LOGO.format("nfl"), "where": describe(REDZONE_TARGET),
                   "reason": d.reason if d else "", "since": dec.since, "score": 0, "kind": "live",
                   "replay": None, "home": None, "away": None, "status_text": "Every score, no commercials",
                   "switching": self.control.tuning, "picked_by": self._picked_by(REDZONE)}
        nxt = None
        if pend:   # the heads-up: where the TV goes when the countdown ends, unless someone taps Stay
            wg = self.merger.games.get(pend["game_id"])
            nxt = {"game_id": pend["game_id"], "matchup": pend["matchup"], "at": pend["at"], "headsup": True,
                   "reason": (self.scored[pend["game_id"]].reason if pend["game_id"] in self.scored else ""),
                   "why_waiting": "after this play" if pend["at"] is None or pend.get("after_play") else "",
                   "home": views.team(wg.home) if wg else None, "away": views.team(wg.away) if wg else None}
        elif d and d.action == "stay" and getattr(d, "want", None):
            wg = self.merger.games.get(d.want)
            reason = d.reason.split(" — waiting")[0]
            reason = reason[5:] if reason.startswith("want ") else reason
            nxt = {"game_id": d.want, "matchup": wg.matchup if wg else self._name(d.want),
                   "reason": reason, "why_waiting": d.gate,
                   "home": views.team(wg.home) if wg else None, "away": views.team(wg.away) if wg else None}
        return {
            "ts": time.time(),
            "mode": {"dry_run": self.cfg.get("mode.dry_run", True), "paused": dec.user.paused,
                     "safe": dec.safe_mode, "frozen_until": dec.frozen_until or None,
                     "focus_game": dec.user.focus_game, "focus_mode": dec.user.focus_mode.value,
                     "locked_game": dec.user.locked_game, "state": d.state.value if d else "idle",
                     "tv_control": self.control.live_control, "two_stick": self.control.two_stick,
                     "control_note": self.control.note, "mic": self.mic is not None, "announcer_hint": "",
                     "backed_off": self.tv.view(), "pending_switch": self.tv.pending_view(),
                     "last_cmd": self.last_cmd},
            "rev": self.rev, "boot": self.boot,
            "now": now, "next": nxt, "standby": self._standby_view(), "games": games,
            "autopilot": self._autopilot_view(),
            "big_plays": self._big_plays_view(),
            "suggest": self._suggest_view(),
            "queue": [self._queue_item(m) for m in sorted(dec.queue, key=lambda m: -m.value)[:10]],
            "popins": self.popins,
            "multiview": self.multiview.view(),
            "log": self._log(),
            "server_time": time.time(),
            "delays": [{"target": t, "label": describe(t), "mu": round(x.mu, 1), "sigma": round(x.sigma, 1),
                        "calibrated": x.calibrated_at is not None} for t, x in self.delays.book.items()],
            "health": {"sources": list(self.source_status.values()), "sticks": self.control.status(),
                       "tv": {"state": "unknown"}, "race": self.merger.race_summary(),
                       "adb": self.control.adb_ok},
            "bets": (bv := self.bets_view()), "slips": self.slips_view(bv), "bet_follow": str(self.cfg.get("bets.follow", "helps")), "feedback": self.store.feedback_counts(),
            "fantasy": self._fantasy_view(),
            "follow": self._follow_view(),
            "fpl": self._fpl_view(),
        }

    def _fpl_view(self) -> dict | None:
        from redzone.fantasy import fpl
        sq = self.fpl
        tid = int(self.cfg.get("fantasy.fpl.team_id", 0) or 0)
        if sq is None and not tid:
            return None
        sq = sq or self.fpl_squad
        live = {p.id for g in self.merger.games.values() if g.league == League.SOCCER and g.phase == Phase.LIVE
                for p in fpl.in_match(sq, g)} if sq else set()
        return {"team_id": tid, "manager": sq.manager if sq else "", "team": sq.team_name if sq else "",
                "gameweek": sq.gameweek if sq else None, "points": sq.points if sq else None,
                "error": sq.error if sq else "",
                "players": [{"id": p.id, "name": p.name, "web_name": p.web_name, "pos": p.pos, "team": p.team,
                             "captain": p.captain, "vice": p.vice, "bench": p.bench, "picked": p.picked,
                             "points": p.points, "playing": p.id in live} for p in (sq.players if sq else [])],
                "feed": [{"t": t, "game": gid, "label": lab} for t, gid, lab in reversed(self.fantasy_feed)
                         if getattr(self.merger.games.get(gid), "league", None) == League.SOCCER]}

    def _fantasy_view(self) -> dict | None:
        f = self.fantasy
        if f is None:
            return None
        return {"me": f.me, "opponent": f.opponent, "my_points": f.my_points, "opp_points": f.opp_points,
                "error": f.error, "has_matchup": bool(self.fantasy_leagues and f.me),
                "starters": [{"name": x.name, "pos": x.pos, "team": x.team, "mine": x.mine, "league": x.league, "sport": x.sport,
                              "picked": x.picked, "points": x.points, "proj": x.proj} for x in f.starters],
                "feed": [{"t": t, "game": gid, "label": lab} for t, gid, lab in reversed(self.fantasy_feed)],
                "boards": (boards := self._fantasy_boards()),
                "outlook": self._head_outlook(f, boards)}

    def _head_outlook(self, f, boards) -> dict | None:
        """The matchup the phone shows big: the followed league's projected finals and who'll swing it."""
        looks = self.fantasy_outlooks()
        if not looks:
            return None
        key = getattr(f, "key", "")
        return next((x for x in looks if x["key"] == key), looks[0])

    def fantasy_outlooks(self, followed_only: bool = False) -> list[dict]:
        """Projected finals and win chance, one per fantasy football matchup you have."""
        from redzone.fantasy.outlook import outlook
        chosen = set(self.cfg.get("fantasy.follow.teams") or ())
        games = [g for g in self.merger.games.values() if g.league == League.NFL]
        out = []
        for m in self.fantasy_leagues:
            if m.error or (followed_only and chosen and m.key not in chosen):
                continue
            if not any(st.sport == "nfl" for st in m.starters):
                continue
            look = outlook(m, games)
            if look:
                out.append(look)
        return out

    def _fantasy_boards(self) -> list[dict]:
        """One scoreboard row per fantasy team you have, followed or not: the phone's summary board."""
        from redzone import fantasy
        chosen = set(self.cfg.get("fantasy.follow.teams") or ())
        live = [g for g in self.merger.games.values() if g.phase == Phase.LIVE]
        out = []
        looks = {x["key"]: x for x in self.fantasy_outlooks()}
        for m in self.fantasy_leagues:
            if m.error or not m.key:
                continue
            lk = looks.get(m.key) or {}
            playing = sum(1 for st in m.starters if st.mine and any(fantasy.in_game(st, g) for g in live))
            out.append({"key": m.key, "me": m.me, "opponent": m.opponent, "my_points": m.my_points,
                        "opp_points": m.opp_points, "league": m.league, "provider": m.provider,
                        "sport": next((x.sport for x in m.starters), "nfl"), "on": not chosen or m.key in chosen,
                        "playing": playing, "win": lk.get("win"), "my_proj": lk.get("my_proj"),
                        "opp_proj": lk.get("opp_proj"), "need": lk.get("need", "")})
        return out

    def _follow_view(self) -> dict:
        """Settings → Who to follow: your teams, your starters on them, and the players you picked."""
        pd = self.player_dir or {}
        teams = set(self.cfg.get("fantasy.follow.teams") or ())
        return {"teams": [{"key": m.key, "league": m.league, "me": m.me, "provider": m.provider,
                           "sport": next((x.sport for x in m.starters), "nba" if "-nba" in m.key else
                                         "nhl" if "-nhl" in m.key else "nfl"),
                           "on": not teams or m.key in teams} for m in self.fantasy_leagues if not m.error and m.key],
                "errors": [m.error for m in self.fantasy_leagues if m.error],
                "roster": self.fantasy_roster(),
                "picks": [{"id": pid, **{k: pd[pid][k] for k in ("name", "pos", "team")}} if pid in pd
                          else {"id": pid, "name": f"player {pid}", "pos": "", "team": ""}
                          for pid in self.cfg.get("fantasy.follow.players") or []]}

    BIG_KINDS = ("td", "turnover", "goal", "hr", "red_card", "penalty_goal")

    def _big_plays_view(self, limit: int = 8) -> list[dict]:
        """The latest big plays across today's games (touchdowns, goals, homers, turnovers), newest first,
        with who made them when the summary names them. Your followed players' plays are marked."""
        out = []
        now = time.time()
        for gid, g in self.merger.games.items():
            if g.league not in self._leagues() or g.league == League.GOLF or not self.in_scope(g):
                continue
            plays = list(g.recent_plays)
            if g.last_play and all(p.id != g.last_play.id for p in plays):
                plays.append(g.last_play)
            hoops = g.league in (League.NBA, League.NCAAM, League.NCAAW)
            for p in plays:
                t = p.wallclock or p.seen_at or 0
                if not p.id or now - t > 3 * 3600:
                    continue
                if not (p.kind in self.BIG_KINDS or (p.scoring and not hoops) or self._follow_memo.get(p.id)):
                    continue
                out.append({"game_id": gid, "play_id": p.id, "matchup": g.matchup, "league": g.league.value,
                            "text": p.text, "kind": p.kind, "at": t, "mine": self._follow_memo.get(p.id, ""),
                            "player": None, "headshot": None, "team": None})
        out.sort(key=lambda x: -x["at"])
        out = out[:limit]
        for item in out:   # who made it: the summary's athletes, where we have the summary
            g, summary = self.merger.games.get(item["game_id"]), self.summaries.get(item["game_id"])
            if g is None or summary is None:
                continue
            try:
                p = next((x for x in espn.flatten_plays(g.league, summary) if str(x.get("id")) == item["play_id"]), None)
                a = espn.play_athlete(g.league, p, espn.athletes(g.league, summary)) if p else None
                if a:
                    item.update(player=a["name"], headshot=a["headshot"], team=a.get("team"))
            except Exception:
                log.debug("big play enrich failed", exc_info=True)
        return out

    def _queue_item(self, m) -> dict:
        """A catch-up replay card: who made the play (headshot) and for which team."""
        item = {"game_id": m.game_id, "matchup": self._name(m.game_id), "play_id": m.pid,
                "label": m.label, "at": m.t, "kind": m.kind, "team": None, "headshot": None, "player": None,
                "reason": getattr(m, "why", "")}  # why it's a big play ("go-ahead TD, 0:40 left")
        g, summary = self.merger.games.get(m.game_id), self.summaries.get(m.game_id)
        if g is None or summary is None:
            return item
        try:
            p = next((x for x in espn.flatten_plays(g.league, summary) if str(x.get("id")) == m.pid), None)
            if p:
                a = espn.play_athlete(g.league, p, espn.athletes(g.league, summary))
                if a:
                    item.update(headshot=a["headshot"], player=a["name"], team=a.get("team"))
        except Exception:
            log.debug("queue item enrich failed", exc_info=True)
        return item

    def _standby_view(self) -> dict | None:
        t = self.control.hidden_target
        if not (self.control.two_stick and t):
            return None
        gid = next((g for g, w in self.where.items() if getattr(w, "target", None) == t), None)
        return {"game_id": gid, "matchup": self._name(gid), "where": describe(t), "ready": self.control.hidden_ready}

    def _log(self) -> list[dict]:
        out = []
        for r in self.store.recent_switches(25):
            took = json.loads(r.get("detail") or "{}").get("took") if isinstance(r.get("detail"), str) else None
            out.append({"ts": r["ts"], "kind": r["kind"], "to": r["to_game"], "matchup": self._name(r["to_game"]),
                        "reason": r["reason"], "dry_run": bool(r["dry_run"]), "ok": bool(r["ok"]),
                        "took": took, "logo": _logo_of(self.merger.games.get(r["to_game"] or ""))})
        return out

    def bets_view(self) -> list[dict]:
        out = []
        for b in self.store.bets():
            g = self.merger.games.get(b["game"])
            p = betlib.chance(g, b) if g else None
            out.append({"id": b["id"], "game_id": b["game"], "matchup": g.matchup if g else "game not found",
                        "kind": b["kind"], "team": b["team"], "line": b["line"], "side": b["side"],
                        "note": b["note"], "label": betlib.label(g, b) if g else "",
                        "sweat": round(self._bet_sweat(g, b), 2) if g else 0.0,
                        "status": betlib.result(g, b), "live": bool(g and g.phase == Phase.LIVE),
                        "chance": None if p is None else round(p, 3), "fair": betlib.american(p),
                        "odds": b.get("odds"), "slip": b.get("slip"), "stake": b.get("stake"),
                        "to_win": b.get("to_win"), "slip_odds": b.get("slip_odds"), "result": b.get("result")})
        return out

    def slips_view(self, bets: list[dict] | None = None) -> list[dict]:
        """Parlays: the bets that share a slip, with how many legs are left and the chance it cashes."""
        groups: dict[str, list[dict]] = {}
        for b in bets if bets is not None else self.bets_view():
            if b.get("slip"):
                groups.setdefault(b["slip"], []).append(b)
        return [betlib.slip_view(sorted(v, key=lambda x: x["id"])) for v in groups.values() if len(v) > 1]

    def _bet_sweat(self, g, b: dict) -> float:
        """A bet's sweat, knowing its parlay: a dead parlay doesn't sweat; the last leg sweats extra."""
        s = betlib.sweat(g, b) if g.league in betlib.UNIT else 0.0
        if b.get("kind") == "prop":
            leg, row = self._prop_leg(b)
            ps = bigplayers.prop_sweat(leg, g, row) if leg else None
            if ps is not None:
                s = ps     # its live stat says how close it is (cashed or dead: no sweat)
        if not b.get("slip"):
            return s
        others = [o for o in self._slip_mates(b) if o["id"] != b["id"]]
        st = [betlib.result(self.merger.games.get(o["game"]), o) for o in others]
        if "lost" in st:
            return 0.0
        if others and all(x in ("won", "push") for x in st):
            return min(1.0, s * 1.3 + 0.15) if g.phase == Phase.LIVE else s
        return s

    def _slip_mates(self, b: dict) -> list[dict]:
        return [o for o in self.store.bets() if o.get("slip") == b.get("slip")]

    def channels_view(self) -> dict:
        from redzone.channels import PRETTY
        # Which channels today's games (live or still to come) are on, so the phone can ask for those first.
        tonight: dict[str, list[str]] = {}
        for gid, w in list(self.where.items()):
            g = self.merger.games.get(gid)
            if not g or g.phase == Phase.POST:
                continue
            k = channel_key(getattr(w, "target", None))
            if k:
                tonight.setdefault(k, []).append(g.matchup)
        keys = list(SETUP_CHANNELS) + [k for k in self.channels.custom if k not in SETUP_CHANNELS]
        # "code" is the code in use (yours, or the automatic one); "auto" marks a channel linked automatically
        # (shared or built-in table, or a code Pulse learned), so the phone can offer "Wrong channel? Fix".
        chs = []
        for k in keys:
            src = self.channels.code_source(k)
            chs.append({"key": k, "label": PRETTY.get(k, k), "code": self.channels.code_for(k),
                        "source": src, "auto": src in ("shared", "builtin", "learned"),
                        "custom": k in self.channels.custom, "tonight": tonight.get(k, [])[:6]})
        prime = sum((v for k, v in tonight.items() if k in ("prime", "leaguepass", "monumental")), [])
        return {"channels": chs, "overrides": self.channels.overrides,
                "sharing": {"on": self.sharing.enabled, "connected": self.sharing.active},
                "prime": {"tonight": prime[:6], "bare": self.channels.prime_bare},
                "learn": {**self.yttv.view(), "stick": self.control.main is not None
                          and getattr(self.control.main, "kind", "") in ("adb", "agent", "relay")},
                "other_tonight": {k: v[:6] for k, v in tonight.items()
                                  if k not in keys and k not in ("prime", "leaguepass", "monumental")}}

    async def remote_key(self, key: str) -> tuple[bool, str]:
        """A button from the phone's remote, sent to the TV (to pick the game inside Prime, say)."""
        keys = {"up": "KEYCODE_DPAD_UP", "down": "KEYCODE_DPAD_DOWN", "left": "KEYCODE_DPAD_LEFT",
                "right": "KEYCODE_DPAD_RIGHT", "ok": "KEYCODE_DPAD_CENTER", "back": "KEYCODE_BACK",
                "home": "KEYCODE_HOME", "play": "KEYCODE_MEDIA_PLAY_PAUSE",
                "volup": "KEYCODE_VOLUME_UP", "voldown": "KEYCODE_VOLUME_DOWN", "mute": "KEYCODE_VOLUME_MUTE"}
        code = keys.get(key)
        stick = self.control.main
        if not code:
            return False, "Unknown button"
        if stick is None:
            return False, "No TV connected"
        await stick.key(code)
        return True, ""

    # ------------------------------------------------------------------ push

    def broadcast(self, force: bool = False) -> str | None:
        """Push the state to every phone. Each push gets the next rev. A phone that's behind (asleep, slow
        Wi-Fi) gets only the newest state, never a pile of old ones. Returns the pushed JSON (force: even with
        no phone listening, for a command's answer)."""
        if not self.subscribers and not force:
            return None
        self.rev += 1
        payload = json.dumps(self.snapshot(), default=str)
        for q in list(self.subscribers):
            if q.qsize() > 2:   # drop the older states still waiting; keep toasts
                keep = []
                while not q.empty():
                    item = q.get_nowait()
                    if item[0] != "state":
                        keep.append(item)
                for item in keep[-10:]:
                    q.put_nowait(item)
            q.put_nowait(("state", payload))
        self._last_payload = payload
        return payload

    def toast(self, text: str, level: str = "info") -> None:
        for q in list(self.subscribers):
            q.put_nowait(("toast", json.dumps({"text": text, "level": level})))

    # ------------------------------------------------------------------ mac

    def _keep_awake(self, live: bool) -> None:
        """caffeinate only while games are live, so the Mac sleeps normally otherwise."""
        if not self.mac:
            return
        running = self._caffeinate is not None and self._caffeinate.poll() is None
        if live and not running:
            try:
                self._caffeinate = subprocess.Popen(["caffeinate", "-i", "-s"])
            except OSError:
                self._caffeinate = None
        elif not live and running:
            self._caffeinate.terminate()
            self._caffeinate = None

    async def close(self) -> None:
        self._keep_awake(False)
        if self.feed is None:
            await self.fetcher.close()


def _team(t) -> dict:
    rec = f"{t.wins}-{t.losses}" + (f"-{t.ties}" if t.ties else "") if t.wins is not None and t.losses is not None else ""
    return {"abbr": t.abbr, "name": t.name, "score": t.score, "logo": t.logo, "color": t.color, "record": rec}


def _logo_of(g: GameState | None) -> str:
    return g.home.logo if g else ""


def _status(g: GameState) -> str:
    if g.phase == Phase.PRE and g.start_time:
        return datetime.fromtimestamp(g.start_time, ET).strftime("%-I:%M %p")
    return g.phase.value
