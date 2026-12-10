"""March Madness (men's college basketball) and golf: teams and golfers you pick to follow, not fantasy.

The ESPN shapes here are hand-built (ESPN is unreachable from the build sandbox), following the
fields the parsers read. Check against a live tournament before relying on them.
"""
from redzone.channels import ChannelMap
from redzone.config import Config
from redzone.decider.screen import Timeline, catchable
from redzone.decider.screen import Delay
from redzone.engine import Engine
from redzone.models import GameState, League, Phase, Stoppage, Team
from redzone.scoring import garbage
from redzone.scoring.engine import Personal, Scorer, hoops_view, upset_alert
from redzone.sources import espn
from redzone.sources import golf as golfsrc
from redzone.store import Store


# --- college basketball -------------------------------------------------------------------------

def _comp(abbr, tid, score, home, seed=None, rank=None):
    c = {"homeAway": "home" if home else "away", "score": str(score),
         "team": {"abbreviation": abbr, "id": tid, "shortDisplayName": abbr.title()}}
    if seed:
        c["seed"] = str(seed)
    if rank:
        c["curatedRank"] = {"current": rank}
    return c


def _ncaa_event(eid="401", period=2, clock="3:00", hs=60, as_=63, hseed=5, aseed=12, note=True,
                broadcasts=("truTV",), hrank=None, arank=None, hab="BAY", aab="OAK"):
    comp = {"competitors": [_comp(hab, "1", hs, True, hseed, hrank), _comp(aab, "2", as_, False, aseed, arank)],
            "status": {"period": period, "displayClock": clock,
                       "type": {"state": "in", "detail": f"{clock} - 2nd Half", "shortDetail": f"{clock} - 2nd"}},
            "broadcasts": [{"market": "national", "names": list(broadcasts)}]}
    if note:
        comp["notes"] = [{"headline": "Men's Basketball Championship - South Region - 1st Round"}]
    return {"id": eid, "date": "2027-03-18T16:15Z", "competitions": [comp]}


def test_tournament_games_parse_with_seeds_and_round():
    g = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event()]})[0]
    assert g.league == League.NCAAM and g.tournament
    assert g.round_name == "South Region · 1st Round"
    assert (g.home.seed, g.away.seed) == (5, 12)
    assert g.clock_s == 180 and g.period == 2
    assert "groups=50" in espn.scoreboard_url(League.NCAAM)


def test_conference_tournament_is_not_the_ncaa_tournament():
    ev = _ncaa_event(note=False)
    ev["competitions"][0]["notes"] = [{"headline": "ACC Tournament - Quarterfinal"}]
    g = espn.parse_scoreboard(League.NCAAM, {"events": [ev]})[0]
    assert not g.tournament and g.round_name == "ACC Tournament · Quarterfinal"


def test_halves_map_onto_the_basketball_model():
    g = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(period=1, clock="12:00")]})[0]
    assert hoops_view(g).period == 2
    g.period, g.clock_s = 2, 900
    assert (hoops_view(g).period, hoops_view(g).clock_s) == (3, 300)
    g.clock_s = 90
    assert (hoops_view(g).period, hoops_view(g).clock_s) == (4, 90)
    g.period = 3
    assert hoops_view(g).period == 5   # overtime
    assert g.league == League.NCAAM    # the original is untouched


def test_upset_alert_lifts_a_12_over_5(cfg, clock):
    up = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(hs=60, as_=63)]})[0]
    chalk = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(hs=60, as_=63, hseed=4, aseed=5,
                                                                       eid="402")]})[0]
    assert upset_alert(up)[1] == "upset alert: 12-seed OAK up 3 on 5-seed BAY"
    assert upset_alert(chalk) is None   # 4 vs 5: no real underdog
    up.home.score = 70
    assert upset_alert(up) is None      # favorite pulled away
    up.home.score = 62
    assert upset_alert(up)[1] == "upset alert: 12-seed OAK up 1 on 5-seed BAY"
    s = Scorer(cfg, clock=clock)
    a, b = s.score(up), s.score(chalk)
    assert a.score > b.score + 8
    assert "upset alert" in a.reason and "left in 2nd half" in a.reason
    assert a.stakes > 1.0   # win or go home


def test_spread_names_the_underdog_without_seeds():
    g = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(hseed=None, aseed=None, note=False)]})[0]
    g.spread = -9.5   # home favored
    assert upset_alert(g)[1].startswith("upset alert: OAK up 3")


def test_your_bracket_pick_in_trouble(cfg, clock):
    g = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event()]})[0]
    me = Personal(my_teams={League.NCAAM: {"BAY"}})
    sc = Scorer(cfg, clock=clock).score(g, me)
    assert "your pick BAY down 3" in sc.tags
    assert sc.personal >= cfg.get("score.personal.pick_in_trouble")


