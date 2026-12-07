"""The `readme_audit` source through `run_recipe`: findings are evidence rows, each standing finding alerts once, a bad folder is a no-data row."""
from pathlib import Path

import pytest
from kit.fetch_kit import recipe, world

from lantern.config import load_config
from lantern.fetchers.run import run_recipe
from lantern.fetchers.source import check_fields
from lantern.seen import ItemIndex

README = "Reaches 93.5% accuracy.\nAlso 4x faster ([run](results/run.json)).\n"


def audit(folder: Path, name: str = "readme-audit"):
    return recipe({"type": "readme_audit", "folder": str(folder)}, name=name, allow=(), when="not seen_before", priority=3)


def go(w, rec, tmp_path: Path):
    return run_recipe(rec, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=w.clock.now())


def project(tmp_path: Path, readme: str = README) -> Path:
    root = tmp_path / "proj"
    (root / "results").mkdir(parents=True)
    (root / "results" / "run.json").write_text("{}", encoding="utf-8")
    (root / "README.md").write_text(readme, encoding="utf-8")
    return root


def test_an_unbacked_number_is_a_finding_and_a_backed_one_is_not(tmp_path: Path) -> None:
    w = world(tmp_path)
    res = go(w, audit(project(tmp_path)), tmp_path)
    assert res.status == "new" and [c.title for c in res.fired] == ["README claim with no results file: 93.5% (line 1) - Reaches 93.5% accuracy."]
    assert w.transport.seen == []  # no network


def test_a_standing_finding_alerts_once(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = project(tmp_path)
    assert len(go(w, audit(root), tmp_path).fired) == 1
    again = go(w, audit(root), tmp_path)
    assert again.status == "unchanged" and again.fired == []


def test_a_changed_claim_is_a_new_finding_and_a_line_that_only_moved_is_not(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = project(tmp_path)
    go(w, audit(root), tmp_path)
    (root / "README.md").write_text("# Title\n\n" + README, encoding="utf-8")  # moved down two lines
    assert go(w, audit(root), tmp_path).fired == []
    (root / "README.md").write_text(README.replace("93.5%", "97.1%"), encoding="utf-8")
    assert [c.title.split(" - ")[0] for c in go(w, audit(root), tmp_path).fired] == ["README claim with no results file: 97.1% (line 1)"]


def test_a_claim_gets_a_results_file_and_is_no_longer_a_finding(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = project(tmp_path, "Reaches 93.5% accuracy.\n")
    assert len(go(w, audit(root), tmp_path).fired) == 1
    (root / "README.md").write_text("Reaches 93.5% accuracy ([run](results/run.json)).\n", encoding="utf-8")
    assert go(w, audit(root), tmp_path).fired == []


def test_two_folders_with_the_same_line_are_two_findings(tmp_path: Path) -> None:
    w = world(tmp_path)
    a, b = project(tmp_path / "a", "99% sure.\n"), project(tmp_path / "b", "99% sure.\n")
    assert len(go(w, audit(a), tmp_path).fired) == 1 and len(go(w, audit(b), tmp_path).fired) == 1


def test_a_folder_without_a_readme_is_a_no_data_row(tmp_path: Path) -> None:
    w = world(tmp_path)
    (tmp_path / "empty").mkdir()
    res = go(w, audit(tmp_path / "empty"), tmp_path)
    assert res.status == "nodata" and res.code == "readme_missing" and res.fired == []


def test_a_folder_that_does_not_exist_is_a_no_data_row(tmp_path: Path) -> None:
    w = world(tmp_path)
    res = go(w, audit(tmp_path / "nowhere"), tmp_path)
    assert res.status == "nodata" and res.fired == []


@pytest.mark.parametrize("source,why", [
    ({"type": "readme_audit"}, "source.folder: required"),
    ({"type": "readme_audit", "folder": "relative/dir"}, "source.folder: must be an absolute"),
    ({"type": "readme_audit", "folder": "/x\x00y"}, "source.folder"),
    ({"type": "readme_audit", "folder": "/x", "extra": 1}, "source.extra"),
])
def test_a_bad_audit_source_is_named(source: dict, why: str) -> None:
    assert why in (check_fields(source) or "")


def test_a_bad_audit_source_run_is_a_no_data_row_not_a_crash(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = audit(tmp_path)
    rec.source["folder"] = "relative"
    assert go(w, rec, tmp_path).code == "bad_source"
