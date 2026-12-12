"""The switch itself on a stick: the link goes to the running app, and "playing" means the NEW stream.

YouTube TV keeps playing the old channel for a moment after the link, so the bumper must not come down on
that. A Samsung TV can't tell us, so it keeps the old rule (an app on screen counts as playing)."""
import asyncio
import json

import httpx
import pytest

from redzone.tuners import tuners as tn
from redzone.tuners.adb import RunResult, Stick, parse_media_sessions
from redzone.tuners.agent import AgentStick
from redzone.tuners.tuners import TUNERS, landed

YTTV = "com.amazon.firetv.youtube.tv"


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- is it the new stream?

def P(state="playing", pkg=YTTV, title=None, age=None):
    d = {"state": state, "pkg": pkg, "position": 1000, "title": title}
    if age is not None:
        d["age_ms"] = age
    return d


def test_nothing_was_playing_so_playing_is_the_new_stream():
    assert landed(None, P(), 0.2, False) == "started"
    assert landed(P("none", None), P(), 0.2, False) == "started"
    assert landed(P(pkg="com.amazon.firebat"), P(), 0.2, False) == "started"     # came from Prime


def test_the_old_channel_still_playing_is_not_the_cut():
    before = P(title="ESPN")
    assert landed(before, P(title="ESPN"), 0.5, False) == ""
    assert landed(before, P("buffering"), 0.5, False) == ""


def test_the_change_shows_as_a_gap_a_new_title_or_a_fresh_state():
    before = P(title="ESPN", age=60000)
    assert landed(before, P(title="ESPN"), 1.0, True) == "reloaded"
    assert landed(before, P(title="FOX"), 1.0, False) == "new title"
    assert landed(before, P(title="ESPN", age=400), 1.0, False) == "new state"
    # An app that refreshes its state all the time proves nothing by it.
    assert landed(P(title="ESPN", age=200), P(title="ESPN", age=100), 1.0, False) == ""


def test_a_stick_that_never_shows_the_change_still_lands_after_a_while():
    assert landed(P(), P(), tn.STALE_S + 0.1, False) == "assumed"


# ---------------------------------------------------------------- through the Pulse app

class ChannelChangeAgent:
    """YouTube TV already playing ESPN; after the link it plays ESPN a moment more, buffers, then FOX."""

    def __init__(self, frames, screen=""):
        self.frames, self.screen = list(frames), screen
        self.calls = []
        self.viewed = False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append(path)
        if path == "/info":
            return httpx.Response(200, json={"ok": True, "model": "AFTKM", "packages": {"youtubetv": YTTV}})
        if path == "/view":
            self.viewed = True
            return httpx.Response(200, json={"ok": True, "out": "opened"})
        if path == "/playback":
            f = self.frames.pop(0) if self.viewed and len(self.frames) > 1 else self.frames[0]
            return httpx.Response(200, json=f)
        if path == "/screen_text":
            return httpx.Response(200, json={"text": self.screen})
        return httpx.Response(200, json={"ok": True, "out": ""})


def _agent(agent):
    st = AgentStick("192.168.1.50", token="T")
    st._client = httpx.AsyncClient(transport=httpx.MockTransport(agent), headers={"X-RZ-Token": "T"})
    st.poll_s = 0.01
    return st


def test_agent_waits_through_the_old_channel_for_the_new_one():
    espn = {"state": "playing", "pkg": YTTV, "position": 5, "title": "ESPN", "age_ms": 90000}
    agent = ChannelChangeAgent([espn, espn, espn, {"state": "buffering", "pkg": YTTV, "position": 0},
                                {"state": "playing", "pkg": YTTV, "position": 0, "title": "FOX", "age_ms": 50}])

    async def go():
        st = _agent(agent)
        await st.connect()
        return await TUNERS["youtubetv"].tune(st, "fox-code", "youtubetv:fox")
    res = run(go())
    assert res.ok and res.how == "reloaded"
    # before the link, then three looks at the old channel and the buffering before the new one counts
    assert agent.calls.count("/playback") == 6
    assert any("playing (reloaded" in s for s in res.steps)


def test_agent_playback_passes_the_state_age_on():
    agent = ChannelChangeAgent([{"state": "playing", "pkg": YTTV, "position": 5, "title": "ESPN", "age_ms": 1234}])
    st = _agent(agent)
    assert run(st.playback(YTTV))["age_ms"] == 1234
    old = ChannelChangeAgent([{"state": "playing", "pkg": YTTV, "position": 5}])     # Pulse TV 0.4
    assert "age_ms" not in run(_agent(old).playback(YTTV))


def test_agent_clears_whos_watching_early_while_the_cover_is_up(monkeypatch):
    monkeypatch.setattr(tn, "PROMPT_FIRST_S", 0.0)
    none = {"state": "none", "pkg": None, "position": None}
    agent = ChannelChangeAgent([none] + [none] * 3 + [{"state": "playing", "pkg": YTTV, "position": 0}],
                               screen="Who's watching? | Dom | Guest")

    async def go():
        st = _agent(agent)
        await st.connect()
        return await TUNERS["youtubetv"].tune(st, "fox-code", "youtubetv:fox")
    res = run(go())
    assert res.ok and "cleared prompt: who's watching" in res.steps


# ---------------------------------------------------------------- over adb

DUMPSYS = """
  YouTube TV com.amazon.firetv.youtube.tv/MediaSession (userId=0)
    package=com.amazon.firetv.youtube.tv
    active=true
    state=PlaybackState {state=3, position=4211, buffered position=0, speed=1.0, updated=120500, actions=847}
    metadata: size=3, description=FOX, NFL on FOX, null
  Prime com.amazon.firebat/Prime (userId=0)
    package=com.amazon.firebat
    state=PlaybackState {state=2, position=10, buffered position=0, speed=0.0, updated=100000, actions=1}
RZ_UPTIME
123.50 400.00
"""


def test_adb_reads_title_and_how_long_ago_the_state_was_set():
    pb = parse_media_sessions(DUMPSYS, YTTV)
    assert pb == {"state": "playing", "pkg": YTTV, "position": 4211, "title": "FOX", "age_ms": 3000}
    prime = parse_media_sessions(DUMPSYS, "com.amazon.firebat")
    assert prime["state"] == "paused" and "title" not in prime
    assert parse_media_sessions("", YTTV) == {"state": "none", "pkg": None, "position": None}


class FakeAdb(Stick):
    def __init__(self):
        super().__init__("10.0.0.5:5555")
        self.cmds = []

    async def shell(self, cmd, timeout=8.0):
        self.cmds.append(cmd)
        return RunResult(True, "", 0.0)


def test_adb_sends_the_link_to_the_running_app_and_never_closes_it():
    st = FakeAdb()
    run(st.view("https://tv.youtube.com/watch/abc", YTTV))
    cmd = st.cmds[0]
    assert "--activity-single-top" in cmd and "am start" in cmd
    assert "force-stop" not in cmd and " -S " not in cmd


@pytest.mark.parametrize("cls", [AgentStick, Stick])
def test_sticks_that_report_media_get_the_new_stream_rule(cls):
    assert cls("1.2.3.4").reports_media


def test_a_samsung_keeps_the_old_rule():
    from redzone.tuners.samsung import SamsungStick
    assert not getattr(SamsungStick("1.2.3.4"), "reports_media", False)


def test_agent_view_body_is_unchanged():
    seen = []

    def h(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "out": "opened"})
    st = _agent(h)
    assert run(st.view("https://tv.youtube.com/watch/abc", YTTV)).ok
    assert seen == [{"url": "https://tv.youtube.com/watch/abc", "package": YTTV}]
