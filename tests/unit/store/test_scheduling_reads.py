"""The store reads the scheduler and the API rely on: last run, alerts of a day, one item one alert, a list that never shows the nonce."""
from datetime import UTC, datetime

import pytest

from lantern.recipes import load_recipe_text
from lantern.store import Store, StoreError, iso

T1 = "2031-01-02T10:00:00.000000Z"
T2 = "2031-01-02T11:00:00.000000Z"
T3 = "2031-01-03T00:00:00.000000Z"


@pytest.fixture
def s(tmp_path) -> Store:
    st = Store(tmp_path / "l.db")
    st.sync_recipes([load_recipe_text(f"name: {n}\nsource: {{type: rss, url: 'https://a.example.org/f'}}\nevery: 1h\nwhen: changed\nallow: [a.example.org]\n") for n in ("a", "b")])
    return st


def test_iso_is_utc_with_a_fixed_width() -> None:
    assert iso(datetime(2031, 1, 2, 3, 4, 5, 6, tzinfo=UTC)) == "2031-01-02T03:04:05.000006Z"
    assert iso(datetime(2031, 1, 2, 3, 4, 5, tzinfo=UTC)) == "2031-01-02T03:04:05.000000Z"


def test_last_run_times_is_the_newest_row_per_recipe(s: Store) -> None:
    assert s.last_run_times() == {}
    s.add_evidence("a", "u", "x", time=T1)
    s.add_evidence("a", "u", None, "refused: y", time=T2)
    s.add_evidence("b", "u", "x", time=T1)
    assert s.last_run_times() == {"a": T2, "b": T1}


def test_newest_evidence_is_the_highest_id_or_none(s: Store) -> None:
    assert s.newest_evidence("a") is None
    s.add_evidence("a", "u", "one", time=T2)
    last = s.add_evidence("a", "u", "two", time=T1)
    newest = s.newest_evidence("a")
    assert newest is not None and newest["id"] == last
    assert s.newest_evidence("nope") is None


def test_count_alerts_counts_new_and_pushed_in_a_half_open_window(s: Store) -> None:
    e = s.add_evidence("a", "u", "x")
    for status, t in (("new", T1), ("pushed", T2), ("more", T1), ("muted", T1), ("new", T3)):
        s.add_alert("a", e, status=status, time=t)
    assert s.count_alerts(T1, T3) == 2  # the one at exactly T3 is the next day's
    assert s.count_alerts(T1, T3, ("more",)) == 1
    assert s.count_alerts(T3, "2031-01-04T00:00:00.000000Z") == 1
    assert s.count_alerts(T2, T1) == 0  # an inverted window is empty, not an error


def test_add_alert_refuses_an_unknown_status(s: Store) -> None:
    e = s.add_evidence("a", "u", "x")
    with pytest.raises(StoreError):
        s.add_alert("a", e, status="loud")


def test_item_has_alert(s: Store) -> None:
    e = s.add_evidence("a", "u", "x")
    item = s.add_item("A paper")
    assert s.item_has_alert(item) is False
    s.add_alert("a", e, item_id=item)
    assert s.item_has_alert(item) is True and s.item_has_alert(item + 1) is False


def test_list_alerts_is_newest_first_filtered_limited_and_never_shows_the_nonce(s: Store) -> None:
    e = s.add_evidence("a", "u", "x")
    ids = [s.add_alert("a", e, nonce="SECRET-NONCE", status=st, time=t) for st, t in (("new", T1), ("more", T2), ("new", T3))]
    got = s.list_alerts()
    assert [g["id"] for g in got] == ids[::-1]
    assert all("nonce" not in g and "SECRET-NONCE" not in str(g) for g in got)
    assert {k for k in got[0]} == {"id", "recipe", "evidence_id", "item_id", "created", "status"}
    assert [g["id"] for g in s.list_alerts(status="new")] == [ids[2], ids[0]]
    assert [g["id"] for g in s.list_alerts(since=T2)] == [ids[2], ids[1]]
    assert [g["id"] for g in s.list_alerts(limit=1)] == [ids[2]]
    assert s.list_alerts(limit=0) == [] and s.list_alerts(limit=-4) == []


def test_list_alerts_takes_filters_as_data_not_as_sql(s: Store) -> None:
    e = s.add_evidence("a", "u", "x")
    s.add_alert("a", e)
    assert s.list_alerts(status="new' or '1'='1") == []
    assert s.list_alerts(since="x'; drop table alerts; --") == []  # sorts after every real time, so nothing is newer
    assert s.table_count("alerts") == 1
