"""Attacker tests: an outbound URL must never carry a key / token / password / known secret (S2)."""
from __future__ import annotations

import os

import pytest

from kit.mowe_stubs import (
    ALLOW,
    SECRET,
    World,
    assert_wire_safe,
    expect_ok,
    expect_refusal,
    make_world,
    pct_all,
    pct_all_lower,
)
from lantern.mowe import MoweError, Refused

LEAKS = (SECRET, pct_all(SECRET), pct_all_lower(SECRET), "hunter2", "abc123xyz")


def _assert_no_leak(w: World, e: MoweError) -> None:
    texts = [str(e), repr(e), e.detail, repr(e.args), repr(w.row(e.evidence_id))]
    for t in texts:
        for leak in LEAKS:
            assert leak not in t, f"secret leaked: {leak!r} in {t[:200]!r}"
    for r in w.transport.requests:
        for leak in LEAKS:
            assert leak not in repr(r)


@pytest.mark.parametrize("query", [
    "api_key=abc123xyz", "apikey=abc123xyz", "key=abc123xyz", "API_KEY=abc123xyz", "Api-Key=abc123xyz",
    "token=abc123xyz", "access_token=abc123xyz", "auth_token=abc123xyz", "refresh_token=abc123xyz",
    "password=hunter2", "passwd=hunter2", "pwd=hunter2", "secret=abc123xyz", "client_secret=abc123xyz",
    "credential=abc123xyz", "credentials=abc123xyz", "x-api-key=abc123xyz", "q=1&token=abc123xyz",
    "api%5Fkey=abc123xyz", "%74oken=abc123xyz", "private_key=abc123xyz", "session_token=abc123xyz",
])
def test_credential_looking_parameter_refused(tmp_path, query):
    w = make_world(tmp_path)
    e = expect_refusal(w, f"http://www.example.org/x?{query}", ALLOW, "secret", exc_type=Refused, check_url=False)
    assert w.resolver.calls == [] and w.transport.seen == []
    _assert_no_leak(w, e)


@pytest.mark.parametrize("url", [
    f"http://www.example.org/x?q={SECRET}",
    f"http://www.example.org/x?q=pre{SECRET}post",
    f"http://www.example.org/{SECRET}/x",
    f"http://www.example.org/x;{SECRET}",
    f"http://www.example.org/x?q={pct_all(SECRET)}",
    f"http://www.example.org/x?q={pct_all_lower(SECRET)}",
    f"http://www.example.org/{pct_all(SECRET)}",
    f"http://www.example.org/x?{SECRET}",
    f"http://{SECRET}.example.org/x",
    f"http://www.example.org/x?q={SECRET.replace('-', '%2D')}",
], ids=["query-value", "embedded", "path", "matrix", "pct-upper", "pct-lower", "pct-path", "bare-query",
        "host-label", "partial-pct"])
def test_known_secret_value_refused_anywhere(tmp_path, url):
    w = make_world(tmp_path)
    e = expect_refusal(w, url, ["*.example.org"], "secret", exc_type=Refused, check_url=False)
    assert w.resolver.calls == [] and w.transport.seen == []
    _assert_no_leak(w, e)


@pytest.mark.parametrize("url", ["http://www.example.org/search?q=llm&page=2", "http://www.example.org/x?sort=new",
                                 "http://www.example.org/blog/2026/12/post"],
                         ids=["q-page", "sort", "path"])
def test_control_innocent_urls_pass(tmp_path, url):
    w = make_world(tmp_path)
    expect_ok(w, url)
    assert_wire_safe(w)


def test_empty_secret_value_does_not_block_everything(tmp_path):
    w = make_world(tmp_path, secrets=["", SECRET])
    expect_ok(w, "http://www.example.org/x?q=1")
    assert_wire_safe(w)


def test_secret_never_in_evidence_url_column(tmp_path):
    w = make_world(tmp_path)
    url = f"http://www.example.org/x?q={SECRET}"
    e = expect_refusal(w, url, ALLOW, "secret", exc_type=Refused, check_url=False)
    row = w.row(e.evidence_id)
    assert SECRET not in str(row["url"]) and SECRET not in str(row["excerpt"])
    for eid in w.store.all_evidence_ids():
        assert SECRET not in repr(w.store.get_evidence(eid))


def test_secret_check_happens_before_dns_and_robots(tmp_path):
    w = make_world(tmp_path)
    w.resolver.set("www.example.org", OSError("must not resolve"))
    expect_refusal(w, "http://www.example.org/x?token=abc123xyz", ALLOW, "secret", exc_type=Refused, check_url=False)
    assert w.resolver.calls == [] and w.transport.seen == []


# ---------------------------------------------------------------- env default
@pytest.mark.parametrize("name", ["LANTERN_TEST_API_KEY", "LANTERN_TEST_TOKEN", "LANTERN_TEST_SECRET", "OPENAI_KEY"])
def test_default_secrets_come_from_env(tmp_path, monkeypatch, name):
    for k in list(os.environ):
        if k.upper().endswith(("KEY", "TOKEN", "SECRET")):
            monkeypatch.delenv(k, raising=False)
    value = "envsecret-7c1e9a0b2d4f"
    monkeypatch.setenv(name, value)
    w = make_world(tmp_path, secrets=None)
    expect_ok(w, "http://www.example.org/innocent?q=1")
    w.clock.advance(5)
    e = expect_refusal(w, f"http://www.example.org/x?q={value}", ALLOW, "secret", exc_type=Refused, check_url=False)
    assert value not in str(e) and value not in repr(w.row(e.evidence_id))
    assert all(value not in repr(r) for r in w.transport.requests)


def test_env_var_not_named_like_a_secret_is_not_a_secret(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.upper().endswith(("KEY", "TOKEN", "SECRET")):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANTERN_TEST_TOPIC", "transformers")
    w = make_world(tmp_path, secrets=None)
    expect_ok(w, "http://www.example.org/search?q=transformers")
    assert_wire_safe(w)


def test_explicit_secrets_list_is_used(tmp_path):
    w = make_world(tmp_path, secrets=["zz-other-secret-55"])
    e = expect_refusal(w, "http://www.example.org/x?q=zz-other-secret-55", ALLOW, "secret",
                       exc_type=Refused, check_url=False)
    assert "zz-other-secret-55" not in repr(w.row(e.evidence_id))
