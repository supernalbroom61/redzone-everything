"""The Fire TV app connects OUT to the server (wss://…/ws/device), so it works on any home network:
no port forwarding, no "same Wi-Fi as your Mac". The server sends the same requests the LAN agent
answers (see android/.../Router.kt) down that socket and waits for the answers.

  server -> TV   {"id": 7, "method": "POST", "path": "/view", "query": {}, "body": "{...}"}
  TV -> server   {"id": 7, "status": 200, "body": "{...}"}
  TV -> server   {"type": "hello", "model": "AFTKM", ...}     (once, right after connecting)
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time

from redzone.tuners.adb import RunResult
from redzone.tuners.agent import AgentStick

log = logging.getLogger(__name__)


class DeviceConn:
    """One live TV connection. `send` is any coroutine taking a str (a WebSocket's send_text)."""

    def __init__(self, device_id: str, send):
        self.device_id = device_id
        self._send = send
        self._ids = itertools.count(1)
        self._waiting: dict[int, asyncio.Future] = {}
        self.hello: dict = {}
        self.open = True
        self.connected_at = time.time()

    async def request(self, method: str, path: str, query: dict | None = None, body: dict | None = None,
                      timeout: float = 8.0) -> tuple[int, str]:
        if not self.open:
            raise ConnectionError("TV disconnected")
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        try:
            await self._send(json.dumps({"id": rid, "method": method, "path": path,
                                         "query": {k: str(v) for k, v in (query or {}).items() if v is not None},
                                         "body": json.dumps(body) if body is not None else ""}))
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._waiting.pop(rid, None)

    def feed(self, text: str) -> None:
        """A message from the TV."""
        try:
            m = json.loads(text)
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        if m.get("type") == "hello":
            self.hello = m
            return
        fut = self._waiting.get(m.get("id"))
        if fut is not None and not fut.done():
            fut.set_result((int(m.get("status") or 0), str(m.get("body") or "")))

    def close(self) -> None:
        self.open = False
        for f in self._waiting.values():
            if not f.done():
                f.set_exception(ConnectionError("TV disconnected"))


class RelayStick(AgentStick):
    """An AgentStick whose requests travel down the TV's own connection instead of over the LAN."""

    def __init__(self, conn: DeviceConn, name: str = ""):
        super().__init__(f"relay-{conn.device_id}", token="", name=name)
        self.host = f"relay-{conn.device_id}"   # no port: not a network address
        self.conn = conn
        self.kind = "relay"

    async def _call(self, method: str, path: str, timeout: float = 8.0, **kw) -> dict | None:
        try:
            status, body = await self.conn.request(method, path, kw.get("params"), kw.get("json"), timeout)
        except (ConnectionError, asyncio.TimeoutError) as e:
            self.state = "offline"
            log.debug("relay %s %s failed: %s", self.host, path, e)
            return None
        if status == 401:
            self.state = "unauthorized"
            return None
        if status != 200:
            return {"ok": False, "out": f"HTTP {status}: {body[:120]}"}
        self.last_ok = time.time()
        try:
            return json.loads(body)
        except ValueError:
            return {"ok": False, "out": "not JSON"}

    async def connect(self) -> bool:
        if not self.conn.open:
            self.state = "offline"
            return False
        self._next_retry = 0.0   # a relay is up or it isn't; no backoff needed
        return await super().connect()

    async def run(self, *args: str, timeout: float = 8.0) -> RunResult:
        return RunResult(False, "the TV app doesn't run shell commands", 0.0)
