"""`matches_topic` matches a whole phrase between spaces, so a plural is another phrase: a recipe lists both forms."""
import pytest

from lantern.rules import RuleContext, evaluate


def hit(rule: str, text: str) -> bool:
    return evaluate(rule, RuleContext(value="t", text=text, last=None, seen_before=False))


@pytest.mark.parametrize("text, expected", [
    ("Learning a Label Model Without Gold Labels", True),
    ("Label Models under Correlated Rules", False),
    ("a label-model approach", True),
    ("labelmodel", False),
])
def test_the_singular_phrase_does_not_match_the_plural(text: str, expected: bool) -> None:
    assert hit('matches_topic("label model")', text) is expected


def test_listing_both_forms_matches_both_and_not_an_off_topic_text() -> None:
    rule = 'matches_topic("label model") or matches_topic("label models")'
    assert hit(rule, "Label Models under Correlated Rules") and hit(rule, "One label model")
    assert not hit(rule, "Sparse Attention Kernels")


def test_on_device_matches_the_hyphenated_spelling() -> None:
    assert hit('matches_topic("on device")', "On-device inference for phones")
