"""AgentStick speaks the agent app's protocol (android/.../Router.kt) and drives the normal tuners."""
import asyncio
import json

import httpx

from redzone.tuners.agent import AgentStick
from redzone.tuners.tuners import TUNERS

YTTV = "com.amazon.firetv.youtube.tv"


class FakeAgent:
    def __init__(self, token="TOK"):
        self.token = token
        self.calls = []
        self.playing = False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append((req.method, path, req.content.decode() or dict(req.url.params)))
        if req.headers.get("x-rz-token") != self.token:
            return httpx.Response(401, json={"ok": False, "out": "wrong token"})
        if path == "/info":
            return httpx.Response(200, json={"ok": True, "model": "AFTKM", "os": "Fire OS 8", "name": "Living room",
                                             "packages": {"youtubetv": YTTV, "prime": "", "espn": ""},
                                             "perms": {"accessibility": True, "notifications": True, "overlay": True}})
        if path == "/view":
            self.playing = True
            return httpx.Response(200, json={"ok": True, "out": "opened"})
        if path == "/playback":
            return httpx.Response(200, json={"state": "playing" if self.playing else "none",
                                             "pkg": YTTV if self.playing else None, "position": 1000})
        return httpx.Response(200, json={"ok": True, "out": ""})


def _stick(agent, token="TOK"):
    st = AgentStick("192.168.1.50", token=token)
    st._client = httpx.AsyncClient(transport=httpx.MockTransport(agent), headers={"X-RZ-Token": token})
    return st


def test_connect_reads_model_apps_and_permissions():
    st = _stick(FakeAgent())
    assert asyncio.run(st.connect())
    assert st.host == "192.168.1.50:8779"
    assert st.name == "Fire TV Stick 4K (2023)" and st.os == "Fire OS 8"
    assert st.packages == {"youtubetv": YTTV} and st.perms["notifications"]
    assert st.controllable


def test_wrong_token_is_unauthorized():
    st = _stick(FakeAgent(token="RIGHT"), token="WRONG")
    assert not asyncio.run(st.connect())
    assert st.state == "unauthorized" and not st.controllable


def test_youtube_tv_tune_through_the_agent():
    agent = FakeAgent()
    st = _stick(agent)

    async def go():
        await st.connect()
        return await TUNERS["youtubetv"].tune(st, "espn-code", "youtubetv:espn")

    res = asyncio.run(go())
    assert res.ok, res
    view = next(c for c in agent.calls if c[1] == "/view")
    assert json.loads(view[2]) == {"url": "https://tv.youtube.com/watch/espn-code", "package": YTTV}
    keys = [json.loads(b)["codes"] for _, p, b in agent.calls if p == "/keys"]
    assert ["KEYCODE_WAKEUP"] in keys


def test_seek_overlay_and_no_shell():
    agent = FakeAgent()
    st = _stick(agent)

    async def go():
        return (await st.seek_back(90, "KEYCODE_MEDIA_REWIND", 10), await st.overlay("hi", 5),
                await st.shell("rm -rf /"))

    seek, ov, sh = asyncio.run(go())
    assert seek and ov and not sh.ok
    assert json.loads(next(c for c in agent.calls if c[1] == "/seek_back")[2])["seconds"] == 90


def test_offline_agent():
    def down(req):
        raise httpx.ConnectError("no route")
    st = _stick(down)
    assert not asyncio.run(st.connect()) and st.state == "offline"
    assert asyncio.run(st.playback()) == {"state": "none", "pkg": None, "position": None}


def test_remote_events_and_back_capture_banner():
    async def go():
        seen = {}

        def agent(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/remote_events":
                seen["since"] = req.url.params.get("since")
                return httpx.Response(200, json={"now": 5000, "events": [{"t": 4990, "key": "BACK", "long": False,
                                                                           "captured": True}, "junk"]})
            if req.url.path == "/overlay":
                seen["overlay"] = json.loads(req.content)
                return httpx.Response(200, json={"ok": True})
            return httpx.Response(404, text="no such endpoint")
        st = _stick(agent)
        now, ev = await st.remote_events(4000)
        assert seen["since"] == "4000" and now == 5000 and ev == [{"t": 4990, "key": "BACK", "long": False, "captured": True}]
        assert await st.overlay("Switching in 5s", 5, capture_back=True)
        assert seen["overlay"]["capture_back"] is True
        assert "icon" not in seen["overlay"]
        assert await st.overlay("Auto-switching paused", 3, icon="phone")     # drawn by the app, no emoji
        assert seen["overlay"]["icon"] == "phone" and seen["overlay"]["text"] == "Auto-switching paused"
        assert await st.overlay("hi", 3, icon="fireworks") and "icon" not in seen["overlay"]
        assert await st.overlay("🏈 your WR: 34-yd catch · CIN @ BAL", 6)          # emoji may be boxes on the stick
        assert seen["overlay"]["text"] == "your WR: 34-yd catch · CIN @ BAL"

        def old(req):   # an agent app from before remote events
            return httpx.Response(404, text="no such endpoint")
        assert await _stick(old).remote_events(77) == (77, [])
    asyncio.run(go())


def test_remote_events_can_ask_the_app_to_hold_the_request():
    async def go():
        seen = {}

        def agent(req: httpx.Request) -> httpx.Response:
            seen.update(req.url.params)
            seen["timeout"] = req.extensions.get("timeout", {}).get("read")
            return httpx.Response(200, json={"now": 9000, "events": []})
        st = _stick(agent)
        assert await st.remote_events(8000, wait_ms=1500) == (9000, [])
        assert seen["since"] == "8000" and seen["wait_ms"] == "1500"
        assert seen["timeout"] >= 4.5                       # longer than the wait, so a held request never times out
        seen.clear()
        await st.remote_events(8000)
        assert "wait_ms" not in seen                       # a plain read, as before
    asyncio.run(go())
