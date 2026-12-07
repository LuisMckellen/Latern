"""End-phase security review L2: tightening an old 0644 database never follows a planted -wal or -shm link to chmod a file outside the folder."""
import os
import stat
from pathlib import Path

from lantern.store import Store


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def test_a_wal_or_shm_symlink_is_left_alone(tmp_path: Path) -> None:
    home = tmp_path / "lh"
    home.mkdir()
    db = home / "lantern.db"
    Store(db).close()
    os.chmod(db, 0o644)
    outside = tmp_path / "outside.txt"
    outside.write_text("mine", encoding="utf-8")
    os.chmod(outside, 0o644)
    for suffix in ("-wal", "-shm"):
        (home / f"lantern.db{suffix}").symlink_to(outside)
    try:
        Store(db).close()
    except Exception:  # noqa: BLE001 - opening may fail on the planted link; the outside file is what matters
        pass
    assert mode(outside) == 0o644


def test_an_ordinary_old_database_is_still_tightened(tmp_path: Path) -> None:
    db = tmp_path / "lantern.db"
    Store(db).close()
    os.chmod(db, 0o644)
    Store(db).close()
    assert mode(db) == 0o600
