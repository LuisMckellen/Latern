"""Journey: push_pending -> HubPusher -> a stub hub captures the payload -> the {alert_id, action, token} is relayed to a real uvicorn
create_app(db, key=load_or_create_key(...)) -> 200 and the row; the same reply again -> 401; the payload never carried the nonce or key."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from kit.s5_kit import StubHub, run_app, seed, stop_app
from kit.sched_kit import pin_tz

from lantern.api import create_app
from lantern.push import HubPusher, push_pending
from lantern.store import iso
from lantern.tokens import load_or_create_key


def test_a_pushed_alert_can_be_answered_once_through_the_live_api(tmp_path: Path) -> None:
    with pin_tz("UTC"):
        db, s, ev = seed(tmp_path)
        key = load_or_create_key(tmp_path / "keys")
        now = datetime.now(UTC)  # the live API checks expiry on the real clock
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        a = s.add_alert("a", ev, time=iso(midnight))
        b = s.add_alert("b", ev, time=iso(midnight + timedelta(microseconds=1)))
        with StubHub() as hub:
            res = push_pending(s, HubPusher(port=hub.port, timeout=3.0), key, now)
        assert res.sent == [a, b] and res.kept == [] and res.muted == []
        assert len(hub.requests) == 2
        payloads = [json.loads(r["body"]) for r in hub.requests]
        assert [p["alert_id"] for p in payloads] == [a, b]
        for p in payloads:
            stored = s.get_alert(p["alert_id"])
            assert stored is not None
            nonce = stored["nonce"]
            assert nonce and key.hex() not in json.dumps(p) and nonce not in json.dumps(p)

        server, thread, port = run_app(create_app(db, key=key))
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as c:
                for p, action in zip(payloads, ("useful", "snooze"), strict=True):
                    reply = {"alert_id": p["alert_id"], "action": action, "token": p["token"]}
                    r = c.post("/reactions", json=reply)
                    assert r.status_code == 200, f"status={r.status_code}"
                    assert r.json() == {"ok": True, "alert_id": p["alert_id"], "action": action}
                    got = s.get_reaction(p["alert_id"])
                    assert got is not None and got["action"] == action
                    again = c.post("/reactions", json={**reply, "action": "not"})
                    assert again.status_code == 401 and again.json() == {"error": "rejected"}, f"status={again.status_code}"
                    got = s.get_reaction(p["alert_id"])
                    assert got is not None and got["action"] == action
                crossed = c.post("/reactions", json={"alert_id": a, "action": "not", "token": payloads[1]["token"]})
                assert crossed.status_code == 401, f"status={crossed.status_code}"
        finally:
            stop_app(server, thread)
        assert s.muted_recipes(now) == {"b"}
        s.close()
