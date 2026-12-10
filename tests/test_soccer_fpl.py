"""Soccer (Premier League, Champions League, MLS), Fantasy Premier League, and Peacock/Paramount+/Apple TV links.

The ESPN and FPL shapes here are hand-built (neither is reachable from the build sandbox), following the
fields the parsers read. Check against a live matchday before relying on them.
"""
from redzone import views
from redzone.channels import ChannelMap, describe
from redzone.config import Config
from redzone.engine import Engine
from redzone.fantasy import fpl
from redzone.models import League, Phase, Stoppage
from redzone.scoring import garbage
from redzone.scoring.engine import Scorer
from redzone.sources import soccer
from redzone.store import Store
from redzone.tuners.tuners import TUNERS
from redzone.web.server import _target_from_link


def _side(abbr, tid, name, score, home):
    return {"homeAway": "home" if home else "away", "score": str(score), "records": [{"summary": "10-3-5"}],
            "team": {"abbreviation": abbr, "id": tid, "displayName": name, "shortDisplayName": name}}


def _match(eid="7001", minute="83'", clock=4980.0, period=2, hs=1, as_=1, details=(), broadcasts=("Peacock",),
           state="in", name="STATUS_SECOND_HALF", detail="83'"):
    comp = {"competitors": [_side("LIV", "364", "Liverpool", hs, True), _side("ARS", "359", "Arsenal", as_, False)],
            "status": {"clock": clock, "displayClock": minute, "period": period,
                       "type": {"state": state, "name": name, "detail": detail, "shortDetail": detail}},
            "broadcasts": [{"market": "national", "names": list(broadcasts)}], "details": list(details)}
    return {"id": eid, "date": "2026-12-12T15:00Z", "competitions": [comp]}


def _goal(minute, who, tid="364", assist=None, **flags):
    ath = [{"id": "9" + str(minute), "displayName": who}]
    if assist:
        ath.append({"id": "8" + str(minute), "displayName": assist})
    return {"type": {"text": "Goal"}, "scoringPlay": True, "clock": {"value": minute * 60, "displayValue": f"{minute}'"},
            "team": {"id": tid}, "athletesInvolved": ath, **flags}


def _red(minute, who, tid="359"):
    return {"type": {"text": "Red Card"}, "redCard": True, "clock": {"value": minute * 60, "displayValue": f"{minute}'"},
            "team": {"id": tid}, "athletesInvolved": [{"id": "77", "displayName": who}]}


def _parse(**kw):
    return soccer.parse_scoreboard("eng.1", {"events": [_match(**kw)]}, now=1000.0)[0]


# --- the feed ---------------------------------------------------------------------------------------

def test_scoreboard_parses_minute_time_left_and_record():
    g = _parse()
    assert g.league == League.SOCCER and g.phase == Phase.LIVE
    assert (g.situation.minute, g.situation.added) == (83, None)
    assert g.clock_s == 5400 - 4980            # time left in the half, so "later" sorts like other sports
    assert g.round_name == "Premier League" and g.competition == "eng.1"
    assert (g.home.wins, g.home.losses, g.home.ties) == (10, 5, 3)   # W-D-L read into wins/losses/ties
    assert views.clock_text(g) == "83'"


def test_stoppage_time_and_halftime():
    g = _parse(minute="90'+3'", clock=5580.0)
    assert (g.situation.minute, g.situation.added) == (90, 3)
    assert g.clock_s == 0 and views.clock_text(g) == "90'+3'"
    ht = _parse(minute="45'", clock=2700.0, period=1, name="STATUS_HALFTIME", detail="HT")
    assert ht.stoppage == Stoppage.HALFTIME


def test_goals_and_cards_become_plays_and_men_down():
    g = _parse(details=[_goal(12, "Mohamed Salah", assist="Trent Alexander-Arnold"), _red(60, "Declan Rice")])
    goal, red = g.recent_plays
    assert goal.detail == "goal" and goal.scoring and goal.team == "LIV"
    assert goal.names == ["Mohamed Salah", "Trent Alexander-Arnold"]
    assert "assist Trent Alexander-Arnold" in goal.text
    assert red.detail == "red_card" and red.team == "ARS"
    assert g.situation.men_down == "ARS"
    assert "ARS down a man" in views.situation(g)["text"]


