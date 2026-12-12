"""Fire TV field test: try everything Pulse does on the stick and write one report for Claude (about 6 minutes).

    Windows:  firetv-test.bat
    Mac:      .venv/bin/python scripts/firetv_switch_test.py

Before: on the stick, Settings → My Fire TV → About → click the device name 7 times → back → Developer
Options → ADB Debugging ON. The first time, the TV asks to allow this computer: tick "Always allow", OK.
TV on, on the stick's input, YouTube TV signed in.

Steps: setup check → Pulse TV app → switches (channel A → channel B while it's open → Prime Video → back to A)
→ rewind 30 s and back to live → TV graphics → YouTube TV channel learning and the Live guide → Prime Video's
home screen → other streaming apps → back to A. Questions are y/n about what the TV shows.
Everything goes in data/firetv_report.txt (saved after every step, also when you stop with Ctrl+C).
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import io
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from redzone import fieldtest as ftm  # noqa: E402
from redzone import tvsetup  # noqa: E402
from redzone.channels import PRETTY, ChannelMap  # noqa: E402
from redzone import firstnight  # noqa: E402
from redzone.config import Config  # noqa: E402
from redzone.control import Controller  # noqa: E402

for _f in (sys.stdout, sys.stderr):
    try:
        _f.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DATA = ROOT / "data"
REPORT_NAME = "firetv_report.txt"


def say(t: str = "") -> None:
    print(t, flush=True)


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Tee(io.TextIOBase):
    """Prints to the window and keeps a copy for the report."""

    def __init__(self, out):
        self.out, self.buf = out, io.StringIO()

    def write(self, s: str) -> int:
        self.out.write(s)
        self.out.flush()
        return self.buf.write(s)


async def doctor_check(ft: ftm.FieldTest) -> None:
    """The setup check (finds the stick, connects, saves it). Its output goes in the report."""
    proc = await asyncio.create_subprocess_exec(sys.executable, str(ROOT / "scripts" / "doctor.py"),
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    lines: list[str] = []
    try:
        async for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            say(line)
            lines.append(line)
        await proc.wait()
    finally:
        if proc.returncode is None:
            proc.kill()
        ft.report.block("setup check output", "\n".join(lines), 6000)


async def run(ft: ftm.FieldTest) -> None:
    rep = ft.report
    await ft.step("Setup check", lambda: doctor_check(ft), 180)

    ch = ChannelMap()
    c = Controller(Config(), ch)
    c.load_devices()
    adb = next((s for s in c.sticks if s.kind == "adb"), None)
    rep.section("Finding the stick")
    if adb is None:
        rep.add("no Fire TV stick in data/devices.json after the setup check")
        rep.result("stick found", False, "turn on ADB Debugging, TV on the stick's input")
        say("\nNo Fire TV stick found. Turn on ADB Debugging on the stick (see the top of this window), "
            "keep the TV on the stick's input, and run this again.")
        return
    await asyncio.wait_for(adb.connect(), 20)
    if adb.state != "connected":
        rep.add(f"stick at {adb.host}: {adb.state}")
        rep.result("stick connected", False, adb.state)
        say(f"\nThe stick at {adb.host} is {adb.state}. On the TV, tick 'Always allow from this computer' → OK, "
            "then run this again.")
        return
    await asyncio.wait_for(adb.identify(), 30)
    dev_name = (await ftm.shell(adb, "settings get global device_name", timeout=5)).strip()
    if dev_name and not dev_name.startswith("(") and dev_name != "null":
        rep.words.append(dev_name)          # often has a person's name in it ("Dom's Fire TV")
    rep.add(f"stick at {adb.host}: {adb.model} · {adb.os}")
    if "Vega" in (adb.os or ""):
        rep.result("stick can be controlled", False, f"{adb.model} runs Vega OS")
        say(f"\n{adb.model}: this is a Vega OS stick, which can't be controlled by other devices. Pulse needs a "
            "Fire OS stick (most Fire TV Sticks before 2025).")
        return
    rep.result("stick connected", True, f"{adb.model}, {adb.os}")
    say(f"\nStick: {adb.name or adb.model} ({adb.os}) at {adb.host}")
    rep.save()

    st = adb
    apk = ROOT / "apk" / "pulse-tv.apk"

    async def install():
        nonlocal st, c
        if not apk.exists():
            rep.add("no app file at apk/pulse-tv.apk: testing over adb only (no TV graphics)")
            return
        say("  Installing the Pulse TV app on the stick and pairing it (about a minute)…")
        tee = Tee(sys.stdout)
        try:
            with contextlib.redirect_stdout(tee):
                await _load("pulse_doctor", "doctor.py").agent_install(adb.host, apk)
        finally:
            rep.block("install output", tee.buf.getvalue(), 3000)
        c = Controller(Config(), ch)
        c.load_devices()
        agent = next((s for s in c.sticks if s.kind == "agent"
                      and s.host.split(":")[0] == adb.host.split(":")[0]), None)
        if agent is not None and await agent.connect():
            st = agent
            rep.result("Pulse TV app paired", True, f"version {agent.version or '?'}")
            say("  Pulse TV app paired: switching through it.")
        else:
            rep.result("Pulse TV app paired", False, "testing over adb instead")
            say("  The Pulse TV app didn't pair; testing over adb instead (no on-screen graphics).")

    await ft.step("Pulse TV app", install, 240)
    await ft.step("Stick and apps", lambda: ftm.stick_facts(ft, st, adb), 60)
    try:
        tvsetup.set_use(c.devices_path, st.host)      # Pulse drives the stick now, not the TV's own apps
    except Exception as e:
        rep.error("remember the stick", f"{type(e).__name__}: {e}")

    picked: list[tuple[str, str]] = []
    for k, v in ch.codes.items():
        if v and all(v != pv for _, pv in picked):
            picked.append((k, v))
    a = b = None
    if len(picked) >= 2:
        (a, code_a), (b, _) = picked[:2]
    else:
        rep.section("Switches")
        rep.add(f"only {len(picked)} YouTube TV channel(s) saved: switches skipped")
        rep.result("switches", None, "save two YouTube TV channels first (Setup → Channels on the phone)")
        say("\nSave two different YouTube TV channels first (Setup → Channels on the phone). "
            "Skipping the switches; the rest still runs.")
    yt_pkg = st.packages.get("youtubetv") or adb.packages.get("youtubetv", "")

    async def go(target: str, label: str, restart_check: bool = False):
        app, ref = c._ref(target)
        if app == "prime":
            ref = "test"
        return await ftm.switch(ft, st, adb, app, ref, target, label, restart_check)

    if a and b:
        pa, pb = PRETTY.get(a, a.upper()), PRETTY.get(b, b.upper())
        await ft.step(f"Switch 1: YouTube TV on {pa}", lambda: go(f"youtubetv:{a}", f"YouTube TV on {pa}"), 90)
        await ft.step(f"Switch 2: {pb} while YouTube TV is open",
                      lambda: go(f"youtubetv:{b}", f"YouTube TV on {pb}", restart_check=True), 90)
        await ft.step("Switch 3: Prime Video", lambda: go("prime:tnf", "Prime Video"), 90)
        await ft.step(f"Switch 4: back to {pa}", lambda: go(f"youtubetv:{a}", f"YouTube TV on {pa}"), 90)
        say(f"\n  Next: a rewind on {pa}. Watch the game clock or the time bar.")
        key = c.cfg.get("replay.seek_key", "KEYCODE_MEDIA_REWIND")
        await ft.step("Replays: rewind and back to live", lambda: ftm.replays(ft, st, yt_pkg, key, 10.0), 75)

    if st.kind == "agent":
        async def graphics():
            say("  The TV graphics: game card, REPLAY tag, score strip (about 40 s, the channel doesn't change).")
            tee = Tee(sys.stdout)
            with contextlib.redirect_stdout(tee):
                await _load("pulse_demo", "stick_graphics_demo.py").main([])
            rep.block("graphics demo output", tee.buf.getvalue(), 2000)
            rep.result("TV graphics", ft.ask("Did you see the game card, the REPLAY tag and the score strip "
                                             "over the video?"))
        await ft.step("TV graphics", graphics, 90)
        if a and yt_pkg:
            await ft.step("Clip box", lambda: ftm.clip_box(ft, st), 120)

    if a and yt_pkg:
        await ft.step("YouTube TV channel learning",
                      lambda: ftm.channel_learning(ft, st, adb, yt_pkg, code_a, a, ch.custom), 100)
    rep.section("Channel learning evidence file")
    ftm.evidence_file(ft, DATA)
    rep.save()

    prime_pkg = adb.packages.get("prime")
    if prime_pkg:
        await ft.step("Prime Video home screen", lambda: ftm.prime_home(ft, adb, prime_pkg), 60)
    else:
        rep.section("Prime Video home screen")
        rep.add("Prime Video isn't installed on the stick")
    await ft.step("Other streaming apps", lambda: ftm.other_apps(ft, adb), 180)
    if a:
        await ft.step(f"Back to YouTube TV on {PRETTY.get(a, a)}",
                      lambda: go(f"youtubetv:{a}", f"YouTube TV on {PRETTY.get(a, a.upper())}"), 90)


_done = False


def finish(report: ftm.Report, status: str) -> None:
    """Save the report and tell the user what to send. Safe to call twice (Ctrl+C lands here too)."""
    global _done
    if _done:
        return
    _done = True
    report.status = status
    saved = report.save()
    say("\nResults:")
    for what, ok, note in report.results:
        say(f"  {ftm.mark(ok)} {what}" + (f" ({note})" if note else ""))
    if report.errors:
        say(f"  {len(report.errors)} step(s) had a problem (they're in the report).")
    # Every check passed after a night was already watched carefully: "first night" can go off by itself.
    # (Run before the first night, the test leaves it on for that night.)
    if firstnight.field_test_passed(report.results, report.errors, status) and firstnight.night_watched(
            DATA / firstnight.LOG_NAME):
        try:
            cfg = Config()
            if firstnight.is_on(cfg):
                cfg.update({"first_night": {"enabled": False, "field_test_passed": True}})
                say("\nEvery check passed: \"First night\" (careful switching) is now off. Turn it back on in Setup.")
        except Exception as e:
            say(f"\n(Couldn't update the first-night setting: {e})")
    say("\nRestart Pulse (start-windows.bat) so it drives the stick.")
    if saved:
        say("\nSend Claude the file data\\" + REPORT_NAME + "\n")
    else:
        say(f"\nCouldn't save {report.path}. Send Claude everything above this line instead.\n")


def new_report() -> ftm.Report:
    return ftm.Report(DATA / REPORT_NAME, words=[os.environ.get("USERNAME", ""), os.environ.get("USER", "")])


async def main(report: ftm.Report) -> None:
    say("Pulse · Fire TV field test (about 6 minutes)\n\nKeep the TV on, on the Fire TV stick's input. "
        "Answer y or n about what the TV shows. Ctrl+C stops (the report is still saved).\n")
    ft = ftm.FieldTest(report, say_fn=say)
    handler = ftm.LogToReport(report)
    logging.getLogger("redzone").addHandler(handler)
    logging.getLogger("redzone").setLevel(logging.INFO)
    try:
        await run(ft)
        finish(report, "finished")
    except (KeyboardInterrupt, asyncio.CancelledError):
        finish(report, "stopped early (Ctrl+C)")
        raise
    except Exception as e:      # anything unexpected: still write what we have
        report.error("test", f"{type(e).__name__}: {e}")
        finish(report, f"stopped by an error: {type(e).__name__}: {e}")
    finally:
        logging.getLogger("redzone").removeHandler(handler)


if __name__ == "__main__":
    REPORT = new_report()
    # A plain loop (not asyncio.run) so Ctrl+C stops at once, even in the middle of a question.
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(main(REPORT))
    except KeyboardInterrupt:
        finish(REPORT, "stopped early (Ctrl+C)")
