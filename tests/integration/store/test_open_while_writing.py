"""Opening a store whose schema is current must not wait for another writer: the API opens one per request and must keep answering reads while a reaction is being written."""
import sqlite3
import threading
from pathlib import Path

from lantern.store import Store


def test_open_does_not_wait_for_a_writer_when_the_schema_is_current(tmp_path: Path) -> None:
    db = tmp_path / "l.db"
    Store(db).close()  # schema made
    writer = sqlite3.connect(db, isolation_level=None)
    writer.execute("begin immediate")
    counted: list[int] = []

    def read() -> None:  # a Store lives and dies in one thread
        s = Store(db)
        try:
            counted.append(s.table_count("alerts"))
        finally:
            s.close()
    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(3)
    try:
        assert not t.is_alive(), "Store() waited for the writer's lock"
        assert counted == [0]
    finally:
        writer.execute("rollback")
        writer.close()
        t.join(35)
