"""`.gitignore` hides the `.venv` link and `.claude/`, so the gate's tree hash sees only tracked work (R22).
Asks git itself (`check-ignore --no-index`) from the repo's top folder; a worktree's `.venv` is a symlink, which `.venv/` does not match."""
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def _top() -> Path:
    out = subprocess.run(["git", "-C", str(HERE), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True)
    return Path(out.stdout.strip())


def _ignored(path: str) -> bool:
    """True when the repo's ignore rules match `path` (exit 0), False when none does (exit 1); anything else is an error.
    A global excludes file is switched off, so only the repo's own rules count."""
    res = subprocess.run(["git", "-c", "core.excludesFile=/dev/null", "check-ignore", "--no-index", "-q", path], cwd=_top(), capture_output=True, text=True)
    assert res.returncode in (0, 1), res.stderr
    return res.returncode == 0


@pytest.mark.parametrize("path", [".venv", ".claude/settings.json", ".claude/worktrees/x/README.md"])
def test_the_venv_link_and_the_claude_folder_are_ignored(path: str) -> None:
    assert _ignored(path)


@pytest.mark.parametrize("path", ["lantern/fetchers/run.py", "recipes/paper-radar.yaml", "tests/unit/test_gitignore.py", "harness.toml"])
def test_tracked_code_is_not_ignored(path: str) -> None:
    assert not _ignored(path)


def test_only_the_repos_own_rules_count_not_a_global_excludes_file(tmp_path: Path) -> None:
    """A machine whose global git ignore lists a path must not make the repo's rules look right (HOME is a temp dir here)."""
    ignore = Path.home() / ".config" / "git" / "ignore"
    ignore.parent.mkdir(parents=True)
    ignore.write_text("lantern/fetchers/run.py\n", encoding="utf-8")
    assert not _ignored("lantern/fetchers/run.py")
