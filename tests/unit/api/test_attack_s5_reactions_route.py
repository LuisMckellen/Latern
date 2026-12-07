"""S1/S2/S3/I1/I2/I3/B1 attacks on POST /reactions through Starlette's TestClient: check order (405, 403, 503, 415, 413, 400, 401),
the identical 401 body for every refusal, exact bodies and safety headers, one WARNING per dropped reply with no secret, no nonce anywhere."""
import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from kit.s5_kit import BASE, KEY, NONCE_A, NONCE_B, OTHER_KEY, alert_of, expect, good_body, no_secret, open_alert, oracle, post, reaction_of, seed
from starlette.testclient import TestClient

from lantern.api import create_app
from lantern.tokens import TOKEN_TTL

NOW = BASE + timedelta(hours=1)
URL = "http://127.0.0.1:8500"
REJECTED = {"error": "rejected"}
BAD = {"error": "bad request"}
MAXID = 2**63 - 1


@pytest.fixture
def env(tmp_path: Path):
    db, s, ev = seed(tmp_path)
    aid = open_alert(s, ev)  # id 1, pushed, NONCE_A, created BASE
    yield db, s, ev, aid
    s.close()


def client(db: Path, *, key: bytes | None = KEY, now=NOW) -> TestClient:
    return TestClient(create_app(db, key=key, now=(lambda: now)), base_url=URL, raise_server_exceptions=False)


def safe_headers(r) -> None:
    assert r.headers.get("cache-control") == "no-store" and r.headers.get("x-content-type-options") == "nosniff", f"status={r.status_code} headers"
    no_secret(r.text)


# ---------------------------------------------------------------- 200
@pytest.mark.parametrize("action", ["useful", "not", "snooze"])
def test_a_good_reply_is_200_with_the_row_in_place_before_the_answer(env, action: str) -> None:
    db, s, _, aid = env
    r = post(client(db), good_body(aid, action))
    expect(r, 200)
    assert r.json() == {"ok": True, "alert_id": aid, "action": action}
    safe_headers(r)
    row = s.get_reaction(aid)
    assert row is not None and row["action"] == action and row["time"] == "2031-01-02T11:00:00.000000Z"  # the injected now
    assert alert_of(s, aid)["nonce"] is None


def test_charset_and_case_in_content_type_are_fine(env) -> None:
    db, s, ev, aid = env
    b = open_alert(s, ev, nonce=NONCE_B)
    expect(post(client(db), good_body(aid), ctype="application/json; charset=utf-8"), 200)
    expect(post(client(db), good_body(b, nonce=NONCE_B), ctype="Application/JSON"), 200)


def test_exactly_1024_bytes_is_parsed(env) -> None:
    db, _, _, aid = env
    core = json.dumps(good_body(aid))
    body = ("{" + " " * (1024 - len(core)) + core[1:]).encode()
    assert len(body) == 1024
    expect(post(client(db), body), 200)


def test_an_expired_reply_through_the_injected_clock(env) -> None:
    db, s, _, aid = env
    r = post(client(db, now=BASE + TOKEN_TTL + timedelta(microseconds=1)), good_body(aid))
    expect(r, 401)
    assert r.json() == REJECTED and alert_of(s, aid)["nonce"] == NONCE_A
    expect(post(client(db, now=BASE + TOKEN_TTL), good_body(aid)), 200)


# ---------------------------------------------------------------- 405
@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
def test_only_post_on_reactions(env, method: str) -> None:
    db, s, _, _ = env
    c = client(db)
    r = c.request(method, "/reactions", headers={"origin": "https://evil.example", "access-control-request-method": "POST"})
    expect(r, 405)
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
    assert s.table_count("reactions") == 0


@pytest.mark.parametrize("path", ["/alerts", "/evidence/1", "/status"])
def test_the_read_routes_stay_get_only(env, path: str) -> None:  # holds on the skeleton too
    db, _, _, aid = env
    expect(client(db).post(path, json=good_body(aid)), 405)


# ---------------------------------------------------------------- 403
@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:8500", "http://localhost:8500", "", "chrome-extension://abc"])
def test_any_origin_header_is_403_even_with_a_good_token(env, origin: str) -> None:
    db, s, _, aid = env
    r = post(client(db), good_body(aid), headers={"origin": origin})
    expect(r, 403)
    assert r.json() == {"error": "forbidden"} and s.table_count("reactions") == 0 and alert_of(s, aid)["nonce"] == NONCE_A
    safe_headers(r)


