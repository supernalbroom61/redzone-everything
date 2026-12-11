"""A Samsung smart TV's own apps, driven over the home network (no stick)."""
import asyncio
import time
import json

from redzone.config import Config
from redzone.control import Controller
from redzone.channels import ChannelMap
from redzone.engine import Engine
from redzone.store import Store
from redzone.tuners.samsung import SAMSUNG_HOME, SamsungStick, deep_link_meta
from redzone.tuners.tuners import TUNERS

YTTV = "PvWgqxV3Xa.YouTubeTV"
PRIME = "3201512006785"
NETFLIX = "3201907018807"


class FakeWS:
    """What samsungtvws.SamsungTVWS would send to the TV."""
    def __init__(self, tv):
        self.tv = tv

    def run_app(self, app_id, app_type="DEEP_LINK", meta_tag=""):
        self.tv.sent.append(("run_app", app_id, app_type, meta_tag))
        self.tv.screen = app_id

    def send_key(self, key):
        self.tv.sent.append(("key", key))

    def close(self):
        pass


class FakeSamsung(SamsungStick):
    """A SamsungStick whose TV is in memory: REST and websocket answered here."""
    def __init__(self, visible_works=True, **kw):
        kw.setdefault("picker_ok_s", 0)
        kw.setdefault("picker_ok_again_s", 0)
        kw.setdefault("prime_ok_s", 0.01)   # tests that want the account page set it themselves
        super().__init__("192.168.1.50", name="Living room TV", **kw)
        self.screen = None
        self.sent = []
        self.installed = {YTTV, PRIME, NETFLIX}
        self.visible_works = visible_works
        self.casts = []          # channels sent over the cast link
        self.cast_works = False  # (no network in tests: the cast link fails unless a test says it works)

    async def _cast(self, code):
        self.casts.append(code)
        if self.cast_works:
            self.screen = YTTV
        return self.cast_works

    def _remote(self):
        return FakeWS(self)

    async def _rest(self, method, path, timeout=4.0):
        if path == "/api/v2/":
            return {"device": {"name": "[TV] Samsung", "modelName": "QN65Q80C", "PowerState": "on"}}
        app = path.rsplit("/", 1)[-1]
        if app not in self.installed:
            return {"_status": 404}
        if method == "POST":
            self.screen = app
            self.sent.append(("rest_open", app))
            return {}
        if method == "DELETE":
            if self.screen == app:
                self.screen = None
            self.sent.append(("rest_close", app))
            return {}
        return {"id": app, "running": app == self.screen,
                "visible": (app == self.screen) if self.visible_works else False}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_deep_link_styles():
    url = "https://tv.youtube.com/watch/AbCdEfGhIjK?vp=0gEEEgIwAQ%3D%3D"
    assert deep_link_meta("url", url) == url
    assert deep_link_meta("path", url) == "watch/AbCdEfGhIjK?vp=0gEEEgIwAQ%3D%3D"
    assert deep_link_meta("v", url) == "v=AbCdEfGhIjK"
    assert deep_link_meta("v", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.123") == "v=amzn1.dv.gti.123"
    assert deep_link_meta("none", url) is None


def test_connect_identify_and_tune_youtube_tv():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "url"})
        assert await tv.connect() and tv.controllable
        await tv.identify()
        assert tv.packages["youtubetv"] == YTTV and tv.packages["prime"] == PRIME
        res = await TUNERS["youtubetv"].tune(tv, "AbCdEfGhIjK", "youtubetv:espn")
        assert res.ok, res
        assert ("run_app", YTTV, "DEEP_LINK", "https://tv.youtube.com/watch/AbCdEfGhIjK") in tv.sent
        assert await tv.foreground() == YTTV
    run(go())


