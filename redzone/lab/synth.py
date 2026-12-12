"""A made-up but realistic NFL Sunday, written in ESPN's summary format.

The backtester replays real archived games, but a fresh checkout has none. This builds a
slate of fake games play by play, with the same shape ESPN gives us (drives -> plays, with
wallclock, down & distance, scoring flags, timeouts, reviews, quarter breaks), so the whole
pipeline (parser, timeline, scorer, decider, grader) runs on it unchanged.

Same seed, same Sunday: the director's choices can be compared setting by setting.

Timing (wallclock = when the play ENDED, as in ESPN's feed):
  snap to snap, clock running     ~38-44 s       incomplete / out of bounds   ~20-28 s
  team timeout                    ~40-60 s       TV timeout                   ~100-150 s
  score -> kickoff (commercial)   ~120-170 s     end of quarter               ~120-180 s
  halftime                        ~800-900 s     two-minute warning           ~130-170 s
  injury / review                 ~80-140 s
"""
from __future__ import annotations

import random
from datetime import datetime, timezone

from redzone.lab.backtest import Replay
from redzone.models import League
from redzone.sources import espn

TEAMS = ["BUF", "MIA", "NYJ", "NE", "BAL", "PIT", "CLE", "CIN", "HOU", "IND", "JAX", "TEN", "KC", "LV",
         "LAC", "DEN", "DAL", "PHI", "NYG", "WSH", "CHI", "DET", "GB", "MIN", "ATL", "CAR", "NO", "TB"]
EARLY = "2026-11-08T18:00:00Z"   # 1:00 ET window
LATE = "2026-11-08T21:05:00Z"    # 4:05 ET window


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clock(s: float) -> str:
    s = max(0, int(s))
    return f"{s // 60}:{s % 60:02d}"


