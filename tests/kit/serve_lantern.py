"""A Lantern stack for the journeys (`harness journeys`), on the fixture transport: no real site, no real hub, no real Eule.

    PYTHONPATH=.:tests .venv/bin/python -m kit.serve_lantern

Prints one JSON line {"control", "cookie"} once it answers, then serves until stdin closes (the journey run ends).
POST <control>/new gives {"url"} of a fresh Lantern (its own temp LANTERN_HOME with the shipped recipes, its own database, a fake clock and a
stub transport that answers only what a journey serves); POST <control>/close?url=<url> stops one. Everything is on 127.0.0.1 at free ports
(never 8100, 8500 or 8600), every temp folder is removed at the end.

The url serves the real API (`/alerts`, `/evidence/{id}`, `/status`, `/reactions`) and, for the journeys only, `/_fixture/*`:
    POST /_fixture/serve?recipe=NAME[&version=1|2][&file=NAME]  put a shipped recipe's fixture on its source url (`file` picks another fixture file)
    POST /_fixture/advance?seconds=N                            move the fake clock on
    POST /_fixture/recipe  {"name","url","allow"}               write a recipe file for an rss source (the allow list is the caller's)
    POST /_fixture/resolve?host=H&ip=I                          what the stub resolver answers for host H (a name that points at a private address)
    POST /_fixture/run?names=a,b                                `lantern run a b` with a recording hub pusher: {"code","out","err"}
    POST /_fixture/brief | /_fixture/digest[?eule=silent|answer]  the command, then the file it wrote: {"code","text","sections","abstract_lines","eule_line"}
    GET  /_fixture/pushed                                       what the recording pusher was handed: {"count","titles"}
    GET  /_fixture/twins                                        items with 2 or more sources: {"items","alerts","sources"}
    GET  /_fixture/connects?host=H                              how many requests the stub transport saw for host H
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

os.environ["TZ"] = "UTC"  # a "local day" in a journey is a fixed day
time.tzset()

import yaml
from kit.cli_kit import cli
from kit.mowe_stubs import World, make_world, ok
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from lantern import api, config
from lantern.eule import eule_client
from lantern.fetchers import source_url
from lantern.mowe.urlcheck import parse_url
from lantern.recipes import load_recipes
from lantern.store import Store
from lantern.tokens import load_or_create_key

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "recipes"
COOKIE = "unused-lantern-has-no-login"
FEEDS = {"deepmind": ("deepmind_v1.xml", "deepmind_v2.xml"), "openai": ("openai_v1.xml", "openai_v2.xml"),
         "paper-radar": ("radar_v1.atom", "radar_v2.atom"), "ai-security-news": ("security_v1.atom", "security_v2.atom"),
         "anthropic": ("anthropic_v1.html", "anthropic_v2.html")}
UPDATES = {"update-claude-code": ("anthropics/claude-code", "v2.0.60", "v2.0.61"), "update-llama-cpp": ("ggml-org/llama.cpp", "b7001", "b7040"),
           "update-rust": ("rust-lang/rust", "1.91.0", "1.92.0"), "update-python": ("python/cpython", "v3.14.1", "v3.14.2")}
CTYPES = {".xml": "application/xml", ".atom": "application/atom+xml", ".html": "text/html", ".json": "application/json"}
EULE_ROWS = {"rows": [{"title": "Notes on label models", "cite": "n:12"}]}


def fixture_text(recipe: str, version: int, file: str | None) -> tuple[str, str]:
    """(text, content type) of a shipped recipe's fixture. Hand-made files from tests/fixtures/recipes: none was recorded from a live site."""
    if file:
        name = Path(file).name  # a plain file name: never a path out of the fixture folder
        raw = (FIX / name).read_text(encoding="utf-8")
        return raw, CTYPES.get(Path(name).suffix, "text/plain")
    if recipe in UPDATES:
        repo, old, new = UPDATES[recipe]
        stem = "update_tags" if recipe == "update-python" else "update"  # python/cpython has tags, not releases
        raw = (FIX / f"{stem}_v{version}.json").read_text(encoding="utf-8")
        return raw.replace("{repo}", repo).replace("{tag_old}", old).replace("{tag_new}", new), CTYPES[".json"]
    if recipe == "model-releases":
        return (FIX / f"hf_v{version}.json").read_text(encoding="utf-8"), CTYPES[".json"]
    name = FEEDS[recipe][version - 1]
    return (FIX / name).read_text(encoding="utf-8"), CTYPES[Path(name).suffix]


