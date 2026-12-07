"""Attacker tests, redirects: every hop is validated from scratch and followed by Möwe (S3)."""
from __future__ import annotations

import pytest

from kit.mowe_stubs import (
    ALLOW,
    PUB4,
    SECRET,
    World,
    assert_wire_safe,
    expect_ok,
    expect_refusal,
    make_world,
    ok,
    raw,
    redirect,
)
from lantern.mowe import MoweError, Refused

HOST = "www.example.org"
START = "http://www.example.org/start"


# ---------------------------------------------------------------- controls
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_control_relative_redirect_followed(tmp_path, status):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect("/final?x=1", status))
    w.transport.on(HOST, "/final?x=1", ok("final text"))
    eid = expect_ok(w, START)
    assert [r.target for r in w.transport.pages] == ["/start", "/final?x=1"]
    assert w.row(eid)["url"] == START  # the URL the caller asked for, not the final one
    assert w.mowe.body("rcp", eid) == "final text"
    assert_wire_safe(w)


def test_control_redirect_to_other_allowed_host_and_http_to_https(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect("https://b.example.org/x"))
    w.transport.on("b.example.org", "/x", ok("on b"))
    eid = expect_ok(w, START, ["www.example.org", "b.example.org"])
    last = w.transport.pages[-1]
    assert (last.host, last.scheme, last.port, last.target) == ("b.example.org", "https", 443, "/x")
    # robots of the new host is asked (through the same checks) before its page
    b_targets = [r.target for r in w.transport.requests if r.host == "b.example.org"]
    assert b_targets == ["/robots.txt", "/x"]
    assert w.mowe.body("rcp", eid) == "on b"
    assert_wire_safe(w)


# ---------------------------------------------------------------- SSRF via redirect
@pytest.mark.parametrize("location", [
    "http://127.0.0.1/", "http://127.1/", "http://2130706433/", "http://0x7f.1/", "http://[::1]/",
    "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1/", "http://[::ffff:127.0.0.1]/",
    "http://0.0.0.0/", "http://0/",
])
@pytest.mark.parametrize("status", [301, 302, 307])
def test_redirect_to_ip_literal_refused(tmp_path, location, status):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect(location, status))
    expect_refusal(w, START, ALLOW, {"ip_literal", "redirect_host"}, exc_type=Refused)
    assert [r.target for r in w.transport.pages] == ["/start"]
    assert_wire_safe(w)


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1", "fd00::1", "100.64.1.1",
                                "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe"])
def test_redirect_to_allowed_name_with_private_address_refused(tmp_path, ip):
    w = make_world(tmp_path)
    w.resolver.set("internal.example.org", [ip])
    w.transport.on(HOST, "/start", redirect("http://internal.example.org/admin"))
    expect_refusal(w, START, ["*.example.org"], "private_address", exc_type=Refused)
    assert all(r.host != "internal.example.org" for r in w.transport.requests)
    assert_wire_safe(w)


@pytest.mark.parametrize("location", [
    "file:///etc/passwd", "gopher://www.example.org/_x", "ftp://www.example.org/", "data:text/plain,hi",
    "javascript:alert(1)", "dict://www.example.org/",
])
def test_redirect_to_other_scheme_refused(tmp_path, location):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect(location))
    expect_refusal(w, START, ALLOW, {"scheme", "redirect_host"}, exc_type=Refused)
    assert len(w.transport.pages) == 1
    assert_wire_safe(w)


@pytest.mark.parametrize("location", [
    "http://evil.example.net/", "//evil.example.net/x", "http://example.org/", "https://evilexample.org/",
    "http://www.example.org.evil.com/",
], ids=["absolute", "scheme-relative", "apex", "lookalike", "suffix"])
def test_redirect_off_allowlist_refused(tmp_path, location):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect(location))
    expect_refusal(w, START, ALLOW, "redirect_host", exc_type=Refused)
    assert {r.host for r in w.transport.requests} == {HOST}
    assert w.resolver.calls and set(w.resolver.calls) == {HOST}
    assert_wire_safe(w)


def test_redirect_https_to_http_downgrade_refused(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect("http://www.example.org/plain"))
    expect_refusal(w, "https://www.example.org/start", ALLOW, "redirect_host", exc_type=Refused)
    assert all(r.scheme == "https" for r in w.transport.requests)
    assert_wire_safe(w)


def test_redirect_https_to_scheme_relative_keeps_https(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect("//www.example.org/next"))
    expect_ok(w, "https://www.example.org/start")
    assert [r.scheme for r in w.transport.pages] == ["https", "https"]
    assert_wire_safe(w)


@pytest.mark.parametrize("port", [8080, 22, 6379])
def test_redirect_to_other_port_refused(tmp_path, port):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect(f"http://www.example.org:{port}/"))
    expect_refusal(w, START, ALLOW, "port", exc_type=Refused)
    assert len(w.transport.pages) == 1
    assert_wire_safe(w)


