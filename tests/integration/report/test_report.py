"""`lantern report` on a seeded store: counts, pushes per week against 21, misses, evidence coverage, the Wilson interval and the reactions of each recipe;
the 7-local-day window at its edges; the command through the CLI; and `GET /status` naming the recipes whose last run found no data."""
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kit.cli_kit import cli
from kit.mowe_stubs import make_world
from kit.sched_kit import rss_recipe, utc  # noqa: F401  (utc is a fixture)
from starlette.testclient import TestClient

from lantern.api import create_app
from lantern.config import db_path, home
from lantern.digest import week_window
from lantern.report import build_report
from lantern.store import Store, iso

pytestmark = pytest.mark.usefixtures("utc")
END = datetime(2031, 1, 9, 12, 0, tzinfo=UTC)
DAYS = ("2031-01-04", "2031-01-05", "2031-01-06", "2031-01-07", "2031-01-08")  # all inside the week that ends at END


def stamp(day: str, hour: int = 10) -> str:
    return f"{day}T{hour:02d}:00:00.000000Z"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    s = Store(tmp_path / "l.db")
    s.sync_recipes([rss_recipe(n) for n in ("a", "b", "c")])
    yield s
    s.close()


def alert(s: Store, recipe: str, when: str, status: str = "pushed", react: str | None = None, value: str | None = "A title") -> int:
    ev = s.add_evidence(recipe, "https://blog.example.org/p", value, "text", time=when)
    a = s.add_alert(recipe, ev, status=status, time=when)
    if react:
        assert s.add_reaction(a, react, time=when)
    return a


