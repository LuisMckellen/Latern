"""C3: two processes, each with its own Mowe, on ONE database file. No 'database is locked', one row per fetch."""
from __future__ import annotations

import json
import multiprocessing as mp

import pytest

from kit.mowe_stubs import c3_worker
from lantern.store import Store

N = 15


@pytest.mark.parametrize("round_no", range(5))
def test_two_mowe_processes_one_db_no_lock_one_row_per_fetch(tmp_path, round_no):
    db = tmp_path / f"shared-{round_no}.db"  # fresh file each round: concurrent first open too
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(2, timeout=60)
    out = ctx.Queue()
    procs = [ctx.Process(target=c3_worker, args=(str(db), label, N, barrier, out)) for label in ("p1", "p2")]
    for p in procs:
        p.start()
    results = [json.loads(out.get(timeout=60)) for _ in procs]
    for p in procs:
        p.join(timeout=60)
    alive = [p.is_alive() for p in procs]
    for p in procs:
        if p.is_alive():
            p.kill()
    assert alive == [False, False]
    errors = [r["error"] for r in results if r["error"]]
    assert errors == [], errors
    assert all("locked" not in str(r) for r in results)
    assert [p.exitcode for p in procs] == [0, 0]
    ids = [i for r in results for i in r["ids"]]
    assert len(ids) == 2 * N
    assert len(set(ids)) == 2 * N, "two processes got the same evidence id"
    store = Store(db)
    assert store.table_count("evidence") == 2 * N
    assert sorted(store.all_evidence_ids()) == sorted(ids)
    for r in results:
        for i, eid in enumerate(r["ids"]):
            row = store.get_evidence(eid)
            assert row is not None
            assert row["url"] == f"http://{r['label']}.example.org/item/{i}"
            assert row["value"] == "fetched"
            assert row["recipe"] == "c3"
