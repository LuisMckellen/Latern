"""Push across days: an alert is only pushed on the local day it was made, so a hub that was down yesterday never makes today send more than its cap."""
from pathlib import Path

import pytest
from kit.sched_kit import at, rss_recipe, set_feed, utc, world  # noqa: F401
from kit.sched_kit import do_tick

from lantern.push import PushError, push_pending
from lantern.scheduler import DAILY_CAP

pytestmark = pytest.mark.usefixtures("utc")
KEY = bytes(range(32))


def test_hub_down_yesterday_up_today_pushes_only_todays_alerts(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = [rss_recipe("blog", every="1h")]
    set_feed(w, ("Base",))
    do_tick(w, rec, tmp_path)  # baseline
    set_feed(w, ("Base", "One", "Two", "Three", "Four"))
    w.clock.sleep(2 * 3600)
    day1 = do_tick(w, rec, tmp_path)
    assert len(day1.queued) == DAILY_CAP

    def down(payload: dict) -> None:
        raise PushError("down")
    first = push_pending(w.store, down, KEY, w.clock.now())
    assert first.kept == day1.queued and first.sent == []
    w.clock.sleep(24 * 3600)  # the next local day
    set_feed(w, ("Base", "One", "Two", "Three", "Four", "Five", "Six"))
    day2 = do_tick(w, rec, tmp_path)
    sent: list[dict] = []
    res = push_pending(w.store, sent.append, KEY, w.clock.now())
    assert res.sent == day2.queued and len(sent) <= DAILY_CAP
    assert {a["id"] for a in w.store.list_alerts(status="new")} == set(day1.queued)  # yesterday's stay for the brief, never pushed late


def test_same_day_retry_resends_the_same_token(tmp_path: Path) -> None:
    w = world(tmp_path)
    rec = [rss_recipe("blog", every="1h")]
    set_feed(w, ("Base",))
    do_tick(w, rec, tmp_path)
    set_feed(w, ("Base", "One"))
    w.clock.sleep(2 * 3600)
    do_tick(w, rec, tmp_path)
    tried: list[dict] = []

    def refuse(payload: dict) -> None:
        tried.append(payload)
        raise PushError("down")
    push_pending(w.store, refuse, KEY, w.clock.now())
    push_pending(w.store, tried.append, KEY, w.clock.now())
    assert len(tried) == 2 and tried[0]["token"] == tried[1]["token"] and tried[0]["alert_id"] == tried[1]["alert_id"]
