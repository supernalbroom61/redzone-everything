"""The Follow tab: one list of everything you follow, one search across sports, one toggle."""
import asyncio

import pytest

from redzone import follow
from redzone.config import Config
from redzone.engine import Engine
from redzone.fantasy import fpl
from redzone.store import Store

PD = {"4035": {"name": "Davante Adams", "pos": "WR", "team": "LAR"},
      "4984": {"name": "Terry McLaurin", "pos": "WR", "team": "WAS"}}
TEAMS = {"nfl": [{"id": "28", "abbr": "WSH", "name": "Washington Commanders", "short": "Commanders"}],
         "ncaam": [{"id": "150", "abbr": "DUKE", "name": "Duke Blue Devils", "short": "Duke"}],
         "soccer": [{"id": "359", "abbr": "ARS", "name": "Arsenal", "short": "Arsenal"}]}


def _engine(tmp_path):
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "s.db"),
               home=tmp_path, mac=False)
    e.player_dir = dict(PD)
    e.fpl_dir = {"7": fpl.FplPlayer(id="7", name="Bukayo Saka", web_name="Saka", pos="MID", team="ARS")}

    async def teams():
        return TEAMS

    async def load_fpl_dir():
        return e.fpl_dir

    async def ncaaf_players(q, limit=25):
        return [{"id": "4432", "name": "Diego Pavia", "team": "VAN", "pos": "QB"}] if "pavia".startswith(q[:3]) else []
    e.teams, e.load_fpl_dir, e.ncaaf_players = teams, load_fpl_dir, ncaaf_players
    e.refreshed = 0

    def refresh():
        e.refreshed += 1
    e.refresh_fantasy = refresh
    return e


def test_follow_and_unfollow_every_kind(tmp_path):
    e = _engine(tmp_path)
    assert follow.following(e) == [] or all(x["kind"] == "team" for x in follow.following(e))
    before = len(follow.following(e))
    assert follow.set_follow(e, {"kind": "team", "league": "ncaam", "id": "DUKE", "name": "Duke"}, True) == "Following Duke"
    assert "DUKE" in e.cfg.get("teams.ncaam")
    follow.set_follow(e, {"kind": "player", "league": "nfl", "id": "4984", "name": "Terry McLaurin"}, True)
    assert "4984" in e.cfg.get("fantasy.follow.players") and e.refreshed == 1
    follow.set_follow(e, {"kind": "player", "league": "ncaaf", "id": "4432", "name": "Diego Pavia", "team": "VAN", "pos": "QB"}, True)
    assert e.cfg.get("ncaaf.players")[-1] == "4432|Diego Pavia|VAN|QB"
    follow.set_follow(e, {"kind": "player", "league": "golf", "id": "9478", "name": "Scottie Scheffler"}, True)
    assert "9478|Scottie Scheffler" in e.cfg.get("golf.players")
    mine = follow.following(e)
    assert len(mine) == before + 4
    nfl = next(x for x in mine if x["league"] == "nfl" and x["kind"] == "player")
    assert nfl["name"] == "Terry McLaurin" and "WAS" in nfl["sub"]
    # following twice doesn't duplicate; unfollowing removes it
    follow.set_follow(e, {"kind": "team", "league": "ncaam", "id": "DUKE", "name": "Duke"}, True)
    assert e.cfg.get("teams.ncaam").count("DUKE") == 1
    assert follow.set_follow(e, {"kind": "player", "league": "ncaaf", "id": "4432", "name": "Diego Pavia"}, False) == "Stopped following Diego Pavia"
    assert not any(x.startswith("4432|") for x in e.cfg.get("ncaaf.players") or [])
    with pytest.raises(ValueError):
        follow.set_follow(e, {"kind": "player", "league": "mlb", "id": "1"}, True)
    with pytest.raises(ValueError):
        follow.set_follow(e, {"kind": "team", "league": "nfl", "id": ""}, True)


def test_search_spans_sports_and_marks_what_you_follow(tmp_path):
    e = _engine(tmp_path)
    follow.set_follow(e, {"kind": "team", "league": "nfl", "id": "WSH", "name": "Commanders"}, True)
    r = asyncio.run(follow.search(e, "commanders"))
    assert r[0]["kind"] == "team" and r[0]["id"] == "WSH" and r[0]["following"]
    r = asyncio.run(follow.search(e, "mclaurin"))
    assert [x["name"] for x in r] == ["Terry McLaurin"] and not r[0]["following"]
    r = asyncio.run(follow.search(e, "pavia"))
    assert r and r[0]["league"] == "ncaaf" and r[0]["pos"] == "QB"
    assert asyncio.run(follow.search(e, "d")) == []
    assert any(x["league"] == "soccer" and x["kind"] == "player" for x in asyncio.run(follow.search(e, "saka")))


def test_follow_api_round_trip(tmp_path):
    from fastapi.testclient import TestClient
    from redzone.web.server import build_app
    e = _engine(tmp_path)
    c = TestClient(build_app(e))
    r = c.post("/api/follow", json={"item": {"kind": "team", "league": "nfl", "id": "WSH", "name": "Commanders"}, "on": True}).json()
    assert r["ok"] and r["message"] == "Following Commanders"
    assert any(x["id"] == "WSH" for x in r["following"])
    assert any(x["id"] == "WSH" for x in c.get("/api/follow").json()["following"])
    res = c.get("/api/follow/search", params={"q": "duke"}).json()["results"]
    assert res[0]["name"] == "Duke Blue Devils" and not res[0]["following"]
    bad = c.post("/api/follow", json={"item": {"kind": "player", "league": "mlb", "id": "1"}, "on": True}).json()
    assert bad["ok"] is False
    r = c.post("/api/follow", json={"item": {"kind": "team", "league": "nfl", "id": "WSH", "name": "Commanders"}, "on": False}).json()
    assert not any(x["id"] == "WSH" and x["league"] == "nfl" for x in r["following"])


def test_no_teams_at_first_and_deselect_all(tmp_path):
    e = _engine(tmp_path)
    assert not any(e.cfg.get(f"teams.{lg}") for lg in ("nfl", "nba", "nhl", "mlb"))   # none selected at first
    follow.set_follow(e, {"kind": "team", "league": "nfl", "id": "WSH", "name": "Commanders"}, True)
    follow.set_follow(e, {"kind": "team", "league": "nfl", "id": "KC", "name": "Chiefs"}, True)
    follow.set_follow(e, {"kind": "player", "league": "nfl", "id": "4984", "name": "Terry McLaurin"}, True)
    follow.set_follow(e, {"kind": "team", "league": "ncaam", "id": "DUKE", "name": "Duke"}, True)
    follow.set_follow(e, {"kind": "team", "league": "nba", "id": "GS", "name": "Warriors"}, True)
    follow.clear(e, ["nfl"])
    assert e.cfg.get("teams.nfl") == [] and e.cfg.get("fantasy.follow.players") == []
    assert e.cfg.get("teams.nba") == ["GS"]   # other sports untouched
    follow.clear(e, ["ncaa"])
    assert e.cfg.get("teams.ncaam") == []
    with pytest.raises(ValueError):
        follow.clear(e, ["darts"])
