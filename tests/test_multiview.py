"""Several games at once: the director's rules, YouTube TV's Multiview driven by reading the screen, the labels
over the boxes, the Samsung's blind route, and the engine handing the TV over and back.

All of it runs against fakes (tests/fake_multiview.py: made-up screens, not dumps of the real app)."""
import asyncio
import json
import time

import httpx

from redzone import multiview as mv
from redzone.config import Config
from redzone.decider.decider import Candidate
from redzone.engine import Engine
from redzone.models import League, Phase, Situation, Stoppage, Team, GameState
from redzone.multiview import LAYOUTS, Action, Director, Seat
from redzone.store import Store
from redzone.tuners import samsung_multiview, yttv_multiview as ym
from redzone.tuners.agent import AgentStick
from redzone.tuners.screen_nav import parse_ui
from redzone.tuners.tuners import TuneResult
from tests.conftest import nfl
from tests.fake_multiview import FakeMvStick

R, L, U, D = "KEYCODE_DPAD_RIGHT", "KEYCODE_DPAD_LEFT", "KEYCODE_DPAD_UP", "KEYCODE_DPAD_DOWN"


def run(coro):
    return asyncio.run(coro)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def tick(self, s):
        self.t += s


class Cfg:
    def __init__(self, **kw):
        self.d = {f"multiview.{k}": v for k, v in kw.items()}

    def get(self, k, default=None):
        return self.d.get(k, default)


def director(**kw):
    clk = Clock()
    d = Director(Cfg(**kw), clk)
    d.since = -1e9                   # long enough on one game already
    return d, clk


def seats(*specs):
    """("a", 60), ("b", 55, "red zone"), ("c", 40, "", True) -> Seats (gid, score, threat, crunch)."""
    out = []
    for s in specs:
        gid, score, *rest = s
        t = rest[0] if rest else ""
        crunch = rest[1] if len(rest) > 1 else False
        out.append(Seat(gid, score, close=True, threat=t, crunch=crunch))
    return out


def held(d, clk, ss, seconds, step=1.0):
    """Step the director every `step` seconds for `seconds`; the actions it took."""
    acts = []
    for _ in range(int(seconds / step)):
        clk.tick(step)
        a = d.step(ss)
        if a:
            acts.append(a)
    return acts


# ---------------------------------------------------------------- when to share the screen

def test_two_close_games_open_multiview_only_once_it_holds():
    d, clk = director()
    ss = seats(("a", 60), ("b", 55))
    assert held(d, clk, ss, 15) == []                     # not yet: the reason must hold 20 s
    acts = held(d, clk, ss, 10)
    assert [a.kind for a in acts] == ["open"]
    assert acts[0].games == ("a", "b") and acts[0].audio == "a" and d.mode == "multi"


def test_a_blip_resets_the_wait():
    d, clk = director()
    held(d, clk, seats(("a", 60), ("b", 55)), 15)
    clk.tick(1)
    d.step(seats(("a", 60)))                               # b went quiet for a moment
    assert held(d, clk, seats(("a", 60), ("b", 55)), 15) == []


def test_never_opens_for_one_game_or_dull_games_or_ones_not_on_youtube_tv():
    d, clk = director()
    assert held(d, clk, seats(("a", 60)), 60) == []
    dull = [Seat("a", 20), Seat("b", 25)]
    assert held(d, clk, dull, 60) == []
    elsewhere = [Seat("a", 70, close=True), Seat("b", 70, close=True, ok=False)]
    assert held(d, clk, elsewhere, 60) == []
    decided = [Seat("a", 70, close=True), Seat("b", 70, close=True, garbage=True)]
    assert held(d, clk, decided, 60) == []


def test_crunch_time_and_a_lone_red_zone_stay_one_game():
    d, clk = director()
    assert held(d, clk, seats(("a", 80, "", True), ("b", 55)), 60) == []      # a's finish: one game
    assert held(d, clk, seats(("a", 70, "red zone"), ("b", 55)), 60) == []    # Auto takes the lone threat


def test_two_red_zones_at_once_is_the_best_case_for_it():
    d, clk = director()
    acts = held(d, clk, seats(("a", 70, "red zone"), ("b", 75, "red zone")), 25)
    assert acts[0].kind == "open" and "two scoring chances" in acts[0].reason
    assert acts[0].audio == "b"                            # the hotter one is heard


