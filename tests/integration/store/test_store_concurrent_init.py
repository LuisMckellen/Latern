"""C3: several processes open one new database together: the schema is made once and nobody sees 'database is locked'."""
import subprocess
import sys

from pathlib import Path

from lantern.store import Store

ROOT = Path(__file__).resolve().parents[3]

CODE = "import sys; from lantern.store import Store; s = Store(sys.argv[1]); s.add_evidence('r','u','v','e'); s.close()"


def test_eight_processes_init_one_database_together_twenty_times(tmp_path):
    for round_ in range(20):
        db = tmp_path / f"r{round_}" / "l.db"
        procs = [subprocess.Popen([sys.executable, "-c", CODE, str(db)], cwd=ROOT, stderr=subprocess.PIPE, text=True) for _ in range(8)]
        results = [(p.wait(timeout=60), (p.stderr.read() if p.stderr else "")) for p in procs]
        assert all(rc == 0 for rc, _ in results), results
        s = Store(db)
        assert len(s.all_evidence_ids()) == 8
        assert s.table_count("recipes") == 0
        s.close()
