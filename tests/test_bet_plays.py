"""Which plays in a game you bet on are worth switching the TV for (bets.follow: helps | big | off)."""
from redzone import bets as betlib
from redzone.models import GameState, League, Phase, Play, Team


def game(plays, hs=21, as_=17, poss=None, league=League.NFL):
    g = GameState(league=league, game_id="g1", home=Team("PHI", "Philadelphia Eagles", hs),
                  away=Team("WSH", "Washington Commanders", as_), phase=Phase.LIVE, period=4, clock_s=300.0)
    g.recent_plays = plays
    g.situation.possession = poss
    return g


TD = Play("p1", "Jalen Hurts 12 yd pass to A.J. Brown for a touchdown", kind="td", scoring=True)
PICK = Play("p2", "Daniels pass intercepted by Slay", kind="turnover")
RUN = Play("p3", "Saquon Barkley 4 yd run", yards=4)
BOMB = Play("p4", "Daniels pass deep to McLaurin for 41 yards", yards=41)


def test_helps_labels_only_plays_that_help_your_side():
    g = game([TD, PICK, RUN, BOMB], hs=28, as_=17, poss="PHI")   # PHI just scored and picked one off
    phi = {"kind": "spread", "team": "PHI", "line": -3.0}
    got = betlib.bet_play_labels(g, [phi], "helps", last_score=(17, 21))
    assert set(got) == {"p1", "p2"}
    assert all(v.startswith("your bet:") for v in got.values())
    wsh = {"kind": "spread", "team": "WSH", "line": 3.0}
    assert betlib.bet_play_labels(g, [wsh], "helps", last_score=(17, 21)) == {}


def test_helps_for_totals_and_props():
    g = game([TD, PICK, RUN], hs=28, as_=17, poss="PHI")
    assert set(betlib.bet_play_labels(g, [{"kind": "total", "side": "over", "line": 44.5}], "helps", (17, 21))) == {"p1"}
    assert set(betlib.bet_play_labels(g, [{"kind": "total", "side": "under", "line": 44.5}], "helps", (17, 21))) == {"p2"}
    prop = {"kind": "prop", "note": "A.J. Brown Anytime Touchdown Scorer"}
    assert set(betlib.bet_play_labels(g, [prop], "helps", (17, 21))) == {"p1"}


def test_big_labels_every_big_play_and_off_labels_none():
    g = game([TD, PICK, RUN, BOMB], hs=28, as_=17, poss="PHI")
    bet = {"kind": "spread", "team": "WSH", "line": 3.0}
    assert set(betlib.bet_play_labels(g, [bet], "big", (17, 21))) == {"p1", "p2", "p4"}
    assert betlib.bet_play_labels(g, [bet], "off", (17, 21)) == {}
    assert betlib.bet_play_labels(g, [], "big", (17, 21)) == {}


def test_basketball_only_counts_when_the_bet_is_close_and_late():
    g = game([Play("b1", "Brunson makes 26-foot three point jumper", kind="three", scoring=True)],
             hs=101, as_=98, league=League.NBA)
    bet = {"kind": "moneyline", "team": "PHI"}
    assert betlib.bet_play_labels(g, [bet], "helps", (98, 98), hot=False) == {}
    assert set(betlib.bet_play_labels(g, [bet], "helps", (98, 98), hot=True)) == {"b1"}


def test_engine_marks_your_bet_plays_and_the_setting_switches_it(tmp_path):
    import time
    from redzone.config import Config
    from redzone.engine import Engine
    from redzone.store import Store
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.store.add_bet("g1", "spread", "PHI", -3.0, "", "")
    now = time.time()
    first = game([Play("p0", "kickoff", wallclock=now - 5)], hs=21, as_=17, poss="WSH")
    first.updated_at = now
    e.merger.update("espn_scoreboard", first)
    e.observe()
    td = Play("p1", "Hurts 12 yd pass to Brown for a touchdown", kind="td", scoring=True, wallclock=now)
    later = game([Play("p0", "kickoff", wallclock=now - 5), td], hs=28, as_=17, poss="WSH")
    later.updated_at = now + 1
    e.merger.update("espn_scoreboard", later)
    e.observe()
    ev = [x for x in e.decider.timelines["g1"].events if x.pid == "p1"]
    assert ev and ev[0].follow == "your bet: PHI TD"
    e.cfg.update({"bets": {"follow": "off"}})
    assert e._bet_labels(later) == {}
