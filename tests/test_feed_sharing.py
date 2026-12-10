"""Cloud groundwork: many viewers share one feed, and nothing one viewer follows leaks into another's."""
import json
from pathlib import Path

from redzone import fantasy
from redzone.config import Config
from redzone.engine import Engine
from redzone.models import League
from redzone.sources import espn
from redzone.store import Store

FIX = Path(__file__).parent / "fixtures"


def _viewer(tmp_path, name, feed):
    home = tmp_path / name
    home.mkdir()
    cfg = Config(user_path=home / "config.yaml", history_dir=home / "hist")
    return Engine(cfg, Store(home / "rz.db"), feed=feed, home=home, mac=False)


def test_viewers_share_games_but_not_follows(tmp_path):
    feed = Engine(Config(user_path=tmp_path / "f.yaml", history_dir=tmp_path / "fh"), Store(tmp_path / "f.db"),
                  mac=False)
    d = json.loads((FIX / "espn_nfl_summary_401772894.json").read_text())
    plays = espn.flatten_plays(League.NFL, d)
    i = next(i for i, p in enumerate(plays) if "D.Adams" in (p.get("text") or "") and "TOUCHDOWN" in p["text"])
    a, b = _viewer(tmp_path, "a", feed), _viewer(tmp_path, "b", feed)
    a.fantasy_leagues = [fantasy.Matchup(me="A", key="sleeper:1", starters=[
        fantasy.Starter("Davante Adams", "WR", "LAR", True, "16800")])]
    assert a.merger is b.merger is feed.merger
    for upto in (i - 1, i):   # the TD arrives on the second poll (the first poll's history is skipped)
        g = espn.parse_summary(League.NFL, d, upto=upto)
        g.phase = g.phase.LIVE
        feed.merger.games[g.game_id] = g
        a.observe()
        b.observe()
    ev_a = [e for e in a.decider.timelines[g.game_id].events if e.follow]
    ev_b = [e for e in b.decider.timelines[g.game_id].events if e.follow]
    assert [e.follow for e in ev_a] == ["your WR Adams: TD"]
    assert ev_b == []
    assert not any(p.follow for p in feed.merger.games[g.game_id].recent_plays)   # shared plays untouched
    assert a.fantasy_feed and not b.fantasy_feed


def test_viewer_files_are_separate(tmp_path):
    feed = Engine(Config(user_path=tmp_path / "f.yaml", history_dir=tmp_path / "fh"), Store(tmp_path / "f.db"),
                  mac=False)
    a, b = _viewer(tmp_path, "a", feed), _viewer(tmp_path, "b", feed)
    a.cfg.update({"teams": {"nfl": ["DAL"]}})
    assert a.cfg.get("teams.nfl") == ["DAL"] and b.cfg.get("teams.nfl") != ["DAL"]
    assert a.control.devices_path == tmp_path / "a" / "devices.json"


def test_inactive_plan_blocks_tv_control(tmp_path):
    feed = Engine(Config(user_path=tmp_path / "f.yaml", history_dir=tmp_path / "fh"), Store(tmp_path / "f.db"),
                  mac=False)
    a = _viewer(tmp_path, "a", feed)
    a.cfg.update({"mode": {"dry_run": False}})

    class Fake:
        controllable, host, kind = True, "x", "relay"
    a.control.attach(Fake())
    assert a.control.live_control
    a.control.allowed = lambda: False
    assert not a.control.live_control
