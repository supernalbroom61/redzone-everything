"""The whole show, start to finish: the real Engine and Controller drive a pretend Pulse TV app (tests/pulse_tv_sim.py)
through a scripted NFL window, and we watch what the viewer would see.

Three games: DAL @ PHI on ESPN (home), KC @ BUF on NFL Network, GB @ CHI on Peacock (a link Pulse learned).
What happens, in pretend seconds:
    2  Pulse puts DAL @ PHI on                         (no heads-up: nothing was on)
   14  a big PHI play: it airs during the heads-up below, so you SEE it (never replayed)
   40  KC @ BUF touchdown coming up: heads-up, then the covered cut       (KC TD airs while you watch)
   70  DAL interception, 78 pick-six TD: back to back, both missed on KC @ BUF
  120  replay: back to DAL @ PHI, rewound to the INT, through the TD, REPLAY bug, then back to live
  180  commercial break: a live look at GB @ CHI on Peacock (a streaming app, not YouTube TV)
  230  Pulse wants KC @ BUF, you press Back during the heads-up: it stays
  236  a big PHI play while you're on Peacock (missed)
  260  red-zone drive: back to DAL @ PHI (YouTube TV was in the background with the old channel)
  300  replay of that missed play on the game already on screen: no re-tune, just the rewind; then straight
       on to KC @ BUF (no heads-up over a replay: "stay" would leave the TV on old footage)
The decisions come from a script (the decider's pacing is tested on its own), through the decider's own
bookkeeping, so what counts as "missed" is the decider's real judgement of what was on screen.
"""
import asyncio
import json
import time

import httpx
import pytest

from redzone.config import Config
from redzone.control import Outcome
from redzone.decider.decider import Candidate, Decision, Missed, State, urgency_of
from redzone.decider.screen import Event
from redzone.engine import Engine
from redzone.models import League
from redzone.store import Store
from redzone.tuners import screen_nav
from redzone.yttv_learn import ChannelLearner
from tests.conftest import nfl
from tests.pulse_tv_sim import BASE, YTTV, PulseTV, virtual_time

D = 30.0             # every channel's picture runs this far behind real life
PLAY = 10.0          # an NFL play, as the decider counts it
ESPN, NFLN = "ESPNxxxxx01", "NFLNxxxxx02"
PEACOCK_LINK = "https://www.peacocktv.com/watch/playback/live/gb-chi"
PEACOCK = "com.peacock.peacockfiretv"
TITLES = {"ESPN": "g1", "NFL Network": "g2", "Packers at Bears": "g3"}


class Director:
    """Plays the decider's part from a script: (t, "switch", game, kind) or (t, "replay", game, then).
    Switches and replays go through the decider's own _commit/_start_replay, and missed plays are found by its
    real _scan_missed, so its picture of what's on screen is the one under test."""

    def __init__(self, engine, script, urgency=False):
        self.e, self.dec = engine, engine.decider
        self.urgency = urgency      # mark urgent kinds as the real decider does (urgency_of)
        self.script = sorted(script, key=lambda x: x[0])
        self.then: dict[str, str] = {}
        self.replays: list[tuple[float, list]] = []     # (when, [play ids shown])
        self.empty: list[float] = []                    # a replay was due but nothing was missed

    def __call__(self, cands, redzone=None):
        dec, now = self.dec, time.time()
        dec._known.update({gid: x for gid, x in cands.items() if x.target})
        dec._target_of.update({gid: x.target for gid, x in cands.items() if x.target})   # as decide() does
        dec._scan_missed(cands, now)
        d = None
        if dec.replaying and now >= dec.replay_until:
            m = dec.replaying
            dec.done_replays.append(m)
            dec.replaying, dec.after_replay = None, True
            d = Decision(now, "switch", self.then.get(m.pid, m.game_id), "replay finished", State.WATCHING,
                         kind="home")
        elif self.script and self.script[0][0] <= now - BASE and not dec.replaying:
            _, action, gid, extra = self.script.pop(0)
            if action == "switch":
                d = Decision(now, "switch", gid, f"script: {extra}", State.WATCHING, kind=extra)
            else:
                q = sorted((m for m in dec.queue if m.game_id == gid and not m.replayed), key=lambda m: -m.value)
                if not q:
                    self.empty.append(now - BASE)
                else:
                    self.then[q[0].pid] = extra
                    d = Decision(now, "replay", gid, f"catch-up: {q[0].label}", State.REPLAY, kind="replay",
                                 replay=q[0])
        if d is None:
            return Decision(now, "stay", dec.current, "script", State.WATCHING)
        if self.urgency:
            d.urgency = urgency_of(d)
        if d.action == "switch":
            if d.target == dec.current and not dec.after_replay:
                return Decision(now, "stay", dec.current, "already here", State.WATCHING)
            dec._commit(d.target, kind=d.kind)
            dec.after_replay = False
        else:
            dec._start_replay(d.replay, cands, now)
            ride = [q.pid for q in self.e.decider.queue if q.game_id == gid]
            self.replays.append((now - BASE, [d.replay.pid], ride))
        dec.log.append(d)
        return d


