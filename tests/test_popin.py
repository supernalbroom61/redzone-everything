"""Pop-ins: a big play elsewhere while your game is in its finish goes to the phone, not the TV."""
import asyncio
import time

from redzone.config import Config
from redzone.decider.decider import Missed
from redzone.engine import Engine
from redzone.highlights import Clip
from redzone.models import GameState, League, Phase, Team
from redzone.scoring.engine import Scored
from redzone.store import Store


def scored(gid, lock=None, crunch=False):
    return Scored(gid, League.NFL, 80, 80, 80, 0, 0, "", [], False, lock, None, 0.5, crunch=crunch)


def engine(tmp_path, lock="final two minutes", mode=None):
    cfg = Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h")
    if mode:
        cfg.update({"popin": {"mode": mode}})
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    for gid, h, a in (("main", "KC", "BUF"), ("other", "PHI", "WSH")):
        e.merger.games[gid] = GameState(league=League.NFL, game_id=gid, home=Team(h, h), away=Team(a, a), phase=Phase.LIVE)
    e.decider.current = "main"
    e.scored = {"main": scored("main", lock=lock), "other": scored("other")}
    m = Missed("other", "p9", "Jalen Hurts 40 yd TD run", "td", time.time() - 20, 90)
    e.decider.queue = [m]
    return e, m


def test_a_big_play_during_your_finish_pops_in_once_and_the_clip_arrives(tmp_path):
    async def go():
        e, m = engine(tmp_path)

        async def find(*a):
            return Clip("AbCdEfGhIjK", "Hurts 40-yard TD", time.time(), "rss")
        e.highlights.find = find
        e._check_popins()
        e._check_popins()
        assert len(e.popins) == 1 and e.popins[0]["why"] == "final two minutes" and e.popins[0]["state"] == "finding"
        await asyncio.sleep(0.01)
        assert e.popins[0]["video"] == "AbCdEfGhIjK" and e.popins[0]["state"] == "ready"
        assert e.snapshot()["popins"][0]["id"] == "p9"
    asyncio.new_event_loop().run_until_complete(go())


def test_no_pop_in_when_your_game_is_at_a_break_or_it_is_turned_off(tmp_path):
    e, _ = engine(tmp_path, lock=None)
    e._check_popins()
    assert e.popins == []                      # not protected: the TV just goes to the replay as before
    e2, _ = engine(tmp_path / "b", lock=None, mode="always")
    e2._check_popins()
    assert len(e2.popins) == 1
    e3, _ = engine(tmp_path / "c", mode="off")
    e3._check_popins()
    assert e3.popins == []
    e4, _ = engine(tmp_path / "d", lock=None)
    e4.scored["main"] = scored("main", crunch=True)
    e4._check_popins()
    assert e4.popins[0]["why"] == "crunch time"


def test_got_it_means_the_tv_wont_replay_it_and_close_keeps_the_replay(tmp_path):
    e, m = engine(tmp_path)
    e._check_popins()
    ok, _ = e.action("popin_close", value="p9")
    assert ok and e.popins == [] and m in e.decider.queue
    e2, m2 = engine(tmp_path / "b")
    e2._check_popins()
    ok, msg = e2.action("popin_seen", value="p9")
    assert ok and e2.popins == [] and m2 not in e2.decider.queue and "won't replay" in msg
