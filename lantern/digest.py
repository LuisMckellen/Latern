"""The Monday digest: the papers Lantern flagged in the last 7 local days, grouped Security / Maths / ML, each with its evidence id and ONE sentence copied from
the stored abstract (no model writes anything here). A paper is an alert of a recipe whose source is arXiv, or of a lab post whose item the arXiv recipe also saw
(the paper's own evidence is cited and the lab is named under it); every other alert of the week is listed under "Also this week". One item shows once.

"Your work": for each paper (at most MAX_ASKS) Eule is asked, read only, for the notes that relate to its title. One 3 s budget covers the whole digest. If Eule
is off, silent or odd, the digest still writes, and one closing line says what happened ("Eule: not checked (...)", or how many papers were checked before it
stopped). What Eule sends back is outside text: it is flattened like a title, can carry no `[ev:N]` and no link.

Every bullet ends in exactly one `[ev:N]`; the indented lines under a bullet (the sentence, the other source, your work) are part of it and carry none."""
import os
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .brief import LIMIT, _bullet, _link, brief_date, clean, title_of
from .eule import EuleError, Lookup
from .fetchers.run import EXCERPT_CHARS
from .store import Store, iso

WEEK_DAYS = 7
EULE_BUDGET = 3.0  # seconds for every question to Eule together
MAX_ASKS = 20
MAX_SENTENCE = 240
MAX_QUERY = 200
MAX_LINKS = 2
MAX_ALSO = 3
GROUPS = ("ML", "Security", "Maths")  # the order the file shows them
CUT = "…"

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_CUE = re.compile(r"\b(?:we|this paper|this work|this article)\s+(?:\w+\s+){0,2}?(?:show|propose|study|introduce|present|find|prove|measure|develop|derive|analy[sz]e|"
                  r"evaluate|demonstrate|construct|characteri[sz]e)", re.I)
# Fixed word lists, security first, maths second, ML is the rest (a paper with both a security and a maths word counts as security).
_SECURITY = re.compile(r"\b(?:secur|prompt injection|jailbreak|poison|adversar|attack|backdoor|privacy|malware|vulnerab|exploit|red[- ]team|threat|trojan)", re.I)
_MATHS = re.compile(r"\b(?:causal inference|estimator|minimax|theorem|asymptotic|identifiab|lemma|we prove|sample complexity|concentration inequalit|"
                    r"hypothesis test|confidence interval)", re.I)


@dataclass
class Paper:
    alert_id: int
    evidence_id: int
    recipe: str
    title: str
    url: str
    sentence: str
    group: str
    also: list[tuple[str, str]] = field(default_factory=list)  # (source name, url) of the item's other sources


def week_window(end: datetime) -> tuple[datetime, datetime]:
    """From local midnight six days before `end`'s local day, to `end`. Counted in local days, not 168 hours, so a clock change does not shift it."""
    local = end.astimezone()
    first = datetime.combine(local.date() - timedelta(days=WEEK_DAYS - 1), datetime.min.time())  # naive = local time
    return first.astimezone().astimezone(UTC), end.astimezone(UTC)


def group_of(title: str, text: str) -> str:
    blob = f"{title}. {text}"
    if _SECURITY.search(blob):
        return "Security"
    if _MATHS.search(blob):
        return "Maths"
    return "ML"


def pick_sentence(excerpt: object, *, cut: bool = False) -> str:
    """One sentence of the stored abstract, as written: the first that says what the paper does ("we show/propose/study ..."), else the first real one
    (4 words or more). `cut` says the stored text was cut at its limit, so a last piece with no full stop ends in an ellipsis."""
    text = clean(excerpt, EXCERPT_CHARS * 4)
    if not text:
        return ""
    pieces = _SENTENCE_END.split(text)
    real = [(i, p) for i, p in enumerate(pieces) if len(p.split()) >= 4]
    if not real:
        return ""
    i, sentence = next(((i, p) for i, p in real if _CUE.search(p)), real[0])
    if len(sentence) > MAX_SENTENCE:
        sentence = sentence[: MAX_SENTENCE - 1].rstrip() + CUT
    elif cut and i == len(pieces) - 1 and sentence[-1] not in ".!?":
        sentence += CUT
    return sentence


def _arxiv_row(store: Store, kinds: dict[str, str], sources: list[dict]) -> dict | None:
    """The evidence row of an item's arXiv source, if it has one. A source seen only in the radar's first read points at that page's fetch row (value
    "fetched", the raw feed): that is not the paper's own evidence, so the item has no paper row."""
    for src in sources:
        if kinds.get(src["source"]) == "arxiv":
            row = store.get_evidence(src["evidence_id"])
            if row is not None and row.get("value") != "fetched":
                return row
    return None


