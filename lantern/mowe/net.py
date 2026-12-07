"""The real transport and resolver (the gateway's two seams). No policy lives here: the gateway has already checked the host and the ip.

The transport connects to the ip it was given (so a second DNS lookup can never swap the address), sends the real host name as
Host and, for https, as the TLS name that the certificate is checked against. It never follows redirects, keeps no cookies,
reads no proxy or netrc settings, and stops reading after `max_bytes + 1` bytes.
Some sites gzip a body although the request says `Accept-Encoding: identity`. A `gzip` body is decoded here, under the same cap as a plain body
(at most `max_bytes + 1` decoded bytes are ever built, so a gzip bomb costs nothing); every other encoding, and stacked ones, are refused.
"""
import socket
import threading
import time
import zlib
from collections.abc import Callable
from typing import TypeVar

import httpx

from .transport import TransportError, TransportRequest, TransportResponse


RESOLVE_TIMEOUT = 5.0
GZIP = ("gzip", "x-gzip")
GZIP_MAGIC = b"\x1f\x8b"
T = TypeVar("T")


def _bounded(work: Callable[[], T], seconds: float) -> T:
    """Run `work` on a daemon thread and give up after `seconds` in total (the socket timeouts only bound each single read, a hostile peer can drip)."""
    box: list[tuple[bool, object]] = []

    def run() -> None:
        try:
            box.append((True, work()))
        except BaseException as e:  # handed to the caller
            box.append((False, e))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if not box:
        raise TimeoutError("took longer than the time limit")
    ok, value = box[0]
    if not ok:
        raise value  # type: ignore[misc]
    return value  # type: ignore[return-value]


def system_resolver(host: str) -> list[str]:
    """Every distinct address the system resolver knows for a host name (an `OSError` if there is none or it takes too long)."""
    def lookup() -> list[str]:
        seen: dict[str, None] = {}
        for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM):
            seen[str(info[4][0])] = None
        return list(seen)

    try:
        return _bounded(lookup, RESOLVE_TIMEOUT)
    except TimeoutError:
        raise OSError("the resolver did not answer in time") from None


def _netloc(request: TransportRequest) -> str:
    ip = f"[{request.ip}]" if ":" in request.ip else request.ip
    return f"{ip}:{request.port}"


def _read_plain(response: httpx.Response, request: TransportRequest, started: float) -> bytearray:
    body = bytearray()
    for chunk in response.iter_raw():
        body += chunk
        if len(body) > request.max_bytes:
            return body[: request.max_bytes + 1]
        if time.monotonic() - started > request.timeout:
            raise TransportError("timed out while reading the body")
    return body


def _read_gzip(response: httpx.Response, request: TransportRequest, started: float) -> bytearray:
    """A gzip body decoded to at most `max_bytes + 1` bytes. The coded bytes are capped too (empty blocks cost no output but cost the wire)."""
    cap = request.max_bytes + 1
    wire_cap = 2 * request.max_bytes + 1024
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    body = bytearray()
    wire = 0
    pending = b""  # the first magic byte of a next member, when a chunk ends right after it
    try:
        for chunk in response.iter_raw():
            wire += len(chunk)
            if wire > wire_cap:
                raise TransportError("encoded body too large")
            data, pending = pending + chunk, b""
            while data:
                if decoder.eof:  # a member ended: another member follows only when its two magic bytes do; anything else after it is ignored
                    if data[:2] != GZIP_MAGIC:
                        if data == GZIP_MAGIC[:1]:
                            pending = data
                            break
                        return body
                    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                body += decoder.decompress(data, cap - len(body))
                if len(body) >= cap:
                    return body
                data = decoder.unconsumed_tail or (decoder.unused_data if decoder.eof else b"")
            if time.monotonic() - started > request.timeout:
                raise TransportError("timed out while reading the body")
    except zlib.error:
        raise TransportError("content-encoding gzip: the body could not be decoded") from None
    if wire == 0:
        return body  # nothing was sent (a 204, a 304, a redirect with `Content-Length: 0`): there is nothing to decode
    if not decoder.eof:
        raise TransportError("content-encoding gzip: the body ends early")
    return body


def _exchange(client: httpx.Client, request: TransportRequest, started: float) -> TransportResponse:
    headers = dict(request.headers)
    headers["Host"] = request.host if request.port in (80, 443) else f"{request.host}:{request.port}"
    built = client.build_request("GET", f"{request.scheme}://{_netloc(request)}{request.target}", headers=headers,
                                 extensions={"sni_hostname": request.host})
    with client.stream("GET", built.url, headers=built.headers, extensions=built.extensions) as response:
        encoding = response.headers.get("content-encoding", "identity").strip().lower()
        gzipped = encoding in GZIP
        if encoding not in ("", "identity") and not gzipped:
            raise TransportError(f"unexpected content-encoding {encoding[:40]!r}")
        body = _read_gzip(response, request, started) if gzipped else _read_plain(response, request, started)
        merged: dict[str, str] = {}
        for name, value in response.headers.multi_items():
            key = name.lower()
            if gzipped and key in ("content-encoding", "content-length"):
                continue  # they describe the bytes on the wire, not the decoded body
            merged[key] = f"{merged[key]}, {value}" if key in merged else value
        return TransportResponse(response.status_code, merged, bytes(body))


def http_transport(request: TransportRequest) -> TransportResponse:
    started = time.monotonic()
    client = httpx.Client(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(request.timeout),
                          verify=request.scheme == "https")
    try:
        return _bounded(lambda: _exchange(client, request, started), request.timeout)
    except TransportError:
        raise
    except TimeoutError:
        raise TransportError("timed out") from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as e:
        raise TransportError(f"{type(e).__name__}") from None
    finally:
        try:
            client.close()
        except Exception:  # best effort: this also cuts a connection that is still being dripped
            pass
