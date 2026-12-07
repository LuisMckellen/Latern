"""No input reaches Python execution: eval/exec/compile/__import__ are patched to explode while hypothesis feeds the parser."""
import builtins

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from lantern.rules import RuleContext, RuleError, evaluate, parse
from datetime import datetime, timezone

CTX = RuleContext(value="x", text="weak supervision", last={"value": "y"}, seen_before=False, now=datetime(2026, 12, 7, tzinfo=timezone.utc))

PIECES = ["value", "last.value", "changed", "seen_before", "and", "or", "not", "<", ">", "contains", "matches_topic(", "days_until(", ")", "(", '"a"', "'b'", "3", "-1.5",
          "__import__", "eval", "exec", "compile", "open", ".", "__class__", "lambda", "\\", "\x00", "💥", "'", '"']


def _boom(*a, **k):
    raise AssertionError("python execution reached")


def _patched():
    saved = {n: getattr(builtins, n) for n in ("eval", "exec", "compile", "__import__")}
    return saved


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.one_of(st.text(max_size=120), st.lists(st.sampled_from(PIECES), max_size=25).map(" ".join)))
def test_any_text_parses_or_raises_rule_error_and_never_executes(text):
    saved = _patched()
    try:
        for n in saved:
            setattr(builtins, n, _boom)
        try:
            evaluate(text, CTX)
        except RuleError:
            pass
    finally:
        for n, f in saved.items():
            setattr(builtins, n, f)


def test_rule_text_that_looks_like_code_is_just_an_error():
    for text in ["__import__('os').system('true')", "value.__class__.__mro__", "().__class__", "[x for x in ()]", "exec('1')"]:
        try:
            parse(text)
        except RuleError:
            continue
        raise AssertionError(f"{text!r} parsed")
