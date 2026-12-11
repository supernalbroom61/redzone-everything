"""Finding a live game inside Prime Video on a Fire TV by reading the screen.

The screens in tests/fixtures/prime_ui/ are HAND-MADE in the shape `uiautomator dump` produces (node attributes,
bounds, focus); they are not dumps from the real Prime app. FakePrimeStick moves focus the way Android's D-pad
focus search does (nearest focusable view in that direction) and changes screens on select/back.
"""
import asyncio
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from redzone import control as ctl
from redzone.channels import ChannelMap
from redzone.models import GameState, League, Phase, Team
from redzone.tuners import prime_nav as nav
from redzone.tuners.adb import RunResult, Stick
from redzone.tuners.tuners import TUNERS, PrimeTuner, TuneResult

FIX = Path(__file__).parent / "fixtures" / "prime_ui"
PKG = "com.amazon.firebat"
PLAYING = "__playing__"


def screen(name: str) -> str:
    return (FIX / f"{name}.xml").read_text()


def game(away=("GB", "Packers"), home=("DET", "Lions"), league=League.NFL, gid="401"):
    return GameState(league=league, game_id=gid, home=Team(home[0], home[1]), away=Team(away[0], away[1]),
                     phase=Phase.LIVE, broadcasts=["Prime Video"])


class FakePrimeStick(Stick):
    """A Fire TV running a pretend Prime app. `flow` maps (screen, focused resource-id) -> next screen on select."""

    def __init__(self, start="home", flow=None, back=None, focus=None, playing_before=False, gti_out=""):
        super().__init__("stick:5555", name="Fire TV", os="Fire OS 8")
        self.state = "connected"
        self.packages = {"prime": PKG, "youtubetv": "yttv.pkg"}
        self.flow = flow or {}
        self.back = back or {}
        self.screen = "closed"
        self.start = start
        self.focus: dict[str, str] = dict(focus or {})
        self.keys: list[str] = []
        self.shells: list[str] = []
        self.views: list[str] = []
        self.playing = playing_before
        self.gti_out = gti_out

    # -- the stick's surface the tuner uses --
    async def shell(self, cmd, timeout=8.0):
        self.shells.append(cmd)
        if cmd.startswith("am force-stop"):
            self.screen, self.playing = "closed", False
        elif cmd.startswith("monkey -p"):
            if self.screen == "closed":
                self.screen = self.start
        elif "amzn1.dv.gti" in cmd:
            return RunResult(True, self.gti_out, 0.01)
        return RunResult(True, "Events injected: 1", 0.01)

    async def view(self, url, package):
        self.views.append(url)
        return RunResult(True, "Status: ok", 0.01)

    async def playback(self, package=None):
        return {"state": "playing" if self.playing else "none", "pkg": PKG, "position": 0}

    async def ui_xml(self):
        if self.screen in ("closed", PLAYING):
            return screen("player") if self.screen == PLAYING else ""
        return self._render()

    async def key(self, *codes):
        for c in codes:
            self.keys.append(c)
            self._press(c)

    # -- pretend app --
    def _nodes(self):
        root = ET.fromstring(screen(self.screen).split("?>", 1)[1])
        return root, [el for el in root.iter("node") if el.get("focusable") == "true"]

    def _focused_id(self):
        if self.screen in self.focus:
            return self.focus[self.screen]
        _, fs = self._nodes()
        hit = next((el for el in fs if el.get("focused") == "true"), fs[0] if fs else None)
        return hit.get("resource-id") if hit is not None else ""

    def _render(self):
        root, fs = self._nodes()
        fid = self._focused_id()
        for el in root.iter("node"):
            el.set("focused", "true" if el.get("resource-id") == fid and el in fs else "false")
        return "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>" + ET.tostring(root, encoding="unicode")

    @staticmethod
    def _center(el):
        l, t, r, b = map(int, re.findall(r"-?\d+", el.get("bounds")))
        return (l + r) / 2, (t + b) / 2

    def _press(self, c):
        if self.screen in ("closed", PLAYING):
            return
        if c == "KEYCODE_BACK":
            self.screen = self.back.get(self.screen, self.screen)
            return
        if c == "KEYCODE_DPAD_CENTER":
            nxt = self.flow.get((self.screen, self._focused_id()))
            if nxt == PLAYING:
                self.screen, self.playing = PLAYING, True
            elif nxt:
                self.screen = nxt
            return
        d = {"KEYCODE_DPAD_UP": (0, -1), "KEYCODE_DPAD_DOWN": (0, 1), "KEYCODE_DPAD_LEFT": (-1, 0),
             "KEYCODE_DPAD_RIGHT": (1, 0)}.get(c)
        if not d:
            return
        _, fs = self._nodes()
        cur = next(el for el in fs if el.get("resource-id") == self._focused_id())
        cx, cy = self._center(cur)
        best, best_cost = None, None
        for el in fs:
            if el is cur:
                continue
            x, y = self._center(el)
            along = (x - cx) * d[0] + (y - cy) * d[1]
            if along <= 0:
                continue
            across = abs((y - cy) if d[0] else (x - cx))
            cost = along + 3 * across
            if best_cost is None or cost < best_cost:
                best, best_cost = el, cost
        if best is not None:
            self.focus[self.screen] = best.get("resource-id")


