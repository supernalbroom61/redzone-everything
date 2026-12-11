"""The cast link (YouTube lounge) that changes channel in an open YouTube TV, against a fake TV and YouTube."""
import asyncio

import httpx

from redzone.tuners.lounge import Lounge, screen_id_from_dial, session_ids

DIAL = ('<?xml version="1.0"?><service xmlns="urn:dial-multiscreen-org:schemas:dial"><name>YouTubeTV</name>'
        '<state>running</state><additionalData><screenId>scr-123</screenId></additionalData></service>')
BIND = '50\n[[0,["c","SID-9","",8]],[1,["S","GS-7"]]]\n'


def test_reads_the_screen_id_and_session():
    assert screen_id_from_dial(DIAL) == "scr-123" and screen_id_from_dial("<service/>") == ""
    assert session_ids(BIND) == ("SID-9", "GS-7")


def test_play_finds_the_screen_gets_a_token_binds_and_sends_the_channel():
    seen = []

    def handler(req: httpx.Request):
        url = str(req.url)
        seen.append((req.method, url.split("?")[0], req.content.decode()))
        if "8080/ws/apps/YouTubeTV" in url:
            return httpx.Response(200, text=DIAL)
        if "get_lounge_token_batch" in url:
            return httpx.Response(200, json={"screens": [{"screenId": "scr-123", "loungeToken": "TOK"}]})
        if "bc/bind" in url and "RID=1&" in url:
            return httpx.Response(200, text=BIND)
        if "bc/bind" in url:
            assert req.url.params["SID"] == "SID-9" and req.url.params["gsessionid"] == "GS-7"
            return httpx.Response(200, text="ok")
        return httpx.Response(404)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            lg = Lounge("10.0.0.5", client=c)
            assert await lg.play("ChAnNeLcOdE")
            assert "req0__sc=setPlaylist" in seen[-1][2] and "req0_videoId=ChAnNeLcOdE" in seen[-1][2]
            n = len(seen)
            assert await lg.play("OtHeRcOdE11")      # the link stays up: one command, nothing else
            assert len(seen) == n + 1
    asyncio.new_event_loop().run_until_complete(go())


def test_a_tv_with_no_screen_id_fails_quietly():
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404))) as c:
            lg = Lounge("10.0.0.5", client=c)
            assert not await lg.play("ChAnNeLcOdE") and "no screen id" in lg.last_error
    asyncio.new_event_loop().run_until_complete(go())
