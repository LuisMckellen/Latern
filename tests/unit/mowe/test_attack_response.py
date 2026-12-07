"""Attacker tests: a hostile server's answer (size, type, login, status, encoding, headers), evidence shape, D4."""
from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from kit.mowe_stubs import (
    ALLOW,
    URL,
    assert_wire_safe,
    expect_ok,
    expect_refusal,
    make_world,
    ok,
    raw,
    redirect,
)
from lantern.mowe import FetchFailed, MoweError, Refused, TransportError

HOST = "www.example.org"


# ---------------------------------------------------------------- size (B1)
@pytest.mark.parametrize("size, good", [(999, True), (1000, True), (1001, False), (0, True), (50_000, False)])
def test_body_size_boundary(tmp_path, size, good):
    w = make_world(tmp_path, max_bytes=1000)
    w.transport.on(HOST, "/page", raw(200, b"a" * size, {"content-type": "text/plain"}))
    if good:
        eid = expect_ok(w, URL)
        assert w.mowe.body("rcp", eid) == "a" * size
    else:
        expect_refusal(w, URL, ALLOW, "too_large")
    assert_wire_safe(w)


def test_lying_content_length_does_not_bypass_size(tmp_path):
    w = make_world(tmp_path, max_bytes=1000)
    w.transport.on(HOST, "/page", raw(200, b"a" * 5000, {"content-type": "text/plain", "content-length": "10"}))
    expect_refusal(w, URL, ALLOW, "too_large")


# ---------------------------------------------------------------- content type
@pytest.mark.parametrize("ctype", [
    "text/html", "text/html; charset=utf-8", "TEXT/HTML", "text/plain", "application/json",
    "application/xml", "text/xml", "Text/Plain; Charset=UTF-8",
])
def test_control_text_content_types_accepted(tmp_path, ctype):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", ok("fine", ctype))
    expect_ok(w, URL)


@pytest.mark.parametrize("ctype", [
    "application/octet-stream", "image/png", "application/pdf", "application/javascript", "text/javascript",
    "video/mp4", "application/x-sh", "application/zip", "text/htmlx", "application/jsonx", "",
    "multipart/x-mixed-replace; boundary=x",
])
def test_non_text_content_type_refused(tmp_path, ctype):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", ok("binary?", ctype))
    expect_refusal(w, URL, ALLOW, "content_type")


def test_missing_content_type_refused(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(200, b"no type", {}))
    expect_refusal(w, URL, ALLOW, "content_type")


# ---------------------------------------------------------------- login / http / network
@pytest.mark.parametrize("status, headers", [
    (401, {}), (401, {"www-authenticate": 'Basic realm="x"'}), (403, {"www-authenticate": "Bearer"}),
    (401, {"www-authenticate": "Negotiate"}),
], ids=["401-bare", "401-basic", "403-challenge", "401-negotiate"])
def test_login_challenge_refused_and_never_answered(tmp_path, status, headers):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(status, b"login", {"content-type": "text/html", **headers}))
    expect_refusal(w, URL, ALLOW, "login")
    assert len(w.transport.pages) == 1  # no retry with credentials
    assert_wire_safe(w)


@pytest.mark.parametrize("status", [400, 403, 404, 410, 429, 500, 502, 503])
def test_http_error_is_fetch_failed_with_status(tmp_path, status):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(status, b"err", {"content-type": "text/html"}))
    e = expect_refusal(w, URL, ALLOW, "http", exc_type=FetchFailed)
    assert str(status) in e.detail
    assert len(w.transport.pages) == 1


@pytest.mark.parametrize("status", [0, 99, 600, 999, -1])
def test_nonsense_status_is_a_clean_failure(tmp_path, status):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(status, b"?", {"content-type": "text/plain"}))
    expect_refusal(w, URL, ALLOW, {"http", "network"}, exc_type=FetchFailed)


@pytest.mark.parametrize("err", [TransportError("timeout"), TransportError("connection refused"),
                                 TransportError("body over limit")])
def test_transport_error_is_network(tmp_path, err):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", err)
    expect_refusal(w, URL, ALLOW, "network", exc_type=FetchFailed)


