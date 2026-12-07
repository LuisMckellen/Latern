"""The report's pure parts: the Wilson interval at known values and at its edges, the pushes-per-week line at the limit, the percent text."""
import math

import pytest

from lantern.report import PUSH_LIMIT, percent, precision_text, pushes_line, wilson


@pytest.mark.parametrize("k,n,lo,hi", [
    (5, 7, 0.359, 0.918),
    (0, 10, 0.0, 0.2775),
    (10, 10, 0.7225, 1.0),
    (1, 2, 0.0945, 0.9055),
    (50, 100, 0.4038, 0.5962),
])
def test_wilson_matches_the_textbook_values(k: int, n: int, lo: float, hi: float) -> None:
    got = wilson(k, n)
    assert got is not None
    assert math.isclose(got[0], lo, abs_tol=0.001) and math.isclose(got[1], hi, abs_tol=0.001)


def test_no_trials_has_no_interval() -> None:
    assert wilson(0, 0) is None


@pytest.mark.parametrize("k,n", [(-1, 5), (6, 5), (1, -1)])
def test_a_count_that_cannot_be_is_an_error(k: int, n: int) -> None:
    with pytest.raises(ValueError):
        wilson(k, n)


def test_the_interval_stays_inside_zero_and_one_and_around_the_rate() -> None:
    for n in (1, 2, 3, 10, 1000):
        for k in range(n + 1):
            lo, hi = wilson(k, n) or (None, None)
            assert lo is not None and hi is not None and 0.0 <= lo <= k / n <= hi <= 1.0


@pytest.mark.parametrize("pushed,word", [(0, "ok"), (20, "ok"), (PUSH_LIMIT, "ok"), (PUSH_LIMIT + 1, "OVER")])
def test_the_pushes_line_flips_one_above_the_limit(pushed: int, word: str) -> None:
    line = pushes_line(pushed)
    assert PUSH_LIMIT == 21 and line.startswith(f"Pushes this week: {pushed} of at most 21") and line.endswith(word)


@pytest.mark.parametrize("value,text", [(0.0, "0 %"), (1.0, "100 %"), (0.3591, "36 %"), (0.5, "50 %"), (0.995, "100 %")])
def test_percent_is_whole_numbers(value: float, text: str) -> None:
    assert percent(value) == text


def test_precision_text_names_the_counts_and_the_interval() -> None:
    assert precision_text(5, 2) == "71 % (5 of 7; 95 % interval 36–92 %)"
    assert precision_text(0, 0) == "no ratings yet"
    assert precision_text(0, 3) == "0 % (0 of 3; 95 % interval 0–56 %)"
