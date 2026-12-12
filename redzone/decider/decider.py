"""The switch decider: a producer that never cuts you off mid-play.

States (shown on the phone):
  IDLE       nothing live
  WATCHING   on a game, free to leave at the next safe gap
  LOCKED     a moment is in progress here (red-zone drive, power play...)
  BREAK      your game is in a break on screen; visiting something else
  PAUSED     you paused auto-switching, locked a game, or just did something by hand
  FROZEN     it caught itself flip-flopping; holding still for a few minutes
  SAFE       repeated errors; holding still until you tap Resume

Hard rules, in order:
  1. Never cut away while a play is on screen (screen.leave_gate). One exception (_score_cut): a
     touchdown already in the data elsewhere would air before a routine snap here ends.
  2. Never leave a LOCKED moment except for a much bigger one, and only at a gate.
  3. Stay at least min_dwell_s; at most N switches per 5 minutes.
  4. Only switch for a clear margin that also pays for the switch's dead air.

NFL RedZone (Sunday afternoons, with Sunday Ticket) is a pseudo-game "redzone": commercial-free,
so it's the place to wait out a break when nothing better is live, and home base when nothing
is close. It has no plays of its own to cut out of, so leaving it needs no gate. Plays it shows
are never counted as "seen": we can't tell which ones it showed.
  5. Crunch time (final 2:00 of a one-score game, or OT) comes first: get there during a
     stoppage before its first snap, stay (your team's always), hop only at safe gaps.
"""
from __future__ import annotations

from typing import Callable

import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum

from redzone.decider.screen import (AFTER_PLAY_BUFFER_S, CONTINUOUS, MIN_BREAK_S, PLAY_LEN_S, DelayBook, Event, Gate,
                                    Timeline, break_on_arrival, catchable, final_play_aired, leave_gate,
                                    resume_play)
from redzone.models import League, Stoppage
from redzone.scoring.engine import Scored
from redzone.scoring.importance import REPLAY_BASE

GONE_MAX_HOLD_S = 90.0  # [mid-play guard] a game that vanished without a final: don't wait on a dead feed forever
REDZONE = "redzone"
# Locks where every snap matters, not just the big ones (scoring/engine.py names them).
CRUNCH_LOCKS = {"final two minutes", "crunch time", "overtime", "empty net"}
UNSEEN_PLAY_LAG_S = 10.0  # a play this recent may not be in the feed yet
# Halftime / intermission visits: return this long before the break could end on screen.
LONG_BREAKS = {"halftime", "intermission"}
LONG_VISIT_MIN_S = 240.0            # only plan a visit if at least this much break is guaranteed
RETURN_BUFFER_S = 60.0              # visiting football/baseball/RedZone: a clean gap is never far away
RETURN_BUFFER_CONTINUOUS_S = 180.0  # visiting basketball/hockey: allow time to reach a whistle
KICKOFF_TO_SNAP_S = 25.0  # kickoff logged -> next scrimmage play logged, at the quickest


def _short(s: Scored) -> str:
    return "your game"


def redzone_scored(score: float) -> Scored:
    """RedZone as a candidate: never on a break, never locked, always worth `score`."""
    return Scored(REDZONE, League.NFL, score, score, score, 1.0, 0.0,
                  "NFL RedZone: every score, no commercials", [], False, None, None, 1.0)


class State(str, Enum):
    IDLE = "idle"
    WATCHING = "watching"
    LOCKED = "locked"
    BREAK = "break"
    PAUSED = "paused"
    FROZEN = "frozen"
    SAFE = "safe"
    REPLAY = "replay"


class FocusMode(str, Enum):
    AUTOPILOT = "autopilot"
    FOCUS = "focus"                 # leave only during its breaks
    FOCUS_MUST_SEE = "focus_must_see"  # ...or for something huge elsewhere


@dataclass
class Decision:
    at: float
    action: str               # "stay" | "switch"
    target: str | None        # game_id
    reason: str
    state: State
    gate: str = ""
    kind: str = ""            # "better", "break_visit", "return", "chase", "must_see", "ended", "start", "replay", "crunch"
    replay: "Missed | None" = None
    want: str | None = None   # the game it wants to switch to while it waits for a safe moment
    urgency: str = ""         # how the TV gets there: "cut", "urgent" or "" (see urgency_of)


# How urgent a cut is. It decides how the TV gets there (engine._act):
#   "cut"     cut in right now, in the middle of a play, on purpose (_score_cut): no heads-up, no waiting
#             for a safe moment. The only time Pulse ever leaves a play on screen.
#   "urgent"  something big is about to air elsewhere (catch it live, must-see, crunch time, a big snap coming
#             up, a touchdown or turnover replay that has to land on its snap): no countdown. The decider only
#             asks for these at a safe gap, so the cut goes at once; if a play has started since, it doesn't
#             go at all (the decider looks again a second later).
#   ""        everything else: the heads-up countdown, ending only on a safe moment.
URGENT_KINDS = {"chase", "must_see", "crunch"}
URGENT_REPLAYS = {"td", "turnover", "goal", "safety"}


def urgency_of(d: "Decision") -> str:
    if d.action not in ("switch", "replay"):
        return ""
    if d.urgency:
        return d.urgency
    if d.kind == "score_cut":
        return "cut"
    if d.kind in URGENT_KINDS:
        return "urgent"
    if d.action == "replay" and d.replay is not None and d.replay.kind in URGENT_REPLAYS:
        return "urgent"
    return ""


@dataclass
class Missed:
    """A big play you didn't see live: a catch-up replay candidate."""
    game_id: str
    pid: str
    label: str
    kind: str
    t: float                  # when it happened (wallclock)
    value: float              # how much you'd want to see it (0-100)
    seen_live: bool = False   # True = "instant replay" of something you did see
    replayed: bool = False
    why: str = ""             # why it matters ("go-ahead TD, 0:40 left"), for the phone and the TV banner
    grade: str = ""           # highlight grade A / B / C (scoring/plays.py)
    replay_s: float = 0.0     # how long the play's replay should run (0 = replay.clip_s)

    def back_s(self, now: float, delay_mu: float, play_len: float, lead_s: float = 3.0) -> float:
        """How far to rewind from the live edge (which shows real time now - delay)."""
        return max(0.0, (now - delay_mu) - (self.t - play_len - lead_s))


TUNE_SLACK_S = 3.0  # a tune can stay black this much longer than its estimated cost
URGENT_BONUS = 40.0  # added (ramping up) to a missed play's value as it nears replay.max_age_s


@dataclass
class UserState:
    paused: bool = False
    locked_game: str | None = None
    focus_game: str | None = None
    focus_mode: FocusMode = FocusMode.AUTOPILOT
    muted: set[str] = field(default_factory=set)
    only: set[str] = field(default_factory=set)   # non-empty: Auto switches between just these games
    pool_groups: bool = False   # Auto groups are on: the engine works out the pool (only + groups) itself
    off_channel: set[str] = field(default_factory=set)   # per decide: off your channels or outside your groups
    manual_until: float = 0.0

    def excluded(self, gid: str | None) -> bool:
        """You told Auto to stay away: muted, or not one of the games you picked to switch between."""
        return bool(gid) and (gid in self.muted or gid in self.off_channel
                              or bool(self.only) and gid not in self.only and gid != REDZONE and not self.pool_groups)

    # off_channel is set by the engine before each decide: games on channels you turned off, and games
    # outside your Auto groups. only stays the set of games you picked one by one.


@dataclass
class Candidate:
    scored: Scored
    target: str | None        # tuner target, e.g. "youtubetv:espn"; None = we don't know where it's on
    stale: bool = False