# ---------------------------------------------------------------- deadline (whole fetch over 3x timeout)
def test_slow_redirect_chain_hits_deadline(tmp_path):
    w = make_world(tmp_path, timeout=10.0, cost=11.0)
    for i in range(5):
        w.transport.on(HOST, f"/h{i}", redirect(f"/h{i + 1}"))
    expect_refusal(w, "http://www.example.org/h0", ALLOW, "deadline")
    assert len(w.transport.pages) <= 3
    assert all(r.timeout <= 10.0 for r in w.transport.requests)


def test_control_fast_chain_within_deadline(tmp_path):
    w = make_world(tmp_path, timeout=10.0, cost=0.5)
    for i in range(3):
        w.transport.on(HOST, f"/h{i}", redirect(f"/h{i + 1}"))
    expect_ok(w, "http://www.example.org/h0")
    assert all(0 < r.timeout <= 10.0 for r in w.transport.requests)
    assert_wire_safe(w)


# ---------------------------------------------------------------- body text / encoding (I1, I3)
def test_empty_body_is_a_success_with_empty_text(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(200, b"", {"content-type": "text/plain"}))
    eid = expect_ok(w, URL)
    assert w.row(eid)["excerpt"] == ""
    assert w.mowe.body("rcp", eid) == ""


@pytest.mark.parametrize("body, ctype", [
    (b"\xff\xfe\xfa bad utf8", "text/plain"),
    (b"caf\xe9", "text/plain; charset=iso-8859-1"),
    (b"a\x00b", "text/plain"),
    ("🎵 مرحبا é́".encode(), "text/plain; charset=utf-8"),
], ids=["invalid-utf8", "latin1", "nul", "emoji-rtl-combining"])
def test_hostile_encodings_never_crash(tmp_path, body, ctype):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(200, body, {"content-type": ctype}))
    eid = expect_ok(w, URL)
    text = w.mowe.body("rcp", eid)
    assert isinstance(text, str)
    assert w.row(eid)["excerpt"] == text[:300]


@pytest.mark.parametrize("charset", ["rot13", "no-such-codec", "base64", "zlib", "hex", "x" * 10_000],
                         ids=["rot13", "unknown", "base64", "zlib", "hex", "huge"])
def test_hostile_charset_is_success_or_content_type_never_a_crash(tmp_path, charset):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(200, b"abc", {"content-type": f"text/plain; charset={charset}"}))
    before = w.store.table_count("evidence")
    try:
        eid = w.mowe.fetch("rcp", URL, ALLOW)
    except MoweError as e:
        assert e.code == "content_type"
    else:
        assert isinstance(w.mowe.body("rcp", eid), str)
    assert w.store.table_count("evidence") == before + 1


def test_unicode_body_round_trips_unchanged(tmp_path):
    w = make_world(tmp_path)
    s = "🎵 مرحبا é́ ok"
    w.transport.on(HOST, "/page", ok(s))
    eid = expect_ok(w, URL)
    assert w.mowe.body("rcp", eid) == s


@pytest.mark.parametrize("n", [299, 300, 301, 5000])
def test_excerpt_is_first_300_chars(tmp_path, n):
    w = make_world(tmp_path)
    s = "".join(chr(ord("a") + i % 26) for i in range(n))
    w.transport.on(HOST, "/page", ok(s))
    eid = expect_ok(w, URL)
    assert w.row(eid)["excerpt"] == s[:300]
    assert w.mowe.body("rcp", eid) == s
    assert w.mowe.body(None, eid) == s


