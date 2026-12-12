"""Learn your YouTube TV channel codes from the YouTube TV app on the stick, with no typing.

YouTube TV's watch codes differ per account (your ESPN code matched none of the public ones), so the only
place to get yours is your own YouTube TV. Two ways, both on a Fire TV stick:

1. "Learn my channels" (one tap on the phone, and once by itself after a stick is first paired): Pulse opens
   YouTube TV's Live guide and walks down it with the D-pad. On each row it presses select, waits for the
   stick to say video is playing, reads WHAT is playing (which channel) and ITS CODE, saves the pair, presses
   Back and moves down a row. When the bottom is reached (the same channel plays twice) it re-opens the guide
   and walks up, for rows above where the guide opened. A stick readable over adb (with positions) skips rows
   whose name isn't a channel Pulse uses, so it doesn't sit through every home-shopping channel.
2. Passively: whenever YouTube TV is on screen (you tuned it, or Pulse did), Pulse reads the same two things
   every so often and saves the pair.

Where "which channel" comes from: the app's media session (title/artist/subtitle, read by the Pulse TV app or
`dumpsys media_session`), else a player overlay that names exactly one channel.
Where "its code" comes from, best first: a video id in the media session's metadata (media id/URI, read by
the Pulse TV app), the newest watch link in logcat, a watch link in the player activity's intent.

HONEST STATUS: none of these code sources has been seen on a real stick yet. The parsing and the walk are
tested with hand-made dumps (tests/test_yttv_learn.py) in the shapes Android prints, not real ones. If the app
exposes no code anywhere, the walk stops after a few rows with a clear message and leaves what it saw in
data/yttv_learn_evidence.txt, so the real shape can be checked and the parser fixed. A code is only saved when
the channel is named AND the code is new (never another channel's code, never the code the app was opened
with), so a stale or wrong source can't link the wrong channel.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from redzone.channels import NETWORKS, PRETTY, known_key, parse_yttv_link
from redzone.tuners import prime_nav
from redzone.tuners.adb import YTTV_PACKAGES

if TYPE_CHECKING:
    from redzone.engine import Engine

log = logging.getLogger(__name__)

GUIDE_URL = "https://tv.youtube.com/live"   # the Live guide (the app claiming this link is unverified)
DOWN, UP, SELECT, BACK = "KEYCODE_DPAD_DOWN", "KEYCODE_DPAD_UP", "KEYCODE_DPAD_CENTER", "KEYCODE_BACK"
HOW_GUIDE, HOW_PLAYING = "guide", "playing"
PASSIVE_EVERY_S = 15.0       # passive look while YouTube TV is on screen
EVIDENCE = "yttv_learn_evidence.txt"

# Video ids in dumps: watch links, ?v= links, and id-ish keys followed by an 11-character id.
_ID = r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])"
CODE_RES = [re.compile(r"tv\.youtube\.com/watch/" + _ID),
            re.compile(r"youtube\.com/watch\?(?:\S*?&)?v=" + _ID),
            re.compile(r"(?:video_?id|videoId|media_?id|mediaId|MEDIA_ID|MEDIA_URI)[\"'=: ]+(?:\S*?/watch/)?" + _ID),
            re.compile(r"/watch/" + _ID)]
# Media session fields that name the channel (YouTube's web player puts the channel in "artist").
CHANNEL_FIELDS = ("artist", "subtitle", "album", "android.media.metadata.ARTIST",
                  "android.media.metadata.DISPLAY_SUBTITLE", "android.media.metadata.ALBUM_ARTIST",
                  "android.media.metadata.ALBUM", "android.media.metadata.AUTHOR")
TITLE_FIELDS = ("title", "android.media.metadata.TITLE", "android.media.metadata.DISPLAY_TITLE")
GENERIC = {"hd", "sd", "live", "channel", "east", "west", "tv", "network", "the", "on", "now"}


def find_codes(text: str) -> list[str]:
    """Every video id in a dump, in order of appearance, once each."""
    out: list[str] = []
    for line in (text or "").splitlines():
        hits = []
        for rx in CODE_RES:
            hits += [(m.start(), m.group(1)) for m in rx.finditer(line)]
        for _, c in sorted(hits):
            if c not in out:
                out.append(c)
    return out


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9+]+", (s or "").lower())


def exact_channel(text: str, custom: dict[str, str] | None = None) -> str | None:
    """The channel a short text IS (not merely mentions): "ESPN", "ESPN HD", "FOX Sports 1" -> fs1;
    "College GameDay on ESPN" -> None (that's a show)."""
    key = known_key(text, custom)
    if not key or len(text or "") > 40:
        return None
    names = [PRETTY.get(key, "")] + [a for a, k in NETWORKS.items() if k == key] + [(custom or {}).get(key, "")]
    names += {"fs1": ["fox sports 1"], "fs2": ["fox sports 2"], "redzone": ["nfl redzone"],
              "cbssn": ["cbs sports network"], "golf": ["golf channel"]}.get(key, [])
    allowed = set(GENERIC)
    for n in names:
        allowed |= set(_words(n))
    return key if set(_words(text)) <= allowed else None


def channel_of(meta: dict | None, custom: dict[str, str] | None = None) -> str | None:
    """Which channel the media session says is playing, or None when it doesn't clearly say."""
    meta = meta or {}
    vals = [str(meta.get(f) or "") for f in CHANNEL_FIELDS]
    for v in vals:
        k = exact_channel(v, custom)
        if k:
            return k
    for v in vals:
        if 0 < len(v) <= 30:
            k = known_key(v, custom)
            if k:
                return k
    for f in TITLE_FIELDS:
        k = exact_channel(str(meta.get(f) or ""), custom)
        if k:
            return k
    return None


def overlay_channel(text: str, custom: dict[str, str] | None = None) -> str | None:
    """A player overlay that names exactly one channel (the guide names many, so it never counts)."""
    keys = {k for k in (exact_channel(p.strip(), custom) for p in re.split(r"\s*\|\s*|\n", text or "")) if k}
    return keys.pop() if len(keys) == 1 else None


def guide_keys(text: str, custom: dict[str, str] | None = None) -> list[str]:
    """Channels named on screen, in order: what the Live guide lists."""
    out: list[str] = []
    for p in re.split(r"\s*\|\s*|\n", text or ""):
        k = exact_channel(p.strip(), custom)
        if k and k not in out:
            out.append(k)
    return out


def guide_visible(text: str, custom: dict[str, str] | None = None) -> bool:
    return len(guide_keys(text, custom)) >= 3


def session_meta(dump: str, pkg: str) -> tuple[dict, str]:
    """`dumpsys media_session` -> ({title, subtitle, state}, that session's block of text) for one app.
    Android prints `metadata: size=N, description=<title>, <subtitle>, <description>` per session."""
    block, cur, keep = [], None, False
    for line in (dump or "").splitlines():
        m = re.search(r"\bpackage=([\w.]+)", line)
        if m:
            cur = m.group(1)
            keep = cur == pkg
        if keep:
            block.append(line)
    text = "\n".join(block)
    meta: dict = {}
    m = re.search(r"description=(.*)", text)
    if m:
        parts = [p.strip() for p in m.group(1).split(", ")]
        parts = ["" if p == "null" else p for p in parts]
        meta["title"] = parts[0] if parts else ""
        if len(parts) > 1:
            meta["subtitle"] = parts[1]
    m = re.search(r"state=PlaybackState \{state=(\d+)", text)
    if m:
        meta["state"] = int(m.group(1))
    return meta, text


@dataclass
class NowPlaying:
    key: str | None                  # channel key, if the app clearly says
    codes: list[tuple[str, str]]     # (code, where it came from), best source first
    ident: str                       # anything that tells two rows apart (channel, title, code)
    evidence: str = ""

    def code(self, exclude: set[str]) -> tuple[str, str] | None:
        return next(((c, s) for c, s in self.codes if c not in exclude), None)


def can_shell(st) -> bool:
    return st is not None and getattr(st, "kind", "") == "adb" and callable(getattr(st, "shell", None))


async def read_now_playing(stick, pkg: str, adb=None, custom: dict[str, str] | None = None,
                           overlay: bool = False) -> NowPlaying:
    """What YouTube TV is playing on this stick: the channel and candidate codes. adb: a stick that runs shell
    commands on the same device (the stick itself over adb, or the adb helper of a Pulse TV app stick)."""
    pb = await stick.playback(pkg)
    meta = dict(pb.get("meta") or {}) if isinstance(pb.get("meta"), dict) else {}
    if pb.get("title") and "title" not in meta:
        meta["title"] = pb.get("title")
    codes: list[tuple[str, str]] = [(c, "metadata") for c in find_codes(json.dumps(meta))]
    ev = [f"playback: {json.dumps(pb, default=str)[:600]}"]
    if adb is not None:
        r = await adb.shell("dumpsys media_session", timeout=6)
        smeta, block = session_meta(r.out if r.ok else "", pkg)
        for k, v in smeta.items():
            meta.setdefault(k, v)
        codes += [(c, "media session") for c in find_codes(block)]
        r = await adb.shell("logcat -d -t 600 2>/dev/null | grep -E 'watch/|[?&]v=|videoId|video_id' | tail -20",
                            timeout=8)
        codes += [(c, "logcat") for c in reversed(find_codes(r.out if r.ok else ""))]   # newest first
        r = await adb.shell(f"dumpsys activity activities | grep -E 'dat=|{pkg}' | grep -m8 -E 'dat='", timeout=6)
        codes += [(c, "intent") for c in find_codes(r.out if r.ok else "")]
        ev.append(f"media session: {block[:1500]}")
        ev.append(f"intent: {(r.out or '')[:600]}")
    key = channel_of(meta, custom)
    if key is None and overlay:
        txt = await (adb or stick).screen_text()
        key = overlay_channel(txt, custom)
        ev.append(f"screen: {txt[:600]}")
    seen: set[str] = set()
    uniq = [(c, s) for c, s in codes if parse_yttv_link(c) == c and not (c in seen or seen.add(c))]
    ident = key or str(meta.get("title") or "") or (uniq[0][0] if uniq else "")
    return NowPlaying(key, uniq, ident, "\n".join(ev))


async def press_many(stick, key: str, n: int) -> None:
    """n presses of one key, in one adb command when the stick takes shell commands."""
    if n <= 0:
        return
    if can_shell(stick):
        await stick.shell("; ".join([f"input keyevent {key}"] * n), timeout=4 + n)
    else:
        await stick.key(*([key] * n))


@dataclass
class LearnState:
    running: bool = False
    phase: str = ""                  # waiting | opening | walking | done | failed | stopped
    message: str = ""
    checked: int = 0                 # guide rows tuned
    learned: list[str] = field(default_factory=list)   # channel keys saved this run
    started: float = 0.0
    finished: float = 0.0

    def view(self) -> dict:
        return {"running": self.running, "phase": self.phase, "message": self.message, "checked": self.checked,
                "learned": [PRETTY.get(k, k) for k in self.learned], "started": self.started,
                "finished": self.finished}


class ChannelLearner:
    """The "Learn my channels" job and the passive learner, for the engine's TV (see the module doc)."""
    play_wait_s = 12.0       # select -> video playing
    settle_s = 1.2           # after Back / a D-pad press
    max_rows = 70            # per direction
    blind_rows = 3           # rows with no channel and no code before giving up (the app doesn't say)

    def __init__(self, engine: "Engine"):
        self.e = engine
        self.state = LearnState()
        self._task: asyncio.Task | None = None
        self._stop = False
        self._next_passive = 0.0
        self._tried: set[str] = set()   # channels tuned this run (both walks)
        self._coded = 0                 # rows that showed any code this run

    # ------------------------------------------------------------------ helpers
    @property
    def channels(self):
        return self.e.channels

    def _stick(self):
        c = self.e.control
        return c.hidden or c.main      # two sticks: learn on the one you're not watching

    @staticmethod
    async def _adb_for(st):
        """A shell on the same stick: itself, or (Pulse TV app) an adb connection to it, if ADB debugging is on."""
        if can_shell(st):
            return st
        return await prime_nav.reader_for(st) if getattr(st, "kind", "") == "agent" else None

    @staticmethod
    def _adb_now(st):
        """Same, without connecting: only an adb connection already open (the passive look runs every few
        seconds and must not keep dialing a stick whose ADB debugging is off)."""
        if can_shell(st):
            return st
        helper = prime_nav._helpers.get(str(getattr(st, "host", "")).split(":")[0])
        return helper if getattr(helper, "state", "") == "connected" else None

    def _exclude(self, key: str, stale: set[str] = frozenset()) -> set[str]:
        """Codes that can't be this channel's: any other channel's code in use or seen working."""
        ch = self.channels
        keys = set(PRETTY) | set(ch.codes) | set(ch.builtin) | set(ch.shared) | set(ch.confirmed)
        out = {ch.code_for(k) for k in keys if k != key} | {(v or {}).get("code") for k, v in ch.confirmed.items()
                                                              if k != key}
        return {c for c in out if c} | set(stale)

    def _banner(self, st, text: str, seconds: float = 6.0) -> None:
        if getattr(st, "kind", "") in ("agent", "relay") and self.e.cfg.get("agent.overlay", True):
            asyncio.get_running_loop().create_task(st.overlay(text, seconds))

    def _evidence(self, text: str) -> None:
        try:
            p = self.channels.path.with_name(EVIDENCE)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text[:20000])
        except OSError:
            pass

    # ------------------------------------------------------------------ passive
    async def passive(self, st, fg: str, now: float) -> bool:
        """YouTube TV is on screen: if it clearly says which channel and its code, save them. True = saved."""
        pkg = (fg or "").split("/")[0]
        if pkg not in YTTV_PACKAGES or self.state.running or now < self._next_passive:
            return False
        self._next_passive = now + PASSIVE_EVERY_S
        try:
            np = await read_now_playing(st, pkg, None, self.channels.custom)
            if not (np.key and np.code(self._exclude(np.key or ""))):
                adb = self._adb_now(st)
                if adb is not None:
                    np = await read_now_playing(st, pkg, adb, self.channels.custom)
            if not np.key:
                return False
            hit = np.code(self._exclude(np.key))
            if not hit:
                return False
            changed = self.channels.learn(np.key, hit[0], HOW_PLAYING)
        except Exception:   # never let bookkeeping get in the way of watching
            log.exception("passive channel learning failed")
            return False
        if changed:
            log.info("learned %s = %s from what's playing (%s)", np.key, hit[0], hit[1])
            self.e.toast(f"Pulse learned your {PRETTY.get(np.key, np.key)} channel", "ok")
            self.e.broadcast()
        return changed

    # ------------------------------------------------------------------ the job
    def view(self) -> dict:
        return {**self.state.view(), "last": self.channels.scan_log}

    def start(self, why: str = "phone", wait_idle: bool = False) -> tuple[bool, str]:
        if self._task and not self._task.done():
            return False, "Pulse is already learning your channels"
        st = self._stick()
        if st is None and not wait_idle:
            return False, "Connect your Fire TV stick first (Setup → TV)"
        if st is not None and not st.packages.get("youtubetv"):
            return False, "YouTube TV isn't installed on the stick"
        self._stop = False
        self.state = LearnState(running=True, phase="waiting" if wait_idle else "opening", started=time.time(),
                                message="Waiting until the TV is free" if wait_idle else "Opening YouTube TV")
        self._task = asyncio.get_running_loop().create_task(self._run(why, wait_idle))
        return True, ("Learning your channels on the TV: it takes a few minutes" if not wait_idle else
                      "Pulse will learn your channels once the TV is free")

    def stop(self) -> tuple[bool, str]:
        if not (self._task and not self._task.done()):
            return False, "Nothing to stop"
        self._stop = True
        return True, "Stopping…"

    def first_pair(self, host: str) -> bool:
        """A stick was just paired: learn the channels by themselves, once ever."""
        if self.channels.scan_log.get("at") or (self._task and not self._task.done()):
            return False
        return self.start("first pairing", wait_idle=True)[0]

    def _idle(self) -> bool:
        """The TV is free: Pulse hasn't put a game on it, or Auto is paused."""
        c = self.e.control
        if self.e.decider.user.paused:
            return True
        # A replay leaves on_target empty too (the TV is rewound, not on live), and a switch on its way (heads-up
        # counting down, or the tune itself) hasn't set it yet: neither is a free TV.
        busy = c.replay_on is not None or (c._task is not None and not c._task.done()) \
            or time.time() < c.busy_until or self.e.tv.pending is not None
        return c.on_target is None and not busy

    async def _run(self, why: str, wait_idle: bool) -> None:
        s = self.state
        try:
            if wait_idle:
                await asyncio.sleep(20)          # let "Pulse is connected" show first
                deadline = time.time() + 8 * 3600
                while not (self._idle() and self._stick() is not None):
                    if self._stop or time.time() > deadline:
                        s.phase, s.message = "stopped", "Didn't start: the TV was busy"
                        return
                    await asyncio.sleep(30)
            st = self._stick()
            if st is None:
                s.phase, s.message = "failed", "The stick isn't connected"
                return
            c = self.e.control
            async with c._lock:              # Auto's switches wait until this is done
                c.busy_until = float("inf")   # our key presses aren't you using the TV
                try:
                    await self._learn(st)
                finally:
                    c.busy_until = time.time() + 8.0
                    if st is c.hidden:
                        c.hidden_target, c.hidden_game, c.hidden_ready = None, None, False
                    else:
                        c.on_target = None    # the TV is wherever the walk left it
        except asyncio.CancelledError:
            s.phase, s.message = "stopped", "Stopped"
            raise
        except Exception as e:
            log.exception("learning channels crashed")
            s.phase, s.message = "failed", f"Something went wrong: {e}"
        finally:
            s.running, s.finished = False, time.time()
            if s.phase in ("done", "failed", "stopped"):
                self.channels.scan_log = {"at": s.finished, "why": why, "learned": len(s.learned),
                                          "checked": s.checked, "phase": s.phase, "message": s.message}
                self.channels.save()
            if s.learned:
                self.e.decide()
            self.e.toast(s.message, "ok" if s.learned else "warn")
            self.e.broadcast()

    async def _learn(self, st) -> None:
        s = self.state
        pkg = st.packages.get("youtubetv")
        if not pkg:
            s.phase, s.message = "failed", "YouTube TV isn't installed on the stick"
            return
        adb = await self._adb_for(st)
        await st.key("KEYCODE_WAKEUP")
        s.phase, s.message = "opening", "Opening YouTube TV's Live guide"
        self.e.broadcast()
        if not await self._open_guide(st, pkg, adb):
            s.phase = "failed"
            s.message = "Couldn't open YouTube TV's Live guide. Open it on the TV, then tap Learn again."
            return
        stale = set()
        if adb is not None:   # the code the app was opened with sits in its intent: never a new channel's
            r = await adb.shell("dumpsys activity activities | grep -m8 -E 'dat='", timeout=6)
            stale = set(find_codes(r.out if r.ok else ""))
        self._banner(st, "Pulse is learning your YouTube TV channels. It takes a few minutes. "
                         "Stop it any time on the phone: Setup → Channels.", 10)
        s.phase, s.message = "walking", "Learning channels"
        self.e.broadcast()
        evidence: list[str] = []
        self._tried, self._coded = set(), 0
        why, idents, moves = await self._walk(st, pkg, adb, DOWN, stale, evidence)
        if why == "bottom" and moves and self._coded and not self._stop:
            # Rows above where the guide opened: open it again and walk up. If it opens on the bottom row
            # (the last channel played) rather than where it first opened, jump back up there first.
            await st.view(GUIDE_URL, pkg)
            if await self._open_guide(st, pkg, adb):
                why = (await self._walk(st, pkg, adb, UP, stale, evidence, jump=(idents[-1], moves)))[0]
        n = len(s.learned)
        if self._stop:
            s.phase, s.message = "stopped", f"Stopped. Learned {n} channel{'s' * (n != 1)}."
        elif why == "left":
            s.phase, s.message = "stopped", f"Stopped: YouTube TV was closed. Learned {n} channel{'s' * (n != 1)}."
        elif not n and s.checked and not self._coded:   # no row showed a code anywhere
            s.phase = "failed"
            s.message = ("YouTube TV on this stick doesn't say which channel or code it's playing, so Pulse can't "
                         "learn them this way yet. Channels still link themselves when they work.")
        else:
            s.phase = "done"
            s.message = f"Learned {n} channel{'s' * (n != 1)} from YouTube TV" if n else \
                "Checked the guide: no new channels to learn"
        if n == 0 and evidence:
            self._evidence("\n\n".join(evidence))
        self._banner(st, s.message, 6)

    async def _open_guide(self, st, pkg: str, adb) -> bool:
        reader = adb or st
        custom = self.channels.custom
        if guide_visible(await reader.screen_text(), custom):
            return True
        await st.view(GUIDE_URL, pkg)
        for _ in range(8):
            await asyncio.sleep(self.settle_s * 1.5)
            text = await reader.screen_text()
            if guide_visible(text, custom):
                return True
            if any(w in text.lower() for w in prime_nav.PROFILE_WORDS):
                await st.key(SELECT)    # "Who's watching?": the last-used account
        return False

    async def _focused_key(self, adb) -> tuple[str | None, tuple | None]:
        """(channel the focused guide row names, its bounds) on a stick readable with positions."""
        if adb is None or not callable(getattr(adb, "ui_xml", None)):
            return None, None
        nodes = prime_nav.parse_ui(await adb.ui_xml())
        f = prime_nav.focused(nodes)
        if f is None:
            return None, None
        keys = guide_keys(prime_nav.subtree_text(nodes, prime_nav.tile_of(nodes, f.idx)), self.channels.custom)
        return (keys[0] if keys else None), f.bounds

    async def _walk(self, st, pkg: str, adb, step: str, stale: set[str], evidence: list[str],
                    jump: tuple[str, int] | None = None) -> tuple[str, list[str], int]:
        """Walk the guide one row at a time in one direction. Returns (why it stopped, what each tuned row
        played, D-pad presses made). Why: bottom (the same row twice) | left (you left YouTube TV) |
        edge (selected rows stopped playing) | blind (no code anywhere) | stop | rows (walked max_rows).
        jump (ident, n): if the first row tuned plays ident, press the other way n times first."""
        s = self.state
        prev_bounds = None
        idents: list[str] = []
        blind = skipped_same = moves = stalled = 0
        tried = self._tried
        for _ in range(self.max_rows):
            if self._stop:
                return "stop", idents, moves
            fkey, bounds = await self._focused_key(adb)
            if bounds is not None and bounds == prev_bounds:
                skipped_same += 1
                if skipped_same >= 2:
                    return "bottom", idents, moves    # the D-pad press didn't move focus: end of the guide
            else:
                skipped_same = 0
            prev_bounds = bounds
            mine = self.channels.codes.get(fkey or "") and self.channels.code_how.get(fkey or "", "you") == "you"
            if bounds is not None and (fkey is None or fkey in tried or mine):
                await press_many(st, step, 1)   # not a channel Pulse uses (or done already): don't tune it
                moves += 1
                await asyncio.sleep(self.settle_s / 2)
                continue
            await st.key(SELECT)
            playing = await self._wait_playing(st, pkg)
            np = await read_now_playing(st, pkg, adb, self.channels.custom, overlay=True)
            s.checked += 1
            if len(evidence) < 4:
                evidence.append(f"--- row {s.checked} (playing={playing})\n{np.evidence}")
            stalled = 0 if playing else stalled + 1
            if stalled >= 2:                      # two rows that never played: past the guide's edge (a menu)
                await st.key(BACK)
                return "edge", idents, moves
            if np.ident and idents and np.ident == idents[-1]:
                await st.key(BACK)
                return "bottom", idents, moves
            if jump and not idents and np.ident and np.ident == jump[0]:
                await st.key(BACK)                # opened on the row the last walk ended on
                await asyncio.sleep(self.settle_s)
                await press_many(st, step, jump[1])
                idents.append(np.ident)
                continue
            idents.append(np.ident)
            key = np.key or fkey
            hit = np.code(self._exclude(key or "", stale)) if key else None
            if key:
                tried.add(key)
            if key and hit:
                self.channels.learn(key, hit[0], HOW_GUIDE)
                if key not in s.learned:
                    s.learned.append(key)
                s.message = f"Learned {PRETTY.get(key, key)} ({len(s.learned)} so far)"
                if len(s.learned) % 5 == 0:
                    self._banner(st, f"Pulse is learning your channels: {len(s.learned)} so far", 5)
            if np.codes:
                blind = 0
                self._coded += 1
            else:
                blind += 1
                if blind >= self.blind_rows and not s.learned:
                    await st.key(BACK)
                    return "blind", idents, moves
            self.e.broadcast()
            await st.key(BACK)
            await asyncio.sleep(self.settle_s)
            fg = (await st.foreground() or "").split("/")[0]
            if fg and fg != pkg and fg not in ("com.redzone.agent", "com.android.systemui"):
                return "left", idents, moves
            await press_many(st, step, 1)
            moves += 1
            await asyncio.sleep(self.settle_s / 2)
        return "rows", idents, moves

    async def _wait_playing(self, st, pkg: str) -> bool:
        deadline = time.monotonic() + self.play_wait_s
        while time.monotonic() < deadline:
            pb = await st.playback(pkg)
            if pb.get("state") == "playing":
                return True
            await asyncio.sleep(0.5)
        return False
