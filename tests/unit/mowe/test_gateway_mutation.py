"""Mutation slice for the gateway, on the stub world: the exact code and text of each refusal, the limits and defaults of a new Möwe, the
charset rules of decode_body, the request a hop sends (headers, timeout, byte cap), the rate-limit wait and the deadline at their edges, robots.txt
redirects and caching, and the size caps of the caches."""
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from kit.mowe_stubs import ALLOW, SECRET, URL, World, expect_ok, expect_refusal, make_world, ok, raw, redirect, robots
from kit.sched_kit import pin_tz
from lantern.mowe import gateway, robots as robotstxt
from lantern.mowe.errors import FetchFailed, Refused
from lantern.mowe.gateway import ACCEPT, MAX_URL, ROBOTS_TTL, Mowe, _iso, _lower, _media_type, _row_url, decode_body
from lantern.mowe.transport import TransportError, TransportResponse
from lantern.store import Store

HOST = "www.example.org"


def fail(w: World, url: str = URL, allow=ALLOW) -> tuple[str, str]:
    with pytest.raises((Refused, FetchFailed)) as e:
        w.mowe.fetch("rcp", url, allow)
    return e.value.code, e.value.detail


# ---- small helpers


def test_iso_turns_an_aware_time_into_utc_and_keeps_a_naive_one() -> None:
    with pin_tz("America/New_York"):
        assert _iso(datetime(2031, 1, 1, 12, tzinfo=timezone(timedelta(hours=2)))) == "2031-01-01T10:00:00.000000Z"
        assert _iso(datetime(2031, 1, 1, 12, tzinfo=UTC)) == "2031-01-01T12:00:00.000000Z"


def test_row_url_names_junk_by_type_cuts_long_urls_and_replaces_lone_surrogates() -> None:
    assert _row_url(7) == "<int>"
    exact = "h" * MAX_URL
    assert _row_url(exact) == exact
    assert _row_url(exact + "tail") == exact + "…"
    assert _row_url("a\ud800b") == "a?b"


def test_lower_keeps_only_text_names_with_text_values() -> None:
    assert _lower({"A": 1, 2: "b", "C": "d"}) == {"c": "d"}


def test_media_type_is_the_part_before_the_first_semicolon() -> None:
    assert _media_type({"content-type": "Text/HTML ; charset=a; b=c"}) == "text/html"
    assert _media_type({}) == ""


# ---- decode_body


@pytest.mark.parametrize("body, ctype, want", [
    (b"\xe9", "text/plain; charset=latin-1", "é"),  # the named charset is used
    (b"\xe9", "text/plain", "�"),  # no charset: UTF-8
    (b"\xc3\xa9\xff", "text/plain; charset=ascii", "���"),  # bad bytes are replaced in the named charset, not via UTF-8
    (b"\xc3\xa9\xff", "text/plain; charset=idna", "é�"),  # idna cannot replace: the whole body falls back to UTF-8
    (b"a\\ud800b", "text/plain; charset=unicode_escape", "a�b"),  # a lone surrogate the codec made is replaced
    (b"a\x00b", "text/plain", "a�b"),
], ids=["latin-1", "none", "ascii-bad", "idna", "surrogate", "nul"])
def test_decode_body(body: bytes, ctype: str, want: str) -> None:
    assert decode_body(body, ctype) == want


# ---- a new Möwe


def mowe(tmp_path: Path, **kw) -> Mowe:
    return Mowe(Store(tmp_path / "l.db"), transport=lambda r: ok(), resolver=lambda h: ["93.184.216.34"], **kw)


def test_the_defaults(tmp_path: Path) -> None:
    m = mowe(tmp_path)
    assert (m.min_interval, m.cache_ttl, m.max_bytes, m.max_redirects, m.timeout) == (2.0, 900.0, 2_000_000, 5, 10.0)
    assert m.user_agent == "Lantern/0.1 (+personal research radar)"


@pytest.mark.parametrize("kw", [{"max_bytes": 0}, {"max_redirects": -1}, {"timeout": 0}, {"min_interval": -0.1}, {"cache_ttl": -1}],
                         ids=["bytes", "redirects", "timeout", "interval", "ttl"])
