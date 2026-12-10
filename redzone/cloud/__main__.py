"""Run the cloud server:  python -m redzone.cloud

Environment: RZ_DATA_DIR (default data/cloud), RZ_BASE_URL (e.g. https://redzone.example.com),
RZ_TRIAL_DAYS (7), PORT (8080), plus the Stripe variables in billing.py. See deploy/cloud.md.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
from pathlib import Path

import uvicorn

from redzone.cloud.accounts import Accounts
from redzone.cloud.hub import Hub
from redzone.cloud.server import build_cloud_app


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    data = Path(os.environ.get("RZ_DATA_DIR", "data/cloud"))
    accounts = Accounts(data / "accounts.db", trial_days=float(os.environ.get("RZ_TRIAL_DAYS", "7")))
    hub = Hub(data, accounts)
    app = build_cloud_app(hub, os.environ.get("RZ_BASE_URL", "").rstrip("/"))
    port = int(os.environ.get("PORT", "8080"))
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning",
                                           proxy_headers=True, forwarded_allow_ips="*"))
    hub.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):   # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    task = asyncio.create_task(server.serve())
    logging.info("RedZone cloud listening on :%s (data in %s)", port, data)
    await stop.wait()
    server.should_exit = True
    await task
    await hub.stop()


if __name__ == "__main__":
    asyncio.run(main())
