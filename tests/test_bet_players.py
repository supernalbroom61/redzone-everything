"""The big players for your bets (scoring/players.py): prop legs, live stats, and when the player is in the moment."""
import json
from pathlib import Path

from redzone.config import Config
from redzone.engine import Engine
from redzone.models import GameState, League, Phase, Play, Situation, Team
from redzone.scoring import players
from redzone.store import Store

FIX = Path(__file__).parent / "fixtures"


def game(league, period, clock, home, away, h="KC", a="BUF", gid="g1", **sit):
    return GameState(league, gid, Team(h, score=home), Team(a, score=away), phase=Phase.LIVE, period=period,
                     clock_s=clock, situation=Situation(**sit))


def test_prop_legs_parse_into_player_and_stat():
    cases = {
        "Travis Kelce Anytime Touchdown Scorer": ("Travis Kelce", "anytime_td", 0.5, "over", "Kelce TD"),
        "LeBron James Over 27.5 Points": ("LeBron James", "points", 27.5, "over", "James 27.5 pts"),
        "Jalen Hurts Under 1.5 Passing TDs": ("Jalen Hurts", "pass_tds", 1.5, "under", "Hurts U 1.5 pass TDs"),
        "A.J. Brown 50+ Receiving Yards": ("A.J. Brown", "rec_yds", 49.5, "over", "Brown 49.5 rec yds"),
        "Auston Matthews Anytime Goal Scorer": ("Auston Matthews", "anytime_goal", 0.5, "over", "Matthews goal"),
        "Nikola Jokic Over 45.5 Pts + Reb + Ast": ("Nikola Jokic", "pra", 45.5, "over", "Jokic 45.5 PRA"),
        "Gerrit Cole Over 7.5 Strikeouts": ("Gerrit Cole", "strikeouts", 7.5, "over", "Cole 7.5 Ks"),
        "Aaron Judge Over 1.5 Total Bases": ("Aaron Judge", "total_bases", 1.5, "over", "Judge 1.5 total bases"),
    }
    for note, want in cases.items():
        leg = players.parse_leg(note)
        assert (leg.player, leg.market, leg.line, leg.side, leg.name) == want, note
    assert players.parse_leg("Kansas City Chiefs -3.5") is None
    assert players.parse_leg("Over 45.5") is None


def test_box_score_gives_the_live_stat():
    stats = players.player_stats(json.loads((FIX / "espn_nfl_summary_401772894.json").read_text()))
    row = players.find(stats, "Matthew Stafford")
    assert row["team"] and row["passingYards"] == 243 and row["passingTouchdowns"] == 2
    assert players.find(stats, "M. Stafford") is row          # a unique last name is enough
    leg = players.parse_leg("Matthew Stafford Over 250.5 Passing Yards")
    assert players.current(leg, row) == 243 and players.need(leg, 243) == 8 and players.status(leg, 243) == "live"
    over = players.parse_leg("Matthew Stafford Over 1.5 Passing TDs")
    assert players.status(over, players.current(over, row)) == "hit"
    hoops = players.player_stats(json.loads((FIX / "espn_nba_summary_401909906.json").read_text()))
    rj = players.find(hoops, "RJ Barrett")
    assert rj["points"] == 22 and rj["threePointFieldGoalsMade-threePointFieldGoalsAttempted"] == 4


# ---------- football ----------

def test_td_leg_at_the_goal_line_is_the_biggest_boost():
    leg = players.parse_leg("Travis Kelce Anytime Touchdown Scorer")
    row = {"team": "KC", "receptions": 4, "receivingTouchdowns": 0}
    gl = game(League.NFL, 3, 400, 17, 14, possession="KC", down=1, distance=3, yards_to_goal=3, goal_to_go=True)
    pts, label = players.stake(leg, gl, row)
    assert pts >= 18 and label == "Your Kelce TD leg · goal-to-go"
    rz = game(League.NFL, 3, 400, 17, 14, possession="KC", down=2, distance=6, yards_to_goal=16)
    assert players.stake(leg, rz, row)[1] == "Your Kelce TD leg · red zone"
    assert players.stake(leg, rz, row)[0] < pts
    mid = game(League.NFL, 3, 400, 17, 14, possession="KC", down=1, distance=10, yards_to_goal=60)
    assert players.stake(leg, mid, row)[0] <= 5
    defense = game(League.NFL, 3, 400, 17, 14, possession="BUF", down=1, distance=10, yards_to_goal=30)
    assert players.stake(leg, defense, row) is None
    cashed = {"team": "KC", "receivingTouchdowns": 1}
    assert players.stake(leg, gl, cashed) is None            # already scored: the leg's in
    # he was just targeted at the goal line: a little more, and his team is known from the play
    gl.last_play = Play("p", "P.Mahomes pass short left intended for T.Kelce INCOMPLETE.", "pass_incompletion")
    gl.recent_plays = [gl.last_play]
    assert players.stake(leg, gl, None)[0] > 18


def test_yards_leg_near_its_line_late():
    leg = players.parse_leg("Jayden Daniels Over 245.5 Passing Yards")
    row = {"team": "WSH", "passingYards": 238}
    late = game(League.NFL, 4, 150, 20, 24, h="WSH", a="PHI", possession="WSH", down=1, distance=10, yards_to_goal=60)
    pts, label = players.stake(leg, late, row)
    assert pts >= 10 and label == "Your Daniels 245.5 pass yds leg · needs 8 pass yds, 2:30 left"
    early = game(League.NFL, 1, 600, 0, 0, h="WSH", a="PHI", possession="WSH", down=1, distance=10, yards_to_goal=60)
    assert players.stake(leg, early, row)[0] <= 5             # just "his team has the ball"
    far = {"team": "WSH", "passingYards": 150}
    assert players.stake(leg, late, far)[1].endswith("his team has the ball")


