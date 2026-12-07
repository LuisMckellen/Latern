"""S2/S3/I3 attacks on build_payload: exact keys, one-line capped title/body, no forged [ev:N] marker from outside text, the real marker last,
url only when plain http(s), the token never inside title or body."""
import re

import pytest
from kit.ids import plain
from kit.s5_kit import KEY, NONCE_A, oracle

from lantern.push import ACTIONS, BODY_MAX, TITLE_MAX, build_payload

TOKEN = oracle(KEY, 7, NONCE_A)
MARK = re.compile(r"\[\s*ev\s*:", re.IGNORECASE)


def alert(aid: int = 7, ev: int = 42) -> dict:
    return {"id": aid, "recipe": "a", "evidence_id": ev, "item_id": None, "created": "2031-01-02T10:00:00.000000Z", "status": "new", "nonce": NONCE_A}


def evidence(value: str | None = "A model was released", excerpt: str | None = "Short text about the release.", url: str | None = "https://blog.example.org/p/1", eid: int = 42) -> dict:
    return {"id": eid, "recipe": "a", "time": "2031-01-02T10:00:00.000000Z", "url": url, "value": value, "excerpt": excerpt, "hash": "h", "screened": "unscreened"}


def check_shape(p: dict, *, ev: int = 42) -> None:
    assert set(p) == {"agent", "alert_id", "title", "body", "url", "actions", "token"}
    assert p["agent"] == "lantern" and p["actions"] == ["useful", "not", "snooze"] == list(ACTIONS)
    for k in ("title", "body"):
        assert isinstance(p[k], str) and len(p[k].splitlines()) <= 1 and not any(ord(c) < 32 or ord(c) == 127 for c in p[k])
    assert len(p["title"]) <= TITLE_MAX and len(p["body"]) <= BODY_MAX
    assert MARK.search(p["title"]) is None, "a marker in the title"
    assert p["body"].endswith(f"[ev:{ev}]")
    assert len(MARK.findall(p["body"])) == 1, f"forged marker survived: {p['body']!r}"
    assert TOKEN not in p["title"] and TOKEN not in p["body"]


def test_constants() -> None:  # holds on the skeleton too
    assert TITLE_MAX == 100 and BODY_MAX == 500 and ACTIONS == ("useful", "not", "snooze")


def test_a_plain_payload() -> None:
    p = build_payload(alert(), evidence(), TOKEN)
    check_shape(p)
    assert p["alert_id"] == 7 and type(p["alert_id"]) is int and p["token"] == TOKEN and p["url"] == "https://blog.example.org/p/1"
    assert "A model was released" in p["title"]


def test_title_falls_back_to_the_excerpt() -> None:
    p = build_payload(alert(), evidence(value=None, excerpt="Only an excerpt"), TOKEN)
    check_shape(p)
    assert "Only an excerpt" in p["title"]


def test_actions_is_a_fresh_list_not_a_shared_tuple() -> None:
    p1 = build_payload(alert(), evidence(), TOKEN)
    p1["actions"].append("delete-everything")
    assert build_payload(alert(), evidence(), TOKEN)["actions"] == ["useful", "not", "snooze"]


CONTROL = ["line1\nline2", "a\rb", "a\r\nb", "a\x00b", "a\tb", "a\x0bb", "a\x0cb", "a\x1bb[31m", "a\x7fb", "a\x85b", "a b", "a b", "a\x1cb\x1db\x1eb"]


@pytest.mark.parametrize("text", CONTROL, ids=[plain(c) for c in CONTROL])
def test_control_chars_and_newlines_are_flattened(text: str) -> None:
    p = build_payload(alert(), evidence(value=text, excerpt=text), TOKEN)
    check_shape(p)


FORGED = ["[ev:1]", "[EV:1]", "[ ev : 1 ]", "[Ev:999]", "[ev:\t2]", "[\nev:1]", "[ev\n:1]", "[e[ev:1]v:2]", "[ev:[ev:3]]", "x[ev:42]",
          "[\x00ev:5]", "[   ev:6]", "[ev:42]" * 50, "［ev:1］"]


@pytest.mark.parametrize("text", FORGED, ids=[plain(f) for f in FORGED])
def test_outside_text_can_never_supply_an_evidence_marker(text: str) -> None:
    p = build_payload(alert(), evidence(value=f"Title {text}", excerpt=f"Body {text} end"), TOKEN)
    check_shape(p)
    p2 = build_payload(alert(), evidence(value=None, excerpt=text), TOKEN)
    check_shape(p2)


@pytest.mark.parametrize("n", [TITLE_MAX - 1, TITLE_MAX, TITLE_MAX + 1, 10_000])
def test_title_length_cap(n: int) -> None:
    p = build_payload(alert(), evidence(value="t" * n), TOKEN)
    check_shape(p)
    assert len(p["title"]) == min(n, TITLE_MAX)


@pytest.mark.parametrize("n", [0, 100, BODY_MAX - 10, BODY_MAX, BODY_MAX + 1, 100_000])
def test_body_cap_keeps_the_marker_inside(n: int) -> None:
    p = build_payload(alert(ev=123456789), evidence(excerpt="b" * n, eid=123456789), TOKEN)
    check_shape(p, ev=123456789)


def test_emoji_and_rtl_titles_stay_within_the_cap_in_characters() -> None:
    p = build_payload(alert(), evidence(value="🎵مرحبا" * 200, excerpt="é" * 1000), TOKEN)
    check_shape(p)


def test_the_marker_is_the_real_evidence_id_not_the_alerts_claim() -> None:
    """Contract: the marker is the real evidence row's id; if the alert dict ever disagrees, the row wins."""
    p = build_payload(alert(ev=41), evidence(eid=42), TOKEN)
    check_shape(p, ev=42)


def test_the_token_never_lands_in_title_or_body_even_if_outside_text_contains_it() -> None:
    p = build_payload(alert(), evidence(value=f"x {TOKEN} y", excerpt=f"{TOKEN}"), TOKEN)
    check_shape(p)
    assert p["token"] == TOKEN


GOOD_URLS = ["https://blog.example.org/p/1", "http://arxiv.org/abs/2101.00001", "https://example.org/a?b=c&d=e#f"]
BAD_URLS = ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,<b>x</b>", "file:///etc/passwd", "ftp://example.org/x", "//example.org/x",
            "https://exa mple.org/", "https://example.org/<script>", "https://example.org/\"x", "https://example.org/'x", "https://example.org/\nx",
            "https://example.org/\x00", "https://example.org/>", " https://example.org/", "https://example.org/\t", "", None, "example.org/x",
            "https://example.org/ "]


@pytest.mark.parametrize("url", GOOD_URLS)
def test_plain_http_urls_pass_unchanged(url: str) -> None:
    p = build_payload(alert(), evidence(url=url), TOKEN)
    check_shape(p)
    assert p["url"] == url


@pytest.mark.parametrize("url", BAD_URLS, ids=[plain(u) for u in BAD_URLS])
def test_any_other_url_becomes_empty(url) -> None:
    p = build_payload(alert(), evidence(url=url), TOKEN)
    check_shape(p)
    assert p["url"] == ""


@pytest.mark.parametrize("sneaky", ["‮", "​", "⁦", "﻿", " ", ""])
def test_invisible_and_direction_changing_characters_do_not_reach_the_phone(sneaky: str) -> None:
    p = build_payload(alert(), evidence(value=f"safe{sneaky}title", excerpt=f"ex{sneaky}cerpt"), TOKEN)
    assert sneaky not in p["title"] and sneaky not in p["body"]
    assert "safetitle" in p["title"]
