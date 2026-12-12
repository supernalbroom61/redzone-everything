"""Sunday simulator: play a slate through the director and grade its choices.

    python -m redzone.lab.sim                       # 5 made-up Sundays, Fire TV and Samsung
    python -m redzone.lab.sim --seed 3 --timeline   # one Sunday, every cut it made
    python -m redzone.lab.sim --set decider.min_dwell_s=60
    python -m redzone.lab.sim --games path/to/summaries   # recorded ESPN summaries instead

Deterministic: the same seed and settings always give the same Sunday and the same cuts.

What it measures (per hour of the slate, summed over every Sunday):
  switches/h        how busy it felt (RedZone itself runs ~15-25 cuts an hour)
  scores live       touchdowns and field goals on screen as they happened
  scores seen       ...live or in a catch-up replay
  on RedZone        scores that aired while we sat on the RedZone channel (it probably showed them)
  mid-play cuts     cut away while a play was on screen                    -> must be 0
  cuts for a score  ...on purpose: a routine snap here, a touchdown about to air elsewhere
  dead air          time a commercial / timeout / review was on screen
  black             time the screen was black mid-switch (slow TVs pay a lot here)
  left red zone     cuts away from a red-zone drive while play was live (not for a score elsewhere)
  ping-pong         A -> B -> A within 90 s (not counting replays, or a whip to a score / crunch and back)
  red-zone snaps    snaps from inside the 20, any game, that were on screen live
  urgent scores     scores that aired within a minute of an urgent cut to their game (catch it live, cut in for
                    a score, must-see, crunch time, a big snap coming up), and how many of those were on screen;
                    urgent lead: on average, how many seconds before the snap the new game was up
  called off        switches dropped because no safe moment came in time (the game was kept)

The TV model (--tv): how each decision reaches the screen. "pulse" (default) is what Pulse does: urgent cuts go
straight out under the cover, other cuts sit through the heads-up countdown, which starts only once it can end
on a safe moment; no safe moment in time = the switch is called off. "legacy" is how it worked before: every cut
sat through the countdown, then waited up to 25 s for a safe moment and cut anyway. "none" sends every cut out
the moment it's decided (an optimistic model that ignores the heads-up).

    python -m redzone.lab.sim --compare             # legacy vs pulse, side by side
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from redzone.config import DEFAULTS, Config, _deep_merge
from redzone.decider.decider import REDZONE
from redzone.lab import backtest, synth
from redzone.lab.backtest import Replay, fmt_time
from redzone.models import REAL_BREAKS, League
from redzone.scoring.engine import Personal
from redzone.sources import espn

TVS = {"firestick": 3.0, "samsung": 17.0}   # seconds a switch leaves the screen black
TV_MODELS = ("pulse", "legacy", "none")
URGENT = {"cut", "urgent"}
FEED_LAG = 8.0
RECALIBRATE_S = 1800.0   # you tap "I just saw it" about every half hour
DISCRETIONARY = {"better", "return", "start", "ended", "must_see"}


class _Settings(Config):
    """The default settings plus a few overrides, never written anywhere."""

    def __init__(self, overrides: dict | None = None):
        self.defaults = yaml.safe_load(DEFAULTS.read_text())
        nested: dict = {}
        for k, v in (overrides or {}).items():
            *path, last = k.split(".")
            node = nested
            for part in path:
                node = node.setdefault(part, {})
            node[last] = v
        self.overrides = nested
        self.data = _deep_merge(self.defaults, nested)


@dataclass
class Grade:
    hours: float = 0.0
    switches: int = 0
    scores: int = 0
    scores_live: int = 0
    scores_seen: int = 0
    scores_on_redzone: int = 0
    scores_shown: int = 0
    big: int = 0
    big_seen: int = 0
    mine: int = 0
    mine_seen: int = 0
    crunch: int = 0
    crunch_live: int = 0
    cuts: int = 0
    score_cuts: int = 0
    dead_s: float = 0.0
    black_s: float = 0.0
    watched_s: float = 0.0
    left_redzone: int = 0
    ping_pong: int = 0
    replays: int = 0
    rz_snaps: int = 0
    rz_snaps_live: int = 0
    urgent_scores: int = 0
    urgent_scores_live: int = 0
    urgent_lead_s: float = 0.0      # summed: how long before the snap aired the new game was up (urgent cuts)
    score_cut_scores: int = 0
    score_cut_scores_live: int = 0
    called_off: int = 0
    dead_causes: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add(self, o: "Grade") -> None:
        for k, v in vars(o).items():
            if isinstance(v, (int, float)):
                setattr(self, k, getattr(self, k) + v)
        for k, v in o.dead_causes.items():
            self.dead_causes[k] = self.dead_causes.get(k, 0.0) + v

    def row(self) -> dict:
        h = max(0.1, self.hours)
        pct = lambda a, b: round(100 * a / max(1, b), 1)  # noqa: E731
        return {"switches_per_hour": round(self.switches / h, 1),
                "scores_live_pct": pct(self.scores_live, self.scores),
                "scores_seen_pct": pct(self.scores_seen, self.scores),
                "scores_on_redzone_pct": pct(self.scores_on_redzone, self.scores),
                "scores_shown_pct": pct(self.scores_shown, self.scores),
                "red_zone_snaps_live_pct": pct(self.rz_snaps_live, self.rz_snaps),
                "big_plays_seen_pct": pct(self.big_seen, self.big),
                "your_team_seen": f"{self.mine_seen}/{self.mine}",
                "crunch_live_pct": pct(self.crunch_live, self.crunch),
                "mid_play_cuts": self.cuts,
                "cuts_for_a_score": self.score_cuts,
                "dead_air_pct": pct(self.dead_s, self.watched_s),
                "black_pct": pct(self.black_s, self.watched_s),
                "left_red_zone_per_hour": round(self.left_redzone / h, 2),
                "ping_pong": self.ping_pong,
                "replays_per_hour": round(self.replays / h, 1),
                "urgent_scores_live": f"{self.urgent_scores_live}/{self.urgent_scores}",
                "urgent_scores_live_pct": pct(self.urgent_scores_live, self.urgent_scores),
                "urgent_lead_s": round(self.urgent_lead_s / max(1, self.urgent_scores), 1),
                "score_cut_scores_live": f"{self.score_cut_scores_live}/{self.score_cut_scores}",
                "called_off": self.called_off,
                "dead_air_min_by_cause": {k: round(v / 60, 1) for k, v in sorted(self.dead_causes.items())}}


def stakes(replays: list[Replay]) -> tuple[set[str], Personal]:
    """A typical viewer: one team of yours, a bet on another game, fantasy players in a third."""
    mine = {replays[0].matchup.split("@")[1]}
    me = Personal(my_teams={lg: set(mine) for lg in League})
    if len(replays) > 2:
        me.bet_sweat[replays[2].gid] = 0.8
        me.bet_labels[replays[2].gid] = "your bet"
    if len(replays) > 4:
        me.fantasy[replays[4].gid] = (12.0, "your fantasy RB")
    return mine, me


def _watching(rep) -> list[tuple[float, str]]:
    return [(s.t, f"replay:{s.to}" if s.kind == "replay" else s.to) for s in rep.switches]


def grade(replays: list[Replay], cfg: Config, tv_s: float, timeline: bool = False, tv_model: str = "pulse") -> Grade:
    mine, me = stakes(replays)
    rep = backtest.run(replays, cfg, mine, me=me, tv_tune_s=tv_s, feed_lag=FEED_LAG, recalibrate_s=RECALIBRATE_S,
                       tv_model=tv_model)
    lag = rep.lag_total
    watching = _watching(rep)
    g = Grade(hours=rep.hours, switches=len(rep.switches), cuts=len(rep.mid_play_cuts),
              dead_s=rep.dead_air_s, watched_s=rep.watched_s, big=rep.big_plays, big_seen=rep.big_plays_caught,
              mine=rep.my_big_plays, mine_seen=rep.my_big_plays_live, crunch=rep.crunch,
              crunch_live=rep.crunch_live, replays=sum(1 for s in rep.switches if s.kind == "replay"))
    g.black_s = tv_s * len(rep.switches)
    g.score_cuts = len(rep.score_cuts)
    g.called_off = rep.called_off
    events = []
    for r in replays:
        for w, p in zip(r.wall, r.plays):
            if not p.get("scoringPlay"):
                continue
            g.scores += 1
            air = w + lag - 7.0
            on = backtest._on_screen_game(watching, air, tv_s)
            live = on == r.gid
            seen = live or (r.gid, round(w)) in rep.replayed
            g.scores_live += live
            g.scores_seen += seen
            g.scores_on_redzone += on == REDZONE
            g.scores_shown += seen or on == REDZONE
            tag = "LIVE" if live else "replay" if seen else "RedZone" if on == REDZONE else "MISSED"
            events.append((w + lag, f"   {tag:7} {r.matchup}: {(p.get('text') or '')[:60]}"))
    # Urgent cuts: did the score they were for make it to the screen live? Each score counts once.
    counted: set[tuple[str, int]] = set()
    for s in rep.switches:
        if s.urgency not in URGENT or s.to not in {r.gid for r in replays}:
            continue
        r = next(x for x in replays if x.gid == s.to)
        for w, p in zip(r.wall, r.plays):
            air = w + lag - 7.0
            if p.get("scoringPlay") and s.decided <= air <= s.decided + 60 and (r.gid, round(w)) not in counted:
                counted.add((r.gid, round(w)))
                live = backtest._on_screen_game(watching, air, tv_s) == r.gid
                g.urgent_scores += 1
                g.urgent_scores_live += live
                g.urgent_lead_s += air - (s.t + tv_s)
                if s.kind == "score_cut":
                    g.score_cut_scores += 1
                    g.score_cut_scores_live += live
    by_id = {r.gid: r for r in replays}
    hops: list[tuple[float, str, str]] = []
    after_replay = False
    for s in rep.switches:
        r = by_id.get(s.frm or "")
        if r and s.kind not in ("replay", "chase", "crunch") and s.frm != s.to and not after_replay:
            i = backtest._bisect(r.wall, s.t - FEED_LAG)
            st = r.state_at(i) if i >= 0 else None
            ytg = st.situation.yards_to_goal if st else None
            if st and ytg is not None and ytg <= 20 and st.stoppage not in REAL_BREAKS and st.situation.down:
                g.left_redzone += 1
        if s.kind != "replay" and not after_replay:
            hops.append((s.t, s.to, s.kind))
        after_replay = s.kind == "replay"
    for i in range(2, len(hops)):
        # Whipping over for a score (or crunch time) and straight back is the job, not a flip-flop.
        if hops[i][1] == hops[i - 2][1] != hops[i - 1][1] and hops[i][0] - hops[i - 2][0] < 90 \
                and hops[i - 1][2] not in ("chase", "score_cut", "crunch"):
            g.ping_pong += 1
    for r in replays:
        prev = None
        for w, p in zip(r.wall, r.plays):
            end = prev.get("end") if prev else None
            prev = p
            if not end or not end.get("down") or not 0 < (end.get("yardsToEndzone") or 99) <= 20:
                continue
            if espn.stoppage_for(League.NFL, p) in REAL_BREAKS and not p.get("scoringPlay"):
                continue   # a timeout entry, not a snap
            g.rz_snaps += 1
            g.rz_snaps_live += backtest._on_screen_game(watching, w + lag - 7.0, tv_s) == r.gid
    g.dead_causes = dict(rep.dead_causes)
    if timeline:
        names = {r.gid: r.matchup for r in replays}
        for s in rep.switches:
            events.append((s.t, f"{s.kind:>11} -> {names.get(s.to, s.to):9} {s.reason[:90]}"))
        for t, why in rep.mid_play_cuts:
            events.append((t, f"   !! MID-PLAY CUT {why}"))
        g.notes = [f"{fmt_time(t)}  {txt}" for t, txt in sorted(events, key=lambda e: e[0])]
    return g


def load_games(folder: Path) -> list[Replay]:
    """Recorded ESPN NFL summaries, moved so they all kick off together (a slate from any games)."""
    reps = [r for r in (Replay.load(League.NFL, p) for p in sorted(folder.glob("*summary*.json"))) if r]
    if not reps:
        return []
    t0 = min(r.wall[0] for r in reps)
    return [synth.shift(r, t0 - r.wall[0] + 60 * i) for i, r in enumerate(reps)]


def simulate(seeds, tvs, overrides: dict | None = None, games: Path | None = None,
             timeline: bool = False, tv_model: str = "pulse") -> dict[str, Grade]:
    cfg = _Settings(overrides)
    out = {}
    for tv in tvs:
        total = Grade()
        for seed in seeds:
            reps = load_games(games) if games else synth.slate(seed)
            g = grade(reps, cfg, TVS[tv], timeline, tv_model)
            total.add(g)
            if timeline:
                print(f"\n=== {tv}, Sunday #{seed} ===")
                print("\n".join(g.notes))
                print(json.dumps(g.row()))
        out[tv] = total
    return out


def _value(v: str):
    try:
        return yaml.safe_load(v)
    except yaml.YAMLError:
        return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, help="one Sunday (default: Sundays 1-5)")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--tv", choices=[*TVS, "both"], default="both")
    ap.add_argument("--timeline", action="store_true")
    ap.add_argument("--games", type=Path, help="folder of recorded ESPN NFL summary JSON files")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--model", choices=TV_MODELS, default="pulse", help="how decisions reach the TV (see above)")
    ap.add_argument("--compare", action="store_true", help="legacy vs pulse TV model, side by side")
    a = ap.parse_args(argv)
    seeds = [a.seed] if a.seed is not None else list(range(1, a.seeds + 1))
    tvs = list(TVS) if a.tv == "both" else [a.tv]
    over = {k: _value(v) for k, v in (x.split("=", 1) for x in a.set)}
    for model in (("legacy", "pulse") if a.compare else (a.model,)):
        res = simulate(seeds, tvs, over, a.games, a.timeline, model)
        for tv, g in res.items():
            print(f"{tv:9} {model:6}", json.dumps(g.row()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