class AdbOff:
    """The adb side of the stick: ADB debugging is off, so the Pulse TV app does everything."""
    kind = "adb"
    state = "offline"
    packages: dict = {}
    shells: list = []

    async def connect(self):
        return False


def play(gid, t, pid, label, kind, importance):
    return gid, t, Event(BASE + t, "play", label, big=True, pid=pid, play_kind=kind, importance=importance)


PLAYS = [play("g1", 14, "phi-sack", "Sack-fumble, PHI recovers", "turnover", 99),
         play("g2", 32, "kc-td", "Mahomes 22-yd TD to Kelce", "td", 90),
         play("g1", 70, "dal-int", "Prescott intercepted by DeJean", "turnover", 80),
         play("g1", 78, "phi-td", "DeJean 38-yd pick-six TD", "td", 95),
         play("g1", 236, "phi-4th", "Hurts 4th-down conversion", "other", 90)]
SCRIPT = [(2, "switch", "g1", "start"),
          (40, "switch", "g2", "must_see"),
          (120, "replay", "g1", "g1"),
          (180, "switch", "g3", "break_visit"),
          (230, "switch", "g2", "better"),
          (260, "switch", "g1", "home"),
          (300, "replay", "g1", "g2")]
END = 360.0


def _engine(tmp_path, heads_up_s=5):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.update({"mode": {"dry_run": False}, "agent": {"scorebug": True}, "sunday_ticket": False,
                "remote": {"heads_up_s": heads_up_s}})
    (tmp_path / "devices.json").write_text(json.dumps({"sticks": [
        {"kind": "agent", "host": "tv", "token": "T", "packages": {"youtubetv": YTTV}}]}))
    e = Engine(cfg, Store(tmp_path / "rz.db"), home=tmp_path, mac=False)
    e.decider._clock = e.delays._clock = time.time        # their default clocks were bound before the pretend one
    e.channels.codes.update({"espn": ESPN, "nflnetwork": NFLN})
    e.channels.game_links["g3"] = {"peacock": PEACOCK_LINK}
    e.merger.games["g1"] = nfl("g1", home="PHI", away="DAL", hs=14, as_=10, q=2, clock=400, broadcasts=["ESPN"])
    e.merger.games["g2"] = nfl("g2", home="BUF", away="KC", hs=17, as_=20, q=3, clock=600,
                               broadcasts=["NFL Network"])
    e.merger.games["g3"] = nfl("g3", home="CHI", away="GB", hs=3, as_=7, q=2, clock=200, broadcasts=["Peacock"])
    for target in ("youtubetv:espn", "youtubetv:nflnetwork", f"peacock:{PEACOCK_LINK}"):
        for v in (D - 1, D, D + 1):
            e.delays.calibrate(target, v)
    return e


