"""A webpage source with `index: true`: every NEW line is its own item (own row, own link, own place in the seen index), so a post and its arXiv paper
are one item. Without the key a page stays one diff per change (the older tests in test_run.py)."""
from pathlib import Path

import pytest
from kit.fetch_kit import ATOM, BLOG, recipe, serve, world
from kit.mowe_stubs import ok

from lantern.config import load_config
from lantern.fetchers.base import NoData
from lantern.fetchers.run import run_recipe
from lantern.fetchers.source import check_fields
from lantern.fetchers.webpage import extract_links
from lantern.seen import ItemIndex

URL = f"https://{BLOG}/news"
POSTS = {"type": "webpage", "url": URL, "selector": "ul.posts li", "index": True}


def go(w, rec, tmp_path: Path):
    return run_recipe(rec, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=w.clock.now())


def page(*lines: tuple[str, str]) -> str:
    """A news list: (title, href) per post."""
    return "<html><body><ul class='posts'>" + "".join(f"<li><a href='{h}'>{t}</a> <span>posted 2 hours ago</span></li>" for t, h in lines) + "</ul></body></html>"


def serve_page(w, *lines: tuple[str, str]) -> None:
    serve(w, BLOG, "/news", page(*lines))


A, B, C = ("Cascade models for on-device inference", "/p/3"), ("Weak supervision at scale", "/p/2"), ("Prompt injection benchmarks, round two", "/p/4")


# ---- the links
def test_the_link_of_a_line_is_the_href_of_its_own_anchor_or_the_first_one_inside_resolved_against_the_page() -> None:
    body = ("<ul class='posts'><li><a href='/p/3'>Cascade models for on-device inference</a></li>"
            "<li><span><a href='https://other.example.net/x?y=1#z'>Weak supervision at scale</a></span> <a href='/second'>more</a></li></ul>")
    got = extract_links(body, "ul.posts li", URL)
    assert got == {"Cascade models for on-device inference": f"https://{BLOG}/p/3", "Weak supervision at scale more": "https://other.example.net/x?y=1#z"}
    assert extract_links("<a href='/p/9'>Post nine</a>", "a", URL) == {"Post nine": f"https://{BLOG}/p/9"}


@pytest.mark.parametrize("href", ["javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "ftp://example.org/x", "mailto:a@b.c", "//", "https://user:pw@evil.example/x",
                                  "https://" + "a" * 3000 + ".example/", "", "   ", "http://[::1"])
def test_a_link_that_is_not_a_plain_http_page_is_no_link(href: str) -> None:
    assert extract_links(f"<li><a href=\"{href}\">Some post title</a></li>", "li", URL) == {"Some post title": ""}


def test_a_line_with_no_anchor_has_no_link_and_a_page_with_no_match_is_no_data() -> None:
    assert extract_links("<li>Plain text post</li>", "li", URL) == {"Plain text post": ""}
    with pytest.raises(NoData):
        extract_links("<p>x</p>", "li", URL)


# ---- the source check
def test_the_index_key_is_true_or_false_and_only_for_a_webpage() -> None:
    assert check_fields(POSTS) is None and check_fields({**POSTS, "index": False}) is None
    assert "source.index" in (check_fields({**POSTS, "index": "yes"}) or "")
    assert "source.index" in (check_fields({"type": "rss", "url": URL, "index": True}) or "")


# ---- the run
def test_the_first_run_learns_every_line_into_the_index_and_fires_nothing(tmp_path: Path) -> None:
    w = world(tmp_path)
    serve_page(w, A, B)
    res = go(w, recipe(POSTS, when="not seen_before"), tmp_path)
    assert res.status == "baseline" and res.fired == []
    assert ItemIndex(w.store).lookup("Weak supervision at scale", "") is not None


def test_a_new_line_is_its_own_row_with_its_own_link_and_an_item(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="not seen_before")
    serve_page(w, A, B)
    go(w, rec, tmp_path)
    serve_page(w, C, A, B)
    res = go(w, rec, tmp_path)
    [c] = res.fired
    row = w.row(c.evidence_id)
    assert res.status == "changed" and c.title == "Prompt injection benchmarks, round two" and c.item_id is not None
    assert row["value"] == c.title and row["excerpt"] == "+ Prompt injection benchmarks, round two" and row["url"] == f"https://{BLOG}/p/4"
    assert c.url == row["url"] and [s["evidence_id"] for s in w.store.item_sources(c.item_id)] == [c.evidence_id]


def test_two_new_lines_are_two_rows_and_two_candidates(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="changed")
    serve_page(w, A)
    go(w, rec, tmp_path)
    serve_page(w, A, B, C)
    res = go(w, rec, tmp_path)
    assert sorted(c.title for c in res.fired) == ["Prompt injection benchmarks, round two", "Weak supervision at scale"]
    assert len({c.item_id for c in res.fired}) == 2 and len(res.rows) == 3  # the fetch + one row per line


