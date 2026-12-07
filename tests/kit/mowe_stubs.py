"""Stub world for Möwe tests: fake clock, scripted resolver, recording transport.

No sockets, no DNS, no sleep. Everything the transport and resolver "say" is scripted
here; the tests treat it as hostile input (edge row S3).
"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from lantern.mowe import MoweError, Mowe, TransportRequest, TransportResponse
from lantern.store import Store

# Addresses a correct gateway must accept. Deliberately NOT TEST-NET / documentation ranges.
PUB4 = "93.184.216.34"
PUB4_B = "1.1.1.1"
PUB4_C = "8.8.8.8"
PUB6 = "2606:4700:4700::1111"
PUBLIC_IPS = frozenset({PUB4, PUB4_B, PUB4_C, PUB6, "100.63.255.255", "100.128.0.1",
                        "172.15.255.255", "172.32.0.1", "11.0.0.1", "169.253.255.255"})

# A fake secret value (lower-case so it can also sit inside a host label).
SECRET = "sk-test-9f8e7d6c5b4a3210"
ALLOW = ("www.example.org",)
URL = "http://www.example.org/page"

BASE_WALL = datetime(2031, 1, 2, 3, 4, 5, tzinfo=UTC)

Answer = object  # list[str] | BaseException | anything hostile
Route = TransportResponse | BaseException | Callable[[TransportRequest], TransportResponse]


def pct_all(s: str) -> str:
    """Percent-encode every character (upper-case hex)."""
    return "".join(f"%{b:02X}" for b in s.encode())


def pct_all_lower(s: str) -> str:
    return "".join(f"%{b:02x}" for b in s.encode())


# ---------------------------------------------------------------- responses
def ok(text: str = "hello page", ctype: str = "text/plain; charset=utf-8",
       headers: Mapping[str, str] | None = None) -> TransportResponse:
    h = {"content-type": ctype}
    h.update(headers or {})
    return TransportResponse(status=200, headers=h, body=text.encode())


def raw(status: int, body: bytes = b"", headers: Mapping[str, str] | None = None) -> TransportResponse:
    return TransportResponse(status=status, headers=dict(headers or {}), body=body)


def redirect(location: str, status: int = 302) -> TransportResponse:
    return TransportResponse(status=status, headers={"location": location, "content-type": "text/html"}, body=b"")


def robots(text: str) -> TransportResponse:
    return TransportResponse(status=200, headers={"content-type": "text/plain"}, body=text.encode())


# ---------------------------------------------------------------- clock
@dataclass
class FakeClock:
    t: float = 1000.0
    sleeps: list[float] = field(default_factory=list[float])

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if seconds > 0:
            self.t += seconds

    def now(self) -> datetime:
        return BASE_WALL + timedelta(seconds=self.t - 1000.0)

    def advance(self, seconds: float) -> None:
        self.t += seconds


# ---------------------------------------------------------------- resolver
class StubResolver:
    """host -> scripted answers. Successive calls walk the list; the last answer repeats."""

    def __init__(self, default: Sequence[str] = (PUB4,)) -> None:
        self.default: list[str] = list(default)
        self.script: dict[str, list[Answer]] = {}
        self.calls: list[str] = []
        self.answers_given: list[tuple[str, Answer]] = []

    def set(self, host: str, *answers: Answer) -> None:
        self.script[host] = list(answers)

    def __call__(self, host: str) -> list[str]:
        self.calls.append(host)
        seq = self.script.get(host)
        if seq is None:
            ans: Answer = list(self.default)
        else:
            ans = seq.pop(0) if len(seq) > 1 else seq[0]
        self.answers_given.append((host, ans))
        if isinstance(ans, BaseException):
            raise ans
        return cast(list[str], ans)

    def calls_for(self, host: str) -> int:
        return sum(1 for h in self.calls if h == host)


# ---------------------------------------------------------------- transport
@dataclass
class Seen:
    req: TransportRequest
    at: float


class StubTransport:
    """(host, target) -> scripted responses. Unknown robots.txt -> 404 (allow); unknown page -> 200 text/plain."""

    def __init__(self, clock: FakeClock, cost: float = 0.0) -> None:
        self.clock = clock
        self.cost = cost
        self.routes: dict[tuple[str, str], list[Route]] = {}
        self.seen: list[Seen] = []

    def on(self, host: str, target: str, *responses: Route) -> None:
        self.routes[(host, target)] = list(responses)

    def __call__(self, req: TransportRequest) -> TransportResponse:
        self.seen.append(Seen(req, self.clock.t))
        self.clock.advance(self.cost)
        seq = self.routes.get((req.host, req.target))
        if seq is None:
            if req.target == "/robots.txt":
                return raw(404, b"not found", {"content-type": "text/html"})
            return ok(f"page {req.host}{req.target}")
        r = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(r, BaseException):
            raise r
        if isinstance(r, TransportResponse):
            return r
        return r(req)

    @property
    def requests(self) -> list[TransportRequest]:
        return [s.req for s in self.seen]

    @property
    def pages(self) -> list[TransportRequest]:
        return [s.req for s in self.seen if s.req.target != "/robots.txt"]

    @property
    def robots(self) -> list[TransportRequest]:
        return [s.req for s in self.seen if s.req.target == "/robots.txt"]

    def ips(self) -> set[str]:
        return {s.req.ip for s in self.seen}


# ---------------------------------------------------------------- world
@dataclass
class World:
    store: Store
    clock: FakeClock
    resolver: StubResolver
    transport: StubTransport
    mowe: Mowe
    kwargs: dict[str, Any]

    def ids(self) -> list[int]:
        return list(self.store.all_evidence_ids())

    def row(self, evidence_id: int | None) -> dict[str, Any]:
        assert evidence_id is not None, "the error carries no evidence id"
        r = self.store.get_evidence(evidence_id)
        assert r is not None, f"evidence {evidence_id} missing"
        return dict(r)


_DEFAULT = object()


def make_world(tmp_path: Path, *, db: str = "lantern.db", cost: float = 0.0,
               secrets: object = _DEFAULT, **kwargs: Any) -> World:
    """Build a Mowe on stubs. `secrets` defaults to [SECRET]; pass secrets=None to use the env default."""
    clock = FakeClock()
    resolver = StubResolver()
    transport = StubTransport(clock, cost=cost)
    store = Store(tmp_path / db)
    kw: dict[str, Any] = {"transport": transport, "resolver": resolver, "clock": clock,
                          "sleep": clock.sleep, "now": clock.now}
    if secrets is _DEFAULT:
        kw["secrets"] = [SECRET]
    elif secrets is not None:
        kw["secrets"] = secrets
    kw.update(kwargs)
    mowe = Mowe(store, **kw)
    return World(store, clock, resolver, transport, mowe, kw)


# ---------------------------------------------------------------- invariants
def assert_wire_safe(w: World, min_interval: float | None = 2.0) -> None:
    """Things that must hold for EVERY request the transport ever saw (S3, rebinding, no cookies)."""
    for s in w.transport.seen:
        r = s.req
        assert r.ip in PUBLIC_IPS, f"non-public ip reached the transport: {r.ip!r}"
        assert r.scheme in ("http", "https"), r
        assert r.port in (80, 443), r
        assert r.target.startswith("/"), r
        assert not any(c in r.target for c in "\r\n\t\x00 #\\"), r
        assert r.host == r.host.lower() and r.host.isascii() and not r.host.endswith("."), r
        assert r.host.replace(".", "").replace("-", "").isalnum(), r
        assert not r.host.replace(".", "").isdigit(), r
        names = {k.lower() for k in r.headers}
        assert not names & {"cookie", "authorization", "proxy-authorization"}, r.headers
        for k, v in r.headers.items():
            assert "\r" not in k + v and "\n" not in k + v, r.headers
        assert 0 < r.timeout, r
        assert SECRET not in repr(r) and pct_all(SECRET) not in repr(r), r
        # the ip must be one the resolver actually gave for this host (pinning, not re-resolution)
        given = [a for h, a in w.resolver.answers_given if h == r.host and isinstance(a, list)]
        assert any(r.ip in cast(list[object], a) for a in given), f"ip {r.ip} never resolved for {r.host}"
    assert all(x >= 0 for x in w.clock.sleeps), f"negative sleep: {w.clock.sleeps}"
    assert all(x <= 30.0 for x in w.clock.sleeps), f"sleep over 30 s: {w.clock.sleeps}"
    if min_interval:
        last: dict[str, float] = {}
        for s in w.transport.seen:
            prev = last.get(s.req.host)
            if prev is not None:
                assert s.at - prev >= min_interval - 1e-9, f"rate limit broken for {s.req.host}: {prev} -> {s.at}"
            last[s.req.host] = s.at


def expect_refusal(w: World, url: object, allow: object, codes: Iterable[str] | str, *,
                   recipe: str = "rcp", exc_type: type[MoweError] = MoweError,
                   check_url: bool = True) -> MoweError:
    """The call raises exc_type with a code in `codes`, leaves exactly ONE new row with value None."""
    want = {codes} if isinstance(codes, str) else set(codes)
    before = w.ids()
    with pytest.raises(exc_type) as ei:
        w.mowe.fetch(recipe, cast(str, url), cast(Sequence[str], allow))
    e = ei.value
    assert isinstance(e, MoweError)
    assert e.code in want, f"code {e.code!r} not in {want} (detail {e.detail!r})"
    assert isinstance(e.detail, str)
    after = w.ids()
    new = sorted(set(after) - set(before))
    assert e.evidence_id is not None
    assert new == [e.evidence_id], f"expected exactly one new row {e.evidence_id}, got {new}"
    row = w.row(e.evidence_id)
    assert row["value"] is None
    assert row["excerpt"] == f"{e.code}: {e.detail}"
    assert row["recipe"] == recipe
    if check_url:
        assert row["url"] == url
    assert w.mowe.body(recipe, e.evidence_id) is None
    assert w.mowe.body(None, e.evidence_id) is None
    return e


def expect_ok(w: World, url: str, allow: Sequence[str] = ALLOW, *, recipe: str = "rcp") -> int:
    before = w.ids()
    eid = w.mowe.fetch(recipe, url, allow)
    assert type(eid) is int
    new = sorted(set(w.ids()) - set(before))
    assert new == [eid], f"expected exactly one new row, got {new}"
    row = w.row(eid)
    assert row["value"] == "fetched"
    assert row["url"] == url
    assert row["recipe"] == recipe
    assert row["screened"] == "unscreened"
    return eid


def no_network(w: World) -> None:
    assert w.resolver.calls == [], w.resolver.calls
    assert w.transport.seen == [], w.transport.requests


# ---------------------------------------------------------------- C3 worker (spawned child)
def c3_worker(db_path: str, label: str, n: int, barrier: Any, out: Any) -> None:
    """Runs in a spawned process: N fetches of distinct URLs on a shared db file."""
    try:
        barrier.wait()
        clock = FakeClock()
        resolver = StubResolver()
        transport = StubTransport(clock)
        store = Store(Path(db_path))
        m = Mowe(store, transport=transport, resolver=resolver, clock=clock, sleep=clock.sleep,
                 now=clock.now, secrets=[SECRET], min_interval=0.0)
        ids = [m.fetch("c3", f"http://{label}.example.org/item/{i}", ["*.example.org"]) for i in range(n)]
        out.put(json.dumps({"label": label, "ids": ids, "error": None}))
    except BaseException as exc:  # report everything to the parent
        out.put(json.dumps({"label": label, "ids": [], "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)
