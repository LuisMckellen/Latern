"""HTTP view of Lantern on 127.0.0.1: alerts, one evidence row, a status line (all GET, read-only), and one write route, `POST /reactions`, where the
phone's button press arrives through the hub. No host option, no page bodies, no nonces.

A Store is opened per request and closed after it, in the same worker thread, so no connection is shared. Errors are short JSON with no traceback or path.
`POST /reactions` is the only door that changes anything, so it is strict: no Origin, JSON only, 1 KB at most, an exact shape, and one identical 401
for every refusal (an outsider cannot tell a wrong token from an unknown alert, a replay or an old one). The token, nonce and key are never logged."""
import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool

from .brief import clean
from .reactions import REACTION_ACTIONS, Rejected, react
from .store import STATUSES, Store, StoreError

log = logging.getLogger("lantern.api")

HOST = "127.0.0.1"  # fixed on purpose: there is no way to ask for another address
DEFAULT_PORT = 8500
ALLOWED_HOSTS = ("127.0.0.1", "localhost")  # a Host header for any other name is refused (DNS rebinding)
DEFAULT_LIMIT, MAX_LIMIT = 50, 500
MAX_ID = 2**63 - 1
_SINCE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
MAX_BODY = 1024
MAX_REASON = 200  # a stored refusal reason is cut to this on `/status`
_TOKEN = re.compile(r"[0-9a-f]{64}")
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class _SafetyHeaders:
    """Every answer carries the safety headers, also the ones the router and the host check make themselves (404, 405, bad Host)."""
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message) -> None:
            if message["type"] == "http.response.start":
                have = {name.lower() for name, _ in message.get("headers", [])}
                extra = [(k.lower().encode(), v.encode()) for k, v in HEADERS.items() if k.lower().encode() not in have]
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, with_headers)


def _json(body: object, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=HEADERS)


def _bad(message: str, status: int = 400) -> JSONResponse:
    return _json({"error": message}, status)


def _evidence_view(row: dict) -> dict:
    return {k: row[k] for k in ("id", "recipe", "time", "url", "value", "excerpt", "hash")}


class _Malformed(Exception):
    def __init__(self, alert_id: int | None = None) -> None:
        super().__init__("malformed")
        self.alert_id = alert_id


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict:
    out: dict = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def _refuse_constant(name: str) -> None:
    raise ValueError(name)


def _valid_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_ID


def _parse_reaction(body: bytes) -> tuple[int, str, str]:
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_refuse_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):  # JSONDecodeError is a ValueError
        raise _Malformed() from None
    if not isinstance(data, dict):
        raise _Malformed()
    alert_id = data.get("alert_id")
    known = alert_id if _valid_id(alert_id) else None
    if set(data) != {"alert_id", "action", "token"} or known is None or not isinstance(alert_id, int):
        raise _Malformed(known)
    action, token = data["action"], data["token"]
    if not isinstance(action, str) or action not in REACTION_ACTIONS or not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise _Malformed(known)
    return alert_id, action, token


def _dropped(reason: str, alert_id: int | None) -> None:
    log.warning("reaction dropped: %s%s", reason, f" alert={alert_id}" if alert_id is not None else "")


async def _read_capped(request: Request) -> bytes | None:
    """The body, or None when it is over MAX_BODY (by its header, or counted while it streams in: reading stops at the first byte over)."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isascii() or not declared.isdigit() or int(declared) > MAX_BODY):
        return None
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def create_app(db_path: Path, *, allowed_hosts: tuple[str, ...] = ALLOWED_HOSTS, key: bytes | None = None,
               now: Callable[[], datetime] | None = None) -> Starlette:
    clock = now or (lambda: datetime.now(UTC))

    def opened(handler: Callable[[Request, Store], Response]) -> Callable[[Request], Response]:
        def run(request: Request) -> Response:
            try:
                store = Store(db_path)
            except StoreError:
                return _bad("the store is not available", 503)
            try:
                return handler(request, store)
            except StoreError:
                return _bad("the store is not available", 503)
            finally:
                store.close()
        return run

    @opened
    def alerts(request: Request, store: Store) -> Response:
        q = request.query_params
        raw = q.get("limit", str(DEFAULT_LIMIT))
        if not raw.isascii() or not raw.isdigit() or len(raw) > 6 or not 1 <= int(raw) <= MAX_LIMIT:
            return _bad(f"limit must be a whole number from 1 to {MAX_LIMIT}")
        status = q.get("status")
        if status is not None and status not in STATUSES:
            return _bad("status must be one of " + ", ".join(STATUSES))
        since = q.get("since")
        if since is not None and not _SINCE.match(since):
            return _bad("since must look like 2031-01-02T03:04:05.000000Z")
        return _json({"alerts": store.list_alerts(since=since, status=status, limit=int(raw))})

    @opened
    def evidence(request: Request, store: Store) -> Response:
        evidence_id = int(request.path_params["evidence_id"])
        row = store.get_evidence(evidence_id) if 0 < evidence_id <= MAX_ID else None
        if row is None:
            return _bad("no such evidence", 404)
        return _json(_evidence_view(dict(row)))

    @opened
    def status(request: Request, store: Store) -> Response:
        failing = [{"recipe": r["recipe"], "evidence_id": r["id"], "time": r["time"], "reason": clean(r["excerpt"], MAX_REASON)} for r in store.failing_now()]
        return _json({"recipes": store.recipe_names(), "evidence": store.table_count("evidence"), "alerts": store.table_count("alerts"),
                      "last_runs": store.last_run_times(), "failing": failing})

    def take_reaction(secret: bytes, alert_id: int, action: str, token: str) -> int:
        store = Store(db_path)  # opened and closed in the worker thread that uses it
        try:
            return react(store, secret, alert_id, action, token, clock())
        finally:
            store.close()

    async def reactions(request: Request) -> Response:
        if "origin" in request.headers:  # a web page must not be able to post here
            return _bad("forbidden", 403)
        if key is None:
            return _bad("reactions are not available", 503)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return _bad("content type must be application/json", 415)
        body = await _read_capped(request)
        if body is None:
            return _bad("body too large", 413)
        try:
            alert_id, action, token = _parse_reaction(body)
        except _Malformed as e:
            _dropped("malformed", e.alert_id)
            return _bad("bad request")
        try:
            await run_in_threadpool(take_reaction, key, alert_id, action, token)
        except Rejected as e:
            _dropped(e.reason, alert_id)
            return _bad("rejected", 401)
        except StoreError:
            return _bad("the store is not available", 503)
        return _json({"ok": True, "alert_id": alert_id, "action": action})

    def failed(request: Request, exc: Exception) -> Response:
        log.exception("api error")
        return _bad("internal error", 500)

    return Starlette(
        routes=[Route("/alerts", alerts, methods=["GET"]), Route("/evidence/{evidence_id:int}", evidence, methods=["GET"]), Route("/status", status, methods=["GET"]),
                Route("/reactions", reactions, methods=["POST"])],
        middleware=[Middleware(_SafetyHeaders), Middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts), www_redirect=False)],
        exception_handlers={Exception: failed},
    )


def make_server(app: Starlette, port: int = DEFAULT_PORT) -> uvicorn.Server:
    """A uvicorn server bound to 127.0.0.1 only. `port=0` lets the system pick (tests)."""
    return uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning", access_log=False, server_header=False, date_header=False))
