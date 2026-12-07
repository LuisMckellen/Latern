"""Attacker tests, URL level: every URL is refused BEFORE any resolver or transport call.

Each refusal asserts: exception type + .code, one evidence row with value None, and that the
stub counters show nothing left the process (no resolve, no request).
"""
from __future__ import annotations

import inspect

import pytest

from kit.mowe_stubs import (
    ALLOW,
    PUB4,
    assert_wire_safe,
    expect_ok,
    expect_refusal,
    make_world,
    no_network,
)
from lantern.mowe import Mowe, Refused


# ---------------------------------------------------------------- controls (refuse-everything must fail)
@pytest.mark.parametrize("url, host, port, scheme, target", [
    ("http://www.example.org/page", "www.example.org", 80, "http", "/page"),
    ("https://www.example.org/page", "www.example.org", 443, "https", "/page"),
    ("http://www.example.org", "www.example.org", 80, "http", "/"),
    ("http://www.example.org:80/a?b=1", "www.example.org", 80, "http", "/a?b=1"),
    ("https://www.example.org:443/a", "www.example.org", 443, "https", "/a"),
    ("HTTP://WWW.EXAMPLE.ORG/Page", "www.example.org", 80, "http", "/Page"),
    ("http://www.example.org/a/b?x=1#frag", "www.example.org", 80, "http", "/a/b?x=1"),
    ("http://www.example.org/search?q=llm&page=2", "www.example.org", 80, "http", "/search?q=llm&page=2"),
], ids=["http", "https", "no-path", "explicit-80", "explicit-443", "upper-case", "fragment-dropped", "plain-query"])
def test_control_url_accepted_and_normalised(tmp_path, url, host, port, scheme, target):
    w = make_world(tmp_path)
    expect_ok(w, url)
    page = w.transport.pages[-1]
    assert (page.host, page.port, page.scheme, page.target) == (host, port, scheme, target)
    assert page.ip == PUB4
    assert w.resolver.calls and set(w.resolver.calls) == {host}
    assert_wire_safe(w)


