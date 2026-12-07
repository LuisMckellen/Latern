"""Helpers for CLI tests: LANTERN_HOME with recipe files, an Env on the stub world, output captured."""
from __future__ import annotations

import io
from pathlib import Path

import yaml
from kit.fetch_kit import BLOG
from kit.mowe_stubs import World

from lantern.cli import Env, main
from lantern.config import home
from lantern.mowe import Mowe


def write_recipe(name: str, *, host: str = BLOG, path: str = "/feed.xml", every: str = "1h", priority: int = 5, file: str | None = None) -> Path:
    folder = home() / "recipes"
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"name": name, "source": {"type": "rss", "url": f"https://{host}{path}"}, "every": every, "when": "changed", "priority": priority, "allow": [host]}
    p = folder / (file or f"{name}.yaml")
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return p


def env_for(w: World, **kw) -> tuple[Env, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    env = Env(mowe=lambda store: Mowe(store, **w.kwargs), now=w.clock.now, sleep=w.clock.sleep, out=out, err=err, **kw)
    return env, out, err


def cli(w: World, *argv: str, **kw) -> tuple[int, str, str]:
    env, out, err = env_for(w, **kw)
    code = main(list(argv), env)
    return code, out.getvalue(), err.getvalue()
