"""Slice 5 attack kit: an HMAC oracle written from the contract (not from the code), seeded alerts, a TestClient POST helper,
stub servers on 127.0.0.1 port 0, a real uvicorn runner and spawn workers for the two-process races.

Stub threads wait with Event.wait (a teardown event), never time.sleep; callers use deadline loops."""
from __future__ import annotations

import hashlib
import hmac
import json
import socket
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from kit.sched_kit import rss_recipe

from lantern.store import Store, iso

KEY = bytes(range(32))
OTHER_KEY = bytes(range(100, 132))
NONCE_A = "0123456789abcdef" * 2
NONCE_B = "fedcba9876543210" * 2
BASE = datetime(2031, 1, 2, 10, 0, 0, tzinfo=UTC)
RECIPES = ("a", "b", "m")
SECRETS_HEX = (KEY.hex(), OTHER_KEY.hex(), NONCE_A, NONCE_B)


def alert_of(store: Store, alert_id: int) -> dict:
    row = store.get_alert(alert_id)
    assert row is not None, f"no alert {alert_id}"
    return dict(row)


def reaction_of(store: Store, alert_id: int) -> dict:
    row = store.get_reaction(alert_id)
    assert row is not None, f"no reaction for {alert_id}"
    return dict(row)


def oracle(key: bytes, alert_id: int, nonce: str) -> str:
    """The token per the contract formula, computed independently of lantern.tokens."""
    msg = b"lantern-reaction-v1\x00" + str(alert_id).encode() + b"\x00" + nonce.encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def seed(tmp_path: Path, name: str = "l.db") -> tuple[Path, Store, int]:
    """A store with recipes a, b, m and one evidence row; returns (db path, store, evidence id)."""
    db = tmp_path / name
    s = Store(db)
    s.sync_recipes([rss_recipe(r) for r in RECIPES])
    ev = s.add_evidence("a", "https://blog.example.org/p/1", "A real title", "An excerpt about it.")
    return db, s, ev


def open_alert(store: Store, ev: int, *, recipe: str = "a", nonce: str | None = NONCE_A, status: str = "pushed",
               created: datetime = BASE) -> int:
    return store.add_alert(recipe, ev, nonce=nonce, status=status, time=iso(created))


def good_body(alert_id: int, action: str = "useful", key: bytes = KEY, nonce: str = NONCE_A) -> dict:
    return {"alert_id": alert_id, "action": action, "token": oracle(key, alert_id, nonce)}


def post(client, body: Any, *, ctype: str | None = "application/json", headers: dict | None = None):
    """POST /reactions. `body` as bytes/str is sent raw; anything else is json.dumps'd."""
    h = dict(headers or {})
    if ctype is not None:
        h["content-type"] = ctype
    if isinstance(body, str):
        body = body.encode()
    elif not isinstance(body, bytes | bytearray):
        body = json.dumps(body).encode()
    return client.post("/reactions", content=body, headers=h)


def expect(resp, status: int) -> None:
    """One greppable failure line: status=<actual>."""
    assert resp.status_code == status, f"status={resp.status_code} wanted {status} body={resp.text[:120]!r}"


def no_secret(text: str | bytes) -> None:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    low = text.lower()
    for s in SECRETS_HEX:
        assert s not in low, "a secret leaked"


