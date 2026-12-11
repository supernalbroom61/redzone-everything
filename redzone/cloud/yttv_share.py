"""The shared table of YouTube TV channel codes, on the Pulse server.

Pulse installs report channel key + code pairs that tuned successfully for them (see redzone/sharing.py), and
fetch the merged table. Anonymous by design:

- An install is known only by a random id it made itself; the server keeps a salted hash of it, nothing else
  (no account, no email, no IP address). The hash only lets the server count distinct installs.
- One vote per install per channel: a newer report from the same install replaces its older one.
- A code is served once at least `min_installs` (default 2) different installs report it. When installs
  disagree, the code with the most installs wins; a tie goes to the code reported most recently.
- Votes older than `max_age_days` are ignored (codes can change).

Limitation: a single person could make many install ids. Rate limits (by request, in memory only) make that
slow, and a user's own pasted code always beats the shared one, but this is not proof against a determined
attacker. The worst case is a wrong channel, which the phone's "Wrong channel? Fix" corrects.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
from pathlib import Path

from redzone.channels import PRETTY, parse_yttv_link

INSTALL_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")
KEY_RE = re.compile(r"[a-z0-9]{1,24}")
MAX_PAIRS = 60


def shareable_keys() -> set[str]:
    """Channels the table accepts: Pulse's own list, never names someone typed (c-...) or Sunday Ticket."""
    return {k for k in PRETTY if KEY_RE.fullmatch(k) and k != "st"}


class SharedChannels:
    def __init__(self, path: Path, min_installs: int = 2, max_age_days: float = 180):
        self.path = path
        self.min_installs = max(2, int(min_installs))
        self.max_age_s = max_age_days * 86400
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS votes (install TEXT NOT NULL, key TEXT NOT NULL, "
                        "code TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (install, key))")
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        row = self.db.execute("SELECT v FROM meta WHERE k = 'salt'").fetchone()
        if row is None:
            self.salt = secrets.token_hex(16)
            self.db.execute("INSERT INTO meta (k, v) VALUES ('salt', ?)", (self.salt,))
        else:
            self.salt = row[0]
        self.db.commit()
        self._cache: tuple[float, dict] | None = None

    def _who(self, install: str) -> str:
        return hashlib.sha256((self.salt + install).encode()).hexdigest()[:32]

    def report(self, install: str, codes: dict, now: float | None = None) -> int:
        """Record one install's working codes. Returns how many pairs were taken; raises ValueError if bad."""
        if not isinstance(install, str) or not INSTALL_RE.fullmatch(install):
            raise ValueError("bad install id")
        if not isinstance(codes, dict) or not codes or len(codes) > MAX_PAIRS:
            raise ValueError("send 1 to 60 channel codes")
        ok_keys = shareable_keys()
        now = time.time() if now is None else now
        who = self._who(install)
        rows = []
        for k, c in codes.items():
            k, c = str(k), str(c)
            if k in ok_keys and parse_yttv_link(c) == c:
                rows.append((who, k, c, now))
        if rows:
            self.db.executemany("INSERT INTO votes (install, key, code, at) VALUES (?, ?, ?, ?) "
                                "ON CONFLICT (install, key) DO UPDATE SET code = excluded.code, at = excluded.at",
                                rows)
            self.db.commit()
            self._cache = None
        return len(rows)

    def table(self, now: float | None = None) -> dict:
        """The merged table: only trusted codes (min_installs or more installs agree)."""
        now = time.time() if now is None else now
        if self._cache and now - self._cache[0] < 60:
            return self._cache[1]
        cur = self.db.execute("SELECT key, code, COUNT(DISTINCT install), MAX(at) FROM votes WHERE at >= ? "
                              "GROUP BY key, code", (now - self.max_age_s,))
        best: dict[str, tuple[int, float, str]] = {}
        for key, code, n, last in cur.fetchall():
            if n < self.min_installs:
                continue
            if key not in best or (n, last) > best[key][:2]:
                best[key] = (n, last, code)
        out = {"channels": {k: {"code": c, "installs": n, "updated": round(last), "trusted": True}
                            for k, (n, last, c) in sorted(best.items())},
               "min_installs": self.min_installs, "generated": round(now)}
        self._cache = (now, out)
        return out
