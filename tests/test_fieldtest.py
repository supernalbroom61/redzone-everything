"""The Fire TV field test (firetv-test.bat): the report, redaction, and carrying on after a step fails.
No stick here: fake sticks stand in for the Pulse TV app and adb."""
import asyncio
import importlib.util
import time
from pathlib import Path

from redzone import fieldtest as ftm
from redzone.tuners.adb import RunResult

ROOT = Path(__file__).resolve().parent.parent
PRIME_HOME = (ROOT / "tests" / "fixtures" / "prime_ui" / "home.xml").read_text()
YT = "com.amazon.firetv.youtube.tv"

DUMPSYS = f"""MEDIA SESSION SERVICE (dumpsys media_session)
  Sessions Stack - have 1 sessions:
    YouTube TV {YT}/YouTube TV (userId=0)
      ownerPid=4321, ownerUid=10087, userId=0
      package={YT}
      active=true
      state=PlaybackState {{state=3, position=1000, buffered position=0, speed=1.0, updated=500}}
      metadata: size=3, description=ESPN, Account{{name=dom.smith@gmail.com, type=com.google}}, null
  some other line nobody needs
"""


def answers(*seq):
    it = iter(seq)

    def ask(_q):
        return next(it)
    return ask


def report(tmp_path, words=()):
    return ftm.Report(tmp_path / "firetv_report.txt", words=list(words))


# ------------------------------------------------------------------ redaction and the report

def test_redact_blanks_emails_accounts_names_and_user_folders():
    s = ftm.redact("Account{name=dom.smith@gmail.com, type=com.google} signed in as Dom Smith | "
                   r"C:\Users\Dominic\Pulse\x.py /home/dom/x Dom's Fire TV", words=["Dom's Fire TV", ""])
    assert "gmail" not in s and "dom.smith" not in s
    assert "Dom Smith" not in s and "Dominic" not in s and "/home/dom/" not in s
    assert "Dom's Fire TV" not in s
    assert "<account>" in s and "<name>" in s and r"C:\Users\<you>" in s


def test_report_has_summary_sections_errors_and_is_redacted(tmp_path):
    r = report(tmp_path, words=["Big Dom Stick"])
    r.section("Switch 1")
    r.add("stick Big Dom Stick, owner joe@example.com")
    r.block("dump", "line1\nline2")
    r.result("switch: ESPN", True, "2.1s, new title")
    r.result("replay", False)
    r.error("Prime", "ran out of time")
    assert r.save()
    text = (tmp_path / "firetv_report.txt").read_text(encoding="utf-8")
    assert "SUMMARY" in text and "✅ switch: ESPN  (2.1s, new title)" in text and "❌ replay" in text
    assert "Switch 1" in text and "    line2" in text and "[Prime] ran out of time" in text
    assert "joe@example.com" not in text and "Big Dom Stick" not in text