def run_show(tmp_path, monkeypatch, heads_up_s=5, plays=PLAYS, script=SCRIPT, urgency=False, tv_kw=None,
             remote=((232.0, "BACK", False, True),)):
    tv = PulseTV(streams={ESPN: "ESPN", NFLN: "NFL Network", "peacocktv.com/watch/playback/live/gb-chi":
                          "Packers at Bears"},
                 packages={"youtubetv": YTTV, "peacock": PEACOCK}, **(tv_kw or {}))
    tv.remote.extend(remote)                                # "press Back to stay"
    learner_ran: list = []

    async def learn(self, st):
        learner_ran.append(time.time() - BASE)
    monkeypatch.setattr(ChannelLearner, "_learn", learn)
    monkeypatch.setitem(screen_nav._helpers, "tv", AdbOff())

    with virtual_time(monkeypatch) as loop:
        e = _engine(tmp_path, heads_up_s)
        director = Director(e, script, urgency)
        e.decider.decide = director

        async def show():
            c = e.control
            c.load_devices()
            st = c.sticks[0]
            st._client = httpx.AsyncClient(transport=httpx.MockTransport(tv), headers={"X-RZ-Token": "T"})
            assert await st.connect() and c.live_control
            e.yttv.first_pair("tv")                     # a freshly paired stick: learn the channels when free

            async def data():
                for gid, t, ev in sorted(plays, key=lambda p: p[1]):
                    await asyncio.sleep(max(0.0, BASE + t - time.time()))
                    e.decider.timeline(gid, League.NFL).events.append(ev)
            loops = [asyncio.ensure_future(x) for x in (e._decide_loop(), e._tv_loop(), data())]
            await asyncio.sleep(END)
            for t in loops:
                t.cancel()
            if c._task:
                await asyncio.gather(c._task, return_exceptions=True)
            rest = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for t in rest:
                t.cancel()
            await asyncio.gather(*rest, return_exceptions=True)
            tv.playing_now()
            await st._client.aclose()
            await e.fetcher._client.aclose() if getattr(e.fetcher, "_client", None) else None
        loop.run_until_complete(show())
    return e, tv, director, learner_ran


# A long heads-up (15 s, the most Settings allows) pushes every cut, and the replay's landing, well past what
# the decider planned for: the show must stay just as clean.
@pytest.fixture(params=[5, 15], ids=["heads-up 5s", "heads-up 15s"])
def show(request, tmp_path, monkeypatch):
    return run_show(tmp_path, monkeypatch, request.param)


# ---------------------------------------------------------------- what the viewer saw

def samples(step=0.1):
    t = 0.0
    while t <= END:
        yield round(t, 2)
        t += step


def game_on(tv, t):
    p = tv.picture_at(t)
    return TITLES.get(p.title) if p and p.state == "playing" else None


def test_the_rundown_is_broadcast_clean(show):
    e, tv, director, _ = show
    kinds = [k for _, k in tv.graphics_log() if k != "scorebug"]
    assert kinds == [
        "bumper", "live",                        # 2: DAL @ PHI goes on
        "headsup", "bumper", "live",             # 40: KC @ BUF
        "headsup", "bumper", "replay", "live",   # 120: the replay, then back to live
        "headsup", "bumper", "live",             # 180: GB @ CHI on Peacock
        "headsup", "banner",                     # 230: Back pressed: "Staying on ..."
        "headsup", "bumper", "live",             # 260: back home to DAL @ PHI
        "bumper", "replay",                      # 300: replay on the game already on screen
        "bumper", "live",                        # then KC @ BUF, the REPLAY bug going with the cut
    ], kinds


def test_every_change_of_picture_happens_behind_the_cover(show):
    e, tv, _, _ = show
    prev = None
    for t in samples():
        p, f = tv.picture_at(t), tv.frame_at(t)
        cur = (p.pkg, p.state, p.title) if p else None
        if cur != prev and cur is not None:
            assert f.dim, f"the viewer saw {prev} -> {cur} at {t}s with nothing covering it"
        prev = cur
    # Rewinds are covered too (the jump back to live is a plain cut, with the REPLAY bug coming down).
    for at, _ in tv.paths("/seek_back"):
        assert tv.frame_at(at + 0.2).dim, at


