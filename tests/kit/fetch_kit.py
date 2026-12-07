"""Helpers for the fetcher tests: fixture files, recipes made the way a person writes them, a Möwe world with the page cache off."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from kit.mowe_stubs import World, make_world, ok
from lantern.recipes import Recipe, load_recipe_text

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "fetchers"
BLOG = "blog.example.org"
XML = "application/xml"
ATOM = "application/atom+xml"
HTML = "text/html; charset=utf-8"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def recipe(source: dict[str, Any], *, name: str = "watch", allow: tuple[str, ...] = (BLOG,), when: str = "changed", strict: bool = True,
           **extra: Any) -> Recipe:
    doc: dict[str, Any] = {"name": name, "source": source, "every": "1d", "when": when, **extra}
    if allow:
        doc["allow"] = list(allow)
    return load_recipe_text(yaml.safe_dump(doc), strict=strict)


def world(tmp_path: Path, **kw: Any) -> World:
    """A Möwe on stubs with the page cache off, so two runs in one test see two different bodies."""
    kw.setdefault("cache_ttl", 0)
    return make_world(tmp_path, **kw)


def serve(w: World, host: str, target: str, text: str, ctype: str = HTML) -> None:
    w.transport.on(host, target, ok(text, ctype))
