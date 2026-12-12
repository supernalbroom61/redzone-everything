"""The phone and the TV, end to end: a tap on the phone reaches the TV (and every phone) at once, the remote
shows on the phone at once, nothing is done twice, and the phone always shows what the TV shows.

The stick is a fake Pulse TV app: it records when each banner, graphic and tune arrives. Latencies are printed
(pytest -s) and checked against the 300 ms budget with a wide margin, so a slow test machine doesn't flake.
"""
import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from redzone.channels import ChannelMap
from redzone.config import Config
from redzone.engine import Engine
from redzone.models import League
from redzone.sources import espn
from redzone.store import Store
from redzone.tuners.tuners import TuneResult
from redzone.web.server import build_app

FIX = Path(__file__).parent / "fixtures"
BUDGET_S = 0.3


class FakeTV:
    """The Pulse TV app on a Fire TV stick, as the brain sees it."""
    kind = "agent"
    host = "tv:8779"
    name = "Living room"
    model = "AFTKM"
    os = "Fire OS 8"
    version = "0.5.0"
    perms: dict = {}
    last_ok = 0.0
    state = "connected"
    controllable = True
    graphics = {"bumper", "live", "replay", "scorebug", "headsup", "clear"}
    can_rewind = True
    reports_media = True

    def __init__(self, hold_requests=True):
        self.packages = {"youtubetv": "com.amazon.firetv.youtube.tv", "prime": "com.amazon.firebat"}
        self.fg = "com.amazon.firetv.youtube.tv/.Main"
        self.events: list[dict] = []
        self.got: list[tuple[float, str, object]] = []   # (perf_counter, what, detail)
        self.clock = 1_000_000
        self.hold_requests = hold_requests
        self._pressed: asyncio.Event | None = None

    def _note(self, what, detail):
        self.got.append((time.perf_counter(), what, detail))

    def banners(self):
        return [d for _, w, d in self.got if w == "banner"]

    # -- remote --
    def press(self, key, long=False, captured=False, ago_ms=0):
        self.clock += 50
        self.events.append({"t": self.clock - ago_ms, "key": key, "long": long, "captured": captured})
        if self._pressed is not None:
            self._pressed.set()

    async def remote_events(self, since_ms=0, wait_ms=0):
        if self._pressed is None:
            self._pressed = asyncio.Event()
        new = [e for e in self.events if e["t"] > since_ms]
        if not new and wait_ms and self.hold_requests:
            self._pressed.clear()
            try:
                await asyncio.wait_for(self._pressed.wait(), wait_ms / 1000)
            except asyncio.TimeoutError:
                pass
            new = [e for e in self.events if e["t"] > since_ms]
        return self.clock, new

    # -- screen --
    async def foreground(self):
        return self.fg

    async def playback(self, package=None):
        return {"state": "playing", "pkg": package, "position": 1, "title": "ESPN"}

    async def overlay(self, text, seconds=8.0, capture_back=False, **graphic):
        self._note("banner", text)
        return True

    async def graphic(self, kind, seconds=0.0, **fields):
        self._note("graphic", kind)
        return True


class Clock:
    """A fake clock for the heads-up and race tests."""
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _engine(tmp_path, tv=None, heads_up_s=5):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"mode": {"dry_run": False}, "remote": {"heads_up_s": heads_up_s}})
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    e.channels = ChannelMap(tmp_path / "channels.json")
    e.control.channels = e.channels
    for g in espn.parse_scoreboard(League.NFL, json.loads((FIX / "espn_nfl_scoreboard_2026-11-02.json").read_text())):
        e.merger.update("espn_scoreboard", g)
    tv = tv or FakeTV()
    e.control.sticks = [tv]
    e.control.on_app = "youtubetv"

    async def tune(st, target, replay_back_s, game=None):
        st._note("tune", target)
        return TuneResult(True, target, 0.01, ["opened"], how="media")
    e.control._tune = tune
    e.decide()
    return e, tv


def _games(e, n=3):
    """Games with a channel (all finished on this fixture night, so Auto never moves on its own)."""
    out = [gid for gid, w in e.where.items() if getattr(w, "target", None)]
    assert len(out) >= n
    return out[:n]


class Phone:
    """A phone's live stream, as the engine sees it: records when each push arrives."""
    def __init__(self, e):
        self.q: asyncio.Queue = asyncio.Queue()
        self.at: list[tuple[float, dict]] = []
        orig = self.q.put_nowait

        def put(item):
            if item[0] == "state":
                self.at.append((time.perf_counter(), json.loads(item[1])))
            orig(item)
        self.q.put_nowait = put
        e.subscribers.add(self.q)

    def first(self, pred, after=0.0):
        return next(((t, s) for t, s in self.at if t >= after and pred(s)), (None, None))


