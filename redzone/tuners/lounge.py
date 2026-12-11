"""Change the channel inside an open YouTube TV / YouTube app, the way a phone casts to it.

A Samsung's YouTube TV ignores a new channel sent over DIAL while it's open, so before this the only way to
change channel was to close the app and start it again (15-20 s with "Who's watching?"). The YouTube apps on
the TV also listen to YouTube's "lounge" (the cast link the phone apps use): the TV's DIAL page gives its
screen id, YouTube gives a lounge token for that screen, and a "setPlaylist" command tells the open app what
to play. No restart, the app just changes what it's playing.

This talks to www.youtube.com from the PC (the TV fetches the command from YouTube, like a cast).
scripts/youtube_tv_cast_test.py checks it on your TV and saves the answer ("cast_ok" in data/devices.json).
"""
from __future__ import annotations

import logging
import re
import time
import uuid

import httpx

log = logging.getLogger(__name__)
API = "https://www.youtube.com/api/lounge"


def screen_id_from_dial(xml: str) -> str:
    """The <screenId> in a DIAL app page (any XML namespace), "" if there isn't one."""
    m = re.search(r"<(?:\w+:)?screenId>\s*([^<\s]+)\s*</(?:\w+:)?screenId>", xml or "")
    return m.group(1) if m else ""


def session_ids(text: str) -> tuple[str, str]:
    """(SID, gsessionid) from a lounge bind answer: events ["c", SID, ...] and ["S", gsessionid]."""
    sid = re.search(r'\["c","([^"]+)"', text or "")
    gs = re.search(r'\["S","([^"]+)"', text or "")
    return (sid.group(1) if sid else "", gs.group(1) if gs else "")


class Lounge:
    """One cast link to one app on one TV (by its DIAL name)."""

    def __init__(self, host: str, dial_name: str = "YouTubeTV", name: str = "Pulse", theme: str = "cl",
                 client: httpx.AsyncClient | None = None):
        self.host = host
        self.dial_name = dial_name
        self.name = name
        self.theme = theme
        self.client = client
        self.device_id = str(uuid.uuid4())
        self.screen_id = ""
        self.token = ""
        self.sid = ""
        self.gsession = ""
        self.ofs = 0
        self.rid = 1
        self.last_error = ""

    async def _req(self, method: str, url: str, **kw) -> httpx.Response:
        c = self.client or httpx.AsyncClient(timeout=6, trust_env=url.startswith("https"))
        try:
            return await c.request(method, url, **kw)
        finally:
            if self.client is None:
                await c.aclose()

    async def find_screen(self) -> bool:
        """Ask the TV (DIAL) for the app's screen id. The app has to be running for most TVs to give one."""
        try:
            r = await self._req("GET", f"http://{self.host}:8080/ws/apps/{self.dial_name}")
        except (httpx.HTTPError, OSError) as e:
            self.last_error = f"DIAL: {e}"
            return False
        sid = screen_id_from_dial(r.text) if r.status_code == 200 else ""
        if not sid:
            self.last_error = f"no screen id from the TV's {self.dial_name} (DIAL {r.status_code})"
            return False
        if sid != self.screen_id:
            self.screen_id, self.token, self.sid = sid, "", ""
        return True

    async def get_token(self) -> bool:
        try:
            r = await self._req("POST", f"{API}/pairing/get_lounge_token_batch", data={"screen_ids": self.screen_id})
            self.token = r.json()["screens"][0]["loungeToken"]
            return bool(self.token)
        except Exception as e:
            self.last_error = f"lounge token: {e}"
            self.token = ""
            return False

    async def bind(self) -> bool:
        body = {"app": "web", "mdx-version": "3", "name": self.name, "id": self.device_id, "device": "REMOTE_CONTROL",
                "capabilities": "que,dsdtr,atp", "magnaKey": "cloudPairedDevice", "ui": "false",
                "theme": self.theme, "loungeIdToken": self.token}
        try:
            r = await self._req("POST", f"{API}/bc/bind?RID=1&VER=8&CVER=1&auth_failure_option=send_error", data=body)
        except (httpx.HTTPError, OSError) as e:
            self.last_error = f"lounge bind: {e}"
            return False
        if r.status_code == 401:
            self.token = ""
        if r.status_code != 200:
            self.last_error = f"lounge bind answered {r.status_code}: {r.text[:120]}"
            return False
        self.sid, self.gsession = session_ids(r.text)
        self.ofs, self.rid = 0, 1
        if not self.sid:
            self.last_error = "lounge bind gave no session"
        return bool(self.sid)

    async def _command(self, sc: str, args: dict) -> int:
        self.ofs += 1
        self.rid += 1
        body = {"count": 1, "ofs": self.ofs, "req0__sc": sc, **{f"req0_{k}": v for k, v in args.items()}}
        params = {"name": self.name, "loungeIdToken": self.token, "SID": self.sid, "gsessionid": self.gsession,
                  "device": "REMOTE_CONTROL", "app": "youtube-desktop", "VER": "8", "v": "2", "RID": self.rid}
        try:
            r = await self._req("POST", f"{API}/bc/bind", params=params, data=body)
        except (httpx.HTTPError, OSError) as e:
            self.last_error = f"lounge command: {e}"
            return 0
        if r.status_code != 200:
            self.last_error = f"lounge command answered {r.status_code}: {r.text[:120]}"
        if r.status_code in (400, 401, 410):    # session gone or token expired: connect again
            self.sid = ""
            if r.status_code == 401:
                self.token = ""
        return r.status_code

    async def play(self, video_id: str) -> bool:
        """Tell the open app to play this video / channel. True if YouTube took the command."""
        t0 = time.monotonic()
        for _ in (1, 2):
            if not self.screen_id and not await self.find_screen():
                return False
            if not self.token and not await self.get_token():
                self.screen_id = ""      # maybe the TV gave a new screen id: look again next time
                continue
            if not self.sid and not await self.bind():
                continue
            status = await self._command("setPlaylist", {"videoId": video_id, "currentTime": 0,
                                                         "currentIndex": -1, "audioOnly": "false"})
            if status == 200:
                log.info("cast: %s on %s in %.1fs", video_id, self.dial_name, time.monotonic() - t0)
                return True
            self.last_error = self.last_error or f"lounge command answered {status}"
        return False

