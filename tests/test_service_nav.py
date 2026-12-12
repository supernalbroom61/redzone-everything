"""Landing on the live game in every streaming app on a Fire TV, by link or by reading the screen.

The screens in tests/fixtures/service_ui/ are SYNTHETIC: hand-made by make_screens.py in the shape
`uiautomator dump` produces, with the words these apps are known to use. They are not dumps from the real apps,
so they prove the logic, not that the real apps label things this way (that needs a real stick).
"""
import asyncio

import pytest
from fake_stick import PLAYING, FakeAppStick

from redzone.models import GameState, League, Phase, Team
from redzone.tuners import screen_nav as nav
from redzone.tuners.services import SERVICES, find_packages, link_candidates, services_for
from redzone.tuners.tuners import TUNERS, NavTuner

FAST = dict(settle_s=0.0, select_wait_s=0.0)
R, L, D, U, OK = ("KEYCODE_DPAD_RIGHT", "KEYCODE_DPAD_LEFT", "KEYCODE_DPAD_DOWN", "KEYCODE_DPAD_UP",
                  "KEYCODE_DPAD_CENTER")


def run(coro):
    return asyncio.run(coro)


def game(away, home, league=League.NFL, gid="g1", broadcasts=(), competition=""):
    return GameState(league=league, game_id=gid, home=Team(*home), away=Team(*away), phase=Phase.LIVE,
                     broadcasts=list(broadcasts), competition=competition)


def app(key, start, flow, pkg, **kw):
    return FakeAppStick(start=start, flow=flow, fixtures="service_ui", pkg=pkg, role=key, **kw)


def tuner(key) -> NavTuner:
    t = NavTuner(key) if key not in ("prime", "espn") else type(TUNERS[key])()
    t.timing = dict(FAST)
    return t


BILLS_CHIEFS = game(("BUF", "Bills"), ("KC", "Chiefs"))


# --- each service, start to finish ---------------------------------------------------------------------------

def test_peacock_snf_profile_picker_image_tile_then_watch_live_not_from_start():
    flow = {("peacock_profiles", "profile_0"): "peacock_home", ("peacock_home", "tile_0"): "peacock_event",
            ("peacock_event", "btn_1"): PLAYING}
    st = app("peacock", "peacock_profiles", flow, "com.peacock.peacockfiretv")
    res = run(nav.find_live(st, st.pkg, BILLS_CHIEFS, svc=SERVICES["peacock"], **FAST))
    assert res.ok, res
    # curly apostrophe on "Who’s Watching?"; the SNF tile names the teams only in content-desc
    assert st.keys == [OK, D, L, OK, R, OK] and any("picked the profile" in s for s in res.steps)
    assert any("'Watch Live'" in s for s in res.steps)


def test_peacock_premier_league_tile_plays_straight_away():
    flow = {("peacock_home", "tile_1"): PLAYING}
    st = app("peacock", "peacock_home", flow, "com.peacock.peacockfiretv")
    g = game(("ARS", "Arsenal"), ("CHE", "Chelsea"), League.SOCCER, competition="eng.1")
    res = run(nav.find_live(st, st.pkg, g, svc=SERVICES["peacock"], **FAST))
    assert res.ok and st.keys == [D, OK]


def test_paramount_cbs_game_asks_live_or_beginning_and_picks_live():
    flow = {("paramount_profiles", "profile_0"): "paramount_home", ("paramount_home", "tile_1"): "paramount_choice",
            ("paramount_choice", "btn_1"): PLAYING}
    st = app("paramount", "paramount_profiles", flow, "com.cbs.ott")
    res = run(nav.find_live(st, st.pkg, game(("BUF", "Bills"), ("MIA", "Dolphins")), svc=SERVICES["paramount"], **FAST))
    assert res.ok and st.keys == [OK, D, OK, R, OK]
    assert not any("Beginning" in s for s in res.steps)


def test_paramount_champions_league_by_team_names():
    st = app("paramount", "paramount_home", {("paramount_home", "tile_0"): PLAYING}, "com.cbs.ott")
    g = game(("RMA", "Real Madrid"), ("LIV", "Liverpool"), League.SOCCER, competition="uefa.champions")
    assert run(nav.find_live(st, st.pkg, g, svc=SERVICES["paramount"], **FAST)).ok


