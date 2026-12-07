"""S1/S2/R1 attacks on HubPusher on the wire, against stubs this test starts on 127.0.0.1 port 0: exact request, proxies ignored,
redirects never followed, every non-2xx and every broken answer is PushError, a total time limit (slow-loris, endless body), no token in errors."""
import json
import socket
import threading
import time
import traceback

import pytest
from kit.s5_kit import KEY, NONCE_A, RawServer, StubHub, free_port, oracle, read_request_head

from lantern.push import HubPusher, PushError

TOKEN = oracle(KEY, 7, NONCE_A)
PAYLOAD = {"agent": "lantern", "alert_id": 7, "title": "Ein Titel ü 🎵", "body": "Body text [ev:42]", "url": "https://blog.example.org/p/1",
           "actions": ["useful", "not", "snooze"], "token": TOKEN}


def test_the_request_is_a_json_post_to_the_agent_route_with_extra_headers() -> None:
    with StubHub() as hub:
        assert HubPusher(port=hub.port, timeout=3.0, headers={"X-Hub-Key": "k1"})(PAYLOAD) is None
    assert len(hub.requests) == 1
    r = hub.requests[0]
    assert r["method"] == "POST" and r["path"] == "/api/push/agent"
    assert r["headers"]["content-type"].split(";")[0].strip().lower() == "application/json"
    assert r["headers"]["x-hub-key"] == "k1"
    assert json.loads(r["body"].decode("utf-8")) == PAYLOAD
    assert r["headers"]["host"].startswith("127.0.0.1")


@pytest.mark.parametrize("status", [200, 201, 204, 299])
def test_2xx_returns_none(status: int) -> None:
    with StubHub(status=status) as hub:
        assert HubPusher(port=hub.port, timeout=3.0)(PAYLOAD) is None
    assert len(hub.requests) == 1


@pytest.mark.parametrize("status", [199, 300, 304, 400, 401, 404, 429, 500, 503])
def test_any_other_status_is_push_error(status: int) -> None:
    with StubHub(status=status) as hub:
        with pytest.raises(PushError) as e:
            HubPusher(port=hub.port, timeout=3.0)(PAYLOAD)
    assert TOKEN not in str(e.value) and len(hub.requests) == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_never_followed(status: int) -> None:
    with StubHub() as target:
        with StubHub(status=status, extra={"Location": f"http://127.0.0.1:{target.port}/steal"}) as hub:
            with pytest.raises(PushError) as e:
                HubPusher(port=hub.port, timeout=3.0)(PAYLOAD)
        assert len(hub.requests) == 1
    assert target.requests == [], "the redirect was followed"
    assert TOKEN not in str(e.value)


def test_environment_proxies_never_matter(monkeypatch) -> None:
    with StubHub() as proxy, StubHub() as hub:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{proxy.port}")
        monkeypatch.setenv("NO_PROXY", "")
        monkeypatch.setenv("no_proxy", "")
        assert HubPusher(port=hub.port, timeout=3.0)(PAYLOAD) is None
    assert proxy.requests == [], "the request went through an environment proxy"
    assert len(hub.requests) == 1


def test_a_refused_connection_is_push_error() -> None:
    port = free_port()
    t0 = time.monotonic()
    with pytest.raises(PushError) as e:
        HubPusher(port=port, timeout=2.0)(PAYLOAD)
    assert time.monotonic() - t0 < 2.5 and TOKEN not in str(e.value)


def test_a_socket_closed_without_an_answer_is_push_error() -> None:
    def handler(conn: socket.socket, stop: threading.Event) -> None:
        read_request_head(conn, stop)

    with RawServer(handler) as srv:
        with pytest.raises(PushError):
            HubPusher(port=srv.port, timeout=2.0)(PAYLOAD)
        assert srv.connections >= 1


@pytest.mark.parametrize("answer", [b"garbage\r\n\r\n", b"HTTP/1.1 abc OK\r\n\r\n", b"\x00\x01\x02\x03", b"HTTP/1.1 200", b"SSH-2.0-OpenSSH\r\n"])
def test_a_junk_answer_is_push_error(answer: bytes) -> None:
    def handler(conn: socket.socket, stop: threading.Event) -> None:
        read_request_head(conn, stop)
        conn.sendall(answer)

    with RawServer(handler) as srv:
        t0 = time.monotonic()
        with pytest.raises(PushError):
            HubPusher(port=srv.port, timeout=1.0)(PAYLOAD)
        assert time.monotonic() - t0 < 3.0


def test_a_silent_server_hits_the_timeout() -> None:
    def handler(conn: socket.socket, stop: threading.Event) -> None:
        read_request_head(conn, stop)
        stop.wait(30)

    with RawServer(handler) as srv:
        t0 = time.monotonic()
        with pytest.raises(PushError):
            HubPusher(port=srv.port, timeout=0.6)(PAYLOAD)
        took = time.monotonic() - t0
    assert took < 2.0, f"took {took:.2f}s for a 0.6s timeout"


def test_a_slow_loris_header_trickle_hits_the_total_timeout() -> None:
    """One byte every 0.2 s keeps any per-read timeout of 0.6 s alive forever: only a total limit ends it."""
    def handler(conn: socket.socket, stop: threading.Event) -> None:
        read_request_head(conn, stop)
        head = b"HTTP/1.1 200 OK\r\n" + b"X-Slow: " + b"a" * 400
        for ch in head:
            if stop.wait(0.2):
                return
            conn.sendall(bytes([ch]))

    with RawServer(handler) as srv:
        t0 = time.monotonic()
        with pytest.raises(PushError):
            HubPusher(port=srv.port, timeout=0.6)(PAYLOAD)
        took = time.monotonic() - t0
    assert took < 2.5, f"took {took:.2f}s for a 0.6s total timeout"


def test_an_endless_body_after_good_headers_is_not_read() -> None:
    """The pusher reads only the status line and headers: a 200 followed by an endless body returns quickly."""
    sent = {"n": 0}

    def handler(conn: socket.socket, stop: threading.Event) -> None:
        read_request_head(conn, stop)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000000000\r\n\r\n")
        while not stop.is_set():
            conn.sendall(b"x" * 1024)
            sent["n"] += 1
            if stop.wait(0.01):
                return

    with RawServer(handler) as srv:
        t0 = time.monotonic()
        try:
            out = HubPusher(port=srv.port, timeout=3.0)(PAYLOAD)
        except PushError:
            out = "pusherror"
        took = time.monotonic() - t0
    assert out is None, f"a 200 must return None, got {out!r}"
    assert took < 2.0, f"took {took:.2f}s: it read the body"


def test_errors_never_carry_the_token_or_payload() -> None:
    texts = []
    for status in (500, 302):
        with StubHub(status=status, extra={"Location": "http://127.0.0.1:1/x", "X-Echo": TOKEN}) as hub:
            try:
                HubPusher(port=hub.port, timeout=2.0)(PAYLOAD)
            except PushError as exc:
                texts.append(str(exc) + repr(exc) + "".join(traceback.format_exception(exc)))
            else:
                pytest.fail(f"status={status} gave no PushError")
    try:
        HubPusher(port=free_port(), timeout=1.0)(PAYLOAD)
    except PushError as exc:
        texts.append(str(exc) + repr(exc) + "".join(traceback.format_exception(exc)))
    joined = "\n".join(texts)
    assert len(texts) == 3
    for leak in (TOKEN, "Ein Titel", "Body text", "blog.example.org"):
        assert leak not in joined, leak
