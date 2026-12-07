"""`size_gb()`: the size of the thing a rule is looking at (a model file, headroom included). No argument; no size means no match, never an error."""
import pytest

from lantern.rules import RuleContext, RuleError, evaluate, parse


def ctx(size):
    return RuleContext(value="m", text="m", size_gb=size)


def test_size_gb_parses_and_compares_on_both_sides_of_a_limit() -> None:
    assert evaluate("size_gb() < 8", ctx(7.99)) is True
    assert evaluate("size_gb() < 8", ctx(8.0)) is False
    assert evaluate("size_gb() > 8", ctx(8.01)) is True
    assert evaluate("size_gb() > 8 and size_gb() < 16", ctx(12.0)) is True


def test_a_missing_size_is_no_match_for_either_comparison_never_an_error() -> None:
    assert evaluate("size_gb() < 8", ctx(None)) is False
    assert evaluate("size_gb() > 8", ctx(None)) is False
    assert evaluate("not (size_gb() < 8)", ctx(None)) is True


@pytest.mark.parametrize("text", ["size_gb(1)", 'size_gb("x")', "size_gb(", "size_gb", "size_gb(,)", "size_gb() size_gb()", "size_gb.x() < 1"])
def test_size_gb_takes_no_argument_and_bad_forms_are_a_rule_error(text: str) -> None:
    with pytest.raises(RuleError):
        parse(text)
