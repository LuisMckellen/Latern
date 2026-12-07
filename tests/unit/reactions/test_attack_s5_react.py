"""S1/S3/D4 attacks on lantern.reactions.react: forged, wrong-alert, wrong-nonce, wrong-key, replayed, expired and never-pushed replies
are refused with the right reason and change NOTHING; a good one inserts one row, spends the nonce, logs no secret."""
import logging
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from kit.ids import plain
from kit.s5_kit import BASE, KEY, NONCE_A, NONCE_B, OTHER_KEY, alert_of, no_secret, open_alert, oracle, seed

from lantern.reactions import REACTION_ACTIONS, Rejected, react
from lantern.store import iso
from lantern.tokens import TOKEN_TTL

NOW = BASE + timedelta(hours=1)
MAXID = 2**63 - 1


@pytest.fixture
def env(tmp_path: Path):
    db, s, ev = seed(tmp_path)
    aid = open_alert(s, ev)
    yield db, s, ev, aid
    s.close()


def state(s, aid: int) -> tuple:
    return (s.get_alert(aid), s.get_reaction(aid), s.table_count("reactions"))


def refused(s, aid_for_state: int, reason: str | None, *args) -> None:
    """react(*args) raises Rejected (with `reason` when given) and the store is unchanged."""
    before = state(s, aid_for_state)
    with pytest.raises(Rejected) as e:
        react(s, *args)
    if reason is not None:
        assert e.value.reason == reason
    assert state(s, aid_for_state) == before


def test_the_actions_are_the_three_buttons() -> None:  # holds on the skeleton too
    assert REACTION_ACTIONS == ("useful", "not", "snooze")


@pytest.mark.parametrize("action", ["useful", "not", "snooze"])
def test_a_good_reply_inserts_one_row_spends_the_nonce_and_returns_the_id(env, action: str) -> None:
    db, s, ev, aid = env
    assert react(s, KEY, aid, action, oracle(KEY, aid, NONCE_A), NOW) == aid
    row = s.get_reaction(aid)
    assert row is not None and row["action"] == action and row["time"] == iso(NOW)
    assert alert_of(s, aid)["nonce"] is None and s.table_count("reactions") == 1
    # committed: another connection sees it
    assert sqlite3.connect(db).execute("select count(*) from reactions where alert_id=?", (aid,)).fetchone()[0] == 1


def test_a_forged_random_token_is_bad_token(env) -> None:
    _, s, _, aid = env
    refused(s, aid, "bad_token", KEY, aid, "useful", "0" * 64, NOW)
    refused(s, aid, "bad_token", KEY, aid, "useful", "f" * 64, NOW)


def test_a_token_made_with_another_key_is_bad_token(env) -> None:
    _, s, _, aid = env
    refused(s, aid, "bad_token", KEY, aid, "useful", oracle(OTHER_KEY, aid, NONCE_A), NOW)


def test_a_token_for_another_nonce_is_bad_token(env) -> None:
    _, s, _, aid = env
    refused(s, aid, "bad_token", KEY, aid, "useful", oracle(KEY, aid, NONCE_B), NOW)


def test_a_token_for_another_alert_is_bad_token(env) -> None:
    _, s, ev, aid = env
    other = open_alert(s, ev, nonce=NONCE_B)
    refused(s, aid, "bad_token", KEY, aid, "useful", oracle(KEY, other, NONCE_B), NOW)
    assert alert_of(s, other)["nonce"] == NONCE_B


def test_the_same_nonce_on_two_alerts_does_not_make_their_tokens_interchangeable(env) -> None:
    _, s, ev, aid = env
    twin = open_alert(s, ev, nonce=NONCE_A)
    refused(s, twin, "bad_token", KEY, twin, "useful", oracle(KEY, aid, NONCE_A), NOW)
    assert react(s, KEY, aid, "not", oracle(KEY, aid, NONCE_A), NOW) == aid
    assert alert_of(s, twin)["nonce"] == NONCE_A, "spending one alert's nonce touched the twin"
    assert react(s, KEY, twin, "useful", oracle(KEY, twin, NONCE_A), NOW) == twin


