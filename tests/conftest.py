"""Shared test setup. The folder sets the marker: tests/integration -> integration, tests/edge -> edge."""
from pathlib import Path

import pytest

ROOT = Path(__file__).parent


def pytest_collection_modifyitems(config, items):
    for item in items:
        rel = Path(str(item.fspath)).resolve().relative_to(ROOT.resolve()).parts
        if rel and rel[0] in ("integration", "edge"):
            item.add_marker(getattr(pytest.mark, rel[0]))


@pytest.fixture(autouse=True)
def _no_real_home(tmp_path, monkeypatch):
    """A test never reads or writes the real ~/.lantern or ~/.cache."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("LANTERN_HOME", str(home / ".lantern"))
