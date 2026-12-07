"""S1/S3 attacks on lantern.tokens: the token formula against an independent oracle, every junk input to verify_token is False,
make_token refuses bad arguments, new_nonce is 128 random bits in lower-case hex."""
import re

import pytest
from kit.s5_kit import KEY, NONCE_A, NONCE_B, OTHER_KEY, oracle

from lantern import tokens
from lantern.tokens import KEY_BYTES, TOKEN_TTL, make_token, new_nonce, verify_token

HEX64 = re.compile(r"[0-9a-f]{64}")
MAXID = 2**63 - 1


def test_constants_match_the_contract() -> None:  # holds on the skeleton too
    from datetime import timedelta
    assert KEY_BYTES == 32 and TOKEN_TTL == timedelta(days=3)


@pytest.mark.parametrize("alert_id", [1, 7, 12345, MAXID])
def test_make_token_is_the_contract_hmac(alert_id: int) -> None:
    t = make_token(KEY, alert_id, NONCE_A)
    assert t == oracle(KEY, alert_id, NONCE_A) and HEX64.fullmatch(t)


def test_the_message_separators_stop_id_nonce_splicing() -> None:
    # alert 1 + nonce "1..." must not equal alert 11 + shifted nonce: the NUL separator is in the MAC input
    n1 = "1" + "a" * 31
    n2 = "a" * 32
    assert make_token(KEY, 1, n1) != make_token(KEY, 11, n2)


def test_a_longer_key_is_accepted_and_used() -> None:
    k = bytes(range(64))
    assert make_token(k, 3, NONCE_A) == oracle(k, 3, NONCE_A)


@pytest.mark.parametrize("key", [b"", b"x" * 31, "k" * 32, None, bytearray(32), 12345, KEY.hex()])
def test_make_token_refuses_a_bad_key(key) -> None:
    with pytest.raises(ValueError):
        make_token(key, 1, NONCE_A)


@pytest.mark.parametrize("alert_id", [0, -1, 2**63, 10**30, True, False, 1.0, "1", None, b"1"])
def test_make_token_refuses_a_bad_alert_id(alert_id) -> None:
    with pytest.raises(ValueError):
        make_token(KEY, alert_id, NONCE_A)


@pytest.mark.parametrize("nonce", ["", "a" * 31, "a" * 33, NONCE_A.upper(), "g" * 32, NONCE_A + "\n", " " + NONCE_A[1:], NONCE_A[:-1] + "\x00",
                                   None, NONCE_A.encode(), "０" * 32])
def test_make_token_refuses_a_bad_nonce(nonce) -> None:
    with pytest.raises(ValueError):
        make_token(KEY, 1, nonce)


def test_verify_accepts_exactly_the_right_token() -> None:
    good = oracle(KEY, 5, NONCE_A)
    assert verify_token(KEY, 5, NONCE_A, good) is True


GOOD = oracle(KEY, 5, NONCE_A)
JUNK_TOKENS = [
    None, b"", "", GOOD.encode(), GOOD.upper(), GOOD[:-1], GOOD + "0", GOOD[:63] + "g", " " + GOOD, GOOD + " ", GOOD + "\n", GOOD + "\x00",
    GOOD[:32] + "\x00" + GOOD[33:], "0" * 64, "a" * (10 * 1024 * 1024), 12345, 5.0, [GOOD], {"t": GOOD}, GOOD[:32],
    oracle(OTHER_KEY, 5, NONCE_A), oracle(KEY, 6, NONCE_A), oracle(KEY, 5, NONCE_B), "".join(chr(0xFF10 + int(c, 16)) if c.isdigit() else c for c in GOOD),
]


@pytest.mark.parametrize("token", JUNK_TOKENS, ids=[f"junk{i}" for i in range(len(JUNK_TOKENS))])
def test_verify_is_false_for_every_junk_token(token) -> None:
    assert verify_token(KEY, 5, NONCE_A, GOOD) is True  # anchor: the real code, not the skeleton
    assert verify_token(KEY, 5, NONCE_A, token) is False


@pytest.mark.parametrize("alert_id", [True, 5.0, "5", None, -5, 0, 2**63, b"5"])
def test_verify_is_false_for_a_junk_alert_id_even_with_a_matching_mac(alert_id) -> None:
    assert verify_token(KEY, 5, NONCE_A, GOOD) is True
    # str(True) is "True", str(5.0) is "5.0": a formula on str() alone would happily compute something; refuse by type
    assert verify_token(KEY, alert_id, NONCE_A, oracle(KEY, 5, NONCE_A)) is False


def test_verify_bool_id_1_is_not_alert_1() -> None:
    t1 = oracle(KEY, 1, NONCE_A)
    assert verify_token(KEY, 1, NONCE_A, t1) is True
    assert verify_token(KEY, True, NONCE_A, t1) is False


@pytest.mark.parametrize("nonce", [None, NONCE_A.upper(), NONCE_A[:-1], NONCE_A + "\n", NONCE_A.encode(), "", 7])
def test_verify_is_false_for_a_junk_nonce(nonce) -> None:
    assert verify_token(KEY, 5, NONCE_A, GOOD) is True
    tok = oracle(KEY, 5, nonce) if isinstance(nonce, str) else GOOD
    assert verify_token(KEY, 5, nonce, tok) is False


@pytest.mark.parametrize("key", [None, b"", b"short", KEY.hex(), "x" * 32, 0, OTHER_KEY])
def test_verify_is_false_for_a_junk_or_other_key(key) -> None:
    assert verify_token(KEY, 5, NONCE_A, GOOD) is True
    assert verify_token(key, 5, NONCE_A, GOOD) is False


def test_verify_never_raises_on_hostile_objects() -> None:
    class Evil:
        def __str__(self):
            raise RuntimeError("boom")

        def __eq__(self, other):
            return True

        def __len__(self):
            return 64

    assert verify_token(KEY, 5, NONCE_A, GOOD) is True
    for args in [(Evil(), 5, NONCE_A, GOOD), (KEY, Evil(), NONCE_A, GOOD), (KEY, 5, Evil(), GOOD), (KEY, 5, NONCE_A, Evil())]:
        assert verify_token(*args) is False


def test_verify_uses_a_constant_time_compare() -> None:
    """Behaviour cannot show timing; this checks the module reaches for hmac.compare_digest (reviewer confirms the call site)."""
    import inspect
    assert verify_token(KEY, 5, NONCE_A, GOOD) is True
    assert "compare_digest" in inspect.getsource(tokens)


def test_new_nonce_is_32_lower_hex_and_unique() -> None:
    seen = {new_nonce() for _ in range(2000)}
    assert len(seen) == 2000
    assert all(re.fullmatch(r"[0-9a-f]{32}", n) for n in seen)


def test_new_nonce_comes_from_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """A seeded `random` must not decide the nonce."""
    import random
    random.seed(1)
    a = new_nonce()
    random.seed(1)
    b = new_nonce()
    assert a != b
