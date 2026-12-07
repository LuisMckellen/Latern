"""GitHub's API answer (`/repos/<repo>/releases` or `/repos/<repo>/tags`, JSON) -> one entry per release or tag.

GitHub refuses crawlers on `github.com` for `.atom` feeds (its robots.txt), and says to use its API instead; `api.github.com` has no robots.txt. The calls are
unauthenticated (60 an hour; a recipe makes one a day) and carry no token. The body is untrusted web data: only a tag or name, the notes and a link on
`https://github.com/` are taken from it, as plain one-line text. A release is told apart by its tag, so edited notes are not news.
"""
import json
from urllib.parse import quote

from .base import Entry, NoData
from .diff import MAX_ITEMS
from .noise import tidy

PER_PAGE = {"github_releases": 5, "github_tags": 100}  # 5 releases of the biggest watched repo are 0.5 MB (10 are 1 MB); a tag is 0.05 KB
KEY_PREFIX = {"github_releases": "release", "github_tags": "tag"}
MAX_TEXT = 600
MAX_TAG = 200
SITE = "https://github.com/"


def github_url(source: dict) -> str:
    kind = source["type"]
    path = "releases" if kind == "github_releases" else "tags"
    return f"https://api.github.com/repos/{source['repo']}/{path}?per_page={PER_PAGE[kind]}"


def _link(raw: object) -> str:
    link = tidy(raw, 2048) if isinstance(raw, str) else ""
    return link if link.startswith(SITE) else ""


def parse_github(body: str, source: dict) -> list[Entry]:
    kind = source["type"]
    if not isinstance(body, str) or not body.strip():
        raise NoData("not_a_listing", "the body is empty")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise NoData("not_a_listing", "the body is not JSON") from None
    if isinstance(data, dict):  # an error answer, e.g. the rate limit: {"message": "...", "documentation_url": "..."}
        message = tidy(data.get("message", ""), 120) if isinstance(data.get("message"), str) else ""
        raise NoData("api_error", message or "the answer is an object, not a list")
    if not isinstance(data, list):
        raise NoData("not_a_listing", "the body is not a list")
    entries: list[Entry] = []
    seen: set[str] = set()
    for raw in data[: MAX_ITEMS * 4]:
        if not isinstance(raw, dict) or raw.get("draft") is True:
            continue
        tag = raw.get("tag_name" if kind == "github_releases" else "name")
        tag = tidy(tag, MAX_TAG) if isinstance(tag, str) else ""
        key = f"{KEY_PREFIX[kind]}:{tag}"
        if not tag or key in seen:
            continue
        seen.add(key)
        if kind == "github_releases":
            name = raw.get("name")
            title = (tidy(name, MAX_TAG) if isinstance(name, str) else "") or tag
            if raw.get("prerelease") is True:
                title += " (pre-release)"
            notes = raw.get("body")
            entries.append(Entry(key=key, title=title, url=_link(raw.get("html_url")), text=tidy(notes, MAX_TEXT) if isinstance(notes, str) else ""))
        else:
            entries.append(Entry(key=key, title=tag, url=f"{SITE}{source['repo']}/releases/tag/{quote(tag, safe='/')}", text=""))
        if len(entries) >= MAX_ITEMS:
            break
    if not entries:
        raise NoData("empty_feed", "the list has no releases or tags that can be told apart")
    return entries