def test_report_save_never_raises(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    r = ftm.Report(blocker / "sub" / "report.txt")     # a folder under a file: can't be made
    assert r.save() is False


def test_trim_and_summaries():
    assert ftm.trim("x" * 50, 10).startswith("x" * 10) and "40 more" in ftm.trim("x" * 50, 10)
    m = ftm.media_summary(DUMPSYS)
    assert "state=PlaybackState" in m and "ownerPid=4321" in m and "nobody needs" not in m
    assert ftm.media_summary("") == "(nothing read)"
    u = ftm.ui_summary(PRIME_HOME)
    assert "views" in u and "focused:" in u and "*" in u
    assert "couldn't read the screen" in ftm.ui_summary("")


def test_timeline_folds_repeats():
    log = [(0.1, {"state": "playing", "title": "ESPN", "pkg": YT, "age_ms": 9000}),
           (0.4, {"state": "playing", "title": "ESPN", "pkg": YT, "age_ms": 9300}),
           (0.7, {"state": "buffering", "title": "ESPN", "pkg": YT}),
           (1.0, {"state": "playing", "title": "FS1", "pkg": YT, "age_ms": 100})]
    t = ftm.timeline(log)
    assert t.count("\n") == 3 and "(same × 1)" in t and "FS1" in t and "age_ms=100" in t


# ------------------------------------------------------------------ steps carry on

async def test_a_failing_step_is_written_down_and_the_next_one_runs(tmp_path):
    r = report(tmp_path)
    said = []
    ft = ftm.FieldTest(r, ask_fn=answers(), say_fn=said.append)

    async def broken():
        raise RuntimeError("adb went away")

    async def fine():
        r.add("second step ran")
        return 42

    assert await ft.step("Broken", broken, 5) is None
    assert await ft.step("Fine", fine, 5) == 42
    text = (tmp_path / "firetv_report.txt").read_text(encoding="utf-8")
    assert "STEP FAILED: RuntimeError: adb went away" in text and "second step ran" in text
    assert r.errors == ["[Broken] RuntimeError: adb went away"]
    assert any("Carrying on" in s for s in said)


async def test_a_step_that_hangs_runs_out_of_time(tmp_path):
    r = report(tmp_path)
    ft = ftm.FieldTest(r, ask_fn=answers(), say_fn=lambda s: None)

    async def hangs():
        await asyncio.sleep(30)

    t0 = time.monotonic()
    assert await ft.step("Hangs", hangs, 0.2) is None
    assert time.monotonic() - t0 < 2
    assert "ran out of time" in r.errors[0]


async def test_time_spent_answering_doesnt_count_against_the_step(tmp_path):
    r = report(tmp_path)

    def slow_answer(_q):
        time.sleep(0.4)            # the user thinks it over
        return "y"
    ft = ftm.FieldTest(r, ask_fn=slow_answer, say_fn=lambda s: None)

    async def asks():
        await asyncio.sleep(0.05)
        ok = ft.ask("Is the TV showing ESPN?")
        await asyncio.sleep(0.05)
        return ok

    assert await ft.step("Asks", asks, 0.3) is True
    assert not r.errors
    assert any("Q: Is the TV showing ESPN? -> yes" in ln for _, lines in r.sections for ln in lines)


def test_ask_repeats_until_y_or_n_and_survives_a_closed_window(tmp_path):
    r = report(tmp_path)
    ft = ftm.FieldTest(r, ask_fn=answers("maybe", "", "N"), say_fn=lambda s: None)
    assert ft.ask("Q?") is False

    def closed(_q):
        raise EOFError
    ft2 = ftm.FieldTest(r, ask_fn=closed, say_fn=lambda s: None)
    assert ft2.ask("Q?") is None


# ------------------------------------------------------------------ the steps on fake sticks

class FakeAdb:
    kind = "adb"

    def __init__(self, pids=("4321", "4321"), packages=None, fail_open=()):
        self.pids = list(pids)
        self.packages = packages or {"youtubetv": YT, "prime": "com.amazon.firebat"}
        self.keys = []
        self.fail_open = set(fail_open)
        self.installed = list(self.packages.values()) + ["com.android.settings"]

    async def shell(self, cmd, timeout=8.0):
        if cmd.startswith("pidof"):
            return RunResult(True, self.pids.pop(0) if self.pids else "", 0.0)
        if cmd.startswith("dumpsys media_session"):
            return RunResult(True, DUMPSYS, 0.0)
        if cmd == "pm list packages":
            return RunResult(True, "".join(f"package:{p}\n" for p in self.installed), 0.0)
        if cmd.startswith("monkey"):
            pkg = cmd.split()[2]
            if pkg in self.fail_open:
                raise OSError("adb dropped")
            return RunResult(True, "Events injected: 1", 0.0)
        return RunResult(True, "", 0.0)

    async def ui_xml(self):
        return PRIME_HOME

    async def key(self, *codes):
        self.keys += codes

    async def foreground(self):
        return "com.amazon.firebat/.Main"


class FakeAgent:
    """The Pulse TV app: playing ESPN until the link goes out, then FS1."""
    kind = "agent"
    reports_media = True
    poll_s = 0.01

    def __init__(self, exact=True, live=True):
        self.packages = {"youtubetv": YT}
        self.graphics = {"bumper", "live", "replay"}
        self.perms = {"notifications": exact}
        self.drawn = []
        self.sent = False
        self.exact, self.live = exact, live
        self.last_seek = {}
        self.name, self.model, self.os, self.version = "x", "AFTKA", "Fire OS 7", "0.5.0"

    async def key(self, *codes):
        pass

    async def playback(self, package=None):
        if self.sent:
            return {"state": "playing", "pkg": YT, "title": "FS1", "position": 5, "age_ms": 50}
        return {"state": "playing", "pkg": YT, "title": "ESPN", "position": 900, "age_ms": 60000}

    async def view(self, url, package):
        self.sent = True
        return RunResult(True, "ok", 0.1)

    async def screen_text(self):
        return ""

    async def foreground(self):
        return f"{YT}/.Player"

    async def graphic(self, kind, seconds=0.0, **fields):
        self.drawn.append(kind)
        return True

    async def seek_back(self, seconds, key, step_s, package=None):
        self.last_seek = {"exact": self.exact, "moved_s": 30.0}
        return True

    async def seek_to_live(self, package=None):
        return self.live


async def test_switch_writes_timing_rule_timeline_and_process(tmp_path, monkeypatch):
    monkeypatch.setattr(ftm.asyncio, "sleep", _fast_sleep)
    r = report(tmp_path)
    st, adb = FakeAgent(), FakeAdb()
    ft = ftm.FieldTest(r, ask_fn=answers("y", "y"), say_fn=lambda s: None)
    out = await ft.step("Switch 2", lambda: ftm.switch(ft, st, adb, "youtubetv", "abc", "youtubetv:fs1",
                                                        "YouTube TV on FS1", restart_check=True), 10)
    assert out["ok"] and out["how"] == "new title" and out["same_process"] is True
    assert st.drawn == ["bumper", "live"]             # covered, then the cover comes down
    text = r.text()
    assert "landed rule: new title" in text and "switch (bumper up -> playing)" in text
    assert "media sessions before" in text and "media sessions after" in text
    assert "(same: changed in place, no restart)" in text
    assert "title='ESPN'" in text and "title='FS1'" in text
    assert "dom.smith" not in text                     # the account in the dump is blanked
    assert r.results[0][0] == "switch: YouTube TV on FS1" and r.results[0][1] is True


async def test_replays_record_exact_seek_and_back_to_live(tmp_path, monkeypatch):
    monkeypatch.setattr(ftm.asyncio, "sleep", _fast_sleep)
    r = report(tmp_path)
    ft = ftm.FieldTest(r, ask_fn=answers("y", "y", "n"), say_fn=lambda s: None)
    await ft.step("Replays", lambda: ftm.replays(ft, FakeAgent(), YT, "KEYCODE_MEDIA_REWIND", 10.0), 10)
    text = r.text()
    assert "exact=True moved_s=30.0" in text and "notification access (needed for exact seeking): on" in text
    assert "seek_live: ok" in text
    assert [x[:2] for x in r.results] == [("replay: rewind 30 s", True), ("replay: back to live", False)]


async def test_replays_on_a_stick_that_cant_go_live(tmp_path, monkeypatch):
    monkeypatch.setattr(ftm.asyncio, "sleep", _fast_sleep)
    r = report(tmp_path)
    ft = ftm.FieldTest(r, ask_fn=answers("y", "n"), say_fn=lambda s: None)
    await ft.step("Replays", lambda: ftm.replays(ft, FakeAgent(exact=False, live=False), YT, "K", 10.0), 10)
    assert "notification access (needed for exact seeking): OFF" in r.text()
    assert r.results[0][1] is False and r.results[1][1] is None


async def test_prime_home_and_one_broken_app_doesnt_stop_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(ftm.asyncio, "sleep", _fast_sleep)
    r = report(tmp_path)
    adb = FakeAdb(packages={"prime": "com.amazon.firebat", "espn": "com.espn.gtv",
                            "peacock": "com.peacocktv.peacockandroid"}, fail_open={"com.espn.gtv"})
    ft = ftm.FieldTest(r, ask_fn=answers("y"), say_fn=lambda s: None)
    await ft.step("Prime", lambda: ftm.prime_home(ft, adb, "com.amazon.firebat"), 10)
    await ft.step("Others", lambda: ftm.other_apps(ft, adb, wait_s=0), 10)
    text = r.text()
    assert "Prime home screen" in text and "focus before Down" in text
    assert "espn: OSError: adb dropped" in text and "peacock home screen" in text
    assert "uiautomator dump took" in text and "com.peacocktv.peacockandroid" in text
    assert "com.android.settings" not in text.split("streaming apps installed")[1].split("service apps")[0]
    assert adb.keys.count("KEYCODE_HOME") == 2          # Home after each app, even the broken one


async def test_channel_learning_writes_what_the_stick_exposes(tmp_path, monkeypatch):
    monkeypatch.setattr(ftm.asyncio, "sleep", _fast_sleep)
    r = report(tmp_path)
    st = FakeAgent()
    ft = ftm.FieldTest(r, ask_fn=answers("n"), say_fn=lambda s: None)
    await ft.step("Learning", lambda: ftm.channel_learning(ft, st, FakeAdb(), YT, "Ss3IZh2dQ2Y", "espn", {}), 10)
    text = r.text()
    assert "the stick names espn" in text and "codes found: none" in text and "not found" in text
    assert "guide screen" in text and "player screen with its bar showing" in text
    assert ("channel learning: Live guide opens", False) in [x[:2] for x in r.results]
    assert not r.errors


def test_evidence_file_goes_in_the_report(tmp_path):
    r = report(tmp_path)
    ft = ftm.FieldTest(r, ask_fn=answers(), say_fn=lambda s: None)
    ftm.evidence_file(ft, tmp_path)
    assert "none yet" in r.text()
    (tmp_path / "yttv_learn_evidence.txt").write_text("--- row 1\nplayback: {}")
    ftm.evidence_file(ft, tmp_path)
    assert "--- row 1" in r.text()


# ------------------------------------------------------------------ the script still writes the report

def _script():
    spec = importlib.util.spec_from_file_location("firetv_test_script", ROOT / "scripts" / "firetv_switch_test.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_script_writes_the_report_when_the_test_breaks(tmp_path, monkeypatch, capsys):
    mod = _script()

    async def boom(ft):
        ft.report.result("stick connected", True)
        raise RuntimeError("something odd")
    monkeypatch.setattr(mod, "run", boom)
    r = report(tmp_path)
    await mod.main(r)
    text = (tmp_path / "firetv_report.txt").read_text(encoding="utf-8")
    assert "stopped by an error: RuntimeError: something odd" in text and "✅ stick connected" in text
    assert "Send Claude the file data\\firetv_report.txt" in capsys.readouterr().out


async def test_script_writes_the_report_on_ctrl_c(tmp_path, monkeypatch, capsys):
    mod = _script()

    async def interrupted(ft):
        ft.report.section("Switch 1")
        raise KeyboardInterrupt
    monkeypatch.setattr(mod, "run", interrupted)
    r = report(tmp_path)
    try:
        await mod.main(r)
    except KeyboardInterrupt:
        pass
    text = (tmp_path / "firetv_report.txt").read_text(encoding="utf-8")
    assert "stopped early (Ctrl+C)" in text and "Switch 1" in text
    assert "Send Claude the file" in capsys.readouterr().out


_real_sleep = asyncio.sleep


async def _fast_sleep(s, *a, **k):
    await _real_sleep(0)
