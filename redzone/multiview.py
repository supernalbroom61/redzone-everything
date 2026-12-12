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
from dataclasses import dataclass, field

from redzone import production
from redzone.models import GRIDIRON, GameState, League, Phase

log = logging.getLogger(__name__)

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
    d.update(line=production._clip(production.situation(g), 40), meta=production.clock(g), tag=tag,
             score=production.score(g), **production.teams(g))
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
    from its decide loop; while it returns True, Multiview owns the TV and the engine doesn't switch."""

    def __init__(self, engine, clock=time.time):
        self.engine = engine
        self.cfg = engine.cfg
        self.director = Director(self.cfg, clock)
        self.clock = clock
        self.rects: list | None = None      # the boxes as read off the screen (None = the stock layout)
        self.busy = False
        self.last: str = ""                 # what it last did, for the phone and the log
        self._labels_sent = (None, 0.0)

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("multiview.enabled", False))

    @property
    def owns_tv(self) -> bool:
        return self.enabled and self.director.mode != "single"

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

    def tick(self, cands: dict) -> bool:
        """One decide step. True = Multiview has the TV (the engine leaves it alone)."""
        if not self.enabled:
            if self.director.mode != "single":
                self._leave("turned off")
            return False
        if self.busy:
            return True               # a Multiview move is on the TV right now: nothing else touches it
        dec = self.engine.decider
        if dec.user.paused or dec.safe_mode or dec.user.locked_game or time.time() < dec.user.manual_until:
            return self.owns_tv       # you're in charge: no new Multiview moves
        if self.director.mode == "single" and not self.route():
            return False
        act = self.director.step(self.seats(cands))
        if act is not None:
            self._do(act)
        self._labels()
        return self.owns_tv or self.busy      # leaving takes a moment too: the one-game switch waits for it

    def _leave(self, why: str) -> None:
        self.director.mode, self.director.games, self.director.full = "single", (), None
        self.engine.decider.current = None       # Auto picks the best game again and tunes it normally
        self.last = why

    def _do(self, act: Action) -> None:
        eng = self.engine
        log.info("multiview: %s %s (%s)", act.kind, ",".join(act.games), act.reason)
        self.last = act.reason
        if act.kind == "exit":
            self.rects = None
            # Auto's decider believes it's on whatever it picked last; clearing it makes the next decision a real
            # switch to the best single game (the crunch game, normally), through the usual bumper and tune.
            eng.decider.current = None
            eng.control.graphic("clear", what="multiview")
            route = self.route()
            if route and eng.control.live_control:
                self.busy = True
                eng.control.exclusive(lambda: self._exit_tv(route, act), self._done(act))
            return
        if not eng.control.live_control:
            return              # dry run: the phone shows what it would do, the TV isn't touched
        self.busy = True
        eng.control.exclusive(lambda: self._run(act), self._done(act))

    def _done(self, act: Action):
        def done(ok_why):
            self.busy = False
            ok, why = ok_why if isinstance(ok_why, tuple) else (bool(ok_why), "")
            if act.kind == "exit":
                # Auto kept deciding while the TV was busy: make its next decision a real switch again.
                self.engine.decider.current = None
            if not ok and act.kind in ("open", "rebuild"):
                self.director.failed(why or "couldn't open Multiview")
                self.engine.decider.current = None
                self.engine.toast(f"Couldn't show several games: {why or 'no Multiview'}", "warn")
            elif not ok and act.kind in ("full", "back"):
                log.info("multiview %s didn't confirm: %s", act.kind, why)
            self._labels(force=True)
            self.engine.broadcast()
        return done

    async def _run(self, act: Action):
        from redzone.tuners import samsung_multiview, yttv_multiview
        eng = self.engine
        ctl = eng.control
        route = self.route()
        games = [eng.merger.games.get(g) for g in act.games]
        targets = [eng.where[g].target if g in eng.where else None for g in act.games]
        if route == "samsung":
            return await samsung_multiview.run(ctl, self.cfg, act, targets, games)
        nav = yttv_multiview.Navigator(self.cfg)
        st = ctl.main
        if act.kind in ("open", "rebuild"):
            res = await nav.open(st, games, targets, tune=lambda t, g: ctl._tune(st, t, None, g))
            ctl.on_target = ctl.on_game = None     # the TV shows several games, not one target
            ctl.on_app = "youtubetv"
            if res.ok:
                self.rects = res.rects or None
                nav.focus_idx = 0
                self._nav = nav
                if act.audio and act.audio != act.games[0]:
                    await nav.focus(st, self._rects(act.games), act.games.index(act.audio))
            return res.ok, res.error
        nav = getattr(self, "_nav", None) or nav
        self._nav = nav
        rects = self._rects(act.games)
        if act.kind == "audio" and act.audio in act.games:
            ok = await nav.focus(st, rects, act.games.index(act.audio))
            return ok, "" if ok else "couldn't move to that box"
        if act.kind == "full" and act.full in act.games:
            ctl.graphic("clear", what="multiview")
            ok = await nav.full_screen(st, rects, act.games.index(act.full))
            if ok:
                show = production.bumper(eng.merger.games.get(act.full), "", eng._name(act.full))
                await ctl._graphic(st, "bumper", float(self.cfg.get("agent.bumper_s", 3.0)), **show)
            return ok, "" if ok else "full screen not confirmed"
        if act.kind == "back":
            ok = await nav.back_to_boxes(st)
            if ok and act.audio in act.games:
                await nav.focus(st, rects, act.games.index(act.audio))
            return ok, "" if ok else "back to the boxes not confirmed"
        return True, ""

    async def _exit_tv(self, route: str, act: Action):
        from redzone.tuners import samsung_multiview, yttv_multiview
        ctl = self.engine.control
        if route == "samsung":
            return await samsung_multiview.close(ctl, self.cfg)
        nav = getattr(self, "_nav", None) or yttv_multiview.Navigator(self.cfg)
        ok = await nav.leave(ctl.main, full=act.full is not None or self.director.full is not None)
        ctl.on_target = ctl.on_game = None
        return ok, ""

    def _rects(self, games: tuple[str, ...]):
        if self.rects and len(self.rects) == len(games):
            return self.rects
        return LAYOUTS.get(len(games)) or []

    def _labels(self, force: bool = False) -> None:
        """The labels on each box (Pulse app on the stick only): sent when they change, refreshed every 30 s."""
        d = self.director
        ctl = self.engine.control
        want = None
        if (self.enabled and d.mode == "multi" and not self.busy and self.cfg.get("multiview.labels", True)
                and ctl.live_control and ctl.graphics_on() and "multiview" in (getattr(ctl.main, "graphics", ()) or ())):
            want = boxes_for(d.games, self.engine.merger.games.get, d.audio, self._rects(d.games))
        last, at = self._labels_sent
        if not force and want == last and (want is None or self.clock() - at < 30):
            return
        self._labels_sent = (want, self.clock())
        if want is None:
            if last is not None:
                ctl.graphic("clear", what="multiview")
            return
        ctl.multiview_labels(want)

    def view(self) -> dict:
        v = self.director.view()
        v.update(enabled=self.enabled, route=self.route() if self.enabled else "", last=self.last,
                 busy=self.busy)
        return v
