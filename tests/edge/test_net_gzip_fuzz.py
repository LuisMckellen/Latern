"""Edge set for the critical fetch layer (lantern/mowe/net.py): the gzip reader under any member split, any chunking and any cut.
It reads from a stand-in response (no socket), so each example costs microseconds; HUB_FUZZ_PROFILE=edge runs the long profile."""
import gzip
import os

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from lantern.mowe.net import _read_gzip
from lantern.mowe.transport import TransportError, TransportRequest

EXAMPLES = 400 if os.environ.get("HUB_FUZZ_PROFILE") == "edge" else 40
FUZZ = settings(max_examples=EXAMPLES, deadline=None)


class Wire:
    """What `_read_gzip` needs of an httpx response: the raw chunks."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    def iter_raw(self):
        yield from self.chunks


def request(max_bytes: int = 10_000) -> TransportRequest:
    return TransportRequest("http", "www.example.org", "127.0.0.1", 80, "/", {}, 5.0, max_bytes)


def chunked(raw: bytes, cuts: list[int]) -> list[bytes]:
    points = sorted({c % (len(raw) + 1) for c in cuts} | {0, len(raw)})
    return [raw[a:b] for a, b in zip(points, points[1:], strict=False) if b > a]


def read(chunks: list[bytes], max_bytes: int = 10_000) -> bytes:
    import time
    return bytes(_read_gzip(Wire(chunks), request(max_bytes), time.monotonic()))  # type: ignore[arg-type]


parts = st.lists(st.binary(max_size=300), min_size=1, max_size=4)
cuts = st.lists(st.integers(min_value=0, max_value=10_000), max_size=12)


@FUZZ
@given(parts=parts, cuts=cuts)
def test_members_are_joined_whatever_the_chunking(parts: list[bytes], cuts: list[int]) -> None:
    raw = b"".join(gzip.compress(p) for p in parts)
    assert read(chunked(raw, cuts)) == b"".join(parts)


@FUZZ
@given(parts=parts, cuts=cuts, cap=st.integers(min_value=1, max_value=400))
def test_the_output_never_passes_the_cap(parts: list[bytes], cuts: list[int], cap: int) -> None:
    raw = b"".join(gzip.compress(p) for p in parts)
    out = read(chunked(raw, cuts), cap)
    whole = b"".join(parts)
    assert len(out) <= cap + 1 and out == whole[: len(out)]


@FUZZ
@given(payload=st.binary(min_size=1, max_size=300), cut=st.integers(min_value=1, max_value=10_000), cuts=cuts)
def test_a_body_cut_inside_a_member_is_refused(payload: bytes, cut: int, cuts: list[int]) -> None:
    raw = gzip.compress(payload)
    short = raw[: 1 + cut % (len(raw) - 1)]
    with pytest.raises(TransportError):
        read(chunked(short, cuts))


@FUZZ
@given(junk=st.binary(max_size=200).filter(lambda b: b[:2] != b"\x1f\x8b" and b != b"\x1f"), payload=st.binary(max_size=200), cuts=cuts)
def test_junk_after_the_last_member_is_ignored(junk: bytes, payload: bytes, cuts: list[int]) -> None:
    assert read(chunked(gzip.compress(payload) + junk, cuts)) == payload


def test_an_empty_wire_is_an_empty_body() -> None:
    assert read([]) == b""