def test_no_two_graphics_fight_and_nothing_is_left_up(show):
    e, tv, _, _ = show
    for t in samples():
        f = tv.frame_at(t)
        assert not (f.headsup and (f.bumper or f.replay)), f"heads-up on top of another graphic at {t}s"
    end = tv.frame_at(END)
    assert end.bumper is None and end.replay is None and end.headsup is None and not end.dim


def test_the_replay_bug_is_up_exactly_while_a_rewound_play_is_on(show):
    e, tv, _, _ = show
    for t in samples():
        p, f = tv.picture_at(t), tv.frame_at(t)
        rewound = bool(p and p.behind > 0)
        if f.dim:
            continue
        assert rewound == bool(f.replay), f"REPLAY bug {'missing' if rewound else 'left up'} at {t}s"


def test_the_lower_third_is_about_the_game_on_screen_and_goes_away(show):
    e, tv, _, _ = show
    landed = [at for at, b in tv.overlays if b.get("kind") in ("live", "replay")]
    for t in samples():
        f = tv.frame_at(t)
        if f.dim or f.bumper is None:
            continue
        last = max((a for a in landed if a <= t), default=None)
        assert last is not None and t - last <= 3.0 + 0.2, f"stale lower third at {t}s"
        g = e.merger.games[game_on(tv, t)]
        assert (f.bumper.get("away"), f.bumper.get("home")) == (g.away.abbr, g.home.abbr), t


def test_no_double_tunes(show):
    e, tv, _, _ = show
    urls = [u.rsplit("/", 1)[-1] for _, u, _ in tv.views()]
    # ESPN, NFL Network, ESPN for the replay, Peacock, ESPN home. The jump back to live and the replay on the
    # game already on screen send no link at all.
    assert urls == [ESPN, NFLN, ESPN, "gb-chi", ESPN, NFLN], urls
    assert [round(b["seconds"]) > 0 for _, b in tv.paths("/seek_back")] == [True, True]
    assert len(tv.paths("/seek_live")) == 1                  # the first replay jumps back to live


def test_a_cut_lands_on_the_new_stream_not_the_old_one(show):
    e, tv, _, _ = show
    for at, body in tv.overlays:
        if body.get("kind") == "live" and tv.frame_at(at - 0.01).dim:
            p = tv.picture_at(at)
            assert p.state == "playing" and p.behind == 0, at
            assert body is not None
    # Every cover wiped away on the game the card announced.
    bumpers = [(at, b) for at, b in tv.overlays if b.get("kind") == "bumper"]
    # The cover holds for as long as the tune can take: Peacock may have to find the game on its screen.
    assert [b["hold_s"] for _, b in bumpers] == [45, 45, 45, 60, 45, 45, 45]
    for at, b in bumpers:
        nxt = next(a for a, x in tv.overlays if a > at and x.get("kind") in ("live", "replay", "clear"))
        g = e.merger.games[game_on(tv, nxt)]
        assert (b.get("away"), b.get("home")) == (g.away.abbr, g.home.abbr), at


def test_replays_show_only_plays_you_missed_and_back_to_back_plays_share_one(show):
    e, tv, director, _ = show
    shown: dict[str, set[int]] = {}

    def seen(gid, t_play, before):
        secs = shown.get(gid, set())
        want = range(int(BASE + t_play - PLAY) + 1, int(BASE + t_play) + 1)
        return sum(1 for s in want if s in secs) >= 0.9 * len(want)

    events = {ev.pid: (gid, t) for gid, t, ev in PLAYS}
    replays = list(director.replays)
    for t in samples(0.25):
        while replays and replays[0][0] <= t:
            _, pids, _ = replays.pop(0)
            for pid in pids:
                gid, tp = events[pid]
                assert not seen(gid, tp, t), f"replayed {pid}, which you saw live"
        p, f = tv.picture_at(t), tv.frame_at(t)
        gid = game_on(tv, t)
        if gid and not f.dim:
            shown.setdefault(gid, set()).add(int(BASE + t - D - p.behind))
    assert [pids for _, pids, _ in director.replays] == [["phi-td"], ["phi-4th"]]
    for m in e.decider.queue:          # still waiting for a replay: really missed (the long heads-up's KC TD)
        assert not seen(*events[m.pid], END), m.pid
    int_ = next(m for m in e.decider.done_replays if m.pid == "dal-int")
    assert int_.replayed                                     # rode along with the pick-six
    assert not director.empty
    # Both replays really showed the plays: the INT and the TD in one rewind, then the 4th down.
    for gid, t, ev in PLAYS:
        if ev.pid in ("dal-int", "phi-td", "phi-4th"):
            assert seen(gid, t, END), ev.pid


