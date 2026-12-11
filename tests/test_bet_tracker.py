"""Where each bet stands, its chance to cash, and parlays leg by leg."""
from fastapi.testclient import TestClient

from redzone import bets as betlib
from redzone.config import Config
from redzone.engine import Engine
from redzone.models import GameState, League, Phase, Team
from redzone.store import Store
from redzone.web.server import build_app


def game(gid="g1", phase=Phase.LIVE, hs=21, as_=17, period=4, clock=120.0, spread=-3.0, ou="PHI -3 · O/U 45.5",
         wp=None, league=League.NFL):
    g = GameState(league=league, game_id=gid, home=Team("PHI", "Philadelphia Eagles", hs),
                  away=Team("WSH", "Washington Commanders", as_), phase=phase, period=period, clock_s=clock)
    g.spread, g.odds_text, g.home_win_prob = spread, ou, wp
    return g


def test_chance_follows_the_score_and_the_clock():
    early = game(hs=0, as_=0, period=1, clock=900.0)
    late = game(hs=24, as_=17, period=4, clock=60.0)
    fav = {"kind": "spread", "team": "PHI", "line": -3.0}
    assert 0.4 < betlib.chance(early, fav) < 0.6        # a pick'em against the line before anything happens
    assert betlib.chance(late, fav) > 0.95               # up 7, laying 3, one minute left
    assert betlib.chance(late, {"kind": "spread", "team": "WSH", "line": 3.0}) < 0.05
    pre = game(phase=Phase.PRE, hs=None, as_=None)
    assert 0.45 < betlib.chance(pre, {"kind": "moneyline", "team": "PHI"}) < 0.7


def test_totals_use_the_pregame_number_and_espn_win_probability_wins_for_moneylines():
    g = game(hs=14, as_=10, period=2, clock=0.0)
    over = betlib.chance(g, {"kind": "total", "side": "over", "line": 45.5})
    under = betlib.chance(g, {"kind": "total", "side": "under", "line": 45.5})
    assert abs(over + under - 1) < 1e-9 and 0.3 < over < 0.8
    g.home_win_prob = 0.81
    assert betlib.chance(g, {"kind": "moneyline", "team": "PHI"}) == 0.81
    assert betlib.chance(g, {"kind": "prop", "note": "Hurts 2+ TD"}) is None


def test_results_settle_at_the_final_and_props_take_your_word():
    g = game(phase=Phase.POST, hs=24, as_=20)
    assert betlib.result(g, {"kind": "spread", "team": "PHI", "line": -3.0}) == "won"
    assert betlib.result(g, {"kind": "spread", "team": "PHI", "line": -4.0}) == "push"
    assert betlib.result(g, {"kind": "total", "side": "over", "line": 45.5}) == "lost"
    assert betlib.result(g, {"kind": "prop"}) == "final"
    assert betlib.result(g, {"kind": "prop", "result": "won"}) == "won"
    assert betlib.american(0.6) == "-150" and betlib.american(0.25) == "+300"


def _engine(tmp_path):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    return e


def test_parlay_last_leg_sweats_more_and_a_dead_parlay_stops_sweating(tmp_path):
    e = _engine(tmp_path)
    done = game("g1", phase=Phase.POST, hs=30, as_=10)
    live = game("g2", hs=20, as_=18, period=4, clock=200.0)
    e.merger.games.update({"g1": done, "g2": live})
    a = e.store.add_bet("g1", "spread", "PHI", -3.0, "", "", slip="s1", stake=10, to_win=26)
    b = e.store.add_bet("g2", "spread", "PHI", -1.5, "", "", slip="s1", stake=10, to_win=26)
    single = betlib.sweat(live, {"kind": "spread", "team": "PHI", "line": -1.5})
    bets = {x["id"]: x for x in e.bets_view()}
    assert bets[a]["status"] == "won" and bets[b]["sweat"] > single
    slips = e.slips_view()
    assert len(slips) == 1 and slips[0]["state"] == "last leg" and slips[0]["hit"] == 1 and slips[0]["stake"] == 10
    assert 0 < slips[0]["chance"] < 1
    assert e.personal().bet_labels["g2"].startswith("last leg of your parlay")
    # The first leg misses instead: the whole parlay is dead and its live leg stops sweating.
    done.home.score = 11
    bets = {x["id"]: x for x in e.bets_view()}
    assert bets[a]["status"] == "lost" and bets[b]["sweat"] == 0
    assert e.slips_view()[0]["state"] == "lost" and e.slips_view()[0]["chance"] == 0


def test_slip_endpoint_saves_a_parlay_and_props_can_be_marked(tmp_path):
    e = _engine(tmp_path)
    e.merger.games.update({"g1": game("g1"), "g2": game("g2", league=League.NFL)})
    c = TestClient(build_app(e))
    slip = {"parlay": True, "stake": 5, "to_win": 29.8, "odds": 496,
            "legs": [{"kind": "spread", "game_id": "g1", "team": "PHI", "line": -3.5, "odds": -110},
                     {"kind": "prop", "game_id": "g2", "line": 49.5, "side": "over", "note": "Hurts 50+ rush yds"}]}
    assert c.post("/api/bets/slip", json={"slip": slip, "pick": [0, 1]}).json()["ok"]
    rows = e.store.bets()
    assert len({r["slip"] for r in rows}) == 1 and rows[0]["slip"] and rows[0]["slip_odds"] == 496
    assert {r["odds"] for r in rows} == {-110, None}
    prop = next(r for r in rows if r["kind"] == "prop")
    assert c.post(f"/api/bets/{prop['id']}/result", json={"result": "won"}).json()["ok"]
    assert next(b for b in e.bets_view() if b["id"] == prop["id"])["status"] == "won"
    snap = e.snapshot()
    assert snap["slips"] and snap["slips"][0]["n"] == 2
    assert c.delete(f"/api/slips/{rows[0]['slip']}").json()["ok"] and e.store.bets() == []


def test_old_databases_get_the_new_columns(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE bets (id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, game TEXT, kind TEXT, "
                "team TEXT, line REAL, side TEXT, note TEXT, active INTEGER DEFAULT 1)")
    con.execute("INSERT INTO bets (created, game, kind, team, line, side, note) VALUES (1, 'g', 'spread', 'PHI', -3, '', '')")
    con.commit()
    con.close()
    s = Store(db)
    assert s.bets()[0]["slip"] is None and s.bets()[0]["kind"] == "spread"
