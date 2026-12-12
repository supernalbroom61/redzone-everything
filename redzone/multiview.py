"""Several games at once: YouTube TV's own Multiview on the Fire TV stick, run like a RedZone show.

Off unless you turn it on (`multiview.enabled`, or the phone's Setup → "Show several games at once").

Why YouTube TV's Multiview is the main route
--------------------------------------------
* It is one app drawing up to four live games itself: the streams stay in sync, the picture is YouTube's own,
  and switching which box you hear is a D-pad press inside the app (no tune, no loading, no black).
* A Fire TV app can't draw another app's video, so Pulse can't make its own split screen of YouTube TV. But it
  can draw over the top: small labels on each box (teams, score, down and distance, a RED ZONE tag) and an
  audio marker on the box you hear.
* The Samsung's own Multi View (two HDMI inputs side by side) is a second route, but the TV gives no way to
  read its screen or pick which side you hear, so Pulse can only press its keys blind
  (redzone/tuners/samsung_multiview.py). It's off unless you set the keys after testing them.

How the director picks (Director below; pure logic, tested with fakes)
---------------------------------------------------------------------
* Multiview when 2-4 games Pulse follows are live on YouTube TV and close or important at the same time, and
  none of them is in its finish. Two red-zone drives at once is the best case for it: both boxes stay up and
  you hear the hotter one.
* One game alone: a lone scoring threat (red zone, a penalty kick, a 5-on-3) goes full screen inside
  Multiview (select on its box), and back to the boxes once it's over (Back). Crunch time and the
  two-minute drill leave Multiview, and Pulse's normal one-game Auto takes over.
* Never flip-flop: it waits for the reason to hold (enter_confirm_s, exit_confirm_s), stays a minimum time
  in each mode (min_multi_s, min_single_s, min_full_s), keeps the box you hear for at least audio_min_s
  unless a scoring threat starts in another box, and limits how often the mode changes (max_changes_5min).
* If opening Multiview fails (the app didn't show the button, no way to read the screen), it backs off for
  fail_cooldown_s and says why, rather than trying every few seconds.

What's NOT verified on a real stick (see docs/MULTIVIEW.md): where YouTube TV puts each game's box, whether a
box's focus is visible to the screen reader, whether the first D-pad press after the highlight fades only
wakes it, and whether a channel link sent while Multiview is open leaves it cleanly.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from redzone import production
from redzone.models import GRIDIRON, GameState, League, Phase

log = logging.getLogger(__name__)

NO_SAFE_MOMENT = "no safe moment to cut — kept the current game"   # = control.NO_SAFE_MOMENT
URGENT_SAFE_WAIT_S = 4.0     # crunch time leaving Multiview: a short wait for the play to end, then it goes

# YouTube TV's boxes as fractions of the screen (x, y, w, h), by number of games. From screenshots of the
# feature as YouTube shows it (2: side by side; 3: one big on the left, two stacked on the right; 4: a 2x2
# grid). NOT measured on a real stick: when the stick's screen can be read, the real boxes are used instead
# (tiles_from_ui in tuners/yttv_multiview.py), and these are only the fallback.
LAYOUTS: dict[int, list[tuple[float, float, float, float]]] = {
    2: [(0.0, 0.25, 0.5, 0.5), (0.5, 0.25, 0.5, 0.5)],
    3: [(0.0, 0.1667, 0.6667, 0.6667), (0.6667, 0.1667, 0.3333, 0.3333), (0.6667, 0.5, 0.3333, 0.3333)],
    4: [(0.0, 0.0, 0.5, 0.5), (0.5, 0.0, 0.5, 0.5), (0.0, 0.5, 0.5, 0.5), (0.5, 0.5, 0.5, 0.5)],
}

CRUNCH_LOCKS = {"final two minutes", "crunch time", "overtime", "empty net"}


def threat(g: GameState | None, lock: str | None = None) -> str:
    """A scoring chance right now, in words ('' = none): what earns a box the full screen for a moment."""
    if g is None or g.phase != Phase.LIVE:
        return ""
    s = g.situation
    if g.league in GRIDIRON and production.red_zone(g):
        return "red zone"
    if lock == "red zone drive":
        return "red zone"
    if g.league == League.SOCCER and s.penalty_for:
        return "penalty"
    if g.league == League.NHL and (s.strength or "").replace(" ", "") in ("5v3", "6v3", "4v3"):
        return "5-on-3"
    return ""


@dataclass
class Seat:
    """One live game as the director sees it."""
    gid: str
    score: float = 0.0          # how exciting it is now (the scorer's 0-100)
    close: bool = False         # close game, or late and close
    threat: str = ""            # a scoring chance right now ("red zone"), '' = none
    crunch: bool = False        # its finish (final two minutes, OT): one game, full attention
    garbage: bool = False       # decided game
    ok: bool = True             # followed by Auto and on YouTube TV (Multiview only mixes YouTube TV games)


@dataclass
class Action:
    kind: str                   # open | rebuild | audio | full | back | exit
    games: tuple[str, ...] = ()
    audio: str | None = None
    full: str | None = None
    reason: str = ""


@dataclass
class Director:
    cfg: object
    clock: object = time.time
    mode: str = "single"        # single | multi | full
    games: tuple[str, ...] = ()
    audio: str | None = None
    full: str | None = None
    since: float = 0.0          # when the mode last changed
    audio_since: float = 0.0
    _want_since: float | None = None   # entering: the reason has held since
    _out_since: float | None = None    # leaving: the reason has held since
    _calm_since: float | None = None   # full screen: the threat ended at
    _changes: deque = field(default_factory=lambda: deque(maxlen=40))
    cooldown_until: float = 0.0
    note: str = ""

    def c(self, key: str, default):
        v = self.cfg.get(f"multiview.{key}", default) if self.cfg is not None else default
        return default if v is None else v

    # --- the rules ---------------------------------------------------------------------------

    def eligible(self, seats: list[Seat]) -> list[Seat]:
        """Games worth a box, best first: followed, on YouTube TV, not decided, and close or important."""
        lo = float(self.c("min_score", 45))
        out = [s for s in seats if s.ok and not s.garbage and (s.close or s.crunch or s.threat or s.score >= lo)]
        return sorted(out, key=lambda s: (bool(s.threat), s.score), reverse=True)[: int(self.c("max_games", 4))]

    def _rate_ok(self, now: float) -> bool:
        recent = [t for t in self._changes if now - t < 300]
        return len(recent) < int(self.c("max_changes_5min", 6))

    def _set(self, mode: str, now: float, **kw) -> None:
        self._prev = (self.mode, self.since, self.games, self.audio, self.full)
        self.mode, self.since = mode, now
        self._changes.append(now)
        self._out_since = self._calm_since = None
        for k, v in kw.items():
            setattr(self, k, v)

    def step(self, seats: list[Seat]) -> Action | None:
        now = self.clock()
        by = {s.gid: s for s in seats}
        if self.mode == "single":
            return self._from_single(seats, now)
        boxes = [by[g] for g in self.games if g in by and not by[g].garbage]
        # Crunch time in one of the boxes: that game alone, Pulse's normal Auto takes it from here.
        hot = next((s for s in boxes if s.crunch), None)
        if hot and now - self.since >= float(self.c("crunch_exit_s", 15)):
            self._set("single", now, games=(), audio=None, full=None)
            return Action("exit", (hot.gid,), reason=f"crunch time in {hot.gid}: one game")
        if self.mode == "full":
            return self._from_full(boxes, now)
        return self._from_multi(boxes, seats, now)

    def _from_single(self, seats: list[Seat], now: float) -> Action | None:
        el = self.eligible(seats)
        threats = [s for s in el if s.threat]
        want = (len(el) >= 2 and not any(s.crunch for s in el) and len(threats) != 1)
        if not want or now < self.cooldown_until:
            self._want_since = None
            return None
        if self._want_since is None:
            self._want_since = now
        if now - self._want_since < float(self.c("enter_confirm_s", 20)):
            return None
        if now - self.since < float(self.c("min_single_s", 60)) or not self._rate_ok(now):
            return None
        games = tuple(s.gid for s in el)
        self._want_since = None
        self._set("multi", now, games=games, audio=games[0], full=None)
        self.audio_since = now
        why = "two scoring chances at once" if len(threats) >= 2 else f"{len(games)} close games at once"
        return Action("open", games, audio=games[0], reason=why)

    def _from_multi(self, boxes: list[Seat], seats: list[Seat], now: float) -> Action | None:
        live = [s for s in boxes if s.ok]
        stay = now - self.since
        # A box's game ended or dropped out and another is worth its place: new lineup (slow, so not often).
        gone = [g for g in self.games if g not in {s.gid for s in live}]
        if gone:
            keep = [g for g in self.games if g not in gone]
            el = [s.gid for s in self.eligible(seats)]
            new = tuple(dict.fromkeys(keep + [g for g in el if g not in keep]))[: int(self.c("max_games", 4))]
            if len(new) >= 2 and set(new) != set(keep):
                if stay >= float(self.c("rebuild_min_s", 90)) and self._rate_ok(now):
                    self._set("multi", now, games=new, audio=self.audio if self.audio in new else new[0], full=None)
                    self.audio_since = now
                    return Action("rebuild", new, audio=self.audio, reason=f"{', '.join(gone)} is over: new lineup")
                return None
        # Not enough left to share the screen: back to one game (after the minimum stay, if it holds).
        if len(live) < 2:
            self._out_since = self._out_since or now
            if (now - self._out_since >= float(self.c("exit_confirm_s", 30))
                    and stay >= float(self.c("min_multi_s", 90)) and self._rate_ok(now)):
                self._set("single", now, games=(), audio=None, full=None)
                return Action("exit", tuple(s.gid for s in live[:1]), reason="fewer than two games worth a box")
            return None
        self._out_since = None
        # One box alone has a scoring chance: full screen on it for the play (the sound goes with it).
        threats = [s for s in live if s.threat]
        if len(threats) == 1 and self.c("full_screen", True):
            if stay < float(self.c("full_after_s", 8)) or not self._rate_ok(now):
                return None
            t = threats[0]
            self._set("full", now, full=t.gid, audio=t.gid)
            self.audio_since = now
            return Action("full", self.games, audio=t.gid, full=t.gid, reason=f"{t.threat} in {t.gid}: full screen")
        return self._audio(live, now)

    def _audio(self, live: list[Seat], now: float) -> Action | None:
        """Hear the hottest box. A scoring chance takes the audio quickly; otherwise it must be clearly hotter
        and the current box must have had its minimum time."""
        best = max(live, key=lambda s: (bool(s.threat), s.score))
        cur = next((s for s in live if s.gid == self.audio), None)
        if cur is None:
            self.audio, self.audio_since = best.gid, now
            return Action("audio", self.games, audio=best.gid, reason="the box you heard is gone")
        if best.gid == cur.gid:
            return None
        held = now - self.audio_since
        if best.threat and not cur.threat:
            ok = held >= float(self.c("audio_threat_s", 4))
        else:
            ok = (held >= float(self.c("audio_min_s", 15))
                  and best.score - cur.score >= float(self.c("audio_margin", 10)))
        if not ok:
            return None
        self.audio, self.audio_since = best.gid, now
        return Action("audio", self.games, audio=best.gid,
                      reason=f"{best.threat or 'more going on'} in {best.gid}")

    def _from_full(self, boxes: list[Seat], now: float) -> Action | None:
        f = next((s for s in boxes if s.gid == self.full), None)
        others = [s for s in boxes if s.gid != self.full and s.threat]
        held = now - self.since
        if f is None:     # that game is gone: back to the boxes
            self._set("multi", now, full=None)
            self.audio_since = now
            return Action("back", self.games, audio=self.audio, reason="the full-screen game ended")
        if others and held >= float(self.c("full_min_other_s", 8)):
            o = max(others, key=lambda s: s.score)
            self._set("multi", now, full=None, audio=o.gid)
            self.audio_since = now
            return Action("back", self.games, audio=o.gid, reason=f"{o.threat} in {o.gid} too: back to the boxes")
        if f.threat:
            self._calm_since = None
            return None
        self._calm_since = self._calm_since or now
        if (now - self._calm_since >= float(self.c("full_hold_s", 12))
                and held >= float(self.c("min_full_s", 20))):
            self._set("multi", now, full=None)
            self.audio_since = now
            return Action("back", self.games, audio=self.audio, reason="the scoring chance is over: back to the boxes")
        return None

    def undo(self) -> None:
        """The move never reached the TV (no safe moment came to leave the game on screen): as if it wasn't
        decided. Not a failure, no back-off, and it doesn't count against the pacing; the reason has to hold
        again before the next try."""
        prev = getattr(self, "_prev", None)
        if prev is None:
            return
        self.mode, self.since, self.games, self.audio, self.full = prev
        if self._changes:
            self._changes.pop()
        self._prev = None
        self._want_since = None

    def hand_over(self, why: str = "") -> bool:
        """Something else takes the TV to one game right now (an urgent or score cut elsewhere, you picking a
        game): Multiview is over. True if it was up. Counts as a change, so it doesn't come straight back."""
        if self.mode == "single":
            return False
        self._set("single", self.clock(), games=(), audio=None, full=None)
        self.note = why
        return True

    def hear(self, gid: str) -> Action | None:
        """An urgent moment in one of the boxes (the one-game Auto would cut to it): give it the sound now,
        inside Multiview, instead of leaving it. In full screen on another box: back to the boxes with it."""
        now = self.clock()
        if gid not in self.games:
            return None
        if self.mode == "full" and self.full != gid:
            self._set("multi", now, full=None, audio=gid)
            self.audio_since = now
            return Action("back", self.games, audio=gid, reason=f"big moment in {gid}: back to the boxes")
        if self.mode == "multi" and self.audio != gid:
            self.audio, self.audio_since = gid, now
            return Action("audio", self.games, audio=gid, reason=f"big moment in {gid}")
        return None

    def failed(self, why: str) -> None:
        """The TV couldn't do it: back to one game and leave it alone for a while."""
        now = self.clock()
        self.mode, self.games, self.audio, self.full, self.since = "single", (), None, None, now
        self.cooldown_until = now + float(self.c("fail_cooldown_s", 600))
        self.note = why

    def view(self) -> dict:
        return {"mode": self.mode, "games": list(self.games), "audio": self.audio, "full": self.full,
                "note": self.note, "since": self.since}


