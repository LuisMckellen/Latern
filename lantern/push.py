"""Push an alert to the hub (which relays it to the phone, three buttons: useful, not, snooze).

The hub is a dumb relay: Lantern's HMAC token is the only check, so a token travels in the payload and comes back with the button press.
This module is a separate path from Möwe on purpose. Möwe refuses loopback because it fetches the open web; the pusher talks only to the local hub
and refuses everything else. A loopback switch must never be added to Möwe.

The client is a small hand-written HTTP/1.1 POST over one socket, because the standard clients only bound each single read: a server that sends one
byte a second would hold them for ever. Here one deadline covers connect, send and the wait for the status line. No proxy is ever consulted,
no redirect is followed, no answer body is read."""
import contextlib
import fcntl
import json
import logging
import math
import os
import re
import socket
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from .brief import clean
from .scheduler import day_bounds
from .store import Store
from .tokens import make_token

log = logging.getLogger("lantern.push")

TITLE_MAX, BODY_MAX = 100, 500
ACTIONS = ("useful", "not", "snooze")
HOSTS = ("127.0.0.1", "::1")  # literal addresses only: no name lookup can ever send a push somewhere else
PATH = "/api/push/agent"
URL_MAX = 2000
MAX_HEAD = 16 * 1024
MAX_TIMEOUT = 600.0
_HIDDEN = frozenset({"Cf", "Co", "Cs", "Cn", "Zl", "Zp"})  # control characters are left to `clean`, which turns them into spaces
_URL = re.compile(r"https?://[^\s<>\"'`\\\x00-\x1f\x7f-\x9f]+")
_FORBIDDEN_HEADERS = frozenset({"host", "content-length", "content-type", "connection", "transfer-encoding"})


class PushError(Exception):
    pass


Pusher = Callable[[dict], None]


def _first_line(text: object) -> str:
    for line in str(text or "").splitlines():
        line = line.strip().lstrip("+-").strip()
        if line:
            return line
    return ""


def build_payload(alert: dict, evidence: dict, token: str) -> dict:
    """What the hub gets. Title and body come from outside text, so they are one line, capped, and cannot carry a forged `[ev:N]` or the token."""
    def safe(text: object, limit: int) -> str:
        t = "".join(c for c in str(text or "") if unicodedata.category(c) not in _HIDDEN)  # no invisible or direction-changing characters
        if token:
            t = t.replace(token, "")
        return clean(t, limit)

    title = safe(evidence.get("value") or _first_line(evidence.get("excerpt")) or evidence.get("url") or "(untitled)", TITLE_MAX) or "(untitled)"
    marker = f"[ev:{int(evidence['id'])}]"
    room = BODY_MAX - len(marker) - 1
    detail = safe(f"{alert.get('recipe', '')}: {_first_line(evidence.get('excerpt')) or evidence.get('url') or ''}", room)
    url = str(evidence.get("url") or "")
    return {
        "agent": "lantern",
        "alert_id": alert["id"],
        "title": title,
        "body": f"{detail} {marker}",
        "url": url if len(url) <= URL_MAX and _URL.fullmatch(url) else "",
        "actions": list(ACTIONS),
        "token": token,
    }