def test_a_line_without_a_link_is_recorded_on_the_page_url(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="changed")
    serve(w, BLOG, "/news", "<ul class='posts'><li>First post</li></ul>")
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", "<ul class='posts'><li>First post</li><li>Second post</li></ul>")
    [c] = go(w, rec, tmp_path).fired
    assert c.url == URL and w.row(c.evidence_id)["url"] == URL


def test_a_hostile_link_never_reaches_a_row(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="changed")
    serve_page(w, A)
    go(w, rec, tmp_path)
    serve_page(w, A, ("Evil post", "javascript:alert(1)"), ("Cred post", "https://user:pw@evil.example/x"))
    res = go(w, rec, tmp_path)
    assert {c.url for c in res.fired} == {URL}
    assert all("pw" not in (w.row(i)["url"] or "") for i in w.ids())


def test_a_removed_line_or_a_changed_timestamp_is_no_row_and_no_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="changed")
    serve_page(w, A, B)
    go(w, rec, tmp_path)
    serve_page(w, A)
    res = go(w, rec, tmp_path)
    assert res.status == "unchanged" and res.fired == []
    serve(w, BLOG, "/news", page(A).replace("2 hours ago", "5 days ago"))
    assert go(w, rec, tmp_path).fired == []
    assert all(w.row(i)["value"] in (None, "fetched") or w.store.get_page_body(i) is not None for i in w.ids())


def test_a_cached_page_does_not_alert_twice(tmp_path: Path) -> None:
    w = world(tmp_path, cache_ttl=3600)
    rec = recipe(POSTS, when="changed")
    serve_page(w, A)
    go(w, rec, tmp_path)
    w.clock.t += 4000  # past the cache, so the second pass really fetches
    serve_page(w, A, B)
    assert len(go(w, rec, tmp_path).fired) == 1
    assert go(w, rec, tmp_path).status == "cached"  # the same fetch again: handled already, nothing alerts twice


def test_a_page_that_stops_reading_keeps_the_known_lines(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="changed")
    serve_page(w, A, B)
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", "<p>maintenance</p>")
    assert go(w, rec, tmp_path).code == "no_match"
    serve_page(w, A, B, C)
    assert [c.title for c in go(w, rec, tmp_path).fired] == ["Prompt injection benchmarks, round two"]


# ---- one item from a page and a feed
RADAR_ATOM = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>q</title><id>q</id><updated>2031-01-02T00:00:00Z</updated>'
              '<entry><id>http://arxiv.org/abs/2701.00042v1</id><title>Prompt injection benchmarks, round two</title><updated>2031-01-02T00:00:00Z</updated>'
              '<summary>x</summary><link href="http://arxiv.org/abs/2701.00042v1"/></entry></feed>')


RADAR_URL = "/api/query?search_query=cat%3Acs.CR&max_results=50&sortBy=submittedDate&sortOrder=descending"
OTHER_ATOM = (RADAR_ATOM.replace("2701.00042", "2701.00001").replace("Prompt injection benchmarks, round two", "Gradient noise in small batches"))  # a first radar run needs one entry to learn


def radar(w, text: str, when: str):
    w.transport.on("export.arxiv.org", RADAR_URL, ok(text, ATOM))
    return recipe({"type": "arxiv", "query": "cat:cs.CR"}, name="radar", allow=("export.arxiv.org",), when=when)


def test_a_post_the_radar_already_saw_is_seen_before_and_the_page_does_not_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="not seen_before")
    go(w, radar(w, OTHER_ATOM, "changed"), tmp_path)
    serve_page(w, A)
    go(w, rec, tmp_path)
    assert len(go(w, radar(w, RADAR_ATOM, "changed"), tmp_path).fired) == 1  # the paper is new to the index
    serve_page(w, C, A)
    res = go(w, rec, tmp_path)
    assert res.status == "changed" and res.fired == []  # the post is the same item as the paper: seen before
    item = ItemIndex(w.store).lookup("Prompt injection benchmarks, round two", "")
    assert item is not None and len(w.store.item_sources(item)) == 2


def test_a_post_first_and_its_paper_later_are_one_item_with_two_sources(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when="not seen_before")
    go(w, radar(w, OTHER_ATOM, "not seen_before"), tmp_path)
    serve_page(w, A)
    go(w, rec, tmp_path)
    serve_page(w, C, A)
    [post] = go(w, rec, tmp_path).fired
    assert go(w, radar(w, RADAR_ATOM, "not seen_before"), tmp_path).fired == []  # seen before: the page has it
    item = ItemIndex(w.store).lookup("Prompt injection benchmarks, round two", "")
    assert item is not None and item == post.item_id and {s["source"] for s in w.store.item_sources(item)} == {"watch", "radar"}
