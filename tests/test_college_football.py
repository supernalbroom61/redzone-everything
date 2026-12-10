"""College football (Division I: FBS and FCS): teams and players you pick to follow, not fantasy.

The ESPN shapes are hand-built (ESPN is unreachable from the build sandbox) on the NFL scoreboard's fields,
which the college feed shares; check against a live Saturday before relying on them.
"""
from redzone import views
from redzone.channels import ChannelMap
from redzone.config import Config
from redzone.engine import Engine
from redzone.models import League, Phase, Play
from redzone.scoring.engine import Scorer, crunch_time, upset_alert
from redzone.sources import espn
from redzone.store import Store


def _side(abbr, tid, score, home, rank=None):
    c = {"homeAway": "home" if home else "away", "score": str(score),
         "team": {"abbreviation": abbr, "id": tid, "shortDisplayName": abbr.title()}}
    if rank:
        c["curatedRank"] = {"current": rank}
    return c


def _event(eid="501", period=4, clock="1:45", hs=24, as_=20, hrank=None, arank=3, note=None,
           possession="61", ytg=12, down=2, dist=6, broadcasts=("SEC Network",)):
    comp = {"competitors": [_side("VAN", "238", hs, True, hrank), _side("UGA", "61", as_, False, arank)],
            "status": {"period": period, "displayClock": clock,
                       "type": {"state": "in", "detail": f"{clock} - 4th", "shortDetail": f"{clock} - 4th"}},
            "situation": {"possession": possession, "down": down, "distance": dist, "yardsToEndzone": ytg},
            "broadcasts": [{"market": "national", "names": list(broadcasts)}]}
    if note:
        comp["notes"] = [{"headline": note}]
    return {"id": eid, "date": "2026-11-14T20:30Z", "competitions": [comp]}


def _parse(**kw):
    return espn.parse_scoreboard(League.NCAAF, {"events": [_event(**kw)]})[0]


def test_scoreboard_reads_downs_and_red_zone_like_the_nfl():
    g = _parse()
    assert g.league == League.NCAAF and g.phase == Phase.LIVE
    assert (g.situation.possession, g.situation.down, g.situation.yards_to_goal) == ("UGA", 2, 12)
    assert g.away.rank == 3 and g.clock_s == 105
    assert "UGA · 2nd & 6 at OPP 12" == views.situation(g)["text"]
    assert "groups=80" in espn.scoreboard_url(League.NCAAF)
    assert "groups=81" in espn.scoreboard_url(League.NCAAF, group="81")   # FCS: all of Division I is both


def test_playoff_and_bowls():
    cfp = _parse(note="College Football Playoff Semifinal at the Orange Bowl - Semifinal")
    assert cfp.tournament
    bowl = _parse(eid="502", note="Duke's Mayo Bowl")
    assert not bowl.tournament and bowl.round_name == "Duke's Mayo Bowl"


def test_unranked_team_ahead_of_a_top_team_late_is_an_upset_alert(cfg, clock):
    up = _parse()
    assert upset_alert(up)[1] == "upset alert: VAN up 4 on #3 UGA"
    assert crunch_time(up)   # final 2:00, one score
    chalk = _parse(eid="503", hs=20, as_=24)
    chalk.situation.yards_to_goal = 60
    s = Scorer(cfg, clock=clock)
    a, b = s.score(up), s.score(chalk)
    assert a.pre_moment == "upset brewing" and a.score > b.score
    far = _parse(eid="504", hs=10, as_=31)
    assert upset_alert(far) is None


def test_spread_needs_a_touchdown_to_name_an_underdog():
    g = _parse(arank=None)
    g.spread = -3.5
    assert upset_alert(g) is None
    g.spread = 9.5   # home is the 9.5-point dog
    assert upset_alert(g)[1].startswith("upset alert: VAN up 4")


def _engine(tmp_path, **cfg):
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "s.db"),
               home=tmp_path, mac=False)
    if cfg:
        e.cfg.update(cfg)
    return e


