"""The `lantern` command: run (one pass), watch (passes on a timer), serve (the read-only API), brief (write the morning file),
audit (the numbers in a project's README that have no results file),
digest (the Monday file: the week's papers by group, with your Eule notes beside them),
report (how the last 7 days went, printed).

Everything that touches the world comes in through `Env`, so tests run the whole command with a stub Möwe, a fake clock and no socket.
The hub pusher is part of `Env` too, and its default is "no push": only the real command (`main` without an Env) wires the hub, so a test can never reach port 8100."""
import argparse
import json
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TextIO

from . import api, config
from .brief import valid_date, write_brief
from .digest import write_digest
from .eule import Lookup, eule_client
from .mowe import Mowe
from .fetchers.base import NoData
from .mowe.net import http_transport, system_resolver
from .push import HubPusher, Pusher, push_pending
from .fetchers.run import audit_findings
from .report import build_report
from .recipes import Recipe, load_recipe_text, load_recipes
from .scheduler import TICK_SECONDS, TickResult, tick, watch
from .seen import ItemIndex
from .store import Store, StoreError
from .tokens import KeyFileError, load_or_create_key

OK, FAILED, USAGE = 0, 1, 2


def _real_mowe(store: Store) -> Mowe:
    return Mowe(store, transport=http_transport, resolver=system_resolver)


def _real_serve(app, port: int) -> None:
    server = api.make_server(app, port)
    server.run()


@dataclass
class Env:
    """What the command needs from outside. The defaults are the real thing."""
    mowe: Callable[[Store], Mowe] = _real_mowe
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    sleep: Callable[[float], None] | None = None  # None: the real wait, which a signal ends at once
    serve: Callable[..., None] = _real_serve
    should_stop: Callable[[], bool] | None = None
    pusher: Callable[[], Pusher] | None = None  # None: no push (the tests' default); the real command passes HubPusher
    eule: Callable[[int], Lookup] | None = None  # port -> a read-only Eule lookup; None: the digest says "Eule: not checked" (the tests' default, so none reaches port 8600)
    monotonic: Callable[[], float] = time.monotonic  # the digest's 3 s Eule budget is measured on this
    out: TextIO = field(default_factory=lambda: sys.stdout)
    err: TextIO = field(default_factory=lambda: sys.stderr)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lantern", description="Watch a few sources and keep the evidence.")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="one pass: the recipes that are due, or the named ones now")
    r.add_argument("names", nargs="*", help="recipe names; named recipes run even if not due")
    sub.add_parser("watch", help="run a pass every minute until stopped")
    s = sub.add_parser("serve", help=f"the read-only API on 127.0.0.1:{api.DEFAULT_PORT}")
    s.add_argument("--port", type=int, default=api.DEFAULT_PORT)
    b = sub.add_parser("brief", help="write the brief for the last 24 hours")
    b.add_argument("--date", help="YYYY-MM-DD: the brief that ends at the end of that local day")
    d = sub.add_parser("digest", help="write the Monday digest for the last 7 days")
    d.add_argument("--date", help="YYYY-MM-DD: the digest of the 7 local days ending that day")
    rp = sub.add_parser("report", help="how the last 7 days went: pushes against 21, misses, evidence coverage, precision with its interval, reactions per recipe")
    rp.add_argument("--date", help="YYYY-MM-DD: the 7 local days ending that day")
    a = sub.add_parser("audit", help="list the numbers in a project's README that have no results file next to them")
    a.add_argument("folders", nargs="+", help="project folders; each needs a README")
    return p


def _load(env: Env, folder: Path, told: set[str] | None = None) -> tuple[list[Recipe], int]:
    """(recipes that load, how many files were refused). Each refused file is named on stderr and skipped; with `told`, a file already named is not named again."""
    recipes, errors = load_recipes(config.recipes_dir(folder), strict=True)
    for name, why in sorted(errors.items()):
        if told is None or name not in told:
            print(f"recipe file {name} skipped: {why}", file=env.err)
        if told is not None:
            told.add(name)
    return recipes, len(errors)


