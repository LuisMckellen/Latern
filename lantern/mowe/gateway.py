"""Möwe, the fetch gateway. One call, one verdict, one evidence row; callers get an id, never the page.

Every request is checked here, in this order: the url (no secrets, plain http/https, default port, named host), the allow
list, the cache, then per hop robots.txt, one DNS answer that must be all public, the per-host rate limit, and only then the
transport, which is handed the already-validated ip. Redirects are followed here, never by the transport, and each hop is
checked from scratch. Nothing in here logs in, keeps cookies, or calls a model.
"""
import codecs
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin

from ..store import Store
from . import robots as robotstxt
from .address import check_answer, pick
from .credentials import carries_secret, env_secrets, has_userinfo
from .errors import FetchFailed, MoweError, Refused
from .transport import Resolver, Transport, TransportError, TransportRequest, TransportResponse
from .urlcheck import MAX_URL, Target, host_allowed, parse_url

MAX_WAIT = 30.0  # a rate-limit wait longer than this is refused, not slept
DEADLINE_FACTOR = 3  # a whole fetch (every hop, robots included) may use 3 x timeout of non-sleeping time
EXCERPT = 300
ROBOTS_TTL = 24 * 3600.0
CACHE_MAX = 1000
HOSTS_MAX = 4096
REDIRECTS = frozenset({301, 302, 303, 307, 308})
TEXT_TYPES = frozenset({"text/html", "text/plain", "text/xml", "application/xhtml+xml", "application/json", "application/xml",
                        "application/rss+xml", "application/atom+xml", "application/feed+json"})
ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.9,text/plain;q=0.8"
_CHARSET = re.compile(r"charset\s*=\s*\"?([A-Za-z0-9_.:\-]{1,40})\"?", re.IGNORECASE)
_SURROGATE = re.compile("[\ud800-\udfff]")


@dataclass
class _Budget:
    start: float
    slept: float = 0.0


def _iso(moment: datetime) -> str:
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _row_url(url: object) -> str:
    if not isinstance(url, str):
        return f"<{type(url).__name__}>"
    if len(url) > MAX_URL:
        url = url[:MAX_URL] + "…"
    return url.encode("utf-8", "replace").decode("utf-8")


def _lower(headers: object) -> dict[str, str]:
    if not isinstance(headers, Mapping):
        return {}
    items: Mapping[Any, Any] = headers  # type: ignore[assignment]
    return {k.lower(): v for k, v in items.items() if isinstance(k, str) and isinstance(v, str)}


def _media_type(headers: Mapping[str, str]) -> str:
    return headers.get("content-type", "").split(";", 1)[0].strip().lower()


def decode_body(body: bytes, content_type: str) -> str:
    """Page bytes to text. An unknown or non-text charset falls back to UTF-8; bad bytes, NUL and lone surrogates become U+FFFD."""
    name = "utf-8"
    m = _CHARSET.search(content_type)
    if m:
        try:
            if getattr(codecs.lookup(m.group(1)), "_is_text_encoding", True):
                name = m.group(1)
        except LookupError:
            pass
    try:
        text = body.decode(name, "replace")
    except (LookupError, ValueError, TypeError):
        text = body.decode("utf-8", "replace")
    return _SURROGATE.sub("�", text.replace("\x00", "�"))