def test_at_most_four_boxes_best_first():
    d, clk = director()
    acts = held(d, clk, seats(("a", 50), ("b", 90), ("c", 70), ("d", 60), ("e", 80)), 25)
    assert acts[0].games == ("b", "e", "c", "d")


def test_minimum_time_on_one_game_first():
    d, clk = director()
    d.since = clk.t                                        # just switched to a game
    assert held(d, clk, seats(("a", 60), ("b", 55)), 50) == []
    assert [a.kind for a in held(d, clk, seats(("a", 60), ("b", 55)), 15)] == ["open"]


# ---------------------------------------------------------------- which box you hear

def _open(d, clk, ss):
    acts = held(d, clk, ss, 25)
    assert acts and acts[0].kind == "open"
    return acts


def test_audio_moves_only_to_a_clearly_hotter_box_after_its_minimum():
    d, clk = director()
    _open(d, clk, seats(("a", 60), ("b", 55)))
    assert held(d, clk, seats(("a", 60), ("b", 65)), 30) == []        # 5 hotter: not enough
    clk.tick(1)
    a = d.step(seats(("a", 60), ("b", 75)))
    assert a.kind == "audio" and a.audio == "b"
    # and right back? no: b keeps it for its minimum time even if a heats up
    assert held(d, clk, seats(("a", 90), ("b", 75)), 10) == []
    assert [x.audio for x in held(d, clk, seats(("a", 90), ("b", 75)), 10)] == ["a"]


def test_a_scoring_chance_takes_the_sound_quickly_when_both_boxes_are_hot():
    d, clk = director()
    _open(d, clk, seats(("a", 70, "red zone"), ("b", 60, "red zone")))
    clk.tick(5)
    # a's drive stalls, b is still threatening: the sound goes to b within a few seconds
    acts = held(d, clk, seats(("a", 70), ("b", 60, "red zone")), 6)
    assert any(x.kind == "full" and x.full == "b" for x in acts)          # lone threat now: b full screen


# ---------------------------------------------------------------- full screen for the play, then back

def test_lone_scoring_threat_goes_full_screen_and_back_after_it_ends():
    d, clk = director()
    _open(d, clk, seats(("a", 60), ("b", 55)))
    acts = held(d, clk, seats(("a", 60), ("b", 70, "red zone")), 10)
    assert [x.kind for x in acts] == ["full"] and acts[0].full == "b" and d.mode == "full"
    assert held(d, clk, seats(("a", 60), ("b", 70, "red zone")), 30) == []    # the drive goes on: stay
    acts = held(d, clk, seats(("a", 60), ("b", 50)), 11)
    assert acts == []                                      # play's over, but hold a beat for the replay
    acts = held(d, clk, seats(("a", 60), ("b", 50)), 3)
    assert [x.kind for x in acts] == ["back"] and d.mode == "multi"


def test_a_threat_in_another_box_brings_the_boxes_back_with_its_sound():
    d, clk = director()
    _open(d, clk, seats(("a", 60), ("b", 55)))
    held(d, clk, seats(("a", 60), ("b", 70, "red zone")), 10)
    acts = held(d, clk, seats(("a", 65, "red zone"), ("b", 70, "red zone")), 10)
    assert [x.kind for x in acts] == ["back"] and acts[0].audio == "a"


def test_full_screen_can_be_turned_off():
    d, clk = director(full_screen=False)
    _open(d, clk, seats(("a", 60), ("b", 55)))
    acts = held(d, clk, seats(("a", 60), ("b", 70, "red zone")), 10)
    assert all(x.kind == "audio" for x in acts) and acts[0].audio == "b"


# ---------------------------------------------------------------- leaving

def test_crunch_time_leaves_multiview_for_that_game():
    d, clk = director()
    _open(d, clk, seats(("a", 60), ("b", 55)))
    acts = held(d, clk, seats(("a", 60), ("b", 80, "", True)), 16)
    assert [x.kind for x in acts] == ["exit"] and acts[0].games == ("b",) and d.mode == "single"


def test_one_game_left_exits_after_the_minimum_stay_and_only_if_it_holds():
    d, clk = director()
    _open(d, clk, seats(("a", 60), ("b", 55)))
    gone = [Seat("a", 60, close=True)]                     # b ended
    assert held(d, clk, gone, 60) == []                    # 90 s minimum in Multiview
    acts = held(d, clk, gone, 40)
    assert [x.kind for x in acts] == ["exit"]


