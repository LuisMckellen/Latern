"""Mutation slice for the real transport, without a network: the readers get a fake response whose raw bytes come in the chunks the test
picks, `_exchange` talks to an httpx MockTransport, the clock is a fake. Each test pins one rule the old suite left open: every chunk counts,
a body exactly at the cap is read on, the encoded-size cap and its boundary, a zlib body is not gzip, a second member never overshoots the cap,
the Host header and the TLS name, an empty Content-Encoding, headers after a skipped one, and the exact error texts."""
import gzip
import socket
import threading
import time
import types
import zlib
from typing import Any

import httpx
import pytest

from lantern.mowe import net
from lantern.mowe.transport import TransportError, TransportRequest

HOST = "www.example.org"


def req(port: int = 8080, max_bytes: int = 100, timeout: float = 5.0, scheme: str = "http", ip: str = "93.184.216.34") -> TransportRequest:
    return TransportRequest(scheme=scheme, host=HOST, ip=ip, port=port, target="/p?q=1",
                            headers={"User-Agent": "Lantern-test", "Accept-Encoding": "identity", "Accept": "*/*"}, timeout=timeout, max_bytes=max_bytes)


class _Raw:
    """A response whose raw body arrives in the given chunks."""
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks

    def iter_raw(self):
        yield from self.chunks


Raw: Any = _Raw  # stands in for the httpx response the readers take


def clock(monkeypatch: pytest.MonkeyPatch, now: float) -> None:
    monkeypatch.setattr(net, "time", types.SimpleNamespace(monotonic=lambda: now))


def gz(data: bytes) -> bytes:
    return gzip.compress(data, mtime=0)


# ---- _bounded and the resolver


def test_bounded_gives_up_with_its_text_and_leaves_only_a_daemon_thread() -> None:
    gate = threading.Event()
    before = set(threading.enumerate())
    try:
        with pytest.raises(TimeoutError, match="^took longer than the time limit$"):
            net._bounded(gate.wait, 0.05)
        left = [t for t in threading.enumerate() if t not in before]
        assert left and all(t.daemon for t in left), "a stuck fetch must never keep the process alive at exit"
    finally:
        gate.set()


def test_bounded_returns_the_value_and_raises_the_error_of_the_work() -> None:
    assert net._bounded(lambda: 7, 1.0) == 7
    with pytest.raises(KeyError):
        net._bounded(lambda: {}["x"], 1.0)


def test_the_resolver_asks_for_stream_addresses_of_that_host(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list = []

    def fake(host, port, *, type):  # noqa: A002 - the real keyword
        calls.append((host, port, type))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))]

    monkeypatch.setattr(net.socket, "getaddrinfo", fake)
    assert net.system_resolver(HOST) == ["1.1.1.1"]
    assert calls == [(HOST, None, socket.SOCK_STREAM)]


def test_a_resolver_that_hangs_is_an_os_error_with_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = threading.Event()
    monkeypatch.setattr(net, "RESOLVE_TIMEOUT", 0.05)
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *a, **kw: gate.wait())
    try:
        with pytest.raises(OSError, match="^the resolver did not answer in time$"):
            net.system_resolver(HOST)
    finally:
        gate.set()


def test_an_ipv6_address_is_bracketed_in_the_url() -> None:
    assert net._netloc(req(ip="2001:db8::1", port=443)) == "[2001:db8::1]:443"
    assert net._netloc(req(ip="93.184.216.34", port=80)) == "93.184.216.34:80"


# ---- the plain reader


def test_every_chunk_of_a_plain_body_is_kept() -> None:
    assert bytes(net._read_plain(Raw(b"ab", b"cd", b"e"), req(), time.monotonic())) == b"abcde"


def test_a_body_exactly_at_the_cap_is_read_on_so_a_longer_one_shows_as_over() -> None:
    """Stopping at exactly max_bytes would hand a cut body on as if it fit."""
    assert bytes(net._read_plain(Raw(b"abcd", b"e", b"f"), req(max_bytes=4), time.monotonic())) == b"abcde"
    assert bytes(net._read_plain(Raw(b"abcd"), req(max_bytes=4), time.monotonic())) == b"abcd"


def test_the_plain_reader_stops_only_past_the_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    clock(monkeypatch, 105.0)
    assert bytes(net._read_plain(Raw(b"ab", b"cd"), req(timeout=5.0), 100.0)) == b"abcd"  # exactly at the limit: still fine
    clock(monkeypatch, 105.5)
    with pytest.raises(TransportError, match="^timed out while reading the body$"):
        net._read_plain(Raw(b"ab", b"cd"), req(timeout=5.0), 100.0)


# ---- the gzip reader

GZ_HEADER = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff"
EMPTY_STORED_BLOCK = b"\x00\x00\x00\xff\xff"  # a non-final stored block with no data: costs 5 wire bytes, gives 0 bytes


