"""End-phase break-it E1: a snoozed recipe's muted alert must not claim the item, so a second recipe that is not snoozed still alerts on the same paper
(in the same tick, and in a later tick)."""
from pathlib import Path

import pytest
from kit.sched_kit import do_tick, rss_recipe, set_feed, utc, world  # noqa: F401  (utc is a fixture)

from lantern.store import iso

HOUR = 3600
PAPER = "Scaling laws for weak supervision"


def _setup(tmp_path: Path):
    w = world(tmp_path)
    a = rss_recipe("a", priority=9)  # runs first and ranks first
    b = rss_recipe("b", host="other.example.net", priority=1)
    set_feed(w, ("base",))
    set_feed(w, ("base b",), host="other.example.net")
    do_tick(w, [a, b], tmp_path)  # baselines
    # the owner snoozed recipe a: a snooze reaction on one of a's alerts, now
    ev = w.store.add_evidence("a", "https://blog.example.org/x", "x", "x", time=iso(w.clock.now()))
    al = w.store.add_alert("a", ev, status="pushed", time=iso(w.clock.now()))
    w.store.raw_execute("insert into reactions (alert_id, action, time) values (?,?,?)", (al, "snooze", iso(w.clock.now())))
    return w, a, b


@pytest.mark.usefixtures("utc")
def test_same_tick_unsnoozed_recipe_still_alerts(tmp_path: Path) -> None:
    w, a, b = _setup(tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", PAPER))
    set_feed(w, ("base b", PAPER), host="other.example.net")
    do_tick(w, [a, b], tmp_path)
    assert any(x["recipe"] == "a" and x["status"] == "muted" for x in w.store.list_alerts()), "setup: a is muted"
    live = [x for x in w.store.list_alerts() if x["recipe"] == "b"]
    assert live, "recipe b (not snoozed) found the paper but got no alert: the snoozed recipe a took the item"


@pytest.mark.usefixtures("utc")
def test_later_tick_unsnoozed_recipe_still_alerts(tmp_path: Path) -> None:
    w, a, b = _setup(tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", PAPER))
    do_tick(w, [a], tmp_path)  # a (snoozed) records it as muted
    w.clock.advance(HOUR)
    set_feed(w, ("base b", PAPER), host="other.example.net")
    do_tick(w, [b], tmp_path)
    assert any(x["recipe"] == "a" and x["status"] == "muted" for x in w.store.list_alerts()), "setup: a is muted"
    live = [x for x in w.store.list_alerts() if x["recipe"] == "b"]
    assert live, "recipe b (not snoozed) found the paper later but got no alert: item_has_alert counts the muted one"


@pytest.mark.usefixtures("utc")
def test_two_live_recipes_on_one_paper_are_still_one_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    a = rss_recipe("a", priority=9)
    b = rss_recipe("b", host="other.example.net", priority=1)
    set_feed(w, ("base",))
    set_feed(w, ("base b",), host="other.example.net")
    do_tick(w, [a, b], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", PAPER))
    set_feed(w, ("base b", PAPER), host="other.example.net")
    do_tick(w, [a, b], tmp_path)
    assert [x["recipe"] for x in w.store.list_alerts()] == ["a"]