# ---------------------------------------------------------------------------------- phone -> TV

def test_a_phone_tap_reaches_the_tv_and_every_phone_within_budget(tmp_path):
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)
    with TestClient(build_app(e)) as c:
        other = Phone(e)                     # someone else's phone on the couch
        c.post("/api/action", json={"action": "watch", "game_id": a, "id": "warm"})   # warm up
        time.sleep(0.2)
        t0 = time.perf_counter()
        r = c.post("/api/action", json={"action": "watch", "game_id": b, "id": "p-1"}).json()
        t_resp = time.perf_counter()
        deadline = t0 + 2
        while time.perf_counter() < deadline and not any(w == "tune" and d.endswith(e.where[b].target.split(":")[1])
                                                         for t, w, d in tv.got if t >= t0):
            time.sleep(0.005)
        t_tv = next(t for t, w, d in tv.got if t >= t0 and w in ("graphic", "tune"))   # the bumper goes up first
        t_push, s = other.first(lambda s: (s.get("now") or {}).get("game_id") == b, after=t0)
    assert r["ok"] and r["state"]["now"]["game_id"] == b and r["state"]["rev"] == r["rev"]
    assert s is not None and s["mode"]["last_cmd"]["by"] == "phone"
    lat = {"answer": t_resp - t0, "tv": t_tv - t0, "other phone": t_push - t0}
    print("phone -> TV latency (ms):", {k: round(v * 1000, 1) for k, v in lat.items()})
    assert all(v < BUDGET_S for v in lat.values()), lat


def test_phone_actions_show_a_short_note_on_the_tv(tmp_path):
    e, tv = _engine(tmp_path)
    with TestClient(build_app(e)) as c:
        t0 = time.perf_counter()
        c.post("/api/action", json={"action": "pause", "id": "n-1"})
        c.post("/api/action", json={"action": "resume", "id": "n-2"})
        c.post("/api/action", json={"action": "vote", "value": 1, "id": "n-3"})   # the room doesn't need this
        deadline = time.perf_counter() + 1
        while time.perf_counter() < deadline and len(tv.banners()) < 2:
            time.sleep(0.005)
        t_first = next(t for t, w, _ in tv.got if w == "banner")
    assert tv.banners() == ["Auto-switching paused", "Back on autopilot"]   # plain text: the phone icon is drawn
    print("phone -> TV note (ms):", round((t_first - t0) * 1000, 1))
    assert t_first - t0 < BUDGET_S


def test_the_same_command_twice_is_done_once(tmp_path):
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)
    e.decider.current = a
    with TestClient(build_app(e)) as c:
        r1 = c.post("/api/action", json={"action": "skip", "id": "s-1"}).json()
        r2 = c.post("/api/action", json={"action": "skip", "id": "s-1"}).json()   # the phone retried after a blip
    assert r1["ok"] and r2["ok"] and r2.get("dup") is True and r2["message"] == r1["message"]
    assert list(e.skipped) == [a]                  # skipped once, not the next game too
    assert r2["state"]["rev"] >= r1["rev"]


def test_every_push_is_numbered_and_a_slow_phone_only_gets_the_newest(tmp_path):
    e, _ = _engine(tmp_path)
    q: asyncio.Queue = asyncio.Queue()
    e.subscribers.add(q)
    e.toast("hello")
    revs = []
    for _ in range(6):
        e.broadcast()
        revs.append(e.rev)
    assert revs == sorted(revs) and len(set(revs)) == 6
    items = []
    while not q.empty():
        items.append(q.get_nowait())
    states = [json.loads(d) for k, d in items if k == "state"]
    assert len(states) <= 3 and states[-1]["rev"] == revs[-1]     # never a pile of stale states
    assert ("toast", json.dumps({"text": "hello", "level": "info"})) in items   # toasts are kept
    snap = e.snapshot()
    assert snap["rev"] == e.rev and snap["boot"] == e.boot


def test_the_stream_says_it_is_alive(tmp_path, monkeypatch):
    from redzone.web import server
    monkeypatch.setattr(server, "PING_S", 0.05)
    e, _ = _engine(tmp_path)
    app = build_app(e)
    with TestClient(app) as c:
        with c.stream("GET", "/api/stream") as r:
            seen = []
            for line in r.iter_lines():
                if line.startswith("event:"):
                    seen.append(line.split(":", 1)[1].strip())
                if "ping" in seen:
                    break
    assert seen[0] == "state" and "ping" in seen


# ---------------------------------------------------------------------------------- the phone shows the TV