def test_college_garbage_time_uses_the_last_ten_minutes():
    g = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(clock="1:30", hs=80, as_=60)]})[0]
    assert garbage.is_garbage(hoops_view(g))
    g.clock_s = 1100   # early 2nd half: not yet
    assert not garbage.is_garbage(hoops_view(g))


def _engine(tmp_path):
    return Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "s.db"),
                  home=tmp_path, mac=False)


def test_only_games_you_would_watch_count(tmp_path):
    e = _engine(tmp_path)
    plain = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(note=False, hseed=None, aseed=None,
                                                                         hab="ELON", aab="UNCW")]})[0]
    ranked = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(note=False, hrank=4, eid="9")]})[0]
    tourney = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(eid="10")]})[0]
    assert not e.in_scope(plain) and e.in_scope(ranked) and e.in_scope(tourney)
    e.cfg.update({"teams": {"ncaam": ["ELON"]}})
    assert e.in_scope(plain)
    e.cfg.update({"teams": {"ncaam": []}, "ncaam": {"scope": "tournament"}})
    assert not e.in_scope(ranked) and e.in_scope(tourney)


def test_tournament_networks_map_to_youtube_tv(tmp_path):
    cm = ChannelMap(tmp_path / "ch.json")
    for net, key in (("truTV", "trutv"), ("TBS", "tbs"), ("TNT", "tnt"), ("CBS", "cbs")):
        g = espn.parse_scoreboard(League.NCAAM, {"events": [_ncaa_event(broadcasts=(net,))]})[0]
        assert cm.where(g).target == f"youtubetv:{key}"


# --- golf ----------------------------------------------------------------------------------------

def _golfer(pid, name, score, thru, pos="", order=1, holes=None):
    c = {"id": pid, "order": order, "score": score,
         "athlete": {"id": pid, "displayName": name, "shortName": name.split()[-1]},
         "status": {"thru": thru, "position": {"displayName": pos}},
         "linescores": [{"period": 4, "displayValue": "-2", "linescores": holes or []}]}
    return c


def _golf(players, period=4, detail="Round 4 - In Progress", name="THE PLAYERS Championship"):
    return {"events": [{"id": "777", "name": name, "shortName": "THE PLAYERS",
                        "competitions": [{"competitors": players,
                                          "status": {"period": period,
                                                     "type": {"state": "in", "detail": detail,
                                                              "shortDetail": detail}}}]}]}


def _board(lead="-14", second="-13", third="-12", thru=16):
    return [_golfer("1", "Scottie Scheffler", lead, thru, order=1), _golfer("2", "Rory McIlroy", second, thru, order=2),
            _golfer("3", "Xander Schauffele", third, 15, order=3), _golfer("4", "Ludvig Aberg", "-6", 12, order=4)]


def test_golf_leaderboard_parses():
    g = golfsrc.parse_scoreboard(_golf(_board()))[0]
    assert g.league == League.GOLF and g.game_id == "pga-777" and g.phase == Phase.LIVE
    assert [p["short"] for p in g.leaderboard[:2]] == ["Scheffler", "McIlroy"]
    assert g.leaderboard[0]["to_par"] == -14 and g.leaderboard[0]["pos"] == "1"
    assert g.matchup == "THE PLAYERS Championship"
    assert golfsrc.to_par("E") == 0 and golfsrc.to_par({"displayValue": "+3"}) == 3


def test_golf_between_rounds_is_not_live_and_playoff_is():
    done = [_golfer("1", "A B", "-10", 18), _golfer("2", "C D", "-9", 18)]
    assert golfsrc.parse_scoreboard(_golf(done, detail="Round 2 - Play Complete"))[0].phase == Phase.PRE
    po = golfsrc.parse_scoreboard(_golf(done, detail="Final Round - Playoff"))[0]
    assert po.phase == Phase.LIVE and po.period_type == "playoff"


def test_birdies_come_from_leaderboard_changes():
    tr = golfsrc.GolfTracker(clock=lambda: 1000.0)
    tr.apply(golfsrc.parse_scoreboard(_golf(_board(thru=15)))[0])
    nxt = _board(lead="-15", thru=16)
    nxt[0]["status"]["startHole"] = 1
    g = tr.apply(golfsrc.parse_scoreboard(_golf(nxt))[0])
    kinds = {p.text: p.kind for p in g.recent_plays}
    assert kinds == {"Scheffler birdie on 16 → -15, 1": "birdie"}
    assert g.recent_plays[0].athletes == ["1"]
    ace = _board(lead="-15", thru=17)
    ace[0]["linescores"][0]["linescores"] = [{"value": 1}]
    g = tr.apply(golfsrc.parse_scoreboard(_golf(ace))[0])
    assert g.last_play.kind == "ace"


def test_final_round_shootout_beats_a_runaway(cfg, clock):
    s = Scorer(cfg, clock=clock)
    tight = golfsrc.parse_scoreboard(_golf(_board()))[0]
    loose = golfsrc.parse_scoreboard(_golf(_board(lead="-20"), period=1))[0]
    loose.game_id = "pga-2"
    a, b = s.score(tight), s.score(loose)
    assert a.score > b.score + 15
    assert "Scheffler leads by 1 at -14" in a.reason and "closing holes" in a.reason