# --- labels over the boxes ---------------------------------------------------------------------------

def box_label(g: GameState | None, gid: str, rect, audio: bool, full: bool = False) -> dict:
    """What the stick draws on one box: matchup and score, the situation, a RED ZONE / CRUNCH tag, and the
    audio marker. rect = (x, y, w, h) as fractions of the screen."""
    x, y, w, h = (round(float(v), 4) for v in rect)
    d: dict = {"x": x, "y": y, "w": w, "h": h, "audio": bool(audio), "game": gid}
    if g is None:
        return d
    t = threat(g)
    tag = "RED ZONE" if t == "red zone" else t.upper() if t else ("CRUNCH TIME" if g.phase == Phase.LIVE and
                                                                  _crunchy(g) else "")
    # Visual, not sentences: score chips in team colors, the clock, a short tag. No down-and-distance line.
    d.update(meta=production.clock(g), tag=tag, score=production.score(g), **production.teams(g))
    return {k: v for k, v in d.items() if v not in (None, "")}


def _crunchy(g: GameState) -> bool:
    try:
        from redzone.scoring.engine import crunch_time
        return bool(crunch_time(g))
    except Exception:     # labels never break on a scoring change
        return False


def boxes_for(games: tuple[str, ...], lookup, audio: str | None, rects=None) -> list[dict]:
    rects = rects or LAYOUTS.get(len(games)) or []
    return [box_label(lookup(gid), gid, r, gid == audio) for gid, r in zip(games, rects)]


