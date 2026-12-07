"""A page or file as a set of cleaned lines, and the one-line +/- difference between two of them."""
from collections.abc import Iterable

from .noise import clean_line

MAX_ITEMS = 200
MAX_DIFF_LINES = 50


def snapshot(lines: Iterable[object], keep_dates: bool = False) -> list[str]:
    """Cleaned, de-duplicated, sorted (so a reorder is no change). The first MAX_ITEMS distinct lines in page order are kept."""
    seen: dict[str, None] = {}
    for line in lines:
        cleaned = clean_line(line, keep_dates)
        if cleaned and cleaned not in seen:
            seen[cleaned] = None
            if len(seen) >= MAX_ITEMS:
                break
    return sorted(seen)


def diff(old: list[str], new: list[str]) -> tuple[list[str], list[str]]:
    """(added, removed), each sorted."""
    return sorted(set(new) - set(old)), sorted(set(old) - set(new))


def render(added: list[str], removed: list[str]) -> str:
    lines = [f"+ {a}" for a in added] + [f"- {r}" for r in removed]
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"… {len(lines) - MAX_DIFF_LINES} more"]
    return "\n".join(lines)
