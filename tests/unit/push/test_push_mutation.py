"""Mutation slice for the pusher. HubPusher talks to a fake socket and a fake clock here (no port): the exact request bytes, the Host line
for ::1, the time limit at its edges, a status line split over two reads, the 16 KiB head limit at its edge, NaN refused, and every error text.
push_pending runs on a real temp store: an alert that already has a reply is marked and the pass goes on, a missing or broken evidence row
keeps only that alert, and the log lines name the alert and the error type. build_payload: each fallback of the title and the body."""
import json
import logging
import types
from datetime import UTC, datetime
from pathlib import Path

import pytest
from kit.s5_kit import KEY, seed
from kit.sched_kit import pin_tz

from lantern import push
from lantern.push import BODY_MAX, MAX_HEAD, URL_MAX, HubPusher, PushError, _first_line, build_payload, push_pending
from lantern.store import iso

PAYLOAD = {"agent": "lantern", "alert_id": 7, "title": "T", "body": "B [ev:1]", "url": "", "actions": ["useful", "not", "snooze"], "token": "t"}


# ---- HubPusher on a fake socket


class FakeSock:
    def __init__(self, chunks: list[bytes], recv_error: OSError | None = None) -> None:
        self.chunks, self.recv_error = list(chunks), recv_error
        self.sent, self.timeouts, self.sizes = b"", [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def settimeout(self, t):
        self.timeouts.append(t)

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def recv(self, n: int) -> bytes:
        self.sizes.append(n)
        if self.recv_error is not None:
            raise self.recv_error
        return self.chunks.pop(0) if self.chunks else b""


def wire(monkeypatch: pytest.MonkeyPatch, sock: FakeSock | None = None, *, connect_error: OSError | None = None, times: list[float] | None = None) -> dict:
    seen: dict = {}

    def create_connection(address, **kw):
        seen["address"], seen["kw"] = address, kw
        if connect_error is not None:
            raise connect_error
        return sock

    monkeypatch.setattr(push, "socket", types.SimpleNamespace(create_connection=create_connection))
    if times is not None:
        clock = iter(times)
        last = [times[-1]]

        def monotonic() -> float:
            last[0] = next(clock, last[0])
            return last[0]

        monkeypatch.setattr(push, "time", types.SimpleNamespace(monotonic=monotonic))
    return seen


def push_error(pusher: HubPusher, payload: dict = PAYLOAD) -> str:
    with pytest.raises(PushError) as e:
        pusher(payload)
    return str(e.value)


def test_the_request_bytes_are_exactly_the_post_with_its_fixed_head(monkeypatch: pytest.MonkeyPatch) -> None:
    sock = FakeSock([b"HTTP/1.1 204 No Content\r\n"])
    seen = wire(monkeypatch, sock)
    HubPusher(port=8123, timeout=2.5, headers={"X-Hub-Key": "k1"})(PAYLOAD)
    body = json.dumps(PAYLOAD).encode()
    assert sock.sent == (b"POST /api/push/agent HTTP/1.1\r\nHost: 127.0.0.1:8123\r\nContent-Type: application/json\r\n"
                         + f"Content-Length: {len(body)}\r\n".encode() + b"Connection: close\r\nAccept: */*\r\nUser-Agent: lantern\r\nX-Hub-Key: k1\r\n\r\n" + body)
    assert seen == {"address": ("127.0.0.1", 8123), "kw": {"timeout": 2.5}}
    assert sock.timeouts and all(isinstance(t, float) and 0 < t <= 2.5 for t in sock.timeouts)
    assert sock.sizes == [1024]


def test_the_host_line_of_ipv6_has_brackets(monkeypatch: pytest.MonkeyPatch) -> None:
    sock = FakeSock([b"HTTP/1.0 200 OK\r\n"])
    wire(monkeypatch, sock)
    HubPusher(host="::1", port=8100)(PAYLOAD)
    assert b"\r\nHost: [::1]:8100\r\n" in sock.sent


def test_a_status_line_in_two_reads_is_joined(monkeypatch: pytest.MonkeyPatch) -> None:
    wire(monkeypatch, FakeSock([b"HTTP/1.1 2", b"01 Created\r\n"]))
    assert HubPusher()(PAYLOAD) is None


def test_a_head_of_exactly_16_kib_is_read_on_and_one_more_read_is_too_long(monkeypatch: pytest.MonkeyPatch) -> None:
    full = [b"x" * 1024] * (MAX_HEAD // 1024)
    wire(monkeypatch, FakeSock([*full, b"\r\n"]))
    assert push_error(HubPusher()) == "hub push failed: not an HTTP answer"  # read on after exactly MAX_HEAD bytes
    wire(monkeypatch, FakeSock([*full, b"y", b"\r\n"]))
    assert push_error(HubPusher()) == "hub push failed: no status line"


def test_the_time_limit_ends_at_zero_left_and_not_before(monkeypatch: pytest.MonkeyPatch) -> None:
    wire(monkeypatch, FakeSock([b"HTTP/1.1 200 OK\r\n"]), times=[100.0, 102.5])  # 0.5 s left: still fine
    assert HubPusher(timeout=3.0)(PAYLOAD) is None
    wire(monkeypatch, FakeSock([b"HTTP/1.1 200 OK\r\n"]), times=[100.0, 103.0])  # exactly nothing left
    assert push_error(HubPusher(timeout=3.0)) == "hub push failed: TimeoutError"


@pytest.mark.parametrize("chunks, recv_error, connect_error, text", [
    ([], None, ConnectionRefusedError(111, "refused"), "hub push failed: ConnectionRefusedError"),
    ([], ConnectionResetError(104, "reset"), None, "hub push failed: ConnectionResetError"),
    ([], None, None, "hub push failed: connection closed"),
    ([b"HTTP/1.1 500 Oops\r\n"], None, None, "hub push failed: status 500"),
    ([b"SMTP ready\r\n"], None, None, "hub push failed: not an HTTP answer"),
], ids=["connect", "recv", "closed", "status", "not-http"])
def test_every_push_error_has_its_exact_text(monkeypatch: pytest.MonkeyPatch, chunks, recv_error, connect_error, text: str) -> None:
    wire(monkeypatch, FakeSock(chunks, recv_error), connect_error=connect_error)
    assert push_error(HubPusher()) == text


def test_a_payload_with_nan_is_refused_before_any_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = wire(monkeypatch, FakeSock([b"HTTP/1.1 200 OK\r\n"]))
    assert push_error(HubPusher(), {**PAYLOAD, "title": float("nan")}) == "hub push failed: payload cannot be sent"
    assert seen == {}


def test_the_defaults_are_the_local_hub_and_three_seconds() -> None:
    p = HubPusher()
    assert (p.host, p.port, p.timeout) == ("127.0.0.1", 8100, 3.0)
    assert HubPusher(timeout=600).timeout == 600.0  # the top of the range is allowed


@pytest.mark.parametrize("kwargs, text", [
    ({"host": "localhost"}, "the hub is reached at 127.0.0.1 or ::1 only"),
    ({"port": 0}, "port must be a whole number from 1 to 65535"),
    ({"timeout": "3"}, "timeout must be a number of seconds above 0 and up to 600"),
    ({"headers": {1: "v"}}, "header names must be plain tokens and values text"),
    ({"headers": {"Host": "x"}}, "header Host is set by the client"),
    ({"headers": {"X-A": "a\nb"}}, "header values must be one line of plain text"),
], ids=["host", "port", "timeout-text", "header-name", "header-forbidden", "header-value"])
def test_each_bad_argument_has_its_exact_text(kwargs: dict, text: str) -> None:
    with pytest.raises(ValueError) as e:
        HubPusher(**kwargs)
    assert type(e.value) is ValueError and str(e.value) == text


# ---- _first_line and build_payload


@pytest.mark.parametrize("text, want", [
    (None, ""), ("", ""), ("  \n \n", ""), ("+- \n second", "second"), ("+ added", "added"), ("- x -", "x -"), ("Xylophone", "Xylophone"),
], ids=["none", "empty", "blank", "only-marks", "plus", "minus", "x-start"])
def test_first_line_strips_diff_marks_only_at_the_start(text, want: str) -> None:
    assert _first_line(text) == want


def ev(**kw) -> dict:
    return {"id": 3, **kw}


def test_the_title_falls_back_to_the_excerpt_then_the_url_then_untitled() -> None:
    url = "https://blog.example.org/p/1"
    assert build_payload({"id": 1, "recipe": "r"}, ev(url=url), "tok")["title"] == url
    assert build_payload({"id": 1, "recipe": "r"}, ev(excerpt="\n+ changed line\n", url=url), "tok")["title"] == "changed line"
    assert build_payload({"id": 1, "recipe": "r"}, ev(), "tok")["title"] == "(untitled)"
    assert build_payload({"id": 1, "recipe": "r"}, ev(value="​‎"), "tok")["title"] == "(untitled)"  # only hidden characters


def test_the_token_is_cut_out_of_the_title_without_a_trace() -> None:
    assert build_payload({"id": 1}, ev(value="before tok123 after"), "tok123")["title"] == "before after"  # the gap left behind is one space after clean()


def test_the_body_is_recipe_then_the_excerpt_or_the_url_then_the_marker() -> None:
    url = "https://blog.example.org/p/1"
    assert build_payload({"id": 1, "recipe": "r"}, ev(url=url), "zq9")["body"] == f"r: {url} [ev:3]"
    assert build_payload({"id": 1, "recipe": "r"}, ev(excerpt="line", url=url), "zq9")["body"] == "r: line [ev:3]"
    assert build_payload({"id": 1, "recipe": "r"}, ev(), "zq9")["body"] == "r: [ev:3]"  # clean() trims the trailing space
    assert build_payload({"id": 1}, ev(excerpt="line"), "zq9")["body"] == ": line [ev:3]"


def test_a_long_body_fills_exactly_body_max() -> None:
    body = build_payload({"id": 1, "recipe": "r"}, ev(excerpt="w" * 2000), "zq9")["body"]
    assert len(body) == BODY_MAX and body.endswith("… [ev:3]")


def test_a_url_of_exactly_url_max_is_kept_and_one_more_is_dropped() -> None:
    base = "https://example.org/"
    exact = base + "a" * (URL_MAX - len(base))
    assert build_payload({"id": 1}, ev(url=exact), "zq9")["url"] == exact
    assert build_payload({"id": 1}, ev(url=exact + "a"), "zq9")["url"] == ""


# ---- push_pending on a temp store

NOW = datetime(2031, 1, 2, 3, 0, tzinfo=UTC)  # Jan 1, 22:00 in New York
WHEN = iso(datetime(2031, 1, 1, 20, 0, tzinfo=UTC))


@pytest.fixture
def store(tmp_path: Path):
    with pin_tz("America/New_York"):
        _, s, evid = seed(tmp_path)
        setattr(s, "ev", evid)  # noqa: B010
        yield s
        s.close()


class Rec:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list = []
        self.fail = fail

    def __call__(self, payload) -> None:
        self.calls.append(payload)
        if self.fail:
            raise PushError("down")


def test_an_alert_that_already_has_a_reply_is_marked_and_the_pass_goes_on(store) -> None:
    replied = store.add_alert("a", store.ev, time=WHEN)
    store.add_reaction(replied, "useful")
    other = store.add_alert("a", store.ev, time=WHEN)
    rec = Rec()
    res = push_pending(store, rec, KEY, NOW)
    assert store.get_alert(replied)["status"] == "pushed"
    assert res.sent == [other] and [c["alert_id"] for c in rec.calls] == [other]


def test_a_missing_evidence_row_keeps_that_alert_without_a_warning_and_the_pass_goes_on(store, monkeypatch, caplog) -> None:
    gone = store.add_alert("a", store.ev, time=WHEN)
    other_ev = store.add_evidence("a", "https://blog.example.org/p/2", "Other")
    other = store.add_alert("a", other_ev, time=WHEN)
    real = store.get_evidence
    monkeypatch.setattr(store, "get_evidence", lambda i: None if i == store.ev else real(i))
    rec = Rec()
    with caplog.at_level(logging.WARNING, logger="lantern.push"):
        res = push_pending(store, rec, KEY, NOW)
    assert res.kept == [gone] and res.sent == [other] and [c["alert_id"] for c in rec.calls] == [other]
    assert caplog.records == []


def test_a_broken_evidence_row_is_logged_by_alert_and_error_type_and_never_sent(store, monkeypatch, caplog) -> None:
    bad = store.add_alert("a", store.ev, time=WHEN)
    other_ev = store.add_evidence("a", "https://blog.example.org/p/2", "Other")
    other = store.add_alert("a", other_ev, time=WHEN)
    real = store.get_evidence

    def get_evidence(i):
        if i == store.ev:
            raise RuntimeError("secret detail")
        return real(i)

    monkeypatch.setattr(store, "get_evidence", get_evidence)
    rec = Rec()
    with caplog.at_level(logging.WARNING, logger="lantern.push"):
        res = push_pending(store, rec, KEY, NOW)
    assert res.kept == [bad] and res.sent == [other] and [c["alert_id"] for c in rec.calls] == [other]
    assert [r.getMessage() for r in caplog.records] == [f"alert {bad} cannot be turned into a push: RuntimeError"]


def test_a_failed_push_is_logged_by_alert_and_error_type(store, caplog) -> None:
    first = store.add_alert("a", store.ev, time=WHEN)
    second = store.add_alert("a", store.ev, time=WHEN)
    with caplog.at_level(logging.WARNING, logger="lantern.push"):
        res = push_pending(store, Rec(fail=True), KEY, NOW)
    assert res.kept == [first, second] and res.sent == []
    assert [r.getMessage() for r in caplog.records] == [f"push of alert {first} failed (PushError); kept for the next pass"]
