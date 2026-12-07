"""run_recipe: one recipe, one run. Fetch (Möwe for the network), extract, compare with the last good run, write rows, evaluate the rule."""
from pathlib import Path

import pytest
from kit.fetch_kit import ATOM, BLOG, XML, fixture, recipe, serve, world
from kit.mowe_stubs import raw

from lantern.config import load_config
from lantern.fetchers import source_url
from lantern.fetchers.run import run_recipe
from lantern.mowe.urlcheck import parse_url
from lantern.seen import ItemIndex
from lantern.store import StoreError

POSTS = {"type": "webpage", "url": f"https://{BLOG}/news", "selector": "ul.posts li"}
RSS = {"type": "rss", "url": f"https://{BLOG}/feed.xml"}
ARXIV = {"type": "arxiv", "query": "cat:cs.LG"}
GITHUB = {"type": "github_releases", "repo": "example/tool"}
JSON = "application/json"
GITHUB_TAGS = {"type": "github_tags", "repo": "example/lang"}
ALL_HOSTS = (BLOG, "export.arxiv.org", "api.github.com")


def go(w, rec, tmp_path: Path, **cfg):
    config = load_config(tmp_path)
    config.update(cfg)
    return run_recipe(rec, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=config)


def derived(w) -> list[dict]:
    """Rows that are neither a fetch ("fetched" with a page) nor a refusal: what the fetchers derived."""
    rows = [w.row(i) for i in w.ids()]
    return [r for r in rows if r["value"] is not None and w.store.get_page_body(r["id"]) is None]


def nodata(w) -> list[dict]:
    return [w.row(i) for i in w.ids() if w.row(i)["value"] is None]


# ------------------------------------------------------------------ webpage
def test_a_first_webpage_run_is_the_baseline_and_fires_nothing(tmp_path: Path) -> None:
    w = world(tmp_path)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    res = go(w, recipe(POSTS), tmp_path)
    assert res.status == "baseline" and res.fired == [] and res.code is None
    assert derived(w) == []
    assert w.store.get_page_body(res.rows[0]) == fixture("page_v1.html")


def test_a_page_where_only_a_timestamp_changed_leaves_no_derived_row_and_no_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_timestamp_only.html"))
    res = go(w, rec, tmp_path)
    assert res.status == "unchanged" and res.fired == [] and derived(w) == []