def test_prime_opens_the_app_and_yttv_without_deep_links_fails_honestly():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "none", "prime": "none"})
        await tv.connect()
        await tv.identify()
        r = await tv.view("https://app.primevideo.com/detail?gti=x", PRIME)
        assert r.ok and tv.sent[-1] == ("rest_open", PRIME)          # "none" opens over REST by default
        await tv.view("https://app.primevideo.com", PRIME, style="none+deep")
        assert tv.sent[-1] == ("run_app", PRIME, "DEEP_LINK", "")
        await tv.view("https://app.primevideo.com", PRIME, style="none+native")
        assert tv.sent[-1] == ("run_app", PRIME, "NATIVE_LAUNCH", "")
        r = await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        assert not r.ok and "can't jump" in r.out
    run(go())


def test_close_first_then_jump():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "path+close"})
        await tv.connect()
        await tv.identify()
        tv.screen = YTTV
        r = await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        assert r.ok
        assert tv.sent[-2:] == [("rest_close", YTTV), ("run_app", YTTV, "DEEP_LINK", "watch/AbCdEfGhIjK")]
    run(go())   # closing waits 1.5s for the TV


def test_foreground_home_and_tvs_that_dont_say():
    async def go():
        tv = FakeSamsung()
        await tv.connect()
        await tv.identify()
        tv.screen = YTTV
        assert await tv.foreground() == YTTV
        tv.screen = None
        assert await tv.foreground() == SAMSUNG_HOME
        tv.screen = NETFLIX
        assert await tv.foreground() == NETFLIX

        quiet = FakeSamsung(visible_works=False)
        await quiet.connect()
        await quiet.identify()
        await quiet.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        assert await quiet.foreground() == ""             # never guess: no false back-offs
        assert (await quiet.playback(YTTV))["state"] == "playing"   # just opened by us: counts
    run(go())


def test_keys_are_mapped():
    async def go():
        tv = FakeSamsung()
        await tv.key("KEYCODE_WAKEUP", "KEYCODE_DPAD_CENTER", "KEYCODE_BACK", "KEY_VOLUP")
        assert [k for _, k in tv.sent] == ["KEY_ENTER", "KEY_RETURN", "KEY_VOLUP"]
    run(go())


def test_controller_loads_a_samsung_from_devices(tmp_path):
    dev = tmp_path / "devices.json"
    dev.write_text(json.dumps({"sticks": [{"kind": "samsung", "host": "192.168.1.50", "name": "TV",
                                           "packages": {"youtubetv": YTTV}, "deeplink": {"youtubetv": "path"}}]}))
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    c = Controller(cfg, ChannelMap(tmp_path / "channels.json"), devices_path=dev)
    c.load_devices()
    st = c.sticks[0]
    assert isinstance(st, SamsungStick) and st.packages == {"youtubetv": YTTV} and st.deeplink["youtubetv"] == "path"


def test_auto_backs_off_when_you_open_netflix_and_heads_up_is_on_the_phone(tmp_path):
    async def go():
        cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
        cfg.update({"mode": {"dry_run": False}})
        e = Engine(cfg, Store(tmp_path / "rz.db"))
        tv = FakeSamsung()
        await tv.connect()
        await tv.identify()
        tv.screen = YTTV
        e.control.sticks = [tv]
        e.control.on_app = "youtubetv"
        assert e.tv.heads_up_s() == 5      # no banner on a Samsung, but the phone shows it with Stay
        e.tv._next_look = 0
        await e.tv.step()
        assert not e.decider.user.paused
        tv.screen = NETFLIX
        e.tv._next_look = 0
        await e.tv.step()
        assert e.decider.user.paused
        assert e.snapshot()["mode"]["backed_off"]["why"] == "you opened Netflix"
    run(go())


def test_dial_jump_uses_origin_and_body():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "v+dial:YouTubeTV"}, dial_origin="https://tv.youtube.com")
        await tv.connect()
        await tv.identify()
        sent = []

        async def dial(name, body="", origin=None):
            sent.append((name, body, tv.dial_origin if origin is None else origin))
            return 201
        tv.dial = dial
        r = await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        assert r.ok and sent == [("YouTubeTV", "v=AbCdEfGhIjK", "https://tv.youtube.com")]
        tv.dial_body = "url=https://tv.youtube.com/watch/{code}"
        await tv.view("https://tv.youtube.com/watch/ZyXwVuTsRqP", YTTV)
        assert sent[-1][1] == "url=https://tv.youtube.com/watch/ZyXwVuTsRqP"
    run(go())