def test_never_flip_flops_more_than_the_cap():
    d, clk = director(max_changes_5min=3, min_single_s=0, min_multi_s=0, exit_confirm_s=0, enter_confirm_s=0)
    kinds = []
    for i in range(60):
        clk.tick(2)
        a = d.step(seats(("a", 60), ("b", 55)) if i % 2 == 0 else [Seat("a", 60, close=True)])
        if a:
            kinds.append(a.kind)
    assert len(kinds) <= 3


def test_a_failed_open_backs_off():
    d, clk = director()
    _open(d, clk, seats(("a", 60), ("b", 55)))
    d.failed("no Multiview button")
    assert d.mode == "single" and d.note == "no Multiview button"
    assert held(d, clk, seats(("a", 60), ("b", 55)), 300) == []          # 10 minutes off
    assert [a.kind for a in held(d, clk, seats(("a", 60), ("b", 55)), 330)] == ["open"]


def test_a_finished_game_is_replaced_in_a_new_lineup():
    d, clk = director()
    _open(d, clk, seats(("a", 60), ("b", 55)))
    acts = held(d, clk, seats(("a", 60), ("c", 58)), 120)
    rb = [x for x in acts if x.kind == "rebuild"]
    assert rb and rb[0].games == ("a", "c")


# ---------------------------------------------------------------- what counts as a scoring threat

def test_threats_by_sport():
    assert mv.threat(nfl(pos="WSH", down=1, ytg=8)) == "red zone"
    assert mv.threat(nfl(pos="WSH", down=1, ytg=40)) == ""
    soc = GameState(League.SOCCER, "s", Team("ARS"), Team("CHE"), phase=Phase.LIVE,
                    situation=Situation(penalty_for="ARS"))
    assert mv.threat(soc) == "penalty"
    nhl = GameState(League.NHL, "h", Team("NYR"), Team("NJD"), phase=Phase.LIVE, situation=Situation(strength="5v3"))
    assert mv.threat(nhl) == "5-on-3"
    nhl.situation.strength = "5v4"
    assert mv.threat(nhl) == ""
    over = nfl(pos="WSH", down=1, ytg=8)
    over.phase = Phase.POST
    assert mv.threat(over) == "" and mv.threat(None) == ""


# ---------------------------------------------------------------- labels on the boxes

def test_labels_sit_on_each_box_with_a_red_zone_tag_and_the_audio_marker():
    a = nfl("a", home="PHI", away="WSH", hs=27, as_=24, q=3, clock=400, pos="WSH", down=1, ytg=4, gtg=True)
    b = nfl("b", home="KC", away="BUF", hs=10, as_=14, q=3, clock=200)
    boxes = mv.boxes_for(("a", "b"), {"a": a, "b": b}.get, "b")
    assert [(x["x"], x["y"], x["w"], x["h"]) for x in boxes] == [(0.0, 0.25, 0.5, 0.5), (0.5, 0.25, 0.5, 0.5)]
    assert boxes[0]["tag"] == "RED ZONE" and "line" not in boxes[0]        # visual: no sentences on a box
    assert boxes[0]["home"] == "PHI" and boxes[0]["away_score"] == 24      # the score chips
    assert boxes[0]["score"] == "WSH 24 · PHI 27" and boxes[0]["audio"] is False
    assert boxes[1]["audio"] is True and "tag" not in boxes[1] and boxes[1]["meta"] == "Q3 3:20"


def test_labels_follow_the_boxes_read_off_the_screen():
    rects = [(0.0, 0.1, 0.6, 0.6), (0.6, 0.1, 0.4, 0.4)]
    boxes = mv.boxes_for(("a", "b"), lambda g: None, "a", rects)
    assert (boxes[1]["x"], boxes[1]["w"]) == (0.6, 0.4)


def test_stock_layouts_fill_the_screen_without_overlap():
    for n, rects in LAYOUTS.items():
        assert len(rects) == n
        for x, y, w, h in rects:
            assert 0 <= x and 0 <= y and x + w <= 1.001 and y + h <= 1.001


# ---------------------------------------------------------------- moving the highlight (= the sound)

def test_dpad_paths_between_boxes():
    q = LAYOUTS[4]
    assert ym.grid_path(q, 0, 1) == [R]
    assert ym.grid_path(q, 0, 2) == [D]
    assert len(ym.grid_path(q, 0, 3)) == 2
    assert ym.grid_path(q, 3, 0) in ([U, L], [L, U])
    assert ym.grid_path(LAYOUTS[2], 1, 0) == [L]
    three = LAYOUTS[3]
    assert ym.grid_path(three, 0, 1) == [R] and ym.grid_path(three, 1, 2) == [D]
    assert ym.grid_path(three, 2, 0) == [L]
    assert ym.grid_path(three, 0, 2) == [R, D]          # equals: focus search takes the upper box first
    assert ym.grid_path(q, 2, 2) == []