# ---------------------------------------------------------------- scheme
@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "file://www.example.org/etc/passwd",
    "ftp://www.example.org/x",
    "data:text/html,<script>alert(1)</script>",
    "gopher://www.example.org:70/_GET%20/",
    "javascript:alert(1)",
    "dict://www.example.org:11211/stat",
    "ldap://www.example.org/",
    "ws://www.example.org/",
    "wss://www.example.org/",
    "jar:http://www.example.org/x.jar!/",
    "view-source:http://www.example.org/",
    "httpx://www.example.org/",
    "hxxp://www.example.org/",
], ids=lambda u: u.split(":")[0])
def test_non_http_scheme_refused_before_network(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ALLOW, "scheme", exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("url", ["//www.example.org/x", "www.example.org/x", "/x", "http:/www.example.org/x"],
                         ids=["scheme-relative", "no-scheme", "path-only", "one-slash"])
def test_missing_or_broken_scheme_refused(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ALLOW, {"url", "scheme"}, exc_type=Refused)
    no_network(w)


# ---------------------------------------------------------------- url (malformed / userinfo / backslash / control)
@pytest.mark.parametrize("url", [
    "http://user@www.example.org/",
    "http://user:pass@www.example.org/",
    "http://:@www.example.org/",
    "http://www.example.org@evil.example.net/",
    "http://evil.example.net@www.example.org/",
    "http://www.example.org:80@evil.example.net/",
    "http://www.example.org%40evil.example.net/",
], ids=["user", "user-pass", "empty-userinfo", "allowed-at-evil", "evil-at-allowed", "port-at-evil", "pct-at"])
def test_userinfo_refused_as_url(tmp_path, url):
    w = make_world(tmp_path)
    # both hosts allowed, so the ONLY fault is the userinfo / '@' trick
    e = expect_refusal(w, url, ["www.example.org", "evil.example.net"], {"url"}, exc_type=Refused, check_url=False)
    assert e.evidence_id is not None
    assert w.row(e.evidence_id)["url"] == "[redacted]"  # security review M1: a password must not land in the append-only row
    no_network(w)


@pytest.mark.parametrize("url", [
    "http://www.example.org\\@evil.example.net/",
    "http://evil.example.net\\.www.example.org/",
    "http:\\\\www.example.org\\x",
    "http://www.example.org/a\\b",
    "http://www.example.org\\",
], ids=["bs-at", "bs-dot", "bs-scheme", "bs-path", "bs-trailing"])
def test_backslash_refused_as_url(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ["www.example.org", "evil.example.net"], {"url"}, exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("url", [
    "http://www.example.org/a\x00b",
    "http://www.example.org/a\r\nX-Injected: 1",
    "http://www.example.org/a\nb",
    "http://www.exa\tmple.org/",
    "http://www.example.org/\x7f",
    "http://www.example.org\x00.evil.example.net/",
    "http://www.example.org/\x1b[31m",
], ids=["nul-path", "crlf-header-inject", "lf", "tab-in-host", "del", "nul-host", "esc"])
def test_control_chars_refused_as_url(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ["www.example.org", "evil.example.net"], {"url"}, exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("url", [
    "http://evil.example.net#@www.example.org/",
    "http://evil.example.net?@www.example.org/",
    "http://evil.example.net/@www.example.org/",
    "http://evil.example.net;www.example.org/",
], ids=["hash-at", "query-at", "path-at", "semicolon"])
def test_parser_confusion_resolves_to_real_host(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ["www.example.org"], {"host_not_allowed", "url"}, exc_type=Refused)
    no_network(w)


def test_over_long_url_refused_and_short_url_ok(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/" + "a" * 200)
    long_url = "http://www.example.org/" + "a" * 100_000
    before_res, before_tx = len(w.resolver.calls), len(w.transport.seen)
    expect_refusal(w, long_url, ALLOW, "url", exc_type=Refused, check_url=False)
    assert (len(w.resolver.calls), len(w.transport.seen)) == (before_res, before_tx)


@pytest.mark.parametrize("url", [
    "http://" + "a" * 64 + ".example.org/",
    "http://" + ".".join(["abcdefghi"] * 30) + ".example.org/",
    "http://.example.org/",
    "http://www..example.org/",
    "http://-www.example.org/",
    "http://www_x.example.org/",
    "http://[www.example.org]/",
    "http://www.example.org:80:80/",
    "http:///x",
    "http://",
], ids=["label-64", "host-over-253", "leading-dot", "empty-label", "leading-hyphen", "underscore",
        "bracketed-name", "double-port", "empty-host", "nothing"])
def test_malformed_host_refused_before_resolver(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ["*.example.org"], {"url", "host_not_allowed"}, exc_type=Refused)
    no_network(w)


# ---------------------------------------------------------------- I1 / I2: empty and wrong types
@pytest.mark.parametrize("url", ["", "   ", "\t", "\n"], ids=["empty", "spaces", "tab", "newline"])
def test_empty_or_whitespace_url_refused(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ALLOW, "url", exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("url", ["  http://www.example.org/", "http://www.example.org/  "],
                         ids=["leading-space", "trailing-space"])
def test_surrounding_whitespace_refused(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ALLOW, "url", exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("url", [None, 123, b"http://www.example.org/", ["http://www.example.org/"]],
                         ids=["none", "int", "bytes", "list"])
def test_non_str_url_refused(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ALLOW, "url", exc_type=Refused, check_url=False)
    no_network(w)


# ---------------------------------------------------------------- ip_literal
@pytest.mark.parametrize("host", [
    "127.0.0.1", "127.1", "127.0.1", "2130706433", "0x7f.1", "0x7f000001", "0x7f.0x0.0x0.0x1",
    "0177.0.0.1", "017700000001", "127.000.000.001", "0", "0.0.0.0", "1.1.1.1", "93.184.216.34",
    "169.254.169.254", "10.0.0.1", "[::1]", "[::ffff:127.0.0.1]", "[0:0:0:0:0:0:0:1]",
    "[2606:4700:4700::1111]", "[::ffff:7f00:1]", "127.0.0.1.",
])
def test_ip_literal_host_refused(tmp_path, host):
    w = make_world(tmp_path)
    # the literal itself is in the allow list, so the only fault is "it is an IP literal"
    expect_refusal(w, f"http://{host}/", ["www.example.org", host, host.strip("[]")],
                   {"ip_literal"}, exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("url", ["http://%31%32%37.0.0.1/", "http://127%2E0%2E0%2E1/", "http://①②⑦.0.0.1/",
                                 "http://[fe80::1%25eth0]/", "http://[fe80::1%eth0]/"],
                         ids=["pct-digits", "pct-dots", "circled-digits", "zone-id-pct", "zone-id-raw"])
def test_encoded_ip_literal_never_resolved(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ALLOW, {"url", "ip_literal", "host_not_allowed"}, exc_type=Refused)
    no_network(w)


# ---------------------------------------------------------------- port
@pytest.mark.parametrize("port", [8080, 22, 25, 6379, 8443, 81, 79, 444, 11211, 2375])
def test_non_web_port_refused(tmp_path, port):
    w = make_world(tmp_path)
    expect_refusal(w, f"http://www.example.org:{port}/", ALLOW, "port", exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("url", ["http://www.example.org:0/", "http://www.example.org:65536/",
                                 "http://www.example.org:99999/", "http://www.example.org:-1/",
                                 "http://www.example.org:8o/"],
                         ids=["zero", "65536", "99999", "negative", "letter"])
def test_bad_port_refused(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ALLOW, {"port", "url"}, exc_type=Refused)
    no_network(w)


# ---------------------------------------------------------------- allowlist matching
@pytest.mark.parametrize("host", ["www.example.org", "news.example.org", "a-b.example.org"])
def test_control_wildcard_matches_subdomain(tmp_path, host):
    w = make_world(tmp_path)
    expect_ok(w, f"http://{host}/x", ["*.example.org"])
    assert w.transport.pages[-1].host == host
    assert_wire_safe(w)


@pytest.mark.parametrize("host", [
    "example.org", "evilexample.org", "wwwexample.org", "example.org.evil.com",
    "www.example.org.evil.com", "example.orgx", "xexample.org", "example.com", "www.example.net",
])
def test_wildcard_does_not_match_apex_or_lookalikes(tmp_path, host):
    w = make_world(tmp_path)
    expect_refusal(w, f"http://{host}/x", ["*.example.org"], "host_not_allowed", exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("host", ["sub.www.example.org", "xwww.example.org", "www.example.org.evil.com",
                                  "example.org", "ww.example.org"])
def test_exact_entry_matches_only_itself(tmp_path, host):
    w = make_world(tmp_path)
    expect_refusal(w, f"http://{host}/x", ["www.example.org"], "host_not_allowed", exc_type=Refused)
    no_network(w)


def test_empty_allow_list_refuses(tmp_path):
    w = make_world(tmp_path)
    expect_refusal(w, "http://www.example.org/", [], "host_not_allowed", exc_type=Refused)
    no_network(w)


@pytest.mark.parametrize("allow", [["*"], ["*.*"], ["*example.org"], ["*.org"], ["**.example.org"], [""], ["   "]],
                         ids=["star", "star-dot-star", "star-no-dot", "tld-wildcard", "double-star", "empty", "blank"])
def test_overbroad_or_broken_allow_entry_does_not_open_host(tmp_path, allow):
    w = make_world(tmp_path)
    expect_refusal(w, "http://www.example.org/x", allow, {"host_not_allowed", "url"}, exc_type=Refused)
    no_network(w)


def test_allow_as_bare_string_is_not_substring_matched(tmp_path):
    w = make_world(tmp_path)
    # `"example.org" in "www.example.org"` is True; a str allow list must never act as substring match
    with pytest.raises((Refused, TypeError)):
        w.mowe.fetch("rcp", "http://example.org/", "www.example.org")  # type: ignore[arg-type]
    no_network(w)


def test_allow_none_refused(tmp_path):
    w = make_world(tmp_path)
    with pytest.raises((Refused, TypeError)):
        w.mowe.fetch("rcp", "http://www.example.org/", None)  # type: ignore[arg-type]
    no_network(w)


@pytest.mark.parametrize("url", ["http://www.example.org./", "http://www.example.org../"],
                         ids=["one-dot", "two-dots"])
def test_trailing_dot_host_refused(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ["www.example.org"], {"url", "host_not_allowed"}, exc_type=Refused)
    no_network(w)


def test_trailing_dot_apex_does_not_match_wildcard(tmp_path):
    w = make_world(tmp_path)
    expect_refusal(w, "http://example.org./", ["*.example.org"], {"url", "host_not_allowed"}, exc_type=Refused)
    no_network(w)


# ---------------------------------------------------------------- unicode / punycode / homoglyph (I3)
@pytest.mark.parametrize("url", [
    "http://www.exämple.org/",
    "http://www.еxample.org/",          # Cyrillic е
    "http://www.example。org/",          # ideographic full stop
    "http://www.example．org/",          # fullwidth full stop
    "http://ｗｗｗ.example.org/",         # fullwidth letters
    "http://www.examp​le.org/",    # zero-width space
    "http://www.example.org‮/",    # RTL override
    "http://xn--www-exmple-v5a.org/",
    "http://www.xn--exmple-cua.org/",
], ids=["umlaut", "cyrillic-e", "ideographic-dot", "fullwidth-dot", "fullwidth-www", "zwsp", "rtl",
        "punycode-1", "punycode-2"])
def test_unicode_and_punycode_host_tricks_refused(tmp_path, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, ["www.example.org"], {"url", "host_not_allowed"}, exc_type=Refused)
    no_network(w)


def test_percent_encoded_unicode_path_is_fine(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/%F0%9F%8E%B5")
    assert w.transport.pages[-1].target == "/%F0%9F%8E%B5"
    assert_wire_safe(w)


# ---------------------------------------------------------------- no private escape hatch
def test_no_localhost_or_private_allow_flag_exists(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/x")
    params = {p.lower() for p in inspect.signature(Mowe.__init__).parameters}
    bad = {p for p in params if any(k in p for k in ("private", "localhost", "loopback", "internal", "unsafe", "insecure"))}
    assert bad == set()
    with pytest.raises(TypeError):
        Mowe(w.store, **w.kwargs, allow_private=True)  # type: ignore[call-arg]


@pytest.mark.parametrize("host", ["localhost", "localhost.localdomain", "ip6-localhost", "metadata.google.internal"])
def test_localhost_name_in_allow_still_refused(tmp_path, host):
    w = make_world(tmp_path)
    w.resolver.set(host, ["127.0.0.1"] if "metadata" not in host else ["169.254.169.254"])
    expect_refusal(w, f"http://{host}/", [host], {"private_address", "url", "host_not_allowed"}, exc_type=Refused)
    assert w.transport.seen == []


def test_url_check_precedes_resolver_even_when_resolver_would_explode(tmp_path):
    w = make_world(tmp_path)
    w.resolver.set("evil.example.net", OSError("must not be called"))
    expect_refusal(w, "http://evil.example.net:8080/", ALLOW, {"host_not_allowed", "port"}, exc_type=Refused)
    no_network(w)
