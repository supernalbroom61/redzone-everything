from fastapi.testclient import TestClient

from redzone.channels import PRETTY, ChannelMap, known_key
from redzone.models import GameState, League, Team

CODE = "https://tv.youtube.com/watch/AbCdEfGhIjK?vp=0gEEEgIwAQ%3D%3D"


def _game(broadcasts):
    g = GameState(game_id="g1", league=League.NBA, home=Team("CHA", "Hornets"), away=Team("BOS", "Celtics"))
    g.broadcasts = broadcasts
    return g


def test_known_key_reads_channel_names_out_of_guide_text():
    assert known_key("ESPN2 · College Basketball") == "espn2"
    assert known_key("FOX Sports 1 · Live") == "fs1"
    assert known_key("CBS Sports Network") == "cbssn"
    assert known_key("Hallmark Channel") is None


def test_a_channel_you_add_is_where_its_games_go(tmp_path):
    ch = ChannelMap(tmp_path / "ch.json")
    key = ch.add_custom("FanDuel SN SE", CODE)
    assert key == "c-fanduel-sn-se" and ch.codes[key] == "AbCdEfGhIjK"
    w = ch.where(_game(["FanDuel SN SE"]))
    assert w.target == f"youtubetv:{key}" and w.tunable
    again = ChannelMap(tmp_path / "ch.json")           # kept across restarts
    assert again.custom[key] == "FanDuel SN SE"
    again.remove(key)
    assert key not in again.codes and key not in again.custom
    PRETTY.pop(key, None)


def test_adding_a_listed_channel_by_name_fills_that_channel(tmp_path):
    ch = ChannelMap(tmp_path / "ch.json")
    assert ch.add_custom("TNT", CODE) == "tnt" and not ch.custom


def test_import_matches_guide_links_and_saves_only_the_ones_you_keep(tmp_path):
    from redzone.config import Config
    from redzone.engine import Engine
    from redzone.store import Store
    from redzone.web.server import build_app
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "rz.db"))
    e.channels = ChannelMap(tmp_path / "ch.json")
    c = TestClient(build_app(e))
    items = [{"code": "Espn2000001", "text": "ESPN2 · NBA"}, {"code": "Tnt00000001", "text": "TNT"},
             {"code": "Hall0000001", "text": "Hallmark"}, {"code": "Espn2000002", "text": "ESPN2 · later"}]
    r = c.post("/api/channels/import", json={"items": items}).json()
    assert {f["key"]: f["code"] for f in r["found"]} == {"espn2": "Espn2000001", "tnt": "Tnt00000001"}
    assert r["missed"] == ["Hallmark"]
    r = c.post("/api/channels/import", json={"items": items, "save": True, "keys": ["espn2"]}).json()
    assert r["ok"] and e.channels.codes == {"espn2": "Espn2000001"}
    v = c.get("/api/channels").json()
    assert "prime" in v and any(x["key"] == "espn2" and x["code"] for x in v["channels"])
    assert c.post("/api/remote", json={"key": "ok"}).json() == {"ok": False, "message": "No TV connected"}
    assert c.post("/api/remote", json={"key": "rm -rf"}).json()["ok"] is False


def test_save_samsung_from_the_phone_keeps_what_earlier_tests_found(tmp_path):
    import json
    from redzone.tvsetup import save_samsung
    dev = tmp_path / "devices.json"
    dev.write_text(json.dumps({"sticks": [{"kind": "samsung", "host": "10.0.0.5", "deeplink": {"youtubetv": "path"},
                                           "dial_origin": "x"}]}))
    e = save_samsung(dev, "10.0.0.5", "TV", "QN55", {"youtubetv": "PvWgqxV3Xa.YouTubeTV"})
    assert e["deeplink"] == {"youtubetv": "path", "prime": "none+rest"} and e["dial_origin"] == "x"
    e2 = save_samsung(dev, "10.0.0.9", "Den TV", "QN65", {})
    assert e2["deeplink"]["youtubetv"] == "v+dial:YouTubeTV" and e2["dial_origin"] == "https://tv.youtube.com"
    assert len(json.loads(dev.read_text())["sticks"]) == 2


def test_tv_test_endpoint_needs_a_tv(tmp_path):
    from redzone.config import Config
    from redzone.engine import Engine
    from redzone.store import Store
    from redzone.web.server import build_app
    e = Engine(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), Store(tmp_path / "rz.db"))
    c = TestClient(build_app(e))
    assert c.post("/api/tv/test", json={"target": "prime:prime"}).json()["ok"] is False
    assert c.post("/api/tv/pair", json={"ip": "8.8.8.8"}).json()["ok"] is False
    assert c.get("/api/tv").json()["ok"] is True
