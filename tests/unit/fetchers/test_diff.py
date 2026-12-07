"""Snapshots and the one-line +/- diff."""
from hypothesis import given
from hypothesis import strategies as st

from lantern.fetchers.diff import MAX_DIFF_LINES, MAX_ITEMS, diff, render, snapshot


def test_snapshot_is_cleaned_deduplicated_and_sorted() -> None:
    assert snapshot(["  b ", "a", "", "a", "\x00", "c"]) == ["a", "b", "c"]


def test_reordering_does_not_change_the_snapshot() -> None:
    assert snapshot(["x", "y", "z"]) == snapshot(["z", "x", "y"])


def test_noise_does_not_change_the_snapshot() -> None:
    assert snapshot(["Post A 3 hours ago", "5 comments"]) == snapshot(["Post A 9 hours ago", "8 comments"])


def test_item_count_limit_minus_one_limit_plus_one() -> None:
    lines = [f"item {i:04d}" for i in range(MAX_ITEMS + 1)]
    assert len(snapshot(lines[: MAX_ITEMS - 1])) == MAX_ITEMS - 1
    assert len(snapshot(lines[:MAX_ITEMS])) == MAX_ITEMS
    over = snapshot(lines)
    assert len(over) == MAX_ITEMS
    assert "item 0200" not in over  # the first MAX_ITEMS in page order are kept


def test_empty_input_gives_an_empty_snapshot() -> None:
    assert snapshot([]) == []
    assert snapshot(["", "  "]) == []


def test_diff_new_item_is_one_added_line_and_nothing_removed() -> None:
    assert diff(["a", "b"], ["a", "b", "c"]) == (["c"], [])


def test_diff_removal_is_one_removed_line() -> None:
    assert diff(["a", "b", "c"], ["a", "c"]) == ([], ["b"])


def test_diff_of_the_same_set_is_empty() -> None:
    assert diff(["a", "b"], ["b", "a"]) == ([], [])


def test_render_plus_then_minus_one_per_line() -> None:
    assert render(["new one"], ["old one"]) == "+ new one\n- old one"
    assert render([], []) == ""


def test_render_line_limit_minus_one_limit_plus_one() -> None:
    def n(k: int) -> list[str]:
        return [f"item {i:03d}" for i in range(k)]

    assert len(render(n(MAX_DIFF_LINES - 1), []).splitlines()) == MAX_DIFF_LINES - 1
    exact = render(n(MAX_DIFF_LINES), []).splitlines()
    assert len(exact) == MAX_DIFF_LINES and "more" not in exact[-1]
    over = render(n(MAX_DIFF_LINES + 1), []).splitlines()
    assert len(over) == MAX_DIFF_LINES + 1
    assert over[-1] == "… 1 more"
    assert render(n(MAX_DIFF_LINES + 5), []).splitlines()[-1] == "… 5 more"


@given(st.lists(st.text()), st.lists(st.text()))
def test_any_two_texts_snapshot_and_diff_without_error(a: list[str], b: list[str]) -> None:
    added, removed = diff(snapshot(a), snapshot(b))
    assert not set(added) & set(removed)
    assert render(added, removed).count("\n") <= MAX_DIFF_LINES
