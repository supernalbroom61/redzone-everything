"""Fantasy basketball and hockey: ESPN (fba/fhl) and Sleeper basketball leagues.

The ESPN fantasy and Sleeper shapes are hand-built (unreachable from the build sandbox), following the
fields the parsers read; check against a live league before relying on them.
"""
import datetime

from redzone import fantasy
from redzone.config import Config
from redzone.engine import Engine
from redzone.fantasy import espn as espn_fan
from redzone.fantasy import sleeper
from redzone.models import GameState, League, Phase, Play, Team
from redzone.store import Store


def _espn_league(sport_players, opp_players):
    def entry(pid, name, pos, team, slot):
        return {"lineupSlotId": slot, "playerPoolEntry": {"player": {"id": pid, "fullName": name,
                                                                     "defaultPositionId": pos, "proTeamId": team}}}
    return {"settings": {"name": "Hoops Dynasty"}, "status": {"currentMatchupPeriod": 8},
            "teams": [{"id": 1, "name": "Splash Bros", "roster": {"entries": [entry(*p) for p in sport_players]}},
                      {"id": 2, "name": "Rival", "roster": {"entries": [entry(*p) for p in opp_players]}}],
            "schedule": [{"matchupPeriodId": 8, "home": {"teamId": 1, "totalPointsLive": 812.5},
                          "away": {"teamId": 2, "totalPointsLive": 790}}]}


def test_espn_basketball_league_parses_with_espn_team_ids():
    d = _espn_league([(3975, "Stephen Curry", 1, 9, 0), (1966, "LeBron James", 3, 13, 12)],   # LeBron on the bench
                     [(3112335, "Nikola Jokic", 5, 7, 0)])
    m = espn_fan.parse(d, 1, "", "nba")
    assert m.me == "Splash Bros" and m.my_points == 812.5
    assert [(s.name, s.pos, s.team, s.team_id, s.sport) for s in m.starters] == [
        ("Stephen Curry", "PG", "GS", "9", "nba", ), ("Nikola Jokic", "C", "DEN", "7", "nba")]


def test_espn_hockey_positions_and_bench():
    d = _espn_league([(3101, "Alex Ovechkin", 2, 23, 0), (9, "Bench Guy", 1, 1, 7)], [])
    m = espn_fan.parse(d, 1, "", "nhl")
    assert [(s.name, s.pos, s.team) for s in m.starters] == [("Alex Ovechkin", "LW", "WSH")]


def test_basketball_and_hockey_seasons_are_named_by_the_year_they_end():
    assert espn_fan.season_for("nba", datetime.date(2026, 12, 10)) == 2027
    assert espn_fan.season_for("nhl", datetime.date(2027, 3, 1)) == 2027


def test_sleeper_nba_players_trim():
    p = sleeper.trim_nba({"1": {"full_name": "Stephen Curry", "position": "PG", "team": "GSW", "espn_id": 3975},
                          "2": {"full_name": "Free Agent", "position": "C", "team": None}})
    assert p == {"1": {"name": "Stephen Curry", "pos": "PG", "team": "GSW", "espn_id": "3975"}}


# --- games -----------------------------------------------------------------------------------

def _game(lg, period=4, clock=90.0, hs=100, as_=98, plays=()):
    home = Team("GS" if lg == League.NBA else "WSH", id="9" if lg == League.NBA else "23", score=hs)
    away = Team("LAL" if lg == League.NBA else "PIT", id="13" if lg == League.NBA else "16", score=as_)
    return GameState(league=lg, game_id=f"{lg.value}1", home=home, away=away, phase=Phase.LIVE, period=period,
                     clock_s=clock, recent_plays=list(plays))


def _m(*starters):
    return fantasy.Matchup(me="Me", opponent="Them", starters=list(starters))


CURRY = fantasy.Starter("Stephen Curry", "PG", "GSW", True, "3975", sport="nba")   # Sleeper spelling
OVI = fantasy.Starter("Alex Ovechkin", "LW", "WSH", True, "", sport="nhl", team_id="23")
CROSBY = fantasy.Starter("Sidney Crosby", "C", "PIT", False, "", sport="nhl")


def test_nhl_goals_and_assists_become_follow_plays():
    g = _game(League.NHL, period=3, plays=[
        Play("p1", "Alex Ovechkin (10) Wrist Shot, assists: John Carlson (5)", "goal", True),
        Play("p2", "Evgeni Malkin (4) Snap Shot, assists: Sidney Crosby (12), Kris Letang (3)", "goal", True),
        Play("p3", "Tom Wilson (6) Slap Shot, assists: Alex Ovechkin (11)", "goal", True),
        Play("p4", "Alex Ovechkin shot blocked", "blocked_shot", False)])
    labels = fantasy.follow_labels(_m(OVI, CROSBY), g)
    assert labels == {"p1": "your LW Ovechkin: goal", "p3": "your LW Ovechkin: assist"}  # opponent: goals only
    labels = fantasy.follow_labels(_m(OVI, CROSBY), g, opponent_mode="all")
    assert labels["p2"] == "their C Crosby: assist"


