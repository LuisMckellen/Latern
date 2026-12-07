"""S1/S2 attacks on HubPusher's constructor: only the literal loopback addresses, a sane port and timeout, no header that could steer the request."""
import pytest
from kit.ids import plain

from lantern.push import HubPusher

BAD_HOSTS = ["localhost", "LOCALHOST", "127.0.0.2", "127.1", "127.0.0.01", "0.0.0.0", "10.0.0.1", "192.168.1.1", "8.8.8.8", "127.0.0.1.evil.org",
             "evil.org", "[::1]", "::ffff:127.0.0.1", "0:0:0:0:0:0:0:1", "::", "", " 127.0.0.1", "127.0.0.1 ", "127.0.0.1\n", "127.0.0.1\x00",
             "127.0.0.1:8100", "127.0.0.1/x", "user@127.0.0.1", "127.0.0.1@evil.org", "http://127.0.0.1", "2130706433", "0x7f000001",
             "１２７.０.０.１", None, b"127.0.0.1", 2130706433]


@pytest.mark.parametrize("host", BAD_HOSTS, ids=[plain(h) for h in BAD_HOSTS])
def test_only_literal_loopback_hosts(host) -> None:
    HubPusher()  # anchor: the default must construct (the skeleton cannot)
    with pytest.raises((ValueError, TypeError)):  # contract gap: TypeError accepted for non-str hosts
        HubPusher(host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_the_two_literal_hosts_construct(host: str) -> None:
    HubPusher(host=host, port=18100)


BAD_PORTS = [0, -1, 65536, 10**9, True, False, 8100.0, "8100", None]


@pytest.mark.parametrize("port", BAD_PORTS, ids=[plain(p) for p in BAD_PORTS])
def test_port_must_be_an_int_in_range(port) -> None:
    HubPusher()
    with pytest.raises((ValueError, TypeError)):  # contract gap: TypeError accepted for non-int ports
        HubPusher(port=port)


@pytest.mark.parametrize("port", [1, 65535])
def test_port_edges_ok(port: int) -> None:
    HubPusher(port=port)


@pytest.mark.parametrize("timeout", [0, -1, 0.0, float("nan"), float("-inf")])
def test_timeout_must_be_positive(timeout) -> None:
    HubPusher()
    with pytest.raises((ValueError, TypeError)):
        HubPusher(timeout=timeout)


@pytest.mark.parametrize("name", ["Host", "host", "HOST", "Content-Length", "content-length", "Content-Type", "CONTENT-TYPE", " Host", "Host "])
def test_steering_headers_are_refused(name: str) -> None:
    HubPusher()
    with pytest.raises(ValueError):
        HubPusher(headers={name: "x"})


@pytest.mark.parametrize("headers", [{"X-Auth": "a\r\nHost: evil"}, {"X-Bad\r\nHost": "x"}, {"X-Auth": "a\nb"}, {"": "x"}])
def test_header_injection_is_refused(headers: dict) -> None:
    """Contract gap: the contract names only Host/Content-Length/Content-Type; CR/LF in a header name or value is refused too (safe reading)."""
    HubPusher()
    with pytest.raises(ValueError):
        HubPusher(headers=headers)


def test_an_auth_header_is_accepted() -> None:
    HubPusher(headers={"Authorization": "Bearer abc", "X-Hub-Key": "k"})
