"""End-phase break-it E5 and E7: a file name from a listing cannot forge the fit tag the recipe fires on; "a 2 x 3 grid" is not a performance claim."""
import json
from pathlib import Path

import pytest

from lantern.fetchers.audit import claims_of
from lantern.fetchers.listing import parse_listing
from lantern.recipes import load_recipe_text
from lantern.rules import RuleContext, evaluate

ROOT = Path(__file__).resolve().parents[3]
REC = load_recipe_text((ROOT / "recipes" / "model-releases.yaml").read_text(encoding="utf-8"), strict=True)


def fires(path: str, size: int) -> bool:
    (e,) = parse_listing(json.dumps([{"type": "file", "path": path, "size": size}]), REC.source)
    return evaluate(REC.when, RuleContext(value=e.title, text=e.text, last=None, seen_before=False, size_gb=e.size_gb))


def test_an_oversized_file_cannot_forge_the_fit_tag() -> None:
    (e,) = parse_listing(json.dumps([{"type": "file", "path": "huge, fits now.gguf", "size": 500 * 10**9}]), REC.source)
    assert "too big" in e.title
    assert not fires("huge, fits now.gguf", 500 * 10**9)
    assert not fires("huge, fits later.gguf", 500 * 10**9)


def test_a_file_that_really_fits_still_fires_and_a_too_big_one_does_not() -> None:
    assert fires("Qwen2.5-7B-Instruct-Q4_K_M.gguf", 4 * 10**9)
    assert not fires("Qwen2.5-72B-Instruct-Q8_0.gguf", 80 * 10**9)


@pytest.mark.parametrize("text", ["The board is a 2 x 3 grid of cells.\n", "A 4 × 4 matrix.\n"])
def test_dimensions_are_not_claims(text: str) -> None:
    assert [c.number for c in claims_of(text)] == []


@pytest.mark.parametrize("text,number", [("It runs 3x faster.\n", "3x"), ("It runs 3 x faster.\n", "3 x")])
def test_a_speed_up_claim_is_still_a_claim(text: str, number: str) -> None:
    assert [c.number for c in claims_of(text)] == [number]