def test_last_leg_of_a_parlay_counts_extra():
    leg = players.parse_leg("Travis Kelce Anytime Touchdown Scorer")
    gl = game(League.NFL, 3, 400, 17, 14, possession="KC", down=1, distance=3, yards_to_goal=3, goal_to_go=True)
    one, label = players.stake(leg, gl, {"team": "KC"}, last_leg=True)
    assert one > players.stake(leg, gl, {"team": "KC"})[0] and label.startswith("Last leg: Kelce TD")


# ---------- basketball, hockey, soccer, baseball ----------

def test_points_leg_near_its_line_in_the_fourth():
    leg = players.parse_leg("LeBron James Over 27.5 Points")
    g = game(League.NBA, 4, 130, 101, 99, h="LAL", a="BOS")
    pts, label = players.stake(leg, g, {"team": "LAL", "points": 25})
    assert pts >= 10 and label == "Your James 27.5 pts leg · needs 3 pts, 2:10 left"
    assert players.stake(leg, g, {"team": "LAL", "points": 15}) is None          # too far
    assert players.stake(leg, g, {"team": "LAL", "points": 29}) is None          # cashed
    q1 = game(League.NBA, 1, 300, 20, 18, h="LAL", a="BOS")
    assert players.stake(leg, q1, {"team": "LAL", "points": 25}) is None         # too early to sweat
    under = players.parse_leg("LeBron James Under 27.5 Points")
    assert players.stake(under, g, {"team": "LAL", "points": 30}) is None        # dead


def test_hockey_goal_leg_on_the_power_play():
    leg = players.parse_leg("Auston Matthews Anytime Goal Scorer")
    pp = game(League.NHL, 2, 600, 1, 1, h="TOR", a="MTL", power_play="TOR", strength="5v4")
    assert players.stake(leg, pp, {"team": "TOR", "goals": 0})[1] == "Your Matthews goal leg · on the power play"
    pk = game(League.NHL, 2, 600, 1, 1, h="TOR", a="MTL", power_play="MTL", strength="4v5")
    assert players.stake(leg, pk, {"team": "TOR", "goals": 0}) is None
    en = game(League.NHL, 3, 70, 3, 2, h="TOR", a="MTL", empty_net="MTL")
    assert "empty net" in players.stake(leg, en, {"team": "TOR", "goals": 0})[1]


def test_soccer_goal_leg_with_a_penalty_coming():
    leg = players.parse_leg("Mohamed Salah To Score")
    g = game(League.SOCCER, 2, 1500, 0, 0, h="LIV", a="ARS", minute=65, penalty_for="LIV")
    pts, label = players.stake(leg, g, {"team": "LIV"})
    assert pts >= 18 and label == "Your Salah goal leg · penalty coming"


def test_baseball_hits_leg_at_the_plate_late():
    leg = players.parse_leg("Aaron Judge Over 1.5 Total Bases")
    g = game(League.MLB, 8, None, 2, 3, h="NYY", a="BOS", outs=1, runners=(True, False, False))
    g.half = "bottom"
    g.last_play = Play("p", "Judge pitches to Judge", "start_batter/pitcher")
    g.recent_plays = [g.last_play]
    assert players.stake(leg, g, {"team": "NYY", "totalBases": 1})[1] == "Your Judge 1.5 total bases leg · at the plate"
    g.last_play = Play("q", "Stanton struck out swinging.", "play_result")
    g.recent_plays = [g.last_play]
    assert players.stake(leg, g, {"team": "NYY", "totalBases": 1}) is None


def test_prop_sweat_follows_the_live_stat():
    leg = players.parse_leg("LeBron James Over 27.5 Points")
    g = game(League.NBA, 4, 130, 101, 99, h="LAL", a="BOS")
    close = players.prop_sweat(leg, g, {"team": "LAL", "points": 26})
    far = players.prop_sweat(leg, g, {"team": "LAL", "points": 14})
    assert close > far and players.prop_sweat(leg, g, {"team": "LAL", "points": 30}) == 0.0
    assert players.prop_sweat(leg, g, None) is None


# ---------- the engine: your bets -> Personal.stars -> the lower third ----------

def test_engine_turns_prop_legs_into_stars_and_why(tmp_path):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    g = game(League.NFL, 3, 400, 17, 14, possession="KC", down=1, distance=3, yards_to_goal=3, goal_to_go=True)
    e.merger.games["g1"] = g
    e.summaries["g1"] = {"boxscore": {"players": [{"team": {"abbreviation": "KC"}, "statistics": [
        {"name": "receiving", "keys": ["receptions", "receivingYards", "receivingTouchdowns"],
         "athletes": [{"athlete": {"displayName": "Travis Kelce"}, "stats": ["4", "41", "0"]}]}]}]}}
    e.store.add_bet("g1", "prop", "", None, "", "Travis Kelce Anytime Touchdown Scorer")
    me = e.personal()
    assert me.stars["g1"][1] == "Your Kelce TD leg · goal-to-go"
    s = e.scorer.score(g, me)
    assert s.why == "Your Kelce TD leg · goal-to-go"
    # he scores: the leg's in, no more boost, and it stops sweating
    e.summaries["g1"] = json.loads(json.dumps(e.summaries["g1"]).replace('"0"]', '"1"]'))
    assert "g1" not in e.personal().stars
    bet = e.store.bets()[0]
    assert e._bet_sweat(g, bet) == 0.0
