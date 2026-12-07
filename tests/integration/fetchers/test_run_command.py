"""A command source runs only what config.yaml lists; the recipe never adds to the list."""
import sys
from pathlib import Path

from kit.fetch_kit import recipe, world

from lantern.config import load_config
from lantern.fetchers.run import run_recipe
from lantern.seen import ItemIndex

PY = sys.executable


def go(w, rec, tmp_path: Path, commands: list[list[str]]):
    config = load_config(tmp_path)
    config["commands"] = commands
    return run_recipe(rec, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=config)


def cmd(argv: list[str], **kw):
    return recipe({"type": "command", "argv": argv}, allow=(), **kw)


def test_a_listed_command_is_a_baseline_then_a_diff(tmp_path: Path) -> None:
    w = world(tmp_path)
    out = tmp_path / "out.txt"
    out.write_text("one\n", encoding="utf-8")
    argv = [PY, "-c", f"print(open({str(out)!r}).read(), end='')"]
    rec = cmd(argv)
    assert go(w, rec, tmp_path, [argv]).status == "baseline"
    out.write_text("one\ntwo\n", encoding="utf-8")
    res = go(w, rec, tmp_path, [argv])
    assert res.status == "changed" and len(res.fired) == 1
    assert w.row(res.rows[-1])["excerpt"] == "+ two"


def test_a_command_the_config_does_not_list_never_runs(tmp_path: Path) -> None:
    w = world(tmp_path)
    marker = tmp_path / "ran"
    argv = [PY, "-c", f"open({str(marker)!r}, 'w').write('x')"]
    res = go(w, cmd(argv), tmp_path, [[PY, "-c", "print(1)"]])
    assert res.status == "nodata" and res.code == "command_not_allowed" and not marker.exists()
    assert w.row(res.rows[-1])["value"] is None


def test_a_failing_command_is_no_data_not_a_crash(tmp_path: Path) -> None:
    w = world(tmp_path)
    argv = [PY, "-c", "import sys; sys.exit(3)"]
    res = go(w, cmd(argv), tmp_path, [argv])
    assert res.status == "nodata" and res.code == "command_failed"