def test_presses_ok_on_the_account_page_only_after_a_cold_start():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "path", "prime": "none+rest"}, picker_ok_s=0.01)
        await tv.connect()
        await tv.identify()
        await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)       # from closed: picker -> OK
        assert tv.sent[-1] == ("key", "KEY_ENTER")
        n = len(tv.sent)
        await tv.view("https://tv.youtube.com/watch/ZyXwVuTsRqP", YTTV)       # already open: no picker
        assert tv.sent[n:] == [("run_app", YTTV, "DEEP_LINK", "watch/ZyXwVuTsRqP")]
        await tv.view("https://app.primevideo.com", PRIME)                     # Prime's profile page: one OK
        assert tv.sent[-2:] == [("rest_open", PRIME), ("key", "KEY_ENTER")]   # YouTube TV is left open behind
        assert ("rest_close", YTTV) not in tv.sent
    run(go())


def test_dial_jump_restarts_an_open_app_then_picks_the_account():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "v+dial:YouTubeTV"}, picker_ok_s=0.01)
        await tv.connect()
        await tv.identify()

        async def dial(name, body="", origin=None):
            tv.sent.append(("dial", body))
            tv.screen = YTTV
            return 201
        tv.dial = dial
        tv.screen = YTTV                                   # YouTube TV is open on some channel
        r = await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        assert r.ok
        assert tv.sent[-3:] == [("rest_close", YTTV), ("dial", "v=AbCdEfGhIjK"), ("key", "KEY_ENTER")]
    run(go())


def test_from_prime_closes_prime_and_waits_longer_before_ok():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "v+dial:YouTubeTV"}, picker_ok_s=0.01, picker_extra_s=0.01)
        await tv.connect()
        await tv.identify()

        async def dial(name, body="", origin=None):
            tv.sent.append(("dial", body))
            tv.screen = YTTV
            return 201
        tv.dial = dial
        tv.screen = PRIME                                  # watching TNF on Prime
        r = await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        assert r.ok
        assert tv.sent[-3:] == [("rest_close", PRIME), ("dial", "v=AbCdEfGhIjK"), ("key", "KEY_ENTER")]
    run(go())


def test_youtube_gets_a_second_ok_prime_does_not():
    async def go():
        tv = FakeSamsung(deeplink={"youtubetv": "path", "prime": "none+rest"}, picker_ok_s=0.01, picker_ok_again_s=0.01)
        await tv.connect()
        await tv.identify()
        await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        assert tv.sent[-2:] == [("key", "KEY_ENTER"), ("key", "KEY_ENTER")]
        await tv.view("https://app.primevideo.com", PRIME)
        assert tv.sent[-2:] == [("rest_open", PRIME), ("key", "KEY_ENTER")]
    run(go())


def test_an_idle_websocket_is_replaced_before_a_key():
    async def go():
        tv = FakeSamsung()
        closed = []

        class Stale:
            def close(self):
                closed.append(True)
        tv._ws = Stale()
        tv._ws_last = 0.0                                   # idle for ages
        await tv.key("KEY_ENTER")
        assert closed == [True]
        assert tv.sent[-1] == ("key", "KEY_ENTER")
    run(go())


def test_samsung_that_opens_prime_bare_makes_prime_games_tunable_without_a_link(tmp_path):
    dev = tmp_path / "devices.json"
    dev.write_text(json.dumps({"sticks": [{"kind": "samsung", "host": "192.168.1.50", "name": "TV",
                                           "packages": {"prime": PRIME}, "deeplink": {"prime": "none+rest"}}]}))
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    ch = ChannelMap(tmp_path / "channels.json")
    assert not ch._tunable("prime:prime")
    c = Controller(cfg, ch, devices_path=dev)
    c.load_devices()
    assert ch.prime_bare and ch._tunable("prime:prime") and ch._tunable("prime:leaguepass")


