"""push_pending: only the LOCAL day's `new` alerts, oldest first; earlier days untouched; hub down keeps the alert and every later one and ends
the pass; a retry reuses the same nonce and token; muted recipes are muted, not sent; pushed is never re-sent; no nonce before the first attempt."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kit.s5_kit import KEY, NONCE_A, alert_of, oracle, seed
from kit.sched_kit import pin_tz

from lantern.push import PushError, PushResult, push_pending
from lantern.reactions import Rejected, react
from lantern.store import iso

# 2031-01-02 03:00 UTC is 2031-01-01 22:00 in New York: the local day is Jan 1 [05:00Z, 05:00Z next day)
NOW = datetime(2031, 1, 2, 3, 0, tzinfo=UTC)
TODAY = [datetime(2031, 1, 1, 6, 0, tzinfo=UTC), datetime(2031, 1, 1, 20, 0, tzinfo=UTC), datetime(2031, 1, 2, 0, 30, tzinfo=UTC)]
EARLIER = datetime(2031, 1, 1, 4, 59, 59, tzinfo=UTC)  # Dec 31 23:59:59 local, though Jan 1 in UTC
LATER = datetime(2031, 1, 2, 5, 0, tzinfo=UTC)  # Jan 2 00:00 local: the next local day


@pytest.fixture(autouse=True)
def _ny():
    with pin_tz("America/New_York"):
        yield


class Rec:
    def __init__(self, fail_at: int | None = None, exc: BaseException | None = None) -> None:
        self.calls: list[dict] = []
        self.fail_at, self.exc = fail_at, exc

    def __call__(self, payload: dict) -> None:
        self.calls.append(json.loads(json.dumps(payload)))
        if self.fail_at is not None and len(self.calls) - 1 == self.fail_at:
            raise self.exc or PushError("hub is not answering")


@pytest.fixture
def env(tmp_path: Path):
    _, s, ev = seed(tmp_path)
    yield s, ev
    s.close()


def add(s, ev: int, when: datetime, recipe: str = "a", status: str = "new") -> int:
    return s.add_alert(recipe, ev, status=status, time=iso(when))


def test_only_the_local_day_oldest_first_earlier_and_later_days_untouched(env) -> None:
    s, ev = env
    later = add(s, ev, LATER)
    today = [add(s, ev, t) for t in reversed(TODAY)]  # inserted newest first: ids still decide the order
    earlier = add(s, ev, EARLIER)
    rec = Rec()
    res = push_pending(s, rec, KEY, NOW)
    assert isinstance(res, PushResult)
    assert res.sent == sorted(today) and res.kept == [] and res.muted == []
    assert [c["alert_id"] for c in rec.calls] == sorted(today)
    for a in (earlier, later):
        row = s.get_alert(a)
        assert row["status"] == "new" and row["nonce"] is None, "an alert of another local day was touched"
    assert all(alert_of(s, a)["status"] == "pushed" for a in today)


def test_each_payload_carries_a_token_that_matches_the_stored_nonce_and_no_nonce(env) -> None:
    s, ev = env
    ids = [add(s, ev, t) for t in TODAY]
    rec = Rec()
    push_pending(s, rec, KEY, NOW)
    assert len(rec.calls) == 3
    for c, a in zip(rec.calls, ids, strict=True):
        nonce = alert_of(s, a)["nonce"]
        assert nonce and c["alert_id"] == a and c["token"] == oracle(KEY, a, nonce)
        assert nonce not in json.dumps(c) and KEY.hex() not in json.dumps(c)
        assert c["body"].endswith(f"[ev:{ev}]") and c["actions"] == ["useful", "not", "snooze"] and c["agent"] == "lantern"


def test_hub_down_on_the_first_keeps_all_and_stops_the_pass(env) -> None:
    s, ev = env
    ids = [add(s, ev, t) for t in TODAY]
    rec = Rec(fail_at=0)
    res = push_pending(s, rec, KEY, NOW)
    assert res.sent == [] and res.kept == ids and len(rec.calls) == 1
    assert all(alert_of(s, a)["status"] == "new" for a in ids)
    assert alert_of(s, ids[0])["nonce"] is not None
    assert alert_of(s, ids[1])["nonce"] is None and alert_of(s, ids[2])["nonce"] is None, "a nonce exists before any push attempt"


def test_hub_down_on_the_second_sends_one_keeps_the_rest(env) -> None:
    s, ev = env
    ids = [add(s, ev, t) for t in TODAY]
    rec = Rec(fail_at=1)
    res = push_pending(s, rec, KEY, NOW)
    assert res.sent == ids[:1] and res.kept == ids[1:] and len(rec.calls) == 2
    assert [alert_of(s, a)["status"] for a in ids] == ["pushed", "new", "new"]


@pytest.mark.parametrize("exc", [RuntimeError("x"), ValueError("x"), OSError("x"), KeyError("x"), TimeoutError("x"), Exception("x")])
def test_any_exception_from_the_pusher_is_kept_never_escapes(env, exc: BaseException) -> None:
    s, ev = env
    ids = [add(s, ev, t) for t in TODAY]
    res = push_pending(s, Rec(fail_at=0, exc=exc), KEY, NOW)
    assert res.kept == ids and res.sent == []
    assert all(alert_of(s, a)["status"] == "new" for a in ids)


def test_a_retry_uses_the_same_nonce_and_token(env) -> None:
    s, ev = env
    ids = [add(s, ev, t) for t in TODAY]
    first = Rec(fail_at=0)
    push_pending(s, first, KEY, NOW)
    nonce = alert_of(s, ids[0])["nonce"]
    again = Rec()
    res = push_pending(s, again, KEY, NOW + timedelta(minutes=30))
    assert res.sent == ids
    assert again.calls[0]["token"] == first.calls[0]["token"] == oracle(KEY, ids[0], nonce)
    assert alert_of(s, ids[0])["nonce"] == nonce


def test_pushed_is_never_sent_again(env) -> None:
    s, ev = env
    [add(s, ev, t) for t in TODAY]
    push_pending(s, Rec(), KEY, NOW)
    rec = Rec()
    res = push_pending(s, rec, KEY, NOW + timedelta(minutes=5))
    assert rec.calls == [] and res.sent == [] and res.kept == []


def test_a_muted_recipe_is_muted_not_sent_and_gets_no_nonce(env) -> None:
    s, ev = env
    old = s.add_alert("m", ev, status="pushed", time=iso(NOW - timedelta(days=2)))
    s.raw_execute("insert into reactions (alert_id, action, time) values (?,?,?)", (old, "snooze", iso(NOW - timedelta(days=1))))
    a = add(s, ev, TODAY[0])
    m = add(s, ev, TODAY[1], recipe="m")
    b = add(s, ev, TODAY[2], recipe="b")
    rec = Rec()
    res = push_pending(s, rec, KEY, NOW)
    assert res.sent == [a, b] and res.muted == [m] and res.kept == []
    assert [c["alert_id"] for c in rec.calls] == [a, b]
    row = s.get_alert(m)
    assert row["status"] == "muted" and row["nonce"] is None


def test_five_new_alerts_in_a_day_push_five(env) -> None:
    s, ev = env
    ids = [add(s, ev, TODAY[0] + timedelta(minutes=i)) for i in range(5)]
    res = push_pending(s, Rec(), KEY, NOW)
    assert res.sent == ids


@pytest.mark.parametrize("status", ["more", "muted", "pushed", "maybe"])
def test_only_new_alerts_are_pushed(env, status: str) -> None:
    s, ev = env
    other = add(s, ev, TODAY[0], status=status)
    a = add(s, ev, TODAY[1])
    rec = Rec()
    res = push_pending(s, rec, KEY, NOW)
    assert res.sent == [a] and [c["alert_id"] for c in rec.calls] == [a]
    assert alert_of(s, other)["status"] == status and alert_of(s, other)["nonce"] is None


def test_an_empty_day_sends_nothing(env) -> None:
    s, ev = env
    add(s, ev, EARLIER)
    rec = Rec()
    assert push_pending(s, rec, KEY, NOW) == PushResult([], [], []) and rec.calls == []


def test_no_reaction_before_the_first_attempt_then_the_pushed_token_works(env) -> None:
    s, ev = env
    a = add(s, ev, TODAY[0])
    s.raw_execute("update alerts set nonce=null where id=?", (a,))
    assert s.get_nonce(a) is None  # slice 5 method: anchors this test on real code
    for n in (NONCE_A, "0" * 32):
        with pytest.raises(Rejected) as e:
            react(s, KEY, a, "useful", oracle(KEY, a, n), NOW)
        assert e.value.reason == "not_open"
    rec = Rec()
    push_pending(s, rec, KEY, NOW)
    assert react(s, KEY, a, "not", rec.calls[0]["token"], NOW + timedelta(minutes=1)) == a


def test_a_reaction_on_a_kept_alert_after_a_failed_attempt_uses_the_same_token_later(env) -> None:
    """A kept (hub down) alert keeps its nonce: the later successful push carries the token that then verifies."""
    s, ev = env
    a = add(s, ev, TODAY[0])
    push_pending(s, Rec(fail_at=0), KEY, NOW)
    ok = Rec()
    push_pending(s, ok, KEY, NOW + timedelta(minutes=1))
    assert react(s, KEY, a, "useful", ok.calls[0]["token"], NOW + timedelta(minutes=2)) == a


def test_the_local_day_across_summer_time_start() -> None:
    """T1: on the New York spring-forward day (2031-03-09) an alert at 00:30 local is still today's at 23:30 local."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        _, s, ev = seed(Path(d))
        early = datetime(2031, 3, 9, 5, 30, tzinfo=UTC)  # 00:30 EST
        prev = datetime(2031, 3, 9, 4, 59, tzinfo=UTC)  # 23:59 EST on the 8th
        now = datetime(2031, 3, 10, 3, 30, tzinfo=UTC)  # 23:30 EDT on the 9th
        a = add(s, ev, early)
        p = add(s, ev, prev)
        res = push_pending(s, Rec(), KEY, now)
        assert res.sent == [a] and alert_of(s, p)["status"] == "new"
        s.close()
