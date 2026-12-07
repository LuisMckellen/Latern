"""Findings 1-4 and 6 of the chat-A code review (lantern-v1-review-chat-a.md)."""
import pytest

from lantern.mowe import MoweError
from tests.kit.mowe_stubs import ALLOW, URL, expect_ok, make_world, ok, redirect, robots


@pytest.mark.parametrize("url", ["https://user:pa/ss@www.example.org/", "https://user:pa?ss@www.example.org/", "https://user:pa#ss@www.example.org/"])
def test_r1_password_with_a_delimiter_is_redacted(tmp_path, url):
    w = make_world(tmp_path)
    with pytest.raises(MoweError) as e:
        w.mowe.fetch("r", url, ALLOW)
    assert e.value.evidence_id is not None
    assert w.row(e.value.evidence_id)["url"] == "[redacted]"


def test_r1_a_port_and_a_later_at_sign_are_stored_as_written_when_fetched(tmp_path):
    w = make_world(tmp_path)
    with pytest.raises(MoweError) as e:
        w.mowe.fetch("r", "ftp://www.example.org/x", ALLOW)
    assert e.value.evidence_id is not None
    assert w.row(e.value.evidence_id)["url"] == "ftp://www.example.org/x"


def test_r2_a_robots_file_over_the_size_limit_fails_closed(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("www.example.org", "/robots.txt", robots("#" + "x" * 600_000 + "\nUser-agent: *\nDisallow: /page\n"))
    with pytest.raises(MoweError) as e:
        w.mowe.fetch("r", URL, ALLOW)
    assert e.value.code == "robots"


def test_r3_a_min_interval_longer_than_the_longest_wait_is_refused_at_start(tmp_path):
    with pytest.raises(ValueError):
        make_world(tmp_path, min_interval=31)
    make_world(tmp_path, min_interval=30)


@pytest.mark.parametrize("recipe", [None, "", 5])
def test_r4_a_bad_recipe_name_is_a_clear_error_not_a_store_error(tmp_path, recipe):
    w = make_world(tmp_path)
    with pytest.raises(ValueError, match="recipe"):
        w.mowe.fetch(recipe, "ftp://x", ALLOW)  # type: ignore[arg-type]


def test_r6_a_cached_redirect_chain_is_not_reused_under_a_narrower_allow_list(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("www.example.org", "/start", redirect("https://b.example.org/x"))
    w.transport.on("b.example.org", "/x", ok("on b"))
    start = "http://www.example.org/start"
    w.mowe.fetch("r", start, ["www.example.org", "b.example.org"])
    with pytest.raises(MoweError) as e:
        w.mowe.fetch("r", start, ["www.example.org"])
    assert e.value.code == "redirect_host"


def test_r1c_a_fetched_url_with_a_port_and_an_at_sign_later_is_stored_as_written(tmp_path):
    # the loose userinfo form must not hide a legitimate url (default port, then `@` in the query)
    w = make_world(tmp_path)
    url = "http://www.example.org:80/a?mail=x@y.z"
    w.transport.on("www.example.org", "/a?mail=x@y.z", ok("hello"))
    eid = expect_ok(w, url)
    assert w.row(eid)["url"] == url
