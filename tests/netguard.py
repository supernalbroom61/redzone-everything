"""The test run's network guard (installed once for the whole run by tests/conftest.py).

Its own module, so there is exactly one list of attempts however conftest gets imported."""
import asyncio
import ipaddress
import socket

import httpx
import pytest


LOCAL = {"127.0.0.1", "localhost", "::1", "testserver", "0.0.0.0", ""}

# Every attempt to reach the internet or the home network during the run: (where, host, test that was running).
# The run fails at the end if there are any, so a leak can't hide in the log.
NETWORK_ATTEMPTS: list[tuple[str, str, str]] = []
_current_test = ["(between tests)"]


def _local(host) -> bool:
    host = (host or "").strip("[]") if isinstance(host, str) else host
    if not isinstance(host, str) or host in LOCAL:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _blocked(where: str, host: str) -> None:
    NETWORK_ATTEMPTS.append((where, host, _current_test[0]))


def _install_network_guard(mp: pytest.MonkeyPatch) -> None:
    """Tests never reach the internet or the home network: a request to anywhere but this computer fails the way
    an unreachable host does, and is written down. Installed once for the WHOLE run (not per test), so a background
    loop that outlives its test (an engine in a TestClient thread) is still caught. Both httpx and plain sockets
    are covered. Tests that talk to a pretend stick or app use httpx.MockTransport, which never gets here."""
    real_async, real_sync = httpx.AsyncHTTPTransport.handle_async_request, httpx.HTTPTransport.handle_request

    async def handle_async(self, req):
        if not _local(req.url.host):
            _blocked("httpx", req.url.host)
            raise httpx.ConnectError(f"tests don't use the network ({req.url.host})", request=req)
        return await real_async(self, req)

    def handle(self, req):
        if not _local(req.url.host):
            _blocked("httpx", req.url.host)
            raise httpx.ConnectError(f"tests don't use the network ({req.url.host})", request=req)
        return real_sync(self, req)

    real_getaddrinfo, real_connect, real_connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex
    real_sendto = socket.socket.sendto

    def getaddrinfo(host, *a, **kw):
        if not _local(host.decode() if isinstance(host, bytes) else host):
            _blocked("dns", str(host))
            raise socket.gaierror(socket.EAI_NONAME, f"tests don't use the network ({host})")
        return real_getaddrinfo(host, *a, **kw)

    def _check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) and not _local(address[0]):
            _blocked("socket", str(address[0]))
            raise ConnectionRefusedError(f"tests don't use the network ({address[0]})")

    # Connecting a UDP socket sends nothing (Pulse does it to learn this computer's Wi-Fi address); sending does.
    def connect(self, address):
        if self.type != socket.SOCK_DGRAM:
            _check(self, address)
        return real_connect(self, address)

    def connect_ex(self, address):
        if self.type != socket.SOCK_DGRAM:
            _check(self, address)
        return real_connect_ex(self, address)

    def sendto(self, data, *rest):
        _check(self, rest[-1])
        return real_sendto(self, data, *rest)

    mp.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    mp.setattr(httpx.HTTPTransport, "handle_request", handle)
    mp.setattr(socket, "getaddrinfo", getaddrinfo)
    mp.setattr(socket.socket, "connect", connect)
    mp.setattr(socket.socket, "connect_ex", connect_ex)
    mp.setattr(socket.socket, "sendto", sendto)


async def _no_links(self) -> None:
    """Engines in tests never look up Prime Video / ESPN+ event links in the background (that's the internet)."""
    await asyncio.Event().wait()