class FakeMultiTasking(FakeSamsung):
    """A TV that keeps apps open behind each other (Tizen's recent apps)."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.running = set()

    async def _rest(self, method, path, timeout=4.0):
        out = await super()._rest(method, path, timeout)
        app = path.rsplit("/", 1)[-1]
        if method == "POST" and out == {}:
            self.running.add(app)
        if method == "DELETE":
            self.running.discard(app)
        if method == "GET" and isinstance(out, dict) and "running" in out:
            out["running"] = app in self.running
        return out


def _multi(resume):
    tv = FakeMultiTasking(deeplink={"youtubetv": "v+dial:YouTubeTV", "prime": "none+rest"},
                          picker_ok_s=0.01, prime_ok_s=0.01, picker_extra_s=0.01, resume=resume,
                          close_wait_s=0)

    async def dial(name, body="", origin=None):
        tv.sent.append(("dial", body))
        tv.screen = YTTV
        tv.running.add(YTTV)
        return 201
    tv.dial = dial
    return tv


def test_quick_switching_keeps_youtube_tv_open_behind_prime_and_brings_it_back():
    async def go():
        tv = _multi(resume=True)
        await tv.connect()
        await tv.identify()
        espn = "https://tv.youtube.com/watch/AbCdEfGhIjK"
        await tv.view(espn, YTTV)
        await tv.view("https://app.primevideo.com/detail?gti=x", PRIME)
        assert YTTV in tv.running and ("rest_close", YTTV) not in tv.sent      # left open behind
        tv.sent.clear()
        r = await tv.view(espn, YTTV)
        assert r.ok and "resumed" in r.out and tv.sent == [("rest_open", YTTV)]  # no restart, no OK press
        assert tv.last_resumed > 0
        # A different channel still needs the fresh start.
        tv.sent.clear()
        await tv.view("https://tv.youtube.com/watch/ZyXwVuTsRqP", YTTV)
        assert ("rest_close", YTTV) in tv.sent and ("dial", "v=ZyXwVuTsRqP") in tv.sent
    run(go())


def test_without_quick_switching_every_switch_starts_fresh_and_a_closed_app_is_not_resumed():
    async def go():
        tv = _multi(resume=False)
        await tv.connect()
        await tv.identify()
        espn = "https://tv.youtube.com/watch/AbCdEfGhIjK"
        await tv.view(espn, YTTV)
        await tv.view("https://app.primevideo.com/detail?gti=x", PRIME)
        assert ("rest_close", YTTV) not in tv.sent             # YouTube TV is never closed behind Prime now
        tv.sent.clear()
        r = await tv.view(espn, YTTV)
        assert "resumed" in r.out and ("key", "KEY_ENTER") not in tv.sent   # back to the front, no restart
        # Quick switching on, but the TV closed YouTube TV by itself: start fresh.
        tv2 = _multi(resume=True)
        await tv2.connect()
        await tv2.identify()
        await tv2.view(espn, YTTV)
        tv2.running.discard(YTTV)
        tv2.sent.clear()
        r = await tv2.view(espn, YTTV)
        assert r.ok and "resumed" not in r.out and ("dial", "v=AbCdEfGhIjK") in tv2.sent
    run(go())


def test_phone_test_tries_quick_switching_and_saves_the_answer(tmp_path):
    from fastapi.testclient import TestClient
    from redzone.web.server import build_app
    dev = tmp_path / "devices.json"
    dev.write_text(json.dumps({"sticks": [{"kind": "samsung", "host": "192.168.1.50", "name": "TV"}]}))
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.control.devices_path = dev
    tv = _multi(resume=False)
    run(tv.connect())
    run(tv.identify())
    e.control.sticks = [tv]
    e.channels.codes["espn"] = "AbCdEfGhIjK"
    c = TestClient(build_app(e))
    assert c.post("/api/tv/test", json={"target": "youtubetv:espn", "resume": True}).json()["ok"]
    assert c.post("/api/tv/test", json={"target": "prime:prime", "resume": True}).json()["ok"]
    r = c.post("/api/tv/test", json={"target": "youtubetv:espn", "resume": True}).json()
    assert r["ok"] and r["resumed"] and tv.resume is False      # only for the test
    assert c.post("/api/tv/resume", json={"on": True}).json()["ok"]
    assert tv.resume is True and json.loads(dev.read_text())["sticks"][0]["resume"] is True


YOUTUBE = "111299001912"


def _with_youtube(**kw):
    """A TV that keeps apps open behind, with the plain YouTube app for highlight clips."""
    tv = FakeMultiTasking(deeplink={"youtubetv": "v+dial:YouTubeTV"}, picker_ok_s=0.01, picker_extra_s=0.01,
                          close_wait_s=0, **kw)
    tv.installed.add(YOUTUBE)

    async def dial(name, body="", origin=None):
        app = YTTV if name == "YouTubeTV" else YOUTUBE
        tv.sent.append(("dial", name, body))
        tv.screen = app
        tv.running.add(app)
        return 201
    tv.dial = dial
    return tv


def test_back_from_a_highlight_brings_the_game_back_without_a_restart():
    """The clip opens in YouTube with YouTube TV still open behind, so coming back is a quick resume
    (no close, no cold start, no "Who's watching?"), even with Faster switching off."""
    async def go():
        tv = _with_youtube()
        await tv.connect()
        await tv.identify()
        espn = "https://tv.youtube.com/watch/AbCdEfGhIjK"
        await tv.view(espn, YTTV)
        await tv.view("https://www.youtube.com/watch?v=ClIpClIpClI", YOUTUBE)
        assert YTTV in tv.running and ("rest_close", YTTV) not in tv.sent      # the game stayed open behind
        tv.sent.clear()
        r = await tv.view(espn, YTTV)
        assert r.ok and "resumed" in r.out and tv.sent == [("rest_open", YTTV)]
        # Without a clip in between, a channel change still starts fresh (resume is off).
        tv.sent.clear()
        await tv.view("https://tv.youtube.com/watch/ZyXwVuTsRqP", YTTV)
        assert ("dial", "YouTubeTV", "v=ZyXwVuTsRqP") in tv.sent
    run(go())


def test_a_resume_the_tv_does_not_show_falls_back_to_a_fresh_start():
    async def go():
        tv = _with_youtube(resume_check_s=0.05)
        await tv.connect()
        await tv.identify()
        espn = "https://tv.youtube.com/watch/AbCdEfGhIjK"
        await tv.view(espn, YTTV)
        assert await tv.foreground() == YTTV          # (the TV watcher learns this TV says what's on screen)
        await tv.view("https://www.youtube.com/watch?v=ClIpClIpClI", YOUTUBE)
        real = tv._rest

        async def stuck(method, path, timeout=4.0):   # the TV takes the request but stays on YouTube
            if method == "POST" and path.endswith(YTTV):
                tv.sent.append(("rest_open", YTTV))
                return {}
            return await real(method, path, timeout)
        tv._rest = stuck
        tv.sent.clear()
        r = await tv.view(espn, YTTV)
        assert r.ok and "resumed" not in r.out and ("dial", "YouTubeTV", "v=AbCdEfGhIjK") in tv.sent
    run(go())


def test_open_youtube_tv_changes_channel_over_the_cast_link_without_a_restart():
    async def go():
        tv = _multi(resume=False)
        tv.cast = tv.cast_works = True
        await tv.connect()
        await tv.identify()
        await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)       # from closed: the one cold start
        tv.sent.clear()
        r = await tv.view("https://tv.youtube.com/watch/ZyXwVuTsRqP", YTTV)
        assert r.ok and "changed channel" in r.out and tv.casts == ["ZyXwVuTsRqP"]
        assert not any(x[0] in ("rest_close", "dial", "key") for x in tv.sent)  # no close, no restart, no OK
        # From Prime to another channel: YouTube TV comes to the front and changes channel in place.
        await tv.view("https://app.primevideo.com/detail?gti=x", PRIME)
        tv.sent.clear()
        r = await tv.view("https://tv.youtube.com/watch/QqQqQqQqQqQ", YTTV)
        assert r.ok and tv.casts[-1] == "QqQqQqQqQqQ" and ("rest_open", YTTV) in tv.sent
        assert not any(x[0] in ("rest_close", "dial") for x in tv.sent)
    run(go())


def test_once_the_cast_is_known_to_work_an_open_youtube_tv_is_never_restarted():
    async def go():
        tv = _multi(resume=False)
        await tv.connect()
        await tv.identify()
        await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        tv.cast = tv.cast_ok = True             # the cast test passed on this TV, but YouTube is down right now
        tv.sent.clear()
        r = await tv.view("https://tv.youtube.com/watch/ZyXwVuTsRqP", YTTV)
        assert not r.ok and "couldn't change channel" in r.out and ("rest_close", YTTV) not in tv.sent
        # Not known to work yet: the old restart is the fallback.
        tv.cast_ok = False
        tv.sent.clear()
        r = await tv.view("https://tv.youtube.com/watch/ZyXwVuTsRqP", YTTV)
        assert r.ok and ("rest_close", YTTV) in tv.sent and ("dial", "v=ZyXwVuTsRqP") in tv.sent
    run(go())


def test_brought_up_from_behind_prime_counts_as_playing_though_the_tv_says_not_visible():
    async def go():
        tv = _multi(resume=False)
        await tv.connect()
        await tv.identify()
        await tv.view("https://tv.youtube.com/watch/AbCdEfGhIjK", YTTV)
        await tv.view("https://app.primevideo.com/detail?gti=x", PRIME)
        real = tv._rest

        async def lying(method, path, timeout=4.0):       # S90C: on screen again, but says visible: false
            out = await real(method, path, timeout)
            if method == "GET" and path.endswith(YTTV) and isinstance(out, dict) and "visible" in out:
                out["visible"] = False
            return out
        tv._rest = lying
        tv.screen = YTTV
        tv._launched[YTTV] = time.time()
        assert (await tv.playback(YTTV))["state"] == "playing"
        tv.screen = PRIME                                    # but Prime really on screen: not playing
        assert (await tv.playback(YTTV))["state"] == "none"
    run(go())


def test_the_wrongly_saved_cast_ok_from_the_first_test_does_not_turn_the_cast_on(tmp_path):
    dev = tmp_path / "devices.json"
    dev.write_text(json.dumps({"sticks": [{"kind": "samsung", "host": "10.0.0.9", "cast": True, "cast_ok": True,
                                           "can_rewind": True, "rewind_key": "KEY_REWIND", "rewind_step_s": 10}]}))
    c = Controller(Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h"), ChannelMap(tmp_path / "ch.json"),
                   devices_path=dev)
    c.load_devices()
    tv = c.sticks[0]
    assert tv.cast is False and tv.cast_ok is False
    assert tv.can_rewind and tv.rewind_key == "KEY_REWIND"


def test_windows_fetches_adb_once_when_it_is_missing(tmp_path, monkeypatch):
    import io
    import zipfile
    import redzone.tuners.adb as adbmod
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "fastboot.exe", "lib64/x.so"):
            z.writestr(f"platform-tools/{n}", b"bin")
    calls = []

    class R:
        content = buf.getvalue()

        def raise_for_status(self):
            pass
    monkeypatch.setattr(adbmod.shutil, "which", lambda name: None)
    monkeypatch.setattr(adbmod.sys if hasattr(adbmod, "sys") else __import__("sys"), "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    import httpx
    monkeypatch.setattr(httpx, "get", lambda url, **kw: calls.append(url) or R())
    exe = adbmod._find_adb()
    assert exe.endswith("adb.exe") and (tmp_path / "Pulse" / "platform-tools" / "AdbWinApi.dll").exists()
    assert not (tmp_path / "Pulse" / "platform-tools" / "x.so").exists()
    assert adbmod._find_adb() == exe and len(calls) == 1            # second time: no download
