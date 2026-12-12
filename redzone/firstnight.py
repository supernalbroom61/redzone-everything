"""The first real night on the Fire TV stick: a careful way to run Pulse, plus a log the user can send.

While "first night" is on (phone: Setup -> "First night: play it safe"), Pulse:
  - stays on each game longer before switching (decider.min_dwell_s),
  - only replays must-see plays (highlight grade A),
  - never opens several games at once (Multiview stays off),
  - still cuts in for a touchdown about to air elsewhere (urgent cuts stay on),
  - writes one line per switch to data/first_night_log.txt: when it decided, when the TV really changed,
    how long it took, the rule that picked it, and where a replay landed.

It's on by default (the app turns it on the first time it starts with this version) and goes off when the
user turns it off on the phone, or when the Fire TV field test (firetv-test.bat) finishes with every check OK
AFTER a night has been watched with it (the log holds some switches). So running the test before the first
night, as the checklist says, keeps first night on for that night.
The settings below are laid OVER the user's own settings while it's on, and their own come back when it's off.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

# Laid over the user's settings while first night is on (Config does the overlay).
PRESET: dict = {
    "decider": {"min_dwell_s": 120, "cut_for_score": True},
    "replay": {"grades": ["A"]},
    "multiview": {"enabled": False},
}

LOG_NAME = "first_night_log.txt"
MAX_BYTES = 2_000_000      # a long night stays small enough to send; the older half moves to .old.txt


def default_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / LOG_NAME


def is_on(cfg) -> bool:
    return bool(cfg.get("first_night.enabled", False))


def turn_on_once(cfg) -> bool:
    """First start with this version: first night goes on, unless the user already chose. True if it changed."""
    if "enabled" in (cfg.overrides.get("first_night") or {}):
        return False
    try:
        cfg.update({"first_night": {"enabled": True}})
    except Exception:     # a read-only folder never stops Pulse from starting
        log.exception("couldn't turn on first night")
        return False
    return True


def night_watched(path: Path | None = None, min_switches: int = 10) -> bool:
    """A real night was watched with first night on: the log holds at least this many switches."""
    path = path or default_path()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return sum(1 for ln in f if " SWITCH " in ln) >= min_switches
    except OSError:
        return False


def field_test_passed(results, errors, status: str) -> bool:
    """The field test finished, nothing failed and nothing went wrong along the way."""
    return status == "finished" and not errors and bool(results) and all(ok is not False for _, ok, _ in results)


class NightLog:
    """One plain-text line per switch, written as it happens (so a crash or a pulled plug keeps what's there)."""

    def __init__(self, cfg, path: Path | None = None, clock=time.time):
        self.cfg = cfg
        self.path = path or default_path()
        self.clock = clock
        self._lock = threading.Lock()
        self._started = False

    @property
    def on(self) -> bool:
        return is_on(self.cfg)

    def write(self, what: str, **facts) -> None:
        if not self.on:
            return
        now = self.clock()
        stamp = time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now * 10) % 10}"
        bits = [f"{k}={_fmt(v)}" for k, v in facts.items() if v is not None and v != ""]
        line = f"{stamp} {what}" + ("  " + "  ".join(bits) if bits else "")
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size > MAX_BYTES:
                    self.path.replace(self.path.with_suffix(".old.txt"))
                with open(self.path, "a", encoding="utf-8") as f:
                    if not self._started:
                        f.write(f"\n===== Pulse first night · started {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} =====\n"
                                f"settings: min stay {self.cfg.get('decider.min_dwell_s')} s · replays grade "
                                f"{'/'.join(self.cfg.get('replay.grades') or ['any'])} · several games at once "
                                f"{'on' if self.cfg.get('multiview.enabled') else 'off'} · urgent cuts "
                                f"{'on' if self.cfg.get('decider.cut_for_score') else 'off'} · dry run "
                                f"{'on' if self.cfg.get('mode.dry_run', True) else 'off'}\n")
                        self._started = True
                    f.write(line + "\n")
        except OSError:      # a full disk never stops the show
            pass

    def switch(self, *, by: str, frm, to, kind: str = "", reason: str = "", decided: float | None = None,
               out=None, replay=None, held: bool | None = None) -> None:
        """A switch has finished (or failed): everything Claude needs to see how it went on the real TV."""
        facts: dict = {"by": by, "from": frm or "-", "to": to or "-", "rule": kind, "why": reason}
        if held is not None:
            facts["heads_up"] = "yes" if held else "no"
        if out is not None:
            ok = "dry-run" if getattr(out, "dry_run", False) else ("ok" if getattr(out, "ok", False) else "FAILED")
            facts["result"] = ok
            confirmed = getattr(out, "confirmed_at", None)
            if decided and confirmed:
                facts["decided_to_on_screen_s"] = round(confirmed - decided, 1)
            facts["took_s"] = _round(getattr(out, "took", None))
            facts["switch_s"] = _round(getattr(out, "switch_s", None))
            if replay is not None:
                facts["replay_s"] = _round(getattr(out, "replay_s", None))
            detail = str(getattr(out, "detail", "") or "")
            if detail:
                facts["detail"] = detail[:160]
        if replay is not None:
            facts["replay_of"] = getattr(replay, "label", "")[:80]
            facts["grade"] = getattr(replay, "grade", "") or "-"
            t = getattr(replay, "t", None)
            if t:
                facts["play_age_s"] = round(self.clock() - t)
        self.write("SWITCH", **facts)


def _round(v):
    return round(v, 1) if isinstance(v, (int, float)) else v


def _fmt(v) -> str:
    s = str(v)
    return f'"{s}"' if " " in s else s