def _print_tick(env: Env, res: TickResult) -> None:
    for name, status, code in res.ran:
        print(f"{name}: {status}{' (' + code + ')' if code else ''}", file=env.out)
    for line in res.errors:
        print(f"error: {line}", file=env.err)
    print(f"alerts: {len(res.queued)} queued, {len(res.more)} more", file=env.out)
    for line in res.pushed:
        print(line, file=env.out)


def _push(env: Env, store: Store, key: bytes | None, now: datetime) -> list[str]:
    """Push today's alerts to the hub. A hub that is down is not an error: the alerts stay `new` and the next pass (or the brief) has them. Lines to print."""
    if env.pusher is None or key is None:
        return []
    res = push_pending(store, env.pusher(), key, now)
    lines = []
    if res.sent or res.muted:
        lines.append(f"push: {len(res.sent)} sent, {len(res.muted)} muted (snoozed)")
    if res.kept:
        lines.append(f"push: the hub did not take {len(res.kept)} alert(s); kept for the next pass and the brief")
    return lines


def _pass(env: Env, folder: Path, names: Sequence[str] = (), *, store: Store | None = None, mowe: Mowe | None = None,
          told: set[str] | None = None, key: bytes | None = None) -> tuple[int, TickResult | None]:
    """One pass. `watch` hands in its one Store and one Möwe (so the rate limit and the cache last across passes) and the set of files already named."""
    recipes, bad_files = _load(env, folder, told)
    if names:
        known = {r.name for r in recipes}
        missing = [n for n in names if n not in known]
        if missing:
            print("no such recipe: " + ", ".join(missing), file=env.err)
            return USAGE, None
        recipes = [r for r in recipes if r.name in set(names)]
    cfg = config.load_config(folder)
    now = env.now()  # one reading for the whole pass: a pass that crosses midnight still pushes the alerts it made
    own = store is None
    store = store or Store(config.db_path(folder))
    try:
        res = tick(recipes, store=store, mowe=mowe or env.mowe(store), index=ItemIndex(store, cfg["seen_title_threshold"]), config=cfg, now=now,
                   force=bool(names))
        if not names and not bad_files:  # a whole pass over a folder that loaded cleanly knows every recipe there is: a deleted file's row goes
            store.forget_recipes_not_in([r.name for r in recipes] + [AUDIT_RECIPE])
        try:
            res.pushed = _push(env, store, key, now)
        except StoreError as e:  # the alerts are saved; the pass still says what it did, and says the push did not run
            res.errors.append(f"push: {e}")
    finally:
        if own:
            store.close()
    return (FAILED if res.errors or bad_files else OK), res


AUDIT_RECIPE = "readme-audit"


def _yaml_text(value: str) -> str:
    """A double-quoted YAML scalar. JSON quoting keeps an emoji as itself, but YAML folds a bare U+0085 (and the line separators) into a space or a break:
    those three are written as escapes, so the folder that is audited is the one that was named."""
    return json.dumps(value, ensure_ascii=False).replace("\x85", "\\x85").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _audit(env: Env, folders: Sequence[str], home: Path) -> int:
    """Print every claim with no results file, per folder. The recipe `readme-audit` records each one and queues an alert for the new ones (a pass
    that follows pushes it); a folder that cannot be audited is named on stderr and the others still run. Nothing in a folder is written."""
    paths = [Path(f).expanduser().resolve() for f in folders]
    bad = [str(p) for p in paths if not p.is_dir()]
    if bad:
        print("not a folder: " + ", ".join(bad), file=env.err)
        return USAGE
    cfg = config.load_config(home)
    now = env.now()
    store = Store(config.db_path(home))
    code = OK
    try:
        mowe = env.mowe(store)
        for path in paths:
            rec = load_recipe_text(
                f"name: {AUDIT_RECIPE}\nsource: {{type: readme_audit, folder: {_yaml_text(str(path))}}}\nevery: 1d\nwhen: not seen_before\npriority: 3\njudge: null\n",
                strict=True)
            res = tick([rec], store=store, mowe=mowe, index=ItemIndex(store, cfg["seen_title_threshold"]), config=cfg, now=now, force=True)
            try:
                name, found = audit_findings(str(path))
            except NoData as e:
                print(f"error: {path}: {e.code}{': ' + e.detail if e.detail else ''}", file=env.err)
                code = FAILED
                continue
            for line in res.errors:
                print(f"error: {line}", file=env.err)
            new = len(res.queued) + len(res.more)
            print(f"{path}: {name}", file=env.out)
            for c in found:
                print(f"  {c.number} (line {c.line_no}): {c.text}", file=env.out)
            print(f"  {len(found)} claim(s) with no results file, {new} new", file=env.out)
            if res.errors:
                code = FAILED
    finally:
        store.close()
    return code


