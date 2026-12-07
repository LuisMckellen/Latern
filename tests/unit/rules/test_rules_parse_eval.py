"""The rule grammar: `< > changed contains matches_topic and or not last.x days_until` (+ the context name `seen_before`)."""
from datetime import datetime, timezone

import pytest

from lantern.rules import MAX_DEPTH, MAX_LEN, RuleContext, RuleError, evaluate, parse

NOW = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)


def ctx(value: object = "", text: str = "", last: dict | None = None, seen_before: bool = False):
    return RuleContext(value=value, text=text, last=last, seen_before=seen_before, now=NOW)


def test_matches_topic_and_not_seen_before_on_fixtures():
    rule = 'matches_topic("weak supervision") and not seen_before'
    paper = "Label models under correlated rules for weak supervision"
    assert evaluate(rule, ctx(text=paper)) is True
    assert evaluate(rule, ctx(text=paper, seen_before=True)) is False
    assert evaluate(rule, ctx(text="A paper about weakly supervised vision")) is False


def test_matches_topic_is_case_and_punctuation_insensitive_and_phrase_based():
    assert evaluate('matches_topic("weak supervision")', ctx(text="WEAK-supervision, revisited")) is True
    assert evaluate('matches_topic("weak supervision")', ctx(text="supervision that is weak")) is False


def test_comparisons_on_numbers_and_numeric_strings():
    assert evaluate("value < 10", ctx(value="9")) is True
    assert evaluate("value < 10", ctx(value="10")) is False
    assert evaluate("value > 10.5", ctx(value=10.6)) is True
    assert evaluate("value > -1", ctx(value="0")) is True


def test_comparison_with_a_non_number_is_false_never_an_error():
    assert evaluate("value < 10", ctx(value="n/a")) is False
    assert evaluate("value > 10", ctx(value=None)) is False


def test_changed_needs_a_previous_value_and_a_difference():
    assert evaluate("changed", ctx(value="b", last={"value": "a"})) is True
    assert evaluate("changed", ctx(value="a", last={"value": "a"})) is False
    assert evaluate("changed", ctx(value="a", last=None)) is False


def test_last_x_reads_only_whitelisted_keys():
    c = ctx(value="7", last={"value": "5", "hash": "h", "time": "t"})
    assert evaluate("last.value < value", c) is True
    assert evaluate('last.hash contains "h"', c) is True
    with pytest.raises(RuleError, match="last"):
        parse("last.__class__")
    with pytest.raises(RuleError):
        parse("last")


def test_contains_is_case_insensitive_substring():
    assert evaluate('value contains "RELEASE"', ctx(value="llama.cpp b6120 released")) is True
    assert evaluate('value contains "zzz"', ctx(value="abc")) is False


def test_days_until_uses_the_injected_clock():
    assert evaluate("days_until(value) < 10", ctx(value="2026-12-16")) is True   # 9 days
    assert evaluate("days_until(value) < 9", ctx(value="2026-12-16")) is False
    assert evaluate("days_until(value) > 0", ctx(value="2026-12-07")) is False   # today = 0
    assert evaluate("days_until(value) < 100", ctx(value="not a date")) is False


def test_and_or_not_precedence_and_parentheses():
    t, f = "value contains \"a\"", "value contains \"z\""
    c = ctx(value="a")
    assert evaluate(f"{t} or {f} and {f}", c) is True         # and binds tighter than or
    assert evaluate(f"({t} or {f}) and {f}", c) is False
    assert evaluate(f"not {f}", c) is True
    assert evaluate(f"not not {t}", c) is True


@pytest.mark.parametrize("bad", [
    "", "   ", "value <", "< 3", "value ~ 3", "matches_topic()", "matches_topic(3)", "unknown_name", "__import__('os')",
    "value.__class__", "open('x')", "value contains", "(value < 3", "value < 3)", "1 2", 'matches_topic("a", "b")',
    "days_until()", "evil(value)", "value\x00 < 3", "value < 3 and", "and", "not", "'unterminated", "last.", "a.b",
])
def test_bad_rules_raise_rule_error_naming_the_problem(bad):
    with pytest.raises(RuleError) as e:
        parse(bad)
    assert str(e.value)


def test_length_limit_triplet():
    ok = "value < 1" + " " * (MAX_LEN - len("value < 1"))
    parse(ok)                                                  # exactly the limit
    parse(ok[:-1])                                             # limit - 1
    with pytest.raises(RuleError, match="long"):
        parse(ok + " ")                                        # limit + 1


def test_depth_limit_triplet():
    def nested(n):
        return "(" * n + "value < 1" + ")" * n
    parse(nested(MAX_DEPTH - 1))
    parse(nested(MAX_DEPTH))
    with pytest.raises(RuleError, match="deep"):
        parse(nested(MAX_DEPTH + 1))
    with pytest.raises(RuleError, match="deep"):
        parse("not " * (MAX_DEPTH + 1) + "value < 1")


def test_unicode_in_strings_and_topics_is_kept():
    assert evaluate('matches_topic("café 🎵")', ctx(text="Un CAFÉ 🎵 ce soir")) is True
    assert evaluate('value contains "مرحبا"', ctx(value="قال مرحبا")) is True


def test_a_parsed_rule_is_reusable_and_equal_to_text_evaluation():
    node = parse("value < 3")
    assert evaluate(node, ctx(value="1")) is True and evaluate(node, ctx(value="5")) is False