def test_fetch_returns_int_never_the_page(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", ok("SECRET PAGE CONTENT"))
    eid = w.mowe.fetch("rcp", URL, ALLOW)
    assert type(eid) is int and not isinstance(eid, bool)
    assert w.row(eid)["value"] == "fetched"


def test_body_of_refusal_row_is_none(tmp_path):
    w = make_world(tmp_path)
    e = expect_refusal(w, "file:///etc/passwd", ALLOW, "scheme", exc_type=Refused)
    assert w.mowe.body("rcp", e.evidence_id) is None


# ---------------------------------------------------------------- hostile headers
def test_huge_header_values_do_not_crash(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(200, b"ok text", {"content-type": "text/plain", "x-junk": "A" * 1_000_000,
                                                        "set-cookie": "s=" + "B" * 100_000}))
    eid = expect_ok(w, URL)
    assert w.mowe.body("rcp", eid) == "ok text"


def test_set_cookie_is_never_replayed(tmp_path):
    w = make_world(tmp_path)
    cookie = {"content-type": "text/plain", "set-cookie": "session=stolen; Path=/"}
    w.transport.on(HOST, "/robots.txt", raw(404, b"", cookie))
    w.transport.on(HOST, "/a", redirect("/b"))
    w.transport.on(HOST, "/b", raw(200, b"b", cookie))
    expect_ok(w, "http://www.example.org/a")
    w.clock.advance(5)
    expect_ok(w, "http://www.example.org/c")
    for r in w.transport.requests:
        assert "stolen" not in repr(r.headers)
        assert not {k.lower() for k in r.headers} & {"cookie", "authorization", "proxy-authorization"}
    assert_wire_safe(w)


def test_request_headers_are_fixed_user_agent_and_accept(tmp_path):
    w = make_world(tmp_path, user_agent="LanternTest/9")
    expect_ok(w, URL)
    for r in w.transport.requests:
        lower = {k.lower(): v for k, v in r.headers.items()}
        assert lower.get("user-agent") == "LanternTest/9"
        assert "accept" in lower
        assert r.timeout <= 10.0
    assert_wire_safe(w)


def test_transport_gets_one_validated_ip_string(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, URL)
    for r in w.transport.requests:
        assert isinstance(r.ip, str) and "," not in r.ip and " " not in r.ip
    assert_wire_safe(w)


# ---------------------------------------------------------------- evidence shape
def test_success_row_shape_and_wall_time(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", ok("hello world"))
    eid = expect_ok(w, URL, recipe="anthropic-news")
    row = w.row(eid)
    assert row["recipe"] == "anthropic-news"
    assert row["url"] == URL
    assert row["value"] == "fetched"
    assert row["excerpt"] == "hello world"
    assert row["screened"] == "unscreened"
    assert "2031-01-02" in str(row["time"])


def test_refusal_row_shape(tmp_path):
    w = make_world(tmp_path)
    e = expect_refusal(w, "http://www.example.org:8080/", ALLOW, "port", exc_type=Refused, recipe="r2")
    row = w.row(e.evidence_id)
    assert row["excerpt"].startswith("port: ")
    assert row["recipe"] == "r2"
    assert "2031-01-02" in str(row["time"])


def test_exactly_one_row_per_verdict_over_mixed_calls(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/bad", raw(500, b"", {"content-type": "text/plain"}))
    w.transport.on(HOST, "/r", redirect("https://b.example.org/x"))
    calls: list[tuple[str, list[str]]] = [
        ("http://www.example.org/ok", ["www.example.org"]),
        ("http://www.example.org/bad", ["www.example.org"]),
        ("file:///x", ["www.example.org"]),
        ("http://www.example.org/r", ["www.example.org", "b.example.org"]),
        ("http://www.example.org/ok", ["www.example.org"]),  # cache hit: no row
    ]
    start = w.store.table_count("evidence")
    for url, allow in calls:
        try:
            w.mowe.fetch("rcp", url, allow)
        except MoweError:
            pass
        w.clock.advance(3)
    assert w.store.table_count("evidence") == start + 4
    assert_wire_safe(w)


# ---------------------------------------------------------------- D4: INSERT only, rows never rewritten
def test_d4_rows_are_append_only_and_never_replaced(tmp_path, monkeypatch):
    traced: list[str] = []
    real_connect = sqlite3.connect

    def tracing_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(traced.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", tracing_connect)
    w = make_world(tmp_path, cache_ttl=10.0)
    snaps: dict[int, Any] = {}
    seq: list[int] = []
    for i in range(4):
        for url in (URL, "http://www.example.org/other", "file:///x"):
            try:
                eid = w.mowe.fetch("rcp", url, ALLOW)
            except MoweError as e:
                eid = e.evidence_id
            assert eid is not None
            if eid not in snaps:
                seq.append(eid)
                snaps[eid] = repr(w.store.get_evidence(eid))
            w.clock.advance(4 if i % 2 == 0 else 20)
    for eid, snap in snaps.items():
        assert repr(w.store.get_evidence(eid)) == snap, f"row {eid} was rewritten"
    assert seq == sorted(seq) and len(set(seq)) == len(seq)
    assert sorted(w.store.all_evidence_ids()) == sorted(seq)
    joined = "\n".join(traced).upper()
    for bad in ("INSERT OR REPLACE", "REPLACE INTO", "ON CONFLICT", "UPDATE EVIDENCE", "DELETE FROM EVIDENCE",
                "INSERT OR IGNORE"):
        assert bad not in joined, f"forbidden statement: {bad}"
