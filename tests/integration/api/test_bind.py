"""A real uvicorn server on a real socket: it listens on 127.0.0.1 only, answers, and stops."""
import json
import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from kit.sched_kit import rss_recipe

from lantern.api import DEFAULT_PORT, create_app, make_server
from lantern.store import Store


def run_server(db: Path):
    server = make_server(create_app(db), port=0)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started, "the server did not start"
    return server, thread


@pytest.fixture
def served(tmp_path: Path):
    db = tmp_path / "l.db"
    s = Store(db)
    s.sync_recipes([rss_recipe("a")])
    s.add_evidence("a", "https://blog.example.org/p", "A title", "t")
    s.close()
    server, thread = run_server(db)
    yield server
    server.should_exit = True
    thread.join(10)
    assert not thread.is_alive()


def test_the_listening_socket_is_loopback_only(served) -> None:
    socks = [s for srv in served.servers for s in srv.sockets]
    assert socks and {s.getsockname()[0] for s in socks} == {"127.0.0.1"}


def test_the_default_port_is_8500_and_not_the_hubs() -> None:
    assert DEFAULT_PORT == 8500


def test_a_real_request_gets_json_from_loopback(served) -> None:
    port = served.servers[0].sockets[0].getsockname()[1]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=10) as r:
        body = json.loads(r.read())
        assert r.status == 200 and body["recipes"] == ["a"] and r.headers.get("server") is None


def test_a_request_with_a_foreign_host_header_is_refused(served) -> None:
    port = served.servers[0].sockets[0].getsockname()[1]
    with socket.create_connection(("127.0.0.1", port), timeout=10) as c:
        c.sendall(b"GET /status HTTP/1.1\r\nHost: evil.example.net\r\nConnection: close\r\n\r\n")
        data = b""
        while chunk := c.recv(4096):
            data += chunk
    assert data.startswith(b"HTTP/1.1 400")


def test_a_second_server_on_a_taken_port_fails_instead_of_sharing_it(served, tmp_path: Path) -> None:
    port = served.servers[0].sockets[0].getsockname()[1]
    other = make_server(create_app(tmp_path / "x.db"), port=port)
    with pytest.raises(SystemExit):
        other.run()
