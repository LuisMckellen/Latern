"""When recipes run and which of their findings become alerts. Pure parts first (`due`, `pick`), then `tick` (one pass over what is due) and `watch` (ticks on a timer).

Rules: a recipe runs when `every` has passed since its newest row; at most DAILY_CAP alerts a day are queued for push, ranked by priority x newness;
the rest are kept as `more` for the brief, never dropped. The clock is always passed in, so a test drives a whole day with fake ticks."""
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from .fetchers.run import Candidate, RunResult, run_recipe
from .recipes import Recipe
from .seen import ItemIndex
from .store import Store, StoreError, iso

log = logging.getLogger("lantern.scheduler")

DAILY_CAP = 3
TICK_SECONDS = 60.0
NEW_ITEM, KNOWN_ITEM = 2, 1  # newness: a thing seen for the first time beats one a second source repeats


@dataclass(frozen=True)
class Ranked:
    candidate: Candidate
    recipe: str
    priority: int
    newness: int

    @property
    def score(self) -> int:
        return self.priority * self.newness


@dataclass
class TickResult:
    ran: list[tuple[str, str, str | None]] = field(default_factory=list)  # (recipe, status, code)
    queued: list[int] = field(default_factory=list)  # alert ids kept for push
    more: list[int] = field(default_factory=list)  # alert ids over the cap, for the brief
    errors: list[str] = field(default_factory=list)
    pushed: list[str] = field(default_factory=list)  # lines about the push after the tick (filled in by the command, not by `tick`)


def parse_time(text: str) -> datetime | None:
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    except (ValueError, TypeError):
        return None


def day_bounds(now: datetime) -> tuple[str, str]:
    """[start, end) of the local calendar day holding `now`, as row-format UTC strings. Local, so the cap resets at the owner's midnight."""
    local = now.astimezone()
    start = datetime.combine(local.date(), datetime.min.time())
    end = datetime.combine(local.date() + timedelta(days=1), datetime.min.time())
    return iso(start.astimezone()), iso(end.astimezone())


def due(recipes: Sequence[Recipe], last_runs: dict[str, str], now: datetime) -> list[Recipe]:
    """Recipes whose `every` has passed since their newest row. Never run, or an unreadable time: due. A row dated in the future (the clock went back)
    waits, but never longer than one `every`."""
    out: list[Recipe] = []
    for r in recipes:
        last = parse_time(last_runs.get(r.name, ""))
        if last is None:
            out.append(r)
            continue
        age = (now - last).total_seconds()
        if age >= r.every_seconds or -age > r.every_seconds:
            out.append(r)
    return out


def pick(ranked: Sequence[Ranked], already_today: int, cap: int = DAILY_CAP) -> tuple[list[Ranked], list[Ranked]]:
    """(queued, more). Best score first, ties by the older evidence id; `already_today` alerts of this day use up room first."""
    order = sorted(ranked, key=lambda x: (-x.score, x.candidate.evidence_id))
    room = max(cap - max(already_today, 0), 0)
    return order[:room], order[room:]


def _newness(store: Store, c: Candidate) -> int:
    if c.item_id is None:
        return NEW_ITEM
    return NEW_ITEM if len(store.item_sources(c.item_id)) <= 1 else KNOWN_ITEM


def _run_one(rec: Recipe, store: Store, mowe, index: ItemIndex, config: dict, now: datetime, out: TickResult) -> RunResult | None:
    try:
        res = run_recipe(rec, store=store, mowe=mowe, index=index, config=config, now=now)
    except Exception as e:  # one broken recipe must not stop the others; the failure becomes a visible no-data row so `every` still applies
        kind = type(e).__name__
        log.exception("recipe %s failed", rec.name)
        out.errors.append(f"{rec.name}: {kind}")
        if not isinstance(e, StoreError):
            try:
                store.add_evidence(rec.name, "recipe:" + rec.name, None, f"internal_error: {kind}", time=iso(now))
            except StoreError:
                pass
        return None
    out.ran.append((rec.name, res.status, res.code))
    return res


def tick(recipes: Sequence[Recipe], *, store: Store, mowe, index: ItemIndex, config: dict, now: datetime,
         cap: int = DAILY_CAP, force: bool = False) -> TickResult:
    """Run what is due (or all of `recipes` with `force`), turn the findings into alerts under the day's cap."""
    out = TickResult()
    store.sync_recipes(recipes)
    ranked: list[Ranked] = []
    seen_items: set[int] = set()  # items a live (not snoozed) recipe has claimed this tick
    seen_muted: set[int] = set()  # the same for snoozed recipes: their muted rows never take an item from a live recipe
    snoozed_early = store.muted_recipes(now)
    for rec in (list(recipes) if force else due(recipes, store.last_run_times(), now)):
        res = _run_one(rec, store, mowe, index, config, now, out)
        if res is None:
            continue
        for c in res.fired:
            if c.item_id is not None:
                claimed = seen_muted if rec.name in snoozed_early else seen_items
                if store.item_has_alert(c.item_id) or c.item_id in claimed:
                    continue  # the same item through a second source is one alert, not two
                claimed.add(c.item_id)
            ranked.append(Ranked(c, rec.name, rec.priority, _newness(store, c)))
    start, end = day_bounds(now)
    stamp = iso(now)
    with store.write_lock():  # count and fill in one transaction: `watch` and `lantern run` together cannot both take the last room
        snoozed = store.muted_recipes(now)  # a recipe snoozed within 7 days still records its findings, but they are never pushed and take no room
        for r in [x for x in ranked if x.recipe in snoozed]:
            store.add_alert(r.recipe, r.candidate.evidence_id, status="muted", item_id=r.candidate.item_id, time=stamp)
        ranked = [x for x in ranked if x.recipe not in snoozed]
        queued, more = pick(ranked, store.count_alerts(start, end), cap)
        for r in queued:
            out.queued.append(store.add_alert(r.recipe, r.candidate.evidence_id, status="new", item_id=r.candidate.item_id, time=stamp))
        for r in more:
            out.more.append(store.add_alert(r.recipe, r.candidate.evidence_id, status="more", item_id=r.candidate.item_id, time=stamp))
    return out


def watch(step: Callable[[datetime], object], *, now: Callable[[], datetime], sleep: Callable[[float], None], should_stop: Callable[[], bool],
          seconds: float = TICK_SECONDS) -> int:
    """Call `step(now())` every `seconds` until `should_stop()`. A failing step is logged and the loop goes on. Returns the number of steps."""
    n = 0
    while not should_stop():
        try:
            step(now())
        except Exception:
            log.exception("tick failed")
        n += 1
        if should_stop():
            break
        sleep(seconds)
    return n