def test_a_new_list_item_is_one_plus_line_and_the_rule_fires_on_it(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_new_item.html"))
    res = go(w, rec, tmp_path)
    assert res.status == "changed"
    (row,) = derived(w)
    assert row["excerpt"] == "+ Prompt injection benchmarks, round two"
    assert [c.evidence_id for c in res.fired] == [row["id"]]
    assert res.rows[-1] == row["id"] and row["url"] == POSTS["url"]
    assert "Prompt injection benchmarks" in res.fired[0].text


def test_a_removed_item_is_one_minus_line(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_new_item.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    res = go(w, rec, tmp_path)
    assert res.status == "changed"
    assert derived(w)[0]["excerpt"] == "- Prompt injection benchmarks, round two"


def test_a_version_bump_is_a_change_not_noise(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_version_bump.html"))
    assert go(w, rec, tmp_path).status == "changed"
    ex = derived(w)[0]["excerpt"].splitlines()
    assert sorted(ex) == ["+ Release b6120 notes", "- Release b6119 notes"]


def test_a_rule_that_does_not_match_still_records_the_change_but_fires_nothing(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when='matches_topic("quantum gravity")')
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_new_item.html"))
    res = go(w, rec, tmp_path)
    assert res.status == "changed" and res.fired == [] and len(derived(w)) == 1


def test_a_matching_rule_fires(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS, when='matches_topic("prompt injection benchmarks")')
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_new_item.html"))
    assert len(go(w, rec, tmp_path).fired) == 1


def test_a_zero_match_selector_is_a_no_data_row_and_the_baseline_stays(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", "<html><body><p>site is being redesigned</p></body></html>")
    res = go(w, rec, tmp_path)
    assert res.status == "nodata" and res.code == "no_match" and res.fired == []
    (row,) = nodata(w)
    assert row["excerpt"].startswith("no_match:") and row["id"] == res.rows[-1]
    serve(w, BLOG, "/news", fixture("page_new_item.html"))
    again = go(w, rec, tmp_path)
    assert again.status == "changed"
    assert derived(w)[-1]["excerpt"] == "+ Prompt injection benchmarks, round two"  # against the old baseline, not "everything is new"


def test_a_page_that_is_not_html_is_no_data(tmp_path: Path) -> None:
    w = world(tmp_path)
    serve(w, BLOG, "/news", '{"json": true}', "application/json")
    res = go(w, recipe(POSTS), tmp_path)
    assert res.status == "nodata" and res.code in {"not_a_page", "no_match"}


def test_a_bad_selector_that_got_past_the_recipe_is_no_data_with_its_code(tmp_path: Path) -> None:
    w = world(tmp_path)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    res = go(w, recipe({**POSTS, "selector": "li["}), tmp_path)
    assert res.status == "nodata" and res.code == "selector_bad"


# ------------------------------------------------------------------ feeds
def feed_target(src: dict) -> tuple[str, str]:
    t = parse_url(source_url(src))
    return t.host, t.target


def test_rss_first_run_is_a_baseline_then_only_new_guids_are_candidates(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(RSS, when='matches_topic("causal inference")')
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    first = go(w, rec, tmp_path)
    assert first.status == "baseline" and first.fired == [] and derived(w) == []
    serve(w, BLOG, "/feed.xml", fixture("rss_v2.xml"), XML)
    res = go(w, rec, tmp_path)
    assert res.status == "new"
    rows = derived(w)
    assert [r["value"] for r in rows] == ["A third post about causal inference"]  # the edited title on a known guid is not new
    assert rows[0]["url"] == "https://blog.example.org/causal"
    assert [c.evidence_id for c in res.fired] == [rows[0]["id"]]


def test_rss_with_no_new_entry_is_unchanged(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(RSS)
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    go(w, rec, tmp_path)
    res = go(w, rec, tmp_path)
    assert res.status == "unchanged" and derived(w) == []


def test_rss_changed_rule_fires_on_a_new_entry(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(RSS, when="changed")
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    go(w, rec, tmp_path)
    serve(w, BLOG, "/feed.xml", fixture("rss_v2.xml"), XML)
    assert len(go(w, rec, tmp_path).fired) == 1


def test_arxiv_a_new_version_of_a_known_paper_is_not_new(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(ARXIV, allow=ALL_HOSTS, when='matches_topic("on device cascades")')
    host, target = feed_target(ARXIV)
    serve(w, host, target, fixture("arxiv_v1.atom"), ATOM)
    go(w, rec, tmp_path)
    serve(w, host, target, fixture("arxiv_v2.atom"), ATOM)
    res = go(w, rec, tmp_path)
    assert res.status == "new"
    assert [r["value"] for r in derived(w)] == ["On-device Cascades"]
    assert len(res.fired) == 1


def test_github_releases_only_the_new_tag_is_a_candidate(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(GITHUB, allow=ALL_HOSTS)
    host, target = feed_target(GITHUB)
    assert host == "api.github.com"
    serve(w, host, target, fixture("github_releases_v1.json"), JSON)
    go(w, rec, tmp_path)
    serve(w, host, target, fixture("github_releases_v2.json"), JSON)
    res = go(w, rec, tmp_path)
    # v1.2.3 had its notes edited (not news); the draft is skipped; the candidate is the new tag and the pre-release
    assert sorted(r["value"] for r in derived(w)) == ["Tool 1.2.4", "Tool 1.3.0 release candidate (pre-release)"]
    assert len(res.fired) == 2 and {c.url.rsplit("/", 1)[1] for c in res.fired} == {"v1.2.4", "v1.3.0-rc1"}


def test_github_tags_only_the_new_tag_is_a_candidate(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(GITHUB_TAGS, allow=ALL_HOSTS)
    host, target = feed_target(GITHUB_TAGS)
    serve(w, host, target, fixture("github_tags_v1.json"), JSON)
    assert go(w, rec, tmp_path).status == "baseline"
    serve(w, host, target, fixture("github_tags_v2.json"), JSON)
    res = go(w, rec, tmp_path)
    assert [r["value"] for r in derived(w)] == ["v3.14.2"]
    assert len(res.fired) == 1 and res.fired[0].url == "https://github.com/example/lang/releases/tag/v3.14.2"


def test_a_github_rate_limit_answer_is_a_stored_no_data_row_and_the_known_tags_survive(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(GITHUB, allow=ALL_HOSTS)
    host, target = feed_target(GITHUB)
    serve(w, host, target, fixture("github_releases_v1.json"), JSON)
    go(w, rec, tmp_path)
    w.transport.on(host, target, raw(403, b'{"message": "API rate limit exceeded for 203.0.113.9."}', {"content-type": "application/json"}))
    res = go(w, rec, tmp_path)
    assert res.status == "nodata" and res.code == "http"
    serve(w, host, target, '{"message": "API rate limit exceeded"}', JSON)  # a 200 that carries the error object
    res = go(w, rec, tmp_path)
    assert res.status == "nodata" and res.code == "api_error" and "rate limit" in res.detail
    serve(w, host, target, fixture("github_releases_v1.json"), JSON)
    assert go(w, rec, tmp_path).status == "unchanged"  # the failures did not reset what is known: no false "new" for the old tags
    assert len(nodata(w)) == 2


def test_not_a_feed_and_an_empty_feed_are_no_data_rows(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(RSS)
    serve(w, BLOG, "/feed.xml", "<html><body>hello</body></html>")
    assert go(w, rec, tmp_path).code == "not_a_feed"
    serve(w, BLOG, "/feed.xml", "<rss version='2.0'><channel><title>t</title></channel></rss>", XML)
    assert go(w, rec, tmp_path).code == "empty_feed"
    assert len(nodata(w)) == 2


def test_an_empty_feed_does_not_reset_the_known_entries(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(RSS)
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    go(w, rec, tmp_path)
    serve(w, BLOG, "/feed.xml", "<rss version='2.0'><channel><title>t</title></channel></rss>", XML)
    go(w, rec, tmp_path)
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    assert go(w, rec, tmp_path).status == "unchanged"


def test_seen_before_is_true_for_a_paper_another_recipe_already_saw(tmp_path: Path) -> None:
    w = world(tmp_path)
    one = recipe(RSS, name="one", when='matches_topic("causal inference") and not seen_before')
    two = recipe({"type": "rss", "url": f"https://{BLOG}/other.xml"}, name="two", when='matches_topic("causal inference") and not seen_before')
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    serve(w, BLOG, "/other.xml", fixture("rss_v1.xml"), XML)
    go(w, one, tmp_path)
    go(w, two, tmp_path)
    serve(w, BLOG, "/feed.xml", fixture("rss_v2.xml"), XML)
    serve(w, BLOG, "/other.xml", fixture("rss_v2.xml"), XML)
    assert len(go(w, one, tmp_path).fired) == 1
    assert go(w, two, tmp_path).fired == []  # the same post, already seen through the first recipe


# ------------------------------------------------------------------ Möwe verdicts and errors
def test_a_mowe_refusal_is_no_data_with_its_code_and_nothing_is_opened(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe({"type": "rss", "url": "http://127.0.0.1:8100/feed"}, strict=False)
    res = go(w, rec, tmp_path)
    assert res.status == "nodata" and res.code == "ip_literal" and res.fired == []
    assert w.transport.seen == [] and w.resolver.calls == []
    (row,) = w.ids()
    assert w.row(row)["value"] is None and w.row(row)["excerpt"].startswith("ip_literal:")


def test_a_host_outside_allow_is_refused_and_never_requested(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe({"type": "rss", "url": "https://other.example.net/f"}, strict=False)
    res = go(w, rec, tmp_path)
    assert res.code == "host_not_allowed" and w.transport.seen == []


def test_a_fetch_failure_is_no_data_with_its_code(tmp_path: Path) -> None:
    w = world(tmp_path)
    w.transport.on(BLOG, "/news", __import__("kit.mowe_stubs", fromlist=["raw"]).raw(500))
    res = go(w, recipe(POSTS), tmp_path)
    assert res.status == "nodata" and res.code and res.fired == []


def test_a_store_error_is_not_swallowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_new_item.html"))

    def boom(*a, **k):
        raise StoreError("database is locked")

    monkeypatch.setattr(w.store, "add_evidence", boom)
    with pytest.raises(StoreError):
        go(w, rec, tmp_path)


def test_no_run_requests_a_host_outside_allow(tmp_path: Path) -> None:
    w = world(tmp_path)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    go(w, recipe(POSTS), tmp_path)
    go(w, recipe(RSS, name="feed"), tmp_path)
    assert {s.req.host for s in w.transport.seen} == {BLOG}


def test_a_half_filled_source_that_got_past_the_lenient_loader_is_no_data(tmp_path: Path) -> None:
    w = world(tmp_path)
    res = go(w, recipe({"type": "webpage"}, strict=False), tmp_path)
    assert res.status == "nodata" and res.code == "bad_source" and w.transport.seen == []


# ------------------------------------------------------------------ file
def file_recipe(path: Path, **kw):
    return recipe({"type": "file", "path": str(path)}, allow=(), **kw)


def test_a_file_is_a_baseline_then_a_line_diff(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = tmp_path / "docs"
    root.mkdir()
    f = root / "todo.md"
    rec = file_recipe(f)
    f.write_text("alpha\nbeta\n", encoding="utf-8")
    assert go(w, rec, tmp_path, file_roots=[str(root)]).status == "baseline"
    assert go(w, rec, tmp_path, file_roots=[str(root)]).status == "unchanged"
    f.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    res = go(w, rec, tmp_path, file_roots=[str(root)])
    assert res.status == "changed" and len(res.fired) == 1
    assert derived(w)[0]["excerpt"] == "+ gamma"
    f.write_text("alpha\ngamma\n", encoding="utf-8")
    go(w, rec, tmp_path, file_roots=[str(root)])
    assert derived(w)[-1]["excerpt"] == "- beta"
    assert w.transport.seen == []


def test_a_file_outside_the_roots_or_missing_is_no_data(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = tmp_path / "docs"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("x", encoding="utf-8")
    assert go(w, file_recipe(outside), tmp_path, file_roots=[str(root)]).code == "file_outside"
    assert go(w, file_recipe(root / "nope.md"), tmp_path, file_roots=[str(root)]).code == "file_missing"
    assert len(nodata(w)) == 2


def test_a_file_run_with_no_roots_in_config_uses_the_lantern_home(tmp_path: Path) -> None:
    w = world(tmp_path)
    home = Path(load_config(tmp_path)["file_roots"][0])
    home.mkdir(parents=True, exist_ok=True)
    (home / "n.md").write_text("one\n", encoding="utf-8")
    assert go(w, file_recipe(home / "n.md"), tmp_path).status == "baseline"


# ------------------------------------------------------------------ Möwe's page cache
def test_a_cached_page_is_not_a_second_change(tmp_path: Path) -> None:
    """With the 900 s cache on, Möwe may hand back the same page again: the run says "cached" and writes nothing new."""
    w = world(tmp_path, cache_ttl=900)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    assert go(w, rec, tmp_path).status == "baseline"
    w.clock.advance(901)
    serve(w, BLOG, "/news", fixture("page_new_item.html"))
    assert go(w, rec, tmp_path).status == "changed"
    count = len(w.ids())
    w.clock.advance(10)
    res = go(w, rec, tmp_path)
    assert res.status == "cached" and res.fired == []
    assert len(w.ids()) == count and len(derived(w)) == 1


def test_a_cached_feed_does_not_repeat_its_new_entries(tmp_path: Path) -> None:
    w = world(tmp_path, cache_ttl=900)
    rec = recipe(RSS)
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    assert go(w, rec, tmp_path).status == "baseline"
    w.clock.advance(901)
    serve(w, BLOG, "/feed.xml", fixture("rss_v2.xml"), XML)
    assert go(w, rec, tmp_path).status == "new"
    count = len(w.ids())
    w.clock.advance(10)
    res = go(w, rec, tmp_path)
    assert res.status == "cached" and res.fired == [] and len(w.ids()) == count


# ------------------------------------------------------------------ the scheduler's clock and item ids
def test_run_recipe_stamps_the_rows_it_writes_with_the_given_now(tmp_path: Path) -> None:
    from lantern.store import iso
    w = world(tmp_path)
    rec = recipe(RSS, when="changed")
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    go(w, rec, tmp_path)
    serve(w, BLOG, "/feed.xml", fixture("rss_v2.xml"), XML)
    now = w.clock.now()
    res = run_recipe(rec, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=now)
    assert res.status == "new"
    assert w.row(res.rows[-1])["time"] == iso(now)
    bad = recipe({"type": "rss"}, strict=False)
    nd = run_recipe(bad, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=now)
    assert nd.status == "nodata" and w.row(nd.rows[-1])["time"] == iso(now)


def test_a_feed_candidate_carries_the_item_id_it_was_recorded_under(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(RSS, when="changed")
    serve(w, BLOG, "/feed.xml", fixture("rss_v1.xml"), XML)
    go(w, rec, tmp_path)
    serve(w, BLOG, "/feed.xml", fixture("rss_v2.xml"), XML)
    res = go(w, rec, tmp_path)
    [c] = res.fired
    assert c.item_id is not None and c.title == "A third post about causal inference"
    assert [s["evidence_id"] for s in w.store.item_sources(c.item_id)] == [c.evidence_id]


def test_a_page_candidate_has_no_item_id(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe(POSTS)
    serve(w, BLOG, "/news", fixture("page_v1.html"))
    go(w, rec, tmp_path)
    serve(w, BLOG, "/news", fixture("page_new_item.html"))
    [c] = go(w, rec, tmp_path).fired
    assert c.item_id is None
