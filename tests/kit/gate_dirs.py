"""Checks the notes and hand-over folders in harness.toml the way the gate reads them (`[notes] dir`, `[handover] dir`, both relative to the
main checkout). Pure: takes the parsed toml and the main checkout's path, returns the resolved folders and every problem as a line."""
from __future__ import annotations

from pathlib import Path

SECTIONS = ("notes", "handover")


def gate_dirs(raw: dict, main_root: Path) -> tuple[dict[str, Path], list[str]]:
    """Resolved `{section: folder}` for each section that names one, and a problem line for each section that is missing, has no usable
    `dir`, or points at a folder that is not there. A missing section is a problem, never a silent skip."""
    found: dict[str, Path] = {}
    problems: list[str] = []
    for name in SECTIONS:
        section = raw.get(name)
        if not isinstance(section, dict):
            problems.append(f"[{name}] missing in harness.toml")
            continue
        d = section.get("dir")
        if not isinstance(d, str) or not d.strip():
            problems.append(f"[{name}] dir missing or empty")
            continue
        path = (main_root / d).resolve()
        found[name] = path
        if not path.is_dir():
            problems.append(f"[{name}] dir {d} is not a folder at {path}")
    return found, problems
