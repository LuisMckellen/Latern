"""Break-it S5: two push passes at once (`lantern run` while `lantern watch` is running) must not push one alert twice.
Contract: "A `pushed` alert is never sent again", and the day sends at most its cap of 3."""
import threading
from pathlib import Path

from kit.s5_kit import BASE, KEY, open_alert, seed

from lantern.push import push_pending
from lantern.store import Store


def test_two_overlapping_passes_send_each_alert_once(tmp_path: Path) -> None:
    db, s, ev = seed(tmp_path)
    ids = [open_alert(s, ev, nonce=None, status="new") for _ in range(3)]
    calls: list[int] = []
    both_in = threading.Event()
    lock = threading.Lock()

    def slow_hub(payload: dict) -> None:  # a hub that takes a moment to answer
        with lock:
            calls.append(payload["alert_id"])
            if len(calls) >= 2:
                both_in.set()
        both_in.wait(1.5)

    def one_pass() -> None:
        store = Store(db)
        try:
            push_pending(store, slow_hub, KEY, BASE)
        finally:
            store.close()

    threads = [threading.Thread(target=one_pass) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert sorted(calls) == ids, f"pusher calls per alert: {sorted(calls)} (wanted each of {ids} exactly once)"
