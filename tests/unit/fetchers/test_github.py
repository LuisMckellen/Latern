"""GitHub's API answer (releases or tags, JSON) -> one entry per release or tag. The body is untrusted web data."""
import json

import pytest
from kit.fetch_kit import fixture

from lantern.fetchers.base import NoData
from lantern.fetchers.github import github_url, parse_github

REL = {"type": "github_releases", "repo": "example/tool"}
TAG = {"type": "github_tags", "repo": "example/lang"}


def test_the_urls_are_the_documented_api_with_a_small_page() -> None:
    assert github_url(REL) == "https://api.github.com/repos/example/tool/releases?per_page=5"
    assert github_url(TAG) == "https://api.github.com/repos/example/lang/tags?per_page=100"


def test_a_release_is_an_entry_keyed_by_its_tag() -> None:
    entries = parse_github(fixture("github_releases_v1.json"), REL)
    assert [e.key for e in entries] == ["release:v1.2.3", "release:v1.2.2"]
    first, second = entries
    assert first.title == "Tool 1.2.3" and first.url == "https://github.com/example/tool/releases/tag/v1.2.3"
    assert "parser" in first.text and "\n" not in first.text  # notes are one line (markdown left as written)
    assert second.title == "v1.2.2" and second.text == ""  # no name: the tag; no notes: empty


def test_a_draft_is_skipped_and_a_prerelease_says_so() -> None:
    entries = parse_github(fixture("github_releases_v2.json"), REL)
    assert [e.key for e in entries] == ["release:v1.3.0-rc1", "release:v1.2.4", "release:v1.2.3", "release:v1.2.2"]
    assert entries[0].title.endswith("(pre-release)")


def test_edited_notes_do_not_change_the_key() -> None:
    old = {e.key for e in parse_github(fixture("github_releases_v1.json"), REL)}
    new = {e.key for e in parse_github(fixture("github_releases_v2.json"), REL)}
    assert old < new and new - old == {"release:v1.3.0-rc1", "release:v1.2.4"}


def test_a_tag_is_an_entry_with_a_release_link_built_from_the_repo() -> None:
    entries = parse_github(fixture("github_tags_v2.json"), TAG)
    assert [e.key for e in entries] == ["tag:v3.14.2", "tag:v3.14.1", "tag:v3.14.0"]
    assert entries[0].title == "v3.14.2" and entries[0].url == "https://github.com/example/lang/releases/tag/v3.14.2"


def test_a_tag_name_with_a_slash_or_odd_characters_is_encoded_in_the_link() -> None:
    body = json.dumps([{"name": "rel/1.0 beta?x=1#y"}])
    (entry,) = parse_github(body, TAG)
    assert entry.url == "https://github.com/example/lang/releases/tag/rel/1.0%20beta%3Fx%3D1%23y"
    assert entry.key == "tag:rel/1.0 beta?x=1#y"


def test_rate_limit_and_other_error_answers_are_no_data_with_the_message() -> None:
    body = json.dumps({"message": "API rate limit exceeded for 203.0.113.9.", "documentation_url": "https://docs.github.com/rest"})
    with pytest.raises(NoData) as e:
        parse_github(body, REL)
    assert e.value.code == "api_error" and "rate limit" in e.value.detail


@pytest.mark.parametrize("body, code", [
    ("", "not_a_listing"), ("   ", "not_a_listing"), ("<html>nope</html>", "not_a_listing"), ("null", "not_a_listing"), ('"text"', "not_a_listing"),
    ("{}", "api_error"), ("[]", "empty_feed"), ("[1, null, [], {}]", "empty_feed"), ('[{"name": ""}]', "empty_feed"), ('[{"tag_name": 5}]', "empty_feed"),
    ("[" * 100_000, "not_a_listing"),
])
def test_anything_that_is_not_a_list_of_releases_is_no_data(body: str, code: str) -> None:
    with pytest.raises(NoData) as e:
        parse_github(body, REL)
    assert e.value.code == code


def test_a_link_off_github_is_dropped_and_control_characters_are_cleaned() -> None:
    body = json.dumps([{"tag_name": "v1‮.0\x00", "name": "Evil‮ name", "html_url": "https://evil.example.net/x", "body": "a​b\nc"},
                       {"tag_name": "v0.9", "html_url": "javascript:alert(1)"}, {"tag_name": "v0.8", "html_url": "https://github.com.evil.net/x"}])
    entries = parse_github(body, REL)
    assert [e.url for e in entries] == ["", "", ""]
    assert all(ch not in e.title + e.key + e.text for e in entries for ch in "‮​\x00\n")


def test_duplicates_are_one_entry_and_a_huge_list_is_cut() -> None:
    body = json.dumps([{"tag_name": "v1"}, {"tag_name": "v1"}] + [{"tag_name": f"t{i}"} for i in range(5000)])
    entries = parse_github(body, REL)
    assert len({e.key for e in entries}) == len(entries) <= 200
    assert entries[0].key == "release:v1"


def test_a_very_long_note_is_cut() -> None:
    (entry,) = parse_github(json.dumps([{"tag_name": "v1", "body": "word " * 5000}]), REL)
    assert len(entry.text) <= 600
