"""The test run's network guard: nothing reaches the internet, and every try is written down."""
import socket

import httpx
import pytest

from tests import netguard as conftest


def _tries(fn):
    before = len(conftest.NETWORK_ATTEMPTS)
    with pytest.raises(Exception):
        fn()
    new = conftest.NETWORK_ATTEMPTS[before:]
    del conftest.NETWORK_ATTEMPTS[before:]     # these were on purpose: they mustn't fail the run
    return new


def test_http_dns_and_sockets_are_blocked_and_recorded():
    assert _tries(lambda: httpx.get("https://watch.graph.api.espn.com/x"))[0][:2] == ("httpx", "watch.graph.api.espn.com")
    assert _tries(lambda: socket.getaddrinfo("uts-api.itunes.apple.com", 443))[0][0] == "dns"
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        assert _tries(lambda: s.connect(("192.168.1.20", 8080)))[0][:2] == ("socket", "192.168.1.20")
    finally:
        s.close()


def test_engines_in_tests_never_look_up_event_links():
    from redzone.engine import Engine
    assert Engine._links_loop is conftest._no_links
