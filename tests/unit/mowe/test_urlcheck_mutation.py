"""Mutation slice for the URL reader: the exact code and text of every refusal, the length limits at their edge, where the authority ends,
dot segments at the end of a path, percent escapes of unreserved characters, a lone surrogate on the wire, and allow lists with a bad entry."""
import pytest

from lantern.mowe.errors import Refused
from lantern.mowe.urlcheck import (MAX_HOST, MAX_URL, _dot_segments, allow_entry_problem, clean_host, host_allowed, normalise_target,
                                   parse_url, percent_normalise, wire_encode)

BAD_ENTRY = "must be a host name like www.example.org, or *.example.org (a star plus at least two labels)"


def refusal(fn, arg) -> tuple[str, str]:
    with pytest.raises(Refused) as e:
        fn(arg)
    return e.value.code, e.value.detail


@pytest.mark.parametrize("url, code, detail", [
    (7, "url", "the url must be text"),
    ("example.org/x", "url", "no scheme (only absolute http and https urls)"),
    ("ftp://example.org/", "scheme", "only http and https"),
    ("http://example.org/a b", "url", "control, space, backslash or non-ASCII character"),
    ("http:example.org/", "url", "expected // after the scheme"),
    ("http://user@example.org/", "url", "user information in the url"),
    ("http://[2001:db8::1]/", "ip_literal", "a bracketed address instead of a host name"),
    ("http://example.org:80:80/", "url", "more than one port"),
    ("http://example.org:8x/", "url", "the port is not a plain number"),
    ("http://example.org/a%zz", "url", "bad percent escape"),
    ("http:///x", "url", "bad host name"),  # the authority is empty: it ends at index 0
    ("http://?x", "url", "bad host name"),
    ("http://#x", "url", "bad host name"),
], ids=["not-text", "no-scheme", "ftp", "space", "no-slashes", "user", "bracket", "two-ports", "port-text", "percent", "empty-slash",
        "empty-query", "empty-fragment"])
def test_each_url_refusal_has_its_exact_code_and_text(url, code: str, detail: str) -> None:
    assert refusal(parse_url, url) == (code, detail)


def test_a_url_of_exactly_the_length_limit_is_read() -> None:
    head = "http://example.org/"
    url = head + "a" * (MAX_URL - len(head))
    assert len(url) == MAX_URL and parse_url(url).target == "/" + "a" * (MAX_URL - len(head))
    assert refusal(parse_url, url + "a") == ("url", f"longer than {MAX_URL} characters")


def test_an_exclamation_mark_is_a_plain_character() -> None:
    assert parse_url("http://example.org/hi!").target == "/hi!"


@pytest.mark.parametrize("url, target", [
    ("http://example.org?a?b", "/?a?b"),  # the first ? ends the authority
    ("http://example.org?a", "/?a"),
    ("http://example.org#a#b", "/"),
    ("http://example.org#a", "/"),
    ("http://example.org/a#b#c", "/a"),  # everything from the first # is dropped
    ("http://example.org/a/..?x", "/?x"),  # dot segments are worked out on the path only
], ids=["two-q", "one-q", "two-hash", "one-hash", "path-two-hash", "dots-before-query"])
def test_where_the_authority_and_the_path_end(url: str, target: str) -> None:
    t = parse_url(url)
    assert (t.host, t.target) == ("example.org", target)


@pytest.mark.parametrize("path, want", [
    ("/a/.", "/a/"),
    ("/a/./b", "/a/b"),
    ("/a/b/..", "/a/"),
    ("/a/../b", "/b"),
    ("/../a", "/a"),  # never above the root
    ("/..", "/"),
    ("/a/b", "/a/b"),
    ("", "/"),
], ids=["dot-end", "dot-mid", "dotdot-end", "dotdot-mid", "dotdot-root", "dotdot-only", "plain", "empty"])
def test_dot_segments(path: str, want: str) -> None:
    assert _dot_segments(path) == want


def test_a_path_with_no_query_gets_no_question_mark() -> None:
    assert normalise_target("/a") == "/a"
    assert normalise_target("a?") == "/a?"


@pytest.mark.parametrize("text, want", [("%41", "A"), ("%7e", "~"), ("%2f", "%2F"), ("%2E%2e", "..")])
def test_escapes_of_unreserved_characters_become_the_character(text: str, want: str) -> None:
    assert percent_normalise(text) == want


def test_a_lone_surrogate_is_escaped_as_its_bytes() -> None:
    assert wire_encode("a\ud800b") == "a%ED%A0%80b"


@pytest.mark.parametrize("host, detail", [
    ("", "bad host name"),
    ("example.org.", "bad host name"),
    ("ex_ample.org", "host name has an invalid label"),
], ids=["empty", "dot-end", "label"])
def test_each_host_refusal_has_its_exact_text(host: str, detail: str) -> None:
    assert refusal(clean_host, host) == ("url", detail)


def test_an_address_has_its_own_code_and_text_and_only_dots_are_stripped_before_the_number_check() -> None:
    assert refusal(clean_host, "10.0.0.1.") == ("ip_literal", "an address instead of a host name")
    assert clean_host("a.4X") == "a.4x"  # "4X" is no number


def test_a_host_of_exactly_the_length_limit_is_read() -> None:
    host = ".".join(["a" * 63] * 3 + ["b" * 61])
    assert len(host) == MAX_HOST and clean_host(host) == host
    assert refusal(clean_host, host + "b") == ("url", "bad host name")


@pytest.mark.parametrize("entry, problem", [
    (7, BAD_ENTRY),
    ("*.org", "a star needs at least two labels after it, like *.example.org"),
    ("bad..host", BAD_ENTRY),
], ids=["not-text", "star-one-label", "bad-host"])
def test_each_allow_entry_problem_has_its_exact_text(entry, problem: str) -> None:
    assert allow_entry_problem(entry) == problem


def test_a_bad_allow_entry_is_skipped_and_the_next_one_still_counts() -> None:
    assert host_allowed("example.org", ["*", "bad..host", "example.org"]) is True
    assert host_allowed("www.example.org", ["*.org", "*.example.org"]) is True
