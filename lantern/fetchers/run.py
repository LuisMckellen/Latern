"""One run of one recipe: fetch (Möwe for the network, the local readers for a file or a command), pull out items, compare with the last good run, write the
evidence rows, and say which new things the recipe's rule fires on. Every verdict leaves a row; a change leaves exactly one derived row per change."""
import hashlib
import os
import shlex
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from ..mowe.errors import MoweError
from ..recipes import Recipe
from ..rules import RuleContext, evaluate
from ..seen import ItemIndex
from ..store import Store, iso
from .base import Entry, NoData
from .audit import claims_of, find_readme, unbacked
from .deadlines import closes_in, deadlines_of, today_local
from .diff import diff, render, snapshot
from .feeds import parse_feed
from .github import parse_github
from .listing import parse_listing
from .local import DEFAULT_TIMEOUT, read_file, run_command
from .noise import shown
from .source import check_fields, source_url
from .webpage import extract, extract_links

LOOKBACK = 20  # how many earlier pages are tried for a baseline; more failed runs in a row than this make the next good run a new baseline
FEEDS = ("rss", "arxiv", "github_releases", "github_tags", "huggingface")
LOCAL = ("file", "command")
EXCERPT_CHARS = 300


@dataclass
class Candidate:
    """A change the rule fired on. `evidence_id` is the derived row that backs it."""
    evidence_id: int
    text: str
    url: str
    title: str = ""
    item_id: int | None = None  # the seen-before item this change belongs to (feeds only); an item that already has an alert gets no second one


@dataclass
class RunResult:
    status: str  # baseline | unchanged | cached | changed | new | nodata
    rows: list[int] = field(default_factory=list)  # evidence ids this run touched; the last is the derived or no-data row when there is one
    fired: list[Candidate] = field(default_factory=list)
    code: str | None = None
    detail: str = ""


def _digest(items: list[str]) -> str:
    return hashlib.sha256("\n".join(items).encode()).hexdigest()[:16]


def _stamp(now: datetime | None) -> str | None:
    """The time written on a row: the scheduler's clock when it gives one (so a fake clock stays consistent with Möwe's rows), else the store's own."""
    return iso(now) if now else None


def _nodata(store: Store, rec: Recipe, url: str, e: NoData, rows: list[int], now: datetime | None = None) -> RunResult:
    rows.append(store.add_evidence(rec.name, url, None, f"{e.code}: {e.detail}"[:EXCERPT_CHARS], time=_stamp(now)))
    return RunResult("nodata", rows, [], e.code, e.detail)


def _fires(rec: Recipe, ctx: RuleContext) -> bool:
    return evaluate(rec.rule, ctx)


def _already_handled(store: Store, rec: Recipe, url: str | None, fetch_id: int) -> bool:
    """Möwe's page cache can hand back the fetch an earlier run already used; a row written after it means it was handled. A page source writes on its own url; a feed writes on each entry's url, so it passes None (any url of the recipe)."""
    return bool(store.rows_after(rec.name, url, fetch_id, limit=1))


def _page_change(store: Store, rec: Recipe, url: str, fetch_id: int, items: list[str], baseline: tuple[list[str], str] | None, rows: list[int],
                 now: datetime | None) -> RunResult:
    if baseline is None:
        return RunResult("baseline", rows)
    old, old_time = baseline
    added, removed = diff(old, items)
    if not added and not removed:
        return RunResult("unchanged", rows)
    digest = _digest(items)
    derived = store.add_evidence(rec.name, url, digest, render([shown(a) for a in added], [shown(r) for r in removed]), time=_stamp(now))
    rows.append(derived)
    text = "\n".join(shown(a) for a in added)
    ctx = RuleContext(value=digest, text=text, last={"value": _digest(old), "hash": _digest(old), "time": old_time}, seen_before=False)
    if now:
        ctx.now = now
    fired = [Candidate(derived, text, url)] if _fires(rec, ctx) else []
    return RunResult("changed", rows, fired)


def _page_items(rec: Recipe, store: Store, index: ItemIndex, url: str, fetch_id: int, items: list[str], links: dict[str, str],
                baseline: tuple[list[str], str] | None, rows: list[int], now: datetime | None) -> RunResult:
    """A page of posts (`index: true`): every line is an item. The first run only learns the lines; later, each NEW line gets its own row (value = the line,
    like a feed title), its own link and a place in the seen index, so a post and its paper are one item. A line that went away is not news."""
    if baseline is None:
        for line in items:
            index.observe(shown(line), links.get(line) or url, fetch_id, shown(line), rec.name)
        return RunResult("baseline", rows)
    old, old_time = baseline
    added, _gone = diff(old, items)
    if not added:
        return RunResult("unchanged", rows)
    fired: list[Candidate] = []
    for line in added:
        title, link = shown(line), links.get(line) or url
        derived = store.add_evidence(rec.name, link, title, f"+ {title}"[:EXCERPT_CHARS], time=_stamp(now))
        rows.append(derived)
        seen = index.lookup(title, link, title) is not None  # asked before this line is recorded, or it would always be seen
        item_id = index.observe(title, link, derived, title, rec.name).item_id
        ctx = RuleContext(value=title, text=title, last={"value": "", "hash": "", "time": old_time}, seen_before=seen)
        if now:
            ctx.now = now
        if _fires(rec, ctx):
            fired.append(Candidate(derived, title, link, title, item_id))
    return RunResult("changed", rows, fired)


