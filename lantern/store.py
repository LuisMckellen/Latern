"""SQLite store: recipes, evidence (append-only), alerts, reactions, items. The path is injected; the schema is made once in one transaction.

No INSERT OR REPLACE anywhere: a second reaction is refused (the first good one counts), evidence is never rewritten.
"""
import contextlib
import hashlib
import json
import logging
import os
import sqlite3
import stat
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .tokens import new_nonce

SCHEMA_VERSION = 2
ACTIONS = ("useful", "not", "snooze", "ignored", "missed")
STATUSES = ("new", "pushed", "more", "maybe", "muted")

SCHEMA = """
create table if not exists recipes (
  name text primary key, source text not null, every_seconds integer not null, rule text not null, priority integer not null, loaded text not null);
create table if not exists evidence (
  id integer primary key autoincrement, recipe text not null, time text not null, url text not null, value text, excerpt text not null default '',
  hash text not null, screened text not null default 'unscreened');
create trigger if not exists evidence_no_update before update on evidence begin select raise(abort, 'evidence is append-only'); end;
create trigger if not exists evidence_no_delete before delete on evidence begin select raise(abort, 'evidence is append-only'); end;
create table if not exists pages (evidence_id integer primary key references evidence(id), body text not null);
create trigger if not exists pages_no_update before update on pages begin select raise(abort, 'pages are append-only'); end;
create trigger if not exists pages_no_delete before delete on pages begin select raise(abort, 'pages are append-only'); end;
create table if not exists items (id integer primary key autoincrement, title text not null, created text not null);
create table if not exists item_ids (key text primary key, item_id integer not null references items(id));
create table if not exists item_sources (
  item_id integer not null references items(id), evidence_id integer not null references evidence(id), url text not null, source text not null default '',
  unique (item_id, url));
create table if not exists alerts (
  id integer primary key autoincrement, recipe text not null, evidence_id integer not null references evidence(id), item_id integer references items(id),
  created text not null, status text not null default 'new' check (status in ('new','pushed','more','maybe','muted')), nonce text);
create table if not exists reactions (
  id integer primary key autoincrement, alert_id integer not null unique references alerts(id),
  action text not null check (action in ('useful','not','snooze','ignored','missed')), time text not null);
"""


log = logging.getLogger("lantern.store")


class StoreError(Exception):
    pass


def _tighten(path: Path) -> None:
    """An existing database that others can read (an older 0644 file) holds the reaction nonces: make it, and any -wal/-shm left beside it, the owner's alone.
    One log line says what changed; a file that cannot be changed is logged and still opened (refusing would lock the owner out of their own data)."""
    try:
        old = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return
    if not old & 0o077:
        return
    try:
        for side in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            if side is not path and side.is_symlink():
                continue  # a planted link would send the chmod to some other file of the owner's
            if side.exists():
                os.chmod(side, 0o600)
    except OSError as e:
        log.warning("database %s is open to others (%04o) and could not be set to 0600: %s", path, old, e)
        return
    log.warning("database %s was open to others (%04o); set to 0600", path, old)


