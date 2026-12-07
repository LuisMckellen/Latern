"""End-phase security review I2: a folder name with U+0085 is audited as itself, not as the folder YAML folds it into."""
from pathlib import Path

import pytest
from kit.cli_kit import cli
from kit.sched_kit import utc, world  # noqa: F401

from lantern.config import db_path
from lantern.store import Store

pytestmark = pytest.mark.usefixtures("utc")


def test_the_evidence_comes_from_the_folder_that_was_named(tmp_path: Path) -> None:
    w = world(tmp_path)
    root = tmp_path / "a\x85b"
    root.mkdir()
    (root / "README.md").write_text("Reaches 93.5% accuracy.\n", encoding="utf-8")
    decoy = tmp_path / "a b"  # what YAML folds the name into
    decoy.mkdir()
    (decoy / "README.md").write_text("Nothing numeric here.\n", encoding="utf-8")
    code, out, err = cli(w, "audit", str(root))
    assert code == 0, err
    s = Store(db_path())
    try:
        row = s.con.execute("select value from evidence where recipe='readme-audit' and value like '%|%' limit 1").fetchone()
    finally:
        s.close()
    assert row is not None and row[0].startswith(str(root.resolve()) + "|")
