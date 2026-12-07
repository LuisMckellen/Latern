"""S1: an allow entry `*.<public suffix>` would open every tenant of that suffix; it is refused, naming the suffix."""
import pytest

from lantern.mowe import Refused
from lantern.mowe.urlcheck import allow_entry_ok, allow_entry_problem, host_allowed
from tests.kit.mowe_stubs import expect_ok, expect_refusal, make_world, no_network

SUFFIXES = ["github.io", "co.uk", "herokuapp.com"]


@pytest.mark.parametrize("suffix", SUFFIXES)
def test_star_on_a_public_suffix_is_refused_and_names_the_suffix(suffix):
    assert allow_entry_ok(f"*.{suffix}") is False
    problem = allow_entry_problem(f"*.{suffix}")
    assert problem is not None and suffix in problem and "public suffix" in problem


@pytest.mark.parametrize("entry", ["*.example.co.uk", "*.alice.github.io", "*.example.org", "*.arxiv.org", "*.EXAMPLE.co.uk"])
def test_star_on_a_registered_name_still_passes(entry):
    assert allow_entry_ok(entry) is True
    assert allow_entry_problem(entry) is None


@pytest.mark.parametrize("entry", ["*.GitHub.IO", "*.Co.UK"])
def test_case_does_not_get_round_the_check(entry):
    assert allow_entry_ok(entry) is False


@pytest.mark.parametrize("entry", ["*.org", "*", "*.*", "", "  ", 7, None, "*.co.uk.", "*.github.io:80", "*.xn--p1ai.xn--p1ai"])
def test_other_bad_entries_stay_refused(entry):
    assert allow_entry_ok(entry) is False
    assert allow_entry_problem(entry)


def test_an_exact_host_that_is_not_a_star_entry_is_unchanged():
    assert allow_entry_ok("www.example.org") is True
    assert allow_entry_ok("alice.github.io") is True


def test_host_allowed_ignores_a_public_suffix_entry():
    assert host_allowed("evil.github.io", ["*.github.io"]) is False
    assert host_allowed("evil.example.co.uk", ["*.co.uk"]) is False
    assert host_allowed("a.alice.github.io", ["*.alice.github.io"]) is True


@pytest.mark.parametrize("suffix,url", [("github.io", "http://evil.github.io/x"), ("co.uk", "http://shop.example.co.uk/x"),
                                         ("herokuapp.com", "http://evil.herokuapp.com/x")])
def test_fetch_with_a_public_suffix_entry_is_refused_before_any_network(tmp_path, suffix, url):
    w = make_world(tmp_path)
    expect_refusal(w, url, [f"*.{suffix}"], "host_not_allowed", exc_type=Refused)
    no_network(w)


def test_fetch_with_a_registered_name_entry_still_works(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/x", ["*.example.org"])
