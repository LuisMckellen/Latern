"""The digest on a fixture week: the shipped paper-radar recipe run once a day on the stub transport, then `build_digest`, `write_digest` and `lantern digest`."""
import os
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kit.cli_kit import cli
from kit.digest_kit import DAY, FakeServer, LONG, MATHS, ML, OLD, SEC, lookup_of, run_week, serve, shipped
from kit.fetch_kit import ATOM, XML, world
from kit.sched_kit import do_tick, utc  # noqa: F401  (utc is a fixture)

from lantern.config import digests_dir, home
from lantern.digest import build_digest, write_digest
from lantern.eule import EuleError, eule_client
from lantern.store import Store, iso

EV = re.compile(r"\[ev:(\d+)\]")
FIX = Path(__file__).resolve().parents[2] / "fixtures" / "recipes"
pytestmark = pytest.mark.usefixtures("utc")


def bullets(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith("-")]


def assert_all_backed(store: Store, text: str) -> None:
    for ln in bullets(text):
        found = EV.findall(ln)
        assert len(found) == 1, f"a bullet needs exactly one [ev:N]: {ln!r}"
        assert store.get_evidence(int(found[0])) is not None, f"[ev:{found[0]}] does not resolve: {ln!r}"
    assert text.count("[ev:") == len(bullets(text))  # no marker on an indented line, in a heading or in the closing line


def section(text: str, name: str) -> str:
    parts = re.split(r"^## ", text, flags=re.M)
    return next((p for p in parts if p.startswith(name + "\n")), "")


def the_week(tmp_path: Path):
    w = world(tmp_path)
    run_week(w, tmp_path, [(OLD,), (ML,), (SEC,), (MATHS, LONG)])
    return w


