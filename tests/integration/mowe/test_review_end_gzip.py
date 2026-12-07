"""End-phase break-it E3 and E4: an empty gzip body keeps its status (a redirect is followed), and a gzip body of two members is read whole."""
import gzip
import socket
import threading

import pytest

from lantern.mowe.net import http_transport
from lantern.mowe.transport import TransportRequest


def _serve(raw: bytes) -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)

    def run() -> None:
        while True:
            c, _ = s.accept()
            c.recv(4096)
            c.sendall(raw)
            c.close()
    threading.Thread(target=run, daemon=True).start()
    return s.getsockname()[1]


def _get(port: int):
    return http_transport(TransportRequest("http", "www.example.org", "127.0.0.1", port, "/", {"User-Agent": "L"}, 3.0, 1000))


@pytest.mark.parametrize("status,extra", [(b"301 Moved", b"Location: http://www.example.org/x\r\n"), (b"404 Not Found", b""), (b"204 No Content", b"")])
def test_empty_gzip_body_keeps_its_status(status, extra) -> None:
    port = _serve(b"HTTP/1.1 " + status + b"\r\n" + extra + b"Content-Encoding: gzip\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    r = _get(port)
    assert r.status == int(status[:3]) and r.body == b""


def test_second_gzip_member_is_not_dropped() -> None:
    body = gzip.compress(b"first part ") + gzip.compress(b"second part")
    raw = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body
    assert _get(_serve(raw)).body == b"first part second part"

