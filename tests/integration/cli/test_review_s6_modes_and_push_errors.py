"""Opus review of slices 5-6: the home folder is 0700 whichever command makes it, a store error in the push step keeps the pass's lines."""
import os
import stat
from pathlib import Path

import pytest
from kit.cli_kit import cli, env_for, write_recipe
from kit.sched_kit import set_feed, utc, world  # noqa: F401

from lantern.cli import main
from lantern.config import db_path, home
from lantern.store import Store, StoreError

pytestmark = pytest.mark.usefixtures("utc")


def mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def umask022():
    old = os.umask(0o022)
    yield
    os.umask(old)


def test_run_with_a_pusher_makes_the_home_folder_0700(tmp_path: Path, umask022) -> None:
    w = world(tmp_path)
    assert not home().exists()
    assert cli(w, "run", pusher=lambda: (lambda payload: None))[0] == 0
    assert mode(home()) == 0o700


def test_serve_makes_the_home_folder_0700(tmp_path: Path, umask022) -> None:
    w = world(tmp_path)
    assert not home().exists()
    env, _, _ = env_for(w, serve=lambda app, port: None)
    assert main(["serve"], env) == 0
    assert mode(home()) == 0o700


def test_a_store_error_in_the_push_step_still_prints_the_pass_and_says_why(tmp_path: Path, monkeypatch) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    set_feed(w, ("Old post",))
    assert cli(w, "run")[0] == 0
    set_feed(w, ("Old post", "Brand new post"))
    w.clock.sleep(2 * 3600)

    def locked(self, alert_id):
        raise StoreError("database is locked")

    monkeypatch.setattr(Store, "ensure_nonce", locked)
    code, out, err = cli(w, "run", pusher=lambda: (lambda payload: None))
    assert code == 1
    assert "alerts: 1 queued" in out
    assert "database is locked" in err
    s = Store(db_path())
    try:
        assert len(s.list_alerts(None, None, 100)) == 1  # the alert itself is saved
    finally:
        s.close()
