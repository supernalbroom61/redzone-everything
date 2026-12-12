"""Several games at once, run like a production: every way in, every new lineup and every way out happens under
Pulse's cover; the cover lifts only once the boxes really show; a failed build backs out under the cover to the
game that was on; one owner of the TV at a time (no one-game switches or replays while Multiview is up, except
an urgent or score cut, which ends it under its own cover); no ping-pong; labels only on boxes read after the
move; no side clips while it's up.

The real Engine, Controller, Multiview and Navigator drive the pretend YouTube TV of tests/fake_multiview.py."""
import asyncio
import time

from redzone.config import Config
from redzone.decider.decider import Candidate, Decision, State
from redzone.engine import Engine
from redzone.firstnight import PRESET
from redzone.multiview import Director, Seat
from redzone.store import Store
from redzone.tuners.tuners import TuneResult
from tests.fake_multiview import FakeMvStick
from tests.test_multiview import Cfg, Clock, Sc, games4


def run(coro):
    return asyncio.run(coro)


def _engine(tmp_path, st, n=3, **mv):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"mode": {"dry_run": False}, "remote": {"heads_up_s": 0},
                "multiview": {"enabled": True, "settle_s": 0, "enter_confirm_s": 0, "min_single_s": 0, **mv}})
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.control.sticks = [st]
    gs = games4()[:n]
    for g in gs:
        g.home.score, g.away.score = 14, 13
        e.merger.games[g.game_id] = g
        e.where[g.game_id] = type("W", (), {"target": f"youtubetv:ch{g.game_id}", "tunable": True})()

    async def tune(stick, target, back, game=None):
        await st.view(f"https://tv.youtube.com/watch/{target}", "yttv")
        return TuneResult(True, target, 0.1, [], "")
    e.control._tune = tune
    e.safe_to_leave = lambda gid: True
    return e, gs


def cands(gs, hot=("0", "1"), **kw):
    return {g.game_id: Candidate(Sc(**kw) if g.game_id in hot else Sc(score=10, closeness=0.1),
                                 f"youtubetv:ch{g.game_id}") for g in gs}


def on_game(e, st, gid):
    """The TV plays one game, as after a normal cut."""
    st.screen, st.playing, st.now = "player", True, int(gid)
    e.control.on_target, e.control.on_game = f"youtubetv:ch{gid}", gid
    e.decider.current = gid


async def settle(e, most=200):
    for _ in range(most):
        await asyncio.sleep(0.01)
        if not e.multiview.busy and (e.control._task is None or e.control._task.done()):
            return
    raise AssertionError("never settled")


def covered_moves(st, since=0):
    return [m for m in st.tv_moves()[since:]]


# ---------------------------------------------------------------- in, under the cover

