"""Learning YouTube TV channel codes from the stick, no typing (redzone/yttv_learn.py).

Every dump here is hand-made in the shape Android prints (dumpsys media_session, dumpsys activity, logcat,
uiautomator); none is from a real Fire TV running YouTube TV.
"""
import asyncio
import json

from fastapi.testclient import TestClient

from redzone.config import Config
from redzone.engine import Engine
from redzone.store import Store
from redzone.tuners.adb import RunResult
from redzone import yttv_learn
from redzone.yttv_learn import (GUIDE_URL, channel_of, exact_channel, find_codes, guide_keys, guide_visible,
                                overlay_channel, session_meta)
from redzone.web.server import build_app

PKG = "com.amazon.firetv.youtube.tv"
# The guide: (name as the guide writes it, this account's watch code). HGTV isn't a channel Pulse uses.
ROWS = [("ESPN", "Ss3IZh2dQ2Y"), ("HGTV", "hgtvHGTV123"), ("FOX", "foxFOXfox12"), ("FS1", "fs1FS1fs1_1"),
        ("NBC", "nbcNBC-nbc1")]
LAUNCH = "launchCODE1"     # the code YouTube TV was last opened with (stays in its intent)

MEDIA_DUMP = """MEDIA SESSION SERVICE (dumpsys media_session)
  Sessions Stack - have 2 sessions:
    com.amazon.tv.launcher/Home (userId=0)
      package=com.amazon.tv.launcher
      active=false
      state=PlaybackState {state=1, position=0, buffered position=0, speed=0.0}
      metadata: size=0, description=null
    YouTubeTV/Main (userId=0)
      ownerPid=4242, ownerUid=10071, userId=0
      package=%s
      active=true
      state=PlaybackState {state=%d, position=1234, buffered position=0, speed=1.0, updated=99}
      metadata: size=3, description=%s, %s, null
"""


