"""The clip box: AgentStick.clip / clip_stop / clip_state against the pretend Pulse TV app (tests/pulse_tv_sim.py),
and the other tuners' stubs. Same protocol as android/.../ClipBox.kt and Router.kt."""
import asyncio

import httpx

from redzone.tuners.adb import Stick
from redzone.tuners.agent import AgentStick, clip_body
from redzone.tuners.samsung import SamsungStick
from tests.pulse_tv_sim import PulseTV, virtual_time

URL = "https://cdn.example/kc-td.mp4"
SPEC = {"id": "c-123", "url": URL, "start_s": 0, "dur_s": 18.0, "title": "TD", "sub": "KC · Mahomes 12-yd pass",
        "color": "#E31837", "team": "KC", "game": "KC 21 – BUF 17 · Q3",
        "box": {"x": 0.62, "y": 0.06, "w": 0.35, "h": 0.35}, "audio": False, "enter": "slide", "exit": "slide"}


def _stick(tv):
    st = AgentStick("tv", token="T")
    st._client = httpx.AsyncClient(transport=httpx.MockTransport(tv), headers={"X-RZ-Token": "T"})
    return st


def test_clip_body_cleans_the_spec():
    b = clip_body({**SPEC, "title": "TD 🏈", "box": {"x": 0.1, "y": True, "w": "big"}, "enter": "spin", "extra": [1]})
    assert b["id"] == "c-123" and b["url"] == URL and b["audio"] is False
    assert b["title"] == "TD"                       # no emoji on the TV
    assert b["box"] == {"x": 0.1}
    assert "enter" not in b and "extra" not in b
    assert clip_body({"id": "a", "url": "file:///x.mp4"}) is None
    assert clip_body({"url": URL}) is None
    assert clip_body("nope") is None


def test_clip_lifecycle_against_the_sim(monkeypatch):
    with virtual_time(monkeypatch) as loop:
        tv = PulseTV(streams={})
        st = _stick(tv)

        async def go():
            assert await st.connect()
            assert st.clips and getattr(st, "clips", False)
            assert (await st.clip_state())["state"] == "idle"
            assert await st.clip(SPEC)
            seen = [(await st.clip_state())["state"]]
            await asyncio.sleep(1.0)
            s = await st.clip_state()
            seen.append(s["state"])
            assert s["id"] == "c-123" and 0 < s["pos_s"] < 18 and s["dur_s"] == 18.0
            await asyncio.sleep(18.0)
            seen.append((await st.clip_state())["state"])
            await st._client.aclose()
            return seen

        assert loop.run_until_complete(go()) == ["loading", "playing", "ended"]
        body = next(b for _, m, p, b in tv.calls if p == "/clip" and m == "POST")
        assert body["box"]["x"] == 0.62 and body["audio"] is False
        t0 = tv.clip_log[0][0]
        assert tv.clip_at(t0 + 5) == "c-123"
        assert tv.frame_at(t0 + 5).clip == "c-123"
        assert tv.clip_at(t0 + 0.6 + 18 + 0.6) is None      # gone after the last-frame hold


def test_replace_stop_and_error(monkeypatch):
    with virtual_time(monkeypatch) as loop:
        tv = PulseTV(streams={}, clip_fail={"https://cdn.example/missing.mp4"})
        st = _stick(tv)

        async def go():
            await st.connect()
            await st.clip(SPEC)
            await asyncio.sleep(2)
            await st.clip({**SPEC, "id": "c-124"})            # replaces (a crossfade on the TV)
            assert (await st.clip_state())["id"] == "c-124"
            assert await st.clip_stop("c-123")                 # not the one up: a no-op
            assert (await st.clip_state())["id"] == "c-124"
            assert await st.clip_stop("c-124", exit="fade")
            assert (await st.clip_state())["state"] == "idle"
            await st.clip({**SPEC, "id": "bad", "url": "https://cdn.example/missing.mp4"})
            await asyncio.sleep(1.5)
            s = await st.clip_state()
            await st._client.aclose()
            return s

        s = loop.run_until_complete(go())
        assert s["state"] == "error" and s["id"] == "bad" and s["err"]
        assert [b["id"] for _, b in tv.paths("/clip/stop")] == ["c-123", "c-124"]
        assert tv.paths("/clip/stop")[1][1]["exit"] == "fade"


