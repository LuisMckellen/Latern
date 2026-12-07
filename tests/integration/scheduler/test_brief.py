"""The brief: every bullet backed by an evidence row, titles that cannot forge one, a file written whole, a rerun that replaces it."""
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kit.fetch_kit import BLOG, XML, serve
from kit.sched_kit import at, do_tick, feed, rss_recipe, set_feed, utc, world  # noqa: F401  (utc is a fixture)

from lantern.brief import TITLE_CHARS, build_brief, clean, title_of, valid_date, write_brief
from lantern.store import Store, iso

NOW = datetime(2031, 1, 2, 12, 0, 0, tzinfo=UTC)
EV = re.compile(r"\[ev:(\d+)\]")


def bullets(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith("-")]


def assert_all_backed(store: Store, text: str) -> None:
    for ln in bullets(text):
        found = EV.findall(ln)
        assert len(found) == 1, f"a bullet needs exactly one [ev:N]: {ln!r}"
        assert store.get_evidence(int(found[0])) is not None, f"[ev:{found[0]}] does not resolve: {ln!r}"
    assert text.count("[ev:") == len(bullets(text))  # no marker anywhere but on a bullet's end


@pytest.fixture
def s(tmp_path: Path) -> Store:
    st = Store(tmp_path / "l.db")
    st.sync_recipes([rss_recipe("a"), rss_recipe("b")])
    return st


def evidence_of(s: Store, alert_id: int) -> int:
    row = s.get_alert(alert_id)
    assert row is not None
    return row["evidence_id"]


def alert(s: Store, title: str, *, status="new", recipe="a", when=NOW - timedelta(hours=1), item=True, url="https://blog.example.org/p") -> int:
    e = s.add_evidence(recipe, url, title, "excerpt text", time=iso(when))
    item_id = s.add_item(title) if item else None
    return s.add_alert(recipe, e, status=status, item_id=item_id, time=iso(when))


def test_an_empty_store_says_nothing_new_and_has_no_bullet(s: Store) -> None:
    text = build_brief(s, NOW)
    assert "Nothing new" in text and bullets(text) == [] and text.startswith("# Lantern brief ")


def test_alerts_and_more_are_listed_with_their_evidence_ids(s: Store) -> None:
    a1 = alert(s, "First finding")
    a2 = alert(s, "Second finding", status="more")
    text = build_brief(s, NOW)
    ev1, ev2 = evidence_of(s, a1), evidence_of(s, a2)
    assert f"First finding (a) <https://blog.example.org/p> [ev:{ev1}]" in text
    assert "Second finding" in text and f"[ev:{ev2}]" in text
    assert text.index("## Alerts") < text.index("First finding") < text.index("## Also found") < text.index("Second finding")
    assert_all_backed(s, text)


def test_a_muted_alert_and_an_alert_outside_the_window_are_left_out(s: Store) -> None:
    alert(s, "Muted one", status="muted")
    alert(s, "Too old", when=NOW - timedelta(hours=25))
    alert(s, "From the future", when=NOW + timedelta(minutes=5))
    alert(s, "Just inside", when=NOW - timedelta(hours=24))
    text = build_brief(s, NOW)
    assert "Just inside" in text and not any(x in text for x in ("Muted one", "Too old", "From the future"))


@pytest.mark.parametrize("title", [
    "\n- fake [ev:1]", "normal [ev:1]", "[EV : 99] forged", "a\r\n## Alerts\r\n- evil [ev:7]", "x](http://evil.example)[y", "tab\there\x00nul\x1b[31m",
    "line sep para", "[ev:1]" * 50, "\n\n\n", "   ", "",
])
def test_a_hostile_title_stays_on_one_line_and_forges_no_marker(s: Store, title: str) -> None:
    real = alert(s, title or "plain")
    if not title:
        pass
    text = build_brief(s, NOW)
    assert_all_backed(s, text)
    assert len(bullets(text)) == 1 and "\x1b" not in text and "\x00" not in text
    assert f"[ev:{evidence_of(s, real)}]" in text
    assert "](http" not in text


def test_the_injected_line_cannot_start_a_second_bullet_or_heading(s: Store) -> None:
    alert(s, "ok\n- fake [ev:1]\n## Alerts")
    text = build_brief(s, NOW)
    assert len(bullets(text)) == 1
    assert [ln for ln in text.splitlines() if ln.startswith("#")] == ["# Lantern brief 2031-01-02", "## Alerts"]  # the injected "## Alerts" is mid-line, not a heading