def test_the_stay_button_keeps_the_game_and_the_decider_knows(show):
    e, tv, _, _ = show
    assert [h[1:] for h in e.decider.history][-3:] == [("g1", "home"), ("g1", "replay"), ("g2", "home")]
    stay = next(h for h in e.decider.history if h[2] == "user")
    assert stay[1] == "g3" and 230 <= stay[0] - BASE <= 233 + 15       # Back during the 230 heads-up
    assert not e.decider.user.paused and e.tv.backed_off is None      # our own switches never look like you


def test_channel_learning_never_gets_in_the_way(show):
    e, tv, _, learner_ran = show
    assert learner_ran == []                                 # the TV was never free during the show
    assert e.channels.codes["espn"] == ESPN and e.channels.codes["nflnetwork"] == NFLN
    for key, v in e.channels.confirmed.items():
        assert v["code"] == {"espn": ESPN, "nflnetwork": NFLN}[key], (key, v)
    # Nothing pressed buttons behind the show's back (each tune only wakes the stick).
    assert {c for _, b in tv.paths("/keys") for c in b["codes"]} == {"KEYCODE_WAKEUP"}


def test_the_score_strip_shows_the_game_on_screen_during_the_heads_up(show):
    e, tv, _, _ = show
    for at, body in tv.overlays:
        if body.get("kind") != "headsup":
            continue
        for t in (at + 0.5, at + 4.0):
            f = tv.frame_at(t)
            if f.scorebug and f.headsup:
                g = e.merger.games[game_on(tv, t)]
                assert f.scorebug["score"].startswith(g.away.abbr), (t, f.scorebug)


# ---------------------------------------------------------------- the seams, one at a time

def test_the_countdown_waits_for_a_known_play_and_ends_exactly_on_the_cut(tmp_path, monkeypatch):
    """The decider wants KC @ BUF at 40 s, but a PHI run is in the data that airs 44-54 s. A countdown started at
    40 would run out in the middle of it (the old way: the card said 0, the run played on with no graphic, then
    the cut came up to 25 s later). Now the countdown starts only once it will end after the run: the old game
    plays on meanwhile, the card counts down over the end of the run, and the cut comes exactly at 0."""
    run_ = (*play("g1", 24, "phi-run", "Hurts 9-yd run", "other", 10)[:2],
            Event(BASE + 24, "play", "Hurts 9-yd run", pid="phi-run"))
    e, tv, _, _ = run_show(tmp_path, monkeypatch, 5, PLAYS + [run_])
    cut = next(at for at, b in tv.overlays if b.get("kind") == "bumper" and b.get("away") == "KC")
    head = next(at for at, b in tv.overlays if b.get("kind") == "headsup")
    assert cut >= 54, cut                                  # after the run has aired, never in the middle
    assert cut - head == pytest.approx(5.0, abs=0.2)       # the countdown ends on the cut: no dead wait after 0
    for t in (44.5, 49.0, 53.5):                           # you saw the whole run, uncovered
        assert game_on(tv, t) == "g1" and not tv.frame_at(t).dim, t
    assert not [b for _, b in tv.overlays if "after this play" in (b.get("text") or "")]


