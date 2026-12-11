"""Smart highlights: each play's win chance, its importance, and what Pulse does with it."""
import json
from pathlib import Path

from redzone.models import League
from redzone.sources import espn

FIX = Path(__file__).parent / "fixtures"


def test_espn_sets_win_chance_per_play():
    d = json.loads((FIX / "espn_nfl_summary_401772894.json").read_text())
    plays = espn.flatten_plays(League.NFL, d)
    i = 40
    ids = [str(p.get("id")) for p in plays[i - 1:i + 1]]
    d["winprobability"] = [{"playId": ids[0], "homeWinPercentage": 0.40}, {"playId": ids[1], "homeWinPercentage": 0.71}]
    g = espn.parse_summary(League.NFL, d, upto=i)
    assert [p.wp for p in g.recent_plays[-2:]] == [0.40, 0.71]
    assert g.last_play.wp == 0.71


# ---------- the importance judge ----------
from redzone.models import GameState, Phase, Play, Team  # noqa: E402
from redzone.scoring.importance import judge, is_late  # noqa: E402


def _g(league, period, clock, home, away, minute=None, wp=None):
    g = GameState(league, "g1", Team("HOM", score=home), Team("AWY", score=away), phase=Phase.LIVE,
                  period=period, clock_s=clock, home_win_prob=wp)
    g.situation.minute = minute
    return g


def test_go_ahead_late_beats_early_field_goal():
    late = _g(League.NFL, 4, 40, 24, 20, wp=0.78)
    v, why = judge(late, Play("p1", "J. Daniels pass to T. McLaurin for 12 yds, TOUCHDOWN", "td", True, wp=0.78, yards=12),
                   prev_diff=-3, prev_wp=0.30)
    assert v >= 90 and "go-ahead" in why
    early = _g(League.NFL, 1, 600, 3, 0, wp=0.55)
    v2, _ = judge(early, Play("p2", "B. Aubrey 38 yard field goal is GOOD", "fg", True, wp=0.55), prev_diff=0, prev_wp=0.52)
    assert v2 <= 30


def test_basket_only_matters_late():
    mid = _g(League.NBA, 2, 300, 50, 48)
    v, _ = judge(mid, Play("b1", "Curry makes 2-foot layup", "made_shot", True), prev_diff=0, prev_wp=None)
    assert v < 50
    late = _g(League.NBA, 4, 20, 101, 100)
    v2, why = judge(late, Play("b2", "Curry makes 26-foot three point jumper", "three", True), prev_diff=-2, prev_wp=None)
    assert v2 >= 50 and why


def test_no_win_chance_still_judged():
    hockey = _g(League.NHL, 3, 120, 2, 2)
    v, _ = judge(hockey, Play("h1", "Ovechkin goal (14) wrist shot", "goal", True), prev_diff=-1, prev_wp=None)
    assert v >= 70
    soccer = _g(League.SOCCER, 2, None, 2, 1, minute=85)
    v2, why = judge(soccer, Play("s1", "Goal! Salah right footed shot", "goal", True), prev_diff=0, prev_wp=None)
    assert v2 >= 70 and why
    assert is_late(soccer) and not is_late(_g(League.SOCCER, 1, None, 0, 0, minute=30))


def test_garbage_spectacle():
    blowout = _g(League.NFL, 4, 400, 44, 14, wp=0.999)
    v, why = judge(blowout, Play("p3", "S. Barkley 60 yd run, TOUCHDOWN", "td", True, wp=0.999, yards=60),
                   prev_diff=24, prev_wp=0.998)
    assert 50 <= v <= 80 and "60" in why
    late = _g(League.NFL, 4, 40, 24, 20, wp=0.78)
    v2, _ = judge(late, Play("p1", "pass for 12 yds, TOUCHDOWN", "td", True, wp=0.78, yards=12), prev_diff=-3, prev_wp=0.30)
    assert v < v2