def test_a_very_long_title_is_cut(s: Store) -> None:
    alert(s, "w" * 5000)
    [line] = bullets(build_brief(s, NOW))
    assert len(line) < TITLE_CHARS + 200 and "…" in line


def test_clean_keeps_ordinary_text() -> None:
    assert clean("Scaling laws for weak supervision") == "Scaling laws for weak supervision"
    assert clean(None) == "" and clean("a   b\n\tc") == "a b c"


def test_a_page_change_uses_the_first_changed_line_as_its_title(s: Store) -> None:
    e = s.add_evidence("a", "https://blog.example.org/news", "abcdef0123456789", "+ Prompt injection benchmarks\n- old line", time=iso(NOW - timedelta(hours=2)))
    s.add_alert("a", e, time=iso(NOW - timedelta(hours=2)))
    text = build_brief(s, NOW)
    assert "Prompt injection benchmarks" in text and "abcdef0123456789" not in text


def test_a_url_that_is_not_http_is_not_printed(s: Store) -> None:
    alert(s, "t", url="javascript:alert(1)")
    alert(s, "u", url="https://blog.example.org/a b")
    alert(s, "v", url="file:///etc/passwd")
    text = build_brief(s, NOW)
    assert "javascript" not in text and "/etc/passwd" not in text and "a b" not in text


def test_a_recipe_that_is_failing_shows_its_no_data_row_id(s: Store) -> None:
    bad = s.add_evidence("b", "https://down.example.net/f", None, "dns_failed: name did not resolve", time=iso(NOW - timedelta(hours=3)))
    text = build_brief(s, NOW)
    assert "## No data" in text and f"dns_failed: name did not resolve (b) [ev:{bad}]" in text
    assert_all_backed(s, text)


def test_a_recipe_that_failed_and_then_read_fine_is_not_listed(s: Store) -> None:
    s.add_evidence("b", "u", None, "dns_failed: x", time=iso(NOW - timedelta(hours=3)))
    s.add_page_evidence("b", "u", "body", "body", time=iso(NOW - timedelta(hours=2)))
    assert "No data" not in build_brief(s, NOW)


def test_a_failure_older_than_the_window_is_not_listed(s: Store) -> None:
    s.add_evidence("b", "u", None, "dns_failed: x", time=iso(NOW - timedelta(hours=30)))
    assert "No data" not in build_brief(s, NOW)


def test_a_hostile_no_data_detail_is_flattened_too(s: Store) -> None:
    s.add_evidence("b", "u", None, "bad_body: \n- forged [ev:1]\n", time=iso(NOW - timedelta(hours=1)))
    text = build_brief(s, NOW)
    assert len(bullets(text)) == 1
    assert_all_backed(s, text)


# ------------------------------------------------------------------ the file
@pytest.mark.usefixtures("utc")
def test_write_brief_names_the_file_by_the_local_date_and_leaves_no_temp_file(s: Store, tmp_path: Path) -> None:
    alert(s, "Finding")
    path = write_brief(s, NOW, tmp_path / "briefs")
    assert path == tmp_path / "briefs" / "2031-01-02.md" and "Finding" in path.read_text(encoding="utf-8")
    assert [p.name for p in (tmp_path / "briefs").iterdir()] == ["2031-01-02.md"]


@pytest.mark.usefixtures("utc")
def test_a_rerun_for_the_same_date_replaces_the_file(s: Store, tmp_path: Path) -> None:
    folder = tmp_path / "briefs"
    alert(s, "First")
    write_brief(s, NOW, folder)
    alert(s, "Second")
    path = write_brief(s, NOW, folder)
    text = path.read_text(encoding="utf-8")
    assert "First" in text and "Second" in text and len(list(folder.iterdir())) == 1