def test_penalty_goal_and_own_goal_kinds():
    g = _parse(details=[_goal(30, "Mohamed Salah", penaltyKick=True), _goal(40, "Gabriel", tid="359", ownGoal=True)])
    assert [p.detail for p in g.recent_plays] == ["penalty_goal", "own_goal"]
    assert all(p.kind == "goal" for p in g.recent_plays)


def test_penalty_pending_until_it_is_taken():
    g = _parse()
    awarded = [{"sequence": 1, "time": {"value": 4900}, "text": "Penalty Liverpool. Mohamed Salah draws a foul."}]
    assert soccer.penalty_pending(g, awarded) == "LIV"
    taken = awarded + [{"sequence": 2, "time": {"value": 4960}, "text": "Goal! Liverpool 2, Arsenal 1."}]
    assert soccer.penalty_pending(g, taken) is None
    conceded = [{"sequence": 1, "time": {"value": 4900}, "text": "Penalty conceded by Declan Rice."}]
    assert soccer.penalty_pending(g, conceded) is None
    stale = [{"sequence": 1, "time": {"value": 3000}, "text": "Penalty Liverpool."}]
    assert soccer.penalty_pending(g, stale) is None   # long ago, outcome not in the feed: don't hang on it


# --- what to watch ------------------------------------------------------------------------------

def test_late_and_level_beats_an_early_blowout(cfg, clock):
    s = Scorer(cfg, clock=clock)
    late = _parse()
    early = _parse(eid="7002", minute="20'", clock=1200.0, period=1, hs=3, as_=0)
    a, b = s.score(late), s.score(early)
    assert a.score > b.score + 10


def test_a_penalty_about_to_be_taken_is_must_watch(cfg, clock):
    s = Scorer(cfg, clock=clock)
    g = _parse(eid="7003", minute="50'", clock=3000.0)
    base = s.score(g).score
    g.situation.penalty_for = "LIV"
    sc = s.score(g)
    assert sc.score > base + 25 and "LIV penalty coming" in sc.reason


def test_garbage_time_is_a_three_goal_lead_late():
    assert garbage.is_garbage(_parse(minute="80'", clock=4800.0, hs=4, as_=0))
    assert not garbage.is_garbage(_parse(minute="80'", clock=4800.0, hs=2, as_=1))


# --- Fantasy Premier League -----------------------------------------------------------------------

BOOT = {
    "teams": [{"id": 12, "short_name": "LIV", "name": "Liverpool"}, {"id": 1, "short_name": "ARS", "name": "Arsenal"},
              {"id": 13, "short_name": "MCI", "name": "Man City"}],
    "elements": [
        {"id": 328, "first_name": "Mohamed", "second_name": "Salah", "web_name": "M.Salah", "element_type": 3, "team": 12},
        {"id": 3, "first_name": "Gabriel", "second_name": "dos Santos Magalhães", "web_name": "Gabriel",
         "element_type": 2, "team": 1},
        {"id": 351, "first_name": "Erling", "second_name": "Haaland", "web_name": "Haaland", "element_type": 4, "team": 13},
        {"id": 400, "first_name": "Trent", "second_name": "Alexander-Arnold", "web_name": "Alexander-Arnold",
         "element_type": 2, "team": 12},
    ],
    "events": [{"id": 15, "is_current": True}],
}
PICKS = {"picks": [{"element": 328, "position": 1, "multiplier": 2, "is_captain": True},
                   {"element": 3, "position": 2, "multiplier": 1},
                   {"element": 351, "position": 12, "multiplier": 0}],
         "entry_history": {"points": 41, "event_transfers_cost": 4}}
LIVE = {"elements": [{"id": 328, "stats": {"total_points": 13}}, {"id": 3, "stats": {"total_points": 2}}]}


def _squad(bench=False, picks=()):
    d = fpl.players_from(BOOT)
    sq = fpl.squad_from({"player_first_name": "Pat", "player_last_name": "Q", "name": "Klopp Dynasty"}, PICKS, LIVE,
                        d, 15)
    return fpl.with_picks(sq, d, list(picks), bench)


def test_squad_points_captain_and_bench():
    sq = _squad()
    assert sq.team_name == "Klopp Dynasty" and sq.gameweek == 15
    assert sq.points == 13 * 2 + 2 - 4
    assert [p.web_name for p in sq.players] == ["M.Salah", "Gabriel"]   # bench left out unless you ask
    assert sq.players[0].captain
    assert len(_squad(bench=True).players) == 3
    extra = _squad(picks=["400"])
    assert extra.players[-1].picked and extra.players[-1].web_name == "Alexander-Arnold"


