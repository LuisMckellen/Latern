"""The Eule client against fake servers on loopback ports the test starts itself: what it sends, what it refuses, and that 3 seconds is 3 seconds in total."""
import json
import socket
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from kit.digest_kit import FakeServer

from lantern.eule import EuleError, eule_client


def answer(conn: socket.socket, body: bytes, status: str = "200 OK") -> None:
    conn.sendall(f"HTTP/1.0 {status}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)


def json_server(doc: object, status: str = "200 OK") -> FakeServer:
    holder: list[FakeServer] = []

    def handler(conn: socket.socket, stop) -> None:
        holder[0].read_request(conn)
        answer(conn, json.dumps(doc).encode(), status)
    srv = FakeServer(handler)
    holder.append(srv)
    return srv


@pytest.fixture
def servers():
    made: list[FakeServer] = []
    yield made
    for s in made:
        s.close()


def test_a_good_answer_gives_title_and_cite_and_the_request_is_a_plain_read_only_get(servers: list[FakeServer]) -> None:
    srv = json_server({"rows": [{"title": "Notes on labels", "cite": "n:1", "facts": ["private"]}], "facts": ["x"]})
    servers.append(srv)
    got = eule_client(srv.port)("Weak supervision & labels", 2.0)
    assert got == [("Notes on labels", "n:1")]
    request = srv.requests[0].decode("ascii")
    line, *headers = request.split("\r\n")
    method, target, version = line.split(" ")
    assert method == "GET" and version == "HTTP/1.0" and urlsplit(target).path == "/api/memory/context"
    assert parse_qs(urlsplit(target).query) == {"q": ["Weak supervision & labels"], "limit": ["3"]}
    assert f"Host: 127.0.0.1:{srv.port}" in headers and not any(h.lower().startswith(("cookie", "authorization", "content-length")) for h in headers)


@pytest.mark.parametrize("status,reason", [("404 Not Found", "answered 404"), ("500 Internal Server Error", "answered 500"), ("403 Forbidden", "answered 403")])
def test_a_status_other_than_200_is_an_error_naming_it(servers: list[FakeServer], status: str, reason: str) -> None:
    srv = json_server({"rows": [{"title": "t"}]}, status)
    servers.append(srv)
    with pytest.raises(EuleError, match=reason):
        eule_client(srv.port)("q", 2.0)


def test_nothing_listening_is_not_running() -> None:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # a port that was free a moment ago and has no listener now
    with pytest.raises(EuleError, match="not running"):
        eule_client(port)("q", 2.0)


@pytest.mark.parametrize("raw,reason", [
    (b"", "not HTTP"),
    (b"garbage with no header end", "not HTTP"),
    (b"SMTP/1.0 200 OK\r\n\r\n{}", "not HTTP"),
    (b"HTTP/1.0 200 OK\r\n\r\nnot json at all", "not JSON"),
    (b"HTTP/1.0 200 OK\r\n\r\n[1,2,3]", "unexpected shape"),
])
def test_a_reply_that_is_not_an_eule_answer_is_an_error(servers: list[FakeServer], raw: bytes, reason: str) -> None:
    holder: list[FakeServer] = []

    def handler(conn: socket.socket, stop) -> None:
        holder[0].read_request(conn)
        conn.sendall(raw)
    srv = FakeServer(handler)
    holder.append(srv)
    servers.append(srv)
    with pytest.raises(EuleError, match=reason):
        eule_client(srv.port)("q", 2.0)


def test_an_answer_that_never_ends_is_cut_at_the_size_limit(servers: list[FakeServer]) -> None:
    def handler(conn: socket.socket, stop) -> None:
        conn.recv(4096)
        conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
        chunk = b" " * 65536
        while not stop.is_set():
            conn.sendall(chunk)  # raises when the client hangs up, which ends this handler
    srv = FakeServer(handler)
    servers.append(srv)
    started = time.monotonic()
    with pytest.raises(EuleError, match="too big"):
        eule_client(srv.port)("q", 5.0)
    assert time.monotonic() - started < 4.0


def test_a_server_that_takes_the_request_and_never_answers_ends_at_the_budget_not_later(servers: list[FakeServer]) -> None:
    def handler(conn: socket.socket, stop) -> None:
        conn.recv(4096)
        stop.wait(10)
    srv = FakeServer(handler)
    servers.append(srv)
    started = time.monotonic()
    with pytest.raises(EuleError, match="did not answer in time"):
        eule_client(srv.port)("q", 0.4)
    assert 0.3 <= time.monotonic() - started < 2.0


def test_a_server_that_drips_one_byte_at_a_time_cannot_stretch_the_total(servers: list[FakeServer]) -> None:
    def handler(conn: socket.socket, stop) -> None:
        conn.recv(4096)
        for b in b"HTTP/1.0 200 OK\r\n\r\n" + b'{"rows": []}' + b" " * 1000:
            if stop.is_set():
                return
            conn.sendall(bytes([b]))
            stop.wait(0.05)  # each byte arrives well inside any per-read timeout; the whole never does
    srv = FakeServer(handler)
    servers.append(srv)
    started = time.monotonic()
    with pytest.raises(EuleError, match="did not answer in time"):
        eule_client(srv.port)("q", 0.5)
    assert time.monotonic() - started < 1.5


def test_a_server_that_hangs_up_mid_answer_is_a_broken_connection_or_a_bad_answer(servers: list[FakeServer]) -> None:
    def handler(conn: socket.socket, stop) -> None:
        conn.recv(4096)
        conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 500\r\n\r\n{\"rows\": [")
    srv = FakeServer(handler)
    servers.append(srv)
    with pytest.raises(EuleError):
        eule_client(srv.port)("q", 2.0)


def test_no_time_left_is_refused_without_a_connection(servers: list[FakeServer]) -> None:
    srv = json_server({"rows": []})
    servers.append(srv)
    with pytest.raises(EuleError, match="in time"):
        eule_client(srv.port)("q", 0.0)
    assert srv.requests == []


def test_a_question_of_odd_characters_goes_out_percent_encoded_on_one_line(servers: list[FakeServer]) -> None:
    srv = json_server({"rows": []})
    servers.append(srv)
    eule_client(srv.port)("a b&c=d?e#fé\U0001f600 %41", 2.0)
    line = srv.requests[0].decode("ascii").split("\r\n")[0]
    assert line.count(" ") == 2 and "#" not in line and "&c=d" not in line
    assert parse_qs(urlsplit(line.split(" ")[1]).query)["q"] == ["a b&c=d?e#fé\U0001f600 %41"]
