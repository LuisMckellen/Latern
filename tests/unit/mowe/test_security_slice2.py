"""Findings of the Opus security review of the Möwe slice (lantern-v1-security-slice2.md): M1, L1, L2, L3."""
import random
import re
import time

import pytest

from lantern.mowe import Refused
from lantern.mowe.credentials import carries_secret, env_secrets
from lantern.mowe.robots import _glob, parse
from tests.kit.mowe_stubs import ALLOW, make_world, robots


# ---------------------------------------------------------------- M1: no password in the append-only row
@pytest.mark.parametrize("url", [
    "https://alice:hunter2pass@www.example.org/feed",
    "https://ghp_abcdef123456@www.example.org/feed",
    "https://www.example.org%40evil.example.net/",
    "http:alice:hunter2pass@www.example.org/",
    "http:/alice:hunter2pass@www.example.org/",
    "alice:hunter2pass@www.example.org/",
], ids=["user-pass", "token-as-user", "pct-at", "no-slashes", "one-slash", "no-scheme"])
def test_m1_userinfo_is_not_kept_in_the_evidence_row(tmp_path, url):
    w = make_world(tmp_path)
    with pytest.raises(Refused) as ei:
        w.mowe.fetch("rcp", url, ALLOW)
    assert ei.value.code in {"url", "scheme"}
    assert ei.value.evidence_id is not None
    row = w.row(ei.value.evidence_id)
    assert row["url"] == "[redacted]"
    assert "hunter2pass" not in str(row) and "ghp_abcdef123456" not in str(row)


@pytest.mark.parametrize("url", ["ftp://www.example.org/x", "http://www.example.org/a@b", "http://www.example.org/?mail=a@b.c"])
def test_m1_a_plain_bad_url_is_still_stored_as_written(tmp_path, url):
    w = make_world(tmp_path)
    with pytest.raises(Refused) as ei:
        w.mowe.fetch("rcp", url, ["www.example.org"] if url.startswith("ftp") else ["nope.example.net"])
    assert ei.value.evidence_id is not None
    assert w.row(ei.value.evidence_id)["url"] == url


# ---------------------------------------------------------------- L1: non-ASCII robots rule
def test_l1_non_ascii_disallow_is_obeyed(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("www.example.org", "/robots.txt", robots("User-agent: *\nDisallow: /café\n"))
    with pytest.raises(Refused) as ei:
        w.mowe.fetch("rcp", "http://www.example.org/caf%C3%A9", ALLOW)
    assert ei.value.code == "robots"


# ---------------------------------------------------------------- L2: robots matching is linear
def test_l2_robots_match_is_cheap():
    body = "User-agent: *\n" + "".join(f"Disallow: *{'a' * (254 - i % 50)}b\n" for i in range(200))
    rules = parse(body, "lantern")
    start = time.perf_counter()
    assert rules.allows("/" + "a" * 2000) is True
    assert time.perf_counter() - start < 0.5


def _regex(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    rx = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.compile(rx + ("\\Z" if anchored else ""), re.S)


def test_l2_the_matcher_agrees_with_a_regex_reference():
    rng = random.Random(7)
    for _ in range(20000):
        pattern = "".join(rng.choice("ab*/$") for _ in range(rng.randint(0, 7)))
        text = "".join(rng.choice("ab/$") for _ in range(rng.randint(0, 9)))
        assert _glob(pattern, text) == bool(_regex(pattern).match(text)), (pattern, text)


# ---------------------------------------------------------------- L3: more credential names
@pytest.mark.parametrize("query", ["jwt=eyJhbGciOi.x.y", "auth_key=abcd1234", "sessionid=abcd1234", "pass=hunter2", "appkey=abcd1234",
                                   "sid=abcd1234", "PHPSESSID=abcd1234", "passphrase=abcd1234", "oauth=abcd1234"])
def test_l3_credential_param_names_are_refused(tmp_path, query):
    w = make_world(tmp_path)
    with pytest.raises(Refused) as ei:
        w.mowe.fetch("rcp", f"http://www.example.org/a?{query}", ALLOW)
    assert ei.value.code == "secret"


@pytest.mark.parametrize("query", ["page=2", "session=12", "code=de", "author=anna", "session_date=2026", "bypass=1", "q=pass"])
def test_l3_ordinary_params_are_still_fine(query):
    assert carries_secret(f"http://www.example.org/a?{query}", []) is False


@pytest.mark.parametrize("name", ["GITHUB_PAT", "SERVICE_CREDENTIALS", "DEPLOY_AUTH"])
def test_l3_more_env_names_count_as_secrets(name):
    assert env_secrets({name: "abcdefgh1234"}) == ["abcdefgh1234"]


@pytest.mark.parametrize("name", ["PATH", "COMPAT", "AUTHOR"])
def test_l3_unrelated_env_names_are_not_secrets(name):
    assert env_secrets({name: "abcdefgh1234"}) == []
