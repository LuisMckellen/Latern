"""D4/S2 attacks on the slice 5 Store nonce methods: ensure_nonce never overwrites, never revives a spent alert; get_nonce hides spent ones;
mark_pushed / mark_muted only move `new`; pending_pushes never carries the nonce."""
import re
from datetime import timedelta
from pathlib import Path

import pytest
from kit.s5_kit import BASE, KEY, NONCE_A, alert_of, open_alert, oracle, seed

from lantern.reactions import react
from lantern.store import iso


@pytest.fixture
def env(tmp_path: Path):
    db, s, ev = seed(tmp_path)
    yield s, ev
    s.close()


def test_get_nonce_none_for_unknown_or_unmade(env) -> None:
    s, ev = env
    a = open_alert(s, ev, nonce=None, status="new")
    assert s.get_nonce(a) is None and s.get_nonce(999) is None


def test_get_nonce_returns_a_stored_nonce(env) -> None:
    s, ev = env
    a = open_alert(s, ev)
    assert s.get_nonce(a) == NONCE_A


def test_ensure_nonce_makes_one_and_then_returns_the_same(env) -> None:
    s, ev = env
    a = open_alert(s, ev, nonce=None, status="new")
    n = s.ensure_nonce(a)
    assert n is not None and re.fullmatch(r"[0-9a-f]{32}", n)
    assert s.ensure_nonce(a) == n == s.get_nonce(a) == alert_of(s, a)["nonce"]


def test_ensure_nonce_never_overwrites_a_stored_nonce(env) -> None:
    s, ev = env
    a = open_alert(s, ev, nonce=NONCE_A, status="new")
    assert s.ensure_nonce(a) == NONCE_A


def test_ensure_nonce_is_different_per_alert(env) -> None:
    s, ev = env
    ids = [open_alert(s, ev, nonce=None, status="new") for _ in range(20)]
    assert len({s.ensure_nonce(i) for i in ids}) == 20


def test_ensure_nonce_none_for_unknown(env) -> None:
    s, _ = env
    assert s.ensure_nonce(999) is None
    assert s.table_count("alerts") == 0


def test_a_spent_alert_never_gets_a_fresh_nonce(env) -> None:
    s, ev = env
    a = open_alert(s, ev, created=BASE)
    react(s, KEY, a, "useful", oracle(KEY, a, NONCE_A), BASE + timedelta(minutes=1))
    assert s.get_nonce(a) is None
    assert s.ensure_nonce(a) is None, "a spent alert was re-armed: replay becomes possible"
    assert alert_of(s, a)["nonce"] is None


def test_an_alert_with_a_reaction_row_but_no_nonce_stays_spent(env) -> None:
    s, ev = env
    a = open_alert(s, ev, nonce=None, status="pushed")
    s.add_reaction(a, "useful")
    assert s.ensure_nonce(a) is None and s.get_nonce(a) is None


@pytest.mark.parametrize("start,expect_changed", [("new", True), ("pushed", False), ("more", False), ("muted", False), ("maybe", False)])
def test_mark_pushed_only_moves_new(env, start: str, expect_changed: bool) -> None:
    s, ev = env
    a = open_alert(s, ev, nonce=None, status=start)
    assert s.mark_pushed(a) is expect_changed
    assert alert_of(s, a)["status"] == ("pushed" if start == "new" else start)
    assert s.mark_pushed(a) is False


@pytest.mark.parametrize("start,expect_changed", [("new", True), ("pushed", False), ("more", False), ("muted", False)])
def test_mark_muted_only_moves_new(env, start: str, expect_changed: bool) -> None:
    s, ev = env
    a = open_alert(s, ev, nonce=None, status=start)
    assert s.mark_muted(a) is expect_changed
    assert alert_of(s, a)["status"] == ("muted" if start == "new" else start)


def test_mark_on_unknown_is_false(env) -> None:
    s, _ = env
    assert s.mark_pushed(999) is False and s.mark_muted(999) is False


def test_pending_pushes_is_new_in_window_oldest_first_and_has_no_nonce(env) -> None:
    s, ev = env
    t0 = BASE
    a1 = open_alert(s, ev, nonce=NONCE_A, status="new", created=t0 + timedelta(hours=2))
    a0 = open_alert(s, ev, nonce=None, status="new", created=t0 + timedelta(hours=1))
    open_alert(s, ev, nonce=None, status="more", created=t0 + timedelta(hours=1))
    open_alert(s, ev, nonce=None, status="pushed", created=t0 + timedelta(hours=1))
    open_alert(s, ev, nonce=None, status="muted", created=t0 + timedelta(hours=1))
    at_end = open_alert(s, ev, nonce=None, status="new", created=t0 + timedelta(days=1))
    at_start = open_alert(s, ev, nonce=None, status="new", created=t0)
    got = s.pending_pushes(iso(t0), iso(t0 + timedelta(days=1)))
    assert [g["id"] for g in got] == sorted([a0, a1, at_start])  # [start, end): start in, end out; by id
    assert at_end not in [g["id"] for g in got]
    for g in got:
        assert set(g) == {"id", "recipe", "evidence_id", "item_id", "created"}
        assert NONCE_A not in str(g)