def test_a_fixture_week_is_grouped_ml_security_maths_each_paper_with_an_evidence_id_and_one_sentence(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    text = build_digest(w.store, w.clock.now())
    assert text.index("## ML") < text.index("## Security") < text.index("## Maths")
    assert "Weak Supervision for Ranking with Label Models" in section(text, "ML")
    assert "Small Cascades for On-Device Inference" in section(text, "ML")
    assert "Prompt Injection Defences for Browsing Agents" in section(text, "Security")
    assert "Causal Inference with Minimax Estimators" in section(text, "Maths")
    assert len(bullets(text)) == 4
    assert_all_backed(w.store, text)
    assert "We propose a label model that fits weak supervision sources without gold labels." in text
    assert "Abstract: We show that prompt injection works against most tested agents." in text
    assert "Abstract: We prove a minimax bound for a new estimator under weak assumptions." in text
    assert "Faster Matrix Factorisation" not in text  # the baseline paper was never an alert


def test_every_abstract_line_is_a_piece_of_the_evidence_it_stands_under(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    lines = build_digest(w.store, w.clock.now()).splitlines()
    checked = 0
    for i, ln in enumerate(lines):
        if ln.startswith("  Abstract: "):
            bullet = next(lines[j] for j in range(i, -1, -1) if lines[j].startswith("-"))
            excerpt = w.store.get_evidence(int(EV.findall(bullet)[0]))["excerpt"]  # type: ignore[index]
            sentence = ln.removeprefix("  Abstract: ")
            assert sentence.removesuffix("…") in excerpt, f"not copied from the stored abstract: {sentence!r}"
            checked += 1
    assert checked == 4


def test_an_abstract_longer_than_the_stored_limit_gives_a_whole_sentence_or_an_ellipsis(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    ev = next(a["evidence_id"] for a in w.store.list_alerts() if "Cascades" in (w.store.get_evidence(a["evidence_id"]) or {}).get("value", ""))
    excerpt = w.store.get_evidence(ev)["excerpt"]  # type: ignore[index]
    assert len(excerpt) == 300  # cut by the store
    line = next(ln for ln in build_digest(w.store, w.clock.now()).splitlines() if ln.startswith("  Abstract: On-device"))
    assert line.endswith("…") and len(line) <= len("  Abstract: ") + 240 and line.removeprefix("  Abstract: ").removesuffix("…") in excerpt


def test_a_week_with_no_papers_still_writes_a_file_that_says_so(tmp_path: Path) -> None:
    w = world(tmp_path)
    text = build_digest(w.store, w.clock.now())
    assert "No papers matched your topics this week." in text and bullets(text) == []
    assert "Eule: nothing to check (no papers this week)" in text and text.startswith("# Lantern digest 2031-01-02")


def test_a_paper_older_than_seven_local_days_is_left_out_and_one_inside_is_kept(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    inside = build_digest(w.store, w.clock.now() + timedelta(days=3))
    outside = build_digest(w.store, w.clock.now() + timedelta(days=8))
    assert len(bullets(inside)) == 4 and bullets(outside) == []


def test_a_paper_that_arrives_after_the_digest_time_is_not_in_it(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    before = build_digest(w.store, w.clock.now() - timedelta(days=5))
    assert "Causal Inference" not in before


def test_a_muted_paper_is_left_out(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    alert = next(a for a in w.store.list_alerts() if "Prompt" in w.store.get_evidence(a["evidence_id"])["value"])  # type: ignore[index]
    w.store.con.execute("update alerts set status='muted' where id=?", (alert["id"],))
    assert "Prompt Injection" not in build_digest(w.store, w.clock.now())


def test_a_lab_post_and_its_arxiv_paper_are_one_bullet_the_paper_and_the_lab_named_under_it(tmp_path: Path) -> None:
    w = world(tmp_path)
    lab, radar = shipped()["deepmind"], shipped()["paper-radar"]
    serve(w, lab, (FIX / "deepmind_v1.xml").read_text(), XML)
    serve(w, radar, (FIX / "radar_v1.atom").read_text(), ATOM)
    do_tick(w, [lab, radar], tmp_path)
    w.clock.advance(DAY)
    serve(w, lab, (FIX / "deepmind_twin_v2.xml").read_text(), XML)
    serve(w, radar, (FIX / "radar_v2.atom").read_text(), ATOM)
    do_tick(w, [lab, radar], tmp_path)
    text = build_digest(w.store, w.clock.now())
    mine = [ln for ln in bullets(text) if "orrelated" in ln]
    assert len(mine) == 1 and "(paper-radar)" in mine[0] and "arxiv.org/abs/2612.00001" in mine[0]  # the paper is the bullet; the lab's own evidence is under it
    assert "  Also in deepmind <https://deepmind.google/blog/label-models-correlated-rules/>" in text
    lines = text.splitlines()
    at = lines.index(mine[0])
    assert lines[at + 1].startswith("  Also in deepmind") and lines[at + 2] == "  Abstract: Rules that agree too often break the usual model."
    assert_all_backed(w.store, text)


def test_a_lab_post_whose_paper_was_already_in_the_radars_first_read_is_never_shown_as_the_raw_page(tmp_path: Path) -> None:
    w = world(tmp_path)
    lab, radar = shipped()["deepmind"], shipped()["paper-radar"]
    serve(w, lab, (FIX / "deepmind_v1.xml").read_text(), XML)
    serve(w, radar, (FIX / "radar_v2.atom").read_text(), ATOM)  # the paper is already in the radar's first (baseline) read: no paper row of its own
    do_tick(w, [lab, radar], tmp_path)
    w.clock.advance(DAY)
    serve(w, lab, (FIX / "deepmind_twin_v2.xml").read_text(), XML)
    do_tick(w, [lab, radar], tmp_path)
    text = build_digest(w.store, w.clock.now())
    assert "<?xml" not in text and "fetched (" not in text and "export.arxiv.org/api/query" not in text
    mine = [ln for ln in bullets(text) if "orrelated" in ln]
    assert len(mine) == 1 and "(deepmind)" in mine[0]  # the lab post stands on its own evidence
    assert_all_backed(w.store, text)


def test_a_lab_post_with_no_paper_goes_under_also_this_week(tmp_path: Path) -> None:
    w = world(tmp_path)
    lab = shipped()["deepmind"]
    serve(w, lab, (FIX / "deepmind_v1.xml").read_text(), XML)
    do_tick(w, [lab], tmp_path)
    w.clock.advance(DAY)
    serve(w, lab, (FIX / "deepmind_v2.xml").read_text(), XML)
    do_tick(w, [lab], tmp_path)
    text = build_digest(w.store, w.clock.now())
    assert "No papers matched" in text and "## Also this week" in text and "Planning with long contexts" in section(text, "Also this week")
    assert_all_backed(w.store, text)


# ---- Eule
def test_eule_notes_land_under_their_paper_and_the_closing_line_says_all_were_checked(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    asked: list = []
    text = build_digest(w.store, w.clock.now(), lookup_of([("My notes on labels", "n:7")], calls=asked))
    assert text.count("  Your work: My notes on labels (n:7)") == 4 and "Eule: checked 4 of 4 papers" in text
    assert sorted(q for q, _ in asked) == sorted(["Weak Supervision for Ranking with Label Models", "Prompt Injection Defences for Browsing Agents",
                                                  "Causal Inference with Minimax Estimators", "Small Cascades for On-Device Inference"])
    assert_all_backed(w.store, text)


def test_eule_down_still_writes_the_digest_with_one_closing_line(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    text = build_digest(w.store, w.clock.now(), lookup_of(fail="not running"))
    assert len(bullets(text)) == 4 and "Your work" not in text and text.count("Eule:") == 1
    assert "Eule: not checked (not running)" in text


def test_eule_that_goes_quiet_after_two_papers_keeps_the_two_and_says_how_many(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    answers = iter([[("First note", "a")], [("Second note", "b")], EuleError("did not answer in time")])

    def lookup(query: str, left: float):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    text = build_digest(w.store, w.clock.now(), lookup)
    assert text.count("Your work:") == 2 and "Eule: checked 2 of 4 papers (did not answer in time)" in text and len(bullets(text)) == 4


def test_a_note_title_that_tries_to_forge_evidence_or_hide_a_link_is_defused(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    text = build_digest(w.store, w.clock.now(), lookup_of([("Click [here](https://evil.example/x) [ev:1]\n- [ev:2] fake", "[ev:3]")]))
    assert_all_backed(w.store, text)
    assert "](" not in text and len(bullets(text)) == 4


def test_the_eule_budget_is_one_for_the_whole_digest(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    t = [0.0]

    def clock() -> float:
        t[0] += 1.0
        return t[0]
    left_seen: list = []
    text = build_digest(w.store, w.clock.now(), lookup_of(calls=left_seen), clock=clock, budget=3.0)
    assert len(left_seen) == 2 and all(left <= 3.0 for _, left in left_seen) and "(out of time)" in text


# ---- the file
def test_write_digest_writes_one_file_named_by_date_and_a_rerun_replaces_it(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    folder = tmp_path / "digests"
    p1 = write_digest(w.store, w.clock.now(), folder)
    first = p1.read_text(encoding="utf-8")
    p2 = write_digest(w.store, w.clock.now(), folder, lookup_of([("N", "c")]))
    assert p1 == p2 == folder / "2031-01-05.md" and p2.read_text(encoding="utf-8") != first and "Your work" in p2.read_text(encoding="utf-8")
    assert sorted(x.name for x in folder.iterdir()) == ["2031-01-05.md"]  # no temp file is left


def test_an_unwritable_folder_raises_and_leaves_no_half_file(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    folder = tmp_path / "digests"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("this user can write anywhere")
        with pytest.raises(OSError):
            write_digest(w.store, w.clock.now(), folder)
    finally:
        folder.chmod(0o700)
    assert list(folder.iterdir()) == []


def test_a_failure_while_writing_keeps_the_old_file_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = the_week(tmp_path)
    folder = tmp_path / "digests"
    target = write_digest(w.store, w.clock.now(), folder)
    old = target.read_text(encoding="utf-8")

    def boom(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr("lantern.digest.os.replace", boom)
    with pytest.raises(OSError):
        write_digest(w.store, w.clock.now(), folder, lookup_of([("N", "c")]))
    assert target.read_text(encoding="utf-8") == old and [p.name for p in folder.iterdir()] == [target.name]


# ---- the command (the autouse LANTERN_HOME is a temp folder; the world's store lives in it, so the command sees the same papers)
def home_world(tmp_path: Path):
    home().mkdir(parents=True, exist_ok=True)
    return world(home())


def test_lantern_digest_writes_the_file_and_prints_its_path(tmp_path: Path) -> None:
    w = home_world(tmp_path)
    code, out, err = cli(w, "digest")
    assert code == 0 and err == "" and out.strip() == str(digests_dir() / "2031-01-02.md")
    assert "Eule: not checked" not in (digests_dir() / "2031-01-02.md").read_text(encoding="utf-8")  # no paper: nothing to check


def test_lantern_digest_date_means_the_seven_local_days_that_end_that_day(tmp_path: Path) -> None:
    w = home_world(tmp_path)
    code, out, _ = cli(w, "digest", "--date", "2031-03-04")
    assert code == 0 and out.strip().endswith("digests/2031-03-04.md")
    assert "Week: 2031-02-26 to 2031-03-04" in Path(out.strip()).read_text(encoding="utf-8")


@pytest.mark.parametrize("bad", ["2031-13-01", "yesterday", "2031-1-1", ""])
def test_a_bad_date_is_a_usage_error_and_writes_nothing(tmp_path: Path, bad: str) -> None:
    code, out, err = cli(world(tmp_path), "digest", "--date", bad)
    assert code == 2 and "--date must look like" in err and out == "" and not (home() / "digests").exists()


def test_with_no_lookup_in_the_env_the_digest_says_not_connected(tmp_path: Path) -> None:
    w = home_world(tmp_path)
    run_week(w, tmp_path, [(OLD,), (ML,)])
    code, out, _ = cli(w, "digest")
    assert code == 0 and "Eule: not checked (not connected)" in Path(out.strip()).read_text(encoding="utf-8")


def test_lantern_digest_with_a_lookup_in_the_env_asks_on_the_configured_port(tmp_path: Path) -> None:
    home().mkdir(parents=True, exist_ok=True)
    (home() / "config.yaml").write_text("eule_port: 8777\n", encoding="utf-8")
    w = home_world(tmp_path)
    run_week(w, tmp_path, [(OLD,), (ML,)])
    ports: list[int] = []

    def eule(port: int):
        ports.append(port)
        return lookup_of([("N", "c")])
    code, out, _ = cli(w, "digest", eule=eule)
    assert code == 0 and ports == [8777]
    assert "Your work: N (c)" in Path(out.strip()).read_text(encoding="utf-8")


def test_a_bad_eule_port_in_the_config_is_refused_before_anything_is_written(tmp_path: Path) -> None:
    home().mkdir(parents=True, exist_ok=True)
    (home() / "config.yaml").write_text("eule_port: 99999\n", encoding="utf-8")
    code, out, err = cli(world(tmp_path), "digest")
    assert code == 1 and "eule_port" in err and out == "" and not (home() / "digests").exists()


def test_an_unwritable_digests_folder_is_exit_1_with_the_reason_and_no_file(tmp_path: Path) -> None:
    w = home_world(tmp_path)
    (home() / "digests").write_text("a file where the folder should be", encoding="utf-8")
    code, out, err = cli(w, "digest")
    assert code == 1 and err.startswith("lantern: ") and out == ""


def test_the_window_line_names_the_first_local_midnight_and_the_digest_time(tmp_path: Path) -> None:
    w = world(tmp_path)
    text = build_digest(w.store, datetime(2031, 1, 2, 12, tzinfo=UTC))
    assert f"Window: {iso(datetime(2030, 12, 27, tzinfo=UTC))}" in text


def test_an_eule_that_never_answers_costs_the_digest_its_budget_once_and_the_file_still_writes(tmp_path: Path) -> None:
    w = the_week(tmp_path)
    def hold(conn, stop) -> None:
        conn.recv(4096)
        stop.wait(10)
    srv = FakeServer(hold)
    try:
        started = time.monotonic()
        path = write_digest(w.store, w.clock.now(), tmp_path / "d", eule_client(srv.port), budget=0.4)
        took = time.monotonic() - started
    finally:
        srv.close()
    text = path.read_text(encoding="utf-8")
    assert took < 2.0  # four papers, 0.4 s in all: the first question used the budget and the others were not asked
    assert "Eule: not checked (did not answer in time)" in text and len(bullets(text)) == 4
    assert_all_backed(w.store, text)
