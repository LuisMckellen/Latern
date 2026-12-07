"""C3/D4: two and four processes (spawn) reacting with the same good token at once: exactly one wins, every loser gets Rejected (never a
StoreError or a crash), one reaction row; two processes calling ensure_nonce on a fresh alert end with ONE nonce."""
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kit.s5_kit import KEY, NONCE_A, nonce_worker, open_alert, oracle, react_worker, run_spawned, seed


@pytest.mark.parametrize("procs", [2, 4])
@pytest.mark.parametrize("round_", range(3))
def test_one_token_many_processes_one_win(tmp_path: Path, procs: int, round_: int) -> None:
    db, s, ev = seed(tmp_path)
    now = datetime(2031, 1, 2, 10, 0, tzinfo=UTC)
    aid = open_alert(s, ev, nonce=NONCE_A, created=now - timedelta(hours=1))
    token = oracle(KEY, aid, NONCE_A)
    results = run_spawned(react_worker, [(str(db), aid, token, now.isoformat())] * procs)
    errors = [r["error"] for r in results if r["error"]]
    assert errors == [], errors
    wins = [r for r in results if r["won"] is not None]
    assert len(wins) == 1 and wins[0]["won"] == aid, results
    # contract gap: the loser's reason is not fixed; any Rejected reason is accepted, never an error
    assert all(r["reason"] in ("not_open", "bad_token") for r in results if r["won"] is None), results
    spent = s.get_alert(aid)
    assert s.table_count("reactions") == 1 and spent is not None and spent["nonce"] is None
    s.close()


@pytest.mark.parametrize("round_", range(5))
def test_ensure_nonce_from_two_processes_gives_one_nonce(tmp_path: Path, round_: int) -> None:
    db, s, ev = seed(tmp_path)
    aid = s.add_alert("a", ev)
    results = run_spawned(nonce_worker, [(str(db), aid)] * 2)
    assert [r["error"] for r in results] == [None, None], results
    nonces = {r["nonce"] for r in results}
    assert len(nonces) == 1 and None not in nonces, results
    stored = s.get_alert(aid)
    assert stored is not None and stored["nonce"] == nonces.pop()
    s.close()