class FakeYouTubeTV:
    """A Fire TV stick with YouTube TV: a Live guide you move down with the D-pad, select plays the row,
    Back returns to the guide. kind "agent" reads the media session's metadata like the Pulse TV app;
    kind "adb" answers shell commands and uiautomator dumps instead."""

    def __init__(self, kind="agent", rows=ROWS, start=0, meta=True, same_id=False):
        self.kind = kind
        self.host = "10.0.0.6:8779" if kind == "agent" else "10.0.0.6:5555"
        self.name, self.model, self.os, self.state = "Living room", "AFTKM", "Fire OS 8", "connected"
        self.controllable, self.last_ok, self.perms = True, 0.0, {}
        self.packages = {"youtubetv": PKG}
        self.rows, self.focus, self.screen = list(rows), start, "home"
        self.meta, self.same_id = meta, same_id
        self.tuned: list[str] = []
        self.banners: list[str] = []
        self.fg = PKG + "/.Main"
        self.leave_after = None

    # --- what the stick does
    async def view(self, url, package):
        if url == GUIDE_URL:
            self.screen = "guide"
        return RunResult(True, "", 0.0)

    def _press(self, k):
        if k == "KEYCODE_DPAD_DOWN" and self.screen == "guide":
            self.focus = min(len(self.rows) - 1, self.focus + 1)
        elif k == "KEYCODE_DPAD_UP" and self.screen == "guide":
            self.focus = max(0, self.focus - 1)
        elif k == "KEYCODE_DPAD_CENTER" and self.screen == "guide":
            self.screen = "player"
            self.tuned.append(self.rows[self.focus][0])
            if self.leave_after and len(self.tuned) >= self.leave_after:
                self.fg = "com.netflix.ninja/.Main"
        elif k == "KEYCODE_BACK" and self.screen == "player":
            self.screen = "guide"

    async def key(self, *codes):
        for k in codes:
            self._press(k)

    async def playback(self, package=None):
        if self.screen != "player":
            return {"state": "none", "pkg": None, "position": None}
        name, code = self.rows[self.focus]
        out = {"state": "playing", "pkg": PKG, "position": 5, "title": "Live: tonight's show"}
        if self.kind == "agent" and self.meta:
            out["meta"] = {"android.media.metadata.TITLE": "Live: tonight's show",
                           "android.media.metadata.ARTIST": name,
                           "android.media.metadata.MEDIA_ID": "sameSAMEsam" if self.same_id else code}
        return out

    async def foreground(self):
        return self.fg

    async def screen_text(self):
        if self.screen == "guide":
            return " | ".join(["Home", "Live", "Library"] + [n for n, _ in self.rows] + ["Now: SportsCenter"])
        return ""

    async def ui_xml(self):
        if self.screen != "guide":
            return "<?xml version='1.0' ?><hierarchy rotation=\"0\"></hierarchy>"
        nodes = "".join(
            f'<node index="{i}" text="" class="android.widget.FrameLayout" content-desc="" focusable="true" '
            f'focused="{str(i == self.focus).lower()}" bounds="[0,{i * 100}][400,{i * 100 + 90}]">'
            f'<node index="0" text="{n}" class="android.widget.TextView" content-desc="" focusable="false" '
            f'focused="false" bounds="[10,{i * 100}][200,{i * 100 + 40}]" /></node>'
            for i, (n, _) in enumerate(self.rows))
        return f"<?xml version='1.0' ?><hierarchy rotation=\"0\">{nodes}</hierarchy>"

    async def shell(self, cmd, timeout=8.0):
        if cmd.startswith("input keyevent"):
            for part in cmd.split(";"):
                self._press(part.strip().split()[-1])
            return RunResult(True, "", 0.0)
        if cmd.startswith("dumpsys media_session"):
            if self.screen == "player":
                name, _ = self.rows[self.focus]
                return RunResult(True, MEDIA_DUMP % (PKG, 3, "Live: tonight's show", name), 0.0)
            return RunResult(True, MEDIA_DUMP % (PKG, 1, "null", "null"), 0.0)
        if cmd.startswith("logcat"):
            lines = [f"12-11 20:00:0{i} I/Cobalt: route https://tv.youtube.com/watch/{c}?vp=0gEEEgIwAQ%3D%3D"
                     for i, c in enumerate(self._played_codes())]
            return RunResult(True, "\n".join(lines), 0.0)
        if cmd.startswith("dumpsys activity"):
            return RunResult(True, f"    Intent {{ act=android.intent.action.VIEW dat=https://tv.youtube.com/watch/"
                                   f"{LAUNCH} flg=0x10000000 cmp={PKG}/.Main }}", 0.0)
        return RunResult(True, "", 0.0)

    def _played_codes(self):
        names = dict(self.rows)
        return [names[n] for n in self.tuned]

    async def overlay(self, text, seconds=8.0, capture_back=False, **graphic):
        self.banners.append(text)
        return True


def _engine(tmp_path, stick=None):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    e = Engine(cfg, Store(tmp_path / "rz.db"), home=tmp_path)
    e.control.sticks = [stick] if stick else []
    e.yttv.settle_s = 0.0
    e.yttv.play_wait_s = 0.05
    return e


async def _learn(e):
    ok, msg = e.yttv.start("test")
    assert ok, msg
    await e.yttv._task
    return e.yttv.state


# --- reading dumps -------------------------------------------------------------------------------------------

def test_codes_are_found_in_any_dump_shape():
    text = ("dat=https://tv.youtube.com/watch/Ss3IZh2dQ2Y?vp=x\n"
            "url=https://www.youtube.com/watch?feature=tv&v=foxFOXfox12\n"
            '{"android.media.metadata.MEDIA_ID": "fs1FS1fs1_1"}\n'
            "videoId=nbcNBC-nbc1 and again tv.youtube.com/watch/Ss3IZh2dQ2Y\n"
            "too long: tv.youtube.com/watch/ABCDEFGHIJKLM")
    assert find_codes(text) == ["Ss3IZh2dQ2Y", "foxFOXfox12", "fs1FS1fs1_1", "nbcNBC-nbc1"]
    assert find_codes("") == []


def test_which_channel_the_app_says_is_playing():
    assert exact_channel("ESPN") == "espn"
    assert exact_channel("ESPN HD") == "espn"
    assert exact_channel("FOX Sports 1") == "fs1"
    assert exact_channel("College GameDay on ESPN") is None       # a show, not the channel
    assert channel_of({"android.media.metadata.ARTIST": "ESPN2"}) == "espn2"
    assert channel_of({"subtitle": "NFL Network"}) == "nflnetwork"
    assert channel_of({"title": "SportsCenter"}) is None
    assert channel_of({"title": "College GameDay on ESPN"}) is None  # titles must BE the channel
    assert channel_of({"title": "ABC"}) == "abc"
    assert channel_of({"artist": "FanDuel SN SE"}, {"c-fanduel-sn-se": "FanDuel SN SE"}) == "c-fanduel-sn-se"
    assert channel_of(None) is None