class Mowe:
    def __init__(self, store: Store, *, transport: Transport, resolver: Resolver, clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] | None = None, now: Callable[[], datetime] | None = None,
                 secrets: Sequence[str] | None = None, min_interval: float = 2.0, cache_ttl: float = 900.0,
                 max_bytes: int = 2_000_000, max_redirects: int = 5, timeout: float = 10.0,
                 user_agent: str = "Lantern/0.1 (+personal research radar)") -> None:
        if max_bytes < 1 or max_redirects < 0 or timeout <= 0 or min_interval < 0 or cache_ttl < 0:
            raise ValueError("bad Möwe limits")
        if min_interval > MAX_WAIT:
            raise ValueError(f"min_interval is longer than the longest allowed wait ({MAX_WAIT:.0f} s): no page could ever be fetched")
        if not user_agent or any(ord(c) < 0x20 or ord(c) > 0x7E for c in user_agent):
            raise ValueError("the user agent must be printable ASCII")
        self._store = store
        self._transport = transport
        self._resolver = resolver
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._now = now or (lambda: datetime.now(UTC))
        self._secrets = None if secrets is None else [s for s in secrets if isinstance(s, str)]
        self.min_interval = float(min_interval)
        self.cache_ttl = float(cache_ttl)
        self.max_bytes = int(max_bytes)
        self.max_redirects = int(max_redirects)
        self.timeout = float(timeout)
        self.user_agent = user_agent
        self._last: dict[str, float] = {}
        self._cache: dict[tuple[str, str, str, str, tuple[str, ...]], tuple[int, float]] = {}
        self._robots: dict[tuple[str, str], tuple[robotstxt.Rules, float]] = {}
        self._token = robotstxt.agent_token(user_agent)

    # ------------------------------------------------------------------ public
    def fetch(self, recipe: str, url: str, allow: Sequence[str]) -> int:
        """Fetch one page for `recipe`. Returns the evidence id; any refusal or failure raises MoweError (its own row is written)."""
        if not isinstance(recipe, str) or not recipe:
            raise ValueError("the recipe name must be a non-empty string")
        row_url = _row_url(url)
        if isinstance(url, str) and has_userinfo(url):
            row_url = "[redacted]"  # the evidence table is append-only: a password in a url must never get in
        try:
            secrets = env_secrets() if self._secrets is None else self._secrets
            if isinstance(url, str) and carries_secret(url, secrets):
                row_url = "[redacted]"
                raise Refused("secret", "the url carries a credential or a known secret")
            return self._run(recipe, url, allow, secrets)
        except MoweError as e:
            e.evidence_id = self._store.add_evidence(recipe, row_url, None, f"{e.code}: {e.detail}", time=_iso(self._now()))
            raise

    def body(self, recipe_or_none: str | None, evidence_id: object) -> str | None:
        """The page text behind a success row, for the screening step only. Refusal rows, other recipes' rows and junk ids give None."""
        if not isinstance(evidence_id, int) or isinstance(evidence_id, bool) or not 0 < evidence_id < 2**63:
            return None
        if recipe_or_none is not None:
            row = self._store.get_evidence(evidence_id)
            if row is None or row["recipe"] != recipe_or_none:
                return None
        return self._store.get_page_body(evidence_id)

    # ------------------------------------------------------------------ one fetch
    def _run(self, recipe: str, url: str, allow: Sequence[str], secrets: Sequence[str]) -> int:
        target = parse_url(url)
        if not isinstance(allow, (list, tuple, set, frozenset)) or not host_allowed(target.host, tuple(allow)):
            raise Refused("host_not_allowed", f"{target.host} is not on the allow list")
        allowed = tuple(allow)
        key = (recipe, target.scheme, target.host, target.target, tuple(sorted(allowed)))
        hit = self._cache.get(key)
        if hit is not None:
            if 0 <= self._clock() - hit[1] < self.cache_ttl:
                return hit[0]
            del self._cache[key]
        budget = _Budget(self._clock())
        for hop in range(self.max_redirects + 1):
            self._check_robots(target, allowed, secrets, budget)
            resp = self._request(target, budget, self.max_bytes)
            headers = _lower(resp.headers)
            if resp.status in REDIRECTS:
                if hop >= self.max_redirects:
                    raise Refused("redirect_limit", f"more than {self.max_redirects} redirects")
                location = headers.get("location", "")
                if not location.strip():
                    raise FetchFailed("http", f"redirect ({resp.status}) without a location")
                target = self._next_hop(target, location, allowed, secrets)
                continue
            return self._finish(recipe, url, key, resp, headers)
        raise Refused("redirect_limit", f"more than {self.max_redirects} redirects")  # pragma: no cover (the loop always returns or raises)

    def _finish(self, recipe: str, url: str, key: tuple[str, str, str, str, tuple[str, ...]], resp: TransportResponse, headers: Mapping[str, str]) -> int:
        status = resp.status
        if status == 401 or (status == 403 and "www-authenticate" in headers):
            raise Refused("login", f"the server asked for a login ({status})")
        if status != 200:
            raise FetchFailed("http", f"the server answered {status}")
        body = resp.body
        if len(body) > self.max_bytes:
            raise Refused("too_large", f"the page is larger than {self.max_bytes} bytes")
        if _media_type(headers) not in TEXT_TYPES:
            raise Refused("content_type", f"not a text page ({_media_type(headers) or 'no content type'})")
        text = decode_body(body, headers["content-type"])
        evidence_id = self._store.add_page_evidence(recipe, url, text, excerpt=text[:EXCERPT], time=_iso(self._now()))
        if len(self._cache) >= CACHE_MAX:
            del self._cache[next(iter(self._cache))]
        self._cache[key] = (evidence_id, self._clock())
        return evidence_id

    # ------------------------------------------------------------------ one hop
    def _next_hop(self, current: Target, location: str, allow: Sequence[str], secrets: Sequence[str]) -> Target:
        """The target a Location header points to, checked like a fresh url. Any problem is a refusal."""
        if len(location) > MAX_URL:
            raise Refused("url", f"redirect location longer than {MAX_URL} characters")
        try:
            joined = urljoin(f"{current.scheme}://{current.host}{current.target}", location.strip())
        except ValueError:
            raise Refused("url", "unreadable redirect location") from None
        if carries_secret(location, secrets) or carries_secret(joined, secrets):
            raise Refused("secret", "the redirect location carries a credential or a known secret")
        nxt = parse_url(joined)
        if current.scheme == "https" and nxt.scheme == "http":
            raise Refused("redirect_host", "redirect from https to http")
        if not host_allowed(nxt.host, tuple(allow)):
            raise Refused("redirect_host", f"redirect to {nxt.host}, which is not on the allow list")
        return nxt

    def _remaining(self, budget: _Budget) -> float:
        used = max(0.0, self._clock() - budget.start - budget.slept)
        return self.timeout * DEADLINE_FACTOR - used

    def _request(self, target: Target, budget: _Budget, max_bytes: int) -> TransportResponse:
        """Resolve once, validate, wait for the rate limit, send to that one ip."""
        host = target.host
        try:
            answer = self._resolver(host)
        except MoweError:
            raise
        except Exception as e:
            raise FetchFailed("dns", f"could not resolve {host} ({type(e).__name__})") from None
        ip = pick(check_answer(host, answer))
        last = self._last.get(host)
        if last is not None and self.min_interval > 0:
            wait = self.min_interval - max(0.0, self._clock() - last)
            if wait > MAX_WAIT:
                raise Refused("rate_limit", f"{host} needs a {wait:.0f} s wait; the longest allowed is {MAX_WAIT:.0f} s")
            if wait > 0:
                self._sleep(wait)
                budget.slept += wait
        left = self._remaining(budget)
        if left <= 0:
            raise FetchFailed("deadline", "the fetch used up its time")
        request = TransportRequest(target.scheme, host, ip, target.port, target.target,
                                   {"User-Agent": self.user_agent, "Accept": ACCEPT, "Accept-Encoding": "identity"},
                                   min(self.timeout, left), max_bytes)
        try:
            resp = self._transport(request)
        except MoweError:
            raise
        except TransportError as e:
            raise FetchFailed("network", str(e) or "connection failed") from None
        except Exception as e:
            raise FetchFailed("network", f"transport failed ({type(e).__name__})") from None
        finally:
            self._note_request(host)
        if not isinstance(resp, TransportResponse) or not isinstance(resp.status, int) or not isinstance(resp.body, bytes):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise FetchFailed("network", "the transport gave an unreadable answer")
        return resp

    def _note_request(self, host: str) -> None:
        self._last.pop(host, None)
        if len(self._last) >= HOSTS_MAX:
            del self._last[next(iter(self._last))]
        self._last[host] = self._clock()

    # ------------------------------------------------------------------ robots.txt
    def _check_robots(self, target: Target, allow: Sequence[str], secrets: Sequence[str], budget: _Budget) -> None:
        rules = self._robots_rules(target, allow, secrets, budget)
        if not rules.allows(target.target):
            raise Refused("robots", f"robots.txt of {target.host} does not allow this path")

    def _robots_rules(self, origin: Target, allow: Sequence[str], secrets: Sequence[str], budget: _Budget) -> robotstxt.Rules:
        key = (origin.scheme, origin.host)
        hit = self._robots.get(key)
        if hit is not None:
            if 0 <= self._clock() - hit[1] < ROBOTS_TTL:
                return hit[0]
            del self._robots[key]
        target = Target(origin.scheme, origin.host, origin.port, "/robots.txt")
        for hop in range(self.max_redirects + 1):
            try:
                resp = self._request(target, budget, robotstxt.MAX_BYTES)
            except FetchFailed as e:
                if e.code == "network":
                    raise Refused("robots", f"robots.txt of {origin.host} could not be fetched") from None
                raise
            if resp.status in REDIRECTS:
                location = _lower(resp.headers).get("location", "")
                if not location.strip():
                    raise Refused("robots", "robots.txt redirect without a location")
                target = self._next_hop(target, location, allow, secrets)
                continue
            rules = self._rules_from(resp, origin.host)
            if len(self._robots) >= CACHE_MAX:
                del self._robots[next(iter(self._robots))]
            self._robots[key] = (rules, self._clock())
            return rules
        raise Refused("robots", "robots.txt redirected too many times")

    def _rules_from(self, resp: TransportResponse, host: str) -> robotstxt.Rules:
        """200 -> the file's rules. Other 4xx (not found, gone ...) -> nothing forbidden. Login, throttling and server errors -> refuse."""
        if resp.status == 200:
            if len(resp.body) > robotstxt.MAX_BYTES:
                return robotstxt.DENY_ALL  # a rule past the cut-off would be lost: fail closed
            text = resp.body.decode("utf-8", "replace")
            return robotstxt.parse(text, self._token)
        if 400 <= resp.status < 500 and resp.status not in (401, 403, 429):
            return robotstxt.ALLOW_ALL
        raise Refused("robots", f"robots.txt of {host} answered {resp.status}")
