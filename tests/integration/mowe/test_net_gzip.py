"""The real transport decodes a gzip body (some sites gzip although the request says identity) under the same size cap as a plain body.
A local server on 127.0.0.1 sends the bodies; nothing here touches the internet."""
import dataclasses
import gzip
import http.server
import threading

import pytest
from kit.mowe_stubs import expect_refusal, make_world

from lantern.mowe import TransportRequest
from lantern.mowe.net import http_transport
from lantern.mowe.transport import TransportError

TEXT = b"<rss><channel><title>Fixture feed</title></channel></rss>" * 3
MEMBER = gzip.compress(TEXT)


BODIES: dict[str, tuple[bytes, str]] = {
    "/ok": (MEMBER, "gzip"),
    "/xgzip": (MEMBER, "x-gzip"),
    "/upper": (MEMBER, "GZIP"),
    "/bomb": (gzip.compress(b"\0" * 2_000_000, 9), "gzip"),  # about 2 KB on the wire, 2 MB decoded
    "/big-bomb": (gzip.compress(b"\0" * 50_000_000, 9), "gzip"),  # about 50 KB on the wire, 50 MB decoded
    "/truncated": (MEMBER[:-12], "gzip"),
    "/garbage": (b"this is not gzip at all", "gzip"),
    "/trailing": (MEMBER + b"junk after the member", "gzip"),
    "/br": (MEMBER, "br"),
    "/stacked": (MEMBER, "gzip, br"),
    "/twice": (MEMBER, "gzip, gzip"),
    "/empty-blocks": (MEMBER[:10] + b"\x00\x00\x00\xff\xff" * 5000 + MEMBER[10:], "gzip"),  # many empty stored blocks: 25 KB, nothing out
}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body, encoding = BODIES[self.path]
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Encoding", encoding)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def get(port: int, target: str, max_bytes: int = 2_000_000):
    headers = {"User-Agent": "Lantern-test", "Accept-Encoding": "identity", "Accept": "*/*"}
    return http_transport(TransportRequest(scheme="http", host="www.example.org", ip="127.0.0.1", port=port, target=target,
                                           headers=headers, timeout=5.0, max_bytes=max_bytes))


def test_a_gzip_body_is_decoded_and_its_headers_say_so(server):
    r = get(server, "/ok")
    assert r.status == 200 and r.body == TEXT
    assert "content-encoding" not in r.headers
    assert "content-length" not in r.headers or r.headers["content-length"] == str(len(TEXT))


@pytest.mark.parametrize("target", ["/xgzip", "/upper", "/trailing"])
def test_x_gzip_upper_case_and_bytes_after_the_member_are_read(server, target):
    assert get(server, target).body == TEXT


def test_a_gzip_bomb_stops_at_the_cap_and_never_reaches_memory(server):
    r = get(server, "/bomb", max_bytes=1000)
    assert len(r.body) == 1001  # cap + 1: the gateway turns this into `too_large`


def test_a_big_bomb_stops_at_the_default_cap(server):
    r = get(server, "/big-bomb")
    assert len(r.body) == 2_000_001


def test_a_decoded_body_exactly_at_the_cap_is_not_over_it(server):
    r = get(server, "/ok", max_bytes=len(TEXT))
    assert r.body == TEXT


@pytest.mark.parametrize("target", ["/truncated", "/garbage"])
def test_a_broken_gzip_stream_is_a_transport_error(server, target):
    with pytest.raises(TransportError, match="content-encoding"):
        get(server, target)


@pytest.mark.parametrize("target", ["/br", "/stacked", "/twice"])
def test_every_other_or_stacked_encoding_is_still_refused(server, target):
    with pytest.raises(TransportError, match="content-encoding"):
        get(server, target)


def test_an_endless_run_of_empty_blocks_is_cut_by_the_raw_cap(server):
    with pytest.raises(TransportError, match="too large"):
        get(server, "/empty-blocks", max_bytes=1000)


def via_local(port: int):
    """The gateway's transport seam: the real transport, but to the local server (the gateway has already judged the public address)."""
    def transport(req: TransportRequest):
        return http_transport(dataclasses.replace(req, ip="127.0.0.1", port=port, scheme="http"))
    return transport


def test_a_gzip_bomb_through_the_gateway_is_a_stored_no_data_row(server, tmp_path):
    w = make_world(tmp_path, max_bytes=1000, transport=via_local(server))
    expect_refusal(w, "http://www.example.org/bomb", ("www.example.org",), "too_large")


def test_a_gzip_feed_through_the_gateway_is_stored_decoded(server, tmp_path):
    w = make_world(tmp_path, transport=via_local(server))
    eid = w.mowe.fetch("rcp", "http://www.example.org/ok", ("www.example.org",))
    assert w.mowe.body("rcp", eid) == TEXT.decode()


def test_a_broken_gzip_through_the_gateway_is_a_stored_no_data_row(server, tmp_path):
    w = make_world(tmp_path, transport=via_local(server))
    e = expect_refusal(w, "http://www.example.org/truncated", ("www.example.org",), "network")
    assert "content-encoding" in e.detail
