"""Break-it B3 and B5 (and the resolver deadline from B2)."""
import sqlite3
import time

import pytest

from kit.mowe_stubs import ALLOW, URL, make_world
from lantern.mowe import net
from lantern.store import StoreError


@pytest.mark.parametrize("big", [2**63, 2**70, -(2**70), 0, -1])
def test_b3_out_of_range_evidence_ids_answer_none(tmp_path, big):
    w = make_world(tmp_path)
    assert w.mowe.body("rcp", big) is None
    assert w.mowe.body(None, big) is None


def test_b5_a_locked_database_is_a_store_error_not_a_raw_sqlite_error(tmp_path):
    w = make_world(tmp_path)
    other = sqlite3.connect(tmp_path / "lantern.db", isolation_level=None)
    other.execute("begin immediate")
    w.store.con.execute("pragma busy_timeout=100")
    try:
        with pytest.raises(StoreError, match="locked"):
            w.mowe.fetch("rcp", URL, ALLOW)
    finally:
        other.execute("rollback")
        other.close()
    assert w.store.table_count("pages") == 0


def test_b2_a_resolver_that_never_answers_gives_up(monkeypatch):
    monkeypatch.setattr(net, "RESOLVE_TIMEOUT", 0.2)
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *a, **k: time.sleep(3))
    t0 = time.monotonic()
    with pytest.raises(OSError):
        net.system_resolver("slow.example.org")
    assert time.monotonic() - t0 < 1.5
