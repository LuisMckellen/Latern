import pytest

from lantern.recipes import Recipe, RecipeError, load_recipe_text, load_recipes

GOOD = """
name: model-releases
source: { type: webpage, url: "https://example.org/models", extract: "title" }
every: 1d
when: 'changed and not seen_before'
priority: 3
judge: null
push_above: 0.7
"""


def test_a_good_recipe_loads_with_parsed_rule_and_seconds():
    r = load_recipe_text(GOOD)
    assert isinstance(r, Recipe)
    assert (r.name, r.every_seconds, r.priority, r.source["type"]) == ("model-releases", 86400, 3, "webpage")
    assert r.rule is not None and r.when == "changed and not seen_before"


@pytest.mark.parametrize("every, secs", [("30m", 1800), ("6h", 21600), ("1d", 86400), ("1w", 604800)])
def test_every_units(every, secs):
    assert load_recipe_text(GOOD.replace("every: 1d", f"every: {every}")).every_seconds == secs


def test_defaults_when_optional_fields_are_missing():
    r = load_recipe_text("name: a\nsource: {type: rss, url: 'https://e.org/f'}\nevery: 1h\nwhen: changed\n")
    assert r.priority == 5 and r.push_above is None and r.judge is None


@pytest.mark.parametrize("text, field", [
    ("", "document"),
    ("- a\n- b\n", "document"),
    ("name: A_b\nsource: {type: rss}\nevery: 1d\nwhen: changed\n", "name"),
    ("name: ../x\nsource: {type: rss}\nevery: 1d\nwhen: changed\n", "name"),
    ("name: ''\nsource: {type: rss}\nevery: 1d\nwhen: changed\n", "name"),
    ("name: 5\nsource: {type: rss}\nevery: 1d\nwhen: changed\n", "name"),
    ("name: a\nsource: [1]\nevery: 1d\nwhen: changed\n", "source"),
    ("name: a\nsource: {type: ftp}\nevery: 1d\nwhen: changed\n", "source.type"),
    ("name: a\nsource: {url: x}\nevery: 1d\nwhen: changed\n", "source.type"),
    ("name: a\nsource: {type: rss}\nevery: 5\nwhen: changed\n", "every"),
    ("name: a\nsource: {type: rss}\nevery: 0d\nwhen: changed\n", "every"),
    ("name: a\nsource: {type: rss}\nevery: 1d\n", "when"),
    ("name: a\nsource: {type: rss}\nevery: 1d\nwhen: 'value <'\n", "when"),
    ("name: a\nsource: {type: rss}\nevery: 1d\nwhen: changed\npriority: high\n", "priority"),
    ("name: a\nsource: {type: rss}\nevery: 1d\nwhen: changed\npriority: 0\n", "priority"),
    ("name: a\nsource: {type: rss}\nevery: 1d\nwhen: changed\npush_above: 1.5\n", "push_above"),
    ("name: a\nsource: {type: rss}\nevery: 1d\nwhen: changed\nwhen2: x\n", "when2"),
    ("name: a\nsource: {type: rss}\nevery: 1d\nwhen: changed\njudge: gpt\n", "judge"),
])
def test_bad_recipes_name_the_field(text, field):
    with pytest.raises(RecipeError) as e:
        load_recipe_text(text)
    assert field in str(e.value)


def test_duplicate_yaml_keys_are_an_error_naming_the_key():
    with pytest.raises(RecipeError, match="duplicate key 'every'"):
        load_recipe_text(GOOD + "every: 2d\n")


def test_yaml_that_builds_python_objects_is_refused():
    with pytest.raises(RecipeError):
        load_recipe_text("name: !!python/object/apply:os.system ['true']\n")


def test_malformed_yaml_is_a_recipe_error_not_a_yaml_error():
    with pytest.raises(RecipeError):
        load_recipe_text("name: [unclosed\n")


def test_load_recipes_reads_a_folder_and_reports_each_bad_file(tmp_path):
    (tmp_path / "good.yaml").write_text(GOOD)
    (tmp_path / "bad.yaml").write_text("name: A\n")
    (tmp_path / "notes.txt").write_text("ignored")
    ok, errors = load_recipes(tmp_path)
    assert [r.name for r in ok] == ["model-releases"]
    assert list(errors) == ["bad.yaml"] and "name" in errors["bad.yaml"]


def test_load_recipes_empty_or_missing_folder(tmp_path):
    assert load_recipes(tmp_path) == ([], {})
    assert load_recipes(tmp_path / "nope") == ([], {})


def test_two_files_with_one_recipe_name_is_an_error(tmp_path):
    (tmp_path / "a.yaml").write_text(GOOD)
    (tmp_path / "b.yaml").write_text(GOOD)
    ok, errors = load_recipes(tmp_path)
    assert [r.name for r in ok] == ["model-releases"] and "b.yaml" in errors and "duplicate recipe name" in errors["b.yaml"]


ALLOW_BASE = "name: a\nsource: {type: webpage, url: 'https://www.example.org/x'}\nevery: 1d\nwhen: changed\n"


def test_allow_defaults_to_empty_and_is_lowercased():
    assert load_recipe_text(ALLOW_BASE).allow == ()
    r = load_recipe_text(ALLOW_BASE + "allow: [WWW.Example.org, '*.arxiv.org']\n")
    assert r.allow == ("www.example.org", "*.arxiv.org")


@pytest.mark.parametrize("value", ["www.example.org", "[1.2.3.4]", "['*.org']", "['*']", "[7]", "['a b.example.org']",
                                   "['http://www.example.org']", "['www.example.org:8080']", "[null]"])
def test_bad_allow_is_an_error_naming_the_field(value):
    with pytest.raises(RecipeError, match="allow"):
        load_recipe_text(ALLOW_BASE + f"allow: {value}\n")


def test_too_long_allow_list_is_refused():
    hosts = ", ".join(f"h{i}.example.org" for i in range(51))
    with pytest.raises(RecipeError, match="allow"):
        load_recipe_text(ALLOW_BASE + f"allow: [{hosts}]\n")


@pytest.mark.parametrize("suffix", ["github.io", "co.uk", "herokuapp.com"])
def test_allow_star_on_a_public_suffix_is_an_error_naming_the_suffix(suffix):
    with pytest.raises(RecipeError, match=rf"allow\[0\].*{suffix}"):
        load_recipe_text(ALLOW_BASE + f"allow: ['*.{suffix}']\n")


def test_allow_star_on_a_registered_name_loads():
    r = load_recipe_text(ALLOW_BASE + "allow: ['*.example.co.uk', '*.alice.github.io']\n")
    assert r.allow == ("*.example.co.uk", "*.alice.github.io")
