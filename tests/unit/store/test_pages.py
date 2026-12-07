"""The pages table (slice 2): one evidence row and its page text, written together or not at all."""
import sqlite3

import pytest

from lantern.store import SCHEMA_VERSION, Store, StoreError


def test_page_evidence_roundtrip(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_page_evidence("r", "http://www.example.org/x", "hello body", "hello")
    row = s.get_evidence(eid)
    assert row is not None and row["value"] == "fetched" and row["excerpt"] == "hello"
    assert s.get_page_body(eid) == "hello body"
    assert s.table_count("pages") == 1


def test_missing_page_body_is_none(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_evidence("r", "u", None, "refused")
    assert s.get_page_body(eid) is None
    assert s.get_page_body(9999) is None


def test_pages_are_append_only(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_page_evidence("r", "u", "body")
    with pytest.raises(StoreError, match="append-only"):
        s.raw_execute("update pages set body='x' where evidence_id=?", (eid,))
    with pytest.raises(StoreError, match="append-only"):
        s.raw_execute("delete from pages where evidence_id=?", (eid,))
    assert s.get_page_body(eid) == "body"


def test_failed_page_insert_leaves_no_evidence_row(tmp_path):
    s = Store(tmp_path / "l.db")
    with pytest.raises(StoreError):
        s.add_page_evidence("r", "u", None)  # type: ignore[arg-type]  # body is not null
    assert s.table_count("evidence") == 0 and s.table_count("pages") == 0
    s.add_page_evidence("r", "u", "ok")  # the store is still usable (no dangling transaction)
    assert s.table_count("evidence") == 1


def test_v1_database_migrates_to_v2_and_keeps_its_rows(tmp_path):
    db = tmp_path / "old.db"
    s = Store(db)
    keep = s.add_evidence("r", "u", 1, "old row")
    s.close()
    con = sqlite3.connect(db)
    con.executescript("drop trigger pages_no_update; drop trigger pages_no_delete; drop table pages; pragma user_version=1;")
    con.close()
    s2 = Store(db)
    assert s2.get_evidence(keep) is not None
    eid = s2.add_page_evidence("r", "u2", "new body")
    assert s2.get_page_body(eid) == "new body"
    s2.close()
    con = sqlite3.connect(db)
    assert con.execute("pragma user_version").fetchone()[0] == SCHEMA_VERSION == 2
    con.close()
