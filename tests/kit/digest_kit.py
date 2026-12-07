"""Helpers for the digest tests: an arXiv feed built from papers, a week of daily passes of the shipped recipes on the stub transport, a fake Eule."""
from __future__ import annotations

import socket
import threading
from collections.abc import Callable
from pathlib import Path

from kit.mowe_stubs import World, ok
from kit.sched_kit import do_tick

from lantern.eule import EuleError
from lantern.fetchers.source import source_url
from lantern.mowe.urlcheck import parse_url
from lantern.recipes import Recipe, load_recipes

ROOT = Path(__file__).resolve().parents[2]
DAY = 86400
ATOM = "application/atom+xml"


def shipped() -> dict[str, Recipe]:
    recipes, errors = load_recipes(ROOT / "recipes", strict=True)
    assert errors == {}
    return {r.name: r for r in recipes}


# A paper is (arXiv id, title, abstract). Each of the three groups has one, plus one long enough to be cut where the store cuts it.
ML = ("2701.00001", "Weak Supervision for Ranking with Label Models",
      "Ranking needs many labels. We propose a label model that fits weak supervision sources without gold labels. It is fast.")
SEC = ("2701.00002", "Prompt Injection Defences for Browsing Agents",
       "Agents read web pages. We show that prompt injection works against most tested agents. A filter helps.")
MATHS = ("2701.00003", "Causal Inference with Minimax Estimators",
         "Effects from observational data are hard to estimate. We prove a minimax bound for a new estimator under weak assumptions.")
LONG = ("2701.00004", "Small Cascades for On-Device Inference",
        "On-device inference is limited by memory and by battery, so a cheap first stage answers the easy requests and only the hard ones go to the big model "
        "which sits in the cloud and costs money for every call that it receives from the phone so the cascade matters a great deal in practice here and in every other setting where a phone has to decide quickly and cheaply")
OLD = ("2612.00099", "Faster Matrix Factorisation", "A note on speed.")  # off topic: the baseline


def atom(*papers: tuple[str, str, str]) -> str:
    entries = "".join(
        f'<entry><id>http://arxiv.org/abs/{i}v1</id><updated>2031-01-02T00:00:00Z</updated><published>2031-01-02T00:00:00Z</published>'
        f'<title>{t}</title><summary>{s}</summary><link href="http://arxiv.org/abs/{i}v1" rel="alternate" type="text/html"/></entry>' for i, t, s in papers)
    return ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>arXiv Query</title><id>http://arxiv.org/api/query</id>'
            f'<updated>2031-01-02T00:00:00Z</updated>{entries}</feed>')


def serve(w: World, rec: Recipe, text: str, ctype: str = ATOM) -> None:
    t = parse_url(source_url(rec.source))
    w.transport.on(t.host, t.target, ok(text, ctype))


def run_week(w: World, tmp_path: Path, days: list[tuple[tuple[str, str, str], ...]]) -> list[Recipe]:
    """The shipped paper-radar recipe once a day: the first day's feed is the baseline, every later day's feed has what that day adds (plus the old paper)."""
    radar = shipped()["paper-radar"]
    recipes = [radar]
    seen: list[tuple[str, str, str]] = []
    for i, papers in enumerate(days):
        seen = [*papers, *seen]
        serve(w, radar, atom(*seen))
        do_tick(w, recipes, tmp_path)
        if i < len(days) - 1:
            w.clock.advance(DAY)
    return recipes


# ---------------------------------------------------------------- a fake Eule
def lookup_of(rows: list[tuple[str, str]] | None = None, *, fail: str | None = None, calls: list | None = None) -> Callable[[str, float], list[tuple[str, str]]]:
    def lookup(query: str, left: float) -> list[tuple[str, str]]:
        if calls is not None:
            calls.append((query, left))
        if fail is not None:
            raise EuleError(fail)
        return list(rows or [])
    return lookup


class FakeServer:
    """A loopback server on a port of its own that hands each connection to `handler(conn, stop)`; `stop` is set when the test ends."""

    def __init__(self, handler: Callable[[socket.socket, threading.Event], None]) -> None:
        self.handler = handler
        self.stop = threading.Event()
        self.requests: list[bytes] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        with conn:
            try:
                self.handler(conn, self.stop)
            except OSError:
                pass

    def read_request(self, conn: socket.socket) -> bytes:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        self.requests.append(data)
        return data

    def close(self) -> None:
        self.stop.set()
        self.sock.close()