def test_paramount_cbs_channel_from_the_live_tv_tab():
    flow = {("paramount_home", "nav_live_tv"): "paramount_livetv", ("paramount_livetv", "ch_2"): PLAYING}
    st = app("paramount", "paramount_home", flow, "com.cbs.ott")
    res = run(tuner("paramount").tune(st, "cbs", "paramount:cbs"))
    assert res.ok, res
    assert any("'live tv' tab" in s for s in res.steps)
    assert (D, D) in st.batches          # two rows down to CBS in one go, not CBS Sports HQ or CBS News
    assert st.views == []


def test_espn_walks_a_row_in_one_batch_and_reads_abbreviations():
    flow = {("espn_home", "tile_3"): "espn_choice", ("espn_choice", "btn_1"): PLAYING}
    st = app("espn", "espn_home", flow, "com.espn.gtv")
    g = game(("NYI", "Islanders"), ("NYR", "Rangers"), League.NHL, broadcasts=["ESPN+"])
    res = run(nav.find_live(st, st.pkg, g, svc=SERVICES["espn"], **FAST))
    assert res.ok, res
    assert st.batches[0] == (R, R, R)    # three tiles right, one adb call
    assert st.keys == [R, R, R, OK, R, OK]


def test_netflix_live_event():
    flow = {("netflix_profiles", "profile_0"): "netflix_home", ("netflix_home", "tile_0"): "netflix_event",
            ("netflix_home", "hero"): "netflix_event", ("netflix_event", "btn_0"): PLAYING}
    st = app("netflix", "netflix_profiles", flow, "com.netflix.ninja")
    res = run(nav.find_live(st, st.pkg, game(("KC", "Chiefs"), ("PIT", "Steelers")), svc=SERVICES["netflix"], **FAST))
    assert res.ok and st.keys[0] == OK and st.keys[-1] == OK


def test_max_nhl_found_under_the_sports_tab():
    flow = {("max_profiles", "profile_0"): "max_home", ("max_home", "nav_sports"): "max_sports",
            ("max_sports", "sp_0"): "max_event", ("max_event", "btn_1"): PLAYING}
    st = app("max", "max_profiles", flow, "com.wbd.stream")
    res = run(nav.find_live(st, st.pkg, game(("NYR", "Rangers"), ("BOS", "Bruins"), League.NHL),
                            svc=SERVICES["max"], **FAST))
    assert res.ok, res
    assert res.tab == "sports" and any("'sports' tab" in s for s in res.steps)


def test_fox_one_logo_only_tile_found_by_its_show():
    flow = {("foxone_home", "tile_0"): "foxone_choice", ("foxone_choice", "btn_1"): PLAYING}
    st = app("foxone", "foxone_home", flow, "com.example.foxone")
    res = run(nav.find_live(st, st.pkg, game(("DAL", "Cowboys"), ("PHI", "Eagles")), svc=SERVICES["foxone"], **FAST))
    assert res.ok and st.keys[-2:] == [R, OK]      # past "Start Over" to "Watch Live"


def test_nfl_plus_redzone_channel():
    st = app("nflplus", "nflplus_live", {("nflplus_live", "ch_1"): PLAYING}, "com.gotv.nflgamecenter.us.lite")
    res = run(tuner("nflplus").tune(st, "redzone", "nflplus:redzone"))
    assert res.ok and st.keys == ["KEYCODE_WAKEUP", R, OK]


def test_apple_tv_mls_tab_then_play_live():
    flow = {("appletv_home", "nav_mls"): "appletv_mls", ("appletv_mls", "mls_0"): "appletv_event",
            ("appletv_event", "btn_1"): PLAYING}
    st = app("appletv", "appletv_home", flow, "com.apple.atve.amazon.appletv")
    g = game(("MIA", "Inter Miami CF"), ("LA", "LA Galaxy"), League.SOCCER, competition="usa.1")
    res = run(nav.find_live(st, st.pkg, g, svc=SERVICES["appletv"], **FAST))
    assert res.ok, res
    assert any("'mls' tab" in s for s in res.steps) and any("Play Live" in s for s in res.steps)