# --- the runner: the director on Pulse's clock, its actions on the TV ---------------------------------

class Multiview:
    """Glue between the engine (games and scores), the Director and the TV route. The engine calls tick()
    from its decide loop; while it returns True, Multiview owns the TV and the one-game Auto doesn't switch
    or replay (engine._multiview_holds), except an urgent or score cut elsewhere, which ends Multiview under
    the cut's own cover (hand_over).

    How it looks on the TV (the Pulse app on the stick):
      * going in, a new lineup, coming out: Pulse's cover goes up first (a small grid and the games' score
        chips going in; the next game's card coming out), YouTube TV's panel, builder and boxes are worked
        behind it, and it lifts only once the boxes really show (Navigator.landed), or the single game plays.
      * if building it fails: Back out of the menus and back to the game that was on, still under the cover.
      * the labels go only on boxes read after the move landed; every move first drops the old ones, and a
        label refresh queued before a move is thrown away (no label ever floats over the wrong box).
    """

    def __init__(self, engine, clock=time.time):
        self.engine = engine
        self.cfg = engine.cfg
        self.director = Director(self.cfg, clock)
        self.clock = clock
        self.rects: list | None = None      # the boxes as read off the screen (None = the stock layout)
        self.busy = False
        self.last: str = ""                 # what it last did, for the phone and the log
        self._labels_sent = (None, 0.0)
        self._gen = 0                       # bumped by every TV move: label sends queued before it are dropped
        self._label_lock: asyncio.Lock | None = None
        self._nav = None

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("multiview.enabled", False))

    @property
    def owns_tv(self) -> bool:
        return self.director.mode != "single"

    def clips_ok(self) -> bool:
        """The side clip box (another Pulse graphic over the game): never while several games share the
        screen, nor while a Multiview move is on the TV."""
        return not (self.owns_tv or self.busy)

    def route(self) -> str:
        """youtubetv (the stick's YouTube TV Multiview), samsung (the TV's Multi View, blind keys), or ''."""
        from redzone.tuners.samsung_multiview import samsung_ready
        want = str(self.cfg.get("multiview.route", "auto") or "auto")
        st = self.engine.control.main
        kind = getattr(st, "kind", "")
        yt = kind in ("agent", "adb", "relay") and bool((getattr(st, "packages", None) or {}).get("youtubetv"))
        sam = samsung_ready(self.cfg)
        if want == "youtubetv":
            return "youtubetv" if yt else ""
        if want == "samsung":
            return "samsung" if sam else ""
        return "youtubetv" if yt else ("samsung" if sam else "")

    def seats(self, cands: dict) -> list[Seat]:
        eng = self.engine
        out = []
        close_at = float(self.cfg.get("multiview.close_at", 0.6))
        for gid, x in cands.items():
            g = eng.merger.games.get(gid)
            sc = x.scored
            if g is None or g.phase != Phase.LIVE:
                continue
            target = x.target or ""
            ok = target.startswith("youtubetv:") and eng.auto_on(gid, g) and not eng.decider.user.excluded(gid)
            out.append(Seat(gid, float(sc.score), close=bool(sc.crunch) or float(sc.closeness or 0) >= close_at,
                            threat=threat(g, sc.lock), crunch=bool(sc.crunch) or (sc.lock in CRUNCH_LOCKS),
                            garbage=bool(sc.garbage), ok=ok))
        return out

    def _free_to_enter(self) -> bool:
        """One owner of the TV at a time: no going in while a one-game switch, its heads-up or a replay is on,
        nor within min_single_s of the last cut (no ping-pong between one game and several)."""
        eng = self.engine
        ctl, dec = eng.control, eng.decider
        task = getattr(ctl, "_task", None)
        if task is not None and not task.done():
            return False
        if getattr(eng.tv, "pending", None) or dec.replaying is not None or ctl.replay_on is not None:
            return False
        last = dec.history[-1][0] if dec.history else 0.0
        return time.time() - last >= float(self.cfg.get("multiview.min_single_s", 60))

    def tick(self, cands: dict) -> bool:
        """One decide step. True = Multiview has the TV (the engine leaves it alone)."""
        d = self.director
        if self.busy:
            return True               # a Multiview move is on the TV right now: nothing else touches it
        if not self.enabled:
            if d.mode != "single":
                gid = d.audio or (d.games[0] if d.games else None)
                d.hand_over("turned off")
                self._exit(gid, "turned off")
            return self.busy
        dec = self.engine.decider
        if dec.user.paused or dec.safe_mode or dec.user.locked_game or time.time() < dec.user.manual_until:
            return self.owns_tv       # you're in charge: no new Multiview moves
        if d.mode == "single" and (not self.route() or not self._free_to_enter()):
            return False
        was_audio = d.audio
        act = d.step(self.seats(cands))
        if act is not None:
            self._do(act, was_audio)
        self._labels()
        return self.owns_tv or self.busy      # leaving takes a moment too: the one-game switch waits for it

    def hand_over(self, why: str):
        """An urgent / score cut elsewhere, or you picking a game: Multiview ends now. Returns the step that
        leaves it on the TV, for the cut to run under its own cover before it tunes (control.submit prep),
        or None if Multiview wasn't up."""
        d = self.director
        full = d.full is not None
        if not d.hand_over(why):
            return None
        self.last = why
        self.rects = None
        self._gen += 1
        self._labels_sent = (None, self.clock())
        if not self.engine.control.live_control or self.route() != "youtubetv":
            return None
        nav = self._nav

        async def leave():
            from redzone.tuners import yttv_multiview
            st = self.engine.control.main
            await self._labels_now(None)
            await (nav or yttv_multiview.Navigator(self.cfg)).leave(st, full=full)
            self.engine.control.on_target = self.engine.control.on_game = None
        return leave

    def hear(self, gid: str) -> bool:
        """An urgent moment in a box: the sound goes there (see Director.hear). True if that's in hand."""
        if self.busy or gid not in self.director.games:
            return False
        act = self.director.hear(gid)
        if act is not None:
            self._do(act, self.director.audio)
        return True

    # --- doing it on the TV --------------------------------------------------------------------

    def _do(self, act: Action, was_audio: str | None = None) -> None:
        eng = self.engine
        log.info("multiview: %s %s (%s)", act.kind, ",".join(act.games), act.reason)
        self.last = act.reason
        if act.kind == "exit":
            self._exit(act.games[0] if act.games else was_audio, act.reason, crunch="crunch" in act.reason)
            return
        before = eng.decider.current
        if act.kind == "open" and before in act.games and act.games[0] != before:
            # The game on screen goes first: it's playing already, so YouTube TV's builder starts from it
            # without a second tune.
            games = (before,) + tuple(g for g in act.games if g != before)
            act.games = games
            self.director.games = games
        if not eng.control.live_control:
            if act.kind in ("open", "rebuild", "audio", "back", "full") and act.audio:
                eng.decider.now_showing(act.audio, settled=act.kind in ("open", "rebuild"))
            return              # dry run: the phone shows what it would do, the TV isn't touched
        self.busy = True
        self._gen += 1
        if act.kind in ("open", "rebuild"):
            eng.control.exclusive(lambda: self._enter_tv(act, before, was_audio), self._done(act))
        else:
            eng.control.exclusive(lambda: self._run(act), self._done(act))

    def _exit(self, gid: str | None, why: str, crunch: bool = False) -> None:
        """Back to one game, under the cover: the cover goes up with that game's card, Back leaves Multiview,
        the game is tuned, and the cover lifts once it plays (control's own landed check)."""
        eng = self.engine
        ctl = eng.control
        self.rects = None
        self._gen += 1
        self._labels_sent = (None, self.clock())
        self.last = why
        target = getattr(eng.where.get(gid or ""), "target", None) if gid else None
        if not ctl.live_control or not target:
            eng.decider.current = None       # Auto picks the best game again and tunes it normally
            if ctl.live_control and self.route():
                ctl.graphic("clear", what="multiview")
            return
        route = self.route()
        full = self.director._prev[4] is not None if getattr(self.director, "_prev", None) else False
        nav = self._nav
        g = eng.merger.games.get(gid)
        before = eng.decider.current

        async def leave():
            from redzone.tuners import samsung_multiview, yttv_multiview
            await self._labels_now(None)
            if route == "samsung":
                await samsung_multiview.close(ctl, self.cfg)
            else:
                await (nav or yttv_multiview.Navigator(self.cfg)).leave(ctl.main, full=full)

        async def work():
            # Leaving waits for a safe moment in the game you hear, like any cut (crunch time: briefly).
            limit = URGENT_SAFE_WAIT_S if crunch else None
            if before and limit is not None:
                await ctl._wait_safe(lambda: eng.safe_to_leave(before), limit)
            elif before:
                await ctl._wait_safe(lambda: eng.safe_to_leave(before), self._safe_wait_s())
            ctl._on_cover = None
            return await ctl.execute(target, None, None, show=eng._show(gid, "crunch" if crunch else "home"),
                                     game=g, prep=leave)

        def done(out):
            self.busy = False
            ok = bool(getattr(out, "ok", False)) if not isinstance(out, tuple) else bool(out[0])
            if ok:
                ctl.last = out
                eng.decider.now_showing(gid)
            else:
                eng.decider.current = None
                why_ = getattr(out, "detail", None) or (out[1] if isinstance(out, tuple) else "")
                eng.toast(f"Couldn't go back to one game: {str(why_)[:60]}", "warn")
            self._labels(force=True)
            eng.broadcast()
        self.busy = True
        ctl.exclusive(work, done)

    def _done(self, act: Action):
        def done(ok_why):
            self.busy = False
            ok, why = ok_why if isinstance(ok_why, tuple) else (bool(ok_why), "")
            if not ok and why == NO_SAFE_MOMENT:
                self.director.undo()          # nothing happened on the TV: as if it wasn't decided
                log.info("multiview %s called off: no safe moment", act.kind)
            elif not ok and act.kind in ("open", "rebuild"):
                self.director.failed(why or "couldn't open Multiview")
                self.engine.toast(f"Couldn't show several games: {why or 'no Multiview'}", "warn")
            elif not ok and act.kind in ("full", "back", "audio"):
                log.info("multiview %s didn't confirm: %s", act.kind, why)
            self._labels(force=True)
            self.engine.broadcast()
        return done

    @asynccontextmanager
    async def _covered(self, st, card: dict):
        """Pulse's cover over everything YouTube TV shows meanwhile. Re-sent every 40 s (the app holds it up to
        60 s at a time; a slow build must never show its menus). Lifted by the caller (_lift) once it landed."""
        ctl = self.engine.control
        kw = dict(hold=True, hold_s=60.0, dim=bool(self.cfg.get("agent.dim", True)), **card)
        up = await ctl._graphic(st, "bumper", 1.0, **kw)

        async def keep():
            while True:
                await asyncio.sleep(40.0)
                await ctl._graphic(st, "bumper", 1.0, **kw)
        k = asyncio.get_running_loop().create_task(keep()) if up else None
        try:
            yield up
        except asyncio.CancelledError:
            raise                      # a newer move took over and brings its own cover
        except Exception:
            await ctl._graphic(st, "clear", what="bumper")
            raise
        finally:
            if k is not None:
                k.cancel()

    async def _lift(self, st) -> None:
        await self.engine.control._graphic(st, "live")

    async def _stop_clip(self, st) -> None:
        """No side clip box while several games share the screen."""
        if not getattr(st, "clips", False):
            return
        try:
            cs = await st.clip_state()
            if cs.get("id") and cs.get("state") in ("loading", "playing"):
                await st.clip_stop(cs["id"], exit="slide")
        except Exception:      # a clip never gets in the way of Multiview
            log.debug("couldn't stop the clip", exc_info=True)

    async def _enter_tv(self, act: Action, before: str | None, was_audio: str | None):
        """Open or re-lay Multiview, all of it under the cover."""
        from redzone.tuners import samsung_multiview, yttv_multiview
        eng = self.engine
        ctl = eng.control
        st = ctl.main
        route = self.route()
        games = [eng.merger.games.get(g) for g in act.games]
        targets = [eng.where[g].target if g in eng.where else None for g in act.games]
        # A safe moment in the game on screen (or the one you hear), the same rule as a one-game cut.
        leaving = before if act.kind == "open" else (was_audio or before)
        if leaving and not await ctl._wait_safe(lambda: eng.safe_to_leave(leaving), self._safe_wait_s()):
            return False, NO_SAFE_MOMENT
        if route == "samsung":
            return await samsung_multiview.run(ctl, self.cfg, act, targets, games)
        await self._stop_clip(st)
        await self._labels_now(None)
        old = self._nav
        nav = yttv_multiview.Navigator(self.cfg)
        async with self._covered(st, production.multiview_card(games)):
            if act.kind == "rebuild":
                # Out of the old boxes first (a channel link sent inside Multiview may not leave it cleanly).
                await (old or nav).leave(st, full=bool(getattr(self.director, "_prev", None)
                                                       and self.director._prev[4]))
                ctl.on_target = ctl.on_game = None
            tuned = (act.kind == "open" and ctl.on_target == targets[0] and ctl.on_game == act.games[0]
                     and ctl.on_target is not None)
            res = await nav.open(st, games, targets, tune=lambda t, g: ctl._tune(st, t, None, g), tuned=tuned)
            ctl.on_app = "youtubetv"
            if res.ok:
                ctl.on_target = ctl.on_game = None     # the TV shows several games, not one target
                self.rects = res.rects or None
                self._nav = nav
                if act.audio and act.audio in act.games and act.audio != act.games[0]:
                    await nav.focus(st, self._rects(act.games), act.games.index(act.audio))
                await self._lift(st)
                eng.decider.now_showing(act.audio or act.games[0])
                self._labels_sent = (None, 0.0)
                await self._labels_now(self._want_labels())
                return True, ""
            # It didn't work: out of YouTube TV's menus and back to the game that was on, still covered.
            log.info("multiview %s failed (%s): backing out to %s", act.kind, res.error, leaving)
            await nav.back_out(st)
            back_t = getattr(eng.where.get(leaving or ""), "target", None)
            back_g = eng.merger.games.get(leaving or "")
            on_it = (back_t and act.kind == "open" and targets and targets[0] == back_t
                     and any("tuned" in s or "already" in s for s in res.steps))
            if back_t and not on_it:
                card = production.bumper(back_g, "home", eng._name(leaving))
                await ctl._graphic(st, "bumper", 1.0, hold=True, hold_s=60.0,
                                   dim=bool(self.cfg.get("agent.dim", True)), **card)
                r = await ctl._tune(st, back_t, None, back_g)
                if r.ok:
                    ctl.on_target, ctl.on_game = back_t, leaving
                else:
                    ctl.on_target = ctl.on_game = None
            elif on_it:
                ctl.on_target, ctl.on_game = back_t, leaving
            await self._lift(st)
            eng.decider.now_showing(leaving) if leaving else None
            return False, res.error

    async def _run(self, act: Action):
        """Moves inside Multiview: the sound to another box, a box full screen, back to the boxes."""
        from redzone.tuners import samsung_multiview, yttv_multiview
        eng = self.engine
        ctl = eng.control
        route = self.route()
        if route == "samsung":
            games = [eng.merger.games.get(g) for g in act.games]
            return await samsung_multiview.run(ctl, self.cfg, act, [], games)
        nav = self._nav or yttv_multiview.Navigator(self.cfg)
        self._nav = nav
        st = ctl.main
        rects = self._rects(act.games)
        if act.kind == "audio" and act.audio in act.games:
            ok = await nav.focus(st, rects, act.games.index(act.audio))
            if ok:
                eng.decider.now_showing(act.audio, settled=False)
                await self._labels_now(self._want_labels())     # the focus mark moves with the sound
            return ok, "" if ok else "couldn't move to that box"
        if act.kind == "full" and act.full in act.games:
            await self._labels_now(None)        # no box labels over one big picture
            ok = await nav.full_screen(st, rects, act.games.index(act.full))
            if ok:
                eng.decider.now_showing(act.full, settled=False)
                show = production.bumper(eng.merger.games.get(act.full), "", eng._name(act.full))
                await ctl._graphic(st, "bumper", float(self.cfg.get("agent.bumper_s", 3.0)), **show)
            return ok, "" if ok else "full screen not confirmed"
        if act.kind == "back":
            await self._labels_now(None)
            ok = await nav.back_to_boxes(st)
            if ok and act.audio in act.games:
                await nav.focus(st, rects, act.games.index(act.audio))
                eng.decider.now_showing(act.audio, settled=False)
            if ok:
                await self._labels_now(self._want_labels())
            return ok, "" if ok else "back to the boxes not confirmed"
        return True, ""

    def _safe_wait_s(self) -> float:
        return float(self.cfg.get("multiview.safe_wait_s", 25.0))

    def _rects(self, games: tuple[str, ...]):
        if self.rects and len(self.rects) == len(games):
            return self.rects
        return LAYOUTS.get(len(games)) or []

    # --- the labels -----------------------------------------------------------------------------

    def _can_label(self) -> bool:
        ctl = self.engine.control
        return bool(self.cfg.get("multiview.labels", True) and ctl.live_control and ctl.graphics_on()
                    and "multiview" in (getattr(ctl.main, "graphics", ()) or ()))

    def _want_labels(self) -> list[dict] | None:
        d = self.director
        if not (self.enabled and d.mode == "multi" and self._can_label()):
            return None
        return boxes_for(d.games, self.engine.merger.games.get, d.audio, self._rects(d.games))

    def _lock(self) -> asyncio.Lock:
        if self._label_lock is None:
            self._label_lock = asyncio.Lock()
        return self._label_lock

    async def _send(self, boxes: list[dict] | None) -> None:
        ctl = self.engine.control
        st = ctl.main
        if boxes is None:
            await ctl._graphic(st, "clear", what="multiview")
        elif hasattr(st, "multiview_labels"):
            try:
                await st.multiview_labels(boxes)
            except Exception:       # labels never get in the way
                log.debug("labels failed", exc_info=True)

    async def _labels_now(self, boxes: list[dict] | None) -> None:
        """From inside a TV move: in order, after anything queued, and it becomes what was last sent."""
        if boxes is not None and not self._can_label():
            return
        if boxes is None and not self.engine.control.graphics_on():
            return
        async with self._lock():
            await self._send(boxes)
        self._labels_sent = (boxes, self.clock())

    def _labels(self, force: bool = False) -> None:
        """Keep the labels fresh (scores, the clock): sent when they change, refreshed every 30 s. Never during a
        move; a refresh queued just before a move starts is dropped (the move bumps the generation)."""
        if self.busy:
            return
        want = self._want_labels()
        last, at = self._labels_sent
        if not force and want == last and (want is None or self.clock() - at < 30):
            return
        if want is None and last is None:
            return
        self._labels_sent = (want, self.clock())
        if want is None and not self.engine.control.graphics_on():
            return
        gen = self._gen

        async def send():
            async with self._lock():
                if gen != self._gen or self.busy:
                    return
                await self._send(want)
        try:
            asyncio.get_running_loop().create_task(send())
        except RuntimeError:          # no loop (a test calling tick() bare): nothing to draw on anyway
            pass

    def view(self) -> dict:
        v = self.director.view()
        v.update(enabled=self.enabled, route=self.route() if self.enabled else "", last=self.last,
                 busy=self.busy)
        return v
