"""Clips fill a break, sized to it: one or two at a commercial, the whole reel at halftime."""
from redzone.decider.decider import Candidate, Missed
from redzone.decider.screen import Event
from redzone.models import League
from tests.test_decider import calibrate, dec, sc, start_on  # noqa: F401  (dec is a fixture)


def _setup(dec, clock, label, n):
    for g in "ab":
        calibrate(dec, f"youtubetv:{g}")
    start_on(dec, clock, "a", {"b": 20})
    # n missed plays in b, oldest first; the newest is worth the most
    dec.queue = [Missed("b", f"p{i}", f"play {i}", "td", clock.t - 300 + 20 * i, 60 + 5 * i) for i in range(n)]
    dec.timeline("b", League.NFL)
    dec.timeline("a", League.NFL).events.append(Event(clock.t, "stop_start", label))
    clock.t += 45   # the break is on screen


def _cands(home_break=True):
    # back from the break, your game is worth more than a dull catch-up
    return {"a": Candidate(sc("a", 40 if home_break else 90, is_break=home_break), "youtubetv:a"),
            "b": Candidate(sc("b", 20), "youtubetv:b")}


def _run(dec, clock, secs, step=5, home_break=True):
    shown = []
    for _ in range(secs // step):
        d = dec.decide(_cands(home_break))
        if d.action == "replay":
            shown.append(d.replay.pid)
        clock.t += step
    return shown


def test_commercial_shows_at_most_two(dec, clock, cfg):
    cfg.update({"break_lengths_s": {"nfl": {"score_break": 230}}})
    _setup(dec, clock, "score_break", 4)
    shown = _run(dec, clock, 400)
    assert shown == ["p3", "p2"]          # best first, then back to the game
    assert dec.current == "a"


def test_halftime_reel_in_order(dec, clock):
    _setup(dec, clock, "halftime", 4)
    shown = _run(dec, clock, 700)
    assert shown == ["p0", "p1", "p2", "p3"]


def test_resume_stops_the_reel(dec, clock):
    _setup(dec, clock, "halftime", 3)
    shown = _run(dec, clock, 10)
    assert shown == ["p0"]
    dec.timeline("a", League.NFL).events.append(Event(clock.t, "stop_end", "resume"))
    shown = _run(dec, clock, 300, home_break=False)
    assert shown == []


def test_clip_mode_needs_a_found_clip(dec, clock, cfg):
    dec.clip_mode = True
    _setup(dec, clock, "halftime", 1)
    assert dec._best_replay(_cands(), clock.t, None, False, home="a") is None   # no clip found yet
    dec.clips_ready.add("p0")
    d = dec.decide(_cands())
    assert d.action == "replay" and d.replay.pid == "p0"
    assert abs((dec.replay_until - clock.t) - (dec._cost("youtubetv:b") + 35)) < 0.01


def test_a_new_play_ends_the_break_even_without_a_resume(dec, clock):
    """The feed can miss the resume: a play logged after the break began proves play is back."""
    _setup(dec, clock, "halftime", 3)
    assert _run(dec, clock, 10) == ["p0"]
    dec.timeline("a", League.NFL).events.append(Event(clock.t, "play", "kickoff", pid="k1"))
    assert _run(dec, clock, 300, home_break=False) == []