def test_during_the_heads_up_the_phone_shows_the_game_still_on_tv(tmp_path):
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)

    async def go():
        e.decider.current, e.decider.since = a, time.time() - 60
        e.broadcast(force=True)   # the TV shows a
        e.decider.current = b     # Auto decided on b; the heads-up holds the TV on a
        fired = []
        assert e.tv.hold(b, a, lambda: fired.append(b))
        s = e.snapshot()
        assert s["now"]["game_id"] == a and s["now"]["since"]
        assert s["next"]["game_id"] == b and s["next"]["headsup"] and s["next"]["at"] == e.tv.pending["at"]
        assert s["mode"]["pending_switch"]["stay_on"] == e._name(a)
        assert next(g for g in s["games"] if g["id"] == a)["on_now"]
        e.tv.due(e.tv.pending["at"])           # the countdown ends: the switch goes out
        s = e.snapshot()
        assert fired == [b] and s["now"]["game_id"] == b and not s["next"]
    asyncio.run(go())


def test_the_heads_up_ends_on_time(tmp_path, monkeypatch):
    """The phone counts down to pending.at; the switch goes out within a tenth of a second of it."""
    e, tv = _engine(tmp_path, heads_up_s=5)
    a, b, _ = _games(e)
    clock = Clock()
    monkeypatch.setattr("redzone.tvwatch.time.time", clock)

    async def go():
        fired = []
        e.decider.current = b
        e.tv.hold(b, a, lambda: fired.append(clock.t))
        at = e.tv.pending["at"]
        assert at == clock.t + 5
        while not fired:          # the engine's quick loop: every 0.1 s
            clock.t += 0.1
            e.tv.due()
        lateness = fired[0] - at
        print("heads-up switch lateness (s):", round(lateness, 3))
        assert 0 <= lateness <= 0.1 + 1e-6
    asyncio.run(go())


def test_backed_off_shows_on_the_phone_and_who_did_what(tmp_path):
    e, tv = _engine(tmp_path)

    async def go():
        e.tv._next_look = 0
        await e.tv.step()
        tv.fg = "com.netflix.ninja/.MainActivity"
        e.tv._next_look = 0
        await e.tv.step()
        s = e.snapshot()["mode"]
        assert s["paused"] and s["backed_off"]["why"] == "you opened Netflix"
    asyncio.run(go())


# ---------------------------------------------------------------------------------- remote -> phone

def _remote_latency(tmp_path, hold_requests):
    e, tv = _engine(tmp_path, tv=FakeTV(hold_requests=hold_requests))
    phone = Phone(e)

    async def go():
        task = asyncio.create_task(e._remote_loop())
        await asyncio.sleep(0.05)           # first read: old presses aren't news
        await asyncio.sleep(0.3)
        t0 = time.perf_counter()
        tv.press("PLAY_PAUSE", long=True)
        while time.perf_counter() - t0 < 2 and not e.decider.user.paused:
            await asyncio.sleep(0.002)
        await asyncio.sleep(0.01)
        task.cancel()
        return t0
    t0 = asyncio.run(go())
    t, s = phone.first(lambda s: s["mode"]["paused"], after=t0)
    assert s is not None and s["mode"]["last_cmd"]["by"] == "remote" and s["mode"]["last_cmd"]["action"] == "pause"
    return t - t0


def test_a_remote_shortcut_shows_on_the_phone_at_once(tmp_path):
    lat = _remote_latency(tmp_path, hold_requests=True)
    print("remote -> phone latency, Pulse app holds the request (ms):", round(lat * 1000, 1))
    assert lat < 0.1


def test_older_apps_are_asked_often_enough(tmp_path):
    lat = _remote_latency(tmp_path, hold_requests=False)
    print("remote -> phone latency, older app polled (ms):", round(lat * 1000, 1))
    assert lat < BUDGET_S + 0.1


def test_a_remote_toggle_pressed_before_the_phone_change_isnt_applied_twice(tmp_path, monkeypatch):
    """Phone taps Pause; a moment earlier someone held Play/Pause on the remote (it reaches us after). Both
    meant "pause": Auto stays paused instead of the remote flipping it back on."""
    e, tv = _engine(tmp_path)
    clock = Clock()
    monkeypatch.setattr("redzone.tvwatch.time.time", clock)
    monkeypatch.setattr("redzone.engine.time.time", clock)

    async def go():
        await e.tv._remote(tv, clock.t)                # first read
        clock.t += 1; tv.clock += 1000
        e.command("pause", cmd_id="ph-1")              # the phone's Pause lands now
        clock.t += 0.2; tv.clock += 200
        tv.press("PLAY_PAUSE", long=True, ago_ms=600)  # pressed 0.6 s ago: before the phone's change
        await e.tv._remote(tv, clock.t)
        assert e.decider.user.paused
        await asyncio.sleep(0.01)
        assert tv.banners()[-1] == "Auto is already off", tv.banners()
        clock.t += 3; tv.clock += 3000
        tv.press("PLAY_PAUSE", long=True)              # a fresh press: does what it says
        await e.tv._remote(tv, clock.t)
        assert not e.decider.user.paused
        await asyncio.sleep(0)
    asyncio.run(go())


