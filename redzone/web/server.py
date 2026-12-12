"""Phone control page + JSON API. LAN only.

Guardrail: requests from anything other than a private/home-network address get a 403,
so even if a port were ever forwarded by mistake, the internet can't drive your TV.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import re
from typing import Awaitable, Callable

from redzone.channels import parse_yttv_link
from redzone.config import LIMITS, ConfigError
from redzone.engine import Engine
from redzone.models import Phase

STATIC = Path(__file__).with_name("static")
ROOT = Path(__file__).resolve().parent.parent.parent
IMG_CACHE = ROOT / "data" / "imgcache"
IMG_PATH = re.compile(r"[A-Za-z0-9_/.\-]{3,200}\.(png|jpg|jpeg|svg|webp)")
IMG_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "svg": "image/svg+xml", "webp": "image/webp"}


PING_S = 10.0   # the live stream says it's alive at least this often


def _private(host: str | None) -> bool:
    if not host:
        return False
    if host in ("localhost", "testclient"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip in ipaddress.ip_network("100.64.0.0/10")


STREAMERS = {"peacock": r"peacocktv\.com/", "paramount": r"paramountplus\.com/", "appletv": r"tv\.apple\.com/"}


def _flat_keys(d: dict, pre: str = "") -> list[str]:
    out = []
    for k, v in (d or {}).items():
        key = f"{pre}{k}"
        out += _flat_keys(v, key + ".") if isinstance(v, dict) else [key]
    return out


def _target_from_link(link: str) -> str | None:
    """A pasted YouTube TV, Prime Video, Peacock, Paramount+ or Apple TV link -> tuner target."""
    code = parse_yttv_link(link)
    if code:
        return f"youtubetv:ev:{code}"
    m = re.search(r"gti=(amzn1\.dv\.gti\.[0-9a-fA-F-]+)", link)
    if m:
        return f"prime:{m.group(1)}"
    for app, host in STREAMERS.items():
        m = re.search(r"https?://(?:www\.)?" + host + r"([^\s?#]+(?:\?[^\s#]*)?)", link.strip())
        if m and m.group(1).strip("/"):
            return f"{app}:{m.group(1).strip('/')}"
    return None


def _port(cfg) -> int:
    import os
    return int(os.environ.get("PORT") or (cfg.get("server.port", 8777) if cfg else 8777))


def _connect_page(cfg) -> str:
    import html

    import qrcode
    import qrcode.image.svg

    from redzone import netaddr
    port = _port(cfg)
    url = netaddr.phone_url(port, prefer_ip=True)
    qr = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=2).to_string().decode()
    qr = qr[qr.index("<svg"):]
    u = html.escape(url)
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Pulse: connect your phone</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="/static/pulse-icon.png">
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0708;color:#f6efe6;
font:17px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}}main{{max-width:720px;padding:32px;display:grid;
grid-template-columns:260px 1fr;gap:36px;align-items:center}}.qr{{background:#fff;border-radius:16px;padding:14px}}
.qr svg{{width:100%;height:auto;display:block}}h1{{margin:0 0 6px;font-size:30px}}h1 b{{color:#f4b625}}
.url{{font:700 22px/1.3 ui-monospace,Consolas,monospace;color:#ffcf5a;word-break:break-all}}ol{{padding-left:20px}}
small{{color:#b9ab9c}}img{{height:44px;margin-bottom:10px}}@media(max-width:640px){{main{{grid-template-columns:1fr}}}}</style>
</head><body><main><div class="qr">{qr}</div><div><img src="/static/pulse-logo.svg" alt="Pulse">
<h1>Pulse is running. <b>Connect your phone.</b></h1>
<ol><li>Put your phone on the same Wi-Fi as this PC and your TV.</li>
<li>Point the phone's camera at the code, or type this into Safari:<div class="url">{u}</div></li>
<li>On iPhone: tap Share, then <b>Add to Home Screen</b>. Pulse is now an app icon.</li>
<li>In Pulse, open <b>Setup</b> and follow the checklist to find your TV.</li></ol>
<small>Pulse runs in the background and starts with Windows; you can close this page. If the phone can't open it,
Windows may have blocked it: search Windows for "Allow an app through Windows Firewall" and tick Private
for Python.</small></div></main></body></html>"""