def test_scope_ranked_by_default_with_your_teams_and_players(tmp_path):
    e = _engine(tmp_path, ncaaf={"scope": "ranked"})
    ranked = _parse()
    plain = _parse(eid="505", arank=None)
    assert e.in_scope(ranked) and not e.in_scope(plain)
    e.cfg.update({"teams": {"ncaaf": ["VAN"]}})
    assert e.in_scope(plain)
    e2 = _engine(tmp_path / "b", ncaaf={"players": ["4432|Diego Pavia|VAN|QB"], "scope": "playoff"})
    other = _parse(eid="506")
    other.home.abbr = "TENN"
    assert e2.in_scope(plain) and not e2.in_scope(other)   # playoff scope: a ranked regular-season game is out
    assert e2.in_scope(_parse(eid="507", note="Rose Bowl Game"))


def test_a_player_you_follow_scores_and_has_the_ball(tmp_path):
    e = _engine(tmp_path, ncaaf={"players": ["4432|Diego Pavia|VAN|QB"]})
    g = _parse(possession="238", ytg=8)
    g.recent_plays = [Play("x1", "Diego Pavia pass complete to Eli Stowers for 30 yds", "pass_reception", yards=30),
                      Play("x2", "Diego Pavia run for 2 yds", "rush", yards=2),
                      Play("x3", "Nate Frazier run for 5 yds (Diego Pavia tackle)", "rush", yards=5)]
    e.merger.games[g.game_id] = g
    assert e._follow_labels(g) == {"x1": "your QB Pavia: 30-yd pass"}
    pts, label = e.personal().fantasy[g.game_id]
    assert pts >= e.cfg.get("score.personal.fantasy_mine") and "Pavia in the red zone" in label
    assert e.college_player_teams() == {"VAN"}


def test_conference_networks_go_to_youtube_tv(tmp_path):
    m = ChannelMap(tmp_path / "ch.json")
    assert m.where(_parse()).target == "youtubetv:secn"
    assert m.where(_parse(eid="508", broadcasts=("Big Ten Network",))).target == "youtubetv:btn"


def test_all_of_division_one_fbs_and_fcs_boards_and_teams(tmp_path):
    import asyncio
    fbs = {"events": [_event(eid="501"), _event(eid="777")]}   # 777: FBS vs FCS, on both boards
    fcs = {"events": [_event(eid="777"), _event(eid="900", arank=None, note="FCS Playoffs - First Round")]}
    teams = {"80": [{"team": {"id": "61", "abbreviation": "UGA", "displayName": "Georgia Bulldogs"}}],
             "81": [{"team": {"id": "2", "abbreviation": "NDSU", "displayName": "North Dakota State Bison"}},
                    {"team": {"id": "61", "abbreviation": "UGA", "displayName": "Georgia Bulldogs"}}]}
    asked = []

    class F:
        async def get_json(self, url, min_interval=0):
            asked.append(url)
            gr = "81" if "groups=81" in url else "80"
            if "/scoreboard" in url:
                return fbs if gr == "80" else fcs
            if "college-football/teams" in url:
                return {"sports": [{"leagues": [{"teams": teams[gr]}]}]}
            return {"sports": [{"leagues": [{"teams": []}]}]}
    e = _engine(tmp_path)
    e.fetcher = F()
    gs = asyncio.run(e._scoreboard(League.NCAAF))
    assert sorted(g.game_id for g in gs) == ["501", "777", "900"]
    assert next(g for g in gs if g.game_id == "900").tournament   # the FCS playoffs count like the CFP
    assert e.cfg.get("ncaaf.scope") == "all"
    rows = asyncio.run(views.teams(F(), {}))["ncaaf"]
    assert [r["abbr"] for r in rows] == ["UGA", "NDSU"] or sorted(r["abbr"] for r in rows) == ["NDSU", "UGA"]
    assert len(rows) == 2