def test_a_play_nobody_knew_of_holds_the_card_after_this_play_then_cuts(tmp_path, monkeypatch):
    """A play the data didn't have when the countdown started is on screen when it runs out: the card says "after
    this play" and the cut goes as soon as it's over (still never in the middle). The decider is told the old game
    was on screen all that time, so that play is never offered back as a catch-up replay."""
    # The countdown starts at 49 s (once the sack has aired). A run that airs 48-58 s reaches the data only at
    # 50 s, too late for the countdown to know of it.
    late = ("g1", 50, Event(BASE + 28, "play", "Hurts 40-yd run", big=True, pid="phi-late", play_kind="other",
                            importance=60))
    e, tv, _, _ = run_show(tmp_path, monkeypatch, 5, PLAYS + [late])
    head = next(at for at, b in tv.overlays if b.get("kind") == "headsup")
    wait = next((at for at, b in tv.overlays if "after this play" in (b.get("text") or "")), None)
    cut = next(at for at, b in tv.overlays if b.get("kind") == "bumper" and b.get("away") == "KC")
    assert wait is not None and head < wait < cut, (head, wait, cut)
    assert cut >= 58, cut                                  # the late run aired in full before the cut
    for t in (wait + 0.5, cut - 0.5):                      # the card stays up the whole wait: no dead air with 0 on it
        assert tv.frame_at(t).headsup, t
    judged = [m for m in list(e.decider.queue) + list(e.decider.done_replays) if m.pid == "phi-late"]
    assert judged and all(m.seen_live for m in judged)     # you watched it: never a catch-up replay


def test_no_safe_moment_calls_the_switch_off_and_keeps_the_game(tmp_path, monkeypatch):
    """Play after play on screen for longer than the wait allows: the switch is called off, the old game stays
    (never a cut in the middle of a play, never a "cut anyway"), and the decider decides again."""
    import redzone.engine as eng
    monkeypatch.setattr(eng.Engine, "safe_to_leave", lambda self, gid, *a: not (40 <= time.time() - BASE < 100))
    e, tv, director, _ = run_show(tmp_path, monkeypatch, 5)
    assert not [at for at, b in tv.overlays if b.get("kind") == "bumper" and b.get("away") == "KC" and at < 100]
    assert not [u for _, u, _ in tv.views() if u.endswith("NFLNxxxxx02")][:1] or \
        min(t for t, u, _ in tv.views() if u.endswith("NFLNxxxxx02")) > 100
    for t in samples(1.0):
        if 40 <= t < 100:
            assert game_on(tv, t) == "g1" and not tv.frame_at(t).dim, t
    assert ("g2", "must_see") not in [h[1:] for h in e.decider.history if h[0] - BASE < 100]


def test_a_replay_that_hasnt_landed_isnt_ended_by_the_deciders_own_timer(tmp_path):
    """A long heads-up or a slow tune: the decider's guess at the replay's end runs out before the replay is even
    on screen. It must wait for the landing (which sets the real end), not cut away from a replay never shown."""
    from tests.test_replay import _engine as replay_engine

    async def go():
        e = replay_engine(tmp_path)
        m = Missed("g1", "p1", "TD", "td", time.time() - 60, 90)
        e.decider.replaying, e.decider.replay_until = m, time.time() + 30
        sent = []

        def submit(target, back=None, done=None, **kw):
            e.control._task = asyncio.get_running_loop().create_future()     # still tuning
            sent.append(done)
        e.control.submit = submit
        e._act(Decision(time.time(), "replay", "g1", "TD", State.REPLAY, kind="replay", replay=m), "g2",
               {"g1": Candidate(None, "youtubetv:fox")})
        e.decider.replay_until = time.time() - 1          # the decider's guess ran out
        e.decide()
        assert e.decider.replaying is m                   # still waiting for the landing
        e.control._task.set_result(None)
        sent[0](Outcome(True, "youtubetv:fox", 9, "", False, time.time(), replay_s=20.0))
        assert e.decider.replay_until == pytest.approx(time.time() + 20.0)
        assert e._replay_due is None
    asyncio.run(go())