def iso(moment: datetime) -> str:
    """The one time format of every row (UTC, fixed width, so rows sort and compare as text)."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def now_iso() -> str:
    return iso(datetime.now(UTC))


class Store:
    def __init__(self, path):
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.path.is_dir():
                raise StoreError(f"database path {self.path} is a folder")
            if not self.path.exists():  # the nonces live here: a new database is the owner's alone (sqlite gives -wal and -shm the same mode)
                with contextlib.suppress(FileExistsError):
                    os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0), 0o600))
            else:
                _tighten(self.path)
            self.con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            self.con.row_factory = sqlite3.Row
            self.con.execute("pragma busy_timeout=30000")
            self.con.execute("pragma foreign_keys=on")
            self._wal()
            self._migrate()
        except StoreError:
            raise
        except (OSError, sqlite3.Error) as e:
            raise StoreError(f"cannot open database {self.path}: {e}") from None

    def _wal(self) -> None:
        """Switching a fresh file to WAL does not wait on the busy timeout when other processes open it at the same moment: retry for up to 30 s."""
        deadline = time.monotonic() + 30
        while True:
            try:
                self.con.execute("pragma journal_mode=wal")
                return
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) or time.monotonic() > deadline:
                    raise
                time.sleep(0.01)

    def _migrate(self) -> None:
        if self.con.execute("pragma user_version").fetchone()[0] >= SCHEMA_VERSION:
            return  # current: no write lock, so opening a store never waits for a writer (the API opens one per request)
        self.con.execute("begin immediate")
        try:
            if self.con.execute("pragma user_version").fetchone()[0] < SCHEMA_VERSION:
                for stmt in _split(SCHEMA):
                    self.con.execute(stmt)
                self.con.execute(f"pragma user_version={SCHEMA_VERSION}")
            self.con.execute("commit")
        except BaseException:
            self.con.execute("rollback")
            raise

    def close(self) -> None:
        self.con.close()

    def _run(self, sql: str, args=()):
        try:
            return self.con.execute(sql, args)
        except sqlite3.IntegrityError as e:
            raise StoreError(str(e)) from None
        except sqlite3.DatabaseError as e:
            raise StoreError(str(e)) from None

    def raw_execute(self, sql: str, args=()):
        """For tests and maintenance only: runs one statement and turns SQLite errors into StoreError."""
        return self._run(sql, args)

    # ---- recipes ----
    def sync_recipes(self, recipes) -> None:
        self.con.execute("begin immediate")
        try:
            have = {r[0] for r in self.con.execute("select name from recipes")}
            for r in recipes:
                row = (json.dumps(r.source, sort_keys=True), r.every_seconds, r.when, r.priority, now_iso(), r.name)
                if r.name in have:
                    self.con.execute("update recipes set source=?, every_seconds=?, rule=?, priority=?, loaded=? where name=?", row)
                else:
                    self.con.execute("insert into recipes (source, every_seconds, rule, priority, loaded, name) values (?,?,?,?,?,?)", row)
            self.con.execute("commit")
        except BaseException:
            self.con.execute("rollback")
            raise

    def forget_recipes_not_in(self, names) -> None:
        """Drop the recipe rows of files that are gone (the evidence stays: it is append-only), so `/status` stops listing them."""
        keep = set(names)
        for (name,) in list(self.con.execute("select name from recipes")):
            if name not in keep:
                self._run("delete from recipes where name=?", (name,))

    def recipe_names(self) -> list[str]:
        return [r[0] for r in self.con.execute("select name from recipes order by name")]

    def recipe_source_types(self) -> dict[str, str]:
        """recipe name -> the `type` of its source (arxiv, rss, ...); a row whose source cannot be read gives ''."""
        out: dict[str, str] = {}
        for name, source in self.con.execute("select name, source from recipes"):
            try:
                kind = json.loads(source).get("type", "")
            except (ValueError, AttributeError):
                kind = ""
            out[name] = kind if isinstance(kind, str) else ""
        return out

    # ---- evidence ----
    def add_evidence(self, recipe: str, url: str, value, excerpt: str = "", time: str | None = None) -> int:
        digest = hashlib.sha256(json.dumps([url, value, excerpt], ensure_ascii=False).encode()).hexdigest()
        cur = self._run("insert into evidence (recipe, time, url, value, excerpt, hash) values (?,?,?,?,?,?)",
                        (recipe, time or now_iso(), url, None if value is None else str(value), excerpt, digest))
        return int(cur.lastrowid or 0)

    def add_page_evidence(self, recipe: str, url: str, body: str, excerpt: str = "", time: str | None = None) -> int:
        """One successful fetch: the evidence row (value 'fetched') and its page text, written together or not at all."""
        digest = hashlib.sha256(json.dumps([url, "fetched", excerpt, body], ensure_ascii=False).encode()).hexdigest()
        try:
            self.con.execute("begin immediate")
        except sqlite3.DatabaseError as e:
            raise StoreError(str(e)) from None
        try:
            cur = self.con.execute("insert into evidence (recipe, time, url, value, excerpt, hash) values (?,?,?,?,?,?)",
                                   (recipe, time or now_iso(), url, "fetched", excerpt, digest))
            evidence_id = int(cur.lastrowid or 0)
            self.con.execute("insert into pages (evidence_id, body) values (?,?)", (evidence_id, body))
            self.con.execute("commit")
            return evidence_id
        except sqlite3.DatabaseError as e:
            self.con.execute("rollback")
            raise StoreError(str(e)) from None
        except BaseException:
            self.con.execute("rollback")
            raise

    def get_page_body(self, evidence_id: int) -> str | None:
        row = self.con.execute("select body from pages where evidence_id=?", (evidence_id,)).fetchone()
        return None if row is None else str(row[0])

    def recent_pages(self, recipe: str, url: str, before_id: int, limit: int = 20) -> list[dict]:
        """The latest earlier fetches of one source, newest first: {id, time, body}. Only rows that have a page; a refusal or a derived row has none."""
        rows = self.con.execute("select e.id, e.time, p.body from evidence e join pages p on p.evidence_id = e.id "
                                "where e.recipe=? and e.url=? and e.id<? order by e.id desc limit ?", (recipe, url, before_id, max(int(limit), 0)))
        return [{"id": r[0], "time": r[1], "body": r[2]} for r in rows]

    def rows_after(self, recipe: str, url: str | None, after_id: int, limit: int = 1) -> list[int]:
        """Ids of rows of one recipe written after `after_id` (any kind: fetch, derived or refusal). `url` narrows it to one source url; None means any url of the recipe."""
        sql, args = "select id from evidence where recipe=? and id>?", [recipe, after_id]
        if url is not None:
            sql, args = sql + " and url=?", [*args, url]
        return [r[0] for r in self.con.execute(sql + " order by id limit ?", (*args, max(int(limit), 0)))]

    def get_evidence(self, evidence_id: int) -> dict | None:
        row = self.con.execute("select * from evidence where id=?", (evidence_id,)).fetchone()
        return dict(row) if row else None

    def all_evidence_ids(self) -> list[int]:
        return [r[0] for r in self.con.execute("select id from evidence order by id")]

    def table_count(self, table: str) -> int:
        if table not in {"recipes", "evidence", "items", "item_ids", "item_sources", "alerts", "reactions", "pages"}:
            raise StoreError(f"unknown table {table!r}")
        return int(self.con.execute(f"select count(*) from {table}").fetchone()[0])

    # ---- alerts and reactions ----
    def add_alert(self, recipe: str, evidence_id: int, nonce: str | None = None, status: str = "new", item_id: int | None = None,
                  time: str | None = None) -> int:
        if status not in STATUSES:
            raise StoreError(f"unknown alert status {status!r}")
        cur = self._run("insert into alerts (recipe, evidence_id, item_id, created, status, nonce) values (?,?,?,?,?,?)",
                        (recipe, evidence_id, item_id, time or now_iso(), status, nonce))
        return int(cur.lastrowid or 0)

    @contextlib.contextmanager
    def write_lock(self):
        """One write transaction around a read-then-write step (another process cannot slip in between); committed on exit, rolled back on an error."""
        try:
            self.con.execute("begin immediate")
        except sqlite3.DatabaseError as e:
            raise StoreError(str(e)) from None
        try:
            yield
        except BaseException:
            self.con.execute("rollback")
            raise
        else:
            self.con.execute("commit")

    def last_run_times(self) -> dict[str, str]:
        """Newest row time per recipe. Every run leaves a row (a fetch, a change, a refusal or a no-data row), so this is the last run."""
        return {r[0]: r[1] for r in self.con.execute("select recipe, max(time) from evidence group by recipe")}

    def has_evidence_value(self, recipe: str, value: str) -> bool:
        """Whether this recipe already wrote a row with exactly this value (what a deadline's one-time alert is keyed on)."""
        return self.con.execute("select 1 from evidence where recipe=? and value=? limit 1", (recipe, value)).fetchone() is not None

    def newest_evidence(self, recipe: str) -> dict | None:
        row = self.con.execute("select * from evidence where recipe=? order by id desc limit 1", (recipe,)).fetchone()
        return dict(row) if row else None

    def count_alerts(self, start: str, end: str, statuses: tuple[str, ...] = ("new", "pushed")) -> int:
        """Alerts created in [start, end) (iso strings) with one of the statuses: what the daily cap counts."""
        marks = ",".join("?" for _ in statuses)
        row = self.con.execute(f"select count(*) from alerts where created>=? and created<? and status in ({marks})", (start, end, *statuses)).fetchone()
        return int(row[0])

    def item_has_alert(self, item_id: int) -> bool:
        """Whether the owner was (or will be) shown the item: a muted row (a snoozed recipe's) does not count, another recipe may still push it."""
        return self.con.execute("select 1 from alerts where item_id=? and status != 'muted' limit 1", (item_id,)).fetchone() is not None

    def list_alerts(self, since: str | None = None, status: str | None = None, limit: int = 100, until: str | None = None) -> list[dict]:
        """Newest first; `since` and `until` bound `created` (both inclusive); never the nonce (it is the secret of the reply token)."""
        sql, args = "select id, recipe, evidence_id, item_id, created, status from alerts where 1=1", []
        if since is not None:
            sql, args = sql + " and created>=?", [*args, since]
        if until is not None:
            sql, args = sql + " and created<=?", [*args, until]
        if status is not None:
            sql, args = sql + " and status=?", [*args, status]
        return [dict(r) for r in self.con.execute(sql + " order by id desc limit ?", (*args, max(int(limit), 0)))]

    def failing_rows(self, start: str, end: str) -> list[dict]:
        """For each recipe whose newest row up to `end` is a no-data row dated in [start, end]: that row. A recipe that had read fine again by `end` is not failing."""
        rows = self.con.execute("select e.* from evidence e where e.value is null and e.time>=? and e.time<=? "
                                "and e.id=(select max(id) from evidence where recipe=e.recipe and time<=?) order by e.id", (start, end, end))
        return [dict(r) for r in rows]

    def failing_now(self) -> list[dict]:
        """For each recipe whose newest evidence row is a no-data row: that row, oldest first (what `GET /status` shows as failing)."""
        rows = self.con.execute("select e.* from evidence e where e.value is null and e.recipe in (select name from recipes) "
                                "and e.id=(select max(id) from evidence where recipe=e.recipe) order by e.id")
        return [dict(r) for r in rows]

    def report_rows(self, start: str, end: str) -> list[dict]:
        """One row per alert created in [start, end): its recipe and status, whether the evidence row it points at holds a value, and the one reaction (or None)."""
        rows = self.con.execute("select a.id, a.recipe, a.status, a.created, (e.value is not null and e.value != '') as covered, r.action as reaction "
                                "from alerts a left join evidence e on e.id=a.evidence_id left join reactions r on r.alert_id=a.id "
                                "where a.created>=? and a.created<? order by a.id", (start, end))
        return [{**dict(r), "covered": bool(r["covered"])} for r in rows]

    def get_alert(self, alert_id: int) -> dict | None:
        row = self.con.execute("select * from alerts where id=?", (alert_id,)).fetchone()
        return dict(row) if row else None

    def add_reaction(self, alert_id: int, action: str, time: str | None = None) -> bool:
        """True when this reaction counted; False when the alert already has one (the first good one counts)."""
        if action not in ACTIONS:
            raise StoreError(f"unknown action {action!r}")
        if self.get_alert(alert_id) is None:
            raise StoreError(f"no alert {alert_id}")
        try:
            self.con.execute("insert into reactions (alert_id, action, time) values (?,?,?)", (alert_id, action, time or now_iso()))
        except sqlite3.IntegrityError:
            return False
        return True

    def get_reaction(self, alert_id: int) -> dict | None:
        row = self.con.execute("select * from reactions where alert_id=?", (alert_id,)).fetchone()
        return dict(row) if row else None

    # ---- slice 5: nonces, pushes, snooze ----
    def get_nonce(self, alert_id: int) -> str | None:
        row = self.con.execute("select nonce from alerts where id=?", (alert_id,)).fetchone()
        return row[0] if row else None

    def ensure_nonce(self, alert_id: int) -> str | None:
        """The alert's nonce, made on first use (one statement, so two callers cannot make two). None for an unknown alert or one that already has a reaction (spent)."""
        self._run("update alerts set nonce=? where id=? and nonce is null and not exists (select 1 from reactions where alert_id=?)",
                  (new_nonce(), alert_id, alert_id))
        if self.get_reaction(alert_id) is not None:
            return None
        return self.get_nonce(alert_id)

    def spend_nonce(self, alert_id: int) -> None:
        """The nonce is used up: no token for this alert can verify again."""
        self._run("update alerts set nonce=null where id=?", (alert_id,))

    def _move_status(self, alert_id: int, new: str) -> bool:
        return self._run("update alerts set status=? where id=? and status='new'", (new, alert_id)).rowcount > 0

    def mark_pushed(self, alert_id: int) -> bool:
        return self._move_status(alert_id, "pushed")

    def mark_muted(self, alert_id: int) -> bool:
        return self._move_status(alert_id, "muted")

    def pending_pushes(self, start: str, end: str) -> list[dict]:
        """Alerts still `new` that were made in [start, end), oldest first. Never the nonce."""
        rows = self.con.execute("select id, recipe, evidence_id, item_id, created from alerts where status='new' and created>=? and created<? order by id",
                                (start, end))
        return [dict(r) for r in rows]

    def muted_recipes(self, now: datetime, days: int = 7) -> set[str]:
        """Recipes with a snooze reaction in the last `days` days. Derived from the reactions, so there is nothing to un-snooze and no extra table."""
        since = iso(now - timedelta(days=days))
        rows = self.con.execute("select distinct a.recipe from reactions r join alerts a on a.id=r.alert_id where r.action='snooze' and r.time>=?", (since,))
        return {r[0] for r in rows}

    # ---- items ----
    def add_item(self, title: str, ids=()) -> int:
        self.con.execute("begin immediate")
        try:
            cur = self.con.execute("insert into items (title, created) values (?,?)", (title, now_iso()))
            item_id = int(cur.lastrowid or 0)
            for key in ids:
                self.con.execute("insert into item_ids (key, item_id) values (?,?)", (key, item_id))
            self.con.execute("commit")
            return item_id
        except sqlite3.IntegrityError as e:
            self.con.execute("rollback")
            raise StoreError(str(e)) from None
        except BaseException:
            self.con.execute("rollback")
            raise

    def add_item_ids(self, item_id: int, ids) -> None:
        for key in ids:
            owner = self.item_id_for_key(key)
            if owner is None:
                self._run("insert into item_ids (key, item_id) values (?,?)", (key, item_id))

    def item_id_for_key(self, key: str) -> int | None:
        row = self.con.execute("select item_id from item_ids where key=?", (key,)).fetchone()
        return None if row is None else int(row[0])

    def add_item_source(self, item_id: int, evidence_id: int, url: str, source: str = "") -> bool:
        """True when this url is a new source of the item."""
        try:
            self.con.execute("insert into item_sources (item_id, evidence_id, url, source) values (?,?,?,?)", (item_id, evidence_id, url, source))
        except sqlite3.IntegrityError as e:
            if "UNIQUE" in str(e):
                return False
            raise StoreError(str(e)) from None
        return True

    def item_sources(self, item_id: int) -> list[dict]:
        return [dict(r) for r in self.con.execute("select * from item_sources where item_id=? order by rowid", (item_id,))]

    def all_items(self) -> list[dict]:
        ids: dict[int, list[str]] = {}
        for r in self.con.execute("select key, item_id from item_ids"):
            ids.setdefault(r["item_id"], []).append(r["key"])
        return [{"id": r["id"], "title": r["title"], "ids": ids.get(r["id"], [])} for r in self.con.execute("select id, title from items order by id")]


def _split(script: str) -> list[str]:
    """Split the schema into statements (triggers hold `;` inside begin ... end)."""
    out, cur, in_trigger = [], [], False
    for line in script.strip().splitlines():
        cur.append(line)
        low = line.strip().lower()
        if low.startswith("create trigger"):
            in_trigger = True
        done = low.endswith("end;") if in_trigger else low.endswith(";")
        if done:
            out.append("\n".join(cur))
            cur, in_trigger = [], False
    return out
