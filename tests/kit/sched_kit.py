"""Helpers for the scheduler, brief, API and CLI tests: a feed built from titles, a world with a ticking clock, a pinned time zone."""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from kit.fetch_kit import BLOG, XML, recipe, serve, world
from kit.mowe_stubs import World

from lantern.config import load_config
from lantern.recipes import Recipe
from lantern.scheduler import TickResult, tick
from lantern.seen import ItemIndex

FEED_PATH = "/feed.xml"


def feed(*titles: str, host: str = BLOG) -> str:
    items = "".join(f"<item><title>{t}</title><link>https://{host}/p/{abs(hash(t)) % 10**8}-{i}</link><guid>g-{t}</guid><description>About {t}.</description></item>"
                    for i, t in enumerate(titles))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title><link>https://{host}/</link>{items}</channel></rss>'


def rss_recipe(name: str, *, host: str = BLOG, path: str = FEED_PATH, every: str = "1h", priority: int = 5, when: str = "changed") -> Recipe:
    return recipe({"type": "rss", "url": f"https://{host}{path}"}, name=name, allow=(host,), when=when, priority=priority, every=every)


def set_feed(w: World, titles: tuple[str, ...], *, host: str = BLOG, path: str = FEED_PATH) -> None:
    serve(w, host, path, feed(*titles, host=host), XML)


def do_tick(w: World, recipes: list[Recipe], tmp_path: Path, **kw: Any) -> TickResult:
    return tick(recipes, store=w.store, mowe=w.mowe, index=ItemIndex(w.store), config=load_config(tmp_path), now=w.clock.now(), **kw)


def pin_tz(name: str):
    """Context for a test: the local time zone set to `name`, restored after."""
    import contextlib
    import os

    @contextlib.contextmanager
    def cm():
        old = os.environ.get("TZ")
        os.environ["TZ"] = name
        time.tzset()
        try:
            yield
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()
    return cm()


@pytest.fixture
def utc():
    """The local time zone pinned to UTC, so a 'local day' in a test is a fixed day."""
    with pin_tz("UTC"):
        yield


def at(text: str) -> datetime:
    from datetime import UTC
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


__all__ = ["BLOG", "at", "do_tick", "feed", "pin_tz", "rss_recipe", "set_feed", "utc", "world"]