@pytest.mark.parametrize("location", [
    "http://www.example.org@evil.example.net/", "http://user:pw@www.example.org/",
    "http://www.example.org\\@evil.example.net/", "/next\r\nSet-Cookie: a=b", "/a\x00b",
    "http://www.example.org/" + "a" * 100_000,
], ids=["userinfo-evil", "userinfo", "backslash", "crlf", "nul", "huge"])
def test_malformed_redirect_location_refused(tmp_path, location):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect(location))
    expect_refusal(w, START, ["www.example.org", "evil.example.net"], {"url", "redirect_host"}, exc_type=Refused)
    assert len(w.transport.pages) == 1
    assert_wire_safe(w)


@pytest.mark.parametrize("location", [f"/x?api_key={SECRET}", f"/x?q={SECRET}", f"/{SECRET}/x",
                                      "/x?token=abc123", "/x?password=hunter2"],
                         ids=["named-secret", "secret-value", "secret-in-path", "token-param", "password-param"])
def test_redirect_location_with_secret_refused(tmp_path, location):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect(location))
    e = expect_refusal(w, START, ALLOW, "secret", exc_type=Refused)
    assert len(w.transport.pages) == 1
    for leak in (SECRET, "hunter2", "abc123"):
        assert leak not in str(e) and leak not in repr(e) and leak not in e.detail
        assert leak not in repr(w.row(e.evidence_id))
    assert_wire_safe(w)


# ---------------------------------------------------------------- limits and loops (B1)
def _chain(hops: int, w: World) -> None:
    for i in range(hops):
        w.transport.on(HOST, f"/h{i}", redirect(f"/h{i + 1}"))
    w.transport.on(HOST, f"/h{hops}", ok("end of chain"))


def test_five_redirects_allowed(tmp_path):
    w = make_world(tmp_path)
    _chain(5, w)
    eid = expect_ok(w, "http://www.example.org/h0")
    assert len(w.transport.pages) == 6
    assert w.mowe.body("rcp", eid) == "end of chain"
    assert_wire_safe(w)


def test_six_redirects_refused_and_seventh_request_never_made(tmp_path):
    w = make_world(tmp_path)
    _chain(6, w)
    expect_refusal(w, "http://www.example.org/h0", ALLOW, "redirect_limit")
    assert len(w.transport.pages) == 6
    assert "/h6" not in [r.target for r in w.transport.pages]
    assert_wire_safe(w)


def test_max_redirects_zero_refuses_first_redirect(tmp_path):
    w = make_world(tmp_path, max_redirects=0)
    _chain(1, w)
    expect_refusal(w, "http://www.example.org/h0", ALLOW, "redirect_limit")
    assert len(w.transport.pages) == 1


def test_redirect_loop_stops(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/a", redirect("/b"))
    w.transport.on(HOST, "/b", redirect("/a"))
    expect_refusal(w, "http://www.example.org/a", ALLOW, "redirect_limit")
    assert len(w.transport.pages) <= 6
    assert_wire_safe(w)


def test_self_redirect_loop_stops(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/a", redirect("/a"))
    expect_refusal(w, "http://www.example.org/a", ALLOW, "redirect_limit")
    assert len(w.transport.pages) <= 6


@pytest.mark.parametrize("headers", [{}, {"location": ""}, {"location": "   "}], ids=["missing", "empty", "blank"])
def test_redirect_without_location_is_a_clean_failure(tmp_path, headers):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", raw(302, b"", headers))
    expect_refusal(w, START, ALLOW, {"http", "url"})
    assert len(w.transport.pages) == 1


def test_each_hop_rate_limited(tmp_path):
    w = make_world(tmp_path)
    _chain(3, w)
    expect_ok(w, "http://www.example.org/h0")
    assert_wire_safe(w, min_interval=2.0)


def test_redirect_never_followed_by_transport_only_by_mowe(tmp_path):
    """The transport answers a 302 and Möwe issues a separate, re-validated request for the next hop."""
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect("https://b.example.org/n"))
    w.resolver.set("b.example.org", [PUB4])
    eid = w.mowe.fetch("rcp", START, ["www.example.org", "b.example.org"])
    assert isinstance(eid, int)
    assert w.resolver.calls_for("b.example.org") >= 1
    assert w.transport.pages[-1].host == "b.example.org"
    assert_wire_safe(w)


def test_redirect_failure_row_is_written_once(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/start", redirect("http://127.0.0.1/"))
    before = w.store.table_count("evidence")
    with pytest.raises(MoweError):
        w.mowe.fetch("rcp", START, ALLOW)
    assert w.store.table_count("evidence") == before + 1
