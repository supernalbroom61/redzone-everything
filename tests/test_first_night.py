"""First night on the stick: careful settings while it's on, a log of every switch, and when it goes off."""
from types import SimpleNamespace

from redzone import firstnight
from redzone.config import Config
from redzone.control import Outcome
from tests.test_decider import dec  # noqa: F401  (a fixture)


def test_off_by_default_in_a_fresh_config(cfg):
    assert not firstnight.is_on(cfg)
    assert cfg.get("decider.min_dwell_s") == 75 and cfg.get("replay.grades") == []


def test_careful_settings_lie_over_the_users_own_and_come_back(cfg):
    cfg.update({"multiview": {"enabled": True}, "decider": {"min_dwell_s": 60, "cut_for_score": False}})
    cfg.update({"first_night": {"enabled": True}})
    assert cfg.get("decider.min_dwell_s") == 120
    assert cfg.get("replay.grades") == ["A"]
    assert cfg.get("multiview.enabled") is False
    assert cfg.get("decider.cut_for_score") is True
    # The user's own choices are kept, and return when first night goes off.
    cfg.update({"first_night": {"enabled": False}})
    assert cfg.get("decider.min_dwell_s") == 60 and cfg.get("multiview.enabled") is True
    assert cfg.get("decider.cut_for_score") is False


def test_overlay_survives_a_restart(tmp_path):
    a = Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h")
    a.update({"first_night": {"enabled": True}})
    b = Config(user_path=tmp_path / "c.yaml", history_dir=tmp_path / "h")
    assert b.get("decider.min_dwell_s") == 120


def test_turned_on_once_then_the_users_choice_sticks(cfg):
    assert firstnight.turn_on_once(cfg) and firstnight.is_on(cfg)
    cfg.update({"first_night": {"enabled": False}})
    assert not firstnight.turn_on_once(cfg) and not firstnight.is_on(cfg)


def test_field_test_pass_needs_every_check():
    ok = [("switch", True, ""), ("prime", None, "not installed")]
    assert firstnight.field_test_passed(ok, [], "finished")
    assert not firstnight.field_test_passed(ok + [("rewind", False, "")], [], "finished")
    assert not firstnight.field_test_passed(ok, ["[x] boom"], "finished")
    assert not firstnight.field_test_passed(ok, [], "stopped early (Ctrl+C)")
    assert not firstnight.field_test_passed([], [], "finished")


def test_a_watched_night_is_needed_before_the_field_test_ends_it(cfg, tmp_path):
    path = tmp_path / firstnight.LOG_NAME
    assert not firstnight.night_watched(path)
    cfg.update({"first_night": {"enabled": True}})
    night = firstnight.NightLog(cfg, path)
    for i in range(10):
        night.switch(by="auto", frm=str(i), to=str(i + 1), out=Outcome(True, "t", 4.0, "", False))
    assert firstnight.night_watched(path)


def test_log_writes_one_line_per_switch_only_while_on(cfg, tmp_path):
    path = tmp_path / "data" / firstnight.LOG_NAME
    night = firstnight.NightLog(cfg, path, clock=lambda: 1_000_000.0)
    night.switch(by="auto", frm="1", to="2", kind="break", out=Outcome(True, "t", 4.0, "", False))
    assert not path.exists()          # off: nothing written
    cfg.update({"first_night": {"enabled": True}})
    out = Outcome(True, "youtubetv:cbs", 6.2, "reloaded", False, confirmed_at=1_000_000.0, switch_s=3.4, replay_s=14.0)
    replay = SimpleNamespace(label="J. Allen 12 yd TD pass", grade="A", t=1_000_000.0 - 95)
    night.switch(by="auto", frm="1", to="replay", kind="replay", reason="missed TD", decided=999_990.0, out=out,
                 replay=replay, held=True)
    night.switch(by="you", frm="2", to="3", kind="user", out=Outcome(False, None, 9.0, "no stream", False))
    text = path.read_text()
    assert "Pulse first night" in text and "min stay 120 s" in text and "replays grade A" in text
    lines = [ln for ln in text.splitlines() if " SWITCH " in ln]
    assert len(lines) == 2
    assert "decided_to_on_screen_s=10.0" in lines[0] and "switch_s=3.4" in lines[0] and "heads_up=yes" in lines[0]
    assert "replay_s=14.0" in lines[0] and "grade=A" in lines[0] and "play_age_s=95" in lines[0]
    assert "rule=replay" in lines[0] and 'replay_of="J. Allen 12 yd TD pass"' in lines[0]
    assert "result=FAILED" in lines[1] and "by=you" in lines[1]


def test_only_grade_a_plays_are_replayed_on_first_night(dec, clock, cfg):  # noqa: F811
    from redzone.decider.screen import Event
    from redzone.models import League
    from tests.test_decider import calibrate, cands, start_on
    cfg.update({"first_night": {"enabled": True}})
    for g in "ab":
        calibrate(dec, f"youtubetv:{g}")
    start_on(dec, clock, "a", {"b": 30})
    tl = dec.timeline("b", League.NFL)
    for pid, grade in (("fg1", "B"), ("td1", "A")):
        e = Event(clock.t, "play", f"play {pid}", big=True, pid=pid, play_kind="td")
        e.grade = grade
        tl.events.append(e)
    for _ in range(6):
        clock.t += 10
        dec.decide(cands(a=60, b=30))
    assert [m.pid for m in dec.queue] == ["td1"]


def test_engine_logs_each_switch_on_first_night(tmp_path):
    from redzone.decider.decider import Candidate, Decision, State
    from tests.test_replay import _engine
    e = _engine(tmp_path, first_night={"enabled": True})
    e.night.path = tmp_path / firstnight.LOG_NAME
    sent = []
    e.control.submit = lambda target, back=None, done=None, **kw: sent.append(done)
    d = Decision(1000.0, "switch", "g1", "red zone", State.WATCHING, kind="redzone")
    e._act(d, "g2", {"g1": Candidate(None, "youtubetv:fox")})
    sent[0](Outcome(True, "youtubetv:fox", 5.0, "reloaded", False, confirmed_at=None, switch_s=2.5))
    text = e.night.path.read_text()
    assert "SWITCH" in text and "from=g2" in text and "to=g1" in text and "rule=redzone" in text
