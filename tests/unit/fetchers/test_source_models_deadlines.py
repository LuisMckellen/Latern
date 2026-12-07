"""Strict checks of the two newest source types: `huggingface` (a model file listing) and `deadlines` (the owner's own list, no network)."""
import pytest
import yaml

from lantern.fetchers import source_url
from lantern.recipes import RecipeError, load_recipe_text

HF = {"type": "huggingface", "repo": "example/model-GGUF"}
ITEM = {"name": "NeurIPS", "date": "2026-12-10", "url": "https://example.org/neurips"}


def text(source, allow=("huggingface.co",)) -> str:
    doc = {"name": "r", "source": source, "every": "1d", "when": "changed"}
    if allow is not None:
        doc["allow"] = list(allow)
    return yaml.safe_dump(doc)


def bad(source, match: str, allow=("huggingface.co",)) -> None:
    with pytest.raises(RecipeError, match=match):
        load_recipe_text(text(source, allow), strict=True)


def test_a_huggingface_source_loads_and_its_url_is_the_tree_listing() -> None:
    rec = load_recipe_text(text({**HF, "headroom_gb": 0.5, "fits_now_gb": 8, "fits_later_gb": 16}), strict=True)
    assert source_url(rec.source) == "https://huggingface.co/api/models/example/model-GGUF/tree/main"


@pytest.mark.parametrize("source,match", [
    ({"type": "huggingface"}, "repo"),
    ({**HF, "repo": "no-slash"}, "owner/name"),
    ({**HF, "repo": "a/../b"}, "owner/name"),
    ({**HF, "headroom_gb": 9}, "headroom_gb"),
    ({**HF, "headroom_gb": -1}, "headroom_gb"),
    ({**HF, "headroom_gb": True}, "headroom_gb"),
    ({**HF, "fits_now_gb": 16, "fits_later_gb": 16}, "larger than fits_now_gb"),
    ({**HF, "fits_now_gb": "8"}, "fits_now_gb"),
    ({**HF, "extra": 1}, "extra"),
])
def test_a_wrong_huggingface_source_names_the_field(source, match) -> None:
    bad(source, match)


def test_a_huggingface_source_needs_the_site_on_the_allow_list() -> None:
    bad(HF, "allow", allow=None)
    bad(HF, "huggingface.co", allow=("blog.example.org",))


def test_deadlines_load_without_an_allow_list_and_may_be_empty() -> None:
    assert load_recipe_text(text({"type": "deadlines", "items": [ITEM]}, None), strict=True).source["items"] == [ITEM]
    assert load_recipe_text(text({"type": "deadlines", "items": []}, None), strict=True).source["items"] == []


@pytest.mark.parametrize("source,match", [
    ({"type": "deadlines"}, "items"),
    ({"type": "deadlines", "items": "x"}, "items"),
    ({"type": "deadlines", "items": [{"name": "A", "date": "2026-02-30"}]}, r"items\[0\]\.date"),
    ({"type": "deadlines", "items": [{"name": "A", "date": "10/12/2026"}]}, r"items\[0\]\.date"),
    ({"type": "deadlines", "items": [{"name": "", "date": "2026-12-10"}]}, r"items\[0\]\.name"),
    ({"type": "deadlines", "items": [{"name": "A\nB", "date": "2026-12-10"}]}, r"items\[0\]\.name"),
    ({"type": "deadlines", "items": [{"name": "A", "date": "2026-12-10", "url": "ftp://x.org/f"}]}, r"items\[0\]\.url"),
    ({"type": "deadlines", "items": [{"name": "A", "date": "2026-12-10", "color": "red"}]}, r"items\[0\]\.color"),
    ({"type": "deadlines", "items": [ITEM, ITEM]}, "duplicate"),
    ({"type": "deadlines", "items": [{"name": f"n{i}", "date": "2026-12-10"} for i in range(51)]}, "at most 50"),
    ({"type": "deadlines", "items": [ITEM], "url": "https://x.org"}, "url"),
])
def test_a_wrong_deadlines_source_names_the_field(source, match) -> None:
    bad(source, match, allow=None)


def test_an_unquoted_yaml_date_is_refused_with_the_quote_hint() -> None:
    raw = "name: r\nsource: {type: deadlines, items: [{name: A, date: 2026-12-10}]}\nevery: 1d\nwhen: changed\n"
    with pytest.raises(RecipeError, match="YYYY-MM-DD"):
        load_recipe_text(raw, strict=True)
