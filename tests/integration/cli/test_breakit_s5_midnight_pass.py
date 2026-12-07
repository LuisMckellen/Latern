"""Break-it S5: a `lantern run` pass that starts before local midnight and ends after it. `tick` stamps the new alert with the clock at the start of
the pass (23:59:50); the push step then asks the clock again (00:00:20, next day) and looks only at the NEW day, so the alert of this very pass is
never pushed and the phone never hears of it (it stays `new` for the brief only). Expected: the alert made by this pass is pushed by this pass."""
from datetime import timedelta
from pathlib import Path

import pytest
from kit.cli_kit import env_for, write_recipe
from kit.sched_kit import at, set_feed, utc, world  # noqa: F401

from lantern.cli import main
from lantern.config import db_path
from lantern.store import Store

pytestmark = pytest.mark.usefixtures("utc")


def test_an_alert_made_just_before_midnight_is_pushed_by_the_same_pass(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    set_feed(w, ("Old post",))
    env, _, _ = env_for(w)
    assert main(["run"], env) == 0  # baseline
    set_feed(w, ("Old post", "Brand new post"))
    w.clock.sleep(2 * 3600)
    start = at("2031-01-02T23:59:50")
    clock = iter([start, start + timedelta(seconds=30)])  # tick's `now`, then the push step's `now`
    sent: list[dict] = []
    env, out, _ = env_for(w, pusher=lambda: sent.append)
    env.now = lambda: next(clock)
    assert main(["run"], env) == 0
    s = Store(db_path())
    try:
        statuses = [a["status"] for a in s.list_alerts(None, None, 100)]
    finally:
        s.close()
    assert statuses == ["pushed"] and len(sent) == 1, f"statuses={statuses} sent={len(sent)} out={out.getvalue()!r}"
