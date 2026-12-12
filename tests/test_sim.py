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
