"""End phase: mutation testing collects the suite once to warm up, then again for every mutant, in ONE interpreter.
pytest escapes an explicit parametrize id that holds a backslash or a non-ASCII letter once more on each collection,
so on the second pass those ids changed, the asked-for id was "not found" (pytest exit 4) and the mutant counted as a
worker error (mutmut exit 35) instead of killed or survived."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

TWICE = """
import sys, pytest
class Ids:
    def __init__(self): self.ids = []
    def pytest_collection_modifyitems(self, items): self.ids = [i.nodeid for i in items]
runs = []
for _ in range(2):
    c = Ids()
    rc = pytest.main(["--collect-only", "-qqq", "-p", "no:cacheprovider", "-p", "no:xdist", "--import-mode=importlib", *sys.argv[1:]], plugins=[c])
    assert rc == 0, rc
    runs.append(c.ids)
changed = sorted(set(runs[1]) ^ set(runs[0]))
print("CHANGED", len(changed))
for n in changed[:10]: print(ascii(n))
"""


def _twice(*paths: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", TWICE, *paths], cwd=ROOT, capture_output=True, text=True, timeout=300)


def test_a_second_collection_in_one_process_keeps_every_test_id() -> None:
    r = _twice("tests")
    assert r.returncode == 0, r.stdout[-600:] + r.stderr[-600:]
    assert "CHANGED 0" in r.stdout, r.stdout[-1500:]


def test_the_check_sees_an_id_that_changes(tmp_path: Path) -> None:
    case = tmp_path / "test_case.py"
    case.write_text('import pytest\n@pytest.mark.parametrize("x", ["a\\\\nb"], ids=["a\\\\nb"])\ndef test_x(x):\n    pass\n', encoding="utf-8")
    r = _twice("--rootdir", str(tmp_path), "-c", "/dev/null", str(case))
    assert r.returncode == 0, r.stdout[-600:] + r.stderr[-600:]
    assert "CHANGED 2" in r.stdout, r.stdout[-600:]