def test_the_encoded_cap_is_2x_max_plus_1024_and_a_body_at_it_is_still_decoded() -> None:
    cap = 2 * 100 + 1024
    with pytest.raises(TransportError, match="^content-encoding gzip: the body could not be decoded$"):
        net._read_gzip(Raw(b"x" * cap), req(max_bytes=100), time.monotonic())
    with pytest.raises(TransportError, match="^encoded body too large$"):
        net._read_gzip(Raw(b"x" * (cap + 1)), req(max_bytes=100), time.monotonic())


def test_the_encoded_cap_counts_every_chunk() -> None:
    stream = GZ_HEADER + EMPTY_STORED_BLOCK * 400  # 2010 bytes that decode to nothing
    chunks = [stream[i:i + 100] for i in range(0, len(stream), 100)]
    with pytest.raises(TransportError, match="^encoded body too large$"):
        net._read_gzip(Raw(*chunks), req(max_bytes=100), time.monotonic())


def test_a_zlib_body_sent_as_gzip_is_not_decoded() -> None:
    with pytest.raises(TransportError, match="^content-encoding gzip: the body could not be decoded$"):
        net._read_gzip(Raw(zlib.compress(b"hello")), req(), time.monotonic())


def test_a_second_member_never_takes_the_body_past_the_cap() -> None:
    body = net._read_gzip(Raw(gz(b"abcde") + gz(b"x" * 1000)), req(max_bytes=10), time.monotonic())
    assert bytes(body) == b"abcde" + b"x" * 6


def test_a_cut_member_says_the_body_ends_early() -> None:
    with pytest.raises(TransportError, match="^content-encoding gzip: the body ends early$"):
        net._read_gzip(Raw(gz(b"hello world")[:-6]), req(), time.monotonic())


def test_the_gzip_reader_stops_only_past_the_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    clock(monkeypatch, 105.0)
    assert bytes(net._read_gzip(Raw(gz(b"hi")), req(timeout=5.0), 100.0)) == b"hi"
    clock(monkeypatch, 105.5)
    with pytest.raises(TransportError, match="^timed out while reading the body$"):
        net._read_gzip(Raw(gz(b"hi")), req(timeout=5.0), 100.0)


# ---- _exchange against a MockTransport


def exchange(request: TransportRequest, *, headers: list | None = None, content=b"hello") -> tuple[list[httpx.Request], Any]:
    seen: list[httpx.Request] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, headers=headers or [], stream=httpx.ByteStream(content))  # a stream, as a real fetch gets: content= would arrive already read

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        return seen, net._exchange(client, request, time.monotonic())


@pytest.mark.parametrize("port, host", [(80, HOST), (443, HOST), (8443, f"{HOST}:8443")])
def test_the_host_header_has_a_port_only_when_it_is_not_80_or_443(port: int, host: str) -> None:
    seen, _ = exchange(req(port=port, scheme="https" if port != 80 else "http"))
    assert seen[0].headers["host"] == host
    assert seen[0].url.host == "93.184.216.34" and seen[0].url.raw_path == b"/p?q=1"  # the pinned ip, never a second lookup


def test_the_tls_name_is_the_host_name_not_the_ip() -> None:
    seen, _ = exchange(req(port=443, scheme="https"))
    assert seen[0].extensions.get("sni_hostname") == HOST and seen[0].method == "GET"


def test_an_empty_content_encoding_is_a_plain_body() -> None:
    _, r = exchange(req(), headers=[("content-encoding", "  ")])
    assert r.body == b"hello"


def test_an_unknown_encoding_is_named_cut_to_40_characters() -> None:
    with pytest.raises(TransportError) as e:
        exchange(req(), headers=[("content-encoding", "b" * 60)])
    assert str(e.value) == f"unexpected content-encoding {'b' * 40!r}"


def test_headers_after_a_skipped_gzip_header_are_kept() -> None:
    _, r = exchange(req(), headers=[("content-encoding", "gzip"), ("x-after", "1"), ("content-type", "text/plain")], content=gz(b"hi"))
    assert r.body == b"hi" and r.headers.get("x-after") == "1" and r.headers.get("content-type") == "text/plain"
    assert "content-encoding" not in r.headers


# ---- the outer errors of http_transport


@pytest.mark.parametrize("err, text", [
    (TimeoutError("x"), "timed out"),
    (httpx.ConnectError("refused"), "ConnectError"),
    (OSError("x"), "OSError"),
    (ValueError("x"), "ValueError"),
], ids=["timeout", "connect", "os", "value"])
def test_http_transport_errors_have_short_fixed_texts(monkeypatch: pytest.MonkeyPatch, err: Exception, text: str) -> None:
    def boom(*a, **kw):
        raise err

    monkeypatch.setattr(net, "_bounded", boom)
    with pytest.raises(TransportError) as e:
        net.http_transport(req())
    assert str(e.value) == text
