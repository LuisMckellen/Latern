"""A recipe is one YAML file in `~/.lantern/recipes/`. Strict: unknown keys, wrong types and bad rules are errors that name the field."""
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import yamlsafe
from .fetchers.source import check_source
from .mowe.urlcheck import allow_entry_problem
from .rules import RuleError, parse

SOURCE_TYPES = ("webpage", "rss", "arxiv", "github_releases", "github_tags", "file", "command", "huggingface", "deadlines", "readme_audit")
KEYS = {"name", "source", "every", "when", "priority", "judge", "push_above", "allow"}
MAX_ALLOW = 50
MAX_EVERY_SECONDS = 10 * 366 * 86400
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
EVERY = re.compile(r"(\d+)([mhdw])")
UNIT = {"m": 60, "h": 3600, "d": 86400, "w": 604800}


class RecipeError(ValueError):
    pass


@dataclass
class Recipe:
    name: str
    source: dict
    every_seconds: int
    when: str
    rule: object = field(repr=False, default=None)
    priority: int = 5
    judge: None = None
    push_above: float | None = None
    allow: tuple[str, ...] = ()


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def load_recipe_text(text: str, strict: bool = False) -> Recipe:
    """`strict` also checks the source's own fields per type (what `lantern run` needs); the lenient default only checks the type."""
    try:
        raw = yamlsafe.load(text)
    except yamlsafe.DuplicateKeyError as e:
        raise RecipeError(str(e)) from None
    except (yamlsafe.yaml.YAMLError, ValueError, RecursionError) as e:
        raise RecipeError(f"document: not valid YAML ({str(e).splitlines()[0] if str(e) else 'parse error'})") from None
    if not isinstance(raw, dict):
        raise RecipeError("document: a recipe must be a mapping of fields (name, source, every, when)")
    for k in raw:
        if k not in KEYS:
            raise RecipeError(f"{k}: unknown field (known: {', '.join(sorted(KEYS))})")
    name = raw.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise RecipeError("name: must be lowercase letters, digits and dashes (it becomes a file name), at most 64 characters")
    src = raw.get("source")
    if not isinstance(src, dict):
        raise RecipeError("source: must be a mapping with a type (and its settings)")
    if src.get("type") not in SOURCE_TYPES:
        raise RecipeError(f"source.type: must be one of {', '.join(SOURCE_TYPES)}")
    every = raw.get("every")
    m = EVERY.fullmatch(every) if isinstance(every, str) else None
    if not m or int(m.group(1)) <= 0:
        raise RecipeError("every: must look like 30m, 6h, 1d or 1w")
    when = raw.get("when")
    if not isinstance(when, str):
        raise RecipeError("when: a rule is required, like 'changed' or 'matches_topic(\"x\") and not seen_before'")
    try:
        rule = parse(when)
    except RuleError as e:
        raise RecipeError(f"when: {e}") from None
    prio = raw.get("priority", 5)
    if not _int(prio) or not 1 <= prio <= 10:
        raise RecipeError("priority: must be a whole number from 1 to 10 (higher is pushed first)")
    if raw.get("judge") is not None:
        raise RecipeError("judge: must be null in v1 (no model reads fetched text)")
    pa = raw.get("push_above")
    if pa is not None and (isinstance(pa, bool) or not isinstance(pa, (int, float)) or not 0 <= pa <= 1):
        raise RecipeError("push_above: must be a number from 0 to 1")
    allow = raw.get("allow", [])
    if not isinstance(allow, list) or len(allow) > MAX_ALLOW:  # type: ignore[arg-type]
        raise RecipeError(f"allow: must be a list of at most {MAX_ALLOW} host names (the sites this recipe may fetch)")
    for i, entry in enumerate(allow):  # type: ignore[arg-type]
        problem = allow_entry_problem(entry)
        if problem is not None:
            raise RecipeError(f"allow[{i}]: {problem}")
    if strict:
        problem = check_source(src, [a.lower() for a in allow])  # type: ignore[union-attr]
        if problem is not None:
            raise RecipeError(problem)
    every_seconds = int(m.group(1)) * UNIT[m.group(2)]
    if every_seconds > MAX_EVERY_SECONDS:
        raise RecipeError("every: longer than 10 years")
    return Recipe(name=name, source=dict(src), every_seconds=every_seconds, when=when, rule=rule, priority=prio,
                  push_above=None if pa is None else float(pa), allow=tuple(a.lower() for a in allow))  # type: ignore[union-attr]


def load_recipes(folder: Path, strict: bool = False) -> tuple[list[Recipe], dict[str, str]]:
    """Every `*.yaml` in a folder -> (recipes, {file name: why it was refused}). A missing folder is empty, not an error."""
    folder = Path(folder)
    ok: list[Recipe] = []
    errors: dict[str, str] = {}
    if not folder.is_dir():
        return ok, errors
    names: set[str] = set()
    for path in sorted(folder.glob("*.yaml")):
        try:
            r = load_recipe_text(path.read_text(encoding="utf-8"), strict=strict)
            if r.name in names:
                raise RecipeError(f"name: duplicate recipe name {r.name!r}")
        except (RecipeError, OSError, UnicodeDecodeError) as e:
            errors[path.name] = str(e)
            continue
        names.add(r.name)
        ok.append(r)
    return ok, errors