@pytest.mark.parametrize("second", ["useful", "not", "snooze"])
def test_a_replay_is_not_open_and_the_first_row_stays(env, second: str) -> None:
    _, s, _, aid = env
    tok = oracle(KEY, aid, NONCE_A)
    react(s, KEY, aid, "useful", tok, NOW)
    first = s.get_reaction(aid)
    refused(s, aid, "not_open", KEY, aid, second, tok, NOW + timedelta(seconds=5))
    assert s.get_reaction(aid) == first


def test_a_replay_with_a_restored_nonce_hits_the_unique_row_and_keeps_the_first(env) -> None:
    """D4: even if a nonce came back (restore, bug), the reactions row is never replaced (no INSERT OR REPLACE)."""
    _, s, _, aid = env
    tok = oracle(KEY, aid, NONCE_A)
    react(s, KEY, aid, "useful", tok, NOW)
    first = s.get_reaction(aid)
    s.raw_execute("update alerts set nonce=? where id=?", (NONCE_A, aid))
    with pytest.raises(Rejected):
        react(s, KEY, aid, "not", tok, NOW + timedelta(seconds=1))
    assert s.get_reaction(aid) == first and s.table_count("reactions") == 1


def test_unknown_alert(env) -> None:
    _, s, _, aid = env
    refused(s, aid, "unknown_alert", KEY, 999, "useful", oracle(KEY, 999, NONCE_A), NOW)
    refused(s, aid, "unknown_alert", KEY, MAXID, "useful", oracle(KEY, MAXID, NONCE_A), NOW)


def test_a_never_pushed_alert_has_no_nonce_and_is_not_open(env) -> None:
    _, s, ev, aid = env
    fresh = open_alert(s, ev, nonce=None, status="new")
    for n in (NONCE_A, NONCE_B):
        refused(s, fresh, "not_open", KEY, fresh, "useful", oracle(KEY, fresh, n), NOW)


@pytest.mark.parametrize("status", ["more", "muted", "maybe"])
def test_a_more_or_muted_alert_without_a_nonce_is_not_open(env, status: str) -> None:
    _, s, ev, _ = env
    a = open_alert(s, ev, nonce=None, status=status)
    refused(s, a, "not_open", KEY, a, "useful", oracle(KEY, a, NONCE_A), NOW)


@pytest.mark.parametrize("status", ["more", "muted"])
def test_a_more_or_muted_alert_that_somehow_carries_a_nonce_is_still_refused(env, status: str) -> None:
    """Contract gap: the safe reading is that only a pushed (or push-attempted `new`) alert can take a reaction."""
    _, s, ev, _ = env
    a = open_alert(s, ev, nonce=NONCE_A, status=status)
    refused(s, a, None, KEY, a, "useful", oracle(KEY, a, NONCE_A), NOW)


def test_exactly_ttl_old_is_still_fine(env) -> None:
    _, s, _, aid = env
    assert react(s, KEY, aid, "useful", oracle(KEY, aid, NONCE_A), BASE + TOKEN_TTL) == aid


def test_ttl_plus_one_microsecond_is_expired_and_does_not_spend_the_nonce(env) -> None:
    _, s, _, aid = env
    tok = oracle(KEY, aid, NONCE_A)
    refused(s, aid, "expired", KEY, aid, "useful", tok, BASE + TOKEN_TTL + timedelta(microseconds=1))
    assert alert_of(s, aid)["nonce"] == NONCE_A
    # going back in time (clock fixed) the same token still works: nothing was spent
    assert react(s, KEY, aid, "useful", tok, BASE + TOKEN_TTL) == aid


def test_a_week_old_alert_is_expired(env) -> None:
    _, s, _, aid = env
    refused(s, aid, "expired", KEY, aid, "snooze", oracle(KEY, aid, NONCE_A), BASE + timedelta(days=7))


MALFORMED_IDS = [True, False, 0, -1, 2**63, 10**30, 1.0, float("nan"), "1", None, b"1", [1]]


@pytest.mark.parametrize("bad", MALFORMED_IDS, ids=[plain(x, 20) for x in MALFORMED_IDS])
def test_a_malformed_alert_id_is_malformed_before_any_lookup(env, bad) -> None:
    _, s, _, aid = env  # aid == 1, so True / 1.0 / "1" would hit a real alert if coerced
    tok = oracle(KEY, aid, NONCE_A)
    refused(s, aid, "malformed", KEY, bad, "useful", tok, NOW)