class FakeEule:
    """A real socket on 127.0.0.1 standing in for Eule: answers the read-only lookup, or takes the connection and says nothing at all."""

    def __init__(self, silent: bool) -> None:
        self.silent = silent
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.held: list[socket.socket] = []
        self.stopping = False
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self) -> None:
        while not self.stopping:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            if self.silent:
                self.held.append(conn)  # never answered, never closed: the caller has to give up by itself
                continue
            with conn:
                conn.settimeout(2)
                with contextlib.suppress(OSError):
                    conn.recv(65536)
                    body = json.dumps(EULE_ROWS).encode()
                    conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)

    def stop(self) -> None:
        self.stopping = True
        with contextlib.suppress(OSError):
            self.sock.close()
        for c in self.held:
            with contextlib.suppress(OSError):
                c.close()


class Stack:
    def __init__(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lantern-journey-"))
        self.home = self.tmp / "home"
        (self.home / "recipes").mkdir(parents=True)
        for f in sorted((ROOT / "recipes").glob("*.yaml")):  # the recipes that ship, as they are
            shutil.copy(f, self.home / "recipes" / f.name)
        self.home.chmod(0o700)
        self.w: World = make_world(self.tmp, db="world.db")
        self.w.store.close()  # the passes open their own store
        self.pushed: list[dict] = []
        self.lock = threading.Lock()  # one pass at a time: the stub transport is not for two threads
        self.eule: FakeEule | None = None
        os.environ["LANTERN_HOME"] = str(self.home)  # one live stack at a time: the journey runner makes one per journey and closes it
        self.key = load_or_create_key(self.home)
        app = api.create_app(config.db_path(self.home), key=self.key, now=self.w.clock.now)
        app.router.routes.extend(self.routes())
        self.server = api.make_server(app, 0)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.02)  # sleep-ok: waits for the test server to bind
        self.port = self.server.servers[0].sockets[0].getsockname()[1]

    # ---- the fixture routes
    def routes(self) -> list[Route]:
        async def run_sync(fn, *a):
            return JSONResponse(await run_in_threadpool(fn, *a))

        async def serve(r: Request):
            return await run_sync(self.serve, r.query_params)

        async def advance(r: Request):
            return await run_sync(self.advance, r.query_params)

        async def recipe(r: Request):
            return await run_sync(self.recipe, await r.json())

        async def run(r: Request):
            return await run_sync(self.run, r.query_params)

        async def brief(r: Request):
            return await run_sync(self.command, "brief", r.query_params)

        async def digest(r: Request):
            return await run_sync(self.command, "digest", r.query_params)

        async def resolve(r: Request):
            return await run_sync(self.resolve, r.query_params)

        async def pushed(r: Request):
            return JSONResponse({"count": len(self.pushed), "titles": [p.get("title") for p in self.pushed]})

        async def twins(r: Request):
            return await run_sync(self.twins)

        async def connects(r: Request):
            host = r.query_params.get("host", "")
            return JSONResponse({"host": host, "requests": sum(1 for q in self.w.transport.requests if q.host == host)})

        return [Route("/_fixture/serve", serve, methods=["POST"]), Route("/_fixture/advance", advance, methods=["POST"]),
                Route("/_fixture/recipe", recipe, methods=["POST"]), Route("/_fixture/run", run, methods=["POST"]),
                Route("/_fixture/brief", brief, methods=["POST"]), Route("/_fixture/digest", digest, methods=["POST"]),
                Route("/_fixture/resolve", resolve, methods=["POST"]), Route("/_fixture/twins", twins, methods=["GET"]),
                Route("/_fixture/pushed", pushed, methods=["GET"]), Route("/_fixture/connects", connects, methods=["GET"])]

    def serve(self, q: Any) -> dict:
        name = q.get("recipe", "")
        recs, _ = load_recipes(self.home / "recipes", strict=True)
        rec = next((r for r in recs if r.name == name), None)
        if rec is None:
            return {"error": f"no recipe {name}"}
        text, ctype = fixture_text(name, int(q.get("version", "1")), q.get("file"))
        t = parse_url(source_url(rec.source))
        self.w.transport.on(t.host, t.target, ok(text, ctype))
        return {"served": name, "host": t.host, "target": t.target}

    def advance(self, q: Any) -> dict:
        self.w.clock.advance(float(q.get("seconds", "0")))
        return {"now": self.w.clock.now().isoformat()}

    def recipe(self, doc: dict) -> dict:
        body = {"name": doc["name"], "source": {"type": "rss", "url": doc["url"]}, "every": "1h", "when": "changed", "priority": 5, "allow": doc.get("allow", [])}
        (self.home / "recipes" / f"{doc['name']}.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")
        return {"written": doc["name"]}

    def resolve(self, q: Any) -> dict:
        self.w.resolver.set(q["host"], [q["ip"]])
        return {"host": q["host"], "ip": q["ip"]}

    def twins(self) -> dict:
        """Items that two sources reported (a lab post and its paper), and how many alerts those items have."""
        store = Store(config.db_path(self.home))
        try:
            alerts = store.list_alerts(limit=500)
            ids = {a["item_id"] for a in alerts if a["item_id"] is not None}
            many = {i: sorted(s["source"] for s in store.item_sources(i)) for i in ids}
            many = {i: srcs for i, srcs in many.items() if len(srcs) >= 2}
            return {"items": len(many), "alerts": sum(1 for a in alerts if a["item_id"] in many), "sources": next(iter(many.values()), [])}
        finally:
            store.close()

    def run(self, q: Any) -> dict:
        names = [n for n in q.get("names", "").split(",") if n]
        with self.lock:
            code, out, err = cli(self.w, "run", *names, pusher=lambda: self.pushed.append)
        return {"code": code, "out": out, "err": err}

    def command(self, which: str, q: Any) -> dict:
        kw: dict = {}
        mode = q.get("eule")
        if which == "digest" and mode:
            if self.eule:
                self.eule.stop()
            self.eule = FakeEule(silent=(mode == "silent"))
            (self.home / "config.yaml").write_text(yaml.safe_dump({"eule_port": self.eule.port}), encoding="utf-8")
            kw["eule"] = eule_client
        with self.lock:
            code, out, err = cli(self.w, which, **kw)
        lines = out.strip().splitlines()
        text = Path(lines[-1]).read_text(encoding="utf-8") if code == 0 and lines else ""
        sections: dict[str, int] = {}
        here = ""
        for line in text.splitlines():
            if line.startswith("## "):
                here = line[3:].strip()
                sections[here] = 0
            elif line.startswith("- ") and here:
                sections[here] += 1
        eule_line = next((x for x in text.splitlines() if x.startswith("Eule:")), "")
        return {"code": code, "text": text, "err": err, "sections": sections, "eule_line": eule_line,
                "abstract_lines": sum(1 for x in text.splitlines() if x.strip().startswith("Abstract:")),
                "eule_links": sum(1 for x in text.splitlines() if x.strip().startswith("Your work:"))}

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)
        if self.eule:
            self.eule.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class Stacks:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.live: dict[str, Stack] = {}

    def new(self) -> str:
        with self.lock:
            for url in list(self.live):
                self.close(url)  # one at a time: they share LANTERN_HOME in this process
            s = Stack()
            url = f"http://127.0.0.1:{s.port}/"
            self.live[url] = s
        return url

    def close(self, url: str) -> None:
        s = self.live.pop(url, None) or self.live.pop(url.rstrip("/") + "/", None)
        if s:
            s.close()

    def close_all(self) -> None:
        for url in list(self.live):
            self.close(url)


def main() -> int:
    stacks = Stacks()

    async def new(request: Request):
        return JSONResponse({"url": await run_in_threadpool(stacks.new)})

    async def close(request: Request):
        await run_in_threadpool(stacks.close, request.query_params.get("url", ""))
        return JSONResponse({})

    control = api.make_server(Starlette(routes=[Route("/new", new, methods=["POST"]), Route("/close", close, methods=["POST"])]), 0)
    thread = threading.Thread(target=control.run, daemon=True)
    thread.start()
    try:
        while not control.started:
            time.sleep(0.02)  # sleep-ok: waits for the test server to bind
        port = control.servers[0].sockets[0].getsockname()[1]
        print(json.dumps({"control": f"http://127.0.0.1:{port}", "cookie": COOKIE}), flush=True)
        sys.stdin.read()  # the journey run holds stdin open; EOF ends everything
    finally:
        control.should_exit = True
        stacks.close_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
