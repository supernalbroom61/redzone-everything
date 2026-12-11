"""Bet slips read from screenshot text (iPhone Live Text) or a casino ticket."""
from redzone.betslip import leg_note, parse_slip, _lines_from_boxes
from redzone.models import GameState, League, Phase, Team


def games():
    return [
        GameState(league=League.NFL, game_id="nfl1", home=Team("PHI", "Philadelphia Eagles"),
                  away=Team("WSH", "Washington Commanders"), phase=Phase.LIVE),
        GameState(league=League.NFL, game_id="nfl2", home=Team("NE", "New England Patriots"),
                  away=Team("NYJ", "New York Jets"), phase=Phase.PRE),
        GameState(league=League.NBA, game_id="nba1", home=Team("BOS", "Boston Celtics"),
                  away=Team("LAL", "Los Angeles Lakers"), phase=Phase.LIVE),
    ]


def one(text):
    s = parse_slip(text, games())
    assert len(s["legs"]) == 1, s
    return s, s["legs"][0]


def test_draftkings_spread_with_the_number_under_the_team():
    s, leg = one("""Philadelphia Eagles
-3.5 -110
Spread
WAS Commanders @ PHI Eagles
Wager: $10.00 To Pay: $19.09""")
    assert (leg["kind"], leg["game_id"], leg["team"], leg["line"], leg["odds"]) == ("spread", "nfl1", "PHI", -3.5, -110)
    assert s["stake"] == 10 and s["payout"] == 19.09 and s["to_win"] == 9.09


def test_fanduel_moneyline_and_total():
    s, leg = one("""Commanders +150
MONEYLINE
Washington Commanders @ Philadelphia Eagles
Wager $20.00 To Win $30.00""")
    assert (leg["kind"], leg["team"], leg["odds"]) == ("moneyline", "WSH", 150) and s["to_win"] == 30
    _, leg = one("""Over 46.5 -110
TOTAL POINTS
Washington Commanders @ Philadelphia Eagles""")
    assert (leg["kind"], leg["game_id"], leg["side"], leg["line"]) == ("total", "nfl1", "over", 46.5)


def test_casino_ticket_in_capitals_with_half_point_symbol():
    s, leg = one("""WESTGATE SUPERBOOK
STRAIGHT BET
NBA 523 BOS CELTICS -4½ -110
RISK 110.00 TO WIN 100.00""")
    assert (leg["kind"], leg["game_id"], leg["team"], leg["line"]) == ("spread", "nba1", "BOS", -4.5)
    assert s["stake"] == 110 and s["to_win"] == 100


def test_parlay_gives_one_leg_per_pick():
    s = parse_slip("""3 Leg Parlay +596
Eagles -3.5
Lakers ML
Under 221.5
Lakers @ Celtics
Wager $5.00 To Win $29.80""", games())
    kinds = [(l["kind"], l["team"], l["game_id"]) for l in s["legs"]]
    assert kinds == [("spread", "PHI", "nfl1"), ("moneyline", "LAL", "nba1"), ("total", "", "nba1")]
    assert s["parlay"] and s["legs_said"] == 3 and s["stake"] == 5
    assert "3-leg parlay" in leg_note(s["legs"][0], s) and "$5 to win $29.8" in leg_note(s["legs"][0], s)


def test_player_prop_is_a_prop_with_the_game():
    _, leg = one("""Jalen Hurts Over 1.5 Passing TDs -140
WAS Commanders @ PHI Eagles""")
    assert leg["kind"] == "prop" and leg["game_id"] == "nfl1" and "Hurts" in leg["note"]
    _, leg = one("""A.J. Brown Anytime Touchdown Scorer +120
Commanders @ Eagles""")
    assert leg["kind"] == "prop" and leg["game_id"] == "nfl1"


def test_abbreviations_dont_match_inside_words_and_unknown_teams_are_skipped():
    s = parse_slip("One more thing\nnever mind\nDallas Cowboys -7", games())
    assert s["legs"] == []


def test_ocr_boxes_become_rows():
    boxes = [[[100, 10], [160, 10], [160, 30], [100, 30]], [[0, 12], [80, 12], [80, 28], [0, 28]],
             [[0, 50], [50, 50], [50, 70], [0, 70]]]
    assert _lines_from_boxes(boxes, ["-3.5", "Eagles", "Spread"]) == "Eagles -3.5\nSpread"


def test_scan_endpoint_reads_text_and_adds_the_picked_legs(tmp_path):
    from fastapi.testclient import TestClient
    from redzone.config import Config
    from redzone.engine import Engine
    from redzone.store import Store
    from redzone.web.server import build_app
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    for g in games():
        e.merger.games[g.game_id] = g
    c = TestClient(build_app(e))
    r = c.post("/api/bets/scan", json={"text": "Eagles -3.5 -110\nWager $10 To Win $9.09"}).json()
    assert r["ok"] and r["slip"]["legs"][0]["team"] == "PHI"
    r = c.post("/api/bets/slip", json={"slip": r["slip"], "pick": [0]}).json()
    assert r["ok"] and len(e.store.bets()) == 1
    b = e.store.bets()[0]
    assert b["kind"] == "spread" and b["line"] == -3.5 and "-110" in b["note"] and "$10" in b["note"]
    assert c.post("/api/bets/scan", json={"text": "hello"}).json()["ok"] is False


def test_same_game_parlay_with_a_ladder_prop():
    s = parse_slip("""SGP +450
Philadelphia Eagles -3.5
Jalen Hurts 50+ Rushing Yards
Under 46.5
WAS Commanders @ PHI Eagles
Wager $10.00""", games())
    got = [(l["kind"], l.get("line"), l["game_id"]) for l in s["legs"]]
    assert got == [("spread", -3.5, "nfl1"), ("prop", 49.5, "nfl1"), ("total", 46.5, "nfl1")]
