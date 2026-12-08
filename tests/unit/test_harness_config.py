"""harness.toml names the notes repo and lantern's hand-over folder, so `merge-check` finds the builds row and the tests file (R20).
Tmp folders stand in for the main checkout and the notes repo next to it; no git, no process."""
import tomllib
from pathlib import Path

from kit.gate_dirs import gate_dirs

REPO = Path(__file__).resolve().parents[2]


def _real_toml() -> dict:
    return tomllib.loads((REPO / "harness.toml").read_text(encoding="utf-8"))


def _layout(tmp_path: Path) -> Path:
    """A main checkout `<tmp>/lantern` with the notes repo `<tmp>/CLAUDE` beside it, as on the PC."""
    main = tmp_path / "lantern"
    main.mkdir()
    (tmp_path / "CLAUDE" / "projects" / "lantern" / "handoffs").mkdir(parents=True)
    return main


def test_both_sections_resolve_from_the_main_checkout(tmp_path):
    raw = _real_toml()
    main = _layout(tmp_path)
    found, problems = gate_dirs(raw, main)
    assert problems == []
    assert found["notes"] == (tmp_path / "CLAUDE").resolve()
    assert found["handover"] == found["notes"] / "projects" / raw["name"] / "handoffs"


def test_the_dirs_do_not_depend_on_the_folder_the_test_runs_in(tmp_path, monkeypatch):
    main = _layout(tmp_path)
    elsewhere = tmp_path / "elsewhere" / "deep"
    elsewhere.mkdir(parents=True)
    monkeypatch.chdir(elsewhere)
    found, problems = gate_dirs(_real_toml(), main)
    assert problems == []
    assert found["notes"] == (tmp_path / "CLAUDE").resolve()


def test_a_missing_handover_section_is_reported_not_skipped(tmp_path):
    raw = _real_toml()
    del raw["handover"]
    found, problems = gate_dirs(raw, _layout(tmp_path))
    assert problems == ["[handover] missing in harness.toml"]
    assert "handover" not in found and "notes" in found


def test_a_missing_notes_section_is_reported_not_skipped(tmp_path):
    raw = _real_toml()
    del raw["notes"]
    _, problems = gate_dirs(raw, _layout(tmp_path))
    assert problems == ["[notes] missing in harness.toml"]


def test_an_empty_or_wrongly_typed_dir_is_reported(tmp_path):
    raw = _real_toml()
    raw["notes"] = {"dir": "   "}
    raw["handover"] = {"dir": 5}
    found, problems = gate_dirs(raw, _layout(tmp_path))
    assert problems == ["[notes] dir missing or empty", "[handover] dir missing or empty"]
    assert found == {}


def test_a_dir_that_is_not_on_disk_is_reported(tmp_path):
    main = tmp_path / "lantern"
    main.mkdir()
    (tmp_path / "CLAUDE").mkdir()               # the notes repo exists, lantern's hand-over folder does not
    _, problems = gate_dirs(_real_toml(), main)
    assert len(problems) == 1 and problems[0].startswith("[handover] dir ../CLAUDE/projects/lantern/handoffs is not a folder")
