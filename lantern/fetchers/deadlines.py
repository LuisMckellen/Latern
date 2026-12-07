"""A `deadlines` source: a list the owner writes in the recipe (name, date, optional link). No network. Every tick the dates are compared with today
(the LOCAL calendar day, as the daily cap is), and the rule decides which are close enough: `days_until(value) < 31 and days_until(value) > -1`.
A deadline alerts once per (name, date): a date moved later is a new deadline, by design."""
from dataclasses import dataclass
from datetime import date, datetime

from .noise import tidy

MAX_ITEMS = 50
MAX_NAME = 100
MAX_URL = 2048
_ITEM_KEYS = ("name", "date", "url")


@dataclass(frozen=True)
class Deadline:
    name: str
    day: date
    url: str

    @property
    def key(self) -> str:
        """What makes this deadline the same one next time (the evidence row's value)."""
        return f"{self.name} ({self.day.isoformat()})"


def _day(raw: object) -> date | None:
    if not isinstance(raw, str) or len(raw) != 10:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def check_items(source: dict) -> str | None:
    items = source.get("items")
    if "items" not in source or items is None:
        return "source.items: required for a deadlines source (a list; may be empty)"
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        return f"source.items: must be a list of at most {MAX_ITEMS} deadlines"
    seen: set[tuple[str, str]] = set()
    for i, it in enumerate(items):
        where = f"source.items[{i}]"
        if not isinstance(it, dict):
            return f"{where}: must be a mapping with name, date and an optional url"
        for k in it:
            if k not in _ITEM_KEYS:
                return f"{where}.{k}: not a setting of a deadline (known: {', '.join(_ITEM_KEYS)})"
        name = it.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME or tidy(name, MAX_NAME + 1) != name.strip():
            return f"{where}.name: must be one line of text, 1 to {MAX_NAME} characters"
        if _day(it.get("date")) is None:
            return f"{where}.date: must be a real date written YYYY-MM-DD (in quotes)"
        url = it.get("url")
        if url is not None and (not isinstance(url, str) or len(url) > MAX_URL or not url.startswith(("https://", "http://")) or tidy(url, MAX_URL + 1) != url):
            return f"{where}.url: must be an http(s) link of at most {MAX_URL} characters"
        key = (name.strip(), str(it["date"]))
        if key in seen:
            return f"{where}: duplicate deadline {name.strip()!r} on {it['date']}"
        seen.add(key)
    return None


def deadlines_of(source: dict) -> list[Deadline]:
    """The deadlines of a checked source."""
    out = []
    for it in source.get("items") or []:
        day = _day(it.get("date"))
        if day is not None:
            out.append(Deadline(str(it["name"]).strip(), day, str(it.get("url") or "")))
    return out


def today_local(now: datetime) -> date:
    """The local calendar day of `now` (an aware clock; a naive one is taken as local already)."""
    return now.astimezone().date() if now.tzinfo else now.date()


def closes_in(days: int) -> str:
    if days == 0:
        return "closes today"
    return f"closes in {days} day" + ("" if days == 1 else "s")
