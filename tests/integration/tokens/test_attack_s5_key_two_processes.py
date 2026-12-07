"""C3: two (and four) processes create the key on a new folder at the same moment: one key, the same bytes for all, mode 0600."""
import os
import stat
from pathlib import Path

import pytest
from kit.s5_kit import key_worker, run_spawned


@pytest.mark.parametrize("procs", [2, 4])
@pytest.mark.parametrize("round_no", range(5))
def test_processes_racing_a_new_folder_end_with_one_key(tmp_path: Path, round_no: int, procs: int) -> None:
    folder = tmp_path / f"state-{round_no}"
    results = run_spawned(key_worker, [(str(folder),)] * procs)
    errors = [r["error"] for r in results if r["error"]]
    assert errors == [], errors
    keys = {r["key"] for r in results}
    assert len(keys) == 1
    p = folder / "hmac.key"
    assert p.read_text() == keys.pop() + "\n"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert {q.name for q in folder.iterdir()} == {"hmac.key"}
