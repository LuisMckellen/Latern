"""The push lock: one pass at a time per database, and a lock that cannot be taken means no push (fail closed), never a crash or a double push."""
import fcntl
import os
from pathlib import Path

from kit.s5_kit import BASE, KEY, alert_of, open_alert, seed

from lantern.push import push_pending


def _lock_path(db: Path) -> Path:
    return db.with_name(db.name + ".push.lock")


def test_a_pass_that_finds_the_lock_held_pushes_nothing_and_keeps_the_alerts(tmp_path: Path) -> None:
    db, s, ev = seed(tmp_path)
    aid = open_alert(s, ev, nonce=None, status="new")
    fd = os.open(_lock_path(db), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    sent: list[dict] = []
    try:
        res = push_pending(s, sent.append, KEY, BASE)
    finally:
        os.close(fd)
    assert sent == [] and res.sent == [] and res.kept == []
    assert alert_of(s, aid)["status"] == "new" and alert_of(s, aid)["nonce"] is None


def test_the_lock_is_released_after_a_pass(tmp_path: Path) -> None:
    db, s, ev = seed(tmp_path)
    open_alert(s, ev, nonce=None, status="new")
    sent: list[dict] = []
    push_pending(s, sent.append, KEY, BASE)
    fd = os.open(_lock_path(db), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises if the pass left it held
    finally:
        os.close(fd)
    assert len(sent) == 1


def test_a_lock_that_cannot_be_opened_means_no_push(tmp_path: Path) -> None:
    db, s, ev = seed(tmp_path)
    aid = open_alert(s, ev, nonce=None, status="new")
    _lock_path(db).mkdir()  # a folder where the lock file should be
    sent: list[dict] = []
    res = push_pending(s, sent.append, KEY, BASE)
    assert sent == [] and res.sent == [] and alert_of(s, aid)["status"] == "new"
