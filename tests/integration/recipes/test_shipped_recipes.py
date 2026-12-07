"""The recipes that ship in `recipes/`: each loads strictly, each runs against hand-made fixtures (never a live site), the cap order holds.
The fixtures are hand-made: none was recorded from the sites named in the recipes, and no shipped url has been checked live."""
from pathlib import Path

import pytest
from kit.fetch_kit import ATOM, XML, world
from kit.mowe_stubs import ok
from kit.sched_kit import do_tick, utc  # noqa: F401  (utc is a fixture)

from lantern.brief import build_brief
from lantern.config import load_config
from lantern.fetchers import source_url
from lantern.fetchers.run import run_recipe
from lantern.mowe.urlcheck import parse_url
from lantern.push import build_payload
from lantern.recipes import Recipe, load_recipes
from lantern.rules import MAX_LEN
from lantern.seen import ItemIndex

ROOT = Path(__file__).resolve().parents[3]
FIX = ROOT / "tests" / "fixtures" / "recipes"
DAY = 86400

LABS = {"deepmind": ("deepmind_v1.xml", "deepmind_v2.xml"), "openai": ("openai_v1.xml", "openai_v2.xml")}
FEEDS = {**LABS, "paper-radar": ("radar_v1.atom", "radar_v2.atom"), "ai-security-news": ("security_v1.atom", "security_v2.atom")}
# repo -> (old tag, new tag): different tags per repo, as in real life
UPDATES = {
    "update-claude-code": ("anthropics/claude-code", "v2.0.60", "v2.0.61"),
    "update-llama-cpp": ("ggml-org/llama.cpp", "b7001", "b7040"),
    "update-stable-diffusion-cpp": ("leejet/stable-diffusion.cpp", "master-4a1b2c", "master-9d8e7f"),
    "update-rclone": ("rclone/rclone", "v1.72.0", "v1.73.0"),
    "update-tauri": ("tauri-apps/tauri", "tauri-v2.9.0", "tauri-v2.10.0"),
    "update-rust": ("rust-lang/rust", "1.91.0", "1.92.0"),
    "update-python": ("python/cpython", "v3.14.1", "v3.14.2"),
}
NEW_TITLE = {"anthropic": "Classifier-based jailbreak defences", "deepmind": "Planning with long contexts", "openai": "Evaluating agents on long tasks", "ai-security-news": "A new attack on tool-using agents"}
TOPIC_PAPERS = {"Label Models under Correlated Rules", "Agents That Browse: A Study", "Learning a Label Model Without Gold Labels", "Small Cascades for Phones"}


def shipped() -> dict[str, Recipe]:
    recipes, errors = load_recipes(ROOT / "recipes", strict=True)
    assert errors == {}
    return {r.name: r for r in recipes}


