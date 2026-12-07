"""What a recipe's `source:` must hold per type (strict check) and the one fetchable url a network source stands for."""
import re
from collections.abc import Sequence
from urllib.parse import quote

from ..mowe.errors import Refused
from ..mowe.urlcheck import host_allowed, parse_url
from .deadlines import check_items
from .github import github_url
from .listing import listing_url

MAX_SELECTOR = 500
MAX_QUERY = 500
MAX_PATH = 4096
MAX_ARGV = 20
DEFAULT_MAX_RESULTS = 50
KNOWN = {
    "webpage": ("type", "url", "selector", "keep_dates", "index"),
    "rss": ("type", "url"),
    "arxiv": ("type", "query", "max_results"),
    "github_releases": ("type", "repo"),
    "github_tags": ("type", "repo"),
    "file": ("type", "path"),
    "command": ("type", "argv"),
    "huggingface": ("type", "repo", "headroom_gb", "fits_now_gb", "fits_later_gb"),
    "deadlines": ("type", "items"),
    "readme_audit": ("type", "folder"),
}
GITHUB = ("github_releases", "github_tags")
NETWORK = {"webpage", "rss", "arxiv", *GITHUB, "huggingface"}
_REPO_PART = re.compile(r"[A-Za-z0-9_.-]{1,100}")


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def source_url(source: dict) -> str:
    """The url Möwe fetches for a network source. Only the query is user text, and it is percent-encoded whole, so it cannot add parameters."""
    kind = source.get("type")
    if kind in GITHUB:
        return github_url(source)
    if kind == "huggingface":
        return listing_url(source)
    if kind == "arxiv":
        n = source.get("max_results", DEFAULT_MAX_RESULTS)
        return (f"https://export.arxiv.org/api/query?search_query={quote(str(source['query']), safe='')}"
                f"&max_results={int(n)}&sortBy=submittedDate&sortOrder=descending")
    return str(source["url"])


def _text(source: dict, key: str, limit: int) -> str | None:
    v = source.get(key)
    if key not in source or v is None:
        return f"source.{key}: required for a {source['type']} source"
    if not isinstance(v, str) or not v.strip() or "\x00" in v or len(v) > limit:
        return f"source.{key}: must be non-empty text of at most {limit} characters, without NUL"
    return None


def _number(source: dict, key: str, low: float, high: float) -> str | None:
    if key not in source:
        return None
    v = source[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        return f"source.{key}: must be a number from {low:g} to {high:g}"
    return None


def _fit_settings(source: dict) -> str | None:
    problem = _number(source, "headroom_gb", 0, 8) or _number(source, "fits_now_gb", 1, 200) or _number(source, "fits_later_gb", 1, 200)
    if problem is None and source.get("fits_now_gb", 8) >= source.get("fits_later_gb", 16):
        problem = "source.fits_later_gb: must be larger than fits_now_gb"
    return problem


def check_fields(source: dict) -> str | None:
    """The first field of a source that is missing or the wrong kind (named), or None. Says nothing about hosts: Möwe judges those at fetch time."""
    kind = source.get("type")
    known = KNOWN.get(kind) if isinstance(kind, str) else None
    if known is None:
        return f"source.type: unknown type {kind!r}"
    for k in source:
        if k not in known:
            return f"source.{k}: not a setting of a {kind} source (known: {', '.join(known[1:])})"
    problem: str | None = None
    if kind == "webpage":
        problem = _text(source, "url", 2048) or _text(source, "selector", MAX_SELECTOR)
        for key in ("keep_dates", "index"):
            if problem is None and key in source and not isinstance(source[key], bool):
                problem = f"source.{key}: must be true or false"
    elif kind == "rss":
        problem = _text(source, "url", 2048)
    elif kind == "arxiv":
        problem = _text(source, "query", MAX_QUERY)
        if problem is None and "max_results" in source:
            n = source["max_results"]
            if not _is_int(n) or not 1 <= n <= 100:
                problem = "source.max_results: must be a whole number from 1 to 100"
    elif kind in (*GITHUB, "huggingface"):
        problem = _text(source, "repo", 201)
        if problem is None:
            parts = str(source["repo"]).split("/")
            if len(parts) != 2 or any(p in (".", "..") or not _REPO_PART.fullmatch(p) for p in parts):
                problem = "source.repo: must look like owner/name (letters, digits, dash, dot, underscore)"
        if problem is None and kind == "huggingface":
            problem = _fit_settings(source)
    elif kind == "deadlines":
        problem = check_items(source)
    elif kind == "readme_audit":
        problem = _text(source, "folder", MAX_PATH)
        if problem is None and not str(source["folder"]).startswith("/"):
            problem = "source.folder: must be an absolute folder path"
    elif kind == "file":
        problem = _text(source, "path", MAX_PATH)
    elif kind == "command":
        argv = source.get("argv")
        if "argv" not in source or argv is None:
            problem = "source.argv: required for a command source"
        elif (not isinstance(argv, list) or not argv or len(argv) > MAX_ARGV or not all(isinstance(a, str) and "\x00" not in a for a in argv)
              or not argv[0].startswith("/")):
            problem = f"source.argv: must be a list of text (at most {MAX_ARGV}) starting with an absolute program path, without NUL"
    return problem


def check_source(source: dict, allow: Sequence[str]) -> str | None:
    """`check_fields` plus, for a network source, an allow list that covers the host it will fetch."""
    problem = check_fields(source)
    if problem or source.get("type") not in NETWORK:
        return problem
    kind = source["type"]
    if not allow:
        return "allow: a network source needs an allow list naming the site it fetches"
    url = source_url(source)
    try:
        target = parse_url(url)
    except Refused as e:
        return f"source.url: {e.detail or e.code}"
    if not host_allowed(target.host, allow):
        if kind in ("arxiv", *GITHUB, "huggingface"):
            return f"source.type: a {kind} source fetches {target.host}, so allow must list it"
        return f"source.url: host {target.host} is not on the allow list"
    return None
