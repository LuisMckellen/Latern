"""The pure parts of the scheduler: which recipes are due, which findings get the day's room."""
from datetime import UTC, datetime, timedelta

import pytest
from kit.sched_kit import at, pin_tz, rss_recipe, utc  # noqa: F401  (utc is a fixture)

from lantern.fetchers.run import Candidate
from lantern.scheduler import DAILY_CAP, KNOWN_ITEM, NEW_ITEM, Ranked, day_bounds, due, parse_time, pick
from lantern.store import iso

NOW = datetime(2031, 1, 2, 12, 0, 0, tzinfo=UTC)


def ranked(ev: int, priority: int = 5, newness: int = NEW_ITEM, recipe: str = "r") -> Ranked:
    return Ranked(Candidate(ev, "t", "u", "title"), recipe, priority, newness)


# ------------------------------------------------------------------ due
def test_a_recipe_that_never_ran_is_due() -> None:
    assert [r.name for r in due([rss_recipe("a")], {}, NOW)] == ["a"]


def test_a_recipe_is_due_exactly_when_every_has_passed() -> None:
    r = rss_recipe("a", every="1h")
    for age, expect in ((3599, False), (3600, True), (3601, True)):
        assert bool(due([r], {"a": iso(NOW - timedelta(seconds=age))}, NOW)) is expect


def test_each_recipe_is_judged_on_its_own_last_run() -> None:
    a, b = rss_recipe("a", every="1h"), rss_recipe("b", every="1d")
    last = {"a": iso(NOW - timedelta(hours=2)), "b": iso(NOW - timedelta(hours=2))}
    assert [r.name for r in due([a, b], last, NOW)] == ["a"]


@pytest.mark.parametrize("junk", ["", "yesterday", "2031-01-02", "\x00", None])
def test_an_unreadable_last_time_means_due_not_a_crash(junk) -> None:
    assert [r.name for r in due([rss_recipe("a")], {"a": junk}, NOW)] == ["a"]


def test_a_last_run_in_the_future_waits_but_never_longer_than_one_every() -> None:
    r = rss_recipe("a", every="1h")
    assert due([r], {"a": iso(NOW + timedelta(minutes=30))}, NOW) == []  # a small clock step back: wait
    assert due([r], {"a": iso(NOW + timedelta(hours=3))}, NOW) != []  # a clock far behind: do not stall for days


def test_parse_time_round_trips_the_row_format() -> None:
    assert parse_time(iso(NOW)) == NOW
    assert parse_time("nonsense") is None and parse_time("") is None


# ------------------------------------------------------------------ pick
def test_pick_takes_the_cap_and_keeps_the_rest_as_more() -> None:
    cands = [ranked(i) for i in range(1, 6)]
    queued, more = pick(cands, 0)
    assert len(queued) == DAILY_CAP == 3 and len(more) == 2
    assert [c.candidate.evidence_id for c in queued + more] == [1, 2, 3, 4, 5]


def test_higher_priority_goes_first_then_a_new_item_beats_a_known_one() -> None:
    low = ranked(1, priority=2)
    high = ranked(2, priority=9)
    known_high = ranked(3, priority=9, newness=KNOWN_ITEM)
    new_mid = ranked(4, priority=5)
    queued, more = pick([low, known_high, new_mid, high], 0, cap=2)
    assert [c.candidate.evidence_id for c in queued] == [2, 4]  # 9*2=18, 5*2=10; then known 9*1=9, low 2*2=4
    assert [c.candidate.evidence_id for c in more] == [3, 1]


def test_equal_scores_are_ordered_by_the_older_evidence_id() -> None:
    queued, _ = pick([ranked(7), ranked(3), ranked(5)], 0, cap=2)
    assert [c.candidate.evidence_id for c in queued] == [3, 5]


def test_alerts_already_made_today_use_up_the_room() -> None:
    cands = [ranked(i) for i in range(1, 5)]
    assert len(pick(cands, 2)[0]) == 1
    assert len(pick(cands, 3)[0]) == 0 and len(pick(cands, 3)[1]) == 4
    assert len(pick(cands, 99)[0]) == 0  # over the cap already: nothing queued, nothing lost
    assert len(pick(cands, -5)[0]) == 3  # a negative count is not extra room


def test_no_candidates_is_empty() -> None:
    assert pick([], 0) == ([], [])


def test_cap_zero_queues_nothing() -> None:
    assert pick([ranked(1)], 0, cap=0)[0] == []


# ------------------------------------------------------------------ the local day
def test_day_bounds_is_the_local_calendar_day() -> None:
    with pin_tz("Europe/Berlin"):
        start, end = day_bounds(at("2031-01-02T23:30:00"))  # 00:30 on the 3rd in Berlin
    assert start == "2031-01-02T23:00:00.000000Z" and end == "2031-01-03T23:00:00.000000Z"


@pytest.mark.usefixtures("utc")
def test_day_bounds_in_utc() -> None:
    assert day_bounds(at("2031-01-02T12:00:00")) == ("2031-01-02T00:00:00.000000Z", "2031-01-03T00:00:00.000000Z")
    assert day_bounds(at("2031-01-02T00:00:00"))[0] == "2031-01-02T00:00:00.000000Z"  # the first instant of a day belongs to that day
    assert day_bounds(at("2031-01-02T23:59:59"))[1] == "2031-01-03T00:00:00.000000Z"


def test_a_candidate_with_no_item_counts_as_new(tmp_path) -> None:
    from lantern.fetchers.run import Candidate
    from lantern.scheduler import NEW_ITEM, _newness
    from lantern.store import Store
    s = Store(tmp_path / "n.db")
    try:
        assert _newness(s, Candidate(1, "t", "https://blog.example.org/p")) == NEW_ITEM  # a page change has no item
    finally:
        s.close()
