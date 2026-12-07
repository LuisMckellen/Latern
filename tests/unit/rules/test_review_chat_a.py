"""Findings 8-10 of the chat-A code review: `changed`, `contains` with a number, strict numbers."""
import pytest

from lantern.rules import RuleContext, evaluate


def test_r8_the_same_value_from_the_store_is_not_a_change():
    assert not evaluate("changed", RuleContext(value=42, last={"value": "42"}))
    assert evaluate("changed", RuleContext(value=43, last={"value": "42"}))


def test_r8_no_data_is_never_a_change():
    assert not evaluate("changed", RuleContext(value=None, last={"value": "42"}))


def test_r9_contains_a_number_literal_uses_the_written_number():
    assert evaluate("value contains 2024", RuleContext(value="release 2024"))
    assert not evaluate("value contains 2024", RuleContext(value="release 2025"))
    assert evaluate("value contains 2.5", RuleContext(value="v2.5"))


@pytest.mark.parametrize("v", ["Infinity", "inf", "-inf", "nan", "1_000", float("inf"), float("nan")])
def test_r10_numbers_are_plain_numbers(v):
    assert not evaluate("value > 100", RuleContext(value=v))
    assert not evaluate("value < 100000000", RuleContext(value=v))


def test_r10_ordinary_numbers_still_compare():
    assert evaluate("value > 100", RuleContext(value=" 1e3 "))
    assert evaluate("value < 5", RuleContext(value="-2.5"))


@pytest.mark.parametrize("v", ["1e400", "-1e400", "9" * 400, 10**400, -(10**400)],
                         ids=["1e400", "-1e400", "400-digit-str", "huge-int", "huge-negative-int"])
def test_r10b_a_number_too_big_for_a_float_is_not_a_number(v):
    assert not evaluate("value > 100", RuleContext(value=v))
    assert not evaluate("value < 100", RuleContext(value=v))