def test_empty_net_and_pat_are_small():
    en = _g(League.NHL, 3, 50, 4, 2)
    v, _ = judge(en, Play("h2", "Kucherov goal (30) empty net", "goal", True), prev_diff=1, prev_wp=None)
    assert v < 50
    pat = _g(League.NFL, 2, 300, 7, 0)
    v2, _ = judge(pat, Play("p4", "H. Butker extra point is GOOD", "extra_point_good", True), prev_diff=6, prev_wp=None)
    assert v2 < 50


# ---------- the timeline and the replay queue use it ----------
from redzone.decider.screen import DelayBook, Event, Timeline  # noqa: E402
from redzone.decider.decider import Decider  # noqa: E402
from tests.conftest import FakeClock  # noqa: E402
from tests.test_decider import calibrate, cands, start_on  # noqa: E402


def test_timeline_marks_only_important_plays_big():
    clock = FakeClock()
    tl = Timeline(League.NBA, clock=clock, big_at=50.0)
    g = _g(League.NBA, 2, 300, 50, 48)
    g.recent_plays = [Play("b0", "Jump ball", "jumpball", False, wallclock=clock.t)]
    tl.observe(g)
    clock.t += 20
    g.home.score = 52
    g.recent_plays = [Play("b1", "Curry makes layup", "made_shot", True, wallclock=clock.t)]
    tl.observe(g)
    assert not tl.events[-1].wanted
    clock.t += 20
    g.period, g.clock_s, g.home.score, g.away.score = 4, 15.0, 101, 100
    tl.observe(g)   # score moves 52-48 -> 101-100 between polls (prev diff +4): not a go-ahead
    g.home.score, g.away.score = 100, 102
    tl.observe(g)
    clock.t += 5
    g.home.score = 103
    g.recent_plays = [Play("b2", "Curry makes 26-foot three point jumper", "three", True, wallclock=clock.t)]
    tl.observe(g)
    e = tl.events[-1]
    assert e.wanted and e.importance >= 50 and "go-ahead" in e.why


def test_missed_value_ranks_clutch_first(cfg):
    clock = FakeClock()
    d = Decider(cfg, DelayBook({"youtubetv": 40.0}, sigma_default=15.0, clock=clock), clock=clock)
    for x in "ab":
        calibrate(d, f"youtubetv:{x}")
    start_on(d, clock, "a", {"b": 30})
    tl = d.timeline("b", League.NFL)
    tl.events.append(Event(clock.t, "play", "garbage TD", True, "p1", "td", importance=52, why="TD"))
    tl.events.append(Event(clock.t + 1, "play", "go-ahead TD", True, "p2", "td", importance=95, why="go-ahead TD, 0:40 left"))
    first = None
    for _ in range(8):
        clock.t += 10
        r = d.decide(cands(a=60, b=30))
        first = first or r.replay
    # The clutch TD is worth more, so it is replayed first; the garbage TD waits in the queue.
    assert first and first.pid == "p2" and first.why == "go-ahead TD, 0:40 left"
    assert [m.pid for m in d.queue] == ["p1"] and d.queue[0].value < first.value


def test_close_late_flags_games_worth_watching():
    from redzone.scoring.importance import close_late
    assert close_late(_g(League.NFL, 2, 300, 14, 10)) == ""          # close, but not late
    assert close_late(_g(League.NFL, 4, 280, 30, 10)) == ""          # late, but a blowout
    assert close_late(_g(League.NFL, 4, 280, 24, 20)) == "close"     # last 5 min, one score
    assert close_late(_g(League.NFL, 4, 90, 24, 20)) == "wire"       # last 2 min, one score
    assert close_late(_g(League.NBA, 4, 150, 101, 99)) == "wire"
    assert close_late(_g(League.NHL, 3, 240, 2, 2)) == "close"
    assert close_late(_g(League.MLB, 8, None, 3, 2)) == "wire"
    g = _g(League.NFL, 4, 90, 24, 20)
    g.phase = Phase.POST
    assert close_late(g) == ""
