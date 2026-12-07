"""Items from a page by CSS selector. The page is data: scripts and styles are dropped and nothing in it is ever fetched or run."""
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from .base import NoData
from .diff import snapshot
from .noise import tidy

MAX_LINK = 2048


def _nodes(body: str, selector: str):
    if not isinstance(selector, str) or not selector.strip():
        raise NoData("selector_bad", "the selector is empty")
    try:
        tree = LexborHTMLParser(body)
        tree.strip_tags(["script", "style", "noscript", "template"])
    except Exception:  # noqa: BLE001 - a parser that chokes on a hostile page is a page we cannot read
        raise NoData("not_a_page", "the body could not be read as HTML") from None
    try:
        return tree.css(selector)
    except Exception as e:  # noqa: BLE001 - selectolax raises its own error type; anything else is as unusable
        raise NoData("selector_bad", f"selector {selector[:80]!r} does not parse ({type(e).__name__})") from None


def extract(body: str, selector: str, keep_dates: bool = False) -> list[str]:
    nodes = _nodes(body, selector)
    items = snapshot((n.text(separator=" ", strip=True) for n in nodes), keep_dates)
    if not items:
        raise NoData("no_match", f"selector {selector[:80]!r} matched no text on the page")
    return items


def plain_link(href: object, base: str) -> str:
    """`href` resolved against the page url, kept only when it is a plain http(s) address with a host, no user name or password and a sane length; else ''."""
    raw = tidy(href or "", MAX_LINK + 1)
    if not raw or len(raw) > MAX_LINK or raw.startswith("//"):  # a bare '//' or a protocol-relative address is not a link we vouch for
        return ""
    try:
        full = urljoin(base, raw)
        parts = urlsplit(full)
        host = parts.hostname
        bad = parts.scheme not in ("http", "https") or not host or parts.username is not None or parts.password is not None
    except ValueError:
        return ""
    return "" if bad or len(full) > MAX_LINK else full


def extract_links(body: str, selector: str, base: str, keep_dates: bool = False) -> dict[str, str]:
    """{cleaned line: link} for the lines `extract` gives. The link is the href of the matched element itself or of the first anchor inside it ('' when
    there is none or it is not a plain web address). The first element with a given line wins."""
    out: dict[str, str] = {}
    for n in _nodes(body, selector):
        lines = snapshot([n.text(separator=" ", strip=True)], keep_dates)
        if not lines or lines[0] in out:
            continue
        anchor = n if n.tag == "a" and "href" in n.attributes else n.css_first("a[href]")
        out[lines[0]] = plain_link(anchor.attributes.get("href"), base) if anchor is not None else ""
    if not out:
        raise NoData("no_match", f"selector {selector[:80]!r} matched no text on the page")
    return out
