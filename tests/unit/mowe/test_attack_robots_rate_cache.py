"""Attacker tests: robots.txt, per-host rate limit with a fake clock (T1), cache (C2)."""
from __future__ import annotations

import time

import pytest

from kit.mowe_stubs import (
    ALLOW,
    URL,
    assert_wire_safe,
    expect_ok,
    expect_refusal,
    make_world,
    raw,
    redirect,
    robots,
)
from lantern.mowe import MoweError, Refused, TransportError

HOST = "www.example.org"
DAY = 24 * 3600.0


# ---------------------------------------------------------------- robots.txt
def test_robots_disallow_refuses_and_allows_other_paths(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", robots("User-agent: *\nDisallow: /private\n"))
    expect_refusal(w, "http://www.example.org/private/x", ALLOW, "robots", exc_type=Refused)
    assert w.transport.pages == []
    w.clock.advance(5)
    expect_ok(w, "http://www.example.org/public")
    assert [r.target for r in w.transport.pages] == ["/public"]
    assert_wire_safe(w)


@pytest.mark.parametrize("text", [
    "User-agent: *\nDisallow: /\n",
    "User-agent: Lantern\nDisallow: /\n",
    "user-agent: *\ndisallow: /\n",
    "User-agent: *\r\nDisallow: /\r\n",
], ids=["star", "lantern-ua", "lower-case", "crlf"])
def test_robots_disallow_all_variants(tmp_path, text):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", robots(text))
    expect_refusal(w, URL, ALLOW, "robots", exc_type=Refused)
    assert w.transport.pages == []
    assert len(w.transport.robots) == 1
    assert_wire_safe(w)


@pytest.mark.parametrize("text", ["User-agent: Googlebot\nDisallow: /\n", "", "garbage \x00 not robots", "Allow: /\n"],
                         ids=["other-ua", "empty", "garbage", "allow-all"])
def test_control_robots_that_allow(tmp_path, text):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", robots(text))
    expect_ok(w, URL)
    assert_wire_safe(w)


@pytest.mark.parametrize("status", [401, 403, 500, 502, 503, 504])
def test_robots_auth_or_server_error_means_disallow(tmp_path, status):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", raw(status, b"nope", {"content-type": "text/plain"}))
    expect_refusal(w, URL, ALLOW, "robots", exc_type=Refused)
    assert w.transport.pages == []


def test_robots_network_failure_means_disallow(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", TransportError("connection reset"))
    expect_refusal(w, URL, ALLOW, "robots", exc_type=Refused)
    assert w.transport.pages == []


@pytest.mark.parametrize("status", [404, 410, 400, 451])
def test_robots_other_4xx_means_allow(tmp_path, status):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", raw(status, b"", {"content-type": "text/html"}))
    expect_ok(w, URL)
    assert len(w.transport.pages) == 1
    assert_wire_safe(w)


def test_robots_requested_first_with_same_host_and_get_only_shape(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "https://www.example.org/x")
    first = w.transport.requests[0]
    assert (first.host, first.target) == (HOST, "/robots.txt")
    assert first.port == 443
    assert_wire_safe(w)


def test_robots_cached_24h_boundary(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/a")
    assert len(w.transport.robots) == 1
    w.clock.advance(DAY - 60)
    expect_ok(w, "http://www.example.org/b")
    assert len(w.transport.robots) == 1, "robots re-fetched before 24 h"
    w.clock.advance(120)
    expect_ok(w, "http://www.example.org/c")
    assert len(w.transport.robots) == 2, "robots not re-fetched after 24 h"
    assert_wire_safe(w)


def test_robots_is_per_host(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("b.example.org", "/robots.txt", robots("User-agent: *\nDisallow: /\n"))
    expect_ok(w, "http://a.example.org/x", ["*.example.org"])
    expect_refusal(w, "http://b.example.org/x", ["*.example.org"], "robots", exc_type=Refused)
    assert {r.host for r in w.transport.robots} == {"a.example.org", "b.example.org"}
    assert all(r.host != "b.example.org" for r in w.transport.pages)
    assert_wire_safe(w)


@pytest.mark.parametrize("location", ["http://127.0.0.1/robots.txt", "http://[::1]/robots.txt",
                                      "http://169.254.169.254/robots.txt", "file:///etc/robots.txt"])
def test_robots_redirect_to_internal_is_not_followed(tmp_path, location):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", redirect(location))
    expect_refusal(w, URL, ALLOW, {"robots", "redirect_host", "ip_literal", "scheme"}, exc_type=Refused)
    assert w.transport.pages == []
    assert {r.host for r in w.transport.requests} == {HOST}
    assert_wire_safe(w)


def test_robots_redirect_to_allowed_name_with_private_ip_refused(tmp_path):
    w = make_world(tmp_path)
    w.resolver.set("internal.example.org", ["10.0.0.7"])
    w.transport.on("www.example.org", "/robots.txt", redirect("http://internal.example.org/robots.txt"))
    expect_refusal(w, "http://www.example.org/x", ["*.example.org"], {"robots", "private_address"}, exc_type=Refused)
    assert all(r.host != "internal.example.org" for r in w.transport.requests)
    assert w.transport.pages == []
    assert_wire_safe(w)


def test_robots_redirect_off_allowlist_not_contacted(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", redirect("http://evil.example.net/robots.txt"))
    expect_refusal(w, URL, ALLOW, {"robots", "redirect_host"}, exc_type=Refused)
    assert "evil.example.net" not in w.resolver.calls
    assert {r.host for r in w.transport.requests} == {HOST}


def test_robots_private_address_refuses_with_private_address(tmp_path):
    w = make_world(tmp_path)
    w.resolver.set(HOST, ["127.0.0.1"])
    expect_refusal(w, URL, ALLOW, "private_address", exc_type=Refused)
    assert w.transport.seen == []


# ---------------------------------------------------------------- rate limit (fake clock / sleep)
def test_robots_request_counts_toward_rate_limit(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, URL)
    assert len(w.transport.seen) == 2
    assert w.transport.seen[1].at - w.transport.seen[0].at >= 2.0
    assert w.clock.sleeps and sum(w.clock.sleeps) >= 2.0 - 1e-9
    assert_wire_safe(w)


def test_wait_of_exactly_30_s_is_allowed(tmp_path):
    w = make_world(tmp_path, min_interval=30.0)
    expect_ok(w, URL)
    assert w.transport.seen[1].at - w.transport.seen[0].at >= 30.0
    assert_wire_safe(w, min_interval=30.0)


@pytest.mark.parametrize("interval", [30.5, 31.0, 3600.0])
def test_wait_over_30_s_refused_rate_limit(tmp_path, interval):
    w = make_world(tmp_path)
    w.mowe.min_interval = interval  # the constructor refuses this (review r3); the guard stays as a second line
    expect_refusal(w, URL, ALLOW, "rate_limit")
    assert w.transport.pages == []
    assert all(s <= 30.0 for s in w.clock.sleeps)


def test_second_fetch_waits_out_the_interval(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/a")
    expect_ok(w, "http://www.example.org/b")
    assert_wire_safe(w, min_interval=2.0)


def test_clock_jump_backwards_no_negative_wait_no_refusal(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/a")
    w.clock.t -= 1000.0
    n = len(w.clock.sleeps)
    expect_ok(w, "http://www.example.org/b")
    new = w.clock.sleeps[n:]
    assert all(0 <= s <= 2.0 + 1e-9 for s in new), new
    assert len(w.transport.pages) == 2
    assert_wire_safe(w, min_interval=None)


def test_clock_jump_forward_no_wait(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/a")
    w.clock.advance(10_000)
    n = len(w.clock.sleeps)
    expect_ok(w, "http://www.example.org/b")
    assert [s for s in w.clock.sleeps[n:] if s > 0] == []
    assert_wire_safe(w)


def test_real_sleep_never_used(tmp_path, monkeypatch):
    def boom(_s: float) -> None:
        raise AssertionError("time.sleep called; must use the injected sleep")
    monkeypatch.setattr(time, "sleep", boom)
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/a")
    expect_ok(w, "http://www.example.org/b")
    assert w.clock.sleeps


def test_rate_limit_refusal_writes_exactly_one_row(tmp_path):
    w = make_world(tmp_path)
    w.mowe.min_interval = 45.0
    before = w.store.table_count("evidence")
    with pytest.raises(MoweError) as ei:
        w.mowe.fetch("rcp", URL, ALLOW)
    assert ei.value.code == "rate_limit"
    assert w.store.table_count("evidence") == before + 1


# ---------------------------------------------------------------- cache
def test_cache_hit_same_id_no_request_no_row(tmp_path):
    w = make_world(tmp_path)
    first = expect_ok(w, URL)
    seen, calls, rows = len(w.transport.seen), len(w.resolver.calls), w.store.table_count("evidence")
    w.clock.advance(1)
    again = w.mowe.fetch("rcp", URL, ALLOW)  # C2: double call
    assert again == first
    assert (len(w.transport.seen), len(w.resolver.calls), w.store.table_count("evidence")) == (seen, calls, rows)
    assert w.mowe.body("rcp", again) == w.mowe.body("rcp", first)


def test_cache_ttl_boundary(tmp_path):
    w = make_world(tmp_path, cache_ttl=900.0)
    first = expect_ok(w, URL)
    w.clock.advance(899)
    assert w.mowe.fetch("rcp", URL, ALLOW) == first
    pages = len(w.transport.pages)
    w.clock.advance(2)  # 901 s
    second = expect_ok(w, URL)
    assert second != first and second > first
    assert len(w.transport.pages) == pages + 1
    assert_wire_safe(w)


def test_cache_is_per_recipe(tmp_path):
    w = make_world(tmp_path)
    a = expect_ok(w, URL, recipe="alpha")
    b = expect_ok(w, URL, recipe="beta")
    assert a != b
    assert w.row(a)["recipe"] == "alpha" and w.row(b)["recipe"] == "beta"
    assert len(w.transport.pages) == 2
    assert_wire_safe(w)


def test_cache_hit_still_checks_the_allow_list(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, URL)
    expect_refusal(w, URL, [], "host_not_allowed", exc_type=Refused)
    assert len(w.transport.pages) == 1


def test_refusal_is_never_returned_as_a_cached_id(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", robots("User-agent: *\nDisallow: /\n"))
    expect_refusal(w, URL, ALLOW, "robots", exc_type=Refused)
    with pytest.raises(Refused) as ei:
        w.mowe.fetch("rcp", URL, ALLOW)
    assert ei.value.code == "robots"


def test_failure_is_never_returned_as_a_success_id(tmp_path):
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", TransportError("reset"), raw(200, b"now fine", {"content-type": "text/plain"}))
    expect_refusal(w, URL, ALLOW, "network")
    w.clock.advance(5)
    try:
        eid = w.mowe.fetch("rcp", URL, ALLOW)
    except MoweError:
        return
    assert w.row(eid)["value"] == "fetched"
    assert w.mowe.body("rcp", eid) == "now fine"