def test_guide_and_overlay_text():
    guide = "Home | Live | ESPN | HGTV | FOX | FS1 | Now: SportsCenter"
    assert guide_keys(guide) == ["espn", "fox", "fs1"]
    assert guide_visible(guide)
    assert not guide_visible("Who's watching? | Dom | Guest")
    assert overlay_channel("LIVE | ESPN | SportsCenter") == "espn"
    assert overlay_channel(guide) is None                         # many channels: that's the guide


def test_media_session_dump_for_one_app():
    meta, block = session_meta(MEDIA_DUMP % (PKG, 3, "Packers at Lions", "FOX"), PKG)
    assert meta == {"title": "Packers at Lions", "subtitle": "FOX", "state": 3}
    assert "launcher" not in block
    assert session_meta("", PKG) == ({}, "")


# --- the walk -------------------------------------------------------------------------------------------------

def test_learns_every_channel_from_the_guide_with_the_tv_app(tmp_path):
    st = FakeYouTubeTV("agent", start=2)        # the guide opens on FOX: rows above need the walk back up
    e = _engine(tmp_path, st)

    s = asyncio.run(_learn(e))
    assert s.phase == "done", s.message
    assert sorted(s.learned) == ["espn", "fox", "fs1", "nbc"]
    for name, code in ROWS:
        if name != "HGTV":
            assert e.channels.code_for(name.lower()) == code
            assert e.channels.code_source(name.lower()) == "learned"
    assert "hgtv" not in e.channels.codes
    assert e.channels.scan_log["learned"] == 4 and e.channels.scan_log["phase"] == "done"
    assert any("learning your YouTube TV channels" in b for b in st.banners)
    assert e.control.busy_until < float("inf")
    # Saved for good: a fresh load still has them.
    from redzone.channels import ChannelMap
    assert ChannelMap(tmp_path / "channels.json").codes["espn"] == "Ss3IZh2dQ2Y"


def test_adb_stick_skips_channels_pulse_doesnt_use_and_ignores_the_launch_code(tmp_path):
    st = FakeYouTubeTV("adb")
    e = _engine(tmp_path, st)
    s = asyncio.run(_learn(e))
    assert s.phase == "done", s.message
    assert "HGTV" not in st.tuned                                  # read the row's name, didn't tune it
    assert {k: e.channels.codes[k] for k in s.learned} == {"espn": "Ss3IZh2dQ2Y", "fox": "foxFOXfox12",
                                                           "fs1": "fs1FS1fs1_1", "nbc": "nbcNBC-nbc1"}
    assert LAUNCH not in e.channels.codes.values()


def test_a_code_never_goes_to_two_channels(tmp_path):
    st = FakeYouTubeTV("agent", same_id=True)   # the app reports one id for everything: it isn't the code
    e = _engine(tmp_path, st)
    s = asyncio.run(_learn(e))
    assert s.learned == ["espn"]
    assert list(e.channels.codes.values()).count("sameSAMEsam") == 1


def test_your_own_link_still_wins(tmp_path):
    st = FakeYouTubeTV("agent")
    e = _engine(tmp_path, st)
    e.channels.set_code_from_link("espn", "https://tv.youtube.com/watch/mineMINE123")
    asyncio.run(_learn(e))
    assert e.channels.codes["espn"] == "mineMINE123" and e.channels.code_source("espn") == "you"
    assert e.channels.codes["fox"] == "foxFOXfox12"


def test_an_app_that_says_nothing_stops_soon_and_keeps_what_it_saw(tmp_path):
    st = FakeYouTubeTV("agent", meta=False)
    e = _engine(tmp_path, st)
    s = asyncio.run(_learn(e))
    assert s.phase == "failed" and "doesn't say" in s.message
    assert s.checked <= 3                         # gave up after a few rows, not the whole guide
    assert e.channels.codes == {}
    assert "playback" in (tmp_path / "yttv_learn_evidence.txt").read_text()


