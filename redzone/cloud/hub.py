"""One shared game feed + one Engine per subscriber.

The feed Engine polls every live game once (that's where a licensed data provider plugs in later) and
scores it neutrally, so tense games get polled faster. After every poll, each subscriber's Engine
observes the same games through its own eyes: its delays, its fantasy players, its timelines.
Each subscriber's Engine runs its own decide loop and drives only that subscriber's TV.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from redzone.cloud.accounts import Accounts
from redzone.cloud.relay import DeviceConn, RelayStick
from redzone.cloud.yttv_share import SharedChannels
from redzone.config import Config
from redzone.engine import Engine
from redzone.models import League, Phase
from redzone.store import Store

log = logging.getLogger(__name__)
IDLE_EVICT_S = 30 * 60       # unload a subscriber with no TV and no phone open for this long
ENTITLEMENT_TTL_S = 60       # re-check a subscriber's plan this often


class Tenant:
    def __init__(self, uid: int, engine: Engine):
        self.uid = uid
        self.engine = engine
        self.task: asyncio.Task | None = None
        self.conns: dict[str, DeviceConn] = {}
        self.last_used = time.time()


class Hub:
    def __init__(self, data_dir: Path, accounts: Accounts):
        self.data_dir = data_dir
        self.accounts = accounts
        fd = data_dir / "feed"
        fd.mkdir(parents=True, exist_ok=True)
        self.feed = Engine(Config(user_path=fd / "config.yaml", history_dir=fd / "history"),
                           Store(fd / "feed.db"), home=fd, mac=False)
        self.feed.extra_hot = self._watched_games
        self.feed.extra_college = self._followed_college
        self.shared_channels = SharedChannels(data_dir / "yttv_shared.db")
        self.tenants: dict[int, Tenant] = {}
        self._entitled: dict[int, tuple[float, bool]] = {}
        self._tasks: list[asyncio.Task] = []

    # --- subscribers ---------------------------------------------------------------

    def tenant(self, uid: int) -> Tenant:
        t = self.tenants.get(uid)
        if t is None:
            home = self.data_dir / "users" / str(uid)
            home.mkdir(parents=True, exist_ok=True)
            cfg = Config(user_path=home / "config.yaml", history_dir=home / "history")
            if not (home / "config.yaml").exists():
                # A new subscriber starts neutral (the defaults are the original owner's Washington teams).
                cfg.update({"teams": {lg.value: [] for lg in League}})
            eng = Engine(cfg, Store(home / "rz.db"), feed=self.feed, home=home, mac=False)
            eng.control.allowed = lambda uid=uid: self.entitled(uid)
            eng.sharing.local = self.shared_channels    # subscribers share codes straight into the table
            t = Tenant(uid, eng)
            self.tenants[uid] = t
            try:
                t.task = asyncio.get_running_loop().create_task(self._run_tenant(t))
            except RuntimeError:
                pass   # no loop (tests): the caller drives it
            log.info("subscriber %s loaded", uid)
        t.last_used = time.time()
        return t

    async def _run_tenant(self, t: Tenant) -> None:
        try:
            await t.engine.run()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("subscriber %s engine stopped", t.uid)

    def entitled(self, uid: int) -> bool:
        now = time.time()
        hit = self._entitled.get(uid)
        if hit and now - hit[0] < ENTITLEMENT_TTL_S:
            return hit[1]
        u = self.accounts.user(uid)
        ok = bool(u and u.entitled(now))
        self._entitled[uid] = (now, ok)
        return ok

    def forget_entitlement(self, uid: int) -> None:
        self._entitled.pop(uid, None)

    # --- TVs -----------------------------------------------------------------------

    async def attach(self, uid: int, conn: DeviceConn, name: str) -> RelayStick:
        t = self.tenant(uid)
        old = t.conns.get(conn.device_id)
        if old:
            old.close()
        t.conns[conn.device_id] = conn
        st = RelayStick(conn, name=name)
        t.engine.control.attach(st)
        await st.connect()
        t.engine.broadcast()
        return st

    def detach(self, uid: int, conn: DeviceConn) -> None:
        t = self.tenants.get(uid)
        if not t or t.conns.get(conn.device_id) is not conn:
            return
        t.conns.pop(conn.device_id, None)
        t.engine.control.detach(f"relay-{conn.device_id}")
        t.last_used = time.time()
        t.engine.broadcast()

    # --- the shared feed -----------------------------------------------------------

    def _watched_games(self) -> set[str]:
        out: set[str] = set()
        for t in self.tenants.values():
            d = t.engine.decider
            out |= {d.current, d.home_break_visit, d.user.focus_game} - {None}
        return out

    def _followed_college(self) -> set[str]:
        out: set[str] = set()
        for t in self.tenants.values():
            out |= set(t.engine.cfg.get("teams.ncaam") or ()) | set(t.engine.cfg.get("teams.ncaaw") or ())
            out |= set(t.engine.cfg.get("teams.ncaaf") or ()) | t.engine.college_player_teams()
        return out

    async def poll_once(self) -> None:
        await self.feed.poll()
        self.feed.decide()          # neutral scores: which games are tense (polled every few seconds)
        for t in list(self.tenants.values()):
            try:
                t.engine.observe()
            except Exception:
                log.exception("observe failed for subscriber %s", t.uid)

    async def _poll_loop(self) -> None:
        while True:
            t0 = time.time()
            try:
                await self.poll_once()
            except Exception:
                log.exception("feed poll failed")
            games = self.feed.merger.games.values()
            live = any(g.phase == Phase.LIVE for g in games)
            soon = any(g.phase == Phase.PRE and g.start_time and 0 < g.start_time - time.time() < 900 for g in games)
            c = self.feed.cfg
            interval = c.get("polling.hot_s", 3) if live else c.get("polling.live_s") if soon else c.get("polling.idle_s")
            await asyncio.sleep(max(1.0, interval - (time.time() - t0)))

    async def _evict_loop(self) -> None:
        while True:
            await asyncio.sleep(60)
            now = time.time()
            for uid, t in list(self.tenants.items()):
                busy = t.conns or t.engine.subscribers
                if busy:
                    t.last_used = now
                elif now - t.last_used > IDLE_EVICT_S:
                    if t.task:
                        t.task.cancel()
                    self.tenants.pop(uid, None)
                    log.info("subscriber %s unloaded (idle)", uid)

    def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._tasks = [loop.create_task(self._poll_loop()), loop.create_task(self._evict_loop())]

    async def stop(self) -> None:
        for t in self._tasks + [x.task for x in self.tenants.values() if x.task]:
            t.cancel()
        await self.feed.close()