def test_still_watching_prompt_is_answered():
    st = app("peacock", "still_watching", {("still_watching", "btn_0"): PLAYING}, "com.peacock.peacockfiretv")
    st.screen = "still_watching"
    res = run(nav.find_live(st, st.pkg, BILLS_CHIEFS, svc=SERVICES["peacock"], linked=True, **FAST))
    assert res.ok and any("still watching" in s for s in res.steps)


# --- deep links: direct when they work, the screen when they don't --------------------------------------------

def test_netflix_link_then_profile_then_watch_live_and_the_link_is_returned_for_caching():
    flow = {("netflix_profiles", "profile_0"): "netflix_event", ("netflix_event", "btn_0"): PLAYING}
    st = app("netflix", "netflix_home", flow, "com.netflix.ninja",
             links={"https://www.netflix.com/watch/81234567": "netflix_profiles"})
    res = run(tuner("netflix").tune(st, "81234567", "netflix:81234567", game=game(("KC", "Chiefs"), ("PIT", "Steelers"))))
    assert res.ok, res
    assert st.views == ["https://www.netflix.com/watch/81234567"] and res.link == st.views[0]


def test_link_that_lands_on_home_falls_back_to_finding_the_game_without_reopening():
    flow = {("peacock_home", "tile_0"): "peacock_event", ("peacock_event", "btn_1"): PLAYING}
    st = app("peacock", "peacock_home", flow, "com.peacock.peacockfiretv",
             links={"https://www.peacocktv.com/watch/playback/event/abc": "peacock_home"})
    res = run(tuner("peacock").tune(st, "watch/playback/event/abc", "peacock:watch/playback/event/abc",
                                    game=BILLS_CHIEFS))
    assert res.ok, res
    assert len(st.views) == 1 and any("not the game" in s for s in res.steps)
    assert not any(k == OK for k in st.keys[:1])     # never pressed "Stream now" on the home banner
    assert res.link == ""                               # the link didn't play: nothing to cache


def test_playing_app_is_closed_before_a_link_so_the_old_game_never_confirms():
    st = app("paramount", "paramount_home", {("paramount_choice", "btn_1"): PLAYING}, "com.cbs.ott",
             playing_before=True, links={"https://www.paramountplus.com/live-tv/x": "paramount_choice"})
    res = run(tuner("paramount").tune(st, "live-tv/x", "paramount:live-tv/x", game=game(("BUF", "Bills"), ("MIA", "Dolphins"))))
    assert res.ok and st.shells[0].startswith("am force-stop")
    assert any("Watch Live" in s for s in res.steps)


def test_espn_remembers_which_link_format_played():
    st = app("espn", "espn_home", {}, "com.espn.gtv")
    st.kind = "samsung"                              # can't read its screen: blind prompts after the link
    t = tuner("espn")

    async def confirm(stick, pkg, steps, seen=None, game=None):
        return stick.views[-1].startswith("https://www.espn.com/")
    t._confirm = confirm
    pid = "1f2e3d4c-0000-1111-2222-333344445555"
    first = run(t.tune(st, pid, f"espn:{pid}"))
    assert first.ok and st.views[0].startswith("sportscenter://") and first.link.startswith("https://www.espn.com/")
    st.views.clear()
    assert run(t.tune(st, pid, f"espn:{pid}")).ok and len(st.views) == 1   # the working format first now


def test_no_link_and_a_tv_that_cant_read_says_so():
    st = app("max", "max_home", {}, "com.wbd.stream")
    st.kind = "samsung"
    res = run(tuner("max").tune(st, "find", "max:find", game=game(("NYR", "Rangers"), ("BOS", "Bruins"), League.NHL)))
    assert not res.ok and "paste it on the phone" in res.error and st.views == []


def test_found_on_screen_remembers_the_tab_and_tries_it_first():
    flow = {("max_home", "nav_sports"): "max_sports", ("max_sports", "sp_0"): "max_event",
            ("max_event", "btn_1"): PLAYING}
    t = tuner("max")
    st = app("max", "max_home", flow, "com.wbd.stream")
    assert run(t.tune(st, "find", "max:find", game=game(("NYR", "Rangers"), ("BOS", "Bruins"), League.NHL))).ok
    assert t.tab_hint == "sports"