def test_each_bad_limit_alone_is_refused(tmp_path: Path, kw: dict) -> None:
    with pytest.raises(ValueError) as e:
        mowe(tmp_path, **kw)
    assert str(e.value) == "bad Möwe limits"


@pytest.mark.parametrize("kw", [{"max_bytes": 1}, {"timeout": 0.5}, {"timeout": 1}, {"min_interval": 0}, {"min_interval": 0.5}],
                         ids=["bytes-1", "timeout-half", "timeout-1", "interval-0", "interval-half"])
def test_limits_at_their_edge_are_fine(tmp_path: Path, kw: dict) -> None:
    mowe(tmp_path, **kw)


def test_a_min_interval_past_the_longest_wait_is_refused_with_its_text(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as e:
        mowe(tmp_path, min_interval=31)
    assert str(e.value) == "min_interval is longer than the longest allowed wait (30 s): no page could ever be fetched"


@pytest.mark.parametrize("ua", ["", "a\nb", "a\x7fb", "café"], ids=["empty", "newline", "del", "non-ascii"])
def test_a_bad_user_agent_is_refused_with_its_text(tmp_path: Path, ua: str) -> None:
    with pytest.raises(ValueError) as e:
        mowe(tmp_path, user_agent=ua)
    assert str(e.value) == "the user agent must be printable ASCII"


def test_a_tilde_in_the_user_agent_is_fine(tmp_path: Path) -> None:
    assert mowe(tmp_path, user_agent="a~b").user_agent == "a~b"


def test_without_a_now_the_rows_get_the_current_utc_time(tmp_path: Path) -> None:
    w = make_world(tmp_path, now=None)
    with pin_tz("America/New_York"):
        eid = expect_ok(w, URL)
    written = datetime.strptime(w.row(eid)["time"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    assert abs(written - datetime.now(UTC)) < timedelta(minutes=5)


# ---- fetch and body


def test_an_empty_recipe_is_refused_with_its_text(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as e:
        make_world(tmp_path).mowe.fetch("", URL, ALLOW)
    assert str(e.value) == "the recipe name must be a non-empty string"


def test_a_url_carrying_a_secret_is_logged_redacted_with_its_text(tmp_path: Path) -> None:
    w = make_world(tmp_path)
    e = expect_refusal(w, f"{URL}?q={SECRET}", ALLOW, "secret", check_url=False)
    assert e.detail == "the url carries a credential or a known secret"
    assert w.row(e.evidence_id)["url"] == "[redacted]"


def test_body_gives_none_for_junk_ids_and_for_another_recipe(tmp_path: Path) -> None:
    w = make_world(tmp_path)
    for _ in range(130):  # ids past 2 * 63, so a cap that small would show
        w.store.add_evidence("other", "u", None)
    eid = expect_ok(w, URL)
    assert eid > 126 and w.mowe.body("rcp", eid) == w.mowe.body(None, eid) == f"page {HOST}/page"
    assert w.mowe.body("other", eid) is None
    assert w.mowe.body(None, "x") is None


# ---- redirects of the page


def test_the_last_redirect_over_the_limit_is_a_limit_refusal_even_to_a_bad_host(tmp_path: Path) -> None:
    w = make_world(tmp_path, max_redirects=1, min_interval=0)
    w.transport.on(HOST, "/page", redirect("/two"))
    w.transport.on(HOST, "/two", redirect("http://elsewhere.example.net/"))
    assert fail(w) == ("redirect_limit", "more than 1 redirects")


def test_a_redirect_location_of_exactly_the_url_limit_is_followed(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0)
    head = f"http://{HOST}/"
    location = head + "a" * (MAX_URL - len(head))
    w.transport.on(HOST, "/page", redirect(location))
    expect_ok(w, URL)
    assert w.transport.pages[-1].target == location[len(head) - 1:]


@pytest.mark.parametrize("location, code, detail", [
    ("http://[bad/", "url", "unreadable redirect location"),
    ("/x?q=" + SECRET, "secret", "the redirect location carries a credential or a known secret"),
], ids=["unreadable", "secret"])
def test_each_redirect_refusal_has_its_exact_code_and_text(tmp_path: Path, location: str, code: str, detail: str) -> None:
    w = make_world(tmp_path, min_interval=0)
    w.transport.on(HOST, "/page", redirect(location))
    assert fail(w) == (code, detail)


def test_https_to_http_is_refused_with_its_text(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0)
    w.transport.on(HOST, "/page", redirect(f"http://{HOST}/x"))
    assert fail(w, f"https://{HOST}/page") == ("redirect_host", "redirect from https to http")


def test_a_secret_that_only_shows_once_the_location_is_joined_is_refused(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0)
    w.transport.on(HOST, "/page", redirect(f"/x?q={SECRET[:6]}\t{SECRET[6:]}"))  # urljoin drops the tab
    assert fail(w)[0] == "secret"


# ---- _finish


@pytest.mark.parametrize("headers, detail", [({"content-type": "image/png"}, "not a text page (image/png)"),
                                             ({}, "not a text page (no content type)")], ids=["png", "none"])
def test_a_non_text_page_is_refused_naming_its_type(tmp_path: Path, headers: dict, detail: str) -> None:
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", raw(200, b"x", headers))
    assert fail(w) == ("content_type", detail)


def test_the_page_and_robots_caches_drop_the_oldest_entry_at_their_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "CACHE_MAX", 2)
    w = make_world(tmp_path, min_interval=0)
    allow = ["*.example.org"]
    for name in ("a", "b", "c"):
        w.mowe.fetch("rcp", f"http://{name}.example.org/p", allow)
    assert len(w.mowe._cache) == 2 and len(w.mowe._robots) == 2
    w.mowe.fetch("rcp", "http://a.example.org/p", allow)  # dropped from both: fetched again, robots.txt too
    assert len(w.transport.robots) == 4 and len(w.transport.pages) == 4


# ---- _request


def test_the_request_has_exactly_these_headers_the_timeout_and_the_byte_caps(tmp_path: Path) -> None:
    w = make_world(tmp_path, timeout=0.4, max_bytes=5000)
    expect_ok(w, URL)
    rob, page = w.transport.requests
    for r in (rob, page):
        assert r.headers == {"User-Agent": w.mowe.user_agent, "Accept": ACCEPT, "Accept-Encoding": "identity"}
        assert r.timeout == 0.4
    assert (rob.max_bytes, page.max_bytes) == (robotstxt.MAX_BYTES, 5000)


def test_the_request_timeout_is_the_full_timeout_at_the_start(tmp_path: Path) -> None:
    w = make_world(tmp_path)
    expect_ok(w, URL)
    assert w.transport.requests[0].timeout == 10.0


def test_a_resolver_error_names_its_type(tmp_path: Path) -> None:
    w = make_world(tmp_path)
    w.resolver.set(HOST, OSError("x"))
    assert fail(w) == ("dns", f"could not resolve {HOST} (OSError)")


def test_a_private_answer_names_the_host(tmp_path: Path) -> None:
    w = make_world(tmp_path)
    w.resolver.set(HOST, ["10.0.0.1"])
    assert fail(w) == ("private_address", f"{HOST} points to a non-public address (10.0.0.1)")


def test_a_short_min_interval_still_waits(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0.5)
    expect_ok(w, URL)
    assert w.clock.sleeps == [0.5]  # robots.txt, then the page on the same host


def test_no_sleep_at_all_when_the_interval_has_just_passed(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=2.0)
    w.transport.on(HOST, "/robots.txt", robots("User-agent: *\nAllow: /\n"))
    w.mowe.fetch("rcp", URL, ALLOW)
    w.clock.sleeps.clear()
    w.clock.advance(2.0)
    w.mowe.fetch("rcp", f"http://{HOST}/other", ALLOW)
    assert w.clock.sleeps == []
    w.clock.advance(1.5)
    w.mowe.fetch("rcp", f"http://{HOST}/third", ALLOW)
    assert w.clock.sleeps == [0.5]


def test_every_wait_of_one_fetch_is_left_out_of_its_deadline(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=2.0, timeout=0.5)
    w.transport.on(HOST, "/page", redirect("/two"))
    expect_ok(w, URL)
    assert w.clock.sleeps == [2.0, 2.0]


def test_the_deadline_stops_the_hop_that_has_no_time_left_and_not_before(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0, timeout=1.0, cost=1.0)  # 3 s for the whole fetch, each request costs 1 s
    w.transport.on(HOST, "/page", redirect("/two"))
    w.transport.on(HOST, "/two", redirect("/three"))
    assert fail(w) == ("deadline", "the fetch used up its time")
    assert [r.target for r in w.transport.requests] == ["/robots.txt", "/page", "/two"]
    assert w.transport.requests[-1].timeout == 1.0


@pytest.mark.parametrize("route, detail", [
    (TransportError(""), "connection failed"),
    (TransportError("reset by peer"), "reset by peer"),
    (RuntimeError("x"), "transport failed (RuntimeError)"),
    (TransportResponse(status="200", headers={}, body=b"x"), "the transport gave an unreadable answer"),  # type: ignore[arg-type]
    (TransportResponse(status=200, headers={}, body="x"), "the transport gave an unreadable answer"),  # type: ignore[arg-type]
    (lambda r: object(), "the transport gave an unreadable answer"),
], ids=["empty-error", "error", "other", "status-text", "body-text", "junk"])
def test_transport_problems_have_their_exact_text(tmp_path: Path, route, detail: str) -> None:
    w = make_world(tmp_path)
    w.transport.on(HOST, "/page", route)
    assert fail(w) == ("network", detail)


def test_the_host_table_moves_a_host_to_the_end_and_drops_the_oldest_at_its_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "HOSTS_MAX", 2)
    w = make_world(tmp_path, min_interval=0)
    allow = ["*.example.org"]
    w.mowe.fetch("rcp", "http://a.example.org/p", allow)
    w.mowe.fetch("rcp", "http://b.example.org/p", allow)  # robots then the page: b is noted twice
    assert list(w.mowe._last) == ["a.example.org", "b.example.org"]
    w.mowe.fetch("rcp", "http://c.example.org/p", allow)
    assert list(w.mowe._last) == ["b.example.org", "c.example.org"]


# ---- robots.txt


def test_robots_rules_are_kept_for_exactly_the_ttl(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0)
    w.mowe.fetch("rcp", URL, ALLOW)
    w.mowe.fetch("rcp", f"http://{HOST}/two", ALLOW)  # same moment: from the cache
    assert len(w.transport.robots) == 1
    w.clock.advance(ROBOTS_TTL)
    w.mowe.fetch("rcp", f"http://{HOST}/three", ALLOW)
    assert len(w.transport.robots) == 2


def test_a_robots_redirect_is_followed(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0)
    w.transport.on(HOST, "/robots.txt", TransportResponse(status=301, headers={"Location": "/r2"}, body=b""))
    w.transport.on(HOST, "/r2", robots("User-agent: *\nDisallow: /page\n"))
    assert fail(w) == ("robots", f"robots.txt of {HOST} does not allow this path")


def test_a_robots_redirect_without_a_location_is_refused_with_its_text(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0)
    w.transport.on(HOST, "/robots.txt", raw(302))
    assert fail(w) == ("robots", "robots.txt redirect without a location")


def test_robots_may_redirect_max_redirects_times_and_no_more(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0, max_redirects=1)
    w.transport.on(HOST, "/robots.txt", redirect("/r2"))
    w.transport.on(HOST, "/r2", redirect("/r3"))
    assert fail(w) == ("robots", "robots.txt redirected too many times")
    assert [r.target for r in w.transport.requests] == ["/robots.txt", "/r2"]


@pytest.mark.parametrize("status", [429, 500], ids=["429", "500"])
def test_a_robots_status_that_is_not_a_plain_4xx_is_refused_naming_the_host(tmp_path: Path, status: int) -> None:
    w = make_world(tmp_path)
    w.transport.on(HOST, "/robots.txt", raw(status))
    assert fail(w) == ("robots", f"robots.txt of {HOST} answered {status}")


def test_a_robots_file_of_exactly_the_byte_cap_is_used_and_bad_bytes_do_not_stop_it(tmp_path: Path) -> None:
    w = make_world(tmp_path, min_interval=0)
    head = b"User-agent: *\nDisallow: /private\n#\xff"
    w.transport.on(HOST, "/robots.txt", raw(200, head + b"x" * (robotstxt.MAX_BYTES - len(head)), {"content-type": "text/plain"}))
    expect_ok(w, URL)
    assert fail(w, f"http://{HOST}/private") == ("robots", f"robots.txt of {HOST} does not allow this path")