def test_nba_clutch_buckets_only_by_default():
    three = Play("b1", "Stephen Curry makes 28-foot three point jumper (Draymond Green assists)", "three", True)
    layup = Play("b2", "Stephen Curry makes driving layup", "driving_layup", True)
    late = _game(League.NBA, plays=[three, layup])
    assert fantasy.follow_labels(_m(CURRY), late) == {"b1": "your PG Curry: clutch three",
                                                     "b2": "your PG Curry: clutch bucket"}
    early = _game(League.NBA, period=2, clock=400, plays=[three, layup])
    assert fantasy.follow_labels(_m(CURRY), early) == {}
    assert fantasy.follow_labels(_m(CURRY), early, nba_mode="threes") == {"b1": "your PG Curry: three"}
    assist = Play("b3", "Draymond Green makes layup (Stephen Curry assists)", "layup", True)
    assert fantasy.follow_labels(_m(CURRY), _game(League.NBA, plays=[assist])) == {}   # the scorer, not the passer
    assert fantasy.follow_labels(_m(CURRY), late, nba_mode="off") == {}


def test_a_live_game_with_your_players_gets_a_boost():
    m = _m(CURRY, fantasy.Starter("Anthony Davis", "PF", "LAL", False, sport="nba"))
    pts, label = fantasy.live_boost(m, _game(League.NBA), 3, 1.5, 12)
    assert pts == 4.5 and label == "your NBA fantasy: Curry"
    assert fantasy.live_boost(m, _game(League.NHL), 3, 1.5, 12) is None   # wrong sport
    nfl_guy = fantasy.Starter("Terry McLaurin", "WR", "WSH", True, sport="nfl")
    assert fantasy.live_boost(_m(nfl_guy), _game(League.NHL), 3, 1.5, 12) is None


def test_nfl_rules_ignore_basketball_and_hockey_players():
    g = _game(League.NHL)
    g.league = League.NFL
    g.situation.possession, g.situation.yards_to_goal = "WSH", 10
    assert fantasy.boosts(_m(OVI), g, 12, 8) is None


def test_engine_boosts_and_announces_hockey_goals(tmp_path):
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "s.db"),
               home=tmp_path, mac=False)
    e.fantasy_leagues = [fantasy.Matchup(me="Me", key="espn-nhl:5", league="Puck League", starters=[OVI])]
    g = _game(League.NHL, plays=[Play("p1", "Alex Ovechkin (10) Wrist Shot", "goal", True)])
    e.merger.games[g.game_id] = g
    assert e.personal().fantasy[g.game_id][0] == 3
    assert e._follow_labels(g) == {"p1": "your LW Ovechkin: goal"}
    v = e._follow_view()
    assert v["teams"][0]["sport"] == "nhl" and v["roster"][0]["sport"] == "nhl"


def test_nba_and_nhl_players_you_pick_outside_fantasy(tmp_path):
    """No fantasy league at all: players picked on the home screen still get their plays caught and a boost."""
    from redzone import follow
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "s.db"),
               home=tmp_path, mac=False)
    follow.set_follow(e, {"kind": "player", "league": "nhl", "id": "3101", "name": "Alex Ovechkin", "team": "WSH", "pos": "LW"}, True)
    follow.set_follow(e, {"kind": "player", "league": "nba", "id": "3975", "name": "Stephen Curry", "team": "GS", "pos": "PG"}, True)
    assert e.cfg.get("nhl.players") == ["3101|Alex Ovechkin|WSH|LW"]
    g = _game(League.NHL, plays=[Play("p1", "Alex Ovechkin (10) Wrist Shot", "goal", True)])
    e.merger.games[g.game_id] = g
    assert e._follow_labels(g) == {"p1": "your LW Ovechkin: goal"}
    assert e.personal().fantasy[g.game_id][0] == 3
    nba = _game(League.NBA, period=4, clock=60, hs=100, as_=98, plays=[Play("b1", "Stephen Curry makes 26-foot three point jumper", "shot", True)])
    e.merger.games[nba.game_id] = nba
    assert "Curry" in next(iter(e._follow_labels(nba).values()))
    mine = follow.following(e)
    assert {(x["league"], x["name"]) for x in mine if x["kind"] == "player"} == {("nhl", "Alex Ovechkin"), ("nba", "Stephen Curry")}
    follow.set_follow(e, {"kind": "player", "league": "nba", "id": "3975", "name": "Stephen Curry"}, False)
    assert not e.cfg.get("nba.players")


def test_follow_search_by_sport_finds_nba_roster_players(tmp_path):
    import asyncio
    from redzone import follow
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "s.db"),
               home=tmp_path, mac=False)

    async def teams():
        return {"nba": [{"id": "9", "abbr": "GS", "name": "Golden State Warriors"}], "nfl": [{"id": "1", "abbr": "ATL", "name": "Atlanta Falcons"}]}
    e.teams = teams

    class F:
        async def get_json(self, url, min_interval=0):
            assert "basketball/nba/teams/9/roster" in url
            return {"athletes": [{"id": "3975", "displayName": "Stephen Curry", "position": {"abbreviation": "PG"}}]}
    e.fetcher = F()
    r = asyncio.run(follow.search(e, "curry", league="nba"))
    assert [(x["league"], x["name"], x["team"]) for x in r] == [("nba", "Stephen Curry", "GS")]
    assert asyncio.run(follow.search(e, "atlanta", league="nba")) == []   # other sports' teams stay out
