"""The Fire TV field test (firetv-test.bat): try everything on the real stick and write one report for Claude.

Every step has a time limit; a step that fails or runs out of time is written down and the test goes on.
Questions are plain y/n about what the TV shows, and the time spent answering doesn't count against a step.
The report (data/firetv_report.txt) is saved after every step, so stopping with Ctrl+C still leaves it.

What goes in the report, for tuning Pulse from afar:
- the stick (model, Fire OS, app versions) and the Pulse TV app's version and permissions
- each switch: how long it took, which landed() rule said "playing", every playback report the tuner saw on
  the way, `dumpsys media_session` before and after, and whether YouTube TV's process restarted
- replays: exact or key presses, how far it moved, back to live, and what you saw
- YouTube TV channel learning: what the stick exposes (media session, logcat, intents) and screen dumps of
  the player and the Live guide
- Prime Video's home screen and other streaming apps, as uiautomator sees them
Emails, account names, the stick's name and your Windows user name are blanked out.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from redzone import yttv_learn
from redzone.tuners import prime_nav, services
from redzone.tuners.tuners import STALE_S, TUNERS

# ------------------------------------------------------------------------------------------ redaction

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ACCOUNT = re.compile(r"(Account\s*\{\s*name=)[^,}]*", re.I)
_SIGNED = re.compile(r"((?:signed in as|logged in as|account name|profile name)\s*[:=]?\s*)([^|\n\"<,]+)", re.I)
_HOME = re.compile(r"((?:[A-Za-z]:)?[\\/](?:Users|home)[\\/])[^\\/\s\"']+", re.I)


def redact(text: str, words: tuple[str, ...] | list[str] = ()) -> str:
    """Blank out emails, account and profile names, user folders and any of `words` (e.g. the stick's name)."""
    s = str(text or "")
    s = _EMAIL.sub("<email>", s)
    s = _ACCOUNT.sub(r"\1<account>", s)
    s = _SIGNED.sub(r"\1<name>", s)
    s = _HOME.sub(r"\1<you>", s)
    for w in sorted({w for w in words if w and len(w.strip()) >= 3}, key=len, reverse=True):
        s = re.sub(re.escape(w.strip()), "<name>", s, flags=re.I)
    return s


def trim(text: str, limit: int = 4000) -> str:
    s = str(text or "")
    return s if len(s) <= limit else s[:limit] + f"\n… ({len(s) - limit} more characters cut)"


# ------------------------------------------------------------------------------------------ dumps

_MEDIA_KEEP = re.compile(r"package=|PlaybackState|metadata|description=|active=|ownerPid|Sessions Stack|"
                         r"Media button session|flags=|controller", re.I)


def media_summary(dump: str, max_lines: int = 80) -> str:
    """The lines of `dumpsys media_session` that matter (sessions, their state, title, owner process)."""
    lines = [ln.rstrip() for ln in (dump or "").splitlines() if _MEDIA_KEEP.search(ln)]
    if not lines:
        return "(no media sessions)" if dump else "(nothing read)"
    more = len(lines) - max_lines
    return "\n".join(lines[:max_lines]) + (f"\n… {more} more lines" if more > 0 else "")


def ui_summary(xml: str, max_lines: int = 70) -> str:
    """uiautomator's dump, one line per view that has text or focus: * = focused, then class, text, id, bounds."""
    nodes = prime_nav.parse_ui(xml)
    if not nodes:
        return "(couldn't read the screen: uiautomator dump empty or failed)"
    out, seen = [], set()
    for n in nodes:
        if not (n.label or n.focused):
            continue
        cls = n.cls.rsplit(".", 1)[-1]
        rid = n.rid.rsplit("/", 1)[-1]
        line = (f"{'*' if n.focused else ' '}{'S' if n.selected else ' '} {cls} "
                f"{n.text[:60]!r}" + (f" desc={n.desc[:60]!r}" if n.desc else "") +
                (f" id={rid}" if rid else "") + f" {list(n.bounds)}")
        if line not in seen:
            seen.add(line)
            out.append(line)
    focus = prime_nav.focused(nodes)
    head = f"{len(nodes)} views, {len(out)} with text; focused: {repr(focus.label[:60]) if focus else 'none seen'}"
    more = len(out) - max_lines
    return head + "\n" + "\n".join(out[:max_lines]) + (f"\n… {more} more" if more > 0 else "")


class Watch:
    """Wraps a stick and keeps every playback report the tuner reads, with the time: how landed() saw it."""

    def __init__(self, stick):
        self._st = stick
        self.t0 = time.monotonic()
        self.log: list[tuple[float, dict]] = []

    def __getattr__(self, name):
        return getattr(self._st, name)

    async def playback(self, package: str | None = None) -> dict:
        pb = await self._st.playback(package)
        self.log.append((time.monotonic() - self.t0, dict(pb)))
        return pb


def timeline(log: list[tuple[float, dict]], max_lines: int = 40) -> str:
    """Playback reports as lines; repeats (same state, title and app) are folded into one."""
    out, last, rep = [], None, 0
    for t, pb in log:
        key = (pb.get("state"), pb.get("title"), pb.get("pkg"))
        if key == last:
            rep += 1
            continue
        if rep:
            out.append(f"         (same × {rep})")
        rep, last = 0, key
        age = pb.get("age_ms")
        out.append(f"  +{t:5.1f}s {pb.get('state')!s:<10} title={pb.get('title')!r} pkg={pb.get('pkg')}"
                   + (f" age_ms={age}" if age is not None else "") + f" pos={pb.get('position')}")
    if rep:
        out.append(f"         (same × {rep})")
    if not out:
        return "  (no playback reports)"
    more = len(out) - max_lines
    return "\n".join(out[:max_lines]) + (f"\n  … {more} more" if more > 0 else "")


# ------------------------------------------------------------------------------------------ the report

@dataclass
class Report:
    path: Path
    words: list[str] = field(default_factory=list)       # also blanked out (the stick's name...)
    sections: list[tuple[str, list[str]]] = field(default_factory=list)
    results: list[tuple[str, bool | None, str]] = field(default_factory=list)   # (what, worked?, note)
    errors: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    started: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    status: str = "running"

    def section(self, title: str) -> None:
        self.sections.append((title, []))

    def add(self, line: str = "") -> None:
        if not self.sections:
            self.section("Start")
        self.sections[-1][1].append(str(line))

    def block(self, label: str, text: str, limit: int = 4000) -> None:
        self.add(f"{label}:")
        for ln in trim(text, limit).splitlines() or ["(empty)"]:
            self.add("    " + ln)

    def result(self, what: str, ok: bool | None, note: str = "") -> None:
        self.results.append((what, ok, note))

    def error(self, where: str, what: str) -> None:
        self.errors.append(f"[{where}] {what}")

    def text(self) -> str:
        out = ["Pulse · Fire TV field test report", f"started {self.started} · {self.status}", "",
               "SUMMARY"]
        for what, ok, note in self.results:
            out.append(f"  {mark(ok)} {what}" + (f"  ({note})" if note else ""))
        if not self.results:
            out.append("  (nothing finished)")
        out.append(f"  errors: {len(self.errors)}")
        for title, lines in self.sections:
            out += ["", "=" * 70, title, "=" * 70] + lines
        out += ["", "=" * 70, "ERRORS", "=" * 70] + (self.errors or ["(none)"])
        if self.log:
            out += ["", "=" * 70, "PULSE LOG", "=" * 70] + self.log[-200:]
        return redact("\n".join(out) + "\n", self.words)

    def save(self) -> bool:
        """Write the report (whole, via a temp file). Never raises: a full disk doesn't stop the test."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(self.text(), encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False


def mark(ok: bool | None) -> str:
    return "✅" if ok else "–" if ok is None else "❌"


class LogToReport(logging.Handler):
    """Pulse's own log lines (INFO and up) go into the report too."""

    def __init__(self, report: Report):
        super().__init__(logging.INFO)
        self.report = report

    def emit(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(Exception):
            self.report.log.append(f"{time.strftime('%H:%M:%S')} {record.name}: {record.getMessage()}"[:400])


# ------------------------------------------------------------------------------------------ steps and questions

class FieldTest:
    """Runs steps with time limits and asks the y/n questions. ask_fn/say_fn: input/print (fakes in tests)."""

    def __init__(self, report: Report, ask_fn: Callable[[str], str] = input, say_fn: Callable[[str], None] = print):
        self.report = report
        self._ask = ask_fn
        self._say = say_fn
        self.asked_s = 0.0          # seconds spent waiting for answers (not counted against a step's limit)

    def say(self, text: str = "") -> None:
        with contextlib.suppress(Exception):
            self._say(text)

    def ask(self, q: str) -> bool | None:
        """A y/n question about the TV. None = no answer (the window's input was closed)."""
        t0 = time.monotonic()
        try:
            while True:
                try:
                    a = self._ask(f"  {q} [y/n] ").strip().lower()[:1]
                except EOFError:
                    self.report.add(f"Q: {q} -> (no answer)")
                    return None
                if a in ("y", "n"):
                    self.report.add(f"Q: {q} -> {'yes' if a == 'y' else 'no'}")
                    return a == "y"
        finally:
            self.asked_s += time.monotonic() - t0

    async def step(self, title: str, fn, timeout: float):
        """Run one step (fn: no-argument coroutine function) within `timeout` seconds of device time. A failure
        or timeout is written down and None comes back; the test goes on. Saves the report either way."""
        self.report.section(title)
        self.say(f"\n→ {title}")
        t0, a0 = time.monotonic(), self.asked_s
        task = asyncio.ensure_future(fn())
        try:
            while True:
                left = t0 + timeout + (self.asked_s - a0) - time.monotonic()
                if left <= 0:
                    task.cancel()
                    with contextlib.suppress(BaseException):
                        await task
                    raise TimeoutError
                done, _ = await asyncio.wait({task}, timeout=left)
                if done:
                    return task.result()
        except TimeoutError:
            self._failed(title, f"ran out of time ({timeout:.0f}s)")
        except Exception as e:
            self._failed(title, f"{type(e).__name__}: {e}", traceback.format_exc(limit=8))
        finally:
            if not task.done():
                task.cancel()
            self.report.add(f"(step took {time.monotonic() - t0 - (self.asked_s - a0):.1f}s, "
                            f"plus {self.asked_s - a0:.0f}s answering)")
            self.report.save()
        return None

    def _failed(self, title: str, what: str, tb: str = "") -> None:
        self.report.add(f"STEP FAILED: {what}")
        if tb:
            self.report.block("traceback", tb, 3000)
        self.report.error(title, what)
        self.say(f"  That step didn't work ({what[:120]}). Carrying on.")


# ------------------------------------------------------------------------------------------ on the stick

async def shell(adb, cmd: str, timeout: float = 8.0) -> str:
    """Output of a shell command on the stick, or a note saying why there's none."""
    if adb is None:
        return "(no adb connection)"
    r = await adb.shell(cmd, timeout=timeout)
    return r.out if r.ok else f"(failed: {r.out.strip()[:200]})"


async def media_dump(adb) -> str:
    return await shell(adb, "dumpsys media_session", timeout=8)


async def ui_dump(adb) -> str:
    if adb is None or not callable(getattr(adb, "ui_xml", None)):
        return ""
    return await adb.ui_xml()


async def stick_facts(ft: FieldTest, st, adb) -> None:
    """Model, Fire OS, app versions, and the Pulse TV app's version and permissions."""
    rep = ft.report
    rep.add(f"stick: {st.name or '?'} · model {st.model or '?'} · {st.os or '?'} · driven by {st.kind}")
    props = await shell(adb, "for p in ro.product.manufacturer ro.product.model ro.build.version.release "
                             "ro.build.version.sdk ro.build.version.name ro.build.display.id; do "
                             "echo \"$p=$(getprop $p)\"; done", timeout=8)
    rep.block("system", props, 1200)
    pk = dict(getattr(adb, "packages", {}) or {})
    pk.update(getattr(st, "packages", {}) or {})
    for role, pkg in sorted(pk.items()):
        v = await shell(adb, f"dumpsys package {pkg} | grep -m1 versionName", timeout=8)
        rep.add(f"  {role}: {pkg} {v.strip()}")
    if st.kind == "agent":
        rep.add(f"Pulse TV app: version {getattr(st, 'version', '') or 'unknown'} · permissions {st.perms} · "
                f"graphics {sorted(st.graphics)}")
    rep.add(f"tuning: STALE_S={STALE_S}s, poll every {getattr(st, 'poll_s', '?')}s, "
            f"reports media sessions: {getattr(st, 'reports_media', False)}")


async def switch(ft: FieldTest, st, adb, app: str, ref: str, target: str, label: str,
                 restart_check: bool = False) -> dict:
    """One covered switch, measured. The bumper (if the app draws it) goes up first and comes down on playing."""
    rep = ft.report
    pkg = st.packages.get(TUNERS[app].role, "")
    rep.add(f"target: {target} ({label}) · app package {pkg or 'not installed'}")
    rep.block("media sessions before", media_summary(await media_dump(adb)), 3000)
    pid0 = (await shell(adb, f"pidof {pkg}", timeout=5)).strip() if pkg else ""
    pid1, same = "", None
    w = Watch(st)
    t0 = time.monotonic()
    bumper = False
    if st.kind == "agent" and "bumper" in getattr(st, "graphics", ()):
        bumper = await st.graphic("bumper", 3.0, hold=True, hold_s=45, dim=True, title="PULSE TEST", line=label)
    res = await TUNERS[app].tune(w, ref, target)
    switch_s = time.monotonic() - t0
    if bumper:
        await st.graphic("live" if res.ok else "clear", 0.0, **({} if res.ok else {"what": "bumper"}))
    rep.add(f"result: {'ok' if res.ok else 'FAILED: ' + res.error} · landed rule: {res.how or '-'} · "
            f"tune {res.took:.2f}s · bumper {'up' if bumper else 'not drawn'} · "
            f"switch (bumper up -> playing) {switch_s:.2f}s")
    rep.block("tuner steps", "\n".join(res.steps), 2000)
    rep.block("playback reports during the switch", timeline(w.log), 4000)
    rep.block("media sessions after", media_summary(await media_dump(adb)), 3000)
    if pkg:
        pid1 = (await shell(adb, f"pidof {pkg}", timeout=5)).strip()
        same = bool(pid0) and not pid0.startswith("(") and pid0 == pid1
        rep.add(f"app process: {pid0 or 'not running'} -> {pid1 or 'not running'}"
                + (" (same: changed in place, no restart)" if same else " (new process)" if pid0 else ""))
    fg = await st.foreground()
    rep.add(f"on screen after: {fg or '?'}")
    await asyncio.sleep(2)
    shows = ft.ask(f"Is the TV showing {label}?")
    covered = ft.ask("While it switched, did the Pulse card cover the picture (no black screen, no loading "
                     "screen)?") if bumper else None
    in_place = None
    if restart_check and not bumper:
        in_place = ft.ask("Did YouTube TV change channel without going back to its loading screen?")
    ok = bool(res.ok and shows)
    rep.result(f"switch: {label}", ok, f"{switch_s:.1f}s, {res.how or res.error or '?'}"
               + ("" if covered is None else f", covered={'y' if covered else 'n'}")
               + ("" if in_place is None else f", in place={'y' if in_place else 'n'}"))
    return {"ok": ok, "how": res.how, "took": switch_s, "same_process": same}


async def replays(ft: FieldTest, st, pkg: str, key: str, step_s: float) -> None:
    """Rewind 30 s (exact seek or key presses), check it plays, then back to live."""
    rep = ft.report
    if st.kind == "agent":
        n = st.perms.get("notifications")
        rep.add(f"notification access (needed for exact seeking): {'on' if n else 'OFF'}")
    pb0 = await st.playback(pkg)
    t0 = time.monotonic()
    ok = await st.seek_back(30, key, step_s, pkg)
    took = time.monotonic() - t0
    ls = dict(getattr(st, "last_seek", {}) or {})
    rep.add(f"seek_back(30 s): ok={ok} exact={ls.get('exact')} moved_s={ls.get('moved_s')} in {took:.2f}s "
            f"(key {key}, {step_s:g}s a press if not exact)")
    await asyncio.sleep(3)
    pb1 = await st.playback(pkg)
    rep.add(f"position before {pb0.get('position')} ({pb0.get('state')}) -> after {pb1.get('position')} "
            f"({pb1.get('state')})")
    back = ft.ask("Did the game jump back about 30 seconds?")
    playing = ft.ask("Is it playing now (not paused, not stuck loading)?")
    rep.result("replay: rewind 30 s", bool(ok and back and playing),
               f"{'exact' if ls.get('exact') else 'key presses'}, moved {ls.get('moved_s')}s")
    t0 = time.monotonic()
    live = await st.seek_to_live(pkg)
    rep.add(f"seek_live: {'ok' if live else 'not possible (Pulse re-sends the channel instead)'} "
            f"in {time.monotonic() - t0:.2f}s")
    await asyncio.sleep(3)
    pb2 = await st.playback(pkg)
    rep.add(f"after back-to-live: position {pb2.get('position')} ({pb2.get('state')})")
    if live:
        at_live = ft.ask("Did it jump forward to live again?")
        rep.result("replay: back to live", bool(at_live), "seek_live")
    else:
        rep.result("replay: back to live", None, "this stick can't; Pulse re-sends the channel")


# Two small public sample videos (no DRM), from the ExoPlayer project's own test media on Google Cloud Storage.
CLIP_SAMPLES = (
    {"id": "ft-clip-1", "url": "https://storage.googleapis.com/exoplayer-test-media-1/mp4/android-screens-10s.mp4",
     "dur_s": 8.0, "title": "TD", "team": "KC", "color": "#E31837", "game": "KC 21 – BUF 17", "chip": "HIGHLIGHT"},
    {"id": "ft-clip-2", "url": "https://storage.googleapis.com/exoplayer-test-media-0/BigBuckBunny_320x180.mp4",
     "start_s": 30.0, "dur_s": 8.0, "title": "GOAL", "team": "PHI", "color": "#004C54", "game": "PHI 2 – NYR 1",
     "chip": "REPLAY"},
)


async def _clip_until(st, cid: str, states: tuple[str, ...], limit: float, log: list) -> dict:
    """Poll GET /clip until clip `cid` is in one of `states` (or the time runs out); every change goes in `log`."""
    t0 = time.monotonic()
    s: dict = {}
    while time.monotonic() - t0 < limit:
        s = await st.clip_state()
        if not log or (log[-1][1], log[-1][2]) != (s.get("id"), s.get("state")):
            log.append((round(time.monotonic() - t0, 2), s.get("id"), s.get("state"), s.get("err", "")))
        if s.get("id") == cid and s.get("state") in states:
            break
        await asyncio.sleep(0.25)
    return s


async def clip_box(ft: FieldTest, st, hold_s: float = 4.0) -> None:
    """Two clips in Pulse's own box over YouTube TV: slide in, crossfade to the second, slide out."""
    rep = ft.report
    if not getattr(st, "clips", False):
        rep.add(f"this Pulse TV app ({getattr(st, 'version', '') or '?'}) has no clip box")
        rep.result("clip box", None, "update the Pulse TV app")
        return
    ft.say("  Two clips will play in a box over the game. Press play/pause on the remote while they play.")
    a, b = CLIP_SAMPLES
    log: list = []
    t0 = time.monotonic()
    ok1 = await st.clip({**a, "enter": "slide", "exit": "slide"})
    s1 = await _clip_until(st, a["id"], ("playing", "error"), 8.0, log)
    first_s = time.monotonic() - t0
    await asyncio.sleep(hold_s)
    ok2 = await st.clip({**b, "enter": "slide", "exit": "slide"})
    s2 = await _clip_until(st, b["id"], ("playing", "error"), 8.0, log)
    await asyncio.sleep(hold_s)
    stopped = await st.clip_stop(b["id"], "slide")
    await asyncio.sleep(1.0)
    log.append((round(time.monotonic() - t0, 2), "stop", stopped, ""))
    rep.add(f"clip 1: sent={ok1} state={s1.get('state')} first picture after {first_s:.1f}s {s1.get('err') or ''}")
    rep.add(f"clip 2: sent={ok2} state={s2.get('state')} {s2.get('err') or ''}")
    rep.block("clip states", "\n".join(f"{t:>6}s {i} {st_} {e}" for t, i, st_, e in log), 2000)
    answers = {
        "slid in": ft.ask("Box slid in smoothly?"),
        "no black flash": ft.ask("Video started without a black flash?"),
        "crossfade": ft.ask("Second clip crossfaded in?"),
        "slid out": ft.ask("Box slid out?"),
        "remote ok": ft.ask("Remote still controlled YouTube TV?"),
    }
    rep.add("answers: " + ", ".join(f"{k}={'?' if v is None else 'y' if v else 'n'}" for k, v in answers.items()))
    bad = [k for k, v in answers.items() if v is False]
    played = s1.get("state") == "playing" and s2.get("state") == "playing"
    rep.result("clip box", bool(played and not bad and all(v is not None for v in answers.values())),
               ", ".join(bad) if bad else ("" if played else "a clip didn't play"))


async def channel_learning(ft: FieldTest, st, adb, pkg: str, expected: str, key: str, custom: dict) -> None:
    """What the stick tells us about the YouTube TV channel playing now, and whether the Live guide opens."""
    rep = ft.report
    np = await yttv_learn.read_now_playing(st, pkg, adb=adb, custom=custom, overlay=True)
    codes = [f"{c} ({src})" for c, src in np.codes]
    rep.add(f"channel playing (expected {key}): the stick names {np.key or 'nothing'}")
    rep.add(f"codes found: {', '.join(codes) or 'none'} · the code we opened: {expected} · "
            f"{'FOUND' if any(c == expected for c, _ in np.codes) else 'not found'}")
    rep.block("what was read", np.evidence, 4000)
    rep.block("logcat watch links", await shell(
        adb, "logcat -d -t 1500 2>/dev/null | grep -E 'watch/|[?&]v=|videoId|video_id|tv.youtube' | tail -25",
        timeout=10), 3000)
    rep.block("player intent", await shell(adb, f"dumpsys activity activities | grep -A3 -E '{pkg}' | "
                                                "grep -m8 -E 'dat=|Intent'", timeout=8), 1500)
    t0 = time.monotonic()
    xml = await ui_dump(adb)
    rep.block(f"player screen (uiautomator dump took {time.monotonic() - t0:.1f}s)", ui_summary(xml), 4000)
    await st.key("KEYCODE_DPAD_DOWN")       # shows the player bar on most apps (never pauses)
    await asyncio.sleep(1.5)
    rep.block("player screen with its bar showing", ui_summary(await ui_dump(adb)), 4000)
    rep.result("channel learning: channel named", bool(np.key), np.key or "the stick didn't say")
    rep.result("channel learning: code found", any(c == expected for c, _ in np.codes),
               ", ".join(sorted({s for _, s in np.codes})) or "no source showed a code")
    r = await st.view(yttv_learn.GUIDE_URL, pkg)
    rep.add(f"opened {yttv_learn.GUIDE_URL}: {'ok' if r.ok else 'failed'} {r.out[:160]!r}")
    await asyncio.sleep(6)
    t0 = time.monotonic()
    xml = await ui_dump(adb)
    rep.add(f"guide uiautomator dump took {time.monotonic() - t0:.1f}s")
    text = prime_nav.screen_text(prime_nav.parse_ui(xml)) or await st.screen_text()
    keys = yttv_learn.guide_keys(text, custom)
    rep.add(f"channels readable on screen: {', '.join(keys) or 'none'}")
    rep.block("guide screen", ui_summary(xml), 5000)
    guide = ft.ask("Is the TV showing YouTube TV's Live guide (a list of channels)?")
    rep.result("channel learning: Live guide opens", guide, f"{len(keys)} channels readable")


def evidence_file(ft: FieldTest, data: Path) -> None:
    p = data / yttv_learn.EVIDENCE
    if p.exists():
        ft.report.block(f"{p.name} (from an earlier Learn my channels)", p.read_text(errors="replace"), 6000)
    else:
        ft.report.add(f"{p.name}: none yet (Learn my channels hasn't left any)")


async def prime_home(ft: FieldTest, adb, pkg: str) -> None:
    """Open Prime Video and read its home screen: can uiautomator see tiles, tabs and the focus?"""
    rep = ft.report
    opened = await prime_nav.open_app(adb, pkg)
    rep.add(f"opened Prime ({pkg}): {opened}")
    await asyncio.sleep(8)
    t0 = time.monotonic()
    xml = await ui_dump(adb)
    rep.add(f"uiautomator dump took {time.monotonic() - t0:.1f}s")
    nodes = prime_nav.parse_ui(xml)
    tab = prime_nav.find_tab(nodes, set())
    rep.add(f"tabs found: {tab[0] if tab else 'none'} · LIVE on screen: {'live' in prime_nav.screen_text(nodes)}")
    rep.block("Prime home screen", ui_summary(xml), 6000)
    f0 = prime_nav.focused(nodes)
    await adb.key("KEYCODE_DPAD_DOWN")
    await asyncio.sleep(1.5)
    f1 = prime_nav.focused(prime_nav.parse_ui(await ui_dump(adb)))
    rep.add(f"focus before Down: {repr(f0.label[:60]) if f0 else 'none seen'} -> after: "
            f"{repr(f1.label[:60]) if f1 else 'none seen'}")
    seen = ft.ask("Is Prime Video open (its home screen, or a 'Who's watching' screen)?")
    rep.result("Prime: home screen readable", bool(seen and nodes),
               f"{len(nodes)} views, focus {'seen' if f0 else 'not seen'}")


STREAMING_WORDS = ("peacock", "cbs", "paramount", "espn", "nfl", "wbd", "hbo", "max", "fox", "netflix", "apple")


async def other_apps(ft: FieldTest, adb, wait_s: float = 7.0, most: int = 8) -> None:
    """The streaming apps on the stick (`pm list packages`), and each installed service app's home screen as
    uiautomator sees it, with how long the dump took (for the screen navigators; they replace the hand-made
    screens in tests/fixtures/service_ui). Prime and YouTube TV have their own steps. Then Home."""
    rep = ft.report
    out = await shell(adb, "pm list packages", timeout=10)
    installed = set(re.findall(r"package:([\w.]+)", out))
    streaming = sorted(p for p in installed if any(w in p.lower() for w in STREAMING_WORDS))
    rep.block("streaming apps installed (pm list packages)", "\n".join(streaming) or "(none)", 2000)
    found = services.find_packages(installed)
    todo = [(k, p) for k, p in found.items() if k != "prime"][:most]
    rep.add("service apps to open: " + (", ".join(f"{k} ({p})" for k, p in todo) or "none installed"))
    for key, pkg in todo:
        try:
            ok = await prime_nav.open_app(adb, pkg)
            if not ok:
                rep.add(f"{key} ({pkg}): couldn't open it")
                continue
            await asyncio.sleep(wait_s)
            t0 = time.monotonic()
            xml = await ui_dump(adb)
            took = time.monotonic() - t0
            rep.add(f"{key} ({pkg}): on screen {await adb.foreground() or '?'} · uiautomator dump took {took:.1f}s")
            rep.block(f"{key} home screen", ui_summary(xml, 40), 3000)
            rep.result(f"{key}: home screen readable", bool(prime_nav.parse_ui(xml)) or None, f"dump {took:.1f}s")
        except Exception as e:      # one app's trouble doesn't stop the others
            rep.add(f"{key}: {type(e).__name__}: {e}")
            rep.error(f"other apps: {key}", f"{type(e).__name__}: {e}")
        finally:
            with contextlib.suppress(Exception):
                await adb.key("KEYCODE_HOME")
