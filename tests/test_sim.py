"""The Sunday simulator: a made-up slate that the whole pipeline can grade, the same every run."""
from redzone.lab import sim, synth
from redzone.models import League, Phase, Stoppage
from redzone.sources import espn


def test_synthetic_slate_reads_like_espn():
    reps = synth.slate(seed=2)
    assert len(reps) == 8
    r = reps[0]
    kinds = {(p.get("type") or {}).get("text") for p in r.plays}
    assert {"Kickoff", "End of Half", "End of Game"} <= kinds
    assert any(espn.stoppage_for(League.NFL, p) == Stoppage.SCORE_BREAK for p in r.plays)
    assert any(espn.stoppage_for(League.NFL, p) == Stoppage.TIMEOUT for p in r.plays)
    assert r.state_at(len(r.plays) - 1).phase == Phase.POST
    # down & distance reach the parser, so the red zone and goal-to-go are scored
    assert any(r.state_at(i).situation.yards_to_goal for i in range(5, 40))


def test_same_seed_same_sunday():
    a, b = synth.slate(seed=4), synth.slate(seed=4)
    assert [x.plays for x in a] == [x.plays for x in b]
    assert [x.plays for x in synth.slate(seed=5)] != [x.plays for x in a]


def test_simulator_grades_a_sunday_deterministically():
    one = sim.simulate([1], ["firestick"])["firestick"].row()
    two = sim.simulate([1], ["firestick"])["firestick"].row()
    assert one == two
    assert one["mid_play_cuts"] == 0
    assert 0 < one["switches_per_hour"] < 60
    assert one["scores_shown_pct"] >= one["scores_seen_pct"] >= one["scores_live_pct"]


def test_settings_override_reaches_the_decider():
    cfg = sim._Settings({"decider.min_dwell_s": 99})
    assert cfg.get("decider.min_dwell_s") == 99
    assert cfg.get("decider.switch_margin") == sim._Settings().get("decider.switch_margin")


def test_timeline_prints_cuts_and_scores(capsys):
    sim.main(["--seed", "1", "--tv", "samsung", "--timeline"])
    out = capsys.readouterr().out
    assert "start ->" in out and ("LIVE" in out or "MISSED" in out)
    assert out.strip().splitlines()[-1].startswith("samsung")


def _tv(mode, plays_at):
    """A TV model over one game whose plays happen at these wall times (it airs them 40 s later)."""
    from redzone.lab.backtest import TvModel
    tv = TvModel(mode, [], sim._Settings(), feed_lag=8.0, lag=40.0, play_len=7.0, tune_s=3.0)
    tv.plays["a"] = list(plays_at)
    return tv


def _d(kind="better", urgency="", action="switch"):
    from redzone.decider.decider import Decision, State
    return Decision(0, action, "b", "", State.WATCHING, kind=kind, urgency=urgency)


def test_the_tv_model_counts_the_heads_up_and_the_safe_wait():
    # A play happened at 100 s: it's on screen 133-143 s (+3 s buffer). Decided at 135 s.
    legacy, pulse = _tv("legacy", [100]), _tv("pulse", [100])
    assert _tv("none", [100]).cut_at(_d(), "a", 135) == 135                 # the old, optimistic model
    assert legacy.cut_at(_d("score_cut", "cut"), "a", 135) >= 143           # the countdown, then the wait
    assert pulse.cut_at(_d("score_cut", "cut"), "a", 135) == 135            # a score cut goes at once
    # An ordinary cut: the countdown starts once it will end after the play, and 0 is the cut.
    assert 143 <= pulse.cut_at(_d(), "a", 135) <= 144
    # Urgent cuts don't count down, but never cut mid-play: a short wait, else called off.
    assert pulse.cut_at(_d("chase", "urgent"), "a", 150) == 150
    assert pulse.cut_at(_d("chase", "urgent"), "a", 135) is None
    assert pulse.cut_at(_d(), None, 135) == 135                             # nothing on: nothing to ask


def test_the_tv_model_never_cuts_anyway():
    plays = range(0, 400, 9)                                                # play after play, no gap
    assert _tv("pulse", plays).cut_at(_d(), "a", 200) is None
    legacy = _tv("legacy", plays)
    assert legacy.cut_at(_d(), "a", 200) == 200 + 5 + 25                     # the old way: cut anyway, mid-play


def test_the_simulator_compares_tv_models(capsys):
    sim.main(["--seed", "1", "--tv", "firestick", "--compare"])
    lines = capsys.readouterr().out.strip().splitlines()
    assert [ln.split()[1] for ln in lines] == ["legacy", "pulse"]
    for ln in lines:
        assert '"urgent_scores_live"' in ln and '"called_off"' in ln and '"mid_play_cuts": 0' in ln
