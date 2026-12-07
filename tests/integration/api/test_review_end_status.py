"""End-phase break-it E2: GET /status forgets a recipe whose file the owner deleted (it was failing; the owner fixed it by removing it).
The forgetting happens in a whole `lantern run` pass (it knows the folder); a pass of one named recipe or a broken file forgets nothing."""
import pytest
from kit.cli_kit import cli, write_recipe
from kit.sched_kit import set_feed, utc, world  # noqa: F401  (utc is a fixture)
from starlette.testclient import TestClient

from lantern.api import create_app
from lantern.config import db_path

HOUR = 3600
pytestmark = pytest.mark.usefixtures("utc")


def status() -> dict:
    return TestClient(create_app(db_path()), base_url="http://127.0.0.1:8500").get("/status").json()


def test_deleted_failing_recipe_leaves_status(tmp_path) -> None:
    w = world(tmp_path)
    bad = write_recipe("bad", host="down.example.net")  # no stub for this host: refused, a no-data row
    write_recipe("good")
    set_feed(w, ("g0",))
    cli(w, "run")
    assert [f["recipe"] for f in status()["failing"]] == ["bad"], "setup: bad is failing"
    bad.unlink()  # the owner deleted bad.yaml
    w.clock.advance(HOUR)
    cli(w, "run")
    body = status()
    assert "bad" not in [f["recipe"] for f in body["failing"]] and body["recipes"] == ["good"], body


def test_a_recipe_still_there_and_failing_stays_in_status(tmp_path) -> None:
    w = world(tmp_path)
    write_recipe("bad", host="down.example.net")
    cli(w, "run")
    w.clock.advance(HOUR)
    cli(w, "run")
    body = status()
    assert [f["recipe"] for f in body["failing"]] == ["bad"] and body["recipes"] == ["bad"]


def test_a_run_of_one_named_recipe_forgets_no_other(tmp_path) -> None:
    w = world(tmp_path)
    write_recipe("bad", host="down.example.net")
    write_recipe("good")
    set_feed(w, ("g0",))
    cli(w, "run")
    cli(w, "run", "good")
    assert status()["recipes"] == ["bad", "good"]


def test_a_refused_recipe_file_keeps_the_old_row(tmp_path) -> None:
    w = world(tmp_path)
    p = write_recipe("bad", host="down.example.net")
    cli(w, "run")
    p.write_text("name: bad\nsource: [broken\n", encoding="utf-8")  # the owner broke the file: it is skipped, not forgotten
    w.clock.advance(HOUR)
    code, _, err = cli(w, "run")
    assert "skipped" in err and "bad" in status()["recipes"]
