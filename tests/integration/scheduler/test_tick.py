"""tick: run what is due, turn findings into alerts under the day's cap. Real store and Möwe on stubs, a fake clock that drives whole days."""
from pathlib import Path

import pytest
from kit.sched_kit import at, do_tick, rss_recipe, set_feed, utc, world  # noqa: F401  (utc is a fixture)

from lantern.config import load_config
from lantern.scheduler import DAILY_CAP, tick, watch
from lantern.seen import ItemIndex
from lantern.store import StoreError, iso

HOUR = 3600


def alerts(w, status=None) -> list[dict]:
    return list(reversed(w.store.list_alerts(status=status)))


@pytest.mark.usefixtures("utc")
def test_the_first_tick_runs_every_recipe_as_a_baseline_and_makes_no_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    set_feed(w, ("one", "two"))
    res = do_tick(w, [rss_recipe("a")], tmp_path)
    assert res.ran == [("a", "baseline", None)] and res.queued == [] and res.more == [] and alerts(w) == []


@pytest.mark.usefixtures("utc")
def test_a_recipe_is_not_run_again_before_its_every(tmp_path: Path) -> None:
    w = world(tmp_path)
    set_feed(w, ("one",))
    rec = rss_recipe("a", every="1h")
    do_tick(w, [rec], tmp_path)
    w.clock.advance(HOUR - 1)
    assert do_tick(w, [rec], tmp_path).ran == []
    w.clock.advance(1)
    assert [r[0] for r in do_tick(w, [rec], tmp_path).ran] == ["a"]


@pytest.mark.usefixtures("utc")
def test_a_new_entry_becomes_a_queued_alert_backed_by_its_evidence_row(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = rss_recipe("a")
    set_feed(w, ("one",))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("one", "two"))
    res = do_tick(w, [rec], tmp_path)
    [al] = alerts(w)
    assert res.queued == [al["id"]] and al["status"] == "new" and al["recipe"] == "a"
    ev = w.store.get_evidence(al["evidence_id"])
    assert ev is not None
    assert ev["value"] == "two" and ev["recipe"] == "a"
    assert al["created"] == iso(w.clock.now())  # stamped with the scheduler's clock


