"""Seen-before: which items are the same thing.

Order of the decision (`same_item`):
1. a shared id (arXiv id or DOI) -> the same item;
2. both sides have ids and none is shared -> two items, whatever the titles say (the false-merge guard);
3. otherwise (at least one side has no id) normalised-title similarity >= the threshold (config `seen_title_threshold`, default 0.9).
"""
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from .store import Store

DEFAULT_TITLE_THRESHOLD = 0.9

_DOI = re.compile(r"10\.\d{4,9}/[^\s\"'<>?#]*[^\s\"'<>?#.,;:)\]]")
_ARXIV_DOI = re.compile(r"doi:10\.48550/arxiv\.(.+)")
_ARXIV_PREFIX = re.compile(r"^(?:https?://)?(?:www\.)?arxiv\.org/(?:abs|pdf)/|^arxiv:\s*", re.I)
_ARXIV_NEW = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?")
_ARXIV_OLD = re.compile(r"([a-z-]+)(?:\.[A-Za-z-]+)?/(\d{7})(?:v\d+)?")


def _doi_key(doi: str) -> str:
    """`doi:<doi>`; an arXiv-minted DOI (10.48550/arXiv.<id>) is the arXiv id, so it merges with the arxiv.org url."""
    key = "doi:" + doi.lower()
    m = _ARXIV_DOI.fullmatch(key)
    if m:
        body = m.group(1)
        n = _ARXIV_NEW.fullmatch(body) or None
        if n:
            return "arxiv:" + n.group(1)
        o = _ARXIV_OLD.fullmatch(body)
        if o:
            return f"arxiv:{o.group(1)}/{o.group(2)}"
    return key


def normalise_id(raw: str) -> str | None:
    """One id in any common form -> `arxiv:<id>` or `doi:<id>`, or None when it is not an id."""
    s = (raw or "").strip()
    if not s:
        return None
    low = s.lower()
    if low.startswith("10.") or "doi" in low:
        m = _DOI.search(s)
        return _doi_key(m.group(0)) if m else None
    body = re.sub(r"\.pdf$", "", _ARXIV_PREFIX.sub("", s), flags=re.I)
    m = _ARXIV_NEW.fullmatch(body)
    if m:
        return "arxiv:" + m.group(1)
    m = _ARXIV_OLD.fullmatch(body)
    if m:
        return f"arxiv:{m.group(1)}/{m.group(2)}"
    return None


def extract_ids(*texts: str) -> frozenset[str]:
    """Every arXiv id and DOI found in urls or free text. A bare number is never an arXiv id: it needs an `arxiv.org/abs|pdf/` url or an `arXiv:` label."""
    found: set[str] = set()
    for t in texts:
        t = t or ""
        for m in _DOI.finditer(t):
            found.add(_doi_key(m.group(0)))
        for m in re.finditer(r"arxiv\.org/(?:abs|pdf)/(\S+?)(?=[\s?#\"'<>),;]|$)", t, re.I):
            k = normalise_id("arxiv.org/abs/" + m.group(1).rstrip(".,;:"))
            if k:
                found.add(k)
        for m in re.finditer(r"arxiv:\s*([\w./-]+)", t, re.I):
            k = normalise_id("arXiv:" + m.group(1).rstrip("./-"))
            if k:
                found.add(k)
    return frozenset(found)


def normalise_title(t: str) -> str:
    s = unicodedata.normalize("NFKC", t or "").casefold()
    s = re.sub(r"[^\w]+", " ", s)
    return " ".join(s.split())


def title_similarity(a: str, b: str) -> float:
    na, nb = normalise_title(a), normalise_title(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb, autojunk=False).ratio()


_NUMBER = re.compile(r"\d+(?:\.\d+)*[a-z]?")


def number_tokens(t: str) -> list[str]:
    """The version-like numbers of a title (`4.5`, `v1.72.1`, `3n`), in order; they are what tells `Opus 4.1` from `Opus 4.5` when the words are the same."""
    return _NUMBER.findall(unicodedata.normalize("NFKC", t or "").casefold())


@dataclass(frozen=True)
class ItemRef:
    title: str
    ids: frozenset[str]


def same_item(a: ItemRef, b: ItemRef, threshold: float = DEFAULT_TITLE_THRESHOLD) -> bool:
    if a.ids & b.ids:
        return True
    if a.ids and b.ids:
        return False
    if number_tokens(a.title) != number_tokens(b.title):
        return False  # two releases of one product read almost alike: a different number is a different item
    return title_similarity(a.title, b.title) >= threshold


@dataclass(frozen=True)
class Observation:
    item_id: int
    is_new_item: bool
    is_new_source: bool


class ItemIndex:
    """Items and their sources in the store. `lookup` is read-only (it feeds a rule's `seen_before`); `observe` records."""

    def __init__(self, store: Store, title_threshold: float = DEFAULT_TITLE_THRESHOLD):
        self.store = store
        self.threshold = title_threshold

    def _match(self, ref: ItemRef) -> int | None:
        hits = sorted({i for i in (self.store.item_id_for_key(k) for k in ref.ids) if i is not None})
        if hits:
            return hits[0]
        best, best_sim = None, 0.0
        for item in self.store.all_items():
            other = ItemRef(item["title"], frozenset(item["ids"]))
            if not same_item(ref, other, self.threshold):
                continue
            sim = title_similarity(ref.title, other.title)
            if best is None or sim > best_sim:
                best, best_sim = item["id"], sim
        return best

    def lookup(self, title: str, url: str, text: str = "") -> int | None:
        return self._match(ItemRef(title, extract_ids(url, text)))

    def observe(self, title: str, url: str, evidence_id: int, text: str = "", source: str = "") -> Observation:
        ids = extract_ids(url, text)
        item_id = self._match(ItemRef(title, ids))
        is_new_item = item_id is None
        if item_id is None:
            item_id = self.store.add_item(title, ids=sorted(ids))
        else:
            self.store.add_item_ids(item_id, sorted(ids))
        is_new_source = self.store.add_item_source(item_id, evidence_id, url, source)
        return Observation(item_id, is_new_item, is_new_source)
