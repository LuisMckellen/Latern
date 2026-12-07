"""End-phase break-it E6: a share below 100 % is never printed as "100 %" (199 of 200 alerts hides the one alert with no stored value)."""
from datetime import UTC, datetime
from pathlib import Path

from kit.sched_kit import rss_recipe

from lantern.report import build_report, precision_text
from lantern.store import Store, iso


def test_coverage_below_100_is_not_shown_as_100(tmp_path: Path) -> None:
    s = Store(tmp_path / "l.db")
    s.sync_recipes([rss_recipe("a")])
    end = datetime(2031, 1, 8, 12, tzinfo=UTC)
    t = iso(datetime(2031, 1, 7, 12, tzinfo=UTC))
    for i in range(200):
        ev = s.add_evidence("a", "https://blog.example.org/p%d" % i, None if i == 0 else f"t{i}", "x", time=t)
        s.add_alert("a", ev, status="more", time=t)
    line = next(x for x in build_report(s, end).splitlines() if x.startswith("Evidence coverage"))
    assert "199 of 200" in line and "(100 %)" not in line and "(99 %)" in line, line


def test_199_useful_of_200_is_not_100() -> None:
    assert precision_text(199, 1).startswith("99 % (199 of 200;")


def test_all_useful_is_still_100() -> None:
    assert precision_text(5, 0).startswith("100 % (5 of 5;")
