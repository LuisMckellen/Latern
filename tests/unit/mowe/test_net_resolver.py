"""The real resolver, with getaddrinfo replaced (no DNS in tests)."""
import socket

import pytest

from lantern.mowe import net


def _info(*addrs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in addrs]


def test_resolver_returns_distinct_addresses_in_order(monkeypatch):
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *a, **k: _info("1.1.1.1", "8.8.8.8", "1.1.1.1"))
    assert net.system_resolver("www.example.org") == ["1.1.1.1", "8.8.8.8"]


def test_resolver_lets_os_errors_through(monkeypatch):
    def boom(*a, **k):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(net.socket, "getaddrinfo", boom)
    with pytest.raises(OSError):
        net.system_resolver("nope.example.org")