class _Game:
    """One fake game, played out drive by drive."""

    def __init__(self, gid: str, home: str, away: str, kick: float, rng: random.Random, edge: float):
        self.gid, self.home, self.away, self.rng = gid, home, away, rng
        self.ids = {home: f"{gid}1", away: f"{gid}2"}
        self.edge = edge          # >0: home is better (yards per play, fewer turnovers)
        self.t = kick             # wallclock
        self.q, self.clk = 1, 900.0
        self.score = {home: 0, away: 0}
        self.timeouts = {home: 3, away: 3}
        self.plays: list[dict] = []
        self.drives: list[dict] = []
        self.seq = 0
        self.warned = set()

    # ----- writing plays -----

    def _add(self, kind: str, text: str, gap: float, game_s: float = 0.0, scoring: bool = False,
             pos: str | None = None, down: int = 0, dist: int = 0, ytg: int = 0, turnover: bool = False) -> None:
        self.t += gap
        self.clk = max(0.0, self.clk - game_s)
        self.seq += 1
        p = {"id": f"{self.gid}{self.seq:04d}", "sequenceNumber": str(self.seq * 100),
             "type": {"text": kind}, "text": text,
             "homeScore": self.score[self.home], "awayScore": self.score[self.away],
             "period": {"number": self.q}, "clock": {"displayValue": _clock(self.clk)},
             "scoringPlay": scoring, "wallclock": _iso(self.t)}
        if turnover:
            p["isTurnover"] = True
        if pos:
            p["end"] = {"team": {"id": self.ids[pos]}, "down": down, "distance": dist, "yardsToEndzone": ytg}
        self.plays.append(p)

    def _other(self, team: str) -> str:
        return self.away if team == self.home else self.home

    def _hurry(self) -> bool:
        return self.q in (2, 4) and self.clk <= 120

    def _break(self, kind: str, text: str, lo: float, hi: float) -> None:
        self._add(kind, text, self.rng.uniform(lo, hi))

    def _warning(self) -> None:
        """The two-minute warning: logged when the clock crosses 2:00 in Q2/Q4."""
        if self.q in (2, 4) and self.clk <= 120 and self.q not in self.warned:
            self.warned.add(self.q)
            self.clk = min(self.clk, 120.0)
            self._break("Two-minute warning", "Two-Minute Warning", 4, 8)
            self.t += self.rng.uniform(125, 165)   # the snap after it is that far off

    # ----- the game -----

    def play_out(self) -> None:
        pos = self.home if self.rng.random() < 0.5 else self.away
        self._add("Kickoff", f"{pos} kicks off", 0.0, 0.0)
        ytg = 75
        halftime_done = False
        while True:
            ytg, pos = self._drive(pos, ytg)
            if self.clk <= 0:
                if self.q == 2 and not halftime_done:
                    halftime_done = True
                    self._add("End of Half", "END OF 2ND QUARTER", 5)
                    self.t += self.rng.uniform(800, 900)
                    self.q, self.clk = 3, 900.0
                    self.timeouts = {self.home: 3, self.away: 3}
                    self._add("Kickoff", "Kickoff to start the second half", 0.0)
                    pos, ytg = self.away if pos == self.home else self.home, 75
                elif self.q in (1, 3):
                    self._add("End Period", f"END OF QUARTER {self.q}", 5)
                    self.t += self.rng.uniform(120, 180)
                    self.q, self.clk = self.q + 1, 900.0
                else:
                    break
        self._add("End of Game", "END GAME", 5)

    def _yards(self, off: str, pass_play: bool) -> tuple[str, int, bool]:
        """(kind, yards, clock stops) for one ordinary snap."""
        r = self.rng
        boost = self.edge if off == self.home else -self.edge
        if pass_play:
            x = r.random()
            if x < 0.35 - 0.03 * boost:
                return "Pass Incompletion", 0, True
            if x < 0.41:
                return "Sack", -r.randint(4, 9), False
            big = r.random() < 0.06 + 0.015 * boost
            return "Pass Reception", (r.randint(20, 55) if big else r.randint(3, 16)), r.random() < 0.3
        big = r.random() < 0.03 + 0.01 * boost
        return "Rush", (r.randint(15, 45) if big else max(-3, int(r.gauss(4 + boost, 3)))), r.random() < 0.08

    def _drive(self, off: str, ytg: int) -> tuple[int, str]:
        """Play one possession. Returns (next possession's yards to go, team with the ball)."""
        r = self.rng
        dfn = self._other(off)
        down, dist = 1, 10
        while True:
            if self.clk <= 0:
                return ytg, off
            self._warning()
            if self.clk <= 0:
                return ytg, off
            hurry = self._hurry()
            # A snap: how long since the last play ended (huddle + play) and how much clock it burns.
            gap = r.uniform(18, 26) if hurry else r.uniform(36, 44)
            # Fourth down: punt, field goal or go for it.
            if down == 4:
                trail = (self.score[off] - self.score[dfn]) < 0
                late = self.q == 4 and self.clk < 300 and trail
                if ytg <= 35 and not (late and self.score[dfn] - self.score[off] > 3 and ytg > 5) and dist > 1:
                    good = r.random() < (0.92 if ytg <= 25 else 0.75)
                    if good:
                        self.score[off] += 3
                        self._add("Field Goal Good", f"{off} {ytg + 17} yard field goal is GOOD", gap, 5,
                                  scoring=True)
                        self._after_score(off)
                        return 75, dfn
                    self._add("Field Goal Missed", f"{off} {ytg + 17} yard field goal is No Good", gap, 5,
                              pos=dfn, down=1, dist=10, ytg=100 - ytg - 7)
                    return 100 - ytg - 7, dfn
                if not late and not (dist <= 1 and ytg < 50):
                    net = r.randint(35, 50)
                    back = min(80, max(10, 100 - (ytg - net)))
                    self._add("Punt", f"{off} punts {net} yards", gap, 8, pos=dfn, down=1, dist=10, ytg=back)
                    if r.random() < 0.3:
                        self._break("Timeout", "Timeout (TV)", 3, 6)
                        self.t += r.uniform(95, 140)
                    return back, dfn
            # Turnovers.
            boost = self.edge if off == self.home else -self.edge
            x = r.random()
            if x < 0.022 - 0.004 * boost:
                ret = r.randint(0, 30)
                if r.random() < 0.1:   # pick-six
                    self.score[dfn] += 7
                    self._add("Interception Return Touchdown", f"{off} pass INTERCEPTED, returned for a TOUCHDOWN",
                              gap, 8, scoring=True, turnover=True)
                    self._after_score(dfn)
                    return 75, off
                nxt = max(5, min(95, 100 - ytg + ret))
                self._add("Interception Return", f"{off} pass INTERCEPTED by {dfn}", gap, 8, pos=dfn,
                          down=1, dist=10, ytg=nxt, turnover=True)
                self._maybe_tv_timeout(0.35)
                return nxt, dfn
            if x < 0.031:
                nxt = max(5, min(95, 100 - ytg))
                self._add("Fumble Recovery (Opponent)", f"{off} FUMBLES, recovered by {dfn}", gap, 6, pos=dfn,
                          down=1, dist=10, ytg=nxt, turnover=True)
                self._maybe_tv_timeout(0.35)
                return nxt, dfn
            pass_play = r.random() < (0.75 if hurry else 0.55)
            kind, yds, stops = self._yards(off, pass_play)
            if ytg <= 20 and yds > 0 and r.random() < 0.5:   # the field shrinks near the goal line
                yds = yds // 3
            burn = r.uniform(4, 7) if (stops or hurry) else r.uniform(30, 40)
            if hurry and not stops and self.timeouts[off] and (self.score[off] <= self.score[dfn]):
                stops = True
            if yds >= ytg:   # touchdown
                self.score[off] += 7
                what = "Passing Touchdown" if pass_play else "Rushing Touchdown"
                self._add(what, f"{off} {ytg} yd {what.split()[0].lower()} TOUCHDOWN (kick is good)", gap, 6,
                          scoring=True)
                self._after_score(off)
                return 75, dfn
            ytg = min(99, ytg - yds)
            dist -= yds
            if dist <= 0:
                down, dist = 1, min(10, ytg)
            else:
                down += 1
                if down > 4:   # turnover on downs
                    self._add(kind, f"{off} turnover on downs", gap, burn, pos=dfn, down=1, dist=10, ytg=100 - ytg)
                    return 100 - ytg, dfn
            text = f"{off} {kind.lower()} for {yds} yards"
            stop_kind = None
            if r.random() < 0.012:
                text += ". Player was injured during the play"
                stop_kind = "injury"
            elif r.random() < 0.008:
                text += ". The play was challenged and reviewed"
                stop_kind = "review"
            self._add(kind, text, gap, burn, pos=off, down=down, dist=min(dist, ytg), ytg=ytg)
            if stop_kind:
                self.t += r.uniform(80, 140)
            # Timeouts: rare early, common when a trailing team is up against it late.
            late_need = hurry and self.score[off] <= self.score[dfn] and self.timeouts[off] > 0
            if late_need and not stops and r.random() < 0.6:
                self.timeouts[off] -= 1
                self._break("Timeout", f"Timeout #{3 - self.timeouts[off]} by {off} at {_clock(self.clk)}", 3, 6)
                self.t += r.uniform(30, 50)
            elif r.random() < 0.025:
                caller = off if r.random() < 0.6 else dfn
                if self.timeouts[caller]:
                    self.timeouts[caller] -= 1
                    self._break("Timeout", f"Timeout #{3 - self.timeouts[caller]} by {caller}", 3, 6)
                    self.t += r.uniform(35, 120)

    def _maybe_tv_timeout(self, chance: float) -> None:
        if self.rng.random() < chance:
            self._break("Timeout", "Timeout (TV)", 3, 6)
            self.t += self.rng.uniform(90, 140)

    def _after_score(self, team: str) -> None:
        """Extra point, commercial, kickoff: the score break."""
        self.t += self.rng.uniform(120, 170)
        self._add("Kickoff", f"{team} kicks off", 0.0, 0.0, pos=self._other(team), down=1, dist=10, ytg=75)

    # ----- ESPN's summary shape -----

    def summary(self, kick: float) -> dict:
        comp = {"id": self.gid, "date": _iso(kick),
                "status": {"type": {"state": "post", "shortDetail": "Final"}},
                "competitors": [
                    {"homeAway": "home", "score": str(self.score[self.home]),
                     "team": {"id": self.ids[self.home], "abbreviation": self.home, "displayName": self.home}},
                    {"homeAway": "away", "score": str(self.score[self.away]),
                     "team": {"id": self.ids[self.away], "abbreviation": self.away, "displayName": self.away}}]}
        return {"header": {"id": self.gid, "competitions": [comp]},
                "drives": {"previous": [{"plays": self.plays}]}}


