"""What Auto switches between: only the games you pick, and only the channels you allow."""
import asyncio
import json
from pathlib import Path

from redzone.channels import ChannelMap, channel_key, channel_label
from redzone.config import Config
from redzone.engine import Engine
from redzone.models import League, Phase
from redzone.sources import espn
from redzone.store import Store

FIX = Path(__file__).parent / "fixtures"


def _engine(tmp_path):
    e = Engine(Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist"), Store(tmp_path / "rz.db"))
    e.channels = ChannelMap(tmp_path / "channels.json")
    e.control.channels = e.channels
    for lg, f in ((League.NFL, "espn_nfl_scoreboard_2026-11-02.json"), (League.NBA, "espn_nba_scoreboard_2026-11-02.json")):
        for g in espn.parse_scoreboard(lg, json.loads((FIX / f).read_text())):
            e.merger.update("espn_scoreboard", g)
    for g in [g for g in e.merger.games.values() if g.league == League.NBA][:3]:   # three close 4th quarters
        g.phase, g.period, g.clock_s, g.home.score, g.away.score = Phase.LIVE, 4, 200.0, 101, 99
    return e


def test_channel_keys():
    assert channel_key("youtubetv:espn") == "espn" and channel_label("espn") == "ESPN"
    assert channel_key("youtubetv:st:abc") == "sundayticket" and channel_label("sundayticket") == "Sunday Ticket"
    assert channel_key("peacock:https://x") == "peacock" and channel_label("peacock") == "Peacock"
    assert channel_key("prime:leaguepass") == "leaguepass" and channel_key(None) == ""


def test_auto_stays_inside_the_games_you_pick(tmp_path):
    asyncio.run(_test_auto_stays_inside_the_games_you_pick(tmp_path))


async def _test_auto_stays_inside_the_games_you_pick(tmp_path):
    e = _engine(tmp_path)
    e.decide()
    live = [gid for gid, x in e.scored.items() if e.merger.games[gid].phase == Phase.LIVE
            and getattr(e.where.get(gid), "target", None)]
    assert len(live) >= 2, "fixture needs two live tunable games"
    pick = sorted(live, key=lambda g: e.scored[g].score)[0]   # the least exciting one
    ok, msg = e.action("only", game_id=pick)
    assert ok and msg == "Auto switches between 1 game"
    e.decide()
    assert e.decider.current == pick
    s = e.snapshot()
    assert s["autopilot"]["only"] == [pick]
    assert next(g for g in s["games"] if g["id"] == pick)["in_auto"]
    assert e.action("only_clear")[1] == "Auto switches between all games again"


def test_auto_uses_only_the_channels_you_allow(tmp_path):
    asyncio.run(_test_auto_uses_only_the_channels_you_allow(tmp_path))


async def _test_auto_uses_only_the_channels_you_allow(tmp_path):
    e = _engine(tmp_path)
    e.decide()
    chans = e.snapshot()["autopilot"]["channels_today"]
    assert chans and all(c["label"] for c in chans)
    live = [gid for gid in e.scored if e.merger.games[gid].phase == Phase.LIVE and getattr(e.where.get(gid), "target", None)]
    keys = {channel_key(e.where[g].target) for g in live}
    keep = sorted(keys)[0]
    e.cfg.update({"autopilot": {"channels": [keep]}})
    e.decide()
    cur = e.decider.current
    assert cur is None or channel_key(e.where[cur].target) == keep
    assert e.snapshot()["autopilot"]["channels"] == [keep]


def test_auto_groups_are_saved_and_picked_games_still_count(tmp_path):
    asyncio.run(_groups(tmp_path))


async def _groups(tmp_path):
    e = _engine(tmp_path)
    nba = [g for g in e.merger.games.values() if g.league == League.NBA and g.phase == Phase.LIVE]
    nfl = next(g for g in e.merger.games.values() if g.league == League.NFL)
    nfl.phase, nfl.period, nfl.clock_s, nfl.home.score, nfl.away.score = Phase.LIVE, 4, 100.0, 20, 17
    e.cfg.update({"autopilot": {"groups": ["nfl"]}})   # saved in the config: still there next time
    e.decide()
    assert e.decider.current == nfl.game_id
    assert e.snapshot()["autopilot"]["groups"] == ["nfl"] and e.snapshot()["autopilot"]["group_live"]["nfl"] == 1
    e.cfg.update({"teams": {"nba": [nba[0].home.abbr]}, "autopilot": {"groups": ["myteams"]}})
    assert e.in_groups(nba[0], {"myteams"})
    e.action("only", game_id=nba[1].game_id)   # a game you pick one by one counts on top of the groups
    e.decide()
    assert e.decider.user.excluded(nfl.game_id) == (not e.in_groups(nfl, {"myteams"}))
    assert not e.decider.user.excluded(nba[1].game_id) and not e.decider.user.excluded(nba[0].game_id)


def test_big_plays_newest_first_and_baskets_left_out(tmp_path):
    import time
    from redzone.models import Play
    e = _engine(tmp_path)
    nfl = next(g for g in e.merger.games.values() if g.league == League.NFL)
    nba = next(g for g in e.merger.games.values() if g.league == League.NBA and g.phase == Phase.LIVE)
    now = time.time()
    nfl.recent_plays = [Play("t1", "J. Daniels pass to T. McLaurin for 34 yds, TOUCHDOWN", "td", True, wallclock=now - 60),
                        Play("t0", "Run for 3 yards", "rush", False, wallclock=now - 30)]
    nba.recent_plays = [Play("b1", "Curry makes layup", "shot", True, wallclock=now - 10),
                        Play("b2", "Curry steals the ball", "turnover", False, wallclock=now - 5)]
    big = e.snapshot()["big_plays"]
    assert [x["play_id"] for x in big] == ["b2", "t1"]   # a basket isn't a big play; a 3-yard run isn't either
    assert big[1]["matchup"] == nfl.matchup and big[1]["kind"] == "td"


def test_one_switch_per_game(tmp_path):
    asyncio.run(_test_one_switch_per_game(tmp_path))


async def _test_one_switch_per_game(tmp_path):
    e = _engine(tmp_path)
    e.decide()
    nba = [gid for gid, g in e.merger.games.items() if g.league == League.NBA and g.phase == Phase.LIVE]
    a, b = nba[0], nba[1]
    item = lambda gid: next(g for g in e.snapshot()["games"] if g["id"] == gid)
    assert item(a)["auto_on"] and e.snapshot()["autopilot"]["everything"]
    # nothing picked: turning one off skips just that game
    assert e.action("auto", game_id=a, value=False)[0]
    assert not item(a)["auto_on"] and item(b)["auto_on"] and a in e.decider.user.muted
    assert e.action("auto", game_id=a, value=True)[1].startswith("Auto can switch to")
    assert item(a)["auto_on"] and a not in e.decider.user.muted
    # None, then turn on just one: Auto only goes there
    e.action("auto_none")
    assert not any(item(x)["auto_on"] for x in nba)
    e.action("auto", game_id=b, value=True)
    assert item(b)["auto_on"] and not item(a)["auto_on"]
    e.decide()
    assert e.decider.current == b
    # the star: Must watch also turns Auto on
    e.action("must", game_id=a, value=True)
    assert item(a)["auto_on"] and item(a)["boosted"]
    e.action("auto", game_id=a, value=False)
    assert not item(a)["boosted"]
    # with a group picked, a game outside it is added one by one
    e.action("auto_all")
    e.cfg.update({"autopilot": {"groups": ["nfl"]}})
    assert not item(a)["auto_on"]
    e.action("auto", game_id=a, value=True)
    assert item(a)["auto_on"] and a in e.decider.user.only
    v = e.snapshot()["autopilot"]
    assert v["live_on"] >= 1 and not v["everything"]
    e.action("auto_all")
    assert e.cfg.get("autopilot.groups") == [] and item(b)["auto_on"]


def test_ask_before_adding_a_game_that_just_started(tmp_path):
    asyncio.run(_test_ask(tmp_path))


async def _test_ask(tmp_path):
    import time as _t
    e = _engine(tmp_path)
    nba = [gid for gid, g in e.merger.games.items() if g.league == League.NBA and g.phase == Phase.LIVE]
    mine = e.merger.games[nba[0]]
    e.cfg.update({"teams": {"nba": [mine.home.abbr]}, "autopilot": {"groups": ["nfl"]}})
    for gid in nba:
        e.merger.games[gid].start_time = _t.time() - 120
    e.decide()
    s = e.snapshot()["suggest"]
    assert [x["game_id"] for x in s] == [nba[0]] and s[0]["why"] == "you follow this team"
    e.action("suggest_dismiss", game_id=nba[0])
    assert e.snapshot()["suggest"] == []
    # an old game isn't "just started", and adding it answers the prompt
    e.suggest_seen.clear()
    e.live_since[nba[0]] = _t.time() - 3600
    assert e.snapshot()["suggest"] == []
    e.live_since[nba[0]] = _t.time() - 60
    e.action("auto", game_id=nba[0], value=True)
    assert e.snapshot()["suggest"] == []


def test_only_games_i_pick_starts_at_zero(tmp_path):
    asyncio.run(_test_zero(tmp_path))


async def _test_zero(tmp_path):
    e = _engine(tmp_path)
    e.decide()
    live = {gid: g for gid, g in e.merger.games.items() if g.phase == Phase.LIVE}
    nba = [gid for gid, g in live.items() if g.league == League.NBA]
    nfl = [gid for gid, g in e.merger.games.items() if g.league != League.NBA and g.phase != Phase.POST]   # games in other leagues
    assert nba and nfl
    item = lambda gid: next(g for g in e.snapshot()["games"] if g["id"] == gid)
    e.action("auto_none")
    v = e.snapshot()["autopilot"]
    assert v["picked"] and not v["everything"] and v["live_on"] == 0
    assert not any(e.auto_on(gid) for gid in e.merger.games)
    e.decide()
    assert e.decider.current is None or not e.auto_on(e.decider.current)
    # a whole league at once (a group): just those games
    e.cfg.update({"autopilot": {"groups": ["nba"], "picked": True}})
    assert all(item(x)["auto_on"] for x in nba) and not any(item(x)["auto_on"] for x in nfl)
    # the group goes off again: back to zero, not "every game"
    e.cfg.update({"autopilot": {"groups": []}})
    assert not any(e.auto_on(gid) for gid in live)
    # one game picked by hand
    e.action("auto", game_id=nfl[0], value=True)
    assert item(nfl[0])["auto_on"] and not item(nba[0])["auto_on"]
    # Every game: the flag goes away
    e.action("auto_all")
    assert e.cfg.get("autopilot.picked") is False and all(e.auto_on(gid) for gid in live)