# ---------------------------------------------------------------- opening YouTube TV's Multiview

def games4():
    out = []
    for gid, (an, aa, hn, ha) in enumerate([("Washington Commanders", "WSH", "Philadelphia Eagles", "PHI"),
                                            ("Buffalo Bills", "BUF", "Kansas City Chiefs", "KC"),
                                            ("Green Bay Packers", "GB", "Detroit Lions", "DET"),
                                            ("Dallas Cowboys", "DAL", "New York Giants", "NYG")]):
        g = nfl(str(gid), home=ha, away=aa)
        g.home.name, g.away.name = hn, an
        out.append(g)
    return out


def _tune(st):
    async def tune(target, game):
        await st.view(f"https://tv.youtube.com/watch/{target}", "yttv")
        return TuneResult(True, target, 0.1, [], "")
    return tune


def test_opens_multiview_by_reading_the_screen_and_learns_where_the_boxes_are():
    gs = games4()
    st = FakeMvStick(gs)
    nav = ym.Navigator(settle_s=0)
    pick = [gs[0], gs[2], gs[3]]
    res = run(nav.open(st, pick, ["youtubetv:a", "youtubetv:c", "youtubetv:d"], _tune(st)))
    assert res.ok, res.steps
    assert st.screen == "multi" and [g.game_id for g in st.in_mv] == ["0", "2", "3"]
    assert res.steps[0].startswith("tuned") and "pressed Multiview" in res.steps
    assert res.rects == [(0.0, 1 / 6, 2 / 3, 2 / 3), (2 / 3, 1 / 6, 1 / 3, 1 / 3), (2 / 3, 0.5, 1 / 3, 1 / 3)]
    assert "KEYCODE_BACK" not in st.keys                   # never backed out of anything on the way


def test_no_multiview_button_is_an_honest_failure():
    gs = games4()
    st = FakeMvStick(gs, offered=False)
    res = run(ym.Navigator(settle_s=0).open(st, gs[:2], ["youtubetv:a", "youtubetv:b"], _tune(st)))
    assert not res.ok and "no Multiview button" in res.error


def test_a_game_missing_from_the_builder_backs_out():
    gs = games4()
    st = FakeMvStick(gs[:2])
    res = run(ym.Navigator(settle_s=0).open(st, [gs[0], gs[3]], ["youtubetv:a", "youtubetv:d"], _tune(st)))
    assert not res.ok and "isn't in the Multiview builder" in res.error and st.screen == "player"


def test_without_a_way_to_read_the_screen_it_doesnt_press_blind():
    gs = games4()
    st = FakeMvStick(gs, features=())
    st.kind = "samsung"
    res = run(ym.Navigator(settle_s=0).open(st, gs[:2], ["youtubetv:a", "youtubetv:b"], _tune(st)))
    assert not res.ok and "can't read" in res.error and st.keys == [] and st.views == []


def test_focus_full_screen_and_back():
    gs = games4()
    st = FakeMvStick(gs)
    nav = ym.Navigator(settle_s=0)
    res = run(nav.open(st, gs, ["youtubetv:" + g.game_id for g in gs], _tune(st)))
    assert res.ok and len(res.rects) == 4
    assert run(nav.focus(st, res.rects, 3)) and st.focus == 3          # the box you hear
    assert run(nav.full_screen(st, res.rects, 1)) and st.screen == "full" and st.focus == 1
    assert run(nav.back_to_boxes(st)) and st.screen == "multi"
    assert run(nav.leave(st)) and st.screen == "player"


def test_focus_corrects_itself_when_the_highlight_is_somewhere_else():
    gs = games4()
    st = FakeMvStick(gs)
    nav = ym.Navigator(settle_s=0)
    res = run(nav.open(st, gs, ["youtubetv:" + g.game_id for g in gs], _tune(st)))
    st.focus = 2                                            # someone pressed the remote
    assert run(nav.focus(st, res.rects, 1)) and st.focus == 1


def test_focus_works_blind_from_the_layout_when_the_highlight_cant_be_read():
    gs = games4()
    st = FakeMvStick(gs, show_focus=False, mv_names=False)
    nav = ym.Navigator(settle_s=0)
    st.screen, st.in_mv, st.playing = "multi", gs, True
    nav._reader = st
    assert run(nav.focus(st, LAYOUTS[4], 3)) and st.focus == 3


