"""The real transport against a server this test starts on 127.0.0.1 (a port the OS picks)."""
import http.server
import threading
import time

import pytest

from lantern.mowe import TransportRequest, TransportResponse
from lantern.mowe.net import http_transport
from lantern.mowe.transport import TransportError


class Handler(http.server.BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, format, *args):  # noqa: A002  (quiet)
        pass

    def do_GET(self):
        Handler.seen.append({"path": self.path, "host": self.headers.get("Host"), "cookie": self.headers.get("Cookie"),
                             "ua": self.headers.get("User-Agent"), "enc": self.headers.get("Accept-Encoding")})
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.send_header("Set-Cookie", "a=1")
            self.send_header("Set-Cookie", "b=2")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/big":
            body = b"x" * 5000
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/gzip":
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", "3")
            self.end_headers()
            self.wfile.write(b"abc")
        elif self.path == "/slow":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            for _ in range(40):
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.05)
        else:
            body = b"hello"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


@pytest.fixture
def server():
    Handler.seen = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def req(port: int, target: str = "/", timeout: float = 3.0, max_bytes: int = 2_000_000) -> TransportRequest:
    headers = {"User-Agent": "Lantern-test", "Accept-Encoding": "identity", "Accept": "*/*"}
    return TransportRequest(scheme="http", host="www.example.org", ip="127.0.0.1", port=port, target=target,
                            headers=headers, timeout=timeout, max_bytes=max_bytes)


def test_get_pins_the_ip_but_sends_the_host_name(server):
    r = http_transport(req(server, "/page?q=1"))
    assert isinstance(r, TransportResponse)
    assert (r.status, r.body) == (200, b"hello")
    assert r.headers["content-type"] == "text/plain"
    seen = Handler.seen[0]
    assert seen["path"] == "/page?q=1" and seen["host"] == f"www.example.org:{server}"
    assert seen["ua"] == "Lantern-test" and seen["enc"] == "identity" and seen["cookie"] is None


def test_redirect_is_returned_not_followed_and_headers_merge(server):
    r = http_transport(req(server, "/redirect"))
    assert r.status == 302 and r.headers["location"].endswith("/elsewhere")
    assert r.headers["set-cookie"] == "a=1, b=2"
    assert len(Handler.seen) == 1


def test_body_is_cut_one_byte_past_the_limit(server):
    r = http_transport(req(server, "/big", max_bytes=100))
    assert len(r.body) == 101


def test_content_encoding_is_refused(server):
    with pytest.raises(TransportError, match="content-encoding"):
        http_transport(req(server, "/gzip"))


def test_slow_body_hits_the_timeout(server):
    with pytest.raises(TransportError):
        http_transport(req(server, "/slow", timeout=0.4))


def test_connection_refused_is_a_transport_error():
    with pytest.raises(TransportError):
        http_transport(req(1, timeout=1.0))


def test_cookies_are_never_sent_back(server):
    http_transport(req(server, "/redirect"))
    http_transport(req(server, "/"))
    assert all(s["cookie"] is None for s in Handler.seen)


def test_b2_header_drip_cannot_hold_the_transport_past_its_timeout():
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    stop = threading.Event()

    def drip():
        c, _ = s.accept()
        c.recv(4096)
        try:
            c.sendall(b"HTTP/1.1 200 OK\r\n")
            for i in range(60):
                if stop.wait(0.3):
                    break
                c.sendall(b"X-%d: y\r\n" % i)
        except OSError:
            pass
        finally:
            c.close()

    threading.Thread(target=drip, daemon=True).start()
    t0 = time.monotonic()
    try:
        with pytest.raises(TransportError):
            http_transport(req(s.getsockname()[1], timeout=1.0))
        assert time.monotonic() - t0 < 3.0
    finally:
        stop.set()
        s.close()
