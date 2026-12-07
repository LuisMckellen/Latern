"""The model-release tags and the deadline countdown, run on hand-made fixtures and the fake clock (nothing here was recorded from a live site)."""
from pathlib import Path

import pytest
from kit.fetch_kit import recipe, world
from kit.mowe_stubs import ok
from kit.sched_kit import do_tick, pin_tz, utc  # noqa: F401  (utc is a fixture)

from lantern.brief import build_brief
from lantern.push import build_payload
from lantern.config import load_config
from lantern.fetchers import source_url
from lantern.fetchers.run import run_recipe
from lantern.mowe.urlcheck import parse_url
from lantern.recipes import Recipe, load_recipes
from lantern.seen import ItemIndex

ROOT = Path(__file__).resolve().parents[3]
FIX = ROOT / "tests" / "fixtures" / "recipes"
DAY = 86400


def shipped(name: str) -> Recipe:
    recipes, errors = load_recipes(ROOT / "recipes", strict=True)
    assert errors == {}
    return next(r for r in recipes if r.name == name)


def go(w, rec: Recipe, tmp_path: Path):
    return run_recipe(rec, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=w.clock.now())


def serve_listing(w, rec: Recipe, text: str, ctype: str = "application/json") -> None:
    t = parse_url(source_url(rec.source))
    w.transport.on(t.host, t.target, ok(text, ctype))


def listing(version: int) -> str:
    return (FIX / f"hf_v{version}.json").read_text(encoding="utf-8")