def run(coro):
    return asyncio.run(coro)


FAST = dict(settle_s=0.0, select_wait_s=0.0)


# --- parsing and matching (fixtures) -------------------------------------------------------------------------

def test_parse_ui_reads_text_bounds_and_focus():
    nodes = nav.parse_ui("UI hierchary dumped to: /sdcard/rz_ui.xml\n" + screen("detail"))
    f = nav.focused(nodes)
    assert f is not None and f.rid == "btn_begin" and f.bounds == (480, 600, 940, 680)
    assert "watch live" in nav.screen_text(nodes)
    assert nav.parse_ui("") == [] and nav.parse_ui("ERROR: could not get idle state.") == []


def test_finds_the_game_tile_by_team_names():
    nodes = nav.parse_ui(screen("home"))
    t = nav.find_game_tile(nodes, game())
    assert t is not None and t.rid == "tile_1"
    wiz = nav.find_game_tile(nodes, game(("WSH", "Wizards"), ("ORL", "Magic"), League.NBA))
    assert wiz is not None and wiz.rid == "tile_2"
    # A game that isn't on screen isn't "found" because one team's name appears somewhere.
    assert nav.find_game_tile(nodes, game(("GB", "Packers"), ("CHI", "Bears"))) is None


def test_bare_abbreviations_need_a_live_badge():
    assert nav.match_score("sea min tonight", game(("SEA", "Seahawks"), ("MIN", "Vikings"))) == 0
    assert nav.match_score("LIVE SEA @ MIN", game(("SEA", "Seahawks"), ("MIN", "Vikings"))) > 0
    assert nav.match_score("Red Wings at Panthers", game(("DET", "Red Wings"), ("FLA", "Panthers"), League.NHL)) > 0


def test_logo_only_tile_falls_back_to_the_one_live_brand_tile():
    nodes = nav.parse_ui(screen("home_logo_only"))
    t = nav.find_game_tile(nodes, game())
    assert t is not None and t.rid == "tile_0"


def test_watch_live_button_never_from_beginning_and_badges_arent_buttons():
    b = nav.find_button(nav.parse_ui(screen("detail")))
    assert b is not None and b.rid == "btn_live"
    assert nav.find_button(nav.parse_ui(screen("home"))) is None     # LIVE badges and "Live TV" tab
    nodes = nav.parse_ui(screen("detail"))
    assert nav.step_toward(nodes, b) == "KEYCODE_DPAD_LEFT"
    assert nav.step_toward(nodes, b, {"KEYCODE_DPAD_LEFT"}) is None


# --- the navigator end to end (simulated app) ----------------------------------------------------------------

HOME_FLOW = {("profile_picker", "profile_0"): "home", ("home", "tile_1"): "detail",
             ("detail", "btn_live"): PLAYING, ("home", "nav_sports"): "sports", ("sports", "sp_0"): "detail",
             ("home_no_game", "nav_sports"): "sports", ("home_logo_only", "tile_0"): "detail"}