# --- the pieces ----------------------------------------------------------------------------------------------

def test_plan_keys_counts_tiles_and_rows():
    espn = nav.parse_ui(app("espn", "espn_home", {}, "x").xml_of("espn_home"))
    target = next(n for n in espn if n.rid == "tile_3")
    assert nav.plan_keys(espn, target) == [R, R, R]
    assert nav.plan_keys(espn, target, most=2) == [R, R]
    live = nav.parse_ui(app("paramount", "x", {}, "x").xml_of("paramount_livetv"))
    assert nav.plan_keys(live, next(n for n in live if n.rid == "ch_2")) == [D, D]
    assert nav.plan_keys(live, next(n for n in live if n.rid == "ch_0")) == [OK]


def test_channel_tiles_prefer_the_exact_name():
    live = nav.parse_ui(app("paramount", "x", {}, "x").xml_of("paramount_livetv"))
    assert nav.find_channel_tile(live, ("cbs",)).rid == "ch_2"
    assert nav.find_channel_tile(live, ("cbs sports hq",)).rid == "ch_0"
    assert nav.find_channel_tile(live, ("fox",)) is None


def test_shared_last_words_dont_make_a_match():
    g = game(("MUN", "Manchester United"), ("LEE", "Leeds United"), League.SOCCER)
    assert nav.match_score("West Ham United vs Leeds United", g) == 0
    assert nav.match_score("LIVE Man Utd v Leeds United", g) > 0


def test_where_each_game_streams_from_its_schedule():
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["Peacock"])) == ["peacock"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["CBS", "Paramount+"])) == ["paramount"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["Prime Video"])) == ["prime"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["ESPN", "ABC"])) == ["espn"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["NFL Net"])) == ["nflplus"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["TNT"])) == ["max"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["Fox One"])) == ["foxone"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["Netflix"])) == ["netflix"]
    assert services_for(game(("A", "a"), ("B", "b"), League.SOCCER, competition="usa.1")) == ["appletv"]
    assert services_for(game(("A", "a"), ("B", "b"), League.SOCCER, competition="uefa.champions")) == ["paramount"]
    assert services_for(game(("A", "a"), ("B", "b"), broadcasts=["KTLA"])) == []


def test_packages_found_by_known_name_or_by_a_hint():
    got = find_packages({"com.netflix.ninja", "com.wbd.stream", "com.cbs.ott", "com.example.foxone",
                         "com.gotv.nflgamecenter.us.lite", "com.peacock.peacockfiretv", "com.amazon.tv.launcher"})
    assert got["netflix"] == "com.netflix.ninja" and got["max"] == "com.wbd.stream"
    assert got["foxone"] == "com.example.foxone" and got["nflplus"] == "com.gotv.nflgamecenter.us.lite"
    assert got["peacock"] == "com.peacock.peacockfiretv" and got["paramount"] == "com.cbs.ott"
    assert "appletv" not in got and "prime" not in got


def test_link_candidates():
    espn = SERVICES["espn"]
    assert link_candidates(espn, "abc-123") == ["sportscenter://x-callback-url/showWatchStream?playID=abc-123",
                                                "https://www.espn.com/watch/player/_/id/abc-123"]
    assert link_candidates(espn, "find") == [] and link_candidates(SERVICES["max"], "") == []
    assert link_candidates(SERVICES["peacock"], "watch/playback/event/abc") == \
        ["https://www.peacocktv.com/watch/playback/event/abc"]
    assert link_candidates(SERVICES["peacock"], "https://www.peacocktv.com/x") == ["https://www.peacocktv.com/x"]
    assert link_candidates(SERVICES["nflplus"], "redzone") == []


def test_every_service_has_a_tuner():
    for key in SERVICES:
        assert isinstance(TUNERS[key], NavTuner) and TUNERS[key].role == key


@pytest.mark.parametrize("words", ["Who's watching?", "Who’s Watching?", "Choose your profile"])
def test_profile_picker_wordings(words):
    assert any(w in nav.screen_text([nav.UiNode(words, "", "", "", (0, 0, 1, 1))]) for w in nav.PROFILE_WORDS)


# --- which app each game goes to, and the controller remembering links ---------------------------------------