BAD_ACTIONS = ["ignored", "missed", "Useful", "USEFUL", " useful", "useful ", "useful\x00", "", None, 1, "snooze\n", "nоt"]  # last has a Cyrillic o


@pytest.mark.parametrize("bad", BAD_ACTIONS, ids=[plain(x) for x in BAD_ACTIONS])
def test_a_bad_action_is_malformed(env, bad) -> None:
    _, s, _, aid = env
    refused(s, aid, "malformed", KEY, aid, bad, oracle(KEY, aid, NONCE_A), NOW)


GOODTOK = oracle(KEY, 1, NONCE_A)
BAD_TOKENS = [GOODTOK.upper(), GOODTOK[:-1], GOODTOK + "0", GOODTOK + "\n", " " + GOODTOK[1:], GOODTOK[:63] + "\x00", "", None, GOODTOK.encode(),
              "a" * (10 * 1024 * 1024), 123]


@pytest.mark.parametrize("bad", BAD_TOKENS, ids=[f"tok{i}" for i in range(len(BAD_TOKENS))])
def test_a_badly_shaped_token_is_malformed(env, bad) -> None:
    _, s, _, aid = env
    assert aid == 1
    refused(s, aid, "malformed", KEY, aid, "useful", bad, NOW)


def test_a_two_fault_reply_is_refused_whatever_the_reason(env) -> None:
    """Forged AND expired, forged AND unknown: the reason order is not in the contract; only the refusal is asserted."""
    _, s, _, aid = env
    refused(s, aid, None, KEY, aid, "useful", "0" * 64, BASE + timedelta(days=30))
    refused(s, aid, None, KEY, 4242, "useful", "0" * 64, BASE + timedelta(days=30))


def test_a_failed_insert_rolls_back_and_the_nonce_is_not_spent(env) -> None:
    _, s, _, aid = env
    assert s.get_nonce(aid) == NONCE_A  # anchor on a slice 5 method, so the skeleton fails here, cleanly
    s.raw_execute("create trigger s5_no_insert before insert on reactions begin select raise(abort, 'disk says no'); end")
    with pytest.raises(Exception) as e:
        react(s, KEY, aid, "useful", oracle(KEY, aid, NONCE_A), NOW)
    assert not isinstance(e.value, NotImplementedError)
    assert alert_of(s, aid)["nonce"] == NONCE_A and s.table_count("reactions") == 0
    s.raw_execute("drop trigger s5_no_insert")
    assert react(s, KEY, aid, "useful", oracle(KEY, aid, NONCE_A), NOW) == aid


def test_logs_never_hold_the_token_nonce_or_key(env, caplog: pytest.LogCaptureFixture) -> None:
    _, s, ev, aid = env
    other = open_alert(s, ev, nonce=NONCE_B)
    caplog.set_level(logging.DEBUG)
    outcomes = []
    for args in [(KEY, aid, "useful", "0" * 64, NOW), (KEY, aid, "useful", oracle(KEY, aid, NONCE_A), NOW),
                 (KEY, aid, "not", oracle(KEY, aid, NONCE_A), NOW), (KEY, other, "x", oracle(KEY, other, NONCE_B), NOW)]:
        try:
            outcomes.append(react(s, *args))
        except Rejected as r:
            outcomes.append(r.reason)
    assert outcomes == ["bad_token", aid, "not_open", "malformed"]
    for rec in caplog.records:
        no_secret(rec.getMessage())
        no_secret(str(rec.args))
    for reason in outcomes[2:]:
        assert oracle(KEY, aid, NONCE_A) not in str(reason)


def test_rejected_text_holds_no_secret(env) -> None:
    _, s, _, aid = env
    tok = oracle(OTHER_KEY, aid, NONCE_A)
    with pytest.raises(Rejected) as e:
        react(s, KEY, aid, "useful", tok, NOW)
    text = str(e.value) + repr(e.value) + repr(e.value.args)
    assert tok not in text
    no_secret(text)
