"""Finding 15 of the chat-A code review: a huge `every:` is a recipe error, not a store crash."""
import pytest

from lantern.recipes import RecipeError, load_recipe_text


@pytest.mark.parametrize("every", ["99999999999999999w", "99999999999999999d", "20000w"])
def test_r15_a_huge_every_is_refused_with_the_field_name(every):
    with pytest.raises(RecipeError, match="every"):
        load_recipe_text(f"name: a\nsource: {{type: webpage}}\nevery: {every}\nwhen: changed\n")


def test_r15_a_long_but_sane_every_is_fine():
    assert load_recipe_text("name: a\nsource: {type: webpage}\nevery: 52w\nwhen: changed\n").every_seconds == 52 * 604800