def slate(seed: int = 1, early: int = 6, late: int = 2) -> list[Replay]:
    """A Sunday: `early` games at 1:00 ET and `late` at 4:05 ET (the late ones overlap the early finishes)."""
    rng = random.Random(seed)
    teams = TEAMS[:]
    rng.shuffle(teams)
    out = []
    for i in range(early + late):
        base = datetime.fromisoformat((EARLY if i < early else LATE).replace("Z", "+00:00")).timestamp()
        kick = base + 300 + rng.uniform(0, 240)   # kickoff a few minutes after the hour
        g = _Game(f"9{seed:02d}{i:02d}", teams[2 * i], teams[2 * i + 1], kick, rng, rng.uniform(-1.5, 1.5))
        g.play_out()
        data = g.summary(kick)
        plays = espn.flatten_plays(League.NFL, data)
        wall = [espn._ts(p["wallclock"]) for p in plays]
        r = Replay(League.NFL, g.gid, data, plays, wall)
        r.matchup = f"{g.away}@{g.home}"
        out.append(r)
    return out


def shift(r: Replay, by_s: float) -> Replay:
    """The same recorded game, moved in time (to build a slate out of games from different days)."""
    plays = []
    for p in r.plays:
        q = dict(p)
        t = espn._ts(p.get("wallclock"))
        if t is not None:
            q["wallclock"] = _iso(t + by_s)
        plays.append(q)
    data = dict(r.data)
    data["drives"] = {"previous": [{"plays": plays}]}
    comp = dict(espn._get(data, "header", "competitions", 0) or {})
    if comp.get("date"):
        comp["date"] = _iso((espn._ts(comp["date"]) or 0) + by_s)
    data["header"] = {**(data.get("header") or {}), "competitions": [comp]}
    out = Replay(r.league, r.gid, data, plays, [w + by_s for w in r.wall])
    out.matchup = r.matchup
    return out