def build_app(engine: Engine | None = None, resolve: Callable[[Request], Awaitable[Engine]] | None = None,
              app: FastAPI | None = None) -> FastAPI:
    """The phone page + API.

    At home: build_app(engine): one engine, and only your home network may connect.
    In the cloud (redzone/cloud/server.py): build_app(resolve=..., app=...): `resolve` finds the signed-in
    subscriber's engine for each request (or refuses it), and the cloud app does its own auth."""
    lan = app is None
    app = app or FastAPI(title="Pulse", docs_url=None, redoc_url=None)

    async def current(request: Request) -> Engine:
        if resolve is not None:
            return await resolve(request)
        return engine

    if lan:
        @app.middleware("http")
        async def lan_only(request: Request, call_next):
            if not _private(request.client.host if request.client else None):
                return JSONResponse({"ok": False, "message": "home network only"}, status_code=403)
            resp = await call_next(request)
            if request.url.path.startswith("/api"):
                resp.headers["Cache-Control"] = "no-store"
            return resp

        @app.get("/")
        async def index():
            return FileResponse(STATIC / "index.html")

        @app.get("/api/hello")
        async def hello():
            """How the Pulse app on a stick finds this computer on the Wi-Fi (to show the phone address on the TV)."""
            return {"ok": True, "app": "pulse"}

        @app.get("/tv")
        @app.get("/tv.apk")
        async def tv_app():
            """The stick app, for the Downloader app on a Fire TV: type  <this computer>:8777/tv  there."""
            from redzone.tvsetup import apk_path
            apk = apk_path()
            if apk is None:
                return HTMLResponse("<h1>The TV app isn't on this computer yet.</h1><p>Ask whoever sent you Pulse "
                                    "for the newest Pulse-Setup.exe.</p>", status_code=404)
            return FileResponse(apk, media_type="application/vnd.android.package-archive", filename="Pulse-TV.apk")

        @app.get("/connect")
        async def connect():
            """Opened on the PC after installing: Pulse runs hidden, so this is where the phone address lives."""
            return HTMLResponse(_connect_page(engine.cfg if engine else None))

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/state")
    async def state(engine: Engine = Depends(current)):
        return JSONResponse(json.loads(json.dumps(engine.snapshot(), default=str)))

    @app.get("/api/clips")
    async def clips(game_id: str | None = None, since: float = 0.0, min_grade: str = "C", limit: int = 20,
                    engine: Engine = Depends(current)):
        """Recent highlight clips matched to plays, newest first, and game recaps (for the phone)."""
        grade = min_grade.upper() if min_grade.upper() in ("A", "B", "C") else "C"
        return engine.clips.view(game_id or None, since, grade, max(1, min(100, limit)))

    @app.get("/api/stream")
    async def stream(request: Request, engine: Engine = Depends(current)):
        q: asyncio.Queue = asyncio.Queue()
        engine.subscribers.add(q)
        q.put_nowait(("state", json.dumps(engine.snapshot(), default=str)))

        async def gen():
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev, data = await asyncio.wait_for(q.get(), timeout=PING_S)
                        yield f"event: {ev}\ndata: {data}\n\n"
                    except asyncio.TimeoutError:
                        # A real event (not a comment), so the phone can tell a quiet stream from a dead one
                        # (iPhone Safari keeps a stream "open" after the phone sleeps), and catch up if behind.
                        yield f"event: ping\ndata: {json.dumps({'rev': engine.rev, 'boot': engine.boot})}\n\n"
            finally:
                engine.subscribers.discard(q)
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/action")
    async def action(body: dict, engine: Engine = Depends(current)):
        """A tap on the phone. `id` makes it safe to resend; the answer carries the new state, so the phone
        shows what the TV does even if its live stream is still reconnecting."""
        res = engine.command(str(body.get("action", "")), body.get("game_id"), body.get("value"),
                             cmd_id=body.get("id"), by="phone")
        state = engine._last_payload if res.get("rev") == engine.rev and engine._last_payload else \
            json.dumps(engine.snapshot(), default=str)
        return Response(content=json.dumps(res, default=str)[:-1] + ', "state": ' + state + "}",
                        media_type="application/json")

    @app.get("/api/settings")
    async def get_settings(engine: Engine = Depends(current)):
        from redzone.tv import _env
        return {"config": engine.cfg.data, "limits": {k: list(v) for k, v in LIMITS.items()},
                "espn_login": bool(_env("ESPN_S2") and _env("ESPN_SWID"))}

    @app.post("/api/fantasy/espn-login")
    async def espn_login(body: dict, engine: Engine = Depends(current)):
        """A private ESPN league's sign-in (the espn_s2 and SWID cookies), saved in .env on this computer only."""
        from redzone import tvsetup
        s2, swid = str(body.get("s2", "")).strip(), str(body.get("swid", "")).strip()
        if body.get("clear"):
            tvsetup.set_env({"ESPN_S2": "", "ESPN_SWID": ""})
            return {"ok": True, "message": "ESPN sign-in removed"}
        if len(s2) < 20 or not swid:
            return {"ok": False, "message": "Paste both: espn_s2 is a long code, SWID looks like {ABC-123…}"}
        if not swid.startswith("{"):
            swid = "{" + swid.strip("{}") + "}"
        tvsetup.set_env({"ESPN_S2": s2, "ESPN_SWID": swid})
        engine.refresh_fantasy()
        return {"ok": True, "message": "Saved on your computer. Your ESPN team shows up within a minute."}

    @app.post("/api/settings")
    async def set_settings(body: dict, engine: Engine = Depends(current)):
        try:
            changes = body.get("changes") or {}
            engine.cfg.update(changes)
        except ConfigError as e:
            return {"ok": False, "message": str(e)}
        if any(str(k).startswith("fantasy.") for k in _flat_keys(changes)):
            engine.refresh_fantasy()   # a new FPL team id / Sleeper name loads now, not at the next poll
        engine.broadcast()
        return {"ok": True, "message": "Saved"}

    @app.post("/api/settings/rollback")
    async def rollback(engine: Engine = Depends(current)):
        ok = engine.cfg.rollback()
        return {"ok": ok, "message": "Undid the last change" if ok else "Nothing to undo"}

    @app.get("/api/fantasy/players")
    async def fantasy_players(q: str = "", engine: Engine = Depends(current)):
        """Search every NFL player (Sleeper's list) to follow, fantasy team or not."""
        from redzone.fantasy import sleeper
        pd = engine.player_dir or await engine.load_player_dir()
        if not pd:
            return {"ok": False, "message": "Couldn't load the player list (Sleeper unreachable)", "players": []}
        return {"ok": True, "players": sleeper.search(pd, q)}

    @app.get("/api/fpl/players")
    async def fpl_players(q: str = "", engine: Engine = Depends(current)):
        """Search every Premier League player (FPL's list) to follow, in your FPL squad or not."""
        from redzone.fantasy import fpl
        if await engine.load_fpl_dir() is None:
            return {"ok": False, "message": "Couldn't reach Fantasy Premier League", "players": []}
        return {"ok": True, "players": fpl.search(engine.fpl_dir, q)}

    @app.get("/api/follow")
    async def follow_list(engine: Engine = Depends(current)):
        """Every team and player you follow (the Follow tab)."""
        from redzone import follow
        return {"ok": True, "following": follow.following(engine)}

    @app.get("/api/follow/search")
    async def follow_search(q: str = "", league: str = "", engine: Engine = Depends(current)):
        """One search across every sport's teams and players (league: just one sport)."""
        from redzone import follow
        return {"ok": True, "results": await follow.search(engine, q, league=league)}

    @app.post("/api/follow")
    async def follow_set(body: dict, engine: Engine = Depends(current)):
        from redzone import follow
        try:
            msg = follow.set_follow(engine, body.get("item") or {}, bool(body.get("on", True)))
        except (ValueError, ConfigError) as e:
            return {"ok": False, "message": str(e)}
        engine.decide()
        engine.broadcast()
        return {"ok": True, "message": msg, "following": follow.following(engine)}

    @app.post("/api/follow/clear")
    async def follow_clear(body: dict, engine: Engine = Depends(current)):
        """Deselect all: unfollow every team and player in the given sports."""
        from redzone import follow
        try:
            msg = follow.clear(engine, [str(x) for x in body.get("leagues") or []])
        except (ValueError, ConfigError) as e:
            return {"ok": False, "message": str(e)}
        engine.decide()
        engine.broadcast()
        return {"ok": True, "message": msg, "following": follow.following(engine)}

    @app.get("/api/ncaaf/players")
    async def ncaaf_players(q: str = "", engine: Engine = Depends(current)):
        """College football players to follow: rosters of this week's teams you'd see and of your teams."""
        return {"ok": True, "players": await engine.ncaaf_players(q)}

    @app.get("/api/golf/players")
    async def golf_players(q: str = "", engine: Engine = Depends(current)):
        """Golfers in this week's PGA Tour fields, to follow."""
        return {"ok": True, "players": engine.golf_players(q)}

    @app.get("/api/channels")
    async def channels(engine: Engine = Depends(current)):
        return engine.channels_view()

    @app.post("/api/channels")
    async def set_channel(body: dict, engine: Engine = Depends(current)):
        try:
            code = engine.channels.set_code_from_link(str(body.get("channel")), str(body.get("link", "")))
        except ValueError as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True, "message": f"Saved ({code})"}

    @app.post("/api/channels/custom")
    async def add_custom_channel(body: dict, engine: Engine = Depends(current)):
        try:
            key = engine.channels.add_custom(str(body.get("name", "")), str(body.get("link", "")))
        except ValueError as e:
            return {"ok": False, "message": str(e)}
        engine.decide()
        engine.broadcast()
        return {"ok": True, "key": key, "message": "Channel saved"}

    @app.post("/api/channels/remove")
    async def remove_channel(body: dict, engine: Engine = Depends(current)):
        engine.channels.remove(str(body.get("channel", "")))
        return {"ok": True, "message": "Link removed"}

    @app.get("/api/channels/learn")
    async def learn_status(engine: Engine = Depends(current)):
        return {"ok": True, **engine.yttv.view()}

    @app.post("/api/channels/learn")
    async def learn_channels(body: dict, engine: Engine = Depends(current)):
        """Learn every YouTube TV channel code from the YouTube TV app on the stick (stop: true to stop)."""
        ok, msg = engine.yttv.stop() if body.get("stop") else engine.yttv.start("phone")
        engine.broadcast()
        return {**engine.yttv.view(), "ok": ok, "message": msg}

    @app.post("/api/channels/import")
    async def import_channels(body: dict, engine: Engine = Depends(current)):
        """Links grabbed from the YouTube TV guide on a computer. save=false: just match and show them."""
        items = body.get("items") if isinstance(body.get("items"), list) else []
        found, missed = engine.channels.match_links(items[:600])
        picked = body.get("keys")
        if body.get("save"):
            if isinstance(picked, list):
                found = {k: v for k, v in found.items() if k in picked}
            engine.channels.save_codes(found)
            engine.decide()
            engine.broadcast()
            return {"ok": True, "message": f"Saved {len(found)} channel{'s' if len(found) != 1 else ''}"}
        from redzone.channels import PRETTY
        return {"ok": True, "found": [{"key": k, "label": PRETTY.get(k, k), "code": v,
                                       "had": engine.channels.codes.get(k)} for k, v in found.items()],
                "missed": missed}

    # ---- TV setup from the phone (Samsung) -------------------------------------------------------
    @app.get("/api/tv")
    async def tv_status(engine: Engine = Depends(current)):
        from redzone.tvsetup import lan_ip
        from redzone.tvsetup import apk_path
        return {"ok": True, "tvs": engine.control.status(), "pc": lan_ip(),
                "dry_run": bool(engine.cfg.get("mode.dry_run", True)),
                "tv_app": apk_path() is not None, "port": _port(engine.cfg), "home": lan}

    @app.post("/api/tv/find")
    async def tv_find(engine: Engine = Depends(current)):
        from redzone.tvsetup import find_tvs
        tvs = await find_tvs()
        known = {s.host for s in engine.control.sticks}
        for t in tvs:
            t["paired"] = t["ip"] in known
        return {"ok": True, "found": tvs,
                "message": "" if tvs else "No Samsung TV answered. Is it on, and on the same Wi-Fi as the PC?"}

    @app.post("/api/tv/pair")
    async def tv_pair(body: dict, engine: Engine = Depends(current)):
        """Pair with the TV (it asks you to Allow "Pulse" on screen), find its apps, save it, and start using it."""
        import ipaddress as _ip
        from redzone.tuners.samsung import SamsungStick
        from redzone.tvsetup import save_samsung, tv_info
        ip = str(body.get("ip", "")).strip()
        try:
            if not _ip.ip_address(ip).is_private:
                raise ValueError
        except ValueError:
            return {"ok": False, "message": "That isn't a TV on your home network"}
        info = await tv_info(ip)
        if not info:
            return {"ok": False, "message": "The TV didn't answer. Turn it on and try again."}
        st = SamsungStick(ip, name=info["name"], model=info["model"])
        if not await st.pair(wait_s=45):
            return {"ok": False, "message": "The TV didn't allow Pulse. Choose Allow on the TV when it asks, then try again."}
        await st.identify()
        save_samsung(engine.control.devices_path, ip, info["name"], info["model"], st.packages)
        engine.control.load_devices()
        await engine.control.keepalive()
        apps = [k for k in ("youtubetv", "prime") if st.packages.get(k)]
        missing = [n for k, n in (("youtubetv", "YouTube TV"), ("prime", "Prime Video")) if k not in apps]
        engine.broadcast()
        return {"ok": True, "name": info["name"], "apps": apps,
                "message": f"Paired with {info['name']}" + (f". Install {' and '.join(missing)} on the TV." if missing else "")}

    @app.post("/api/tv/test")
    async def tv_test(body: dict, engine: Engine = Depends(current)):
        """Switch the TV exactly the way Auto does, once (the phone asks you whether it landed)."""
        import time as _t
        from redzone.tuners.tuners import TUNERS
        target = str(body.get("target", ""))
        tv = engine.control.main
        if tv is None:
            return {"ok": False, "message": "No TV connected. Pair it first."}
        app_, ref = engine.control._ref(target)
        if app_ not in TUNERS or not ref:
            return {"ok": False, "message": "That channel has no link yet"}
        t0 = _t.monotonic()
        trying = bool(body.get("resume")) and hasattr(tv, "resume")
        prev = getattr(tv, "resume", False)
        if trying:
            tv.resume = True       # the "Faster switching" test: try it just for this switch
        try:
            res = await TUNERS[app_].tune(tv, ref, target)
        finally:
            if trying:
                tv.resume = prev
        took = round(_t.monotonic() - t0)
        resumed = getattr(tv, "last_resumed", 0) >= _t.time() - took - 1 if res.ok else False
        if res.ok:
            engine.control.on_target, engine.control.on_app, engine.control.on_game = target, app_, None
        return {"ok": res.ok, "took": took, "resumed": bool(resumed),
                "message": (f"Back in {took}s (it was still open)" if resumed else f"Sent in {took}s") if res.ok
                else (res.error or "Didn't work")}

    @app.post("/api/tv/use")
    async def tv_use(body: dict, engine: Engine = Depends(current)):
        """The phone's cast button: drive this TV from now on, and put the game that's on onto it."""
        host = str(body.get("host", ""))
        ctl = engine.control
        if not ctl.use(host):
            return {"ok": False, "message": "Pulse doesn't know that TV. Add it first."}
        st = ctl.main
        name = (st.name or st.model or st.host) if st else host
        if st is None or st.host != host:
            msg = f"{name} isn't answering. Turn it on: Pulse will use it once it does."
        else:
            gid = engine.decider.current
            if gid and ctl.live_control:
                engine._act_manual(gid)
            msg = f"Now on {name}" if ctl.live_control or not gid else f"Now on {name} (practice mode: the TV isn't touched)"
        engine.broadcast()
        return {"ok": True, "message": msg, "tvs": ctl.status()}

    @app.post("/api/tv/resume")
    async def tv_resume(body: dict, engine: Engine = Depends(current)):
        """The phone's answer to the Faster switching test: keep apps open behind and resume them, or not."""
        from redzone import tvsetup
        tv = engine.control.main
        if tv is None or not hasattr(tv, "resume"):
            return {"ok": False, "message": "No Samsung TV connected"}
        on = bool(body.get("on"))
        tv.resume = on
        tvsetup.set_option(engine.control.devices_path, tv.host, "resume", on)
        return {"ok": True, "message": "Quick switching is on" if on else "Quick switching is off: every switch starts the app fresh"}

    # ---- TV setup from the phone (Fire TV / Google TV stick with the Pulse app) -------------------
    NO_STICK = ("Pulse couldn't find the stick. Open the Pulse app on the TV, and check the TV and this "
                "computer are on the same Wi-Fi. Then try again.")

    def _agent_main(engine: Engine, host: str = ""):
        sticks = [s for s in engine.control.sticks if s.kind == "agent"]
        if host:
            return next((s for s in sticks if s.host == host or s.host.split(":")[0] == host), None)
        m = engine.control.main
        return m if m is not None and m.kind == "agent" else (sticks[0] if sticks else None)

    @app.post("/api/tv/stick/find")
    async def stick_find(engine: Engine = Depends(current)):
        """Sticks on the home Wi-Fi with the Pulse app open (or running in the background)."""
        from redzone import tvsetup
        found = await tvsetup.find_sticks()
        known = {s.host.split(":")[0] for s in engine.control.sticks if s.kind == "agent"}
        for f in found:
            f["paired"] = f["ip"] in known
        return {"ok": True, "found": found, "message": "" if found else NO_STICK}

    @app.post("/api/tv/stick/pair")
    async def stick_pair(body: dict, engine: Engine = Depends(current)):
        """The code shown on the TV: find the stick it belongs to, save it, and start using it."""
        import ipaddress as _ip
        from redzone import tvsetup
        from redzone.tuners.agent import AgentStick
        code = tvsetup.clean_code(body.get("code", ""))
        problem = tvsetup.code_problem(code)
        if problem:
            return {"ok": False, "why": "code", "message": problem}
        ip = str(body.get("ip") or "").strip()
        if ip:
            try:
                if not _ip.ip_address(ip).is_private:
                    raise ValueError
            except ValueError:
                return {"ok": False, "why": "none", "message": "That isn't a stick on your home network"}
        wrong, st, tried = 0, None, set()

        async def attempt(hosts):
            nonlocal wrong, st
            for h in hosts:
                if h in tried:
                    continue
                tried.add(h)
                cand = AgentStick(h, token=code)
                if await cand.connect():
                    st = cand
                    return
                wrong += cand.state == "unauthorized"
        if ip:      # the TV's QR code says where the stick is; if it moved, look for it
            await attempt([ip])
        if st is None:
            await attempt([f["ip"] for f in await tvsetup.find_sticks()])
        if st is None and not tried:
            return {"ok": False, "why": "none", "message": NO_STICK}
        if st is None:
            if wrong:
                return {"ok": False, "why": "code",
                        "message": "That code doesn't match the one on the TV. Check it and type it again."}
            return {"ok": False, "why": "none",
                    "message": "The stick stopped answering. Open the Pulse app on the TV and try again."}
        tvsetup.save_agent(engine.control.devices_path, st)
        engine.control.load_devices()
        await engine.control.keepalive()
        tv = _agent_main(engine, st.host)
        if tv is not None:
            try:
                await tv.overlay("Pulse is connected", 6)
            except Exception:   # a banner is a nicety; pairing worked
                pass
        engine.yttv.first_pair(st.host)     # once ever: learn the YouTube TV channels by itself
        engine.broadcast()
        rep = tvsetup.stick_report(tv or st)
        return {"ok": True, **rep, "message": f"Connected to {rep['name']}"}

    @app.post("/api/tv/stick/check")
    async def stick_check(body: dict, engine: Engine = Depends(current)):
        """Read the stick's apps and permissions again (after you turned something on)."""
        from redzone import tvsetup
        st = _agent_main(engine, str(body.get("host", "")))
        if st is None:
            return {"ok": False, "message": "No stick set up yet. Pair it first."}
        if not await st.connect() and st.state != "connected":
            return {"ok": False, "message": "The stick isn't answering. Is the TV on?"}
        await st.identify()
        engine.broadcast()
        return {"ok": True, **tvsetup.stick_report(st)}

    @app.post("/api/tv/stick/grant")
    async def stick_grant(body: dict, engine: Engine = Depends(current)):
        """Turn on the stick app's permissions from this computer (for Fire TVs that have no screen for them)."""
        from redzone import tvsetup
        st = _agent_main(engine, str(body.get("host", "")))
        if st is None:
            return {"ok": False, "message": "No stick set up yet. Pair it first."}
        ok, msg = await tvsetup.grant_over_adb(st.host.split(":")[0])
        await st.identify()
        engine.broadcast()
        return {"ok": ok, "message": msg, **tvsetup.stick_report(st)}

    @app.post("/api/remote")
    async def remote(body: dict, engine: Engine = Depends(current)):
        ok, msg = await engine.remote_key(str(body.get("key", "")))
        return {"ok": ok, "message": msg}

    @app.post("/api/channels/sunday-ticket")
    async def set_st(body: dict, engine: Engine = Depends(current)):
        try:
            codes = engine.channels.set_st_codes(str(body.get("links", "")))
        except ValueError as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True, "message": f"Saved {len(codes)} Sunday Ticket channels"}

    @app.post("/api/override")
    async def override(body: dict, engine: Engine = Depends(current)):
        target = body.get("target")
        if isinstance(target, str) and ("://" in target or "gti=" in target):
            target = _target_from_link(target)
            if not target:
                return {"ok": False, "message": "Couldn't read that link — paste a YouTube TV, Prime, Peacock, Paramount+ or Apple TV link"}
        engine.channels.set_override(str(body.get("game_id")), target)
        engine.decide()
        engine.broadcast()
        return {"ok": True, "message": "Saved — I'll remember this"}

    @app.get("/api/bets")
    async def bets(engine: Engine = Depends(current)):
        return engine.bets_view()

    @app.post("/api/bets")
    async def add_bet(body: dict, engine: Engine = Depends(current)):
        if not body.get("game_id") or body.get("kind") not in ("spread", "moneyline", "total", "prop"):
            return {"ok": False, "message": "Pick a game and a bet type"}
        line = body.get("line")
        try:
            line = float(line) if line not in (None, "") else None
        except (TypeError, ValueError):
            return {"ok": False, "message": "The line should be a number like -3.5"}
        if body["kind"] in ("spread", "total") and line is None:
            return {"ok": False, "message": "Add the line (e.g. -3.5 or 46.5)"}
        engine.store.add_bet(str(body["game_id"]), body["kind"], str(body.get("team") or "").upper(),
                             line, str(body.get("side") or ""), str(body.get("note") or "")[:120])
        engine.decide()
        engine.broadcast()
        return {"ok": True, "message": "Bet added — I'll prioritize the sweat"}

    @app.post("/api/bets/scan")
    async def scan_slip(body: dict, engine: Engine = Depends(current)):
        """A bet slip's text (pasted from iPhone Live Text) or picture (base64, read on the PC if it can)."""
        from redzone import betslip
        text = str(body.get("text") or "")[:20000]
        if not text.strip() and body.get("image"):
            import base64
            try:
                raw = base64.b64decode(str(body["image"]).split(",", 1)[-1], validate=False)
            except Exception:
                return {"ok": False, "message": "That picture didn't come through"}
            if len(raw) > 12_000_000:
                return {"ok": False, "message": "That picture is too big"}
            text, why = await asyncio.to_thread(betslip.ocr_image, raw)
            if not text:
                return {"ok": False, "message": why, "need_text": True}
        if not text.strip():
            return {"ok": False, "message": "Paste the slip's text first"}
        games = [g for g in engine.merger.games.values() if g.phase != Phase.POST] or list(engine.merger.games.values())
        slip = betslip.parse_slip(text, games)
        if not slip["legs"]:
            return {"ok": False, "message": "Couldn't find a bet in that. Is the game on today?", "text": text[:2000]}
        missing = sum(1 for l in slip["legs"] if not l.get("game_id"))
        msg = f"Found {len(slip['legs'])} bet{'s' if len(slip['legs']) != 1 else ''}"
        if missing:
            msg += f" ({missing} without a game today)"
        return {"ok": True, "message": msg, "slip": slip, "text": text[:2000]}

    @app.post("/api/bets/slip")
    async def add_slip(body: dict, engine: Engine = Depends(current)):
        from redzone import betslip
        slip = body.get("slip") or {}
        legs = list(slip.get("legs") or [])
        pick = body.get("pick")
        chosen = [legs[i] for i in pick if isinstance(i, int) and 0 <= i < len(legs)] if isinstance(pick, list) else legs
        n = 0
        import uuid
        ok_legs = [l for l in chosen if l.get("game_id")]
        slip_id = uuid.uuid4().hex[:10] if (slip.get("parlay") and len(ok_legs) > 1) else None

        def num(v):
            try:
                return float(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None
        for leg in chosen:
            if not leg.get("game_id") or leg.get("kind") not in ("spread", "moneyline", "total", "prop"):
                continue
            line = leg.get("line")
            try:
                line = float(line) if line not in (None, "") else None
            except (TypeError, ValueError):
                line = None
            if leg["kind"] in ("spread", "total") and line is None:
                continue
            odds = num(leg.get("odds"))
            engine.store.add_bet(str(leg["game_id"]), leg["kind"], str(leg.get("team") or "").upper(), line,
                                 str(leg.get("side") or ""), betslip.leg_note(leg, slip), slip=slip_id,
                                 odds=int(odds) if odds is not None else None, stake=num(slip.get("stake")),
                                 to_win=num(slip.get("to_win")),
                                 slip_odds=int(num(slip.get("odds"))) if slip_id and num(slip.get("odds")) else None)
            n += 1
        if not n:
            return {"ok": False, "message": "Nothing to add: pick a game for each bet"}
        engine.decide()
        engine.broadcast()
        return {"ok": True, "message": f"Added {n} bet{'s' if n != 1 else ''} — I'll follow the sweat"}

    @app.post("/api/bets/{bet_id}/result")
    async def bet_result(bet_id: int, body: dict, engine: Engine = Depends(current)):
        """For props (and anything Pulse can't settle): you say Hit, Miss or Push."""
        r = str(body.get("result") or "")
        if r not in ("won", "lost", "push", ""):
            return {"ok": False, "message": "Hit, Miss or Push"}
        engine.store.set_bet_result(bet_id, r or None)
        engine.decide()
        engine.broadcast()
        return {"ok": True, "message": {"won": "Marked as a hit", "lost": "Marked as a miss", "push": "Marked as a push"}.get(r, "Cleared")}

    @app.delete("/api/slips/{slip_id}")
    async def del_slip(slip_id: str, engine: Engine = Depends(current)):
        engine.store.remove_slip(slip_id)
        engine.broadcast()
        return {"ok": True, "message": "Parlay removed"}

    @app.delete("/api/bets/{bet_id}")
    async def del_bet(bet_id: int, engine: Engine = Depends(current)):
        engine.store.remove_bet(bet_id)
        engine.broadcast()
        return {"ok": True, "message": "Removed"}

    @app.get("/api/lab")
    async def lab(engine: Engine = Depends(current)):
        out = {"backtests": [], "optimize": None, "feedback": engine.store.feedback_counts()}
        lab_dir = ROOT / "data" / "lab"
        for p in sorted(lab_dir.glob("backtest_*.json")) if lab_dir.exists() else []:
            try:
                out["backtests"].append(json.loads(p.read_text()))
            except ValueError:
                pass
        opt = lab_dir / "optimize.json"
        if opt.exists():
            try:
                d = json.loads(opt.read_text())
                out["optimize"] = {"current": d.get("current"), "best": d.get("best"), "slates": d.get("slates")}
            except ValueError:
                pass
        return out

    @app.get("/api/game/{game_id}")
    async def game(game_id: str, engine: Engine = Depends(current)):
        d = await engine.game_detail(game_id)
        if d is None:
            return JSONResponse({"ok": False, "message": "game not found"}, status_code=404)
        return JSONResponse(json.loads(json.dumps(d, default=str)))

    @app.get("/api/teams")
    async def teams(engine: Engine = Depends(current)):
        return await engine.teams()

    @app.get("/api/teams/{league}/{team_id}")
    async def team(league: str, team_id: str, engine: Engine = Depends(current)):
        if league not in ("nfl", "nba", "nhl", "mlb", "ncaam", "ncaaw", "ncaaf", "soccer") or not team_id.isdigit():
            return JSONResponse({"ok": False, "message": "unknown team"}, status_code=404)
        return JSONResponse(json.loads(json.dumps(await engine.team_detail(league, team_id), default=str)))

    @app.get("/img/combiner/i")
    async def img_resized(img: str, w: int = 0, h: int = 0, engine: Engine = Depends(current)):
        """ESPN's own resizer (e.g. 96px headshots instead of 200KB originals), cached like /img."""
        img = img.lstrip("/")
        if not IMG_PATH.fullmatch(img) or ".." in img or not (0 <= w <= 2000 and 0 <= h <= 2000):
            return JSONResponse({"ok": False}, status_code=404)
        q = f"img=/{img}" + (f"&w={w}" if w else "") + (f"&h={h}" if h else "")
        key = hashlib.sha1(("combiner?" + q).encode()).hexdigest()
        ext = img.rsplit(".", 1)[-1].lower()
        f = IMG_CACHE / f"{key}.{ext}"
        if not f.exists():
            got = await engine.fetcher.get_bytes(f"https://a.espncdn.com/combiner/i?{q}")
            if not got or not got[1].startswith("image/"):
                return JSONResponse({"ok": False}, status_code=404)
            IMG_CACHE.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(got[0])
            tmp.replace(f)
        return FileResponse(f, media_type=IMG_TYPES.get(ext, "image/png"),
                            headers={"Cache-Control": "public, max-age=604800, immutable"})

    @app.get("/img/{path:path}")
    async def img(path: str, engine: Engine = Depends(current)):
        """Logos, headshots and stadium photos from ESPN's CDN, cached on disk.
        Only a.espncdn.com, only image-looking paths: this can't be used to fetch anything else."""
        if not IMG_PATH.fullmatch(path) or ".." in path:
            return JSONResponse({"ok": False}, status_code=404)
        key = hashlib.sha1(path.encode()).hexdigest()
        ext = path.rsplit(".", 1)[-1].lower()
        f = IMG_CACHE / f"{key}.{ext}"
        if not f.exists():
            got = await engine.fetcher.get_bytes(f"https://a.espncdn.com/{path}")
            if not got or not got[1].startswith("image/"):
                return JSONResponse({"ok": False}, status_code=404)
            IMG_CACHE.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(got[0])
            tmp.replace(f)
        return FileResponse(f, media_type=IMG_TYPES.get(ext, "image/png"),
                            headers={"Cache-Control": "public, max-age=604800, immutable"})

    @app.get("/api/health")
    async def health(engine: Engine = Depends(current)):
        return engine.snapshot()["health"]

    return app
