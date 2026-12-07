"""Lantern's small config: `<home>/config.yaml`, every key optional. Home is `$LANTERN_HOME` or `~/.lantern`."""
import os
from pathlib import Path

from . import yamlsafe


class ConfigError(ValueError):
    pass


DEFAULTS: dict = {"seen_title_threshold": 0.9, "commands": [], "file_roots": None, "eule_port": 8600}  # file_roots None = only the Lantern home folder
MAX_COMMANDS = 50
MAX_ARGV = 20
MAX_ROOTS = 20


def home() -> Path:
    return Path(os.environ.get("LANTERN_HOME") or Path.home() / ".lantern")


def _commands(value: object) -> list[list[str]]:
    if not isinstance(value, list) or len(value) > MAX_COMMANDS:
        raise ConfigError(f"config.yaml: commands must be a list of at most {MAX_COMMANDS} commands, each a list like [/usr/bin/git, status]")
    out: list[list[str]] = []
    for i, argv in enumerate(value):
        if (not isinstance(argv, list) or not argv or len(argv) > MAX_ARGV or not all(isinstance(a, str) and "\x00" not in a for a in argv)
                or not argv[0].startswith("/")):
            raise ConfigError(f"config.yaml: commands[{i}] must be a list of text starting with an absolute program path (at most {MAX_ARGV} items, no NUL)")
        out.append(list(argv))
    return out


def _roots(value: object) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_ROOTS:
        raise ConfigError(f"config.yaml: file_roots must be a list of at most {MAX_ROOTS} folders")
    for i, r in enumerate(value):
        if not isinstance(r, str) or "\x00" in r or not (r.startswith("/") or r.startswith("~")):
            raise ConfigError(f"config.yaml: file_roots[{i}] must be an absolute folder path (or start with ~)")
    return list(value)


def load_config(folder: Path | None = None) -> dict:
    folder = Path(folder) if folder is not None else home()
    cfg = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    path = folder / "config.yaml"
    if not path.exists():
        cfg["file_roots"] = [str(folder)]
        return cfg
    try:
        raw = yamlsafe.load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError, yamlsafe.yaml.YAMLError) as e:
        raise ConfigError(f"config.yaml: {e}") from None
    if raw is None:
        cfg["file_roots"] = [str(folder)]
        return cfg
    if not isinstance(raw, dict):
        raise ConfigError("config.yaml must be a mapping of keys to values")
    for key, value in raw.items():
        if key not in DEFAULTS:
            raise ConfigError(f"config.yaml: unknown key {key!r}")
        cfg[key] = value
    t = cfg["seen_title_threshold"]
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 < t <= 1:
        raise ConfigError("config.yaml: seen_title_threshold must be a number above 0 and at most 1")
    port = cfg["eule_port"]
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ConfigError("config.yaml: eule_port must be a whole number from 1 to 65535")
    cfg["commands"] = _commands(cfg["commands"])
    cfg["file_roots"] = [str(folder)] if "file_roots" not in raw else _roots(cfg["file_roots"])
    return cfg


def db_path(folder: Path | None = None) -> Path:
    return (folder or home()) / "lantern.db"


def recipes_dir(folder: Path | None = None) -> Path:
    return (folder or home()) / "recipes"


def briefs_dir(folder: Path | None = None) -> Path:
    return (folder or home()) / "briefs"


def digests_dir(folder: Path | None = None) -> Path:
    return (folder or home()) / "digests"