def test_boxes_reordered_by_the_names_on_them():
    gs = games4()
    st = FakeMvStick(gs)
    st.screen, st.in_mv = "multi", [gs[1], gs[0]]          # YouTube put them the other way round
    nodes = parse_ui(run(st.ui_xml()))
    rects = ym.tiles_from_ui(nodes, 2)
    assert ym.order_by_text(nodes, rects, [gs[0], gs[1]]) == [rects[1], rects[0]]
    assert ym.tiles_from_ui(nodes, 3) is None


# ---------------------------------------------------------------- the Pulse app draws the labels

def test_agent_sends_multiview_labels_and_reads_the_screen():
    calls = []

    def app(req):
        calls.append((req.url.path, json.loads(req.content) if req.content else None))
        if req.url.path == "/ui":
            return httpx.Response(200, json={"ok": True, "xml": "<hierarchy/>"})
        return httpx.Response(200, json={"ok": True})
    st = AgentStick("10.0.0.5", token="T")
    st._client = httpx.AsyncClient(transport=httpx.MockTransport(app), headers={"X-RZ-Token": "T"})
    assert not run(st.multiview_labels([{"x": 0}])) and run(st.ui_xml()) == ""      # older app: nothing sent
    assert calls == []
    st.graphics, st.features = {"multiview"}, {"ui"}
    assert run(st.multiview_labels([{"x": 0.5, "y": 0, "w": 0.5, "h": 0.5, "tag": "RED ZONE", "audio": True,
                                     "junk": {"no": 1}}]))
    assert calls[0] == ("/overlay", {"kind": "multiview", "seconds": 0,
                                     "boxes": [{"x": 0.5, "y": 0, "w": 0.5, "h": 0.5, "tag": "RED ZONE",
                                                "audio": True}]})
    assert run(st.ui_xml()) == "<hierarchy/>"


# ---------------------------------------------------------------- the Samsung's blind route

class FakeTvRemote:
    def __init__(self):
        self.keys = []

    async def key(self, k, times=1):
        self.keys.append(k)
        return True


class FakeCtl:
    def __init__(self, main=None):
        self.main = main
        self.tv = FakeTvRemote()
        self.hidden = None
        self.on_target = self.on_game = "x"


def test_samsung_route_is_off_until_keys_are_tested():
    assert not samsung_multiview.samsung_ready(Cfg())
    ok, why = run(samsung_multiview.run(FakeCtl(), Cfg(), Action("open", ("a", "b")), ["t1", "t2"], [None, None]))
    assert not ok and "aren't set up" in why


def test_samsung_route_presses_the_saved_keys_and_admits_it_cant_do_audio():
    cfg = Cfg(samsung_keys=["KEY_MULTI_VIEW"])
    c = FakeCtl()
    ok, why = run(samsung_multiview.run(c, cfg, Action("open", ("a", "b")), ["t1", "t2"], [None, None]))
    assert ok and c.tv.keys == ["KEY_MULTI_VIEW"] and "blind" in why and c.on_target is None
    ok, why = run(samsung_multiview.run(c, cfg, Action("audio", ("a", "b"), audio="b"), [], []))
    assert not ok and "can't" in why
    assert run(samsung_multiview.close(c, cfg))[0] and c.tv.keys == ["KEY_MULTI_VIEW", "KEY_MULTI_VIEW"]


# ---------------------------------------------------------------- the engine hands the TV over and back

def _engine(tmp_path, stick, enabled=True, dry=False):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"mode": {"dry_run": dry}, "remote": {"heads_up_s": 0},
                "multiview": {"enabled": enabled, "settle_s": 0, "enter_confirm_s": 0, "min_single_s": 0}})
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.control.sticks = [stick]
    gs = games4()[:2]
    for g in gs:
        g.home.score, g.away.score = 14, 13
        e.merger.games[g.game_id] = g
        e.where[g.game_id] = type("W", (), {"target": f"youtubetv:ch{g.game_id}"})()
    return e, gs


class Sc:
    def __init__(self, score=60, closeness=0.9, crunch=False, lock=None):
        self.score, self.closeness, self.crunch, self.lock, self.garbage = score, closeness, crunch, lock, False


def cands_for(gs, **kw):
    return {g.game_id: Candidate(Sc(**kw), f"youtubetv:ch{g.game_id}") for g in gs}