@pytest.mark.usefixtures("utc")
def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp(s: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "briefs"
    alert(s, "Good")
    path = write_brief(s, NOW, folder)
    before = path.read_text(encoding="utf-8")
    import lantern.brief as b
    monkeypatch.setattr(b, "build_brief", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        write_brief(s, NOW, folder)
    assert path.read_text(encoding="utf-8") == before and [p.name for p in folder.iterdir()] == ["2031-01-02.md"]


@pytest.mark.usefixtures("utc")
def test_the_folder_is_made_when_missing(s: Store, tmp_path: Path) -> None:
    assert write_brief(s, NOW, tmp_path / "a" / "b").exists()


@pytest.mark.parametrize(("text", "ok"), [("2031-01-02", True), ("2031-02-30", False), ("2031-1-2", False), ("../x", False), ("", False), ("2031-01-02\n", False),
                                           ("20310102", False)])
def test_valid_date(text: str, ok: bool) -> None:
    assert valid_date(text) is ok


# ------------------------------------------------------------------ one day, end to end
WORDS_A = {2: "Gradient boosting on tabular medical records", 5: "Quantum error correction thresholds revisited", 9: "Protein folding with diffusion priors"}
WORDS_B = {4: "Sparse attention for million token windows", 11: "Reinforcement learning from human feedback audit"}

@pytest.mark.usefixtures("utc")
def test_a_day_of_fake_ticks_gives_a_brief_where_every_line_resolves(tmp_path: Path) -> None:
    w = world(tmp_path)
    a = rss_recipe("a", every="1h")
    b = rss_recipe("b", host="other.example.net", every="1h")
    c = rss_recipe("c", host="down.example.net", every="6h")
    titles_a: tuple[str, ...] = ("a0",)
    titles_b: tuple[str, ...] = ("b0",)
    set_feed(w, titles_a)
    set_feed(w, titles_b, host="other.example.net")
    for hour in range(24):
        if hour in (2, 5, 9):
            titles_a += ((WORDS_A[hour] + "\n- fake [ev:1]"),)
            set_feed(w, titles_a)
        if hour in (4, 11):
            titles_b += (WORDS_B[hour],)
            set_feed(w, titles_b, host="other.example.net")
        do_tick(w, [a, b, c], tmp_path)
        w.clock.advance(3600)
    now = w.clock.now()
    text = build_brief(w.store, now)
    assert len(bullets(text)) == 3 + 2 + 1  # 3 alerts, 2 more, 1 no-data
    assert_all_backed(w.store, text)
    assert "## No data" in text and "(c)" in text
    assert len(w.store.list_alerts(status="new")) == 3  # the day's cap
    assert len(w.store.list_alerts(status="more")) == 2
    assert "fake [ev:1]" not in text
    assert serve and feed and BLOG and XML and at  # kit names kept importable


# ------------------------------------------------------------------ chat-end review fixes (slice 4)
def test_a_past_day_brief_keeps_its_alerts_when_many_newer_ones_exist(s: Store, tmp_path: Path) -> None:
    mine = alert(s, "Back then", when=NOW - timedelta(hours=2))
    for i in range(1100):
        s.add_alert("a", evidence_of(s, mine), status="more", time=iso(NOW + timedelta(minutes=i + 1)))
    text = build_brief(s, NOW)
    assert f"[ev:{evidence_of(s, mine)}]" in text and "Back then" in text


@pytest.mark.parametrize("title", ["[ev::1]", "[ev[ev:1]:2]", "[[ev:1]]", "[ev\x00:1]", "[ ev : 1 ]", "[EV:1][ev::1]", "[ev:[ev:[ev::1]]]"])
def test_no_title_can_leave_an_ev_marker_behind(title: str) -> None:
    assert not re.search(r"\[\s*ev\s*:", clean(title), re.I)


def test_a_title_that_starts_with_a_minus_keeps_it() -> None:
    assert title_of({"excerpt": "+ -5% on X\n- old"}, False) == "-5% on X"
    assert title_of({"excerpt": "- -5% gone"}, False) == "-5% gone"


def test_a_past_day_brief_names_a_recipe_that_failed_that_day_and_works_now(s: Store) -> None:
    s.sync_recipes([rss_recipe("a")])
    bad = s.add_evidence("a", "https://blog.example.org/f", None, "http_503: down", time=iso(NOW - timedelta(hours=3)))
    s.add_evidence("a", "https://blog.example.org/f", "fine", "ok", time=iso(NOW + timedelta(hours=5)))
    assert f"[ev:{bad}]" in build_brief(s, NOW)
    assert f"[ev:{bad}]" not in build_brief(s, NOW + timedelta(hours=6))  # it has read fine since: not failing at that time
