"""The morning brief: a Markdown file of what Lantern found in the last 24 hours. Every bullet carries `[ev:N]`, the evidence row that backs it (No evidence, no claim).
Titles come from outside, so they are flattened to one line and cannot carry an `[ev:N]` of their own."""
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from .store import Store, iso

WINDOW = timedelta(hours=24)
TITLE_CHARS = 140
LIMIT = 1000
_WS = re.compile(r"[\s\x00-\x1f\x7f  ]+")
_EV = re.compile(r"\[\s*ev\s*:", re.I)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def clean(text: object, limit: int = TITLE_CHARS) -> str:
    """One line, no control characters, no way to forge a `[ev:N]` marker, no markdown link that could hide a target."""
    t = _WS.sub(" ", str(text or "")).strip()
    while _EV.search(t):  # one pass can leave a marker behind (`[ev::1]`), so go on until none is left
        t = _EV.sub("(ev ", t)
    t = t.replace("](", "] (").replace("<", "\u2039").replace(">", "\u203a")  # no tag, no autolink: the one `<url>` of a bullet is added after `clean`
    return t[: limit - 1] + "…" if len(t) > limit else t


def title_of(row: dict, item_row: bool) -> str:
    """A feed item's title is the row value; a page change has the diff in its excerpt, so its first changed line stands in."""
    if item_row and row.get("value"):
        return clean(row["value"])
    for line in str(row.get("excerpt") or "").splitlines():
        line = line.strip().lstrip("+-").strip()
        if line:
            return clean(line)
    return clean(row.get("value") or row.get("url") or "(untitled)")


def _link(url: object) -> str:
    u = str(url or "")
    return u if re.match(r"^https?://[^\s<>()\[\]]+$", u) else ""


def _bullet(text: str, recipe: str, evidence_id: int, url: object = "") -> str:
    link = _link(url)
    return f"- {text} ({clean(recipe, 60)}){' <' + link + '>' if link else ''} [ev:{evidence_id}]"


def brief_date(now: datetime) -> str:
    return now.astimezone().date().isoformat()


def build_brief(store: Store, now: datetime) -> str:
    start, end = iso(now - WINDOW), iso(now)
    lines = [f"# Lantern brief {brief_date(now)}", ""]
    queued: list[str] = []
    more: list[str] = []
    for a in reversed(store.list_alerts(since=start, until=end, limit=LIMIT)):
        if a["status"] == "muted":
            continue
        ev = store.get_evidence(a["evidence_id"])
        if ev is None:
            continue  # cannot happen (foreign key); but a line without a row is never written
        line = _bullet(title_of(dict(ev), a["item_id"] is not None), a["recipe"], a["evidence_id"], ev["url"])
        (queued if a["status"] in ("new", "pushed") else more).append(line)
    failing = [_bullet(clean(f"{r['excerpt']}"), r["recipe"], r["id"]) for r in store.failing_rows(start, end)]
    for heading, body in (("Alerts", queued), ("Also found", more), ("No data", failing)):
        if body:
            lines += [f"## {heading}", *body, ""]
    if not (queued or more or failing):
        lines += ["Nothing new in the last 24 hours.", ""]
    lines.append(f"Window: {start} to {end}")
    return "\n".join(lines) + "\n"


def write_brief(store: Store, now: datetime, folder: Path) -> Path:
    """Write `<folder>/<date>.md` whole or not at all; a rerun for the same date replaces it."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{brief_date(now)}.md"
    fd, tmp = tempfile.mkstemp(prefix=".brief-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(build_brief(store, now))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


def valid_date(text: str) -> bool:
    if not _DATE.match(text):
        return False
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return True