def test_followed_golfer_in_contention(cfg, clock):
    g = golfsrc.parse_scoreboard(_golf(_board()))[0]
    sc = Scorer(cfg, clock=clock).score(g, Personal(golfers={"2"}))
    assert sc.personal == cfg.get("score.personal.golfer_contending")
    assert sc.tags == ["your golfer McIlroy 2 (-13)"]
    far = Scorer(cfg, clock=clock).score(g, Personal(golfers={"4"}))
    assert far.personal == cfg.get("score.personal.golfer")


def test_followed_golfer_birdie_banner_not_chased(tmp_path):
    e = _engine(tmp_path)
    e.cfg.update({"golf": {"players": ["1|Scottie Scheffler"]}})
    import time
    tr = golfsrc.GolfTracker(clock=time.time)
    first = tr.apply(golfsrc.parse_scoreboard(_golf(_board(thru=15)))[0])
    e.merger.games[first.game_id] = first
    e.observe()
    g = tr.apply(golfsrc.parse_scoreboard(_golf(_board(lead="-15", thru=16)))[0])
    e.merger.games[g.game_id] = g
    e.observe()
    assert [x[2] for x in e.fantasy_feed] == ["your golfer Scheffler birdie (thru 16) → -15, 1"]
    e.observe()
    assert len(e.fantasy_feed) == 1   # once
    tl = e.decider.timelines[g.game_id]
    assert catchable(tl, Delay(30.0, 2.0), 1e12, 5.0) is None
    item = e.game_item(g.game_id)
    assert item["leaderboard"][0]["mine"] and item["event"] == "THE PLAYERS Championship"


def test_golf_goes_to_golf_channel_when_the_feed_has_no_tv(tmp_path):
    g = golfsrc.parse_scoreboard(_golf(_board()))[0]
    w = ChannelMap(tmp_path / "ch.json").where(g)
    assert w.target == "youtubetv:golf" and w.confidence == "likely"


def test_timeline_golf_plays_are_not_highlights():
    tl = Timeline(League.GOLF, clock=lambda: 1000.0)
    g = GameState(League.GOLF, "pga-1", Team("PGA"), Team(""), phase=Phase.LIVE, stoppage=Stoppage.NONE)
    tr = golfsrc.GolfTracker(clock=lambda: 1000.0)
    tr.apply(golfsrc.parse_scoreboard(_golf(_board(thru=15)))[0])
    g2 = tr.apply(golfsrc.parse_scoreboard(_golf(_board(lead="-16", thru=16)))[0])
    tl.observe(g)
    tl.observe(g2)
    assert all(not e.big for e in tl.events)


# --- women's college: the NCAA tournament only, four 10-minute quarters ----------------------------

def _wbb(period=4, clock="3:00", note=True, **kw):
    ev = _ncaa_event(period=period, clock=clock, note=False, hab="UCONN", aab="DRKE", **kw)
    if note:
        ev["competitions"][0]["notes"] = [{"headline": "Women's Basketball Championship - Spokane 4 - 1st Round"}]
    return espn.parse_scoreboard(League.NCAAW, {"events": [ev]})[0]


def test_womens_tournament_parses_on_quarters():
    g = _wbb()
    assert g.tournament and g.round_name == "Spokane 4 · 1st Round"
    assert hoops_view(g).period == 4 and hoops_view(g).league == League.NBA
    assert "womens-college-basketball" in espn.scoreboard_url(League.NCAAW)
    half = espn.stoppage_for(League.NCAAW, {"type": {"text": "End Period"}, "period": {"number": 2}})
    assert half == Stoppage.HALFTIME


def test_womens_only_tournament_games_count(tmp_path):
    e = _engine(tmp_path)
    e.cfg.update({"teams": {"ncaaw": ["UCONN"]}, "ncaam": {"scope": "all"}})
    assert e.in_scope(_wbb())
    assert not e.in_scope(_wbb(note=False, hrank=1))   # a regular-season game, even your ranked pick
    assert not e._college_polled(_wbb(note=False))


def test_womens_upset_alert_waits_for_the_second_half(cfg, clock):
    early = _wbb(period=2, clock="5:00", hs=30, as_=30)
    assert upset_alert(early) is None
    late = _wbb(period=4, clock="3:00", hs=60, as_=63)
    assert upset_alert(late)[1] == "upset alert: 12-seed DRKE up 3 on 5-seed UCONN"
    sc = Scorer(cfg, clock=clock).score(late, Personal(my_teams={League.NCAAW: {"UCONN"}}))
    assert "your pick UCONN down 3" in sc.tags and sc.pre_moment == "upset brewing"
    assert "left in Q4" in sc.reason
