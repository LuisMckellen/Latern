"""`lantern audit FOLDER...`: the findings are printed, recorded and alerted like any recipe's; nothing in the folder is changed."""
from pathlib import Path

import pytest
from kit.cli_kit import cli, write_recipe
from kit.sched_kit import utc, world  # noqa: F401

from lantern.config import db_path
from lantern.store import Store

pytestmark = pytest.mark.usefixtures("utc")


def project(tmp_path: Path, readme: str, name: str = "proj") -> Path:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text(readme, encoding="utf-8")
    return root


def alerts() -> list[dict]:
    s = Store(db_path())
    try:
        return s.list_alerts(None, None, 100)
    finally:
        s.close()


def test_audit_prints_each_claim_with_no_results_file_and_queues_an_alert(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = project(tmp_path, "Reaches 93.5% accuracy.\nBacked 2x ([r](r.json)).\n")
    (root / "r.json").write_text("{}", encoding="utf-8")
    code, out, err = cli(w, "audit", str(root))
    assert code == 0 and err == ""
    assert "93.5% (line 1)" in out and "2x" not in out
    assert "1 new" in out and [a["status"] for a in alerts()] == ["new"]


def test_a_second_audit_still_lists_the_standing_finding_but_alerts_nothing_new(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = project(tmp_path, "Reaches 93.5% accuracy.\n")
    cli(w, "audit", str(root))
    code, out, _ = cli(w, "audit", str(root))
    assert code == 0 and "93.5% (line 1)" in out and "0 new" in out and len(alerts()) == 1


def test_a_folder_that_is_not_a_folder_exits_2_and_runs_nothing(tmp_path: Path) -> None:
    w = world(tmp_path)
    f = tmp_path / "a-file"
    f.write_text("x", encoding="utf-8")
    code, out, err = cli(w, "audit", str(tmp_path / "nowhere"))
    assert code == 2 and "not a folder" in err and out == ""
    assert cli(w, "audit", str(f))[0] == 2
    assert cli(w, "audit")[0] == 2  # at least one folder


def test_a_folder_without_a_readme_is_an_error_line_and_exit_1_while_the_others_still_run(tmp_path: Path) -> None:
    w = world(tmp_path)
    (tmp_path / "bare").mkdir()
    good = project(tmp_path, "Reaches 93.5% accuracy.\n")
    code, out, err = cli(w, "audit", str(tmp_path / "bare"), str(good))
    assert code == 1 and "readme_missing" in err and "93.5%" in out


def test_audit_never_writes_into_the_audited_folder(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = project(tmp_path, "Reaches 93.5% accuracy.\n")
    before = sorted(p.name for p in root.iterdir())
    cli(w, "audit", str(root))
    assert sorted(p.name for p in root.iterdir()) == before and (root / "README.md").read_text() == "Reaches 93.5% accuracy.\n"


def test_audit_does_not_touch_the_network(tmp_path: Path) -> None:
    w = world(tmp_path)
    cli(w, "audit", str(project(tmp_path, "5x faster.\n")))
    assert w.transport.seen == []


def test_audit_is_listed_in_the_help(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    w = world(tmp_path)
    assert cli(w, "--help")[0] == 0
    assert "audit" in capsys.readouterr().out


def test_an_audit_between_two_passes_leaves_the_shipped_recipes_and_the_alert_count_alone(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    root = project(tmp_path, "Reaches 93.5% accuracy.\n")
    cli(w, "audit", str(root))
    assert cli(w, "run", "blog")[0] == 0
    s = Store(db_path())
    try:
        before = s.recipe_names()
        times = [r[0] for r in s.con.execute("select time from evidence where recipe = 'blog' order by id")]
    finally:
        s.close()
    code, out, _ = cli(w, "audit", str(root))
    s = Store(db_path())
    try:
        assert code == 0 and "0 new" in out and len(alerts()) == 1
        assert s.recipe_names() == before == ["blog", "readme-audit"]
        assert [r[0] for r in s.con.execute("select time from evidence where recipe = 'blog' order by id")] == times
    finally:
        s.close()


def test_a_folder_name_with_an_emoji_is_audited_and_alerts_like_any_other(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = project(tmp_path, "Reaches 93.5% accuracy.\n", name="proj \U0001F600")
    code, out, err = cli(w, "audit", str(root))
    assert code == 0 and err == "" and "1 new" in out and [a["status"] for a in alerts()] == ["new"]