def test_skip_from_phone_and_remote_at_once_skips_one_game(tmp_path, monkeypatch):
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)
    clock = Clock()
    monkeypatch.setattr("redzone.tvwatch.time.time", clock)
    monkeypatch.setattr("redzone.engine.time.time", clock)

    async def go():
        await e.tv._remote(tv, clock.t)
        e.decider.current = a
        e.command("skip", cmd_id="ph-2")
        e.decider.current = b                          # Auto moved on to the next game
        clock.t += 0.3; tv.clock += 1000
        tv.press("FAST_FORWARD", long=True, ago_ms=500)
        await e.tv._remote(tv, clock.t)
        assert set(e.skipped) == {a}
        await asyncio.sleep(0)
    asyncio.run(go())


def test_stay_from_phone_and_remote_at_once(tmp_path):
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)

    async def go():
        await e.tv._remote(tv, time.time())
        e.decider.current = b
        e.tv.hold(b, a, lambda: None)
        tv.press("BACK", captured=True)
        await e.tv._remote(tv, time.time())
        r = e.command("stay", cmd_id="ph-3")           # the phone's Stay arrives second: fine, not an error
        assert r["ok"] and "Staying on" in r["message"] and e.decider.current == a
        await asyncio.sleep(0)
    asyncio.run(go())


def test_a_stay_just_after_the_switch_still_counts(tmp_path):
    """The new game came up a moment ago: within the grace window, Stay goes back (one more cut, covered)."""
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)

    async def go():
        e.decider.current = b
        e.tv.hold(b, a, lambda: None)
        e.tv.due(e.tv.pending["at"])                   # the countdown ran out a moment ago
        e.tv.landed(b, True)                           # ...and the new game is on
        r = e.command("stay", cmd_id="ph-4")
        assert r["ok"] and r["message"].startswith("Going back to") and e.decider.current == a
        await asyncio.sleep(0.05)
        assert any(w == "tune" for _, w, _ in tv.got)
        e.tv._stayed = None                            # a while later...
        assert e.command("stay", cmd_id="ph-5")["ok"] is False   # long after: nothing to call off
    asyncio.run(go())


def test_a_stay_after_the_grace_window_keeps_the_new_game(tmp_path):
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)

    async def go():
        e.decider.current = b
        e.tv.hold(b, a, lambda: None)
        e.tv.due(e.tv.pending["at"])
        e.tv._fired["landed"] = time.time() - 10       # it's been on for a while: a Stay now would be a second cut
        assert e.command("stay", cmd_id="ph-6")["ok"] is False
        assert e.decider.current == b and not any(w == "tune" for _, w, _ in tv.got)
    asyncio.run(go())


def test_a_stay_before_the_new_channel_came_up_calls_the_tune_off_under_the_cover(tmp_path):
    """The switch went out but the tune is still running: no second cut. The tune is replaced by one back to the
    old game, under the same cover, and the decider is told the switch never happened (a Stay)."""
    e, tv = _engine(tmp_path)
    a, b, _ = _games(e)
    sent = []

    async def go():
        e.decider.current = b
        e.tv.hold(b, a, lambda: None)
        e.tv.due(e.tv.pending["at"])
        e.control._task = asyncio.get_running_loop().create_future()      # still tuning to b
        e._act_manual = lambda gid, replay=None, kind="user": sent.append((gid, kind))
        r = e.command("stay", cmd_id="ph-7")
        assert r["ok"] and r["message"].startswith("Staying on") and e.decider.current == a
        assert sent == [(a, "stay")]
        assert e.decider.history[-1][2] == "user"                         # hands off for a bit, as with any Stay
        e.control._task.cancel()
    asyncio.run(go())


def test_older_sticks_without_wait_still_work(tmp_path):
    """A stick whose remote_events doesn't take wait_ms (a test fake, an old relay) is just asked again."""
    e, tv = _engine(tmp_path)

    async def old(since_ms=0):
        return tv.clock, [x for x in tv.events if x["t"] > since_ms]

    async def go():
        tv.remote_events = old
        await e.tv.remote_poll()
        tv.press("PLAY_PAUSE", long=True)
        await e.tv.remote_poll()
        assert e.decider.user.paused
    asyncio.run(go())