def test_stops_when_you_leave_youtube_tv(tmp_path):
    st = FakeYouTubeTV("agent")
    st.leave_after = 2
    e = _engine(tmp_path, st)
    s = asyncio.run(_learn(e))
    assert s.phase == "stopped" and "closed" in s.message
    assert len(st.tuned) == 2


def test_stop_from_the_phone(tmp_path):
    st = FakeYouTubeTV("agent")
    e = _engine(tmp_path, st)

    async def go():
        e.yttv.start("test")
        e.yttv.stop()
        await e.yttv._task
    asyncio.run(go())
    assert e.yttv.state.phase == "stopped" and st.tuned == []


def test_guide_that_wont_open(tmp_path):
    st = FakeYouTubeTV("agent")

    async def view(url, package):
        return RunResult(True, "", 0.0)          # the app ignores the link
    st.view = view
    e = _engine(tmp_path, st)
    e.yttv.settle_s = 0.0
    s = asyncio.run(_learn(e))
    assert s.phase == "failed" and "Live guide" in s.message


def test_start_needs_a_stick_with_youtube_tv(tmp_path):
    e = _engine(tmp_path)
    ok, msg = e.yttv.start()
    assert not ok and "stick" in msg
    st = FakeYouTubeTV("agent")
    st.packages = {}
    e.control.sticks = [st]
    ok, msg = e.yttv.start()
    assert not ok and "isn't installed" in msg


def test_first_pairing_learns_once_when_the_tv_is_free(tmp_path, monkeypatch):
    st = FakeYouTubeTV("agent")
    e = _engine(tmp_path, st)
    real_sleep = asyncio.sleep

    async def quick(s):
        await real_sleep(0)
    monkeypatch.setattr(yttv_learn.asyncio, "sleep", quick)

    async def go():
        assert e.yttv.first_pair(st.host)
        await e.yttv._task
        assert not e.yttv.first_pair(st.host)       # once ever
    asyncio.run(go())
    assert e.yttv.state.phase == "done" and e.channels.scan_log["why"] == "first pairing"


# --- passive -----------------------------------------------------------------------------------------------------

def test_passive_learns_what_you_tuned_yourself(tmp_path):
    st = FakeYouTubeTV("agent", start=2)
    st.screen = "player"
    e = _engine(tmp_path, st)

    async def go():
        assert await e.yttv.passive(st, PKG + "/.Main", 1000.0)
        st.focus = 0
        assert not await e.yttv.passive(st, PKG + "/.Main", 1005.0)    # not again so soon
        assert await e.yttv.passive(st, PKG + "/.Main", 1100.0)
        assert not await e.yttv.passive(st, "com.netflix.ninja/.Main", 1200.0)
    asyncio.run(go())
    assert e.channels.codes == {"fox": "foxFOXfox12", "espn": "Ss3IZh2dQ2Y"}
    assert e.channels.code_how["fox"] == "playing"


def test_passive_never_takes_another_channels_code(tmp_path):
    st = FakeYouTubeTV("agent", start=2)
    st.screen = "player"
    e = _engine(tmp_path, st)
    e.channels.set_code_from_link("espn", "foxFOXfox12")   # (a code already in use elsewhere)
    assert not asyncio.run(e.yttv.passive(st, PKG, 1000.0))
    assert "fox" not in e.channels.codes


def test_tv_watch_runs_the_passive_look(tmp_path):
    st = FakeYouTubeTV("agent", start=3)
    st.screen = "player"
    e = _engine(tmp_path, st)
    e.cfg.update({"mode": {"dry_run": False}})
    e.control.on_app = "youtubetv"

    async def go():
        e.tv._next_look = 0
        await e.tv.step()
    asyncio.run(go())
    assert e.channels.codes.get("fs1") == "fs1FS1fs1_1"


# --- the phone ---------------------------------------------------------------------------------------------------

def test_phone_endpoints(tmp_path):
    e = _engine(tmp_path)
    c = TestClient(build_app(e))
    r = c.post("/api/channels/learn", json={}).json()
    assert r["ok"] is False and "stick" in r["message"]
    r = c.get("/api/channels/learn").json()
    assert r["ok"] and r["running"] is False and r["last"] == {}
    v = c.get("/api/channels").json()
    assert v["learn"]["stick"] is False and v["learn"]["running"] is False
    assert c.post("/api/channels/learn", json={"stop": True}).json()["ok"] is False
    json.dumps(v)
