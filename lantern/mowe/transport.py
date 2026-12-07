"""The transport and resolver seams (types only here; the real ones come with the implementation)."""
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class TransportRequest:
    scheme: str
    host: str
    ip: str
    port: int
    target: str
    headers: dict[str, str]
    timeout: float
    max_bytes: int = 2_000_000  # the transport returns at most max_bytes + 1 bytes of body


@dataclass(frozen=True)
class TransportResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class TransportError(Exception):
    """Connection failure, timeout or an oversize body."""


Resolver = Callable[[str], list[str]]
Transport = Callable[[TransportRequest], TransportResponse]
