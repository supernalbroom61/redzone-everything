"""Fantasy matchup outlook: projected finals, win chance, who swings it, and the boost for close matchups."""
from redzone.fantasy import Matchup, Starter
from redzone.fantasy.outlook import outlook, swing_boosts
from redzone.fantasy.sleeper import parse, parse_projections, scoring_key
from redzone.models import GameState, League, Phase, Team


def nfl(gid, home, away, phase=Phase.LIVE, period=3, clock=450.0):
    return GameState(league=League.NFL, game_id=gid, home=Team(home, score=10), away=Team(away, score=7),
                     phase=phase, period=period, clock_s=clock)


def st(name, pos, team, mine, pts, proj):
    s = Starter(name, pos, team, mine)
    s.points, s.proj = pts, proj
    return s


def test_projection_shapes_and_scoring():
    assert parse_projections([{"player_id": "4046", "stats": {"pts_ppr": 21.4, "pts_std": 18.0}}]) == {"4046": 21.4}
    assert parse_projections({"4046": {"pts_half_ppr": 19.7}}, "pts_half_ppr") == {"4046": 19.7}
    assert parse_projections([{"player_id": "1", "stats": {}}, "junk"]) == {}
    assert scoring_key({"scoring_settings": {"rec": 0.5}}) == "pts_half_ppr"
    assert scoring_key({"scoring_settings": {"rec": 0}}) == "pts_std"
    assert scoring_key({}) == "pts_ppr"


def test_sleeper_parse_keeps_each_players_live_points():
    rosters = [{"roster_id": 1, "owner_id": "u1", "starters": ["a"]}, {"roster_id": 2, "owner_id": "u2", "starters": ["b"]}]
    users = [{"user_id": "u1", "display_name": "me"}, {"user_id": "u2", "display_name": "them"}]
    mus = [{"roster_id": 1, "matchup_id": 1, "points": 12.5, "starters": ["a"], "players_points": {"a": 12.5}},
           {"roster_id": 2, "matchup_id": 1, "points": 3.0, "starters": ["b"], "players_points": {"b": 3.0}}]
    pmap = {"a": {"name": "Jayden Daniels", "pos": "QB", "team": "WSH"}, "b": {"name": "Jalen Hurts", "pos": "QB", "team": "PHI"}}
    m = parse(rosters, users, mus, "u1", pmap)
    assert [(s.name, s.points, s.sleeper_id) for s in m.starters] == [("Jayden Daniels", 12.5, "a"), ("Jalen Hurts", 3.0, "b")]


def matchup(my_pts, opp_pts, starters):
    return Matchup("Me", "Them", my_pts, opp_pts, starters, league="Work league", key="sleeper:1")


def test_win_chance_moves_with_the_score_and_who_is_left():
    games = [nfl("g1", "PHI", "WSH"), nfl("g2", "KC", "BUF", phase=Phase.PRE),
             nfl("g3", "DAL", "NYG", phase=Phase.POST)]
    m = matchup(80.0, 82.0, [st("Patrick Mahomes", "QB", "KC", True, 0, 22.0),
                             st("CeeDee Lamb", "WR", "DAL", True, 20.0, 15.0),
                             st("Jalen Hurts", "QB", "PHI", False, 10.0, 20.0)])
    look = outlook(m, games)
    # Mahomes hasn't played (22 to come); Hurts is past halfway (about 7.5 to come): you're the favorite.
    assert look["my_proj"] > look["opp_proj"] and 0.6 < look["win"] < 0.95
    assert look["swing"][0]["name"] == "Jalen Hurts" and look["swing"][0]["live"]
    assert look["my_left"] == 1 and look["opp_left"] == 1 and look["need"].startswith("Projected to win")
    # Everyone done: it's just the score.
    done = matchup(90.0, 95.0, [st("CeeDee Lamb", "WR", "DAL", True, 20.0, 15.0), st("x", "QB", "DAL", False, 1, 1)])
    look = outlook(done, games)
    assert look["win"] == 0.0 and look["need"] == "Final"


def test_behind_says_who_has_to_deliver_and_close_matchups_boost_the_deciding_game():
    games = [nfl("g1", "PHI", "WSH", period=4, clock=600.0), nfl("g2", "KC", "BUF", period=2, clock=300.0)]
    m = matchup(70.0, 74.0, [st("Patrick Mahomes", "QB", "KC", True, 8.0, 20.0),
                             st("Jalen Hurts", "QB", "PHI", False, 15.0, 20.0)])
    look = outlook(m, games)
    assert 0.3 < look["win"] < 0.75
    b = swing_boosts(look, 6.0)
    assert set(b) == {"g1", "g2"} and b["g2"][0] >= b["g1"][0] and "decides it" in b["g2"][1]
    # A blowout: no boost.
    blow = outlook(matchup(140.0, 60.0, m.starters), games)
    assert swing_boosts(blow) == {}
    behind = outlook(matchup(50.0, 90.0, m.starters), games)
    assert behind["need"].startswith("You need") and "Mahomes" in behind["need"]


def test_no_projection_uses_a_typical_one_and_no_opponent_means_no_outlook():
    games = [nfl("g2", "KC", "BUF", phase=Phase.PRE)]
    m = matchup(0.0, 0.0, [st("Patrick Mahomes", "QB", "KC", True, None, None), st("Josh Allen", "QB", "BUF", False, None, None)])
    look = outlook(m, games)
    assert look["my_proj"] == 18.0 and look["projections"] is False and abs(look["win"] - 0.5) < 1e-9
    assert outlook(matchup(1, 1, [st("Patrick Mahomes", "QB", "KC", True, 1, 2)]), games) is None


def test_engine_shows_the_outlook_and_boosts_the_swing_game(tmp_path):
    from redzone.config import Config
    from redzone.engine import Engine
    from redzone.store import Store
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "rz.db"))
    g = nfl("g1", "PHI", "WSH", period=4, clock=600.0)
    e.merger.games["g1"] = g
    m = matchup(70.0, 72.0, [st("Jalen Hurts", "QB", "PHI", True, 10.0, 20.0), st("Jayden Daniels", "QB", "WSH", False, 9.0, 20.0)])
    m.provider = "sleeper"
    e.fantasy_leagues = [m]
    snap = e.snapshot()["fantasy"]
    assert snap["outlook"]["win"] is not None and snap["boards"][0]["win"] == snap["outlook"]["win"]
    assert "decides it" in e.personal().fantasy["g1"][1]
