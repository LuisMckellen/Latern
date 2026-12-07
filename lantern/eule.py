"""Eule, read only: the notes that relate to a paper, for the digest's "your work" line.

One `GET http://127.0.0.1:<port>/api/memory/context?q=<title>&limit=3`. The host and the path are fixed here (no recipe, no config key can aim this at another
machine); only the port comes from the config. Nothing is ever written to Eule. Of the answer only `rows[].title` and `rows[].cite` are read: `facts` (what you
asked Eule to remember) and the pasted `text` are never looked at, so they cannot reach a digest file.

The whole call is bounded by one wall clock: the socket's timeout is reset to the time left before every step, so a server that answers one byte at a time
cannot stretch it."""
import json
import socket
import time
from collections.abc import Callable
from urllib.parse import quote

HOST = "127.0.0.1"
DEFAULT_PORT = 8600
PATH = "/api/memory/context"
LIMIT = 3
MAX_ANSWER = 256 * 1024
MAX_ROWS = 10


class EuleError(Exception):
    """Eule could not be asked or answered badly; the message is the short reason the digest prints."""


Lookup = Callable[[str, float], list[tuple[str, str]]]  # (query, seconds left) -> [(title, cite)]


def rows_of(body: bytes) -> list[tuple[str, str]]:
    """(title, cite) of each note row in an answer. Anything else in the answer is ignored on purpose."""
    try:
        doc = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        raise EuleError("the answer is not JSON") from None
    if not isinstance(doc, dict):
        raise EuleError("the answer has an unexpected shape")
    rows = doc.get("rows", [])
    if not isinstance(rows, list):
        raise EuleError("the answer has an unexpected shape")
    out: list[tuple[str, str]] = []
    for r in rows[:MAX_ROWS]:
        if isinstance(r, dict) and isinstance(r.get("title"), str):
            cite = r.get("cite")
            out.append((r["title"], cite if isinstance(cite, str) else ""))
    return out


def _ask(port: int, query: str, seconds: float) -> list[tuple[str, str]]:
    deadline = time.monotonic() + seconds

    def left() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EuleError("did not answer in time")
        return remaining

    request = (f"GET {PATH}?q={quote(query, safe='')}&limit={LIMIT} HTTP/1.0\r\nHost: {HOST}:{port}\r\nAccept: application/json\r\n"
               f"Connection: close\r\n\r\n").encode("ascii")
    try:
        sock = socket.create_connection((HOST, port), timeout=left())
    except EuleError:
        raise
    except OSError:
        raise EuleError("not running") from None
    chunks: list[bytes] = []
    size = 0
    try:
        with sock:
            sock.settimeout(left())
            sock.sendall(request)
            while True:
                sock.settimeout(left())
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
                size += len(data)
                if size > MAX_ANSWER:
                    raise EuleError("the answer is too big")
    except TimeoutError:
        raise EuleError("did not answer in time") from None
    except OSError:
        raise EuleError("the connection broke") from None
    raw = b"".join(chunks)
    head, sep, body = raw.partition(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].split(b" ")
    if not sep or len(status) < 2 or not status[0].startswith(b"HTTP/"):
        raise EuleError("the answer is not HTTP")
    if status[1] != b"200":
        raise EuleError(f"answered {status[1][:3].decode('ascii', 'replace')}")
    return rows_of(body)


def eule_client(port: int = DEFAULT_PORT) -> Lookup:
    def lookup(query: str, seconds: float) -> list[tuple[str, str]]:
        return _ask(port, query, seconds)
    return lookup
