"""End-phase review, finding 1: a patch release (update-rclone) and a versioned model post (anthropic) are new items, not the old one again.
Both recipes are the shipped ones; the answers are hand-made."""
import json
from pathlib import Path

import pytest
from kit.fetch_kit import serve, world
from kit.sched_kit import do_tick, utc  # noqa: F401  (utc is a fixture)

from lantern.fetchers import source_url
from lantern.mowe.urlcheck import parse_url
from lantern.recipes import load_recipes

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.usefixtures("utc")


def shipped(name: str):
    return {r.name: r for r in load_recipes(ROOT / "recipes", strict=True)[0]}[name]


def alerts_of(res) -> int:
    return len(res.queued) + len(res.more)


def test_each_new_rclone_patch_release_is_an_alert(tmp_path: Path) -> None:
    rec, w = shipped("update-rclone"), world(tmp_path)
    t = parse_url(source_url(rec.source))

    def releases(*tags: str) -> str:
        return json.dumps([{"tag_name": g, "name": f"rclone {g}", "draft": False, "prerelease": False,
                            "html_url": f"https://github.com/rclone/rclone/releases/tag/{g}", "body": "notes"} for g in tags])
    got = []
    for tags in [("v1.72.0",), ("v1.72.1", "v1.72.0"), ("v1.72.2", "v1.72.1", "v1.72.0"), ("v1.73.0", "v1.72.2", "v1.72.1", "v1.72.0")]:
        serve(w, t.host, t.target, releases(*tags), "application/json")
        got.append(alerts_of(do_tick(w, [rec], tmp_path, force=True)))
        w.clock.advance(2 * 86400)
    assert got == [0, 1, 1, 1]  # the first read is the baseline


def test_each_new_claude_model_post_is_an_alert_and_an_unrelated_post_still_is(tmp_path: Path) -> None:
    rec, w = shipped("anthropic"), world(tmp_path)
    t = parse_url(source_url(rec.source))

    def page(*titles: str) -> str:
        links = "".join(f'<a href="/news/p{i}"><h3>{x}</h3></a>' for i, x in enumerate(titles))
        return f"<html><body><main>{links}<a href='/news/other'><h3>Small models on phones</h3></a></main></body></html>"
    got = []
    seq = ["Introducing Claude Opus 4"]
    for new in [None, "Introducing Claude Opus 4.1", "Introducing Claude Opus 4.5", "Classifier-based jailbreak defences"]:
        if new:
            seq.insert(0, new)
        serve(w, t.host, t.target, page(*seq), "text/html")
        got.append(alerts_of(do_tick(w, [rec], tmp_path, force=True)))
        w.clock.advance(7 * 3600)
    assert got == [0, 1, 1, 1]
