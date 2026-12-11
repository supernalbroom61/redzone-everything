"""Channel codes that link themselves: the shared table of YouTube TV watch codes.

Every YouTube TV channel opens at tv.youtube.com/watch/<code>. Pulse ships a small built-in table of codes
(redzone/yttv_channels.json, copied from public projects and unverified). On top of that, Pulse installs can
share the codes that actually worked for them, through the Pulse server (redzone/cloud/yttv_share.py):

- fetch:  GET  <url>/api/yttv/table   at startup and then once a day; cached in data/yttv_shared.json.
- report: POST <url>/api/yttv/report  {"install": <random id>, "codes": {"espn": "<code>", ...}}

What is sent, and only that: a random install id made on this install (not your account, email, name or
TV; it only lets the server count how many different installs agree), and channel key + code pairs that
tuned successfully here (the video started playing). Only codes saved on this install are reported (ones you
pasted, or ones Pulse learned), never codes that came from the shared or built-in table, so a wrong code can't
vote for itself. Channels you added by name yourself are never sent. Turn it off with
channel_sharing.enabled: false (then nothing is fetched or sent, and the cached table isn't used).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from pathlib import Path

from redzone.channels import SHARED_NAME, ChannelMap, parse_yttv_link

log = logging.getLogger(__name__)
INSTALL_ID = "install_id"
CONTRIBUTE_EVERY_S = 600
KEY_RE = re.compile(r"[a-z0-9]{1,24}")


class ChannelSharing:
    def __init__(self, cfg, channels: ChannelMap):
        self.cfg = cfg
        self.channels = channels
        self.local = None            # in the cloud: the server's own table (no HTTP round trip)
        self.last_fetch = 0.0
        self.last_error = ""
        if not self.enabled:
            channels.shared = {}

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("channel_sharing.enabled", True))

    @property
    def url(self) -> str:
        return str(self.cfg.get("channel_sharing.url", "") or "").strip().rstrip("/")

    @property
    def active(self) -> bool:
        return self.enabled and (self.local is not None or bool(self.url))

    def install_id(self) -> str:
        """A random id for this install, made once. Not derived from anything about you."""
        p = self.channels.path.with_name(INSTALL_ID)
        try:
            v = p.read_text().strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{16,64}", v):
                return v
        except OSError:
            pass
        v = secrets.token_urlsafe(18)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v)
        return v

    # ------------------------------------------------------------------ fetch

    def apply_table(self, table: dict) -> int:
        """Keep the trusted codes of a served table, cache them next to channels.json, use them."""
        codes = {}
        for k, v in ((table or {}).get("channels") or {}).items():
            code = str((v or {}).get("code") or "") if isinstance(v, dict) else ""
            if KEY_RE.fullmatch(str(k)) and parse_yttv_link(code) == code and (v.get("trusted", True)):
                codes[str(k)] = code
        p = self.channels.path.with_name(SHARED_NAME)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"codes": codes, "fetched": time.time(),
                                   "min_installs": (table or {}).get("min_installs")}, indent=1))
        tmp.replace(p)
        self.channels.shared = codes
        self.last_fetch = time.time()
        return len(codes)

    async def refresh(self, client=None) -> int:
        if not self.enabled:
            self.channels.shared = {}
            return 0
        if self.local is not None:
            return self.apply_table(self.local.table())
        if not self.url or client is None:
            return 0
        r = await client.get(f"{self.url}/api/yttv/table", timeout=15)
        r.raise_for_status()
        return self.apply_table(r.json())

    # ------------------------------------------------------------------ report

    async def contribute(self, client=None) -> int:
        if not self.active:
            return 0
        pairs = self.channels.shareable()
        if not pairs:
            return 0
        if self.local is not None:
            self.local.report(self.install_id(), pairs)
        else:
            if client is None:
                return 0
            r = await client.post(f"{self.url}/api/yttv/report", json={"install": self.install_id(), "codes": pairs},
                                  timeout=15)
            r.raise_for_status()
        self.channels.mark_shared(pairs)
        return len(pairs)

    async def loop(self, client_of) -> None:
        """Fetch at startup and every channel_sharing.refresh_h hours; report new working codes every 10 min."""
        while True:
            if self.active:
                client = client_of()
                hours = float(self.cfg.get("channel_sharing.refresh_h", 24) or 24)
                try:
                    if time.time() - self.last_fetch > hours * 3600:
                        n = await self.refresh(client)
                        log.info("shared channel table: %d trusted codes", n)
                        self.last_fetch = time.time()   # also after an empty table: don't hammer the server
                    await self.contribute(client)
                    self.last_error = ""
                except Exception as e:   # the server being away never matters for watching
                    self.last_error = str(e)[:200]
                    self.last_fetch = time.time() - max(0.0, hours * 3600 - 1800)   # retry in ~30 min
                    log.info("channel sharing: %s", self.last_error)
            elif not self.enabled:
                self.channels.shared = {}
            await asyncio.sleep(CONTRIBUTE_EVERY_S)