def text_of(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def feed_text(name: str, version: int) -> tuple[str, str]:
    """(fixture text, content type) of a recipe's feed, version 1 or 2."""
    if name == "model-releases":
        return text_of(f"hf_v{version}.json"), "application/json"
    if name in UPDATES:
        repo, old, new = UPDATES[name]
        stem = "update_tags" if name == "update-python" else "update"  # python/cpython has tags, not releases
        raw = text_of(f"{stem}_v{version}.json")
        return raw.replace("{repo}", repo).replace("{tag_old}", old).replace("{tag_new}", new), "application/json"
    if name in PAGES:
        return text_of(PAGES[name][version - 1]), "text/html"
    file = FEEDS[name][version - 1]
    return text_of(file), ATOM if file.endswith(".atom") else XML


def serve_feed(w, rec: Recipe, text: str, ctype: str) -> None:
    t = parse_url(source_url(rec.source))
    w.transport.on(t.host, t.target, ok(text, ctype))


def go(w, rec: Recipe, tmp_path: Path):
    return run_recipe(rec, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=w.clock.now())


LOCAL_ONLY = ("deadlines",)  # no network, so no allow list
PAGES = {"anthropic": ("anthropic_v1.html", "anthropic_v2.html")}  # a news page, not a feed: one alert per new post
ALL = sorted([*FEEDS, *PAGES, *UPDATES, "model-releases", *LOCAL_ONLY])
FETCHED = [n for n in ALL if n not in LOCAL_ONLY]


# ---- the shipped files
def test_every_shipped_recipe_loads_strictly_and_nothing_is_missing() -> None:
    assert sorted(shipped()) == ALL


def test_a_broken_recipe_in_the_folder_is_named_not_swallowed(tmp_path: Path) -> None:
    (tmp_path / "bad.yaml").write_text("name: bad\nsource: {type: rss, url: 'https://e.org/f'}\nevery: 1d\nwhen: changed\nwhen2: x\n", encoding="utf-8")
    ok, errors = load_recipes(tmp_path, strict=True)
    assert ok == [] and "when2" in errors["bad.yaml"]


def test_the_cap_order_is_in_the_priorities() -> None:
    p = {n: r.priority for n, r in shipped().items()}
    updates = {p[n] for n in UPDATES}
    assert len(updates) == 1
    assert (p["anthropic"] > p["deepmind"] > p["openai"] > p["paper-radar"] > p["model-releases"] > p["ai-security-news"] > p["deadlines"] > updates.pop())
    assert p["anthropic"] == 10 and p["deadlines"] > 3  # 10 is Anthropic's; 3 is the README audit's (`lantern audit`)


def test_paper_radar_stays_inside_the_rule_and_query_limits() -> None:
    r = shipped()["paper-radar"]
    assert len(r.when) <= MAX_LEN and len(r.source["query"]) <= 500
    for cat in ("cs.LG", "cs.CR", "stat.ML", "math.ST"):
        assert f"cat:{cat}" in r.source["query"]


def test_the_topic_lists_name_both_forms_of_a_plural_topic() -> None:
    when = shipped()["paper-radar"].when
    for topic in ("weak supervision", "label model", "label models", "prompt injection", "jailbreak", "jailbreaks", "poisoning", "cascade", "cascades",
                  "on device", "causal inference"):
        assert f'matches_topic("{topic}")' in when


def test_no_shipped_recipe_has_a_judge_and_every_one_has_an_allow_list() -> None:
    for r in shipped().values():
        assert r.judge is None
        assert bool(r.allow) == (r.name not in LOCAL_ONLY)


# ---- one fixture run per recipe
@pytest.mark.parametrize("name", FETCHED)
def test_fixture_run_first_run_is_a_baseline_then_nothing_new_then_a_new_entry_fires(name: str, tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped()[name]
    serve_feed(w, rec, *feed_text(name, 1))
    first = go(w, rec, tmp_path)
    assert first.status == "baseline" and first.fired == []
    assert go(w, rec, tmp_path).status == "unchanged"
    serve_feed(w, rec, *feed_text(name, 2))
    res = go(w, rec, tmp_path)
    assert res.status == ("changed" if name in PAGES else "new") and len(res.fired) >= 1


@pytest.mark.parametrize("name", sorted([*LABS, *PAGES, "ai-security-news", *UPDATES]))
def test_fixture_run_a_feed_recipe_fires_exactly_on_the_new_entry(name: str, tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped()[name]
    serve_feed(w, rec, *feed_text(name, 1))
    go(w, rec, tmp_path)
    serve_feed(w, rec, *feed_text(name, 2))
    res = go(w, rec, tmp_path)
    assert len(res.fired) == 1
    new_title = UPDATES[name][2] if name in UPDATES else NEW_TITLE[name]
    assert res.fired[0].title == new_title and res.fired[0].url.startswith("https://")


def test_fixture_run_paper_radar_fires_on_the_topics_only(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped()["paper-radar"]
    serve_feed(w, rec, *feed_text("paper-radar", 1))
    go(w, rec, tmp_path)
    serve_feed(w, rec, *feed_text("paper-radar", 2))
    res = go(w, rec, tmp_path)
    fired = {c.title for c in res.fired}
    assert fired == TOPIC_PAPERS
    assert "Sparse Attention Kernels" not in fired  # off topic: kept as evidence, no candidate
    assert "Sparse Attention Kernels" in {w.row(i)["value"] for i in w.ids()}


def test_fixture_run_paper_radar_does_not_fire_on_the_baseline_even_when_it_matches(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped()["paper-radar"]
    serve_feed(w, rec, *feed_text("paper-radar", 2))  # a feed full of matching papers on the very first run
    assert go(w, rec, tmp_path).fired == []


def test_fixture_run_a_feed_that_is_not_a_feed_is_a_no_data_row_not_a_made_up_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped()["deepmind"]
    serve_feed(w, rec, "<html><body>blocked</body></html>", "text/html")
    res = go(w, rec, tmp_path)
    assert res.code == "not_a_feed" and res.fired == []


@pytest.mark.usefixtures("utc")
def test_the_anthropic_alert_shows_the_post_title_and_its_own_link_in_the_brief_and_on_the_phone(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = shipped()["anthropic"]
    serve_feed(w, rec, *feed_text("anthropic", 1))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(DAY)
    serve_feed(w, rec, *feed_text("anthropic", 2))
    [alert_id] = do_tick(w, [rec], tmp_path).queued
    brief = build_brief(w.store, w.clock.now())
    assert "Classifier-based jailbreak defences (anthropic) <https://www.anthropic.com/news/classifier-jailbreak-defences>" in brief
    a = w.store.get_alert(alert_id)
    assert a is not None
    ev = w.store.get_evidence(a["evidence_id"])
    assert ev is not None
    payload = build_payload(a, ev, "tok")
    assert payload["title"] == "Classifier-based jailbreak defences"


# ---- one item from two sources, and the cap order of a whole day
@pytest.mark.usefixtures("utc")
def test_a_lab_post_and_its_arxiv_paper_are_one_item_with_two_sources_and_one_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    lab, radar = shipped()["deepmind"], shipped()["paper-radar"]
    serve_feed(w, lab, text_of("deepmind_v1.xml"), XML)
    serve_feed(w, radar, text_of("radar_v1.atom"), ATOM)
    do_tick(w, [lab, radar], tmp_path)
    w.clock.advance(DAY)
    serve_feed(w, lab, text_of("deepmind_twin_v2.xml"), XML)
    serve_feed(w, radar, text_of("radar_v2.atom"), ATOM)
    res = do_tick(w, [lab, radar], tmp_path)
    alerts = w.store.list_alerts()
    twin = [a for a in alerts if "label models under correlated rules" in (w.row(a["evidence_id"])["value"] or "").casefold()]
    assert len(twin) == 1  # one alert for the paper, not one per source
    item = twin[0]["item_id"]
    assert {s["source"] for s in w.store.item_sources(item)} == {"deepmind", "paper-radar"}
    assert len(res.queued) + len(res.more) == len(alerts)


@pytest.mark.usefixtures("utc")
def test_a_busy_day_queues_three_in_the_cap_order_and_keeps_the_rest_for_the_brief(tmp_path: Path) -> None:
    w = world(tmp_path)
    recipes = [r for r in shipped().values() if r.name not in LOCAL_ONLY]
    for r in recipes:
        serve_feed(w, r, *feed_text(r.name, 1))
    do_tick(w, recipes, tmp_path)
    w.clock.advance(DAY)
    for r in recipes:
        serve_feed(w, r, *feed_text(r.name, 2))
    res = do_tick(w, recipes, tmp_path)
    by_id = {a["id"]: a for a in w.store.list_alerts()}
    assert [by_id[i]["recipe"] for i in res.queued] == ["anthropic", "deepmind", "openai"]
    kept = {by_id[i]["recipe"] for i in res.more}
    assert {"paper-radar", "model-releases", "ai-security-news"} <= kept and set(UPDATES) <= kept