class HubPusher:
    """POST the payload to the local hub. 2xx is delivered; anything else raises PushError (and never shows the token or the payload)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8100, *, timeout: float = 3.0, headers: Mapping[str, str] | None = None) -> None:
        if not isinstance(host, str) or host not in HOSTS:
            raise ValueError("the hub is reached at 127.0.0.1 or ::1 only")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError("port must be a whole number from 1 to 65535")
        if isinstance(timeout, bool) or not isinstance(timeout, int | float) or not math.isfinite(timeout) or not 0 < timeout <= MAX_TIMEOUT:
            raise ValueError(f"timeout must be a number of seconds above 0 and up to {int(MAX_TIMEOUT)}")
        self.host, self.port, self.timeout = host, port, float(timeout)
        self._extra = self._check_headers(headers or {})

    @staticmethod
    def _check_headers(headers: Mapping[str, str]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for name, value in dict(headers).items():
            if not isinstance(name, str) or not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+", name):
                raise ValueError("header names must be plain tokens and values text")
            if name.lower() in _FORBIDDEN_HEADERS:
                raise ValueError(f"header {name} is set by the client")
            if not value.isascii() or re.search(r"[\x00-\x1f\x7f]", value):
                raise ValueError("header values must be one line of plain text")
            out.append((name, value))
        return out

    def __call__(self, payload: dict) -> None:
        try:
            body = json.dumps(payload, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError):
            raise PushError("hub push failed: payload cannot be sent") from None
        authority = f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"
        head = [f"POST {PATH} HTTP/1.1", f"Host: {authority}", "Content-Type: application/json", f"Content-Length: {len(body)}", "Connection: close",
                "Accept: */*", "User-Agent: lantern"]
        head += [f"{n}: {v}" for n, v in self._extra]
        request = ("\r\n".join(head) + "\r\n\r\n").encode("ascii") + body
        deadline = time.monotonic() + self.timeout

        def left() -> float:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            return remaining

        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as e:
            raise PushError(f"hub push failed: {type(e).__name__}") from None
        try:
            with sock:
                sock.settimeout(left())
                sock.sendall(request)
                buf = b""
                while b"\r\n" not in buf:
                    if len(buf) > MAX_HEAD:
                        raise PushError("hub push failed: no status line")
                    sock.settimeout(left())
                    chunk = sock.recv(1024)
                    if not chunk:
                        raise PushError("hub push failed: connection closed")
                    buf += chunk
        except PushError:
            raise
        except OSError as e:  # TimeoutError is an OSError too
            raise PushError(f"hub push failed: {type(e).__name__}") from None
        m = re.fullmatch(rb"HTTP/1\.[01] (\d{3})(?: .*)?", buf.split(b"\r\n", 1)[0])
        if not m:
            raise PushError("hub push failed: not an HTTP answer")
        status = int(m.group(1))
        if not 200 <= status < 300:
            raise PushError(f"hub push failed: status {status}")


@dataclass
class PushResult:
    sent: list[int] = field(default_factory=list)
    kept: list[int] = field(default_factory=list)
    muted: list[int] = field(default_factory=list)


@contextlib.contextmanager
def _one_pass_at_a_time(store: Store):
    """Yield True when this process holds the push lock (a file beside the database), False when another pass holds it or the lock cannot be taken.
    The lock is the kernel's, so it goes away with a crashed process. Two passes at once (`run` while `watch` is up) would both see an alert as `new`."""
    path = store.path.with_name(store.path.name + ".push.lock")
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
    except OSError as e:
        log.warning("push lock %s cannot be opened (%s); no push in this pass", path.name, type(e).__name__)
        yield False
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)  # closing the descriptor drops the lock


def push_pending(store: Store, pusher: Pusher, key: bytes, now: datetime) -> PushResult:
    """Push the `new` alerts of today (the local day of `now`), oldest first. An alert of an earlier day is never pushed late: it stays `new`, in the brief,
    so no day sends more than its cap. A snoozed recipe's alert is muted instead. The first failure ends the pass and keeps the rest for the next one,
    which sends the same nonce and token again."""
    res = PushResult()
    with _one_pass_at_a_time(store) as mine:
        if mine:
            _push_locked(store, pusher, key, now, res)
    return res


def _push_locked(store: Store, pusher: Pusher, key: bytes, now: datetime, res: PushResult) -> None:
    start, end = day_bounds(now)
    pending = store.pending_pushes(start, end)
    muted = store.muted_recipes(now) if pending else set()
    for i, alert in enumerate(pending):
        if alert["recipe"] in muted:
            if store.mark_muted(alert["id"]):
                res.muted.append(alert["id"])
            continue
        nonce = store.ensure_nonce(alert["id"])
        if nonce is None:  # it already has a reply: it was delivered earlier, only the mark was lost
            store.mark_pushed(alert["id"])
            continue
        try:
            evidence = store.get_evidence(alert["evidence_id"])
            payload = build_payload(alert, dict(evidence), make_token(key, alert["id"], nonce)) if evidence else None
        except Exception as e:  # noqa: BLE001 - one bad row must not block the others
            log.warning("alert %s cannot be turned into a push: %s", alert["id"], type(e).__name__)
            payload = None
        if payload is None:
            res.kept.append(alert["id"])
            continue
        try:
            pusher(payload)
        except Exception as e:  # noqa: BLE001 - the hub is down or odd: keep this one and the rest for the next pass
            log.warning("push of alert %s failed (%s); kept for the next pass", alert["id"], type(e).__name__)
            res.kept.extend(a["id"] for a in pending[i:])
            break
        store.mark_pushed(alert["id"])
        res.sent.append(alert["id"])
