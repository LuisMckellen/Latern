"""`lantern report`: how the last 7 local days went, from the store alone (no model, nothing is written).

It answers four questions: how many alerts there were and how many were pushed (the promise is at most 21 pushes a week), how many of them were backed by a
stored value (evidence coverage), what you said about them (one reaction per alert: useful, not, snooze, ignored, missed), and how sure the precision is.
Precision is useful / (useful + not); with few ratings the Wilson 95 % interval says how little that number proves. A reaction counts in the week of the alert
it answers, so a late tap on an old alert moves that old week, not this one. Recipe names come from files and from the store, so they are cleaned like a title."""
from datetime import datetime
from math import sqrt

from .brief import clean
from .digest import week_window
from .store import ACTIONS, STATUSES, Store, iso

PUSH_LIMIT = 21  # alerts pushed to the phone in one week, at most (3 a day)
Z95 = 1.959964
NAME_CHARS = 60
COLUMNS = ("alerts", "pushed", "useful", "not", "snooze", "ignored", "missed")


def wilson(k: int, n: int) -> tuple[float, float] | None:
    """The Wilson 95 % interval for k of n; None when n is 0 (nothing to say); a count that cannot be raises ValueError."""
    if n < 0 or k < 0 or k > n:
        raise ValueError(f"{k} of {n} is not a count")
    if n == 0:
        return None
    p, z2 = k / n, Z95 * Z95
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = Z95 * sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    lo = 0.0 if k == 0 else max(0.0, centre - half)
    hi = 1.0 if k == n else min(1.0, centre + half)
    return lo, hi


def percent(value: float) -> str:
    return f"{int(value * 100 + 0.5)} %"


def share(part: int, whole: int) -> str:
    """`part` of `whole` as whole percent, rounded half up; 100 % only when it is all of it (199 of 200 is 99 %, never 100)."""
    if part >= whole:
        return "100 %"
    return f"{min(int(part * 100 / whole + 0.5), 99)} %"


def precision_text(useful: int, not_useful: int) -> str:
    n = useful + not_useful
    interval = wilson(useful, n)
    if interval is None:
        return "no ratings yet"
    return f"{share(useful, n)} ({useful} of {n}; 95 % interval {percent(interval[0])[:-2]}–{percent(interval[1])})"


def pushes_line(pushed: int) -> str:
    return f"Pushes this week: {pushed} of at most {PUSH_LIMIT}: {'ok' if pushed <= PUSH_LIMIT else 'OVER'}"


def _name(recipe: object) -> str:
    return clean(recipe, NAME_CHARS).replace("|", "/")


def build_report(store: Store, end: datetime) -> str:
    start, stop = week_window(end)
    rows = store.report_rows(iso(start), iso(stop))
    per: dict[str, dict[str, int]] = {name: dict.fromkeys(COLUMNS, 0) for name in map(_name, store.recipe_names())}
    status = dict.fromkeys(STATUSES, 0)
    covered = 0
    for r in rows:
        c = per.setdefault(_name(r["recipe"]), dict.fromkeys(COLUMNS, 0))
        c["alerts"] += 1
        status[r["status"]] += 1
        covered += r["covered"]
        if r["status"] == "pushed":
            c["pushed"] += 1
        if r["reaction"] in ACTIONS:  # the column of each action has the action's name
            c[r["reaction"]] += 1
    total = len(rows)
    missed = sum(c["missed"] for c in per.values())
    lines = [f"# Lantern report {start.astimezone().date().isoformat()} to {end.astimezone().date().isoformat()}", "",
             pushes_line(status["pushed"]),
             f"Alerts: {total} (pushed {status['pushed']}, waiting {status['new']}, more {status['more']}, maybe {status['maybe']}, muted {status['muted']})",
             f"Evidence coverage: {covered} of {total} alerts ({share(covered, total)})" if total else "Evidence coverage: no alerts this week",
             f"Misses: {missed}", "",
             "| recipe | " + " | ".join(COLUMNS) + " | precision |", "|--" + "|--" * (len(COLUMNS) + 1) + "|"]
    for name in sorted(per):
        c = per[name]
        lines.append(f"| {name} | " + " | ".join(str(c[k]) for k in COLUMNS) + f" | {precision_text(c['useful'], c['not'])} |")
    return "\n".join(lines) + "\n"