def test_older_app_without_the_clip_box(monkeypatch):
    with virtual_time(monkeypatch) as loop:
        tv = PulseTV(streams={}, clips=False)
        st = _stick(tv)

        async def go():
            await st.connect()
            out = (st.clips, await st.clip(SPEC), await st.clip_stop("c-123"), await st.clip_state())
            await st._client.aclose()
            return out

        clips, played, stopped, state = loop.run_until_complete(go())
        assert clips is False and played is False and stopped is False and state["state"] == "idle"
        assert not tv.paths("/clip")          # nothing was even asked


def test_agent_handles_junk_answers():
    def junk(req):
        if req.url.path == "/info":
            return httpx.Response(200, json={"ok": True, "model": "AFTKM", "features": ["clip"]})
        if req.url.path == "/clip" and req.method == "GET":
            return httpx.Response(200, json={"state": "dancing"})
        return httpx.Response(500, text="boom")

    st = _stick(junk)

    async def go():
        await st.connect()
        out = (await st.clip(SPEC), await st.clip_state())
        await st._client.aclose()
        return out

    played, state = asyncio.run(go())
    assert played is False and state == {"id": None, "state": "idle", "pos_s": 0.0, "dur_s": 0.0, "err": ""}


def test_other_tuners_have_no_clip_box():
    for st in (Stick("1.2.3.4"), SamsungStick.__new__(SamsungStick)):
        assert getattr(st, "clips", False) is False
        assert asyncio.run(st.clip(SPEC)) is False
        assert asyncio.run(st.clip_stop("c-123")) is False
        assert asyncio.run(st.clip_state())["state"] == "idle"


# ------------------------------------------------------------------ the field test's clip box step

class _ClipStick:
    """Just enough of the Pulse TV app for redzone.fieldtest.clip_box."""
    kind, version = "agent", "0.8.0"

    def __init__(self, clips=True, fail=False):
        self.clips, self.fail = clips, fail
        self.sent, self.stops, self.cur = [], [], None

    async def clip(self, spec):
        self.sent.append(spec)
        self.cur = spec["id"]
        return True

    async def clip_stop(self, id, exit="slide"):
        self.stops.append((id, exit))
        return True

    async def clip_state(self):
        if self.cur is None:
            return {"id": None, "state": "idle", "pos_s": 0.0, "dur_s": 0.0, "err": ""}
        return {"id": self.cur, "state": "error" if self.fail else "playing", "pos_s": 1.0, "dur_s": 8.0,
                "err": "ERROR_CODE_IO_BAD_HTTP_STATUS" if self.fail else ""}


async def test_field_test_clip_box_step(tmp_path):
    from redzone import fieldtest as ftm
    rep = ftm.Report(tmp_path / "firetv_report.txt")
    seq = iter("yyyyy")
    ft = ftm.FieldTest(rep, ask_fn=lambda q: next(seq), say_fn=lambda s: None)
    st = _ClipStick()
    await ft.step("Clip box", lambda: ftm.clip_box(ft, st, hold_s=0.01), 20)
    assert [s["id"] for s in st.sent] == ["ft-clip-1", "ft-clip-2"]
    assert all(s["enter"] == "slide" and not s.get("audio") for s in st.sent)
    assert st.stops == [("ft-clip-2", "slide")]
    assert ("clip box", True, "") in rep.results
    assert "slid in=y" in rep.text()


async def test_field_test_clip_box_records_a_no_and_an_old_app(tmp_path):
    from redzone import fieldtest as ftm
    rep = ftm.Report(tmp_path / "firetv_report.txt")
    seq = iter("yynyy")
    ft = ftm.FieldTest(rep, ask_fn=lambda q: next(seq), say_fn=lambda s: None)
    await ft.step("Clip box", lambda: ftm.clip_box(ft, _ClipStick(), hold_s=0.01), 20)
    assert ("clip box", False, "crossfade") in rep.results
    rep2 = ftm.Report(tmp_path / "r2.txt")
    ft2 = ftm.FieldTest(rep2, ask_fn=lambda q: "y", say_fn=lambda s: None)
    await ft2.step("Clip box", lambda: ftm.clip_box(ft2, _ClipStick(clips=False), hold_s=0.01), 20)
    assert rep2.results[-1][1] is None
