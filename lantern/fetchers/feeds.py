"""RSS, Atom (arXiv, GitHub releases) from a body already fetched by Möwe. The body is data: it is parsed from memory and nothing in it is opened, fetched or run."""
import io
import re

import feedparser
from selectolax.lexbor import LexborHTMLParser

from .base import Entry, NoData
from .diff import MAX_ITEMS
from .noise import tidy

_ARXIV_ID = re.compile(r"arxiv\.org/abs/(.+?)(?:v\d+)?$", re.IGNORECASE)
MAX_TEXT = 600
MAX_KEY = 300


def _plain(html: object) -> str:
    """Markup of a summary or title as plain text: no tags, no scripts, one line."""
    s = str(html or "")
    if "<" in s or "&" in s:
        try:
            tree = LexborHTMLParser(s)
            tree.strip_tags(["script", "style", "noscript", "template"])
            s = tree.text(separator=" ", strip=True)
        except Exception:  # noqa: BLE001 - unreadable markup is dropped, not trusted
            s = ""
    return tidy(s, MAX_TEXT)


def _key(raw: object, title: str, link: str) -> str:
    ident = tidy(raw or "", MAX_KEY)
    m = _ARXIV_ID.search(ident)
    if m:
        return f"arxiv:{m.group(1)}"
    return ident or tidy(link, MAX_KEY) or title[:MAX_KEY]


def parse_feed(body: str) -> list[Entry]:
    if not isinstance(body, str) or not body.strip():
        raise NoData("not_a_feed", "the body is empty")
    try:
        parsed = feedparser.parse(io.BytesIO(body.encode("utf-8", "replace")))
    except Exception as e:  # noqa: BLE001 - the feed parser must never take the run down
        raise NoData("not_a_feed", f"the body could not be parsed ({type(e).__name__})") from None
    if not parsed.get("version") and not parsed.get("entries"):
        raise NoData("not_a_feed", "the body is not an RSS or Atom feed")
    entries: list[Entry] = []
    seen: set[str] = set()
    for raw in parsed.get("entries", []):
        title = _plain(raw.get("title"))
        link = tidy(raw.get("link") or "", 2048)
        key = _key(raw.get("id"), title, link)
        if not key or key in seen:
            continue
        seen.add(key)
        text = _plain(raw.get("summary") or raw.get("description") or "")
        entries.append(Entry(key=key, title=title, url=link, text=text))
        if len(entries) >= MAX_ITEMS:
            break
    if not entries:
        raise NoData("empty_feed", "the feed has no entries that can be told apart")
    return entries