def test_a_stick_with_the_apps_makes_streaming_games_tunable_and_a_learned_link_wins(cfg, tmp_path):
    import json

    from redzone import control as ctl
    from redzone.channels import ChannelMap
    dev = tmp_path / "devices.json"
    dev.write_text(json.dumps({"sticks": [{"host": "1.2.3.4:5555",
                                           "packages": {"peacock": "com.peacock.peacockfiretv", "max": "com.wbd.stream",
                                                        "youtubetv": "yttv.pkg", "prime": "com.amazon.firebat"}}]}))
    ch = ChannelMap(tmp_path / "ch.json", builtin=None)
    ctl.Controller(cfg, ch, devices_path=dev).load_devices()
    assert ch.nav_apps == {"peacock", "max"}
    g = game(("ARS", "Arsenal"), ("CHE", "Chelsea"), League.SOCCER, gid="pl1", broadcasts=["Peacock"])
    w = ch.where(g)
    assert w.target == "peacock:find" and w.tunable and "on screen" in w.label
    ch.learn_link("pl1", "peacock", "https://www.peacocktv.com/watch/playback/event/abc")
    assert ch.where(g).target == "peacock:https://www.peacocktv.com/watch/playback/event/abc"
    # No YouTube TV code for TNT here: the game is found in HBO Max instead of being untunable.
    nhl = game(("NYR", "Rangers"), ("BOS", "Bruins"), League.NHL, gid="h1", broadcasts=["TNT"])
    assert ch.where(nhl).target == "max:find"
    # An app the stick doesn't have stays a "paste the link" reminder.
    ucl = game(("RMA", "Real Madrid"), ("LIV", "Liverpool"), League.SOCCER, gid="c1", broadcasts=["Paramount+"])
    assert ch.where(ucl).target == "paramount:" and not ch.where(ucl).tunable


def test_controller_caches_the_link_per_game_and_uses_it_next_time(cfg, tmp_path, monkeypatch):
    from redzone import control as ctl
    from redzone.channels import ChannelMap
    from redzone.tuners.tuners import TuneResult
    cfg.update({"mode": {"dry_run": False}})
    ch = ChannelMap(tmp_path / "ch.json")
    c = ctl.Controller(cfg, ch)
    c.sticks = [app("peacock", "peacock_home", {}, "com.peacock.peacockfiretv")]
    calls = []

    class Fake(NavTuner):
        def __init__(self):
            super().__init__("peacock")

        async def tune(self, stick, ref, target, game=None):
            calls.append((ref, getattr(game, "game_id", None)))
            return TuneResult(True, target, 0.01, ["playing"], link="https://www.peacocktv.com/x/" + game.game_id)
    monkeypatch.setitem(ctl.TUNERS, "peacock", Fake())
    g1, g2 = BILLS_CHIEFS, game(("ARS", "Arsenal"), ("CHE", "Chelsea"), League.SOCCER, gid="g2")
    assert run(c.execute("peacock:find", game=g1)).ok
    assert ChannelMap(tmp_path / "ch.json").game_links["g1"]["peacock"] == "https://www.peacocktv.com/x/g1"
    out = run(c.execute("peacock:find", game=g2))          # same words, another game: tune again
    assert out.detail != "already on it"
    run(c.execute("peacock:find", game=g1))
    assert calls == [("find", "g1"), ("find", "g2"), ("https://www.peacocktv.com/x/g1", "g1")]


def test_sunday_afternoon_cbs_games_never_go_to_the_paramount_app(tmp_path):
    import time

    from redzone.channels import ChannelMap
    ch = ChannelMap(tmp_path / "ch.json", builtin=None)
    ch.nav_apps = {"paramount"}
    sunday_1pm = time.mktime((2026, 12, 13, 13, 0, 0, 0, 0, -1))       # a Sunday
    g = game(("BUF", "Bills"), ("MIA", "Dolphins"), gid="s1", broadcasts=["CBS"])
    g.start_time = sunday_1pm
    assert not (ch.where(g).target or "").startswith("paramount")     # regional: Sunday Ticket's job
    g.start_time = sunday_1pm + 4 * 86400                              # Thursday: CBS is national
    assert ch.where(g).target == "paramount:find"