def collect(store: Store, start: datetime, end: datetime) -> tuple[list[Paper], list[str]]:
    """(papers newest first, the other alerts of the week as brief-style bullets). One line per item, muted alerts left out."""
    kinds = store.recipe_source_types()
    papers: list[Paper] = []
    rest: list[tuple[dict, dict, str]] = []
    shown: set[int] = set()  # items already in the file
    for a in store.list_alerts(since=iso(start), until=iso(end), limit=LIMIT):
        if a["status"] == "muted":
            continue
        ev = store.get_evidence(a["evidence_id"])
        if ev is None:
            continue
        sources = store.item_sources(a["item_id"]) if a["item_id"] is not None else []
        paper_ev = ev if kinds.get(a["recipe"]) == "arxiv" else _arxiv_row(store, kinds, sources)  # a lab post whose paper the radar also saw is a paper too
        if paper_ev is None:
            rest.append((a, ev, title_of(ev, a["item_id"] is not None)))
            continue
        if a["item_id"] is not None:
            if a["item_id"] in shown:
                continue
            shown.add(a["item_id"])
        title = title_of(paper_ev, a["item_id"] is not None)
        excerpt = str(paper_ev.get("excerpt") or "")
        paper = Paper(a["id"], paper_ev["id"], paper_ev["recipe"], title, paper_ev["url"],
                      pick_sentence(excerpt, cut=len(excerpt) >= EXCERPT_CHARS), group_of(title, excerpt))
        paper.also = [(s["source"], s["url"]) for s in sources if s["url"] != paper_ev["url"]]
        papers.append(paper)
    others: list[str] = []
    for a, ev, title in rest:
        if a["item_id"] is not None:
            if a["item_id"] in shown:
                continue  # the paper's lab post: named under the paper
            shown.add(a["item_id"])
        others.append(_bullet(title, a["recipe"], a["evidence_id"], ev["url"]))
    return papers, others


def query_of(title: str) -> str:
    return clean(title, MAX_QUERY)


def ask_eule(papers: list[Paper], eule: Lookup | None, clock: Callable[[], float], budget: float, max_asks: int) -> tuple[dict[int, list[str]], str]:
    """({alert id: ["note title (cite)", ...]}, the closing line). One budget for all questions; the first failure ends the asking."""
    if not papers:
        return {}, "Eule: nothing to check (no papers this week)"
    if eule is None:
        return {}, "Eule: not checked (not connected)"
    started = clock()
    found: dict[int, list[str]] = {}
    asked, reason = 0, ""
    targets = papers[:max_asks]
    for p in targets:
        left = budget - (clock() - started)
        if left <= 0:
            reason = "out of time"
            break
        query = query_of(p.title)
        if not query:
            asked += 1
            continue
        try:
            rows = eule(query, left)
        except EuleError as e:
            reason = clean(e, 80)
            break
        asked += 1
        lines = []
        for title, cite in rows:
            t, c = clean(title, 100), clean(cite, 60)
            if t:
                lines.append(f"{t} ({c})" if c else t)
        if lines:
            found[p.alert_id] = lines[:MAX_LINKS]
    if reason and asked == 0:
        return {}, f"Eule: not checked ({reason})"
    if reason:
        return found, f"Eule: checked {asked} of {len(papers)} papers ({reason})"
    if len(targets) < len(papers):
        return found, f"Eule: checked {asked} of {len(papers)} papers (at most {max_asks} are asked)"
    return found, f"Eule: checked {asked} of {len(papers)} papers"


def build_digest(store: Store, now: datetime, eule: Lookup | None = None, *, clock: Callable[[], float] = time.monotonic,
                 budget: float = EULE_BUDGET, max_asks: int = MAX_ASKS) -> str:
    start, end = week_window(now)
    papers, others = collect(store, start, end)
    notes, eule_line = ask_eule(papers, eule, clock, budget, max_asks)
    lines = [f"# Lantern digest {brief_date(now)}", "", f"Week: {start.astimezone().date().isoformat()} to {brief_date(now)}", ""]
    for group in GROUPS:
        mine = [p for p in papers if p.group == group]
        if not mine:
            continue
        lines += [f"## {group}"]
        for p in mine:
            lines.append(_bullet(p.title, p.recipe, p.evidence_id, p.url))
            for source, url in p.also[:MAX_ALSO]:
                link = _link(url)
                lines.append(f"  Also in {clean(source, 40) or 'another source'}{' <' + link + '>' if link else ''}")
            if p.sentence:
                lines.append(f"  Abstract: {p.sentence}")
            if notes.get(p.alert_id):
                lines.append("  Your work: " + "; ".join(notes[p.alert_id]))
        lines.append("")
    if not papers:
        lines += ["No papers matched your topics this week.", ""]
    if others:
        lines += ["## Also this week", *others, ""]
    lines += [eule_line, "", f"Window: {iso(start)} to {iso(end)}"]
    return "\n".join(lines) + "\n"


def write_digest(store: Store, now: datetime, folder: Path, eule: Lookup | None = None, **kw) -> Path:
    """Write `<folder>/<date>.md` whole or not at all; a rerun for the same date replaces it."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{brief_date(now)}.md"
    text = build_digest(store, now, eule, **kw)  # the questions to Eule are over before the file is touched
    fd, tmp = tempfile.mkstemp(prefix=".digest-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target
