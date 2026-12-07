"""POST /reactions on a real uvicorn socket (127.0.0.1, port 0): a good reply, a declared-too-big body refused without waiting for it,
a chunked stream over 1024 then a stall, a Content-Length lie, Origin, a two-thread replay race, the store write off the event loop,
and no secret in any log (uvicorn's access log included)."""
import json
import logging
import threading
import time
from pathlib import Path

import httpx
import pytest
from kit.s5_kit import KEY, NONCE_A, alert_of, good_body, no_secret, open_alert, oracle, raw_http, reaction_of, run_app, seed, status_of, stop_app, wait_until

from lantern.api import create_app

TOK1 = oracle(KEY, 1, NONCE_A)


@pytest.fixture
def live(tmp_path: Path):
    from datetime import UTC, datetime
    db, s, ev = seed(tmp_path)
    aid = open_alert(s, ev, created=datetime.now(UTC))  # the live app checks expiry on the real clock
    server, thread, port = run_app(create_app(db, key=KEY))
    yield s, aid, port
    stop_app(server, thread)
    s.close()


def head(port: int, extra: str, length: int | None, ctype: str = "application/json") -> bytes:
    lines = ["POST /reactions HTTP/1.1", f"Host: 127.0.0.1:{port}", f"Content-Type: {ctype}", "Connection: close"]
    if length is not None:
        lines.append(f"Content-Length: {length}")
    if extra:
        lines.append(extra)
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


def test_a_good_reply_on_the_live_socket(live) -> None:
    s, aid, port = live
    t0 = time.monotonic()
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as c:
        r = c.post("/reactions", json=good_body(aid))
    assert r.status_code == 200, f"status={r.status_code}"
    assert time.monotonic() - t0 < 2.0
    assert reaction_of(s, aid)["action"] == "useful"


def test_a_declared_5000_byte_body_is_413_without_sending_it(live) -> None:
    s, _, port = live
    t0 = time.monotonic()
    raw = raw_http(port, head(port, "", 5000), read_seconds=4.0)
    assert status_of(raw) == 413, f"status={status_of(raw)}"
    assert time.monotonic() - t0 < 3.0
    assert s.table_count("reactions") == 0


def test_a_chunked_stream_over_1024_then_a_stall_is_413(live) -> None:
    s, _, port = live
    req = (f"POST /reactions HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n"
           f"Connection: close\r\n\r\n").encode()
    chunk = b" " * 1025
    req += f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n"  # no terminating 0-chunk: the client stalls
    t0 = time.monotonic()
    raw = raw_http(port, req, read_seconds=4.0)
    assert status_of(raw) == 413, f"status={status_of(raw)}"
    assert time.monotonic() - t0 < 3.0
    assert s.table_count("reactions") == 0


@pytest.mark.parametrize("declared,sent", [(100, 2000), (2000, 100)])
def test_a_content_length_lie_never_writes_or_crashes(live, declared: int, sent: int) -> None:
    s, aid, port = live
    body = json.dumps(good_body(aid)).encode()
    body = (body + b" " * sent)[:sent] if sent > len(body) else body[:sent]
    raw = raw_http(port, head(port, "", declared) + body, read_seconds=3.0)
    if raw:  # the server may also just close a short body after its own timeout
        assert status_of(raw) in (400, 413), f"status={status_of(raw)}"
    assert s.table_count("reactions") == 0


def test_an_origin_header_is_403_on_the_live_socket(live) -> None:
    s, aid, port = live
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as c:
        r = c.post("/reactions", json=good_body(aid), headers={"Origin": "https://evil.example"})
    assert r.status_code == 403, f"status={r.status_code}"
    assert s.table_count("reactions") == 0 and alert_of(s, aid)["nonce"] == NONCE_A


@pytest.mark.parametrize("round_", range(5))
def test_two_clients_racing_the_same_token_one_wins(live, round_: int) -> None:
    s, _, port = live
    from datetime import UTC, datetime
    aid = open_alert(s, s.add_evidence("a", "https://blog.example.org/r", f"r{round_}", ""), nonce=NONCE_A, created=datetime.now(UTC))
    out: list[int] = []
    barrier = threading.Barrier(2)

    def go(action: str) -> None:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10) as c:
            barrier.wait()
            out.append(c.post("/reactions", json=good_body(aid, action)).status_code)

    ts = [threading.Thread(target=go, args=(a,)) for a in ("useful", "not")]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert sorted(out) == [200, 401], f"status={out}"
    assert s.get_reaction(aid) is not None and s.table_count("reactions") == 1


def test_the_store_write_runs_off_the_event_loop(live, tmp_path: Path) -> None:
    """While a reaction waits on a held sqlite write lock, a store-free request (Origin -> 403) on the same server still answers promptly.
    The lock is a RESERVED lock (BEGIN IMMEDIATE) on the test's own connection: it blocks writers, never readers."""
    import sqlite3
    s, aid, port = live
    got: dict = {}

    def poster() -> None:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=30) as c:
            got["post"] = c.post("/reactions", json=good_body(aid)).status_code

    holder = sqlite3.connect(str(tmp_path / "l.db"), isolation_level=None, timeout=5)  # the db seed() made for `live`
    try:
        holder.execute("BEGIN IMMEDIATE")
        t = threading.Thread(target=poster)
        t.start()
        wait_until(lambda: False, 0.3)  # give the POST time to reach the lock
        t0 = time.monotonic()
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as c:
            # a request the contract answers before any store access (403 Origin): only a free event loop answers it fast
            status = c.post("/reactions", json=good_body(aid), headers={"Origin": "https://evil.example"}).status_code
        took = time.monotonic() - t0
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    t.join(30)
    assert got.get("post") in (200, 503), f"status={got.get('post')}"
    assert status == 403 and took < 1.5, f"status={status} took {took:.2f}s: the event loop was blocked"


def test_no_secret_in_any_log_line_on_the_live_server(live, caplog) -> None:
    s, aid, port = live
    caplog.set_level(logging.DEBUG)
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as c:
        got = [
            c.post("/reactions", json={"alert_id": aid, "action": "useful", "token": "0" * 64}, headers={"X-Probe": "PROBE-H-31"}).status_code,
            c.post("/reactions", content=b"RAW-MARK not json", headers={"content-type": "application/json"}).status_code,
            c.post("/reactions", json=good_body(aid)).status_code,
            c.post("/reactions", json=good_body(aid)).status_code,
        ]
    assert got == [401, 400, 200, 401], f"status={got}"
    text = "\n".join(f"{r.name} {r.getMessage()}" for r in caplog.records)
    no_secret(text)
    for leak in (TOK1, "RAW-MARK", "PROBE-H-31"):
        assert leak not in text, leak
    assert s.get_reaction(aid) is not None
