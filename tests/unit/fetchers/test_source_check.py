"""Strict source validation: each type names its missing or wrong field. The lenient default stays for older callers."""
from pathlib import Path

import pytest
import yaml

from lantern.fetchers import source_url
from lantern.mowe.urlcheck import parse_url
from lantern.recipes import RecipeError, load_recipe_text, load_recipes


def text(source, allow=("blog.example.org",), **extra) -> str:
    doc = {"name": "r", "source": source, "every": "1d", "when": "changed", **extra}
    if allow is not None:
        doc["allow"] = list(allow)
    return yaml.safe_dump(doc)


def bad(source, match: str, allow=("blog.example.org",), **extra) -> None:
    with pytest.raises(RecipeError, match=match):
        load_recipe_text(text(source, allow, **extra), strict=True)


GOOD = [
    {"type": "webpage", "url": "https://blog.example.org/news", "selector": "ul li"},
    {"type": "webpage", "url": "https://blog.example.org/news", "selector": "ul li", "keep_dates": True},
    {"type": "rss", "url": "https://blog.example.org/feed.xml"},
    {"type": "arxiv", "query": "cat:cs.LG AND all:weak supervision"},
    {"type": "arxiv", "query": "cat:cs.LG", "max_results": 20},
    {"type": "github_releases", "repo": "example/tool"},
    {"type": "github_tags", "repo": "example/tool"},
]


@pytest.mark.parametrize("source", GOOD)
def test_valid_network_sources_load(source) -> None:
    allow = ("blog.example.org", "export.arxiv.org", "api.github.com")
    assert load_recipe_text(text(source, allow), strict=True).source["type"] == source["type"]


def test_file_and_command_need_no_allow_list() -> None:
    assert load_recipe_text(text({"type": "file", "path": "~/notes.md"}, None), strict=True)
    assert load_recipe_text(text({"type": "command", "argv": ["/usr/bin/git", "--version"]}, None), strict=True)


@pytest.mark.parametrize(("source", "field"), [
    ({"type": "webpage", "selector": "li"}, "source.url"),
    ({"type": "webpage", "url": "https://blog.example.org/"}, "source.selector"),
    ({"type": "rss"}, "source.url"),
    ({"type": "arxiv"}, "source.query"),
    ({"type": "github_releases"}, "source.repo"),
    ({"type": "file"}, "source.path"),
    ({"type": "command"}, "source.argv"),
])
def test_a_missing_field_is_named(source, field: str) -> None:
    bad(source, field.replace(".", r"\."), allow=("blog.example.org", "export.arxiv.org", "github.com"))


@pytest.mark.parametrize(("source", "field"), [
    ({"type": "webpage", "url": 5, "selector": "li"}, "source.url"),
    ({"type": "webpage", "url": "https://blog.example.org/", "selector": ["li"]}, "source.selector"),
    ({"type": "webpage", "url": "https://blog.example.org/", "selector": ""}, "source.selector"),
    ({"type": "webpage", "url": "https://blog.example.org/", "selector": "x" * 501}, "source.selector"),
    ({"type": "webpage", "url": "https://blog.example.org/", "selector": "li", "keep_dates": "yes"}, "source.keep_dates"),
    ({"type": "rss", "url": ["https://blog.example.org/"]}, "source.url"),
    ({"type": "arxiv", "query": 7}, "source.query"),
    ({"type": "arxiv", "query": "cat:cs.LG", "max_results": 0}, "source.max_results"),
    ({"type": "arxiv", "query": "cat:cs.LG", "max_results": 101}, "source.max_results"),
    ({"type": "arxiv", "query": "cat:cs.LG", "max_results": True}, "source.max_results"),
    ({"type": "github_releases", "repo": 5}, "source.repo"),
    ({"type": "github_releases", "repo": "no-slash"}, "source.repo"),
    ({"type": "github_releases", "repo": "a/b/c"}, "source.repo"),
    ({"type": "github_releases", "repo": "../x"}, "source.repo"),
    ({"type": "github_releases", "repo": "a/.."}, "source.repo"),
    ({"type": "github_tags"}, "source.repo"),
    ({"type": "github_tags", "repo": "a/b/c"}, "source.repo"),
    ({"type": "github_tags", "repo": "a/b", "per_page": 100}, "source.per_page"),
    ({"type": "github_releases", "repo": "a b/c"}, "source.repo"),
    ({"type": "file", "path": 5}, "source.path"),
    ({"type": "file", "path": ""}, "source.path"),
    ({"type": "file", "path": "a\x00b"}, "source.path"),
    ({"type": "command", "argv": "git --version"}, "source.argv"),
    ({"type": "command", "argv": []}, "source.argv"),
    ({"type": "command", "argv": ["/usr/bin/git", 5]}, "source.argv"),
    ({"type": "command", "argv": ["git", "--version"]}, "source.argv"),
    ({"type": "command", "argv": ["/usr/bin/git"] + ["x"] * 20}, "source.argv"),
    ({"type": "command", "argv": ["/usr/bin/git", "a\x00b"]}, "source.argv"),
])
def test_a_wrong_value_is_named(source, field: str) -> None:
    bad(source, field.replace(".", r"\."), allow=("blog.example.org", "export.arxiv.org", "github.com"))


def test_an_unknown_source_key_is_refused_in_strict_mode() -> None:
    bad({"type": "rss", "url": "https://blog.example.org/f", "selector": "li"}, r"source\.selector")
    bad({"type": "file", "path": "a", "url": "https://blog.example.org/"}, r"source\.url")