def wait_until(cond: Callable[[], bool], seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cond():
            return True
        threading.Event().wait(0.005)
    return cond()


# ---------------------------------------------------------------- stub HTTP hub
class StubHub:
    """A recording HTTP server on 127.0.0.1 port 0. `status` and `extra` set the answer."""

    def __init__(self, status: int = 200, extra: dict[str, str] | None = None) -> None:
        self.requests: list[dict] = []
        self.status = status
        self.extra = extra or {}
        hub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _any(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                hub.requests.append({"method": self.command, "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                                     "raw_headers": list(self.headers.items()), "body": body})
                self.send_response(hub.status)
                for k, v in hub.extra.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", "2")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b"{}")

            do_POST = do_GET = do_PUT = do_CONNECT = _any

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> StubHub:
        self.thread.start()
        return self

    def __exit__(self, *a: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


class RawServer:
    """A raw TCP server on 127.0.0.1 port 0; `handler(conn, stop)` runs per connection; counts connections."""

    def __init__(self, handler: Callable[[socket.socket, threading.Event], None]) -> None:
        self.handler = handler
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except (TimeoutError, OSError):
                continue
            self.connections += 1
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        try:
            self.handler(conn, self.stop)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def __enter__(self) -> RawServer:
        self.thread.start()
        return self

    def __exit__(self, *a: Any) -> None:
        self.stop.set()
        self.thread.join(5)
        self.sock.close()


def read_request_head(conn: socket.socket, stop: threading.Event) -> bytes:
    conn.settimeout(0.05)
    data = b""
    while b"\r\n\r\n" not in data and not stop.is_set():
        try:
            chunk = conn.recv(4096)
        except TimeoutError:
            continue
        if not chunk:
            break
        data += chunk
    return data


def free_port() -> int:
    """A 127.0.0.1 port nobody listens on (bound, then closed)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---------------------------------------------------------------- real uvicorn
def run_app(app):
    from lantern.api import make_server
    server = make_server(app, port=0)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    assert wait_until(lambda: server.started, 10), "the server did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, port


def stop_app(server, thread) -> None:
    server.should_exit = True
    thread.join(10)


def raw_http(port: int, data: bytes, *, read_seconds: float = 5.0, then: bytes | None = None) -> bytes:
    """Send raw bytes to 127.0.0.1:port and read until close or `read_seconds`; the connection is NOT half-closed."""
    with socket.create_connection(("127.0.0.1", port), timeout=read_seconds) as c:
        c.sendall(data)
        out = b""
        deadline = time.monotonic() + read_seconds
        c.settimeout(0.1)
        while time.monotonic() < deadline:
            try:
                chunk = c.recv(65536)
            except TimeoutError:
                if b"\r\n\r\n" in out and _complete(out):
                    break
                continue
            except OSError:
                break
            if not chunk:
                break
            out += chunk
            if _complete(out):
                break
        if then is not None:
            try:
                c.sendall(then)
            except OSError:
                pass
        return out


def _complete(data: bytes) -> bool:
    if b"\r\n\r\n" not in data:
        return False
    head, _, body = data.partition(b"\r\n\r\n")
    for line in head.split(b"\r\n")[1:]:
        k, _, v = line.partition(b":")
        if k.strip().lower() == b"content-length":
            return len(body) >= int(v.strip())
    return False


def status_of(raw: bytes) -> int:
    assert raw.startswith(b"HTTP/1.1 "), f"status=noanswer raw={raw[:60]!r}"
    return int(raw[9:12])


# ---------------------------------------------------------------- spawn workers (C3)
def key_worker(folder: str, barrier: Any, out: Any) -> None:
    try:
        from lantern.tokens import load_or_create_key
        barrier.wait()
        out.put(json.dumps({"key": load_or_create_key(Path(folder)).hex(), "error": None}))
    except BaseException as exc:  # noqa: BLE001
        out.put(json.dumps({"key": None, "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)


def react_worker(db: str, alert_id: int, token: str, now_text: str, barrier: Any, out: Any) -> None:
    try:
        from lantern.reactions import Rejected, react
        store = Store(Path(db))
        barrier.wait()
        try:
            got = react(store, KEY, alert_id, "useful", token, datetime.fromisoformat(now_text))
            out.put(json.dumps({"won": got, "reason": None, "error": None}))
        except Rejected as r:
            out.put(json.dumps({"won": None, "reason": r.reason, "error": None}))
    except BaseException as exc:  # noqa: BLE001
        out.put(json.dumps({"won": None, "reason": None, "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)


def nonce_worker(db: str, alert_id: int, barrier: Any, out: Any) -> None:
    try:
        store = Store(Path(db))
        barrier.wait()
        out.put(json.dumps({"nonce": store.ensure_nonce(alert_id), "error": None}))
    except BaseException as exc:  # noqa: BLE001
        out.put(json.dumps({"nonce": None, "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)


def run_spawned(target: Callable, argsets: list[tuple], timeout: float = 60) -> list[dict]:
    import multiprocessing as mp
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(len(argsets), timeout=timeout)
    out = ctx.Queue()
    procs = [ctx.Process(target=target, args=(*a, barrier, out)) for a in argsets]
    for p in procs:
        p.start()
    results = [json.loads(out.get(timeout=timeout)) for _ in procs]
    for p in procs:
        p.join(timeout=timeout)
        if p.is_alive():
            p.kill()
    return results
