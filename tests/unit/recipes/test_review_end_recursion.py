"""End-phase security review L1: a recipe or config nested thousands deep is one refused file, not a crash that stops every recipe."""
from pathlib import Path

import pytest

from lantern.config import ConfigError, load_config
from lantern.recipes import RecipeError, load_recipe_text, load_recipes

DEEP = "foo: " + "[" * 5000 + "]" * 5000 + "\n"
GOOD = "name: good\nsource: {type: rss, url: 'https://e.org/f'}\nevery: 1h\nwhen: changed\nallow: [e.org]\n"


def test_a_deep_recipe_text_is_a_recipe_error() -> None:
    with pytest.raises(RecipeError):
        load_recipe_text("name: bad\n" + DEEP)


def test_a_deep_recipe_file_is_listed_in_errors_and_the_good_one_loads(tmp_path: Path) -> None:
    (tmp_path / "bad.yaml").write_text("name: bad\n" + DEEP, encoding="utf-8")
    (tmp_path / "good.yaml").write_text(GOOD, encoding="utf-8")
    ok, errors = load_recipes(tmp_path)
    assert [r.name for r in ok] == ["good"] and list(errors) == ["bad.yaml"]


def test_a_deep_config_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(DEEP, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(tmp_path)