def test_profile_picker_then_tile_then_watch_live():
    st = FakePrimeStick(start="profile_picker", flow=HOME_FLOW)
    res = run(nav.find_live(st, PKG, game(), **FAST))
    assert res.ok, res
    assert st.playing and st.keys.count("KEYCODE_DPAD_CENTER") == 3          # profile, tile, Watch Live
    assert any("picked the profile" in s for s in res.steps)
    assert any("Watch Live" in s for s in res.steps)
    # From the hero, down lands on the game (nearest tile below); on its page, left off "from beginning".
    assert st.keys == ["KEYCODE_DPAD_CENTER", "KEYCODE_DPAD_DOWN", "KEYCODE_DPAD_CENTER",
                       "KEYCODE_DPAD_LEFT", "KEYCODE_DPAD_CENTER"]


def test_walks_focus_along_a_row():
    # Focus starts on the first movie: up to the row above, then right until it's on the Wizards game.
    st = FakePrimeStick(start="home", flow={("home", "tile_2"): PLAYING}, focus={"home": "movie_0"})
    res = run(nav.find_live(st, PKG, game(("WSH", "Wizards"), ("ORL", "Magic"), League.NBA), **FAST))
    assert res.ok, res
    assert st.keys[-1] == "KEYCODE_DPAD_CENTER" and st.keys.count("KEYCODE_DPAD_RIGHT") >= 1
    assert "KEYCODE_DPAD_UP" in st.keys


def test_not_on_home_opens_the_sports_tab():
    st = FakePrimeStick(start="home_no_game", flow=HOME_FLOW)
    res = run(nav.find_live(st, PKG, game(), **FAST))
    assert res.ok, res
    assert any("'sports' tab" in s for s in res.steps)


def test_closes_prime_first_when_it_is_playing_another_game():
    st = FakePrimeStick(start="home", flow=HOME_FLOW, playing_before=True)
    res = run(nav.find_live(st, PKG, game(), **FAST))
    assert res.ok and st.shells[0] == f"am force-stop {PKG}"
    assert any("selected" in s for s in res.steps)      # it really chose the game; not the old stream


def test_leaves_another_events_page():
    st = FakePrimeStick(start="detail_other_game", flow=HOME_FLOW, back={"detail_other_game": "home"})
    res = run(nav.find_live(st, PKG, game(), **FAST))
    assert res.ok and st.keys[0] == "KEYCODE_BACK"


def test_blackout_is_reported_not_pressed_through():
    st = FakePrimeStick(start="home", flow={("home", "tile_1"): "blackout"})
    res = run(nav.find_live(st, PKG, game(), **FAST))
    assert not res.ok and res.blackout and any("blackout" in s for s in res.steps)


def test_gives_up_when_the_game_isnt_anywhere():
    st = FakePrimeStick(start="home", flow={})
    res = run(nav.find_live(st, PKG, game(("KC", "Chiefs"), ("DEN", "Broncos")), max_scrolls=3, **FAST))
    assert not res.ok and "couldn't find" in res.error
    assert st.keys.count("KEYCODE_DPAD_CENTER") == 2                      # only the Sports and Live TV tabs


def test_unreadable_screen_fails_cleanly():
    class Blind(FakePrimeStick):
        async def ui_xml(self):
            return ""
    res = run(nav.find_live(Blind(), PKG, game(), **FAST))
    assert not res.ok and "uiautomator" in res.error


# --- PrimeTuner + Controller wiring --------------------------------------------------------------------------

@pytest.fixture
def fast_nav(monkeypatch):
    real = nav.find_live

    async def quick(stick, pkg, g, **kw):
        return await real(stick, pkg, g, **{**FAST, **kw})
    monkeypatch.setattr(nav, "find_live", quick)


def test_tuner_without_a_link_finds_the_game_and_learns_its_link(fast_nav):
    gti = "amzn1.dv.gti.0a1b2c3d-1111-2222-3333-444455556666"
    st = FakePrimeStick(start="home", flow=HOME_FLOW, gti_out=gti + "\n")
    res = run(PrimeTuner().tune(st, "prime", "prime:prime", game=game()))
    assert res.ok and res.gti == gti and st.views == []      # no bogus "gti=prime" link sent