def test_youtube_tv_back_from_the_background_plays_the_old_channel_first():
    """Peacock was on; the link brings YouTube TV back, which resumes the channel it had before buffering the new
    one. That old channel is not the cut (a "started" here wiped the cover off the wrong game)."""
    from redzone.tuners.tuners import landed
    before = {"state": "paused", "pkg": YTTV, "title": "ESPN", "age_ms": 90_000}
    old = {"state": "playing", "pkg": YTTV, "title": "ESPN", "age_ms": 100}
    assert landed(before, old, 0.5, False) == ""
    assert landed(before, {**old, "title": "NFL Network"}, 1.5, False) == "new title"
    assert landed(before, old, 2.0, True) == "reloaded"
    assert landed({"state": "none", "pkg": None}, old, 0.5, False) == "started"   # not running: anything is new


def test_a_streaming_app_already_playing_another_game_isnt_taken_for_the_new_one(monkeypatch):
    """The Pulse TV app can't force-stop Peacock (no shell), so after the game's link Peacock plays the old game a
    moment, buffers, then the new one. The cut must land on the new one, as YouTube TV's channel changes do."""
    from redzone.tuners.agent import AgentStick
    from redzone.tuners.tuners import NavTuner
    old_link, new_link = "https://www.peacocktv.com/watch/a", "https://www.peacocktv.com/watch/b"
    tv = PulseTV(streams={old_link: "Game A", new_link: "Game B"}, packages={"youtubetv": YTTV, "peacock": PEACOCK})
    monkeypatch.setitem(screen_nav._helpers, "tv", AdbOff())
    with virtual_time(monkeypatch) as loop:
        async def go():
            st = AgentStick("tv", token="T")
            st._client = httpx.AsyncClient(transport=httpx.MockTransport(tv), headers={"X-RZ-Token": "T"})
            await st.connect()
            tuner = NavTuner("peacock")
            assert (await tuner.tune(st, old_link, "peacock:a")).ok
            await asyncio.sleep(30)
            res = await tuner.tune(st, new_link, "peacock:b", game=object())
            pic = tv.playing_now()
            return res, pic, time.monotonic()
        res, pic, landed_at = loop.run_until_complete(go())
    assert res.ok and res.how == "reloaded" and pic.title == "Game B"
    assert tv.picture_at(landed_at - 0.01).title == "Game B"      # confirmed only once B was on


def test_youtube_tv_is_never_force_stopped_by_the_screen_navigator():
    from redzone.tuners.adb import YTTV_PACKAGES
    assert all(screen_nav.never_close(p) for p in YTTV_PACKAGES)
    assert not screen_nav.never_close(PEACOCK)

    class Reader:
        kind = "adb"
        shells: list = []

        async def playback(self, pkg):
            return {"state": "playing", "pkg": pkg}

        async def shell(self, cmd, timeout=8.0):
            self.shells.append(cmd)
            from redzone.tuners.adb import RunResult
            return RunResult(False, "no activities found", 0.0)

        def ui_xml(self):
            return ""
    r = Reader()
    res = asyncio.run(screen_nav.find_live(r, YTTV, None, settle_s=0, timeout_s=0.1))
    assert not res.ok and not any("force-stop" in c for c in r.shells)


# ---------------------------------------------------------------- urgent cuts and the late Stay

def test_a_score_cut_lands_before_the_touchdown_airs(tmp_path, monkeypatch):
    """A routine PHI snap is on screen (airs 35-45 s) when the KC touchdown reaches the data; it airs 45-55 s. The
    decider cuts in for the score on purpose: no countdown, no wait for the snap to end, just the cover, so the
    touchdown is on screen from its first second. (The old way, 5 s of countdown plus the wait for a safe moment,
    landed around 52 s: after the touchdown had mostly aired.)"""
    snap = ("g1", 15, Event(BASE + 15, "play", "Hurts 3-yd run", pid="phi-run"))
    td = play("g2", 25, "kc-td2", "Mahomes 9-yd TD to Rice", "td", 92)
    e, tv, _, _ = run_show(tmp_path, monkeypatch, 5, [snap, td], [(2, "switch", "g1", "start"),
                                                                  (40, "switch", "g2", "score_cut")], urgency=True)
    assert "headsup" not in [k for _, k in tv.graphics_log()]           # nobody asked "stay?"
    cut = next(at for at, b in tv.overlays if b.get("kind") == "bumper" and b.get("away") == "KC")
    assert 40 <= cut < 41                                               # the cover went up at once
    assert all(game_on(tv, t) == "g2" and not tv.frame_at(t).dim for t in samples() if 45 <= t <= 55)
    # The same cut with a countdown (how every cut went before): it can't start until the snap is over, and the
    # touchdown is half gone by the time KC @ BUF is up.
    _, slow, _, _ = run_show(tmp_path / "slow", monkeypatch, 5, [snap, td], [(2, "switch", "g1", "start"),
                                                                            (40, "switch", "g2", "score_cut")])
    assert not all(game_on(slow, t) == "g2" for t in samples() if 45 <= t <= 55)


