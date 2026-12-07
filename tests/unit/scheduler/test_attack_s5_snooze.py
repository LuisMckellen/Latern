"""Snooze: muted_recipes boundaries (T1/B1), and tick writing a muted recipe's findings as `muted` alerts that take no daily-cap room
(other recipes unaffected); 7 days + a moment later the recipe is back. Real store and Möwe on stubs, a fake clock."""
from datetime import timedelta
from pathlib import Path

import pytest
from kit.s5_kit import KEY, NONCE_A, NONCE_B, oracle, seed
from kit.sched_kit import do_tick, rss_recipe, set_feed, utc, world  # noqa: F401  (utc is a fixture)

from lantern.reactions import react
from lantern.scheduler import DAILY_CAP
from lantern.store import iso

HOUR = 3600
DAY = 86400


def snooze_row(s, ev: int, recipe: str, when) -> int:
    a = s.add_alert(recipe, ev, status="pushed", time=iso(when - timedelta(hours=1)))
    s.raw_execute("insert into reactions (alert_id, action, time) values (?,?,?)", (a, "snooze", iso(when)))
    return a


@pytest.fixture
def env(tmp_path: Path):
    _, s, ev = seed(tmp_path)
    yield s, ev
    s.close()


def test_exactly_seven_days_old_still_counts_one_microsecond_more_does_not(env) -> None:
    from kit.s5_kit import BASE
    s, ev = env
    snooze_row(s, ev, "a", BASE)
    assert s.muted_recipes(BASE + timedelta(days=7)) == {"a"}
    assert s.muted_recipes(BASE + timedelta(days=7, microseconds=1)) == set()
    assert s.muted_recipes(BASE + timedelta(days=1), days=1) == {"a"}
    assert s.muted_recipes(BASE + timedelta(days=1, microseconds=1), days=1) == set()


def test_a_snooze_in_the_future_of_now_counts(env) -> None:
    from kit.s5_kit import BASE
    s, ev = env
    snooze_row(s, ev, "a", BASE + timedelta(hours=5))
    assert s.muted_recipes(BASE) == {"a"}


def test_only_snooze_mutes_and_only_its_recipe(env) -> None:
    from kit.s5_kit import BASE
    s, ev = env
    snooze_row(s, ev, "a", BASE)
    for action, recipe in (("useful", "b"), ("not", "m"), ("ignored", "b"), ("missed", "m")):
        a = s.add_alert(recipe, ev, status="pushed", time=iso(BASE))
        s.raw_execute("insert into reactions (alert_id, action, time) values (?,?,?)", (a, action, iso(BASE)))
    assert s.muted_recipes(BASE + timedelta(hours=1)) == {"a"}


def test_no_reactions_no_mute(env) -> None:
    from kit.s5_kit import BASE
    s, _ = env
    assert s.muted_recipes(BASE) == set()


def _two_recipe_world(tmp_path: Path):
    w = world(tmp_path)
    recs = [rss_recipe("a", path="/a.xml", every="1h"), rss_recipe("b", path="/b.xml", every="1h")]
    set_feed(w, ("a0",), path="/a.xml")
    set_feed(w, ("b0",), path="/b.xml")
    do_tick(w, recs, tmp_path)  # baseline
    return w, recs


def _snooze_a_through_react(w) -> None:
    """A real good snooze reaction (through react), on an alert of recipe a made the day before (so it takes no cap room today)."""
    now = w.clock.now()
    ev = w.store.add_evidence("a", "https://blog.example.org/old", "old", "")
    aid = w.store.add_alert("a", ev, nonce=NONCE_A, status="pushed", time=iso(now - timedelta(days=1)))
    assert react(w.store, KEY, aid, "snooze", oracle(KEY, aid, NONCE_A), now) == aid


def _today(w, recipe: str) -> list[dict]:
    from lantern.scheduler import day_bounds
    start, end = day_bounds(w.clock.now())
    return [a for a in w.store.list_alerts(since=start, until=end, limit=1000) if a["recipe"] == recipe]


@pytest.mark.usefixtures("utc")
def test_a_snoozed_recipe_writes_muted_alerts_that_take_no_cap_room(tmp_path: Path) -> None:
    w, recs = _two_recipe_world(tmp_path)
    _snooze_a_through_react(w)
    assert w.store.muted_recipes(w.clock.now()) == {"a"}
    ev_a_before = len([i for i in w.ids() if w.row(i)["recipe"] == "a"])
    w.clock.advance(HOUR)
    set_feed(w, ("a0", "a1", "a2", "a3"), path="/a.xml")
    set_feed(w, ("b0", "b1", "b2", "b3"), path="/b.xml")
    do_tick(w, recs, tmp_path)
    a_alerts, b_alerts = _today(w, "a"), _today(w, "b")
    assert sorted(x["status"] for x in a_alerts) == ["muted"] * 3
    assert sorted(x["status"] for x in b_alerts) == sorted(["new"] * DAILY_CAP)
    assert len([i for i in w.ids() if w.row(i)["recipe"] == "a"]) >= ev_a_before + 3, "evidence for muted findings must still be written"


@pytest.mark.usefixtures("utc")
def test_muted_findings_earlier_in_the_day_leave_the_cap_for_later_recipes(tmp_path: Path) -> None:
    w, recs = _two_recipe_world(tmp_path)
    _snooze_a_through_react(w)
    assert w.store.muted_recipes(w.clock.now()) == {"a"}
    w.clock.advance(HOUR)
    set_feed(w, ("a0", "a1", "a2", "a3", "a4"), path="/a.xml")
    do_tick(w, recs, tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("b0", "b1", "b2", "b3", "b4"), path="/b.xml")
    do_tick(w, recs, tmp_path)
    assert sorted(x["status"] for x in _today(w, "b")) == ["more", "new", "new", "new"]
    assert {x["status"] for x in _today(w, "a")} == {"muted"}


@pytest.mark.usefixtures("utc")
def test_the_mute_ends_after_seven_days_and_other_recipes_never_muted(tmp_path: Path) -> None:
    w, recs = _two_recipe_world(tmp_path)
    _snooze_a_through_react(w)
    snoozed_at = w.clock.now()
    assert w.store.muted_recipes(snoozed_at) == {"a"}
    w.clock.advance(7 * DAY)  # exactly 7 days: still muted
    set_feed(w, ("a0", "x1"), path="/a.xml")
    set_feed(w, ("b0", "y1"), path="/b.xml")
    do_tick(w, recs, tmp_path)
    assert [x["status"] for x in _today(w, "a")] == ["muted"]
    assert [x["status"] for x in _today(w, "b")] == ["new"]
    w.clock.advance(1)  # 7 days + 1 s: back
    assert w.store.muted_recipes(w.clock.now()) == set()
    w.clock.advance(HOUR)
    set_feed(w, ("a0", "x1", "x2"), path="/a.xml")
    do_tick(w, recs, tmp_path)
    assert sorted(x["status"] for x in _today(w, "a")) == ["muted", "new"]


def test_a_snooze_through_react_is_what_muted_recipes_sees(env) -> None:
    from kit.s5_kit import BASE
    s, ev = env
    a = s.add_alert("b", ev, nonce=NONCE_B, status="pushed", time=iso(BASE))
    react(s, KEY, a, "snooze", oracle(KEY, a, NONCE_B), BASE + timedelta(hours=1))
    assert s.muted_recipes(BASE + timedelta(hours=1)) == {"b"}
    assert s.muted_recipes(BASE + timedelta(days=7, hours=1)) == {"b"}
    assert s.muted_recipes(BASE + timedelta(days=7, hours=1, microseconds=1)) == set()