def test_engine_opens_multiview_and_holds_off_the_one_game_switch(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    e.control._tune = lambda stick, target, back, game: _tune(st)(target, game)

    async def go():
        assert e.multiview.tick(cands_for(gs))              # first step: the director opens it
        for _ in range(50):
            await asyncio.sleep(0.01)
            if not e.multiview.busy:
                break
        return e.multiview.tick(cands_for(gs))
    assert run(go())
    assert st.screen == "multi" and e.multiview.director.mode == "multi"
    assert e.control.on_target is None                      # the TV isn't on one target any more
    labels = [b for k, b in st.labels if k == "multiview"]
    assert labels and len(labels[-1]) == 2 and labels[-1][0]["audio"] is True
    assert e.snapshot()["multiview"]["mode"] == "multi"


def test_engine_crunch_time_hands_the_tv_back_to_auto(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    d = e.multiview.director
    d.mode, d.games, d.audio, d.since = "multi", ("0", "1"), "0", time.time() - 100
    e.decider.current = "0"
    e.control.exclusive = lambda work, done=None: done((True, ""))   # the TV part is tested above

    hot = cands_for(gs)
    hot["1"] = Candidate(Sc(crunch=True), "youtubetv:ch1")

    async def go():
        return e.multiview.tick(hot)
    assert not run(go())
    assert d.mode == "single" and e.decider.current == "1"     # straight to the crunch game, under one cover


def test_engine_dry_run_shows_what_it_would_do_without_touching_the_tv(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st, dry=True)
    assert e.multiview.tick(cands_for(gs))
    assert e.multiview.director.mode == "multi" and st.keys == [] and st.views == []


def test_engine_multiview_off_by_default_does_nothing(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st, enabled=False)
    assert not e.multiview.tick(cands_for(gs)) and e.multiview.director.mode == "single"
    assert Config(user_path=tmp_path / "x.yaml", history_dir=tmp_path / "h2").get("multiview.enabled") is False


def test_engine_hands_off_while_you_drive(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    e.decider.user.paused = True
    assert not e.multiview.tick(cands_for(gs)) and e.multiview.director.mode == "single"


def test_engine_needs_youtube_tv_on_a_stick_for_its_route(tmp_path):
    st = FakeMvStick(games4())
    st.packages = {}
    e, gs = _engine(tmp_path, st)
    assert e.multiview.route() == ""
    assert not e.multiview.tick(cands_for(gs))


def test_engine_leaving_presses_back_and_auto_tunes_afresh(tmp_path):
    st = FakeMvStick(games4())
    e, gs = _engine(tmp_path, st)
    st.screen, st.in_mv, st.playing = "multi", gs, True
    d = e.multiview.director
    d.mode, d.games, d.audio, d.since = "multi", ("0", "1"), "0", time.time() - 100
    hot = cands_for(gs)
    hot["1"] = Candidate(Sc(crunch=True), "youtubetv:ch1")

    async def go():
        assert e.multiview.tick(hot)                       # busy leaving: nothing else touches the TV
        e.decider.current = "0"                            # Auto "decided" meanwhile, without the TV
        for _ in range(50):
            await asyncio.sleep(0.01)
            if not e.multiview.busy:
                break
        return e.multiview.tick(hot)
    assert not run(go())
    assert st.screen == "player" and e.decider.current is None and e.control.on_target is None


def test_the_phone_toggle_is_a_checked_setting(tmp_path):
    import pytest
    from redzone.config import ConfigError
    cfg = Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h")
    cfg.update({"multiview": {"enabled": True}})
    assert cfg.get("multiview.enabled") is True
    with pytest.raises(ConfigError):
        cfg.update({"multiview": {"max_games": 6}})
    with pytest.raises(ConfigError):
        cfg.update({"multiview": {"samsung_keys": "KEY_MULTI_VIEW"}})


def test_exclusive_steps_take_turns_with_switches(tmp_path):
    from redzone import control as ctl
    from redzone.channels import ChannelMap
    cfg = Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h")
    c = ctl.Controller(cfg, ChannelMap(tmp_path / "ch.json"))
    got = []

    async def slow():
        await asyncio.sleep(5)
        return True, ""

    async def go():
        c.exclusive(slow, got.append)
        await asyncio.sleep(0.01)
        c.exclusive(lambda: asyncio.sleep(0, result=(True, "second")), got.append)   # the newest wins
        await asyncio.sleep(0.05)
    run(go())
    assert got == [(False, "cancelled"), (True, "second")]
