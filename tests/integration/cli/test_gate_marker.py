"""End phase: the final gate runs the whole suite as `pytest -m "not win"`; with --strict-markers an unregistered `win` made every worker crash."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _collect(*extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:xdist", *extra, "tests/unit/report"],
                          cwd=ROOT, capture_output=True, text=True, timeout=120)


def test_the_gate_marker_expression_collects() -> None:
    r = _collect("-m", "not win")
    assert r.returncode == 0, r.stdout[-400:] + r.stderr[-400:]
    assert "test_wilson_and_lines" in r.stdout


def test_an_unregistered_marker_is_still_refused() -> None:
    r = _collect("-m", "not nosuchmarker")
    assert r.returncode != 0 and "nosuchmarker" in (r.stdout + r.stderr)
