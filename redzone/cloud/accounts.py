"""Accounts: who you are, whether your plan is active, and which TVs are linked to you.

Passwords: scrypt (stdlib), never stored in the clear. Session and device tokens: random, stored only as
SHA-256 hashes, so a copy of the database doesn't let anyone sign in.

TV sign-in uses the "device code" pattern (like signing in to YouTube on a TV): the TV asks for a short
code, shows it, and polls; you type the code on your phone while signed in; the TV then gets its own token.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SESSION_DAYS = 60
CODE_TTL_S = 15 * 60
CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"     # no vowels (no accidental words), no 0/O 1/I
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2 ** 14, 8, 1
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, want = stored.split("$")
        dk = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(dk.hex(), want)
    except (ValueError, TypeError):
        return False


class AccountError(ValueError):
    pass


@dataclass
class User:
    id: int
    email: str
    created: float
    trial_until: float
    paid_until: float
    plan: str
    stripe_customer: str

    @property
    def active_until(self) -> float:
        return max(self.trial_until or 0.0, self.paid_until or 0.0)

    def entitled(self, now: float | None = None) -> bool:
        return (now or time.time()) < self.active_until

    @property
    def status(self) -> str:
        return self.status_at(time.time())

    def status_at(self, now: float) -> str:
        if self.paid_until and now < self.paid_until:
            return "active"
        if now < (self.trial_until or 0):
            return "trial"
        return "inactive"


@dataclass
class Device:
    id: str
    user_id: int
    name: str
    created: float
    last_seen: float


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw TEXT NOT NULL, created REAL NOT NULL,
  trial_until REAL NOT NULL DEFAULT 0, paid_until REAL NOT NULL DEFAULT 0, plan TEXT NOT NULL DEFAULT '',
  stripe_customer TEXT NOT NULL DEFAULT '', stripe_sub TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created REAL NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
  created REAL NOT NULL, last_seen REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS device_codes (
  device_code_hash TEXT PRIMARY KEY, user_code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  created REAL NOT NULL, expires REAL NOT NULL, user_id INTEGER);
CREATE TABLE IF NOT EXISTS stripe_events (id TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS devices_user ON devices(user_id);
"""