def test_names_match_across_fpl_and_espn():
    d = fpl.players_from(BOOT)
    gab, sal = d["3"], d["328"]
    assert fpl.match(gab, "Gabriel Magalhães", club_ok=True)
    assert fpl.match(gab, "Gabriel", club_ok=True)
    assert not fpl.match(gab, "Gabriel", club_ok=False)        # a different Gabriel, another club
    assert fpl.match(sal, "Mohamed Salah", club_ok=False)       # a full-name match needs no club check
    assert fpl.club_in(d["351"], {"MNC"}, set())                 # ESPN's Man City abbreviation


def test_your_captain_scoring_is_a_follow_label():
    g = _parse(details=[_goal(12, "Mohamed Salah", assist="Trent Alexander-Arnold"), _red(60, "Gabriel")])
    labels = fpl.follow_labels(_squad(picks=["400"]), g)
    goal, red = g.recent_plays
    assert labels[goal.id] == "your captain M.Salah: goal · your DEF Alexander-Arnold: assist"
    assert labels[red.id] == "your DEF Gabriel: red card"
    assert red.id not in fpl.follow_labels(_squad(), g, cards=False)


def test_a_match_with_your_players_gets_a_boost():
    g = _parse()
    pts, label = fpl.boost(_squad(), g, per_player=4, cap=16)
    assert pts == 4 * 2 + 4 and label.startswith("your FPL: M.Salah (C), Gabriel")
    g.phase = Phase.POST
    assert fpl.boost(_squad(), g, 4, 16) is None


def test_search_ignores_accents_and_order():
    d = fpl.players_from(BOOT)
    assert [p["id"] for p in fpl.search(d, "magalhaes")] == ["3"]
    assert fpl.search(d, "salah")[0]["name"] == "Mohamed Salah"


def test_match_detail_marks_your_players(tmp_path):
    g = _parse(details=[_goal(12, "Mohamed Salah")])
    d = views.soccer_detail(g, None, {"id": g.game_id}, _squad())
    assert d["plays"][0]["mine"] == "your captain M.Salah: goal"
    assert {p["web_name"] for p in d["fpl"]} == {"M.Salah", "Gabriel"}


def test_engine_snapshot_shows_your_fpl_team(tmp_path):
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "s.db"),
               home=tmp_path, mac=False)
    e.cfg.update({"fantasy": {"fpl": {"team_id": 1234}}})
    e.fpl_dir = fpl.players_from(BOOT)
    e.fpl_squad = fpl.squad_from({"name": "Klopp Dynasty"}, PICKS, LIVE, e.fpl_dir, 15)
    g = _parse()
    e.merger.games[g.game_id] = g
    v = e._fpl_view()
    assert v["team"] == "Klopp Dynasty" and v["team_id"] == 1234
    assert [p["playing"] for p in v["players"]] == [True, True]
    assert e.personal().fantasy[g.game_id][0] > 0


# --- where to watch -----------------------------------------------------------------------------

def test_peacock_only_match_asks_for_its_link(tmp_path):
    m = ChannelMap(tmp_path / "ch.json")
    g = _parse()
    w = m.where(g)
    assert w.target == "peacock:" and not w.tunable and "Peacock" in w.label
    m.set_override(g.game_id, "peacock:watch/playback/event/abc")
    w = m.where(g)
    assert w.tunable and describe(w.target) == "Peacock"
    usa = _parse(eid="7009", broadcasts=("USA Net", "Peacock"))
    assert m.where(usa).target == "youtubetv:usa"   # on cable too: YouTube TV wins


def test_streaming_links_become_targets_and_tune_urls():
    assert _target_from_link("https://www.peacocktv.com/watch/playback/event/abc") == "peacock:watch/playback/event/abc"
    assert _target_from_link("https://www.paramountplus.com/live-tv/stream/x/") == "paramount:live-tv/stream/x"
    assert _target_from_link("https://tv.apple.com/us/sporting-event/a/umc.cse.1") == "appletv:us/sporting-event/a/umc.cse.1"
    assert _target_from_link("https://www.peacocktv.com/") is None
    assert TUNERS["peacock"].url("watch/playback/event/abc") == "https://www.peacocktv.com/watch/playback/event/abc"
    assert TUNERS["appletv"].role == "appletv"