def _end_of_day(text: str) -> datetime:
    """The last instant of local day `text`, as UTC."""
    day = datetime.strptime(text, "%Y-%m-%d")
    return (day + timedelta(days=1) - timedelta(microseconds=1)).astimezone().astimezone(UTC)


def main(argv: Sequence[str] | None = None, env: Env | None = None) -> int:
    env = env or Env(pusher=HubPusher, eule=eule_client)
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        return USAGE if e.code else OK
    folder = config.home()
    try:
        if args.command == "run":
            code, res = _pass(env, folder, args.names, key=_key(env, folder))
            if res is not None:
                _print_tick(env, res)
            return code
        if args.command == "audit":
            return _audit(env, args.folders, folder)
        if args.command == "watch":
            return _watch(env, folder)
        if args.command == "serve":
            if not 1 <= args.port <= 65535:
                print("--port must be from 1 to 65535", file=env.err)
                return USAGE
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            Store(config.db_path(folder)).close()  # makes the store if it is not there yet, so the API has something to open
            key = load_or_create_key(folder)
            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=env.err)
            env.serve(api.create_app(config.db_path(folder), key=key), args.port)
            return OK
        if args.date is not None and not valid_date(args.date):
            print("--date must look like 2031-01-02", file=env.err)
            return USAGE
        if args.command == "digest":
            return _digest(env, folder, args.date)
        if args.command == "report":
            store = Store(config.db_path(folder))
            try:
                print(build_report(store, _end_of_day(args.date) if args.date else env.now()), end="", file=env.out)
            finally:
                store.close()
            return OK
        store = Store(config.db_path(folder))
        try:
            path = write_brief(store, _end_of_day(args.date) if args.date else env.now(), config.briefs_dir(folder))
        finally:
            store.close()
        print(path, file=env.out)
        return OK
    except (config.ConfigError, StoreError, KeyFileError, OSError) as e:
        print(f"lantern: {e}", file=env.err)
        return FAILED


def _digest(env: Env, folder: Path, date: str | None) -> int:
    cfg = config.load_config(folder)
    lookup = env.eule(cfg["eule_port"]) if env.eule is not None else None
    store = Store(config.db_path(folder))
    try:
        path = write_digest(store, _end_of_day(date) if date else env.now(), config.digests_dir(folder), lookup, clock=env.monotonic)
    finally:
        store.close()
    print(path, file=env.out)
    return OK


def _key(env: Env, folder: Path) -> bytes | None:
    """The reply key, made on first use; only when pushing is wired (a command with no pusher has no use for one)."""
    return load_or_create_key(folder) if env.pusher is not None else None


def _watch(env: Env, folder: Path) -> int:
    stop_event = threading.Event()
    previous = {}
    if env.should_stop is None:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: stop_event.set())
    should_stop = env.should_stop or stop_event.is_set
    told: set[str] = set()
    key = _key(env, folder)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=env.err)
    store = Store(config.db_path(folder))
    try:
        mowe = env.mowe(store)

        def step(_now: datetime) -> None:
            _, res = _pass(env, folder, store=store, mowe=mowe, told=told, key=key)
            if res is not None and (res.ran or res.errors or res.queued or res.more or res.pushed):  # a minute with nothing due says nothing
                _print_tick(env, res)

        def wait(seconds: float) -> None:
            stop_event.wait(seconds)  # ends at once when a signal sets the event

        watch(step, now=env.now, sleep=env.sleep or wait, should_stop=should_stop, seconds=TICK_SECONDS)
    finally:
        store.close()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return OK


def entry() -> None:
    sys.exit(main())