def _baseline_items(store: Store, rec: Recipe, url: str, fetch_id: int, read) -> tuple[list[str], str] | None:
    """The newest earlier page of this source that still reads, recomputed from its stored text (nothing but the page is stored)."""
    for page in store.recent_pages(rec.name, url, fetch_id, LOOKBACK):
        try:
            return read(page["body"]), page["time"]
        except NoData:
            continue
    return None


def _run_page(rec: Recipe, store: Store, mowe, index: ItemIndex, now: datetime | None) -> RunResult:
    src = rec.source
    url = str(src["url"])
    rows: list[int] = []
    try:
        fetch_id = mowe.fetch(rec.name, url, rec.allow)
    except MoweError as e:
        return RunResult("nodata", [e.evidence_id] if e.evidence_id else [], [], e.code, e.detail)
    rows.append(fetch_id)
    items_mode = bool(src.get("index", False))
    if _already_handled(store, rec, None if items_mode else url, fetch_id):  # item rows sit on each post's own link, so any url of the recipe counts
        return RunResult("cached", rows)
    body = store.get_page_body(fetch_id) or ""
    keep = bool(src.get("keep_dates", False))

    def read(text: str) -> list[str]:
        return extract(text, str(src["selector"]), keep)

    try:
        items = read(body)
        links = extract_links(body, str(src["selector"]), url, keep) if items_mode else {}
    except NoData as e:
        return _nodata(store, rec, url, e, rows, now)
    if items_mode:
        return _page_items(rec, store, index, url, fetch_id, items, links, _baseline_items(store, rec, url, fetch_id, read), rows, now)
    return _page_change(store, rec, url, fetch_id, items, _baseline_items(store, rec, url, fetch_id, read), rows, now)


def _local(rec: Recipe, config: dict) -> tuple[str, str]:
    """(url used on the rows, text read). Raises NoData."""
    src = rec.source
    if src["type"] == "file":
        path = os.path.expanduser(str(src["path"]))
        url = ("file://" if os.path.isabs(path) else "file:") + quote(path)
        return url, read_file(str(src["path"]), config.get("file_roots") or [])
    argv = [str(a) for a in src["argv"]]
    return "command:" + shlex.join(argv), run_command(argv, config.get("commands") or [], timeout=float(config.get("command_timeout", DEFAULT_TIMEOUT)))


def _run_local(rec: Recipe, store: Store, config: dict, now: datetime | None) -> RunResult:
    url = "local:" + rec.name
    try:
        url, text = _local(rec, config)
    except NoData as e:
        return _nodata(store, rec, url, e, [], now)
    # Own files and commands keep their dates: a date edited in your own notes is a real change.
    def read(t: str) -> list[str]:
        return snapshot(t.splitlines(), keep_dates=True)

    fetch_id = store.add_page_evidence(rec.name, url, text, text[:EXCERPT_CHARS], time=_stamp(now))
    baseline = None
    pages = store.recent_pages(rec.name, url, fetch_id, 1)
    if pages:
        baseline = (read(pages[0]["body"]), pages[0]["time"])
    return _page_change(store, rec, url, fetch_id, read(text), baseline, [fetch_id], now)


def _entry_text(e: Entry) -> str:
    return f"{e.title}. {e.text}" if e.text else e.title


def _parse_entries(src: dict, body: str) -> list[Entry]:
    kind = src.get("type")
    if kind == "huggingface":
        return parse_listing(body, src)
    return parse_github(body, src) if kind in ("github_releases", "github_tags") else parse_feed(body)


def _run_feed(rec: Recipe, store: Store, mowe, index: ItemIndex, now: datetime | None) -> RunResult:
    src = rec.source
    url = source_url(src)
    listing = src.get("type") == "huggingface"  # one entry per model file: kept out of the seen index, whose near-name merging would fold Q4_K_M into Q5_K_M
    rows: list[int] = []
    try:
        fetch_id = mowe.fetch(rec.name, url, rec.allow)
    except MoweError as e:
        return RunResult("nodata", [e.evidence_id] if e.evidence_id else [], [], e.code, e.detail)
    rows.append(fetch_id)
    if _already_handled(store, rec, None, fetch_id):
        return RunResult("cached", rows)
    try:
        entries = _parse_entries(src, store.get_page_body(fetch_id) or "")
    except NoData as e:
        return _nodata(store, rec, url, e, rows, now)
    known: set[str] | None = None
    last_time = ""
    for page in store.recent_pages(rec.name, url, fetch_id, LOOKBACK):
        try:
            known = {e.key for e in _parse_entries(src, page["body"])}
            last_time = page["time"]
            break
        except NoData as e:
            if listing and e.code == "no_gguf":  # a repo followed before its files landed: the run that sees the first ones has news
                known, last_time = set(), page["time"]
                break
            continue
    if known is None:
        for e in entries:  # the first run only learns what is there; nothing in it is news
            if not listing:
                index.observe(e.title, e.url or url, fetch_id, _entry_text(e), rec.name)
        return RunResult("baseline", rows)
    new = [e for e in entries if e.key not in known]
    if not new:
        return RunResult("unchanged", rows)
    fired: list[Candidate] = []
    for e in new:
        link = e.url or url
        text = _entry_text(e)
        excerpt = f"{e.title}\n{e.text}" if listing else e.text  # no item row to take a title from: the brief reads the first line of the excerpt
        derived = store.add_evidence(rec.name, link, e.title, excerpt[:EXCERPT_CHARS], time=_stamp(now))
        rows.append(derived)
        seen, item_id = False, None
        if not listing:
            seen = index.lookup(e.title, link, text) is not None  # asked before this entry is recorded, or it would always be seen
            item_id = index.observe(e.title, link, derived, text, rec.name).item_id
        ctx = RuleContext(value=e.title, text=text, last={"value": "", "hash": "", "time": last_time}, seen_before=seen, size_gb=e.size_gb)
        if now:
            ctx.now = now
        if _fires(rec, ctx):
            fired.append(Candidate(derived, text, link, e.title, item_id))
    return RunResult("new", rows, fired)