def test_a_network_source_needs_an_allow_list() -> None:
    for source in ({"type": "rss", "url": "https://blog.example.org/f"}, {"type": "webpage", "url": "https://blog.example.org/", "selector": "li"},
                   {"type": "arxiv", "query": "cat:cs.LG"}, {"type": "github_releases", "repo": "a/b"}, {"type": "github_tags", "repo": "a/b"}):
        bad(source, "allow", allow=None)
        bad(source, "allow", allow=())


def test_the_url_must_be_on_the_allow_list_and_be_a_fetchable_url() -> None:
    bad({"type": "rss", "url": "https://other.example.net/f"}, r"source\.url.*other\.example\.net")
    bad({"type": "rss", "url": "ftp://blog.example.org/f"}, r"source\.url")
    bad({"type": "rss", "url": "http://127.0.0.1:8100/f"}, r"source\.url")
    bad({"type": "rss", "url": "http://blog.example.org:8080/f"}, r"source\.url")
    bad({"type": "arxiv", "query": "cat:cs.LG"}, r"source\.type.*export\.arxiv\.org|export\.arxiv\.org")
    bad({"type": "github_releases", "repo": "a/b"}, r"api\.github\.com")
    bad({"type": "github_tags", "repo": "a/b"}, r"api\.github\.com")
    bad({"type": "github_releases", "repo": "a/b"}, r"api\.github\.com", allow=("github.com",))  # the old site is not the api host


def test_the_lenient_default_still_accepts_a_half_filled_source() -> None:
    assert load_recipe_text(text({"type": "webpage"}, None)).source == {"type": "webpage"}


def test_load_recipes_strict_reports_the_bad_file_and_keeps_the_good_one(tmp_path: Path) -> None:
    (tmp_path / "good.yaml").write_text(text({"type": "rss", "url": "https://blog.example.org/f"}, name="good") if False else yaml.safe_dump(
        {"name": "good", "source": {"type": "rss", "url": "https://blog.example.org/f"}, "every": "1d", "when": "changed", "allow": ["blog.example.org"]}))
    (tmp_path / "half.yaml").write_text(yaml.safe_dump({"name": "half", "source": {"type": "webpage"}, "every": "1d", "when": "changed"}))
    ok, errors = load_recipes(tmp_path, strict=True)
    assert [r.name for r in ok] == ["good"]
    assert "source" in errors["half.yaml"]
    lenient, lenient_errors = load_recipes(tmp_path)
    assert sorted(r.name for r in lenient) == ["good", "half"] and not lenient_errors


def test_source_url_for_github_and_arxiv_is_a_clean_fetchable_url() -> None:
    g = source_url({"type": "github_releases", "repo": "example/tool"})
    assert g == "https://api.github.com/repos/example/tool/releases?per_page=5"
    assert source_url({"type": "github_tags", "repo": "example/tool"}) == "https://api.github.com/repos/example/tool/tags?per_page=100"
    a = source_url({"type": "arxiv", "query": "cat:cs.LG AND all:weak supervision", "max_results": 20})
    assert a.startswith("https://export.arxiv.org/api/query?search_query=")
    assert " " not in a and "max_results=20" in a and "sortBy=submittedDate" in a
    assert parse_url(a).host == "export.arxiv.org"
    assert source_url({"type": "arxiv", "query": "cat:cs.LG"}).count("max_results=50") == 1
    assert source_url({"type": "rss", "url": "https://blog.example.org/f"}) == "https://blog.example.org/f"


def test_an_arxiv_query_cannot_add_parameters() -> None:
    url = source_url({"type": "arxiv", "query": "x&max_results=9999&id_list=1"})
    assert url.count("max_results=") == 1 and "&id_list" not in url


# ------------------------------------------------------------------ config keys
from lantern.config import ConfigError, load_config


def test_config_defaults_for_the_local_fetchers(tmp_path: Path) -> None:
    cfg = load_config(tmp_path)
    assert cfg["commands"] == [] and cfg["file_roots"] == [str(tmp_path)]


def test_config_accepts_commands_and_file_roots(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("commands:\n  - [/usr/bin/git, --version]\nfile_roots:\n  - ~/notes\n  - /srv/data\n")
    cfg = load_config(tmp_path)
    assert cfg["commands"] == [["/usr/bin/git", "--version"]] and cfg["file_roots"] == ["~/notes", "/srv/data"]


@pytest.mark.parametrize("body", [
    "commands: git\n", "commands: [git]\n", "commands: [[]]\n", "commands: [[git, --version]]\n", "commands: [[/usr/bin/git, 5]]\n",
    "commands: [[/usr/bin/git, \"a\\0b\"]]\n", "commands: [[/usr/bin/git]," + ",".join(["[/usr/bin/git]"] * 60) + "]\n",
    "file_roots: ~/notes\n", "file_roots: [5]\n", "file_roots: ['']\n", "file_roots: [notes]\n", "file_roots: [a, b, c, d, e, f, g, h, i, j, k, l, m, n, o, p, q, r, s, t, u]\n",
    "commands: null\n", "file_roots: null\n",
])
def test_bad_fetcher_config_is_a_clear_error(tmp_path: Path, body: str) -> None:
    (tmp_path / "config.yaml").write_text(body)
    with pytest.raises(ConfigError, match="commands|file_roots"):
        load_config(tmp_path)


def test_an_unknown_config_key_is_still_an_error(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("command: []\n")
    with pytest.raises(ConfigError, match="unknown key"):
        load_config(tmp_path)