def test_origin_beats_no_key_and_bad_content_type(env) -> None:
    db, _, _, aid = env
    expect(post(client(db, key=None), good_body(aid), headers={"origin": "x"}), 403)
    expect(post(client(db), good_body(aid), ctype="text/plain", headers={"origin": "x"}), 403)


# ---------------------------------------------------------------- 503
def test_no_key_is_503_and_nothing_written(env) -> None:
    db, s, _, aid = env
    r = post(client(db, key=None), good_body(aid))
    expect(r, 503)
    assert r.json() == {"error": "reactions are not available"} and s.table_count("reactions") == 0
    safe_headers(r)


def test_no_key_beats_content_type_and_size(env) -> None:
    db, _, _, aid = env
    expect(post(client(db, key=None), b"x" * 5000, ctype="text/plain"), 503)


def test_a_broken_store_is_503(tmp_path: Path) -> None:
    bad = tmp_path / "notadb.db"
    bad.write_bytes(b"this is not a sqlite file" * 100)
    r = post(client(bad), good_body(1))
    expect(r, 503)
    assert r.json() == {"error": "the store is not available"} and "Traceback" not in r.text
    safe_headers(r)


# ---------------------------------------------------------------- 415
@pytest.mark.parametrize("ctype", [None, "text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", "application/jsonx",
                                   "application/json-patch+json", "application/ld+json", "text/json", "json", "*/*", ""])
def test_a_wrong_content_type_is_415(env, ctype) -> None:
    db, s, _, aid = env
    r = post(client(db), json.dumps(good_body(aid)).encode(), ctype=ctype)
    expect(r, 415)
    assert s.table_count("reactions") == 0
    safe_headers(r)


def test_content_type_beats_size_and_shape(env) -> None:
    db, _, _, _ = env
    expect(post(client(db), b"x" * 5000, ctype="text/plain"), 415)
    expect(post(client(db), b"not json", ctype="text/plain"), 415)


# ---------------------------------------------------------------- 413
def test_1025_bytes_is_413_even_when_it_is_a_good_reply(env) -> None:
    db, s, _, aid = env
    core = json.dumps(good_body(aid))
    body = ("{" + " " * (1025 - len(core)) + core[1:]).encode()
    assert len(body) == 1025
    r = post(client(db), body)
    expect(r, 413)
    assert r.json() == {"error": "body too large"} and s.table_count("reactions") == 0
    safe_headers(r)


@pytest.mark.parametrize("size", [1025, 4096, 10 * 1024 * 1024])
def test_big_bodies_are_413_before_parsing(env, size: int) -> None:
    db, _, _, _ = env
    expect(post(client(db), b"[" * size), 413)


def test_a_chunked_stream_over_1024_is_413(env) -> None:
    db, s, _, aid = env
    sent = []

    def gen():
        for _ in range(64):
            sent.append(1)
            yield b" " * 64

    r = client(db).post("/reactions", content=gen(), headers={"content-type": "application/json"})
    expect(r, 413)
    assert r.json() == {"error": "body too large"} and s.table_count("reactions") == 0


def test_a_chunked_stream_under_1024_is_parsed(env) -> None:
    db, _, _, aid = env
    data = json.dumps(good_body(aid)).encode()

    def gen():
        for i in range(0, len(data), 7):
            yield data[i:i + 7]

    expect(client(db).post("/reactions", content=gen(), headers={"content-type": "application/json"}), 200)


def test_balanced_1000_deep_nesting_is_too_big_so_413(env) -> None:
    """Contract tension: 1000-deep balanced nesting is >= 2000 bytes, so rule 5 (413) fires before rule 6 (400)."""
    db, _, _, _ = env
    expect(post(client(db), b"[" * 1000 + b"]" * 1000), 413)