class Decider:
    def __init__(self, cfg, delays: DelayBook, clock=time.time):
        self.cfg = cfg
        self.delays = delays
        self._clock = clock
        self.user = UserState()
        self.learned_cost: Callable[[str], float | None] | None = None   # set by the engine: measured switch time
        self.current: str | None = None
        self.since: float = 0.0
        self.stack: deque[str] = deque(maxlen=3)   # where we came from, for "go back"
        self.home_break_visit: str | None = None   # game we left only for its break
        self.home_return_at: float | None = None    # long break: head back at this time at the latest
        self.history: deque[tuple[float, str, str]] = deque(maxlen=50)
        self.frozen_until = 0.0
        self.margin_bump_until = 0.0
        self.errors: deque[float] = deque(maxlen=10)
        self.safe_mode = False
        self.timelines: dict[str, Timeline] = {}
        self.log: deque[Decision] = deque(maxlen=500)
        self._screen_break: set[str] = set()
        # Catch-up replays
        self.queue: list[Missed] = []
        self.done_replays: deque[Missed] = deque(maxlen=200)
        self.replaying: Missed | None = None
        self.replay_until = 0.0
        self.after_replay = False
        # Break reels: one or two clips at a commercial, the whole reel at halftime.
        self.clip_mode = False             # the TV can't rewind live TV: replays are found clips (engine sets it)
        self.clips_ready: set[str] = set() # plays whose clip is found and ready to play (engine fills it)
        self.clip_len: dict[str, float] = {}  # play id -> how long its clip runs on the TV (engine fills it)
        self._reel: tuple[tuple | None, int] = (None, 0)   # (which break, replays shown in it)
        self._screen_log: deque[tuple[float, str | None]] = deque(maxlen=400)  # (from, game | "replay" | None=black)
        self._judged: set[tuple[str, str]] = set()
        self._target_of: dict[str, str] = {}
        # Last known candidate per game. A final drops out of the live candidates, but its last
        # plays still air (and stay on the DVR) for a while: keep them judgeable and replayable.
        self._known: dict[str, Candidate] = {}
        # [mid-play guard] state for leaving a game that ended or dropped out of the feed
        self._known_target: dict[str, str] = {}
        self._gone: tuple | None = None   # ((game, arrived at), when it vanished without a final)
        self._last_target = self._known_target   # (crunch-time code's name for the same memory)
        self._undo: tuple | None = None   # (current, since, stack) before the last switch

    # ----- inputs -----------------------------------------------------------

    def timeline(self, game_id: str, league: League) -> Timeline:
        if game_id not in self.timelines:
            self.timelines[game_id] = Timeline(league, clock=self._clock,
                                               big_at=float(self.cfg.get("highlights.big_at", 50)))
        return self.timelines[game_id]

    def note_error(self) -> None:
        now = self._clock()
        self.errors.append(now)
        recent = [t for t in self.errors if now - t < 300]
        if len(recent) >= 3:
            self.safe_mode = True

    def resume(self) -> None:
        self.safe_mode = False
        self.user.paused = False
        self.frozen_until = 0.0
        self.errors.clear()

    def cancel_switch(self, prev: str) -> None:
        """A switch was called off before the TV changed ("press Back to stay"): we're still on prev."""
        now = self._clock()
        if self.stack and self.stack[-1] == prev:
            self.stack.pop()
        self.current = prev
        self.since = now
        self.history.append((now, prev, "user"))
        self._screen_log.append((now, prev))
        self.user.manual_until = now + self.cfg.get("decider.manual_pause_s")

    def call_off(self, prev: str | None, target: str | None, decided: float) -> None:
        """Pulse called its own switch off before the TV changed (no safe moment came in time): we're still on
        prev, the switch never happened (it doesn't count against the pacing), and the next decide() looks again.
        Unlike a Stay this is no hands-off: nobody pressed anything."""
        if self.history and self.history[-1][0] == decided and self.history[-1][1] == target:
            self.history.pop()
        if self.replaying is not None and self.replaying.game_id == target:
            m, self.replaying, self.replay_until = self.replaying, None, 0.0
            m.replayed = False            # never shown: still waiting for its replay
            if m not in self.queue:
                self.queue.append(m)
        if self._undo and self._undo[0] == prev:
            self.since = self._undo[1]
            self.stack.clear()
            self.stack.extend(self._undo[2])
        else:
            self.since = decided
        self.current = prev
        self._undo = None
        if self.home_break_visit == prev:     # the visit never started
            self.home_break_visit, self.home_return_at = None, None
        keep = [x for x in self._screen_log if x[0] < decided]
        self._screen_log.clear()
        self._screen_log.extend(keep + [(decided, prev)])

    def now_showing(self, game_id: str | None, settled: bool = True) -> None:
        """The TV shows this game now without a switch of Auto's: Multiview's sound box (the game you hear), or
        the single game Multiview handed back. Not a switch: no history, no pacing, no ping-pong count.
        settled=False: only the sound moved inside Multiview (the stay clock keeps running)."""
        now = self._clock()
        self.current = game_id
        if settled:
            self.since = now
        self._undo = None
        self._screen_log.append((now, game_id))

    def manual_switch(self, game_id: str) -> None:
        """You picked a game by hand: go there and keep hands off for a bit."""
        self._commit(game_id, kind="user")
        self.user.manual_until = self._clock() + self.cfg.get("decider.manual_pause_s")

    # ----- the decision -----------------------------------------------------

    def decide(self, cands: dict[str, Candidate], redzone: str | None = None) -> Decision:
        """`redzone` is the RedZone channel's tuner target while it's on the air, else None."""
        now = self._clock()
        self._known.update({gid: x for gid, x in cands.items() if x.target})
        cands = self._with_redzone(cands, redzone)
        self._scan_missed(cands, now)
        if self.replaying and now >= self.replay_until:
            self.done_replays.append(self.replaying)
            self.replaying = None
            self.after_replay = True
        d = self._decide(cands, now)
        d.urgency = urgency_of(d)
        if d.action == "switch" and d.target:
            if d.target == self.current and not self.after_replay:
                d = Decision(now, "stay", self.current, "already here", d.state)
            else:
                self._commit(d.target, kind=d.kind)
                self.after_replay = False
        elif d.action == "replay" and d.replay:
            self._start_replay(d.replay, cands, now)
        self.log.append(d)
        return d

    # ----- catch-up replays ---------------------------------------------------

    def target_of(self, game_id: str | None) -> str | None:
        """Where a game is on, remembered after it ends (its last plays can still be replayed);
        also RedZone's channel while it's a candidate."""
        x = self._known.get(game_id or "")
        return x.target if x else self._target_of.get(game_id or "")

    def _replayable(self, x: Candidate | None) -> bool:
        if x is None or not x.target:
            return False
        return x.target.split(":", 1)[0] in self.cfg.get("replay.apps", ["youtubetv"])

    def on_screen_at(self, t: float) -> str | None:
        """What the screen showed at t: a game id, "replay", or None (black, mid-tune)."""
        cur = None
        for at, g in self._screen_log:
            if at <= t:
                cur = g
            else:
                break
        return cur

    def _saw(self, gid: str, start: float, end: float) -> bool:
        """Was this game on screen for the whole stretch? Partly seen counts as missed."""
        if self.on_screen_at(start) != gid:
            return False
        return all(g == gid for at, g in self._screen_log if start < at <= end)

    def _replay_pool(self, cands: dict[str, Candidate]) -> dict[str, Candidate]:
        """Games you can rewind: everything live, plus games that just ended (still on the DVR)."""
        return {**self._known, **cands}

    def _scan_missed(self, cands: dict[str, Candidate], now: float) -> None:
        """After each big play has aired, note whether you saw it. If not, queue a replay."""
        if not self.cfg.get("replay.enabled", True):
            return
        max_age = self.cfg.get("replay.max_age_s", 1800)
        pool = self._replay_pool(cands)
        for gid, tl in self.timelines.items():
            # Finals too: a game is over in the data ~a minute before its last plays air.
            x = pool.get(gid)
            if x is None:
                continue
            d = self.delays.get(x.target or "unknown")
            play_len = PLAY_LEN_S.get(tl.league) or 8.0
            for e in tl.events:
                if e.kind != "play" or not e.wanted or (gid, e.pid or e.label) in self._judged:
                    continue
                air_end = e.seen + d.mu
                if now < air_end + 3:
                    continue
                self._judged.add((gid, e.pid or e.label))
                # Seen only if the screen showed this game from the snap to the whistle.
                seen = self._saw(gid, air_end - play_len, air_end)
                # RedZone whips to every score and turnover: a big play that aired while we sat on it
                # was almost surely shown there. Replaying it is a second look, not a catch-up --
                # except in a game that's yours (team, bet, fantasy): that one you see properly.
                if not seen and e.big and self.cfg.get("replay.trust_redzone", True) \
                        and x.scored.personal < self.cfg.get("decider.crunch.hold_personal", 5):
                    seen = self._saw(REDZONE, air_end - play_len, air_end)
                if now - e.seen > max_age:
                    continue
                kind = e.play_kind if e.play_kind in REPLAY_BASE else ("td" if "touchdown" in e.label.lower() else
                                                             "turnover" if "intercept" in e.label.lower() else "other")
                # How much it matters (worked out from the game around it), plus how much it's yours.
                value = (e.importance or REPLAY_BASE.get(kind, 40)) + min(25.0, x.scored.personal)
                if e.follow:
                    kind = kind if kind in REPLAY_BASE else "fantasy"
                    value += self.cfg.get("replay.fantasy_bonus", 15) * (1.0 if e.follow.startswith("your") else 0.5)
                m = Missed(gid, e.pid or e.label, e.label, kind, e.seen, value, seen_live=seen, why=e.why or e.follow,
                           grade=getattr(e, "grade", ""), replay_s=getattr(e, "replay_s", 0.0))
                # replay.grades (first night: only A): plays of any other grade are never replayed.
                grades = self.cfg.get("replay.grades") or []
                if grades and m.grade not in grades:
                    continue
                if seen:
                    self.done_replays.append(m)  # eligible only as an "instant replay" when all else is dead
                elif self._replayable(x):
                    self.queue.append(m)
        self.queue = [m for m in self.queue if not m.replayed and now - m.t <= max_age and m.game_id in pool]

    def _urgency(self, m: Missed, now: float) -> float:
        """0 while there's time; ramps to 1 as a missed play nears the end of its replay window."""
        urgent = self.cfg.get("replay.urgent_s", 1200)
        if m.seen_live or urgent <= 0:
            return 0.0
        left = self.cfg.get("replay.max_age_s", 1800) - (now - m.t)
        return max(0.0, min(1.0, 1.0 - left / urgent))

    def _replay_value(self, m: Missed, now: float) -> float:
        age = now - m.t
        fresh = 1.0 - 0.5 * min(1.0, age / self.cfg.get("replay.max_age_s", 1800))
        # Last chance to see it: it climbs past dull live play.
        return m.value * fresh * (0.5 if m.seen_live else 1.0) + URGENT_BONUS * self._urgency(m, now)

    def _replay_cost(self, m: Missed, cands) -> float:
        x = self._replay_pool(cands).get(m.game_id)
        if self.clip_mode:   # a found clip plays at its own length, with no rewinding
            return self._cost(x.target if x else None) + (self.clip_len.get(m.pid)
                                                           or self.cfg.get("highlights.clip_s", 35))
        return self._cost(x.target if x else None) + self.cfg.get("replay.seek_s", 6) + self.cfg.get("replay.clip_s", 15)

    # ----- break reels ----------------------------------------------------------

    def _break_key(self, gid: str | None) -> tuple | None:
        """Which break this game is on now (None if it isn't on one in the data)."""
        tl = self.timelines.get(gid) if gid else None
        if tl is None:
            return None
        start, end = tl.last("stop_start"), tl.last("stop_end")
        if start is None or (end is not None and end.seen >= start.seen):
            return None
        # [mid-play guard] the feed can miss the resume: a play logged after the break began proves it's over
        if any(e.kind == "play" and e.seen > start.seen for e in list(tl.events)[-20:]):
            return None
        return (gid, start.seen)

    def _long_break(self, gid: str | None) -> bool:
        """Halftime, an intermission, or any break that typically runs long_break_s or more."""
        tl = self.timelines.get(gid) if gid else None
        start = tl.last("stop_start") if tl else None
        if start is None:
            return False
        if start.label in LONG_BREAKS:
            return True
        typical = self.cfg.get(f"break_lengths_s.{tl.league.value}.{start.label}", 120)
        return typical >= self.cfg.get("replay.reel.long_break_s", 240)

    def _reel_count(self, home: str | None) -> int:
        key, n = self._reel
        return n if key is not None and key == self._break_key(home) else 0

    def _best_replay(self, cands, now: float, budget: float | None, allow_seen: bool,
                     top: float | None = None, margin: float | None = None,
                     exclude: str | None = None, home: str | None = None) -> Missed | None:
        """The replay to show next. With top: only one worth leaving live play scored top for.
        exclude: a game not to replay (e.g. the crunch game you're about to go back to).
        home: the game whose break this fills (break reel rules apply)."""
        games = self._replay_pool(cands)
        # A reel for home's break: never start one once play is back in the data, and a regular
        # commercial gets commercial_max at most, whichever path asks.
        if home is not None and self._break_key(home) is None:
            return None
        h = home if home is not None else (self.home_break_visit or (None if self.replaying else self.current))
        if (self._break_key(h) is not None and not self._long_break(h)
                and self._reel_count(h) >= self.cfg.get("replay.reel.commercial_max", 2)):
            return None
        pool = [m for m in self.queue if m.game_id != exclude and self._replayable(games.get(m.game_id))]
        if allow_seen and not pool and self.cfg.get("replay.instant", False):   # off: never re-show a play you saw
            recent = now - self.cfg.get("replay.instant_window_s", 900)
            done_ids = {(d.game_id, d.pid) for d in self.done_replays if d.replayed}
            pool = [m for m in self.done_replays if m.seen_live and m.t >= recent
                    and (m.game_id, m.pid) not in done_ids and m.game_id in cands and m.game_id != exclude
                    and self._replayable(cands[m.game_id])]
        if self.clip_mode:   # only plays whose clip is already found: a break isn't spent on "no clip yet"
            pool = [m for m in pool if m.pid in self.clips_ready]
        if budget is not None:
            pool = [m for m in pool if self._replay_cost(m, cands) <= budget]
        if top is not None:
            margin = self.cfg.get("decider.switch_margin") if margin is None else margin
            # It has to pay for its switch too: on a slow TV a replay is seconds of black screen
            # going there and again coming back, so only the plays worth it get one.
            w = self.cfg.get("replay.switch_cost_weight", 0)
            pool = [m for m in pool if self._replay_value(m, now) >= top + margin
                    + w * self._cost(games[m.game_id].target)]

        recap = home is not None and self._long_break(home)

        def rank(m: Missed) -> tuple:
            # Earliest deadline first among last chances (a fresh TD can wait; they can't), else value.
            # A long break plays like a recap: in the order it happened.
            if recap or self._urgency(m, now) > 0:
                return (1, -m.t)
            return (0, self._replay_value(m, now))
        return max(pool, key=rank, default=None)

    def _break_remaining(self, gid: str, cands, now: float) -> float:
        """Seconds of break left on screen for this game (estimate)."""
        tl = self.timelines.get(gid)
        x = cands.get(gid)
        if tl is None or x is None:
            return 0.0
        d = self.delays.get(x.target or "unknown")
        start, end = tl.last("stop_start"), tl.last("stop_end")
        if start is None:
            return 0.0
        if end is not None and end.seen >= start.seen:
            return end.seen + d.mu - 2 * d.current_sigma(now) - now
        typical = self.cfg.get(f"break_lengths_s.{tl.league.value}.{start.label}", 120)
        return start.seen + d.mu + typical - now

    def _replay_overrun(self, m: Missed, cands, now: float) -> float:
        """[mid-play guard] The replay's end is a cut too: play on until the replayed play has ended.

        The rewind is whole seek_step_s presses (control.py rounds UP), so the clip can start up
        to one step early, and if the screen runs 2σ further behind than we think, 2σ earlier
        still. clip_s alone (15 s from 3 s before the snap) can end mid-play. (Padding by the
        exact overshoot instead measured worse on the scorecard, so: the worst case.)"""
        if self.clip_mode:   # a found clip is cut around the play already
            return 0.0
        x = cands.get(m.game_id)
        d = self.delays.get((x.target if x else None) or self._known_target.get(m.game_id) or "unknown")
        tl = self.timelines.get(m.game_id)
        play_len = PLAY_LEN_S.get(tl.league, 8.0) if tl else 8.0
        need = play_len + 3.0 + self.cfg.get("replay.seek_step_s", 10) + 2 * d.current_sigma(now) \
            + AFTER_PLAY_BUFFER_S          # 3.0 = Missed.back_s lead_s
        return max(0.0, need - self.cfg.get("replay.clip_s", 15))

    def _start_replay(self, m: Missed, cands, now: float) -> None:
        home = self.home_break_visit or (self.current if not self.replaying else None)
        key = self._break_key(home)
        if key is not None:
            self._reel = (key, (self._reel[1] if self._reel[0] == key else 0) + 1)
        m.replayed = True
        if m in self.queue:
            self.queue.remove(m)
        self.replaying = m
        self.replay_until = now + self._replay_cost(m, cands) + self._replay_overrun(m, cands, now)
        if self.current and self.current != m.game_id and self.current != self.home_break_visit:
            self.stack.append(self.current)
        self._undo = (self.current, self.since, list(self.stack))
        self.current = m.game_id
        self.since = now
        self.history.append((now, m.game_id, "replay"))
        self._screen_log.append((now, "replay"))

    def _decide(self, cands: dict[str, Candidate], now: float) -> Decision:
        c = self.cfg
        u = self.user
        live = {gid: x for gid, x in cands.items()
                if x.scored.raw > 0 or x.scored.moment > 0 or x.scored.is_break or gid == REDZONE}
        cur = cands.get(self.current) if self.current else None
        watchable = {gid: x for gid, x in live.items()
                     if x.target and not x.stale and not u.excluded(gid)}

        if self.safe_mode:
            return Decision(now, "stay", self.current, "safe mode: too many errors — tap Resume", State.SAFE)
        if u.paused:
            return Decision(now, "stay", self.current, "auto-switching paused", State.PAUSED)
        if u.locked_game and u.locked_game in cands:
            if self.current != u.locked_game:
                return Decision(now, "switch", u.locked_game, "you locked this game", State.PAUSED, kind="user")
            return Decision(now, "stay", self.current, "locked here by you", State.PAUSED)
        if now < u.manual_until:
            return Decision(now, "stay", self.current, "you just picked this — hands off for a minute", State.PAUSED)
        if now < self.frozen_until:
            return Decision(now, "stay", self.current, "holding still: it was flip-flopping", State.FROZEN)
        self._target_of.update({gid: x.target for gid, x in cands.items() if x.target})
        self._known_target.update(self._target_of)  # [mid-play guard] remembered after a game drops out
        self._mark_screen_breaks(watchable, now)
        if self.replaying:
            return Decision(now, "stay", self.current, f"replay: {self.replaying.label}", State.REPLAY,
                            kind="replay", replay=self.replaying)
        if self.after_replay:
            return self._after_replay(cands, watchable, now)
        if not watchable:
            # Every game is over (or untunable): the perfect time to catch up on what you missed —
            # but "nothing watchable" can also mean the feed for the game ON SCREEN went quiet.
            # It may still be mid-play: same leave rules as always (a drop caused a cut in tests).
            hold = self._gone_hold(cur, now) if self.current else None
            if hold:
                return Decision(now, "stay", self.current, hold, State.WATCHING, hold)
            catch_up = self._catch_up(cands, now, None, "nothing live")
            if catch_up:
                return catch_up
            return Decision(now, "stay", self.current, "nothing live that I know how to tune", State.IDLE)

        # Current game is over, gone, or muted: go to the best thing — but a game that just went
        # final in the DATA is still playing its last seconds on SCREEN (~delay behind). Leaving
        # the moment the feed says "final" cut off game-winners in backtests (30 cuts in 92 NBA
        # games, 2 NFL kneel-downs). Stay until the last play has aired, then move — crunch time
        # first, even mid-break: landing in its stoppage is arriving early, not dead air.
        if cur is None or self.current not in live or u.excluded(self.current):
            # [mid-play guard] ...but not while its last play is still on your screen (see _gone_hold).
            hold = self._gone_hold(cur, now)
            if hold:
                return Decision(now, "stay", self.current, hold, State.WATCHING, hold)
            hot = self._crunch_pick(watchable)
            best = hot or self._best(watchable, exclude=None)
            if not hot:
                catch_up = self._catch_up(cands, now, best, "game over")
                if catch_up:
                    return catch_up
            if best is None:
                return Decision(now, "stay", self.current, "nothing live", State.IDLE)
            kind = "start" if self.current is None else "ended"
            return Decision(now, "switch", best, self._why(cands[best], "crunch time" if hot else "best game on"),
                            State.WATCHING, kind=kind)

        s_cur = cur.scored
        gate = self._gate(cur, now)
        gate_ok = bool(gate and gate.safe)
        gate_txt = gate.why if gate else "no timeline"
        on_break = bool(gate and gate.on_screen_break)
        state = State.BREAK if on_break else State.LOCKED if s_cur.lock else State.WATCHING

        # --- returning home after a break visit (live budget) ---
        home = self.home_break_visit
        focus_on = bool(u.focus_game and u.focus_mode != FocusMode.AUTOPILOT)
        if home and not focus_on and home in watchable and (
                cands[home].scored.score + c.get("decider.switch_margin") < s_cur.score
                or self._crunch_outranks(s_cur, cands[home].scored)):
            self.home_break_visit = home = None   # what we're on now is clearly better: stay
        if home and home != self.current and home in watchable:
            if self._home_due(home, cands[home], now):
                if gate_ok:
                    return Decision(now, "switch", home, "back to your game before the next play",
                                    state, gate_txt, kind="home")
                return Decision(now, "stay", self.current, f"heading back to your game at the next gap ({gate_txt})",
                                state, gate_txt, want=home)

        # --- focus modes ---
        focus = u.focus_game if u.focus_game in cands else None
        if focus and u.focus_mode != FocusMode.AUTOPILOT:
            if self.current != focus:
                if not cands[focus].scored.is_break and gate_ok and not s_cur.lock:
                    return Decision(now, "switch", focus, "back to your focus game", state, gate_txt, kind="home")
                return Decision(now, "stay", self.current, "away from focus game until this moment ends",
                                state, gate_txt)
            if on_break:
                reel = self._reel_first(cands, watchable, focus, state, gate_txt, now)
                if reel:
                    return reel
                planned = self._long_break_visit(watchable, cands, focus, gate_ok, state, gate_txt, now)
                if planned:
                    return planned
                dest = self._break_destination(watchable, exclude=focus)
                rp = self._replay_option(cands, dest, now)
                if rp:
                    self.home_break_visit = focus
                    return self._replay_decision(rp, state, gate_txt, now)
                if dest and self._visit_pays(focus, dest, cands, now):
                    self.home_break_visit = focus
                    return Decision(now, "switch", dest, self._why(cands[dest], f"{_short(s_cur)} on a break → "),
                                    state, gate_txt, kind="break_visit")
                return Decision(now, "stay", self.current, "your game is on a break; nothing better to visit",
                                state, gate_txt)
            if u.focus_mode == FocusMode.FOCUS_MUST_SEE and gate_ok and not s_cur.lock:
                best = self._best(watchable, exclude=focus)
                if best:
                    b = cands[best].scored
                    if b.score >= c.get("decider.must_see_score") and b.score >= s_cur.score + c.get("decider.must_see_lead"):
                        return Decision(now, "switch", best, self._why(cands[best], "must-see"),
                                        state, gate_txt, kind="must_see")
            return Decision(now, "stay", self.current, "focused: " + s_cur.reason, state, gate_txt)

        # --- autopilot ---
        crunch = self._crunch_time(cands, watchable, s_cur, on_break, gate_ok, gate_txt, state, now)
        if crunch:
            return crunch
        cut = self._score_cut(cur, gate, watchable, now) if not gate_ok else None
        if cut:
            gid, ev = cut
            return Decision(now, "switch", gid, f"cutting in for a score — {ev.label} · {cands[gid].scored.reason}",
                            state, gate_txt, kind="score_cut")
        chase = self._chase(watchable, s_cur, now) if gate_ok and not s_cur.lock and self._rate_ok(now) else None
        visit_home = self.current if s_cur.score >= c.get("decider.break_destination_min") else None
        if on_break:
            if chase:
                self.home_break_visit = visit_home
                return self._chase_decision(chase, cands, state, gate_txt, now)
            reel = self._reel_first(cands, watchable, self.current, state, gate_txt, now)
            if reel:
                return reel
            planned = self._long_break_visit(watchable, cands, self.current, gate_ok, state, gate_txt, now)
            if planned:
                return planned
            dest = self._break_destination(watchable, exclude=self.current)
            rp = self._replay_option(cands, dest, now)
            if rp:
                self.home_break_visit = visit_home
                return self._replay_decision(rp, state, gate_txt, now)
            if dest and gate_ok and self._rate_ok(now) and self._visit_pays(self.current, dest, cands, now):
                self.home_break_visit = visit_home
                return Decision(now, "switch", dest, self._why(cands[dest], f"{_short(s_cur)} on a break → "),
                                state, gate_txt, kind="break_visit")
        elif self._routine_tail(cur, gate, watchable, now) and self._rate_ok(now):
            self.home_break_visit = visit_home
            return Decision(now, "switch", REDZONE, "break's ending on a routine snap → NFL RedZone",
                            state, gate_txt, kind="break_visit")

        # Chase: a big play just happened somewhere and hasn't aired yet. Go now, see it live.
        settled = self.current == REDZONE or now - self.since >= c.get("decider.chase_min_dwell_s")
        if chase and settled:
            return self._chase_decision(chase, cands, state, gate_txt, now)

        best = self._best(watchable, exclude=self.current)
        if best is None:
            return Decision(now, "stay", self.current, s_cur.reason, state, gate_txt)
        b = cands[best]
        dwell_ok = now - self.since >= c.get("decider.min_dwell_s")
        margin = c.get("decider.switch_margin") + (5 if now < self.margin_bump_until else 0)
        cost = self._cost(b.target)
        lead = self._eff(b) - self._eff(cur)
        # A 4th & goal (or another big snap) about to happen elsewhere: go now, don't sit out the
        # rest of the dwell and arrive after the snap. Still only at a gap, still rate-limited.
        pre = bool(b.scored.pre_moment) and not cur.scored.pre_moment
        if pre and not dwell_ok:
            dwell_ok = now - self.since >= c.get("decider.chase_min_dwell_s")

        # Catch-up between plays: a missed big play is worth more than this ordinary moment.
        if gate_ok and not s_cur.lock and dwell_ok and self._rate_ok(now):
            rp = self._best_replay(cands, now, None, False,
                                   top=max(self._vs_replay(self.current, cands), self._vs_replay(best, cands)),
                                   margin=margin)
            if rp:
                return self._replay_decision(rp, state, gate_txt, now)

        # Go back to where we were if this moment is over and that game is about as good.
        if self.stack and not s_cur.lock and gate_ok and dwell_ok:
            prev = self.stack[-1]
            if prev in watchable and not cands[prev].scored.is_break and prev not in self._screen_break:
                if cands[prev].scored.score >= s_cur.score - c.get("decider.return_tolerance") and \
                        cands[prev].scored.score >= b.scored.score - margin:
                    return Decision(now, "switch", prev, self._why(cands[prev], "moment's over, back to"),
                                    state, gate_txt, kind="return")

        needed = margin + cost
        if s_cur.lock:
            needed = max(needed, c.get("decider.locked_override_lead"))
        if lead < needed:
            return Decision(now, "stay", self.current, s_cur.reason, state, gate_txt)
        if not gate_ok:
            return Decision(now, "stay", self.current, f"want {b.scored.reason} — waiting: {gate_txt}",
                            state, gate_txt, want=best)
        if not dwell_ok:
            return Decision(now, "stay", self.current, "just got here — giving it a moment", state, gate_txt)
        if not self._rate_ok(now):
            return Decision(now, "stay", self.current, "switch limit — slowing down", state, gate_txt)
        if pre:
            return Decision(now, "switch", best, self._why(b, f"{b.scored.pre_moment} coming up"), state, gate_txt,
                            kind="better", urgency="urgent")    # the snap won't wait for a countdown
        return Decision(now, "switch", best, self._why(b, "better game"), state, gate_txt, kind="better")

    def _ending_still_airing(self, gid: str, now: float, cap_s: float = 150.0) -> float:
        """Seconds until the last thing we saw in this game has aired on screen (0 = done).
        Capped so a game that silently vanished from the feed can't hold us forever."""
        tl = self.timelines.get(gid)
        if tl is None or not tl.events:
            return 0.0
        last = max(e.seen for e in tl.events)
        d = self.delays.get(self._target_of.get(gid) or "unknown")
        until = last + d.mu + 2 * d.current_sigma(now) + 5.0
        if now - last > cap_s + d.mu:
            return 0.0
        return max(0.0, until - now)

    # ----- chase helpers ------------------------------------------------------

    def _chase(self, watchable: dict[str, Candidate], s_cur: Scored, now: float) -> tuple[str, Event] | None:
        """A big play that's in the data but not on screen yet: (game, play) to go see it live.

        From RedZone any game qualifies: RedZone's score isn't a moment you'd be giving up."""
        floor = -1.0 if self.current == REDZONE else s_cur.score - self.cfg.get("decider.chase_max_deficit")
        best = None
        for gid, x in watchable.items():
            # Don't skip games "in a break": the play that caused the break hasn't aired yet.
            if gid == self.current or gid not in self.timelines or x.scored.score < floor:
                continue
            ev = catchable(self.timelines[gid], self.delays.get(x.target), now, tune_s=self._cost(x.target) + 3)
            if ev and (best is None or x.scored.score > best[0]):
                best = (x.scored.score, gid, ev)
        return (best[1], best[2]) if best else None

    def _score_cut(self, cur: Candidate, gate: Gate | None, watchable, now: float) -> tuple[str, Event] | None:
        """The one exception to "never cut away mid-play": a touchdown (or a big turnover) is already
        in the data for another game and would air before this play ends, while what's on screen is
        a routine snap in a game you have no stake in. A real producer cuts in for the score.

        Never out of a locked moment (red-zone drive, crunch time), your team / bet / fantasy game,
        or a play that's big itself; and only when we know it's an ordinary play on screen (the
        delay is calibrated and the data is fresh: the gate's reason is exactly "a play is on screen")."""
        c = self.cfg
        s = cur.scored
        if not c.get("decider.cut_for_score", True) or gate is None or gate.why != "a play is on screen" \
                or s.lock or s.crunch or s.personal >= c.get("decider.crunch.hold_personal", 5) \
                or not self._rate_ok(now) or now - self.since < c.get("decider.chase_min_dwell_s"):
            return None
        tl = self.timelines.get(self.current)
        if tl is None:
            return None
        d = self.delays.get(cur.target or "unknown")
        margin = 2 * d.current_sigma(now)
        play_len = PLAY_LEN_S.get(tl.league, 8.0) or 8.0
        wait = 0.0   # how long until the play on screen has surely ended (when the gate would open)
        for e in tl.events:
            if e.kind != "play":
                continue
            start_air, end_air = e.lo + d.mu - play_len, e.seen + d.mu
            if start_air - margin - 1.0 <= now <= end_air + margin + AFTER_PLAY_BUFFER_S:
                if e.wanted:
                    return None   # this play is worth seeing too
                wait = max(wait, end_air + margin + AFTER_PLAY_BUFFER_S - now)
        best = None
        for gid, x in watchable.items():
            gtl = self.timelines.get(gid)
            if gid in (self.current, REDZONE) or gtl is None:
                continue
            gd, tune = self.delays.get(x.target), self._cost(x.target) + 3
            ev = catchable(gtl, gd, now, tune_s=tune)
            if ev is None or not ev.big or ev.importance < c.get("decider.cut_for_score_at", 70):
                continue
            if catchable(gtl, gd, now + wait, tune_s=tune) is ev:
                continue   # still catchable once this play ends: wait for the gap like always
            if best is None or ev.importance > best[1].importance:
                best = (gid, ev)
        return best

    def _chase_decision(self, chase: tuple[str, Event], cands, state, gate_txt: str, now: float) -> Decision:
        gid, ev = chase
        return Decision(now, "switch", gid, f"catch it live — {ev.label} · {cands[gid].scored.reason}",
                        state, gate_txt, kind="chase")

    # ----- replay helpers -----------------------------------------------------

    def _replay_option(self, cands, dest: str | None, now: float) -> Missed | None:
        """During a break: is a catch-up replay better than the best live game?"""
        if not self.cfg.get("replay.enabled", True) or not self.current:
            return None
        back_cost = self._cost(self._target_of.get(self.current)) + 6
        budget = self._break_remaining(self.current, cands, now) - back_cost
        # A break costs nothing to leave: no switch margin, and you can still visit dest afterwards.
        dest_score = self._vs_replay(dest, cands) if dest else -1.0
        if self._long_break(self.current):   # halftime: the recap reel first, then a live visit
            dest_score = None
        return self._best_replay(cands, now, budget, allow_seen=dest is None, top=dest_score, margin=0.0,
                                 home=self.current)

    def _reel_first(self, cands, watchable, home: str | None, state, gate_txt: str, now: float) -> Decision | None:
        """Halftime / a long break: the recap reel of what you missed comes before any live visit."""
        if not home or not self._long_break(home):
            return None
        rp = self._replay_option(cands, self._break_destination(watchable, exclude=home), now)
        if rp is None:
            return None
        self.home_break_visit = home
        return self._replay_decision(rp, state, gate_txt, now)

    def _catch_up(self, cands, now: float, best: str | None, why: str) -> Decision | None:
        """We're leaving the current game anyway (it ended, or nothing's live): replay first?
        Never instead of a locked moment (crunch time, red zone) we could be watching live."""
        live = cands[best].scored if best else None
        if self.current is None or (live and live.lock):
            return None
        rp = self._best_replay(cands, now, None, False, top=self._vs_replay(best, cands) if best else 0.0)
        if rp is None:
            return None
        if self._final_airing(self.current, now):
            return Decision(now, "stay", self.current, "letting the last play finish, then a catch-up",
                            State.WATCHING, "a play is on screen")
        return self._replay_decision(rp, State.REPLAY, why, now)

    def _final_airing(self, gid: str, now: float) -> bool:
        """The data says it's over, but your screen may still be showing the last play."""
        tl = self.timelines.get(gid)
        x = self._known.get(gid)
        last = tl.last("play") if tl else None
        if last is None or x is None:
            return False
        d = self.delays.get(x.target or "unknown")
        return now <= last.seen + d.mu + 2 * d.current_sigma(now) + AFTER_PLAY_BUFFER_S

    def _vs_replay(self, gid: str, cands) -> float:
        """What a catch-up replay has to beat to replace this. RedZone is only filler next to a
        play you actually missed, so any replay beats it."""
        return 0.0 if gid == REDZONE else cands[gid].scored.score

    def _replay_decision(self, rp: Missed, state, gate_txt: str, now: float) -> Decision:
        name = "instant replay" if rp.seen_live else "catch-up"
        return Decision(now, "replay", rp.game_id, f"{name}: {rp.label}", State.REPLAY, gate_txt,
                        kind="replay", replay=rp)

    def _after_replay(self, cands, watchable, now: float) -> Decision:
        """A replay just finished; we're on old footage, so go somewhere live (or replay more)."""
        home = self.home_break_visit
        hot = self._crunch_pick(watchable)
        if hot and (home not in watchable or not self._crunch_outranks(cands[home].scored, cands[hot].scored)):
            self.home_break_visit = home = hot   # leaving a replay needs no gap: get to crunch time
        if home and home in watchable and cands[home].scored.crunch:
            # Crunch time at home: another replay only if it surely ends before the next snap, never a visit.
            rp = self._crunch_replay(cands, now, home)
            if rp:
                return self._replay_decision(rp, State.REPLAY, "replay finished", now)
            return Decision(now, "switch", home, self._why(cands[home], "crunch time"), State.WATCHING,
                            "replay finished", kind="home")
        if home and home in watchable:
            remaining = self._break_remaining(home, cands, now) - self._cost(self._target_of.get(home)) - 6
            rp = self._best_replay(cands, now, remaining, allow_seen=False, home=home)
            if rp and remaining > 0:
                return self._replay_decision(rp, State.REPLAY, "replay finished", now)
            # Long break left, or only a routine snap to come back for: don't land in the ad.
            if remaining > 25 or not self._home_due(home, cands[home], now):
                dest = self._break_destination(watchable, exclude=home)
                if dest:
                    return Decision(now, "switch", dest, self._why(cands[dest], "your game is still on a break → "),
                                    State.BREAK, "replay finished", kind="break_visit")
            return Decision(now, "switch", home, "back to your game, live", State.WATCHING,
                            "replay finished", kind="home")
        best = self._best(watchable, exclude=None)
        if best is None:
            rp = self._best_replay(cands, now, None, allow_seen=True)
            if rp:
                return self._replay_decision(rp, State.REPLAY, "everything's on a break", now)
            best = max(watchable, key=lambda g: watchable[g].scored.score, default=None)
            if best is None:
                return Decision(now, "stay", self.current, "nothing live", State.IDLE)
        live = cands[best].scored
        rp = None if live.lock else self._best_replay(cands, now, None, False, top=self._vs_replay(best, cands))
        if rp:
            return self._replay_decision(rp, State.REPLAY, "replay finished", now)
        # Heading back to live anyway: land where a big play is about to air, if there is one.
        hit = self._chase_any(watchable, now, None, live.score - self.cfg.get("decider.chase_max_deficit"))
        if hit:
            gid, ev = hit
            return Decision(now, "switch", gid, f"catch it live — {ev.label} · {cands[gid].scored.reason}",
                            State.WATCHING, "replay finished", kind="live")
        return Decision(now, "switch", best, self._why(cands[best], "back to live"), State.WATCHING,
                        "replay finished", kind="live")

    # ----- [mid-play guard] leaving a game that ended or dropped out -------------

    def _gone_hold(self, cur: Candidate | None, now: float) -> str | None:
        """Why we can't leave the current game yet though it's over / gone / scoring zero (None = go).

        A final in the DATA arrives ~35 s before your screen shows the last play (often the
        game-winner): stay until that has aired. A game that merely vanished from the feed may
        still be live: leave only at a gap the gate can prove, or after GONE_MAX_HOLD_S of flying
        blind. Muting it yourself is an instruction, not a guess: go now."""
        gid = self.current
        if gid is None or self.user.excluded(gid):
            return None
        tl = self.timelines.get(gid)
        if tl is None:
            return None
        d = self.delays.get((cur.target if cur else None) or self._known_target.get(gid) or "unknown")
        if tl.final_at is not None:
            until = tl.end_t + d.mu + 2 * d.current_sigma(now) + AFTER_PLAY_BUFFER_S
            if now < until:
                return f"game over — staying for the last play to air ({until - now:.0f}s)"
            return None
        gate = leave_gate(tl, d, now, self.cfg.get("decider.uncalibrated_sigma_s"))
        if gate.safe:
            return None
        if cur is None:  # vanished without a final
            if self._gone is None or self._gone[0] != (gid, self.since):
                self._gone = ((gid, self.since), now)
            if now - self._gone[1] >= GONE_MAX_HOLD_S:
                return None
            return f"lost this game's data — leaving at the next safe gap ({gate.why})"
        return f"leaving at the next gap ({gate.why})"

    # ----- crunch time ----------------------------------------------------------

    @staticmethod
    def _crunch_rank(s: Scored) -> tuple:
        """When crunch times overlap: your teams and bets first, then the closest score, then the moment."""
        return (round(s.personal), s.closeness, s.score)

    def _crunch_pick(self, watchable: dict[str, Candidate], exclude: str | None = None) -> str | None:
        """The crunch game to be on. Breaks included: a stoppage is the time to get there."""
        hot = [(self._crunch_rank(x.scored), gid) for gid, x in watchable.items()
               if gid != exclude and x.scored.crunch]
        return max(hot)[1] if hot else None

    def _crunch_outranks(self, a: Scored, b: Scored) -> bool:
        """Is crunch time on a worth more than b (crunch or not)?"""
        return a.crunch and (not b.crunch or self._crunch_rank(a) > self._crunch_rank(b))

    def _crunch_go(self, cands, pick: str, s_cur: Scored, on_break: bool, now: float) -> bool:
        """Should we leave what's on for crunch time at `pick` (at the next safe gap)?"""
        if not s_cur.crunch:
            return True   # get there before its first crunch snap
        p = cands[pick].scored
        dp = p.personal - s_cur.personal
        if abs(dp) >= self.cfg.get("decider.crunch.personal_lead", 5):
            return dp > 0   # your team (then your bet) wins an overlap outright
        # Two crunches, same tier: hop only while this one is stopped and that one is live, so its
        # next snap airs first. Never for the last few seconds of a stoppage.
        return on_break and not p.is_break and pick not in self._screen_break and \
            self._break_remaining(self.current, cands, now) >= self.cfg.get("decider.crunch.hop_min_break_s", 20)

    def _crunch_holds(self, s_cur: Scored) -> bool:
        """Stay through this crunch game's stoppages? Always for one you have a stake in (your
        team, your bet). For a neutral one only through the stoppages listed: by default the
        two-minute warning, the way in; every stoppage held is commercials on screen."""
        if s_cur.personal >= self.cfg.get("decider.crunch.hold_personal", 5):
            return True
        tl = self.timelines.get(self.current)
        start = tl.last("stop_start") if tl else None
        return start is not None and start.label in self.cfg.get("decider.crunch.hold_neutral_breaks", [])

    def _crunch_time(self, cands, watchable, s_cur: Scored, on_break: bool, gate_ok: bool, gate_txt: str,
                     state: State, now: float) -> Decision | None:
        """Final 2:00 of a one-score game, or OT: get there before the first crunch snap, stay
        through its stoppages, and hop between overlapping crunches only at safe gaps.
        None = crunch time has nothing to say; the usual rules apply."""
        pick = self._crunch_pick(watchable, exclude=self.current)
        if pick and pick == self.home_break_visit and cands[pick].scored.is_break:
            # We left this crunch game for its stoppage. The trip home (_home_due) brings us back
            # before its next snap; pulling back now only lands in the same ad, then leaves again
            # (the simulator caught it flip-flopping with RedZone every poll).
            return Decision(now, "stay", self.current, "crunch game on a break — back before its next snap",
                            state, gate_txt, want=pick)
        if pick and self._crunch_go(cands, pick, s_cur, on_break, now):
            if gate_ok and self._gap_ok(now):
                # Its stoppage has room: fill it with a replay on the way (no gap needed to leave one).
                rp = self._crunch_replay(cands, now, pick)
                self.home_break_visit = pick if rp else None
                if rp:
                    return self._replay_decision(rp, state, gate_txt, now)
                return Decision(now, "switch", pick, self._why(cands[pick], "crunch time"), state, gate_txt,
                                kind="crunch")
            if not s_cur.crunch:
                return Decision(now, "stay", self.current,
                                f"want crunch time: {cands[pick].scored.reason} — waiting: {gate_txt}", state, gate_txt,
                                want=pick)
        if not s_cur.crunch or not self._crunch_holds(s_cur):
            return None
        # Hold. A visit elsewhere can strand you there (late in a slate the only safe gaps are
        # official breaks) while this game snaps; only a replay that surely ends first is worth it.
        if on_break and gate_ok:
            rp = self._crunch_replay(cands, now, self.current)
            if rp:
                self.home_break_visit = self.current
                return self._replay_decision(rp, state, gate_txt, now)
        return Decision(now, "stay", self.current, f"crunch time: {s_cur.reason}", state, gate_txt)

    def _crunch_replay(self, cands, now: float, gid: str) -> Missed | None:
        """A replay from another game that surely ends before crunch game gid's next snap airs
        (its own broadcast is already replaying its last snap). Long stoppages only, in practice:
        the two-minute warning, a score, a review, the end of regulation."""
        if not self.cfg.get("decider.crunch.replays", True) or not self.cfg.get("replay.enabled", True):
            return None
        # Back on screen before the snap, even if this poll is the last one before it.
        back = self._cost(self._target_of.get(gid)) + 6 + self.cfg.get("polling.live_s", 10)
        return self._best_replay(cands, now, self._next_snap_s(gid, cands, now) - back, allow_seen=True, exclude=gid)

    def _next_snap_s(self, gid: str, cands, now: float) -> float:
        """Seconds until gid's next scrimmage snap could start airing on your screen (early side
        of the delay's error bars). A play already in the data is exact; otherwise the next one
        can't happen before its stoppage's shortest usual length is up."""
        tl, x = self.timelines.get(gid), cands.get(gid)
        if tl is None or x is None:
            return 0.0
        d = self.delays.get(x.target or "unknown")
        to_snap_air = d.mu - 2 * d.current_sigma(now) - PLAY_LEN_S.get(tl.league, 0.0)  # play logged -> snap airs
        nxt = None
        for e in reversed(tl.events):
            if e.kind != "play":
                continue
            if e.seen + to_snap_air <= now:
                break
            # A kickoff isn't a scrimmage snap; the first one after it is at least a return away.
            nxt = e.seen if e.play_kind != "kickoff" else (nxt if nxt is not None else e.seen + KICKOFF_TO_SNAP_S)
        if nxt is None:
            nxt = now - UNSEEN_PLAY_LAG_S   # a newer play could already have happened, unseen
            start, end = tl.last("stop_start"), tl.last("stop_end")
            if start is not None and (end is None or end.seen < start.seen):
                sure = self.cfg.get(f"decider.crunch.shortest_break_s.{start.label}", 0)
                nxt = max(nxt, start.seen + sure)
        return nxt + to_snap_air - now

    def _gap_ok(self, now: float) -> bool:
        return not self.history or now - self.history[-1][0] >= self.cfg.get("decider.min_gap_s")

    # ----- helpers ----------------------------------------------------------

    def _chase_any(self, watchable, now: float, exclude: str | None, floor: float) -> tuple[str, Event] | None:
        """The best game (scoring at least floor) with a big play in the data that hasn't aired yet."""
        chases = []
        for gid, x in watchable.items():
            # Don't skip games "in a break": the play that caused the break hasn't aired yet.
            if gid == exclude or gid not in self.timelines:
                continue
            ev = catchable(self.timelines[gid], self.delays.get(x.target), now, tune_s=self._cost(x.target) + 3)
            if ev and x.scored.score >= floor:
                chases.append((x.scored.score, gid, ev))
        if not chases:
            return None
        _, gid, ev = max(chases, key=lambda z: z[0])
        return gid, ev

    def _with_redzone(self, cands: dict[str, Candidate], target: str | None) -> dict[str, Candidate]:
        """Add RedZone as a candidate while it's on the air and you have it turned on."""
        if not target or not self.cfg.get("decider.redzone_channel", False):
            return cands
        return {**cands, REDZONE: Candidate(redzone_scored(self.cfg.get("decider.redzone_score", 45)), target)}

    def _gate(self, cur: Candidate, now: float) -> Gate | None:
        """Can we leave what's on screen? RedZone is a whip-around: there's no play of ours to cut."""
        if self.current == REDZONE:
            return Gate(True, "on RedZone: nothing to cut out of")
        tl = self.timelines.get(self.current)
        if tl is None:
            return None
        return leave_gate(tl, self.delays.get(cur.target or "unknown"), now,
                          self.cfg.get("decider.uncalibrated_sigma_s"))

    def _mark_screen_breaks(self, watchable: dict[str, Candidate], now: float) -> None:
        """A game whose break is still showing on screen is a bad destination even if the data
        says play resumed: you'd land in the tail of a commercial. Fresh every tick: a stale set
        once hid the only live game for the rest of a slate."""
        self._screen_break = set()
        for gid, x in watchable.items():
            gtl = self.timelines.get(gid)
            if gid == self.current or gtl is None:
                continue
            d = self.delays.get(x.target)
            if self._must_see_resume(gid, x):
                # Worth landing a few seconds early to see the snap that ends the break.
                dead = leave_gate(gtl, d, now, 99.0).on_screen_break
            else:
                dead = break_on_arrival(gtl, d, now, now + self._cost(x.target))
            if dead:
                self._screen_break.add(gid)

    def _home_due(self, home: str, x: Candidate, now: float) -> bool:
        """Time to head back to the game we left for its break? Stay away as long as possible:
        just before the snap that ends the break airs if that snap is worth seeing, else once
        it has aired (a routine snap isn't worth half a minute of the ad's tail)."""
        htl = self.timelines.get(home)
        end_ev = htl.last("stop_end") if htl else None
        start_ev = htl.last("stop_start") if htl else None
        resumed = end_ev is not None and (start_ev is None or end_ev.seen >= start_ev.seen)
        if self.home_return_at is not None and now >= self.home_return_at:
            return True   # long break: planned trip back, early enough to find a clean exit
        if not resumed:
            return not x.scored.is_break
        hd = self.delays.get(x.target or "unknown")
        if self._must_see_resume(home, x):
            return now >= end_ev.seen + hd.mu - 2 * hd.current_sigma(now) - self._cost(x.target) - 6
        return not break_on_arrival(htl, hd, now, now + self._cost(x.target))

    def _routine_tail(self, cur: Candidate, gate: Gate | None, watchable, now: float) -> bool:
        """The ad is still on screen but the break is too far along to visit a game and get back.
        If what ends it is a routine snap, RedZone beats the ad's tail; we return once it airs."""
        if not gate or not gate.safe or gate.on_screen_break or REDZONE not in watchable \
                or self.current == REDZONE:
            return False
        tl = self.timelines.get(self.current)
        return tl is not None and break_on_arrival(tl, self.delays.get(cur.target or "unknown"), now, now) \
            and not self._must_see_resume(self.current, cur) \
            and self._visit_pays(self.current, REDZONE, {self.current: cur}, now, until_snap_aired=True)

    def _visit_pays(self, home: str, dest: str, cands, now: float, until_snap_aired: bool = False) -> bool:
        """Is there enough break left to go somewhere and come back with something to show for it?
        A visit is two switches. On a Fire TV (~3 s each) nearly any break pays; on a Samsung that
        restarts YouTube TV (~17 s each) a 45-second team timeout is mostly black screen both ways,
        so we sit through it instead. until_snap_aired: we'd come back after the snap that ends the
        break has aired (a routine snap), not before it."""
        left = self._break_remaining(home, cands, now) + (PLAY_LEN_S.get(League.NFL) if until_snap_aired else 0.0)
        cost = self._cost(self._target_of.get(dest) or (cands[dest].target if dest in cands else None)) \
            + self._cost(self._target_of.get(home) or (cands[home].target if home in cands else None))
        return left >= cost + self.cfg.get("decider.break_visit_min_s", 20)

    def _must_see_resume(self, gid: str, x: Candidate) -> bool:
        """Is the first snap after this game's break worth a few seconds of ad to see live?
        Yes in crunch time (every snap matters) or when that snap is a big play. Always outside
        football: there the first logged event comes well after play has resumed."""
        if x.scored.league not in (League.NFL, League.NCAAF):
            return True
        tl = self.timelines.get(gid)
        snap = resume_play(tl) if tl else None
        return bool(x.scored.lock in CRUNCH_LOCKS or (snap and snap.big))

    def _eff(self, x: Candidate) -> float:
        """A game's score as a destination: a big snap about to happen there (4th & goal, 4th down,
        a power play...) is worth more than its score alone says -- get there before it, not after."""
        s = x.scored
        return s.score + (self.cfg.get("decider.pre_moment_bonus", 0) if s.pre_moment and not s.is_break else 0.0)

    def _best(self, watchable: dict[str, Candidate], exclude: str | None) -> str | None:
        options = [(self._eff(x), gid) for gid, x in watchable.items()
                   if gid != exclude and not x.scored.is_break and gid not in self._screen_break]
        return max(options)[1] if options else None

    def _break_destination(self, watchable, exclude) -> str | None:
        """Where to spend the home game's break. If home is a game you can't afford to miss the
        resume of (your team, a bet, your focus game, crunch time), only go somewhere you can
        ALWAYS leave in time: basketball/hockey only have clean exits at whistles, and a visit
        there stranded us for 3 minutes of a Wizards crunch (backtest, Oct 26)."""
        options = watchable
        if exclude and self._sticky_home(exclude, watchable):
            options = {gid: x for gid, x in watchable.items() if gid == REDZONE or self._exits_often(gid)}
        best = self._best(options, exclude)
        if best and options[best].scored.score >= self.cfg.get("decider.break_destination_min"):
            return best
        # RedZone never shows a commercial: any break is better spent there than on an ad.
        return REDZONE if REDZONE in watchable and exclude != REDZONE else None

    def _long_break_left(self, gid: str, now: float) -> float | None:
        """Seconds until a halftime/intermission now on screen could possibly end on screen
        (shortest measured length, early side of the delay). None if not in one."""
        tl = self.timelines.get(gid)
        if tl is None:
            return None
        start, end = tl.last("stop_start"), tl.last("stop_end")
        if start is None or start.label not in LONG_BREAKS or (end is not None and end.seen >= start.seen):
            return None
        d = self.delays.get(self._target_of.get(gid) or "unknown")
        floor = MIN_BREAK_S.get(Stoppage(start.label), 0.0)
        return start.seen + floor + d.mu - 2 * d.current_sigma(now) - now

    def _long_break_visit(self, watchable, cands, home: str | None, gate_ok: bool, state, gate_txt: str,
                          now: float) -> Decision | None:
        """Halftime / intermission: 15-19 minutes of ads. Any live game beats that, even a dull one
        or one we can only leave at a whistle — we plan the trip back early enough to find one."""
        if not home or not gate_ok:
            return None
        left = self._long_break_left(home, now)
        if left is None or left < LONG_VISIT_MIN_S:
            return None
        options = {gid: x for gid, x in watchable.items() if gid != home and not x.scored.is_break
                   and gid not in self._screen_break}
        if not options:
            return None
        dest = max(options, key=lambda g: options[g].scored.score)
        buffer = RETURN_BUFFER_S if self._exits_often(dest) or dest == REDZONE else RETURN_BUFFER_CONTINUOUS_S
        if left < buffer + 60:
            return None
        self.home_break_visit = home
        self.home_return_at = now + left - buffer
        return Decision(now, "switch", dest, self._why(options[dest], f"{_short(cands[home].scored)} at the break → "),
                        state, gate_txt, kind="break_visit")

    def _sticky_home(self, gid: str, watchable) -> bool:
        """A game whose next play you must be back for."""
        x = watchable.get(gid)
        if x is None:
            return gid == self.user.focus_game
        s = x.scored
        return (gid == self.user.focus_game or s.crunch or s.lock is not None
                or s.personal >= self.cfg.get("decider.crunch.hold_personal", 5))

    def _exits_often(self, gid: str) -> bool:
        """Discrete sports (football, baseball) have a clean gap between every play."""
        tl = self.timelines.get(gid)
        return tl is not None and tl.league not in CONTINUOUS

    def _cost(self, target: str | None) -> float:
        """Seconds a switch to this target leaves the screen useless. What this TV actually took (learned from
        real switches, see Controller.tune_s) beats the configured guess: a Samsung that restarts YouTube TV
        takes ~15 s, a Fire TV stick ~3 s, and the decider shouldn't chase a 10-second moment it can't reach."""
        app = (target or "").split(":", 1)[0]
        learned = self.learned_cost(app) if self.learned_cost else None
        return float(learned if learned else self.cfg.get(f"decider.switch_cost.{app}", 5))

    def _rate_ok(self, now: float) -> bool:
        if self.history and now - self.history[-1][0] < self.cfg.get("decider.min_gap_s"):
            return False
        recent = [t for t, _, k in self.history
                  if now - t < 300 and k not in ("break_visit", "home", "replay", "live", "crunch")]
        return len(recent) < self.cfg.get("decider.max_switches_per_5min")

    @staticmethod
    def _why(c: Candidate, lead: str) -> str:
        tags = [t for t in c.scored.tags if t not in c.scored.reason]
        tail = f" · {' · '.join(tags)}" if tags else ""
        sep = "" if lead.endswith("→ ") else ": "
        return f"{lead}{sep}{c.scored.reason}{tail}"

    def _commit(self, target: str, kind: str = "") -> None:
        now = self._clock()
        undo = (self.current, self.since, list(self.stack))
        if self.current and self.current != target:
            if kind == "return" and self.stack and self.stack[-1] == target:
                self.stack.pop()
            elif kind not in ("return", "home"):
                self.stack.append(self.current)
        if kind == "home" and self.stack and self.stack[-1] == target:
            self.stack.pop()
        if kind == "home" and target == self.home_break_visit:
            self.home_break_visit = None
            self.home_return_at = None
        if kind == "user":
            self.home_break_visit = None
        self._undo = undo   # for call_off: a switch that never reached the TV
        self.current = target
        self.since = now
        self.history.append((now, target, kind))
        # Black while the tuner works; padded so "did you see it?" errs toward "no" (-> replay).
        tune = self._cost(None if target is None else self._target_of.get(target)) + TUNE_SLACK_S
        self._screen_log.append((now, None))
        self._screen_log.append((now + tune, target))
        self._check_ping_pong(now)

    def _check_ping_pong(self, now: float) -> None:
        """A→B→A twice within 3 minutes means we're flip-flopping: freeze."""
        # Break visits and trips home are A->B->A on purpose; only count discretionary switches.
        # Crunch hops between overlapping crunch times happen at stoppages on purpose, too.
        h = [g for t, g, k in self.history
             if now - t < 180 and k not in ("break_visit", "home", "replay", "live", "crunch")]
        flips = sum(1 for i in range(2, len(h)) if h[i] == h[i - 2] and h[i] != h[i - 1])
        if flips >= 2:
            self.frozen_until = now + self.cfg.get("decider.ping_pong_freeze_s")
            self.margin_bump_until = now + 1800
