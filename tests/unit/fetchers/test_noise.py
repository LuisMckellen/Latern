"""Noise masking: dates, times, "N hours ago" and counters are not changes; version strings and plain numbers are."""
import pytest
from hypothesis import given
from hypothesis import strategies as st

from lantern.fetchers.noise import MAX_ITEM_CHARS, clean_line

SAME = [
    ("Last updated: 2031-01-02 03:04", "Last updated: 2031-01-03 09:58"),
    ("Updated 2031-01-02T03:04:05Z", "Updated 2031-02-09T23:59:59+02:00"),
    ("Posted Jan 2, 2031", "Posted March 14, 2031"),
    ("Posted 2 January 2031", "Posted 14 March 2030"),
    ("on 01/02/2031", "on 12/31/2030"),
    ("at 3:04 PM", "at 11:59 am"),
    ("at 03:04:05", "at 23:59:59"),
    ("posted 3 hours ago", "posted 12 hours ago"),
    ("posted a day ago", "posted 2 days ago"),
    ("posted just now", "posted 5 minutes ago"),
    ("1,204 visitors online", "1,377 visitors online"),
    ("5 comments", "7 comments"),
    ("12k stars", "3.4M stars"),
    ("1 view", "20 views"),
]
DIFFERENT = [
    ("Release b6119 notes", "Release b6120 notes"),
    ("v1.2.3", "v1.2.4"),
    ("Python 3.14.4", "Python 3.14.5"),
    ("closes in 9 days", "closes in 8 days"),
    ("Fixed 3 bugs", "Fixed 4 bugs"),
    ("Top 10 papers", "Top 11 papers"),
    ("a new paper", "a new post"),
]


@pytest.mark.parametrize(("a", "b"), SAME)
def test_noise_only_changes_give_the_same_line(a: str, b: str) -> None:
    assert clean_line(a) == clean_line(b)
    assert clean_line(a) != ""


@pytest.mark.parametrize(("a", "b"), DIFFERENT)
def test_real_changes_stay_different(a: str, b: str) -> None:
    assert clean_line(a) != clean_line(b)


def test_version_strings_keep_their_digits() -> None:
    assert "b6119" in clean_line("Release b6119 notes")
    assert "v1.2.3" in clean_line("v1.2.3")


def test_keep_dates_keeps_dates_times_and_relative_times_but_still_masks_counters() -> None:
    assert clean_line("closes 2031-05-01", keep_dates=True) != clean_line("closes 2031-06-01", keep_dates=True)
    assert clean_line("posted 3 hours ago", keep_dates=True) != clean_line("posted 4 hours ago", keep_dates=True)
    assert clean_line("5 comments", keep_dates=True) == clean_line("9 comments", keep_dates=True)


def test_empty_and_blank_lines_are_empty() -> None:
    assert clean_line("") == ""
    assert clean_line("  \t\n ") == ""


def test_control_characters_nul_and_bidi_overrides_are_removed() -> None:
    assert clean_line("ab\x00c\x07d") == "abcd"
    assert clean_line("pay‮evil‬⁦x⁩") == "payevilx"
    assert clean_line("a‎b‏c") == "abc"


def test_whitespace_and_unicode_are_normalised() -> None:
    assert clean_line("  a \t b c\n d ") == "a b c d"
    assert clean_line("ｆｏｏ") == "foo"
    assert clean_line("שלום עולם") == "שלום עולם"


def test_a_line_is_cut_at_the_item_limit() -> None:
    assert len(clean_line("x" * (MAX_ITEM_CHARS - 1))) == MAX_ITEM_CHARS - 1
    assert len(clean_line("x" * MAX_ITEM_CHARS)) == MAX_ITEM_CHARS
    assert len(clean_line("x" * (MAX_ITEM_CHARS + 1))) == MAX_ITEM_CHARS


@given(st.text())
def test_any_text_normalises_and_stays_one_clean_line(text: str) -> None:
    out = clean_line(text)
    assert "\n" not in out and "\x00" not in out
    assert out == out.strip()
    assert len(out) <= MAX_ITEM_CHARS


@given(st.text())
def test_cleaning_twice_changes_nothing(text: str) -> None:
    once = clean_line(text)
    assert clean_line(once) == once


def test_shown_takes_the_masks_out_for_display_only() -> None:
    from lantern.fetchers.noise import shown

    assert shown(clean_line("Prompt injection benchmarks posted 1 hour ago")) == "Prompt injection benchmarks"
    assert shown(clean_line("Release b6119 notes 5 comments")) == "Release b6119 notes"
    assert shown(clean_line("5 comments")) == "[count]"  # nothing left to show: the masked line is better than an empty one
    assert shown("plain line") == "plain line"