# ---------------------------------------------------------------- 400
TOK1 = oracle(KEY, 1, NONCE_A)
BAD_BODIES = {
    "empty": b"",
    "space": b"   ",
    "null": b"null",
    "list": json.dumps([good_body(1)]).encode(),
    "scalar_int": b"1",
    "scalar_str": b'"useful"',
    "empty_obj": b"{}",
    "missing_token": json.dumps({"alert_id": 1, "action": "useful"}).encode(),
    "missing_action": json.dumps({"alert_id": 1, "token": TOK1}).encode(),
    "missing_id": json.dumps({"action": "useful", "token": TOK1}).encode(),
    "extra_key": json.dumps({**good_body(1), "nonce": NONCE_A}).encode(),
    "extra_key_null": json.dumps({**good_body(1), "x": None}).encode(),
    "dup_id": ('{"alert_id": 2, "alert_id": 1, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "dup_same": ('{"alert_id": 1, "alert_id": 1, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "dup_action": ('{"alert_id": 1, "action": "snooze", "action": "useful", "token": "%s"}' % TOK1).encode(),
    "dup_token": ('{"alert_id": 1, "action": "useful", "token": "%s", "token": "%s"}' % ("0" * 64, TOK1)).encode(),
    "id_true": json.dumps({**good_body(1), "alert_id": True}).encode(),
    "id_false": json.dumps({**good_body(1), "alert_id": False}).encode(),
    "id_float": ('{"alert_id": 1.0, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "id_exp": ('{"alert_id": 1e0, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "id_neg_zero": ('{"alert_id": -0, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "id_str": json.dumps({**good_body(1), "alert_id": "1"}).encode(),
    "id_zero": json.dumps({**good_body(1), "alert_id": 0}).encode(),
    "id_neg": json.dumps({**good_body(1), "alert_id": -1}).encode(),
    "id_2_63": json.dumps({**good_body(1), "alert_id": 2**63}).encode(),
    "id_huge": json.dumps({**good_body(1), "alert_id": 10**30}).encode(),
    "id_900_digits": ('{"alert_id": %s, "action": "useful", "token": "%s"}' % ("9" * 900, TOK1)).encode(),
    "id_null": json.dumps({**good_body(1), "alert_id": None}).encode(),
    "id_list": json.dumps({**good_body(1), "alert_id": [1]}).encode(),
    "id_obj": json.dumps({**good_body(1), "alert_id": {"$gt": 0}}).encode(),
    "id_nan": ('{"alert_id": NaN, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "id_inf": ('{"alert_id": Infinity, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "id_neginf": ('{"alert_id": -Infinity, "action": "useful", "token": "%s"}' % TOK1).encode(),
    "act_ignored": json.dumps({**good_body(1), "action": "ignored"}).encode(),
    "act_missed": json.dumps({**good_body(1), "action": "missed"}).encode(),
    "act_case": json.dumps({**good_body(1), "action": "Useful"}).encode(),
    "act_space": json.dumps({**good_body(1), "action": "useful "}).encode(),
    "act_nul": json.dumps({**good_body(1), "action": "useful\u0000"}).encode(),
    "act_list": json.dumps({**good_body(1), "action": ["useful"]}).encode(),
    "act_null": json.dumps({**good_body(1), "action": None}).encode(),
    "tok_upper": json.dumps({**good_body(1), "token": TOK1.upper()}).encode(),
    "tok_short": json.dumps({**good_body(1), "token": TOK1[:-1]}).encode(),
    "tok_long": json.dumps({**good_body(1), "token": TOK1 + "0"}).encode(),
    "tok_newline": json.dumps({**good_body(1), "token": TOK1 + "\n"}).encode(),
    "tok_nul": json.dumps({**good_body(1), "token": TOK1[:63] + "\u0000"}).encode(),
    "tok_int": json.dumps({**good_body(1), "token": 123}).encode(),
    "tok_null": json.dumps({**good_body(1), "token": None}).encode(),
    "tok_surrogate": ('{"alert_id": 1, "action": "useful", "token": "%s\\ud800"}' % TOK1[:63]).encode(),
    "trailing_garbage": json.dumps(good_body(1)).encode() + b"x",
    "two_objects": json.dumps(good_body(1)).encode() * 2,
    "trailing_comma": json.dumps(good_body(1)).encode()[:-1] + b",}",
    "single_quotes": json.dumps(good_body(1)).replace('"', "'").encode(),
    "comment": b"/*x*/" + json.dumps(good_body(1)).encode(),
    "bom": b"\xef\xbb\xbf" + json.dumps(good_body(1)).encode(),
    "utf16": json.dumps(good_body(1)).encode("utf-16"),
    "utf16le": json.dumps(good_body(1)).encode("utf-16-le"),
    "utf32": json.dumps(good_body(1)).encode("utf-32"),
    "bad_utf8": b'{"alert_id": 1, "action": "useful\xff", "token": "' + TOK1.encode() + b'"}',
    "overlong_utf8": b'{"alert_id": 1, "action": "\xc0\xafuseful", "token": "' + TOK1.encode() + b'"}',
    "unclosed_deep": b"[" * 1000,
    "deep_in_value": b'{"alert_id": ' + b"[" * 990,
    "deep_obj": b'{"a":' * 200,
    "nul_byte_body": b"\x00" * 10,
}


@pytest.mark.parametrize("name", list(BAD_BODIES))
def test_a_bad_body_is_400_never_500(env, name: str) -> None:
    db, s, _, aid = env
    body = BAD_BODIES[name]
    assert len(body) <= 1024, "keep 400 cases under the size limit"
    r = post(client(db), body)
    expect(r, 400)
    assert r.json() == BAD and s.table_count("reactions") == 0 and alert_of(s, aid)["nonce"] == NONCE_A
    safe_headers(r)


# ---------------------------------------------------------------- 401
def test_every_refusal_is_the_identical_401(env) -> None:
    db, s, ev, aid = env
    fresh = open_alert(s, ev, nonce=None, status="new")
    more = open_alert(s, ev, nonce=None, status="more")
    muted = open_alert(s, ev, nonce=None, status="muted")
    old = open_alert(s, ev, nonce=NONCE_B, created=BASE - timedelta(days=10))
    other = open_alert(s, ev, nonce=NONCE_B)
    spent = open_alert(s, ev, nonce=NONCE_B)
    c = client(db)
    expect(post(c, good_body(spent, nonce=NONCE_B)), 200)
    cases = {
        "forged": {"alert_id": aid, "action": "useful", "token": "0" * 64},
        "other_key": good_body(aid, key=OTHER_KEY),
        "other_nonce": good_body(aid, nonce=NONCE_B),
        "other_alert": {"alert_id": aid, "action": "useful", "token": oracle(KEY, other, NONCE_B)},
        "unknown": good_body(4242),
        "max_unknown": good_body(MAXID),
        "never_pushed": good_body(fresh),
        "more": good_body(more),
        "muted": good_body(muted),
        "expired": good_body(old, nonce=NONCE_B),
        "replay_same": good_body(spent, nonce=NONCE_B),
        "replay_other_action": good_body(spent, "snooze", nonce=NONCE_B),
    }
    raws = {}
    for name, body in cases.items():
        r = post(c, body)
        expect(r, 401)
        safe_headers(r)
        raws[name] = (r.content, r.headers.get("content-length"), r.headers.get("content-type"))
    assert len(set(raws.values())) == 1, raws
    assert json.loads(next(iter(raws.values()))[0]) == REJECTED
    assert s.table_count("reactions") == 1 and alert_of(s, aid)["nonce"] == NONCE_A and reaction_of(s, spent)["action"] == "useful"


def test_two_requests_racing_through_one_app_one_wins(env) -> None:
    import threading
    db, s, _, aid = env
    c = client(db)
    out: list[int] = []
    barrier = threading.Barrier(4)

    def go(action: str) -> None:
        barrier.wait()
        out.append(post(c, good_body(aid, action)).status_code)

    ts = [threading.Thread(target=go, args=(a,)) for a in ("useful", "not", "snooze", "useful")]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert sorted(out) == [200, 401, 401, 401], f"status={out}"
    assert s.table_count("reactions") == 1


# ---------------------------------------------------------------- logs
def dropped(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "lantern.api" and r.levelno == logging.WARNING and "reaction dropped" in r.getMessage()]


@pytest.mark.parametrize("body,reason,alert", [
    ({"alert_id": 1, "action": "useful", "token": "0" * 64}, "bad_token", 1),
    (good_body(4242), "unknown_alert", 4242),
    ({"alert_id": "1", "action": "useful", "token": TOK1}, "malformed", None),
    ({"alert_id": 1, "action": "IGNORED", "token": TOK1}, "malformed", 1),
    (b"{not json", "malformed", None),
])
def test_exactly_one_warning_per_dropped_reply(env, caplog, body, reason: str, alert) -> None:
    db, _, _, _ = env
    caplog.set_level(logging.DEBUG)
    r = post(client(db), body)
    assert r.status_code in (400, 401), f"status={r.status_code}"
    recs = dropped(caplog)
    assert len(recs) == 1, [x.getMessage() for x in caplog.records]
    msg = recs[0].getMessage()
    assert reason in msg
    if alert is None:
        assert "alert=" not in msg
    else:
        assert f"alert={alert}" in msg


def test_replay_and_expired_reasons_are_logged(env, caplog) -> None:
    db, s, ev, aid = env
    old = open_alert(s, ev, nonce=NONCE_B, created=BASE - timedelta(days=10))
    c = client(db)
    expect(post(c, good_body(aid)), 200)
    caplog.set_level(logging.DEBUG)
    expect(post(c, good_body(aid, "not")), 401)
    expect(post(c, good_body(old, nonce=NONCE_B)), 401)
    msgs = [r.getMessage() for r in dropped(caplog)]
    assert len(msgs) == 2 and "not_open" in msgs[0] and f"alert={aid}" in msgs[0] and "expired" in msgs[1] and f"alert={old}" in msgs[1]


def test_logs_never_hold_token_nonce_key_raw_body_or_header_values(env, caplog) -> None:
    db, s, _, aid = env
    caplog.set_level(logging.DEBUG)
    c = client(db)
    probe = {"x-probe": "PROBE-HEADER-7d1e", "user-agent": "UA-PROBE-91ac", "cookie": "session=COOKIE-PROBE-55"}
    bodies = [
        {"alert_id": aid, "action": "useful", "token": oracle(OTHER_KEY, aid, NONCE_A)},
        {"alert_id": aid, "action": "RAWBODY-MARKER-1", "token": TOK1},
        b'{"alert_id": 1, "RAWBODY-MARKER-2": 1}',
        b"RAWBODY-MARKER-3 not json",
        good_body(aid),
        good_body(aid),
    ]
    statuses = [post(c, b, headers=probe).status_code for b in bodies]
    assert statuses == [401, 400, 400, 400, 200, 401], f"status={statuses}"
    assert len(dropped(caplog)) == 5
    text = "\n".join(f"{r.name} {r.getMessage()} {r.args!r}" for r in caplog.records)
    no_secret(text)
    for leak in ("RAWBODY-MARKER", "PROBE-HEADER", "UA-PROBE", "COOKIE-PROBE", TOK1, oracle(OTHER_KEY, aid, NONCE_A)):
        assert leak not in text, leak


def test_a_413_415_403_405_503_writes_no_secret_either(env, caplog) -> None:
    db, _, _, aid = env
    caplog.set_level(logging.DEBUG)
    body = json.dumps(good_body(aid)).encode()
    got = [
        post(client(db), body + b" " * 2000).status_code,
        post(client(db), body, ctype="text/plain").status_code,
        post(client(db), body, headers={"origin": "x"}).status_code,
        client(db).get("/reactions").status_code,
        post(client(db, key=None), body).status_code,
    ]
    assert got == [413, 415, 403, 405, 503], f"status={got}"
    no_secret("\n".join(r.getMessage() for r in caplog.records))
    assert TOK1 not in "\n".join(r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- no nonce anywhere
def test_get_alerts_and_status_never_show_the_nonce_or_token(env) -> None:  # holds on the skeleton for the read routes
    db, _, _, aid = env
    c = client(db)
    for path in ("/alerts", "/alerts?status=pushed", "/status", "/evidence/1"):
        r = c.get(path)
        expect(r, 200)
        assert "nonce" not in r.text and NONCE_A not in r.text and TOK1 not in r.text


def test_after_a_reaction_no_route_shows_the_token(env) -> None:
    db, _, _, aid = env
    c = client(db)
    expect(post(c, good_body(aid)), 200)
    for path in ("/alerts", "/status"):
        r = c.get(path)
        assert TOK1 not in r.text and "nonce" not in r.text


def test_a_foreign_host_header_is_refused_on_post_too(env) -> None:  # holds on the skeleton (host check runs first)
    db, s, _, aid = env
    r = TestClient(create_app(db, key=KEY), base_url="http://evil.example.net").post("/reactions", json=good_body(aid))
    expect(r, 400)
    assert s.table_count("reactions") == 0