# ---------------------------------------------------------------- model tags
def test_a_new_quant_next_to_a_near_named_one_fires_for_each_file_that_fits(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped("model-releases")
    serve_listing(w, rec, listing(1))
    assert go(w, rec, tmp_path).status == "baseline"
    serve_listing(w, rec, listing(2))
    res = go(w, rec, tmp_path)
    assert res.status == "new"
    assert sorted(c.title for c in res.fired) == ["Example-7B-Q5_K_M, 5.1 GB, fits now", "Example-7B-Q6_K, 7.6 GB, fits later"]
    assert all(c.item_id is None and c.url.startswith("https://huggingface.co/") for c in res.fired)


def test_a_file_too_big_for_the_cards_is_recorded_but_never_fires(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped("model-releases")
    serve_listing(w, rec, listing(1))
    go(w, rec, tmp_path)
    serve_listing(w, rec, listing(2))
    go(w, rec, tmp_path)
    values = [w.row(i)["value"] for i in w.ids()]
    assert "Example-70B-Q4_K_M, 40.0 GB, too big" in values
    assert go(w, rec, tmp_path).fired == []  # the same listing again: nothing is new


def test_a_missing_listing_or_a_page_that_is_not_json_is_a_no_data_row(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped("model-releases")
    serve_listing(w, rec, "<html>not found</html>", "text/html")
    res = go(w, rec, tmp_path)
    assert res.status == "nodata" and res.code == "not_a_listing" and res.fired == []
    serve_listing(w, rec, "[]")
    assert go(w, rec, tmp_path).code == "no_gguf"


def test_the_first_gguf_upload_to_a_followed_repo_alerts_when_the_run_before_found_none(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped("model-releases")
    serve_listing(w, rec, "[]")
    assert go(w, rec, tmp_path).code == "no_gguf"  # a repo with no model file yet: followed, nothing to learn
    w.clock.advance(7 * DAY)
    serve_listing(w, rec, listing(1))
    res = go(w, rec, tmp_path)
    assert res.status == "new" and res.fired


def test_the_model_alert_reaches_the_brief_with_its_tag(tmp_path: Path, utc) -> None:  # noqa: F811
    w = world(tmp_path)
    rec = shipped("model-releases")
    serve_listing(w, rec, listing(1))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(DAY)
    serve_listing(w, rec, listing(2))
    do_tick(w, [rec], tmp_path)
    brief = build_brief(w.store, w.clock.now())
    assert "Example-7B-Q5_K_M, 5.1 GB, fits now (model-releases)" in brief and "too big" not in brief


def _ticked_model_recipe(w, tmp_path: Path, when: str) -> list[str]:
    base = shipped("model-releases")
    rec = recipe(base.source, name="models-size", allow=base.allow, when=when, priority=6)
    serve_listing(w, rec, listing(1))
    go(w, rec, tmp_path)
    serve_listing(w, rec, listing(2))
    return sorted(c.title for c in go(w, rec, tmp_path).fired)


def test_a_rule_can_read_the_file_size_plus_headroom_through_size_gb(tmp_path: Path) -> None:
    # Q5_K_M 5.1 + 1 = 6.1 and Q6_K 7.6 + 1 = 8.6 and 70B 40 + 1 = 41
    assert _ticked_model_recipe(world(tmp_path), tmp_path, "size_gb() < 8") == ["Example-7B-Q5_K_M, 5.1 GB, fits now"]


def test_size_gb_and_the_tag_agree_at_the_inclusive_edge(tmp_path: Path) -> None:
    w = world(tmp_path)
    base = shipped("model-releases")
    rec = recipe({**base.source, "headroom_gb": 0.9, "fits_now_gb": 8.5, "fits_later_gb": 16.0}, name="edge", allow=base.allow, when="not (size_gb() > 8.5)", priority=6)
    serve_listing(w, rec, listing(1))
    go(w, rec, tmp_path)
    serve_listing(w, rec, listing(2))
    assert sorted(c.title for c in go(w, rec, tmp_path).fired) == ["Example-7B-Q5_K_M, 5.1 GB, fits now", "Example-7B-Q6_K, 7.6 GB, fits now"]  # 7.6 + 0.9 = 8.5 is exactly the limit: "fits now", and not above 8.5


def test_a_size_rule_never_fires_for_a_thing_without_a_size(tmp_path: Path) -> None:
    from kit.sched_kit import rss_recipe, set_feed
    w = world(tmp_path)
    rec = rss_recipe("plain", when="size_gb() < 100")
    set_feed(w, ("one",))
    go(w, rec, tmp_path)
    set_feed(w, ("one", "two"))
    assert go(w, rec, tmp_path).fired == []


def _payload_of(w, alert_id: int) -> dict:
    a = w.store.get_alert(alert_id)
    return build_payload(a, w.store.get_evidence(a["evidence_id"]), "tok")


def test_the_phone_text_of_a_model_alert_carries_its_tag(tmp_path: Path, utc) -> None:  # noqa: F811
    w = world(tmp_path)
    rec = shipped("model-releases")
    serve_listing(w, rec, listing(1))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(DAY)
    serve_listing(w, rec, listing(2))
    queued = do_tick(w, [rec], tmp_path).queued
    texts = [_payload_of(w, i) for i in queued]
    assert len(texts) == 2 and all(", fits " in p["title"] for p in texts)
    assert all(p["url"].startswith("https://huggingface.co/") for p in texts)


# ---------------------------------------------------------------- deadlines
def deadlines(items: list[dict]) -> Recipe:
    return recipe({"type": "deadlines", "items": items}, name="deadlines", allow=(), when=shipped("deadlines").when, priority=4)


A = {"name": "NeurIPS", "date": "2031-01-11", "url": "https://example.org/neurips"}  # 9 days after the fake clock's first day (2031-01-02)


@pytest.mark.usefixtures("utc")
def test_a_deadline_nine_days_away_fires_once_and_says_so(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = deadlines([A, {"name": "ICLR", "date": "2031-03-01"}, {"name": "Old", "date": "2030-12-30"}])
    res = go(w, rec, tmp_path)
    assert [(c.title, c.url) for c in res.fired] == [("Deadline: NeurIPS closes in 9 days", "https://example.org/neurips")]
    again = go(w, rec, tmp_path)
    assert again.fired == [] and again.status == "unchanged"


@pytest.mark.usefixtures("utc")
def test_thirty_days_is_in_and_thirty_one_is_out_and_a_past_date_never_fires(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = deadlines([{"name": "In", "date": "2031-02-01"}, {"name": "Out", "date": "2031-02-02"}, {"name": "Past", "date": "2031-01-01"},
                     {"name": "Today", "date": "2031-01-02"}, {"name": "Next", "date": "2031-01-03"}])
    assert sorted(c.title for c in go(w, rec, tmp_path).fired) == [
        "Deadline: In closes in 30 days", "Deadline: Next closes in 1 day", "Deadline: Today closes today"]
    w.clock.advance(DAY)  # one day on, "Out" is 30 days away and fires; the others do not fire again
    assert [c.title for c in go(w, rec, tmp_path).fired] == ["Deadline: Out closes in 30 days"]


@pytest.mark.usefixtures("utc")
def test_a_moved_date_is_a_new_deadline_and_alerts_again(tmp_path: Path) -> None:
    w = world(tmp_path)
    assert len(go(w, deadlines([A]), tmp_path).fired) == 1
    moved = go(w, deadlines([{**A, "date": "2031-01-12"}]), tmp_path)
    assert [c.title for c in moved.fired] == ["Deadline: NeurIPS closes in 10 days"]


def test_the_countdown_counts_local_days_not_utc_days(tmp_path: Path) -> None:
    with pin_tz("Pacific/Auckland"):  # UTC+13 in January
        w = world(tmp_path)
        w.clock.advance(9 * 3600)  # 12:04 UTC on 2 Jan is 01:04 on 3 Jan in Auckland
        res = go(w, deadlines([{"name": "Local", "date": "2031-01-12"}]), tmp_path)
    assert [c.title for c in res.fired] == ["Deadline: Local closes in 9 days"]


@pytest.mark.usefixtures("utc")
def test_every_run_leaves_a_checked_row_so_the_every_setting_spaces_the_runs(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = deadlines([])
    assert do_tick(w, [rec], tmp_path).ran == [("deadlines", "unchanged", None)]
    assert w.row(w.ids()[-1])["value"] == "checked"
    assert do_tick(w, [rec], tmp_path).ran == []  # the checked row is the newest evidence: not due again within `every`
    w.clock.advance(DAY)
    assert do_tick(w, [rec], tmp_path).ran == [("deadlines", "unchanged", None)]


@pytest.mark.usefixtures("utc")
def test_a_deadline_alert_is_queued_and_the_brief_names_the_countdown(tmp_path: Path) -> None:
    w = world(tmp_path)
    res = do_tick(w, [deadlines([A])], tmp_path)
    assert len(res.queued) == 1
    brief = build_brief(w.store, w.clock.now())
    assert "Deadline: NeurIPS closes in 9 days (deadlines) <https://example.org/neurips>" in brief


@pytest.mark.usefixtures("utc")
def test_the_phone_text_of_a_deadline_keeps_the_countdown(tmp_path: Path) -> None:
    w = world(tmp_path)
    queued = do_tick(w, [deadlines([A])], tmp_path).queued
    p = _payload_of(w, queued[0])
    assert "closes in 9 days" in p["body"] and p["url"] == "https://example.org/neurips"


def test_a_source_that_slipped_past_the_strict_check_is_a_no_data_row_not_a_crash(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = recipe({"type": "deadlines", "items": [{"name": "X", "date": "2031-13-45"}]}, name="deadlines", allow=(), strict=False)
    res = go(w, rec, tmp_path)
    assert res.status == "nodata" and res.code == "bad_source" and res.fired == []
