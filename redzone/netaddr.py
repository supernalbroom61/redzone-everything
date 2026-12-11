"""This computer's address for the phone: on the home Wi-Fi, the phone opens http://<address>:<port>."""
from __future__ import annotations

import socket
import subprocess
import sys


def lan_ip() -> str | None:
    """This computer's address on the home network (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 9))
            ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


def phone_url(port: int, prefer_ip: bool = False) -> str:
    if prefer_ip or sys.platform == "win32":
        # iPhones often can't find a Windows PC by name: use its address.
        ip = lan_ip()
        if ip:
            return f"http://{ip}:{port}"
    try:
        name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                              timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        name = ""
    name = name or socket.gethostname().split(".")[0]
    return f"http://{name}.local:{port}"