def test_tuner_link_that_fails_falls_back_to_the_screen(fast_nav, monkeypatch):
    st = FakePrimeStick(start="home", flow=HOME_FLOW)
    tuner = PrimeTuner()

    async def no(*a, **k):
        return False
    monkeypatch.setattr(tuner, "_confirm", no)
    res = run(tuner.tune(st, "amzn1.dv.gti.dead", "prime:amzn1.dv.gti.dead", game=game()))
    assert res.ok and len(st.views) == 2 and any("didn't play" in s for s in res.steps)


def test_tuner_without_game_or_on_a_tv_that_cant_read_keeps_the_old_behaviour(monkeypatch):
    st = FakePrimeStick(start="home", flow=HOME_FLOW)
    st.kind = "samsung"
    tuner = PrimeTuner()

    async def yes(*a, **k):
        return True
    monkeypatch.setattr(tuner, "_confirm", yes)
    res = run(tuner.tune(st, "prime", "prime:prime", game=game()))
    assert res.ok and st.views == ["https://app.primevideo.com/detail?gti=prime"] and st.keys == ["KEYCODE_WAKEUP"]


def test_controller_passes_the_game_caches_the_link_and_tells_linkless_games_apart(cfg, tmp_path, monkeypatch):
    cfg.update({"mode": {"dry_run": False}})
    ch = ChannelMap(tmp_path / "ch.json")
    c = ctl.Controller(cfg, ch)
    c.sticks = [FakePrimeStick()]
    calls = []

    class Fake:
        async def tune(self, stick, ref, target, game=None):
            calls.append((ref, getattr(game, "game_id", None)))
            return TuneResult(True, target, 0.01, ["playing"], gti="amzn1.dv.gti.feed" if game else "")
    monkeypatch.setitem(ctl.TUNERS, "prime", Fake())
    g1, g2 = game(gid="1"), game(("WSH", "Wizards"), ("ORL", "Magic"), League.NBA, gid="2")
    assert run(c.execute("prime:prime", game=g1)).ok
    assert ch.prime_gti["1"] == "amzn1.dv.gti.feed"
    assert ChannelMap(tmp_path / "ch.json").prime_gti["1"] == "amzn1.dv.gti.feed"   # saved
    out = run(c.execute("prime:prime", game=g2))     # same target string, different game: tune again
    assert out.detail != "already on it" and calls == [("prime", "1"), ("prime", "2")]
    assert run(c.execute("prime:prime", game=g2)).detail == "already on it"


def test_a_fire_tv_stick_makes_linkless_prime_games_tunable(cfg, tmp_path):
    import json
    dev = tmp_path / "devices.json"
    dev.write_text(json.dumps({"sticks": [{"host": "1.2.3.4:5555", "packages": {"prime": PKG}}]}))
    ch = ChannelMap(tmp_path / "ch.json")
    c = ctl.Controller(cfg, ch, devices_path=dev)
    c.load_devices()
    assert ch.prime_bare is True
    w = ch.where(game())
    assert w.target == "prime:prime" and w.tunable


def test_prime_tuner_is_registered():
    assert isinstance(TUNERS["prime"], PrimeTuner)


def test_a_stick_driven_by_the_pulse_app_reads_prime_over_adb_on_the_same_stick(monkeypatch):
    import asyncio
    from redzone.tuners import prime_nav
    import redzone.tuners.adb as adbmod

    class Agent:
        kind, host = "agent", "10.0.0.7"

    made = []

    class FakeAdb:
        kind = "adb"

        def __init__(self, host):
            self.host, self.packages = host, {}
            made.append(host)

        async def connect(self):
            return True

        async def identify(self):
            self.packages = {"prime": "com.amazon.firebat"}

        async def ui_xml(self):
            return ""
    monkeypatch.setattr(adbmod, "Stick", FakeAdb)
    prime_nav._helpers.clear()
    r = asyncio.new_event_loop().run_until_complete(prime_nav.reader_for(Agent()))
    assert r is not None and r.host == "10.0.0.7:5555" and r.packages["prime"] and made == ["10.0.0.7:5555"]

    class Samsung:
        kind, host = "samsung", "10.0.0.8"
    assert asyncio.new_event_loop().run_until_complete(prime_nav.reader_for(Samsung())) is None
