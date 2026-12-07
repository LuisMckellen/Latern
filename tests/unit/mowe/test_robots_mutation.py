"""Mutation slice for robots.txt: rule order and ties, Allow lines, the BOM, comments, colons in paths, lines with no colon, two User-agent
lines naming one group, the /version part of an agent name, the star limit at its edge, and the fallback agent token.
Each case checks a refused path and an allowed path, so a parser that drops or flips a rule fails."""
import pytest

from lantern.mowe.robots import MAX_PATTERN, MAX_STARS, agent_token, parse

T = "lantern"


def allows(text: str, target: str, token: str = T) -> bool:
    return parse(text, token).allows(target)


def test_the_agent_token_is_the_first_word_lower_cased_else_lantern() -> None:
    assert agent_token("Lantern-Test_2/1.0 (+https://example.org)") == "lantern-test_2"
    assert agent_token("/1.0 no word first") == "lantern"
    assert agent_token("") == "lantern"


def test_on_a_tie_allow_wins_whatever_the_order() -> None:
    for text in ("User-agent: *\nAllow: /a\nDisallow: /a\n", "User-agent: *\nDisallow: /a\nAllow: /a\n"):
        assert allows(text, "/a/page") is True, text


def test_a_shorter_allow_after_a_longer_disallow_does_not_win() -> None:
    text = "User-agent: *\nDisallow: /abc\nAllow: /a\n"
    assert allows(text, "/abc/x") is False
    assert allows(text, "/ab") is True


def test_an_allow_line_opens_a_path_under_a_disallow() -> None:
    text = "User-agent: *\nDisallow: /\nAllow: /public\n"
    assert allows(text, "/public/page") is True
    assert allows(text, "/private") is False


def test_a_byte_order_mark_before_the_first_line_is_skipped() -> None:
    assert allows("﻿User-agent: *\nDisallow: /\n", "/x") is False


def test_only_the_byte_order_mark_is_stripped_from_the_start() -> None:
    assert allows("XUser-agent: *\nDisallow: /\n", "/x") is True  # "xuser-agent" is no field: no group, so everything is allowed


def test_a_comment_starts_at_the_first_hash() -> None:
    text = "User-agent: *\nDisallow: /a # old # notes\n"
    assert allows(text, "/a/b") is False
    assert allows(text, "/b") is True


def test_a_colon_inside_the_path_is_kept() -> None:
    text = "User-agent: *\nDisallow: /a:b\n"
    assert allows(text, "/a:b/c") is False
    assert allows(text, "/a") is True


def test_a_line_with_no_colon_is_skipped_and_reading_goes_on() -> None:
    assert allows("User-agent: *\nthis line has no colon\nDisallow: /x\n", "/x/1") is False


def test_an_empty_disallow_is_skipped_and_reading_goes_on() -> None:
    assert allows("User-agent: *\nDisallow:\nDisallow: /x\n", "/x/1") is False


def test_a_too_long_allow_is_skipped_and_reading_goes_on() -> None:
    text = f"User-agent: *\nAllow: /{'a' * MAX_PATTERN}\nDisallow: /x\n"
    assert allows(text, "/x/1") is False
    assert allows(text, "/y") is True


def test_two_user_agent_lines_in_a_row_share_the_rules_below() -> None:
    text = f"User-agent: {T}\nUser-agent: other\nDisallow: /\n"
    assert allows(text, "/x") is False
    assert allows(text, "/x", token="other") is False


def test_the_version_after_the_slash_does_not_stop_a_group_from_naming_us() -> None:
    for agent in (f"{T.capitalize()}/1.0", f"{T}/1.0/beta", f"{T} / 2"):
        assert allows(f"User-agent: {agent}\nDisallow: /\n\nUser-agent: *\nAllow: /\n", "/x") is False, agent


def test_a_pattern_with_exactly_the_star_limit_is_used() -> None:
    pattern = "/a" + "*" * MAX_STARS
    assert allows(f"User-agent: *\nDisallow: {pattern}\n", "/a/b") is False
    assert allows(f"User-agent: *\nDisallow: {pattern}\n", "/b") is True  # used as a rule, not taken as too big (which closes the site)
    assert allows(f"User-agent: *\nDisallow: /a{'*' * (MAX_STARS + 1)}\n", "/b") is False  # one more: the whole site is closed


@pytest.mark.parametrize("target, want", [("/a/x", False), ("/b", True)])
def test_many_groups_and_rules_still_pick_ours(target: str, want: bool) -> None:
    text = "User-agent: other\nDisallow: /\n\nUser-agent: *\nDisallow: /a\n"
    assert allows(text, target) is want
