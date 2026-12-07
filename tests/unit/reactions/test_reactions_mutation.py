"""Mutation slice for react(): the refusal carries its reason as text, a reaction row already there is refused before anything else
is tried, and a reply that loses the race at the insert is refused as not_open with the nonce kept."""
from datetime import timedelta
from pathlib import Path

import pytest
from kit.s5_kit import BASE, KEY, NONCE_A, alert_of, oracle, open_alert, seed

from lantern.reactions import Rejected, react
from lantern.store import iso

NOW = BASE + timedelta(hours=1)


@pytest.fixture
def env(tmp_path: Path):
    db, s, ev = seed(tmp_path)
    aid = open_alert(s, ev)
    yield s, aid
    s.close()


def test_the_refusal_text_is_its_reason() -> None:
    e = Rejected("expired")
    assert (str(e), e.reason, e.args) == ("expired", "expired", ("expired",))


def test_a_reaction_row_already_there_is_refused_before_the_insert(env, monkeypatch: pytest.MonkeyPatch) -> None:
    s, aid = env
    assert s.add_reaction(aid, "useful", iso(NOW)) is True  # a row, but the nonce was not spent
    monkeypatch.setattr(s, "add_reaction", lambda *a, **k: pytest.fail("react tried a second insert"))
    with pytest.raises(Rejected) as e:
        react(s, KEY, aid, "not", oracle(KEY, aid, NONCE_A), NOW)
    assert e.value.reason == "not_open"


def test_losing_the_race_at_the_insert_is_not_open_and_keeps_the_nonce(env, monkeypatch: pytest.MonkeyPatch) -> None:
    s, aid = env
    monkeypatch.setattr(s, "add_reaction", lambda *a, **k: False)
    with pytest.raises(Rejected) as e:
        react(s, KEY, aid, "useful", oracle(KEY, aid, NONCE_A), NOW)
    assert e.value.reason == "not_open"
    assert alert_of(s, aid)["nonce"] == NONCE_A