def test_a_chase_skips_the_countdown_but_still_waits_for_the_gap(tmp_path, monkeypatch):
    """Catching a big play live is urgent (no countdown, the cover at once) but still never cuts mid-play: asked
    for while a PHI snap is on screen, it waits a moment for the snap to end, then cuts; the snap is seen."""
    snap = ("g1", 32, Event(BASE + 32, "play", "Hurts 3-yd run", pid="phi-run"))   # airs 52-62 s
    e, tv, _, _ = run_show(tmp_path, monkeypatch, 5, [snap], [(2, "switch", "g1", "start"),
                                                             (30, "switch", "g2", "chase"),
                                                             (64, "switch", "g3", "chase")], urgency=True)
    assert "headsup" not in [k for _, k in tv.graphics_log()]
    kc = next(at for at, b in tv.overlays if b.get("kind") == "bumper" and b.get("away") == "KC")
    assert 30 <= kc < 31                                                # nothing on screen: cut at once
    gb = next(at for at, b in tv.overlays if b.get("kind") == "bumper" and b.get("away") == "GB")
    assert 64 <= gb < 65


def test_an_urgent_cut_with_a_play_on_screen_is_called_off_not_forced(tmp_path, monkeypatch):
    snap = ("g1", 12, Event(BASE + 12, "play", "Hurts 3-yd run", pid="phi-run"))   # airs 32-42 s, unsafe to ~45
    e, tv, _, _ = run_show(tmp_path, monkeypatch, 5, [snap], [(2, "switch", "g1", "start"),
                                                             (33, "switch", "g2", "chase")], urgency=True)
    assert not [b for _, b in tv.overlays if b.get("kind") == "bumper" and b.get("away") == "KC"]
    assert all(game_on(tv, t) == "g1" for t in samples() if 33 <= t <= 60)
    assert e.decider.current == "g1" and [h[1] for h in e.decider.history] == ["g1"]   # never happened


def test_a_stay_before_the_new_channel_comes_up_is_one_cut_back_under_the_cover(tmp_path, monkeypatch):
    """Back pressed just after the 180 s countdown ran out, while Peacock is still loading GB @ CHI: no second
    cut. The cover stays up the whole time, the tune is replaced by one back to DAL @ PHI, and the cover wipes
    away on DAL @ PHI. The viewer never sees GB @ CHI."""
    e, tv, _, _ = run_show(tmp_path, monkeypatch, 5, tv_kw={"load_s": 6.0},
                           remote=((185.6, "BACK", False, True), (232.0, "BACK", False, True)))
    after = [(at, b) for at, b in tv.overlays if 180 <= at < 230 and b.get("kind") != "scorebug"]
    kinds = [b.get("kind") or "banner" for _, b in after]
    assert kinds == ["headsup", "bumper", "bumper", "live"], kinds      # one cover, handed over, one wipe
    assert [b.get("away") for _, b in after if b.get("kind") == "bumper"] == ["GB", "DAL"]
    t0, t1 = after[1][0], after[3][0]
    for t in samples(0.05):
        if t0 + 0.3 <= t < t1:
            assert tv.frame_at(t).dim, t                                # covered all the way through
        if 180 <= t < 230 and not tv.frame_at(t).dim:
            assert game_on(tv, t) != "g3", t                            # never saw the game you stayed away from
    assert game_on(tv, t1 + 0.2) == "g1"
    assert ("g1", "user") in [h[1:] for h in e.decider.history]
