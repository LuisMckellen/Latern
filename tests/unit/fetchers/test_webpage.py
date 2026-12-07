"""Webpage items by CSS selector."""
import pytest
from kit.fetch_kit import fixture

from lantern.fetchers.base import NoData
from lantern.fetchers.webpage import extract


def test_selector_items_come_back_cleaned_and_sorted() -> None:
    items = extract(fixture("page_v1.html"), "ul.posts li")
    assert len(items) == 3
    assert items == sorted(items)
    assert any(i.startswith("Cascade models for on-device inference") for i in items)
    assert any("b6119" in i for i in items)


def test_a_page_where_only_timestamps_and_counters_change_gives_the_same_items() -> None:
    assert extract(fixture("page_v1.html"), "ul.posts li") == extract(fixture("page_timestamp_only.html"), "ul.posts li")


def test_a_new_list_item_adds_exactly_one_item() -> None:
    old = extract(fixture("page_v1.html"), "ul.posts li")
    new = extract(fixture("page_new_item.html"), "ul.posts li")
    assert len(new) == len(old) + 1
    assert [i for i in new if i not in old] == [i for i in new if i.startswith("Prompt injection benchmarks")]


def test_a_version_bump_is_a_change() -> None:
    old = extract(fixture("page_v1.html"), "ul.posts li")
    new = extract(fixture("page_version_bump.html"), "ul.posts li")
    assert old != new
    assert any(i.startswith("Release b6120 notes") for i in new)


def test_keep_dates_makes_a_relative_time_visible() -> None:
    a = extract(fixture("page_v1.html"), "ul.posts li", keep_dates=True)
    b = extract(fixture("page_timestamp_only.html"), "ul.posts li", keep_dates=True)
    assert a != b


def test_script_and_style_text_is_not_an_item() -> None:
    items = extract("<div class=i>hello<script>steal()</script><style>p{}</style></div>", "div.i")
    assert items == ["hello"]


def test_a_selector_that_matches_nothing_is_no_data() -> None:
    with pytest.raises(NoData) as e:
        extract(fixture("page_v1.html"), "table.missing td")
    assert e.value.code == "no_match"


@pytest.mark.parametrize("selector", ["li[", "", "::bad", "div >", "a:nth-child("])
def test_a_selector_that_does_not_parse_is_no_data_not_a_crash(selector: str) -> None:
    with pytest.raises(NoData) as e:
        extract(fixture("page_v1.html"), selector)
    assert e.value.code == "selector_bad"


@pytest.mark.parametrize("body", ['{"a": 1}', "plain text only", "", "\x00\x01<<<>>>", "<" * 5000])
def test_a_body_that_is_not_a_page_is_no_data(body: str) -> None:
    with pytest.raises(NoData):
        extract(body, "li")


def test_a_match_with_only_blank_text_is_no_data() -> None:
    with pytest.raises(NoData) as e:
        extract("<ul><li> </li><li>‎</li></ul>", "li")
    assert e.value.code == "no_match"


def test_deeply_nested_html_does_not_crash() -> None:
    body = "<div>" * 20000 + "<li>deep</li>" + "</div>" * 20000
    assert extract(body, "li") == ["deep"]
