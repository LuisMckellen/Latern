"""Security review S5 (low): the database holds the reaction nonces, so a new database and its folder are private to the user, whatever the umask."""
import logging
import os
import stat
from pathlib import Path

import pytest

from lantern.store import Store


@pytest.fixture
def loose_umask():
    old = os.umask(0o022)
    yield
    os.umask(old)


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def test_a_new_database_and_its_folder_are_private(tmp_path: Path, loose_umask) -> None:
    db = tmp_path / "fresh" / "lantern.db"
    s = Store(db)
    s.close()
    assert mode(db.parent) == 0o700 and mode(db) == 0o600
    for extra in ("-wal", "-shm"):
        side = db.with_name(db.name + extra)
        assert not side.exists() or mode(side) == 0o600


def test_an_existing_database_open_to_others_is_tightened_to_0600_with_one_log_line(tmp_path: Path, loose_umask, caplog) -> None:
    db = tmp_path / "lantern.db"
    db.touch(mode=0o644)
    with caplog.at_level(logging.INFO, logger="lantern.store"):
        Store(db).close()
    assert mode(db) == 0o600
    lines = [r.getMessage() for r in caplog.records if r.name == "lantern.store"]
    assert len(lines) == 1 and str(db) in lines[0] and "0644" in lines[0] and "0600" in lines[0]


def test_old_wal_and_shm_files_of_a_loose_database_are_tightened_too(tmp_path: Path, loose_umask) -> None:
    db = tmp_path / "lantern.db"
    db.touch(mode=0o644)
    for extra in ("-wal", "-shm"):
        db.with_name(db.name + extra).touch(mode=0o666)
    Store(db).close()
    for extra in ("", "-wal", "-shm"):
        side = db.with_name(db.name + extra)
        assert not side.exists() or mode(side) == 0o600


@pytest.mark.parametrize("private", [0o600, 0o400])
def test_a_database_that_is_already_private_is_left_alone_and_nothing_is_logged(tmp_path: Path, loose_umask, caplog, private: int) -> None:
    db = tmp_path / "lantern.db"
    Store(db).close()
    db.chmod(private)
    with caplog.at_level(logging.INFO, logger="lantern.store"):
        Store(db).close()
    assert mode(db) == private and [r for r in caplog.records if r.name == "lantern.store"] == []


def test_a_database_that_cannot_be_tightened_still_opens_and_the_log_says_it_failed(tmp_path: Path, loose_umask, caplog, monkeypatch) -> None:
    db = tmp_path / "lantern.db"
    db.touch(mode=0o644)

    def refuse(*a, **k):
        raise PermissionError("not yours")
    monkeypatch.setattr(os, "chmod", refuse)
    with caplog.at_level(logging.INFO, logger="lantern.store"):
        Store(db).close()
    assert mode(db) == 0o644
    lines = [r.getMessage() for r in caplog.records if r.name == "lantern.store"]
    assert len(lines) == 1 and "could not" in lines[0]