def test_going_in_happens_under_the_cover_and_it_lifts_only_once_the_boxes_show(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    on_game(e, st, "1")

    async def go():
        assert e.multiview.tick(cands(gs))
        await settle(e)
    run(go())
    assert st.screen == "multi" and e.multiview.director.mode == "multi"
    moves = st.tv_moves()
    assert moves and all(m[3] for m in moves), moves          # every press behind the cover
    assert not [m for m in moves if m[0] == "view"]           # the game on screen goes first: no second tune
    assert [g.game_id for g in st.in_mv][0] == "1"
    covers = [x for x in st.log if x[0] == "cover"]
    assert covers[0][1] is True and covers[-1] == ("cover", False, "multi")   # lifted with the boxes up
    card = next(f for k, f in st.labels if k == "bumper" and f.get("icon") == "grid")
    assert card["cells"] == 2 and len(card["games"]) == 2 and card["title"] == ""    # a grid and chips, no words
    labels = [x for x in st.log if x[0] == "labels"]
    assert labels and all(x[2] == "multi" and not x[3] for x in labels)   # only on real boxes, cover down
    assert all("line" not in b for b in labels[-1][1])
    assert e.decider.current == e.multiview.director.audio     # the game you hear counts as the one on screen


def test_entering_waits_for_a_safe_moment_in_the_game_on_screen_and_gives_up_cleanly(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st, safe_wait_s=1)
    on_game(e, st, "2")
    e.safe_to_leave = lambda gid: False          # a play is on screen the whole time

    async def go():
        e.multiview.tick(cands(gs))
        await settle(e)
    run(go())
    d = e.multiview.director
    assert d.mode == "single" and d.cooldown_until == 0      # called off, not a failure: no back-off
    assert st.log == [] and st.screen == "player"            # nothing at all happened on the TV
    assert not d._changes                                    # and it doesn't count against the pacing


def test_a_failed_build_backs_out_under_the_cover_to_the_game_that_was_on(tmp_path):
    st = FakeMvStick(games4(), offered=False)                # YouTube TV offers no Multiview here
    e, gs = _engine(tmp_path, st)
    on_game(e, st, "2")                                      # watching a game that isn't in the lineup

    async def go():
        e.multiview.tick(cands(gs))
        await settle(e)
    run(go())
    d = e.multiview.director
    assert d.mode == "single" and d.cooldown_until > time.time() and "Multiview" in d.note
    moves = st.tv_moves()
    assert all(m[3] for m in moves), moves                   # the panel and the tunes: all behind the cover
    assert st.views[-1].endswith("youtubetv:ch2") and st.screen == "player"     # back on the game that was on
    assert st.log[-1] == ("cover", False, "player")         # the cover lifts on that game
    assert e.control.on_target == "youtubetv:ch2" and e.decider.current == "2"


def test_watch_that_never_shows_the_boxes_isnt_taken_for_multiview(tmp_path):
    st = FakeMvStick(games4(), watch_fails=True)
    e, gs = _engine(tmp_path, st, max_reads=4)
    on_game(e, st, "0")

    async def go():
        e.multiview.tick(cands(gs))
        await settle(e)
    run(go())
    assert e.multiview.director.mode == "single" and st.screen == "player"
    assert all(m[3] for m in st.tv_moves())
    assert "KEYCODE_BACK" in st.keys and e.decider.current == "0"
    assert not [x for x in st.log if x[0] == "labels"]


# ---------------------------------------------------------------- one owner of the TV

def _in_multiview(e, st, gs, games=("0", "1")):
    st.screen, st.in_mv, st.playing = "multi", [g for g in gs if g.game_id in games], True
    d = e.multiview.director
    d.mode, d.games, d.audio, d.since = "multi", tuple(games), games[0], time.time() - 100
    e.control.on_target = e.control.on_game = None
    e.decider.now_showing(games[0])


def test_while_multiview_is_up_auto_doesnt_switch_or_replay(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    _in_multiview(e, st, gs)
    dec = e.decider
    before = dec.current
    dec._commit("2", kind="better")                          # the one-game Auto wants another game
    d = Decision(time.time(), "switch", "2", "better game", State.WATCHING, kind="better")
    out, prep = e._multiview_holds(d, before, cands(gs))
    assert out.action == "stay" and prep is None
    assert dec.current == before and "2" not in [h[1] for h in dec.history]    # taken back, never decided


def test_an_urgent_cut_elsewhere_ends_multiview_under_its_own_cover(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    _in_multiview(e, st, gs)
    dec = e.decider
    c = cands(gs)

    async def go():
        before = dec.current
        dec._commit("2", kind="score_cut")
        d = Decision(time.time(), "switch", "2", "TD coming", State.WATCHING, kind="score_cut", urgency="cut")
        out, prep = e._multiview_holds(d, before, c)
        assert out is d and prep is not None
        assert e.multiview.director.mode == "single"
        n = len(st.log)
        e._act(d, before, c, prep=prep)
        await settle(e)
        return n
    n = run(go())
    moves = [m for m in st.log[n:] if m[0] in ("key", "view")]
    assert [m[1] for m in moves] == ["KEYCODE_BACK", "https://tv.youtube.com/watch/youtubetv:ch2"]
    assert all(m[3] for m in moves)                           # Back out of Multiview and the tune: covered
    assert st.screen == "player" and e.control.on_target == "youtubetv:ch2"
    assert st.log[-1][0] == "cover" and st.log[-1][1] is False


def test_an_urgent_moment_in_a_box_gets_the_sound_instead_of_leaving(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    _in_multiview(e, st, gs)
    dec = e.decider

    async def go():
        before = dec.current
        dec._commit("1", kind="chase")
        d = Decision(time.time(), "switch", "1", "big snap", State.WATCHING, kind="chase", urgency="urgent")
        out, prep = e._multiview_holds(d, before, cands(gs))
        assert out.action == "stay" and prep is None
        await settle(e)
    run(go())
    assert e.multiview.director.mode == "multi" and e.multiview.director.audio == "1"
    assert st.screen == "multi" and st.focus == 1 and e.decider.current == "1"
    last = [x for x in st.log if x[0] == "labels"][-1][1]
    assert [b["audio"] for b in last] == [False, True]        # the focus mark moved with the sound


def test_leaving_for_crunch_time_is_one_covered_cut_to_that_game(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    _in_multiview(e, st, gs)
    c = cands(gs)
    c["1"] = Candidate(Sc(crunch=True), "youtubetv:ch1")

    async def go():
        n = len(st.log)
        assert e.multiview.tick(c)                            # busy leaving: the one-game Auto waits
        await settle(e)
        return n
    n = run(go())
    moves = [m for m in st.log[n:] if m[0] in ("key", "view")]
    assert moves and all(m[3] for m in moves)
    assert moves[0][1] == "KEYCODE_BACK" and moves[-1][1].endswith("ch1")
    assert st.screen == "player" and e.decider.current == "1" and e.control.on_target == "youtubetv:ch1"
    assert e.multiview.director.mode == "single"


def test_no_going_in_while_a_one_game_cut_or_replay_is_on(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st, min_single_s=60)
    on_game(e, st, "0")
    e.decider.history.append((time.time() - 5, "0", "better"))     # Auto cut to this game 5 s ago
    assert not e.multiview.tick(cands(gs)) and e.multiview.director.mode == "single"
    e.decider.history.append((time.time() - 100, "0", "better"))
    e.decider.replaying = object()                                 # a replay is on
    assert not e.multiview.tick(cands(gs))
    e.decider.replaying = None
    e.tv.pending = {"game_id": "1"}                                # a heads-up is counting down
    assert not e.multiview.tick(cands(gs))


# ---------------------------------------------------------------- no ping-pong

def test_no_ping_pong_when_the_games_flicker_in_and_out_of_being_worth_a_box():
    clk = Clock()
    d = Director(Cfg(), clk)
    d.since = -1e9
    hot = [Seat("a", 60, close=True), Seat("b", 58, close=True)]
    cold = [Seat("a", 60, close=True), Seat("b", 10, close=False)]
    kinds = []
    for i in range(600):                     # ten minutes, the second game flickering every 25 s
        clk.tick(1)
        a = d.step(hot if (i // 25) % 2 == 0 else cold)
        if a:
            kinds.append((clk.t, a.kind))
    ins = [t for t, k in kinds if k == "open"]
    outs = [t for t, k in kinds if k == "exit"]
    assert len(ins) + len(outs) <= 6                          # a few clean changes, not one every 25 s
    for t_out in outs:                                        # out for at least min_single_s before back in
        later = [t for t in ins if t > t_out]
        assert not later or later[0] - t_out >= 60
    for t_in in ins:                                          # in for at least min_multi_s before out
        later = [t for t in outs if t > t_in]
        assert not later or later[0] - t_in >= 90


def test_after_an_urgent_hand_over_multiview_doesnt_come_straight_back():
    clk = Clock()
    d = Director(Cfg(), clk)
    d.since = -1e9
    ss = [Seat("a", 60, close=True), Seat("b", 58, close=True)]
    clk.tick(1)
    d.step(ss)
    for _ in range(25):
        clk.tick(1)
        d.step(ss)
    assert d.mode == "multi" and d.hand_over("TD elsewhere") and d.mode == "single"
    acts = []
    for _ in range(59):
        clk.tick(1)
        a = d.step(ss)
        acts += [a] if a else []
    assert acts == []                                          # at least min_single_s on the one game first


# ---------------------------------------------------------------- labels and clips

def test_a_label_refresh_queued_before_a_new_lineup_never_lands_on_the_new_boxes(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st, n=4)
    _in_multiview(e, st, gs, games=("0", "1"))
    mv = e.multiview

    async def go():
        mv._labels(force=True)                                # a refresh for the two old boxes is queued...
        mv.director.games = ("0", "1", "2")                   # ...and a new lineup starts before it's sent
        from redzone.multiview import Action
        mv._do(Action("rebuild", ("0", "1", "2"), audio="0", reason="new lineup"), "0")
        await settle(e)
    run(go())
    labels = [x for x in st.log if x[0] == "labels"]
    assert labels and all(len(x[1]) == 3 for x in labels), [len(x[1]) for x in labels]
    assert all(x[2] == "multi" and not x[3] for x in labels)
    assert all(m[3] for m in st.tv_moves())                   # leaving the old boxes and building: covered


class ClipStick(FakeMvStick):
    clips = True

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.stopped = []

    async def clip_state(self):
        return {"id": "c-1", "state": "playing"}

    async def clip_stop(self, id, exit="slide"):
        self.stopped.append(id)
        return True


def test_no_side_clips_while_several_games_are_up(tmp_path):
    st = ClipStick(games4())
    e, gs = _engine(tmp_path, st)
    on_game(e, st, "0")
    assert e.multiview.clips_ok()

    async def go():
        e.multiview.tick(cands(gs))
        assert not e.multiview.clips_ok()                     # not even while it's being built
        await settle(e)
    run(go())
    assert st.stopped == ["c-1"] and not e.multiview.clips_ok()


def test_multiview_stays_opt_in_and_off_on_the_first_night(tmp_path):
    assert Config(user_path=tmp_path / "x.yaml", history_dir=tmp_path / "h").get("multiview.enabled") is False
    assert PRESET["multiview"]["enabled"] is False


def test_a_replay_decided_while_multiview_is_up_goes_back_in_the_queue(tmp_path):
    from redzone.decider.decider import Missed
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    _in_multiview(e, st, gs)
    dec = e.decider
    before = dec.current
    c = cands(gs)
    m = Missed("2", "p1", "TD", "td", time.time() - 30, 80)
    dec._start_replay(m, c, time.time())
    d = Decision(time.time(), "replay", "2", "replay: TD", State.REPLAY, kind="replay", replay=m)
    out, prep = e._multiview_holds(d, before, c)
    assert out.action == "stay" and prep is None
    assert dec.replaying is None and m in dec.queue and not m.replayed and dec.current == before


def test_the_whole_decide_loop_an_urgent_cut_during_multiview(tmp_path):
    """Through Engine.decide(): Multiview is up, the decider calls a score cut to a game outside the boxes."""
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    _in_multiview(e, st, gs)
    from redzone.channels import Where
    e.channels.where = lambda g, **kw: Where(f"youtubetv:ch{g.game_id}", "YouTube TV", "sure", True)
    e.channel_ok = lambda t: True
    dec = e.decider

    def cut(cands, rz=None):
        before = dec.current
        dec._commit("2", kind="score_cut")
        return Decision(time.time(), "switch", "2", "TD about to air", State.WATCHING, kind="score_cut",
                        urgency="cut")
    dec.decide = cut

    async def go():
        n = len(st.log)
        e.decide()
        await settle(e)
        return n
    n = run(go())
    moves = [m for m in st.log[n:] if m[0] in ("key", "view")]
    assert moves and all(m[3] for m in moves), moves
    assert moves[0][1] == "KEYCODE_BACK" and moves[-1][1].endswith("ch2")
    assert e.multiview.director.mode == "single" and st.screen == "player"
    assert e.control.on_target == "youtubetv:ch2"