def table(text: str) -> dict[str, list[str]]:
    """The per-recipe table as {recipe: [cells after the name]}."""
    rows: dict[str, list[str]] = {}
    for line in text.splitlines():
        if line.startswith("|") and not line.startswith("| recipe") and not line.startswith("|--"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            rows[cells[0]] = cells[1:]
    return rows


def header(text: str) -> list[str]:
    return next(line for line in text.splitlines() if line.startswith("| recipe"))[1:-1].split("|")


def seeded(s: Store) -> str:
    for i, react in enumerate(("useful", "useful", "not")):
        alert(s, "a", stamp(DAYS[i]), "pushed", react)
    alert(s, "b", stamp(DAYS[3]), "more")
    alert(s, "b", stamp(DAYS[4]), "new")
    return build_report(s, END)


# ---- the numbers
def test_a_seeded_week_shows_the_counts_the_interval_and_the_reactions_of_each_recipe(store: Store) -> None:
    text = seeded(store)
    assert "Pushes this week: 3 of at most 21: ok" in text
    assert "Alerts: 5 (pushed 3, waiting 1, more 1, maybe 0, muted 0)" in text
    rows = table(text)
    assert [c.strip() for c in header(text)] == ["recipe", "alerts", "pushed", "useful", "not", "snooze", "ignored", "missed", "precision"]
    assert rows["a"] == ["3", "3", "2", "1", "0", "0", "0", "67 % (2 of 3; 95 % interval 21–94 %)"]
    assert rows["b"] == ["2", "0", "0", "0", "0", "0", "0", "no ratings yet"]
    assert rows["c"] == ["0", "0", "0", "0", "0", "0", "0", "no ratings yet"]  # a recipe with no alert is still a row


def test_the_week_is_named_by_its_first_and_last_day(store: Store) -> None:
    assert seeded(store).splitlines()[0] == "# Lantern report 2031-01-03 to 2031-01-09"


def test_an_empty_store_reports_zeros_and_says_there_is_nothing_to_cover(tmp_path: Path) -> None:
    s = Store(tmp_path / "e.db")
    text = build_report(s, END)
    s.close()
    assert "Pushes this week: 0 of at most 21: ok" in text and "Alerts: 0 (" in text
    assert "Evidence coverage: no alerts this week" in text and "Misses: 0" in text and table(text) == {}


def test_pushes_at_the_limit_are_ok_and_one_more_is_over(store: Store) -> None:
    for i in range(21):
        alert(store, "a", stamp(DAYS[i % 5], 1 + i // 5))
    assert "Pushes this week: 21 of at most 21: ok" in build_report(store, END)
    alert(store, "a", stamp(DAYS[0], 20))
    assert "Pushes this week: 22 of at most 21: OVER" in build_report(store, END)


def test_only_pushed_alerts_count_as_pushes(store: Store) -> None:
    for status in ("new", "more", "maybe", "muted"):
        alert(store, "a", stamp(DAYS[0]), status)
    assert "Pushes this week: 0 of at most 21: ok" in build_report(store, END)


def test_misses_are_the_alerts_you_marked_missed_and_they_are_not_in_the_precision(store: Store) -> None:
    alert(store, "a", stamp(DAYS[0]), react="useful")
    alert(store, "a", stamp(DAYS[1]), react="missed")
    alert(store, "b", stamp(DAYS[2]), react="missed")
    text = build_report(store, END)
    assert "Misses: 2" in text
    assert table(text)["a"][-1] == "100 % (1 of 1; 95 % interval 21–100 %)" and table(text)["a"][6] == "1"


def test_snooze_and_ignored_are_counted_but_are_not_a_rating(store: Store) -> None:
    alert(store, "a", stamp(DAYS[0]), react="snooze")
    alert(store, "a", stamp(DAYS[1]), react="ignored")
    row = table(build_report(store, END))["a"]
    assert row[4:7] == ["1", "1", "0"] and row[-1] == "no ratings yet"


def test_only_the_first_reaction_to_an_alert_counts(store: Store) -> None:
    a = alert(store, "a", stamp(DAYS[0]), react="useful")
    assert store.add_reaction(a, "not", time=stamp(DAYS[1])) is False
    row = table(build_report(store, END))["a"]
    assert row[2:4] == ["1", "0"]


def test_every_alert_with_a_stored_value_is_covered_and_one_without_is_not(store: Store) -> None:
    alert(store, "a", stamp(DAYS[0]))
    alert(store, "a", stamp(DAYS[1]))
    alert(store, "a", stamp(DAYS[2]), value=None)  # an alert whose evidence is a no-data row backs nothing
    assert "Evidence coverage: 2 of 3 alerts (67 %)" in build_report(store, END)


def test_full_coverage_says_so(store: Store) -> None:
    alert(store, "a", stamp(DAYS[0]))
    assert "Evidence coverage: 1 of 1 alerts (100 %)" in build_report(store, END)


def test_an_alert_of_a_recipe_that_is_no_longer_in_the_store_is_still_a_row(store: Store) -> None:
    alert(store, "gone", stamp(DAYS[0]))
    assert table(build_report(store, END))["gone"][0] == "1"


def test_a_recipe_name_cannot_forge_a_table_row_or_an_evidence_marker(store: Store) -> None:
    alert(store, "x | 9 | 9 [ev:1]\n| forged", stamp(DAYS[0]))
    text = build_report(store, END)
    assert "[ev:" not in text and "forged" not in table(text) and all("\n" not in k for k in table(text))
    assert all(len(cells) == 8 for cells in table(text).values())


# ---- the window
def test_the_window_starts_at_local_midnight_six_days_back_and_ends_before_the_end(store: Store) -> None:
    start, end = week_window(END)
    inside = [iso(start), iso(end - timedelta(microseconds=1))]
    outside = [iso(start - timedelta(microseconds=1)), iso(end)]
    for when in inside + outside:
        alert(store, "a", when)
    assert table(build_report(store, END))["a"][0] == "2"


def test_the_report_of_an_earlier_week_leaves_this_weeks_alerts_out(store: Store) -> None:
    seeded(store)
    earlier = build_report(store, END - timedelta(days=7))
    assert "Alerts: 0 (" in earlier and "# Lantern report 2030-12-27 to 2031-01-02" in earlier


# ---- the command
def seed_home() -> None:
    s = Store(db_path(home()))
    s.sync_recipes([rss_recipe(n) for n in ("a", "b", "c")])
    seeded(s)
    s.close()


def test_the_report_command_prints_the_report_of_the_week_that_ends_that_day_and_exits_0(tmp_path: Path) -> None:
    seed_home()
    code, out, err = cli(make_world(tmp_path), "report", "--date", "2031-01-09")
    assert (code, err) == (0, "")
    assert out.startswith("# Lantern report 2031-01-03 to 2031-01-09\n") and "Pushes this week: 3 of at most 21: ok" in out and table(out)["a"][0] == "3"


def test_the_report_command_without_a_date_ends_at_now(tmp_path: Path) -> None:
    seed_home()
    w = make_world(tmp_path)  # the stub clock reads 2031-01-02 03:04:05, a week before the seeded alerts
    code, out, _ = cli(w, "report")
    assert code == 0 and out.startswith("# Lantern report 2030-12-27 to 2031-01-02\n") and "Alerts: 0 (" in out


@pytest.mark.parametrize("date", ["2031-13-01", "yesterday", "2031-1-2", "", "2031-01-02T00:00"])
def test_a_date_that_is_not_a_date_is_a_usage_error_and_nothing_is_printed(tmp_path: Path, date: str) -> None:
    code, out, err = cli(make_world(tmp_path), "report", "--date", date)
    assert code == 2 and out == "" and "--date" in err


def test_the_report_command_takes_no_names(tmp_path: Path) -> None:
    assert cli(make_world(tmp_path), "report", "a")[0] == 2


def test_the_report_command_on_a_home_with_no_store_makes_one_and_reports_zeros(tmp_path: Path) -> None:
    code, out, _ = cli(make_world(tmp_path), "report")
    assert code == 0 and "Alerts: 0 (" in out and db_path(home()).exists()


# ---- /status names the recipes that found no data
@pytest.fixture
def api(tmp_path: Path) -> tuple[Store, TestClient]:
    s = Store(tmp_path / "s.db")
    s.sync_recipes([rss_recipe(n) for n in ("a", "b")])
    return s, TestClient(create_app(tmp_path / "s.db"), base_url="http://127.0.0.1:8500")


def test_status_lists_a_recipe_whose_newest_row_is_no_data_with_its_reason(api: tuple[Store, TestClient]) -> None:
    s, client = api
    s.add_evidence("a", "https://blog.example.org/f", "fetched", "ok", time=stamp(DAYS[0]))
    bad = s.add_evidence("a", "http://127.0.0.1:8100/", None, "address_not_public: 127.0.0.1 is not a public address", time=stamp(DAYS[1]))
    body = client.get("/status").json()
    assert body["failing"] == [{"recipe": "a", "evidence_id": bad, "time": stamp(DAYS[1]), "reason": "address_not_public: 127.0.0.1 is not a public address"}]


def test_a_recipe_that_read_fine_again_is_not_failing(api: tuple[Store, TestClient]) -> None:
    s, client = api
    s.add_evidence("a", "https://blog.example.org/f", None, "timeout: no answer", time=stamp(DAYS[0]))
    s.add_evidence("a", "https://blog.example.org/f", "fetched", "ok", time=stamp(DAYS[1]))
    assert client.get("/status").json()["failing"] == []


def test_a_store_with_no_failures_has_an_empty_failing_list_and_the_old_keys_stay(api: tuple[Store, TestClient]) -> None:
    _, client = api
    body = client.get("/status").json()
    assert body["failing"] == [] and {"recipes", "evidence", "alerts", "last_runs"} <= set(body)


def test_a_long_or_odd_reason_is_cut_to_one_line(api: tuple[Store, TestClient]) -> None:
    s, client = api
    s.add_evidence("b", "https://blog.example.org/f", None, "line one\nline two " + "x" * 500, time=stamp(DAYS[0]))
    reason = client.get("/status").json()["failing"][0]["reason"]
    assert "\n" not in reason and len(reason) <= 200