def _run_deadlines(rec: Recipe, store: Store, now: datetime | None) -> RunResult:
    """No network: the owner's list is compared with today's LOCAL date on every run. A deadline the rule fires on and that has no row yet (same name and
    date) gets one row and one candidate; a moved date is a new deadline. Every run ends with a 'checked' row, so `every` spaces the runs."""
    clock = now or datetime.now(UTC)
    today = today_local(clock)
    local_now = clock.astimezone()  # the rule counts days on the local calendar
    rows: list[int] = []
    fired: list[Candidate] = []
    items = deadlines_of(rec.source)
    for d in items:
        left = (d.day - today).days
        title = f"Deadline: {d.name} {closes_in(left)}"
        ctx = RuleContext(value=d.day.isoformat(), text=title, last=None, seen_before=False, now=local_now)
        if not _fires(rec, ctx) or store.has_evidence_value(rec.name, d.key):
            continue
        derived = store.add_evidence(rec.name, d.url or "deadlines:" + rec.name, d.key, title, time=_stamp(now))
        rows.append(derived)
        fired.append(Candidate(derived, title, d.url, title))
    rows.append(store.add_evidence(rec.name, "deadlines:" + rec.name, "checked", f"{len(items)} deadlines checked", time=_stamp(now)))
    return RunResult("new" if fired else "unchanged", rows, fired)


def audit_findings(folder: str):
    """(README name, the claims in it with no results file next to them) for a folder; NoData when there is no README that can be read."""
    name, text = find_readme(Path(folder))
    return name, unbacked(claims_of(text), Path(folder))


def _run_audit(rec: Recipe, store: Store, now: datetime | None) -> RunResult:
    """No network: the folder's README is read and every number with no results file is a finding. A finding alerts once (same claim, same folder); the
    rule still decides, with `seen_before` meaning "this claim already has a row"."""
    folder = str(rec.source["folder"])
    url = "audit:" + rec.name
    try:
        name, found = audit_findings(folder)
    except NoData as e:
        return _nodata(store, rec, url, e, [], now)
    rows: list[int] = []
    fired: list[Candidate] = []
    for c in found:
        key = f"{folder}|{c.key}"
        title = f"README claim with no results file: {c.number} (line {c.line_no}) - {c.text}"[:EXCERPT_CHARS]
        seen = store.has_evidence_value(rec.name, key)
        if not _fires(rec, RuleContext(value=key, text=title, last=None, seen_before=seen)) or seen:
            continue
        derived = store.add_evidence(rec.name, url, key, title, time=_stamp(now))
        rows.append(derived)
        fired.append(Candidate(derived, title, "", title))
    rows.append(store.add_evidence(rec.name, url, "checked", f"{name}: {len(found)} claim(s) with no results file", time=_stamp(now)))
    return RunResult("new" if fired else "unchanged", rows, fired)


def run_recipe(rec: Recipe, *, store: Store, mowe, index: ItemIndex, config: dict, now: datetime | None = None) -> RunResult:
    """Run one recipe once. Never raises for a bad source or a bad fetch (that is a no-data row); a StoreError is the store's and propagates."""
    kind = rec.source.get("type")
    problem = check_fields(rec.source) if kind in (*FEEDS, *LOCAL, "webpage", "deadlines", "readme_audit") else f"source.type: unknown type {kind!r}"
    if problem:
        return _nodata(store, rec, "recipe:" + rec.name, NoData("bad_source", problem), [], now)
    if kind in LOCAL:
        return _run_local(rec, store, config, now)
    if kind == "webpage":
        return _run_page(rec, store, mowe, index, now)
    if kind == "deadlines":
        return _run_deadlines(rec, store, now)
    if kind == "readme_audit":
        return _run_audit(rec, store, now)
    return _run_feed(rec, store, mowe, index, now)


__all__ = ["Candidate", "RunResult", "run_recipe"]
