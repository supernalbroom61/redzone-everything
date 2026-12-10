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
