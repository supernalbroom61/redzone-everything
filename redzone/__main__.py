"""Start RedZone Everything:  .venv/bin/python -m redzone   (Windows: .venv\\Scripts\\python -m redzone)

Prints the phone address and a QR code, then runs until stopped.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import sys

import uvicorn

from redzone import firstnight
from redzone.config import Config
from redzone.engine import Engine
from redzone.netaddr import phone_url
from redzone.web.server import build_app


def print_qr(url: str) -> None:
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        pass


def _quiet_mode() -> bool:
    """Started with pythonw (Windows, no window): there's no console, so everything goes to data/pulse.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return False
    from pathlib import Path
    log_path = Path(__file__).resolve().parent.parent / "data" / "pulse.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > 5_000_000:
        log_path.replace(log_path.with_suffix(".old.log"))
    f = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f
    return True


def _already_running(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


async def main() -> None:
    _quiet_mode()
    for f in (sys.stdout, sys.stderr):   # Windows consoles default to a code page without emoji
        try:
            f.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = Config()
    port = int(os.environ.get("PORT") or cfg.get("server.port", 8777))
    url = phone_url(port)
    if _already_running(port):
        print(f"\n  Pulse is already running (it starts with Windows). Open {url} on your phone.\n")
        return
    if firstnight.turn_on_once(cfg):
        print("  First night: on (careful switching, a log in data\\first_night_log.txt). Turn it off in Setup.")
    engine = Engine(cfg)
    print("\n  Pulse is running.")
    print(f"  On your phone (same Wi-Fi): {url}")
    print(f"  Mode: {'DRY RUN (TV not touched)' if cfg.get('mode.dry_run', True) else 'TV CONTROL ON'}\n")
    print_qr(url)
    server = uvicorn.Server(uvicorn.Config(build_app(engine), host="0.0.0.0", port=port, log_level="warning"))
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):   # Windows: Ctrl+C arrives as KeyboardInterrupt
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    tasks = [asyncio.create_task(server.serve()), asyncio.create_task(engine.run())]
    await stop.wait()
    server.should_exit = True
    for t in tasks[1:]:
        t.cancel()
    await engine.close()


if __name__ == "__main__":
    asyncio.run(main())