@pytest.mark.usefixtures("utc")
def test_five_findings_in_one_tick_queue_three_and_keep_two_as_more(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = rss_recipe("a")
    set_feed(w, ("base",))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", "n1", "n2", "n3", "n4", "n5"))
    res = do_tick(w, [rec], tmp_path)
    assert len(res.queued) == DAILY_CAP and len(res.more) == 2
    assert [a["status"] for a in alerts(w)] == ["new"] * 3 + ["more"] * 2


@pytest.mark.usefixtures("utc")
def test_the_daily_cap_holds_across_ticks_a_2_b_2_gives_exactly_one_more(tmp_path: Path) -> None:
    w = world(tmp_path)
    a, b = rss_recipe("a", every="1h"), rss_recipe("b", host="other.example.net", every="1h")
    set_feed(w, ("a0",))
    set_feed(w, ("b0",), host="other.example.net")
    do_tick(w, [a, b], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("a0", "a1", "a2"))
    first = do_tick(w, [a], tmp_path)  # only a is due here: b ran at the same moment, so use a's recipe alone
    assert len(first.queued) == 2 and first.more == []
    w.clock.advance(HOUR)
    set_feed(w, ("b0", "b1", "b2"), host="other.example.net")
    second = do_tick(w, [b], tmp_path)
    assert len(second.queued) == 1 and len(second.more) == 1
    assert [x["status"] for x in alerts(w)].count("new") == 3
    third_time = w.clock.now()
    w.clock.advance(HOUR)
    set_feed(w, ("a0", "a1", "a2", "a3"))
    third = do_tick(w, [a], tmp_path)
    assert third.queued == [] and len(third.more) == 1 and third_time < w.clock.now()


@pytest.mark.usefixtures("utc")
def test_the_cap_counts_pushed_alerts_too_and_resets_at_local_midnight(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = rss_recipe("a", every="1h")
    set_feed(w, ("base",))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", "n1", "n2", "n3"))
    do_tick(w, [rec], tmp_path)
    for al in alerts(w, "new"):
        w.store.raw_execute("update alerts set status='pushed' where id=?", (al["id"],))
    w.clock.advance(HOUR)
    set_feed(w, ("base", "n1", "n2", "n3", "n4"))
    same_day = do_tick(w, [rec], tmp_path)
    assert same_day.queued == [] and len(same_day.more) == 1
    w.clock.advance(22 * HOUR)  # BASE_WALL is 2031-01-02 03:04:05, 2 h in already; this lands on the 3rd
    assert w.clock.now().date().isoformat() == "2031-01-03"
    set_feed(w, ("base", "n1", "n2", "n3", "n4", "n5"))
    next_day = do_tick(w, [rec], tmp_path)
    assert len(next_day.queued) == 1


@pytest.mark.usefixtures("utc")
def test_priority_decides_who_gets_the_room(tmp_path: Path) -> None:
    w = world(tmp_path)
    low, high = rss_recipe("low", priority=2), rss_recipe("high", host="other.example.net", priority=9)
    set_feed(w, ("l0",))
    set_feed(w, ("h0",), host="other.example.net")
    do_tick(w, [low, high], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("l0", "l1", "l2", "l3"))
    set_feed(w, ("h0", "h1", "h2"), host="other.example.net")
    do_tick(w, [low, high], tmp_path)
    queued = [(a["recipe"]) for a in alerts(w, "new")]
    assert sorted(queued) == ["high", "high", "low"] and [a["recipe"] for a in alerts(w, "more")] == ["low", "low"]


@pytest.mark.usefixtures("utc")
def test_an_item_that_already_has_an_alert_gets_no_second_one(tmp_path: Path) -> None:
    w = world(tmp_path)
    a = rss_recipe("a", every="1h")
    b = rss_recipe("b", host="other.example.net", every="1h")
    set_feed(w, ("base",))
    set_feed(w, ("base b",), host="other.example.net")
    do_tick(w, [a, b], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", "Scaling laws for weak supervision"))
    do_tick(w, [a], tmp_path)
    assert len(alerts(w)) == 1
    w.clock.advance(HOUR)
    set_feed(w, ("base b", "Scaling laws for weak supervision"), host="other.example.net")  # the same paper through a second source
    res = do_tick(w, [b], tmp_path)
    assert res.queued == [] and res.more == [] and len(alerts(w)) == 1


@pytest.mark.usefixtures("utc")
def test_the_same_item_from_two_recipes_in_one_tick_is_one_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    a = rss_recipe("a")
    b = rss_recipe("b", host="other.example.net")
    set_feed(w, ("base",))
    set_feed(w, ("base b",), host="other.example.net")
    do_tick(w, [a, b], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", "Scaling laws for weak supervision"))
    set_feed(w, ("base b", "Scaling laws for weak supervision"), host="other.example.net")
    res = do_tick(w, [a, b], tmp_path)
    assert len(res.queued) == 1 and len(alerts(w)) == 1


@pytest.mark.usefixtures("utc")
def test_a_refused_fetch_leaves_a_no_data_row_and_no_alert_and_the_other_recipe_still_runs(tmp_path: Path) -> None:
    w = world(tmp_path)
    bad = rss_recipe("bad", host="down.example.net")
    good = rss_recipe("good")
    set_feed(w, ("g0",))
    res = do_tick(w, [bad, good], tmp_path)
    assert {r[0]: r[1] for r in res.ran} == {"bad": "nodata", "good": "baseline"}
    assert alerts(w) == []
    assert "bad" in w.store.last_run_times()  # the failure counts as a run, so `every` still spaces the retries


@pytest.mark.usefixtures("utc")
def test_one_recipe_that_blows_up_does_not_stop_the_others_and_is_recorded(tmp_path: Path) -> None:
    w = world(tmp_path)
    set_feed(w, ("g0",))
    boom, good = rss_recipe("boom"), rss_recipe("good")

    import lantern.scheduler as s
    original = s.run_recipe
    calls = []

    def flaky(rec, **kw):
        calls.append(rec.name)
        if rec.name == "boom":
            raise RuntimeError("bug in a fetcher")
        return original(rec, **kw)

    s.run_recipe = flaky
    try:
        res = do_tick(w, [boom, good], tmp_path)
    finally:
        s.run_recipe = original
    assert calls == ["boom", "good"] and res.errors == ["boom: RuntimeError"]
    assert [r[0] for r in res.ran] == ["good"]
    row = w.store.newest_evidence("boom")
    assert row is not None
    assert row["value"] is None and row["excerpt"].startswith("internal_error: RuntimeError")
    assert "boom" in w.store.last_run_times()


@pytest.mark.usefixtures("utc")
def test_a_store_error_in_one_recipe_is_reported_and_the_rest_still_run(tmp_path: Path) -> None:
    w = world(tmp_path)
    set_feed(w, ("g0",))
    import lantern.scheduler as s
    original = s.run_recipe

    def flaky(rec, **kw):
        if rec.name == "x":
            raise StoreError("disk full")
        return original(rec, **kw)

    s.run_recipe = flaky
    try:
        res = do_tick(w, [rss_recipe("x"), rss_recipe("good")], tmp_path)
    finally:
        s.run_recipe = original
    assert res.errors == ["x: StoreError"] and [r[0] for r in res.ran] == ["good"]


@pytest.mark.usefixtures("utc")
def test_a_recipe_that_fires_nothing_makes_no_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = rss_recipe("a", when='matches_topic("quantum chromodynamics")')
    set_feed(w, ("base",))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", "something about cats"))
    res = do_tick(w, [rec], tmp_path)
    assert res.ran == [("a", "new", None)] and res.queued == [] and alerts(w) == []


@pytest.mark.usefixtures("utc")
def test_ticking_twice_at_the_same_moment_adds_nothing(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = rss_recipe("a")
    set_feed(w, ("base",))
    do_tick(w, [rec], tmp_path)
    w.clock.advance(HOUR)
    set_feed(w, ("base", "n1"))
    do_tick(w, [rec], tmp_path)
    rows, n_alerts = len(w.ids()), len(alerts(w))
    assert do_tick(w, [rec], tmp_path).ran == []
    assert len(w.ids()) == rows and len(alerts(w)) == n_alerts


@pytest.mark.usefixtures("utc")
def test_tick_registers_the_recipes_in_the_store(tmp_path: Path) -> None:
    w = world(tmp_path)
    set_feed(w, ("g",))
    do_tick(w, [rss_recipe("a")], tmp_path)
    assert "a" in w.store.recipe_names()


# ------------------------------------------------------------------ watch loop
def test_watch_ticks_on_the_timer_and_stops_when_told() -> None:
    log, sleeps = [], []
    t = [at("2031-01-02T00:00:00")]
    n = watch(lambda now: log.append(now), now=lambda: t[0], sleep=lambda s: sleeps.append(s), should_stop=lambda: len(log) >= 3, seconds=60)
    assert n == 3 and len(log) == 3 and sleeps == [60, 60]  # no sleep after the last step


def test_watch_survives_a_failing_step() -> None:
    calls = []

    def step(now):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("first one fails")

    n = watch(step, now=lambda: at("2031-01-02T00:00:00"), sleep=lambda s: None, should_stop=lambda: len(calls) >= 3)
    assert n == 3 and len(calls) == 3


def test_watch_that_is_told_to_stop_at_once_runs_nothing() -> None:
    assert watch(lambda now: 1 / 0, now=lambda: at("2031-01-02T00:00:00"), sleep=lambda s: None, should_stop=lambda: True) == 0


@pytest.mark.usefixtures("utc")
def test_tick_signature_takes_an_injected_clock(tmp_path: Path) -> None:
    w = world(tmp_path)
    set_feed(w, ("g",))
    res = tick([rss_recipe("a")], store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=w.clock.now())
    assert res.ran


def test_force_runs_a_recipe_that_is_not_due(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = rss_recipe("blog", every="1d")
    set_feed(w, ("Old post",))
    assert do_tick(w, [rec], tmp_path).ran == [("blog", "baseline", None)]
    assert do_tick(w, [rec], tmp_path).ran == []
    assert [r[0] for r in do_tick(w, [rec], tmp_path, force=True).ran] == ["blog"]


def test_the_cap_is_counted_and_filled_inside_one_write_transaction(tmp_path: Path) -> None:
    """Two processes (watch and `lantern run`) must not both read 'room for 3' and then each queue 3."""
    import sqlite3
    w = world(tmp_path)
    rec = rss_recipe("a")
    set_feed(w, ("one",))
    do_tick(w, [rec], tmp_path)
    set_feed(w, ("one", "two"))
    w.clock.sleep(2 * 3600)
    real, seen = w.store.count_alerts, []

    def counting(*a, **k):
        other = sqlite3.connect(w.store.path, timeout=0.05, isolation_level=None)
        try:
            other.execute("begin immediate")
            seen.append("free")
        except sqlite3.OperationalError:
            seen.append("locked")
        finally:
            other.close()
        return real(*a, **k)
    w.store.count_alerts = counting  # type: ignore[method-assign]
    do_tick(w, [rec], tmp_path)
    assert seen == ["locked"]