class Accounts:
    def __init__(self, path: Path, trial_days: float = 7.0, clock=time.time):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.trial_days = trial_days
        self._clock = clock
        self._lock = threading.Lock()

    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    # --- users ---------------------------------------------------------------------

    def signup(self, email: str, password: str) -> User:
        email = (email or "").strip().lower()
        if not EMAIL.match(email):
            raise AccountError("That doesn't look like an email address")
        if len(password or "") < 8:
            raise AccountError("Use at least 8 characters for your password")
        if len(password) > 200:
            raise AccountError("That password is too long")
        now = self._clock()
        try:
            self._q("INSERT INTO users (email, pw, created, trial_until) VALUES (?,?,?,?)",
                    (email, hash_password(password), now, now + self.trial_days * 86400))
        except sqlite3.IntegrityError:
            raise AccountError("There's already an account with that email — sign in instead") from None
        return self.user_by_email(email)

    def login(self, email: str, password: str) -> User:
        row = self._q("SELECT pw FROM users WHERE email=?", ((email or "").strip().lower(),))
        if not row or not check_password(password or "", row[0][0]):
            if not row:
                check_password(password or "", hash_password("x"))   # same time either way
            raise AccountError("Wrong email or password")
        return self.user_by_email(email)

    def _user(self, where: str, arg) -> User | None:
        r = self._q(f"SELECT id, email, created, trial_until, paid_until, plan, stripe_customer FROM users "
                    f"WHERE {where}=?", (arg,))
        return User(*r[0]) if r else None

    def user(self, uid: int) -> User | None:
        return self._user("id", uid)

    def user_by_email(self, email: str) -> User | None:
        return self._user("email", (email or "").strip().lower())

    def user_by_customer(self, customer: str) -> User | None:
        return self._user("stripe_customer", customer) if customer else None

    def set_billing(self, uid: int, *, customer: str | None = None, sub: str | None = None,
                    paid_until: float | None = None, plan: str | None = None) -> None:
        for col, v in (("stripe_customer", customer), ("stripe_sub", sub), ("paid_until", paid_until),
                       ("plan", plan)):
            if v is not None:
                self._q(f"UPDATE users SET {col}=? WHERE id=?", (v, uid))

    def seen_event(self, event_id: str) -> bool:
        """Stripe can deliver an event twice: True if we already handled this one."""
        try:
            self._q("INSERT INTO stripe_events (id, at) VALUES (?,?)", (event_id, self._clock()))
            return False
        except sqlite3.IntegrityError:
            return True

    # --- browser sessions ----------------------------------------------------------

    def new_session(self, uid: int) -> str:
        tok = secrets.token_urlsafe(32)
        now = self._clock()
        self._q("INSERT INTO sessions VALUES (?,?,?,?)", (_h(tok), uid, now, now + SESSION_DAYS * 86400))
        return tok

    def session_user(self, tok: str | None) -> User | None:
        if not tok:
            return None
        r = self._q("SELECT user_id, expires FROM sessions WHERE token_hash=?", (_h(tok),))
        if not r or r[0][1] < self._clock():
            return None
        return self.user(r[0][0])

    def end_session(self, tok: str | None) -> None:
        if tok:
            self._q("DELETE FROM sessions WHERE token_hash=?", (_h(tok),))

    # --- TV sign-in (device code) --------------------------------------------------

    def start_device(self, name: str) -> tuple[str, str]:
        """(device_code for the TV to poll with, user_code to show on screen: 'BCDF-GHJK')."""
        now = self._clock()
        self._q("DELETE FROM device_codes WHERE expires < ?", (now,))
        dc = secrets.token_urlsafe(32)
        for _ in range(10):
            uc = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
            uc = f"{uc[:4]}-{uc[4:]}"
            try:
                self._q("INSERT INTO device_codes VALUES (?,?,?,?,?,NULL)",
                        (_h(dc), uc, (name or "Fire TV")[:60], now, now + CODE_TTL_S))
                return dc, uc
            except sqlite3.IntegrityError:
                continue
        raise AccountError("Couldn't make a sign-in code, try again")

    def link_code(self, user_code: str, uid: int) -> str:
        """You typed the TV's code on your phone. Returns the TV's name."""
        uc = re.sub(r"[^A-Z]", "", (user_code or "").upper())
        uc = f"{uc[:4]}-{uc[4:]}"
        r = self._q("SELECT name, expires, user_id FROM device_codes WHERE user_code=?", (uc,))
        if not r or r[0][1] < self._clock():
            raise AccountError("That code isn't valid any more — get a new one on the TV")
        if r[0][2] is not None and r[0][2] != uid:
            raise AccountError("That code was already used")
        self._q("UPDATE device_codes SET user_id=? WHERE user_code=?", (uid, uc))
        return r[0][0]

    def poll_device(self, device_code: str) -> tuple[str, str] | None:
        """The TV asks "linked yet?". Once linked: (device_id, device_token), exactly once."""
        r = self._q("SELECT name, expires, user_id FROM device_codes WHERE device_code_hash=?", (_h(device_code),))
        if not r:
            raise AccountError("unknown or expired code")
        name, expires, uid = r[0]
        if expires < self._clock():
            raise AccountError("expired: start again")
        if uid is None:
            return None
        self._q("DELETE FROM device_codes WHERE device_code_hash=?", (_h(device_code),))
        did = secrets.token_hex(8)
        tok = secrets.token_urlsafe(32)
        self._q("INSERT INTO devices VALUES (?,?,?,?,?,0)", (did, uid, name, _h(tok), self._clock()))
        return did, tok

    def device_by_token(self, tok: str | None) -> Device | None:
        if not tok:
            return None
        r = self._q("SELECT id, user_id, name, created, last_seen FROM devices WHERE token_hash=?", (_h(tok),))
        return Device(*r[0]) if r else None

    def touch_device(self, did: str) -> None:
        self._q("UPDATE devices SET last_seen=? WHERE id=?", (self._clock(), did))

    def devices(self, uid: int) -> list[Device]:
        return [Device(*x) for x in self._q("SELECT id, user_id, name, created, last_seen FROM devices "
                                            "WHERE user_id=? ORDER BY created", (uid,))]

    def remove_device(self, uid: int, did: str) -> bool:
        before = len(self.devices(uid))
        self._q("DELETE FROM devices WHERE id=? AND user_id=?", (did, uid))
        return len(self.devices(uid)) < before
