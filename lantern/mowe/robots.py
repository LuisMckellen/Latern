"""robots.txt for one host: which paths may Möwe fetch? Fails closed where the file is too odd to read."""
import re
from dataclasses import dataclass

from .urlcheck import percent_normalise, wire_encode

MAX_RULES = 200
MAX_PATTERN = 256
MAX_STARS = 5
MAX_BYTES = 500_000
_TOKEN = re.compile(r"[A-Za-z0-9_-]+")
_LINES = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class Rule:
    allow: bool
    pattern: str  # already percent-normalised; may hold * and a final $


def agent_token(user_agent: str) -> str:
    m = _TOKEN.match(user_agent)
    return m.group(0).lower() if m else "lantern"


def _glob(pattern: str, text: str) -> bool:
    """Does `text` start with `pattern`? `*` is any run of characters and a final `$` pins the end.

    Linear: the pattern is cut at its stars and each piece is searched for once, leftmost first.
    """
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    pieces = pattern.split("*")
    if len(pieces) == 1:
        return text == pattern if anchored else text.startswith(pattern)
    if not text.startswith(pieces[0]):
        return False
    pos = len(pieces[0])
    for piece in pieces[1:-1]:
        at = text.find(piece, pos)
        if at < 0:
            return False
        pos = at + len(piece)
    last = pieces[-1]
    if anchored:
        return len(text) - len(last) >= pos and text.endswith(last)
    return text.find(last, pos) >= 0


@dataclass
class _Group:
    agents: list[str]
    rules: list[Rule]
    too_big: bool


@dataclass(frozen=True)
class Rules:
    rules: tuple[Rule, ...] = ()
    deny_all: bool = False

    def allows(self, target: str) -> bool:
        """`target` is the path and query. The longest matching rule wins; on a tie Allow wins; no match means allowed."""
        if self.deny_all:
            return False
        best_len, verdict = -1, True
        for r in self.rules:
            if _glob(r.pattern, target):
                n = len(r.pattern)
                if n > best_len or (n == best_len and r.allow):
                    best_len, verdict = n, r.allow
        return verdict


ALLOW_ALL = Rules()
DENY_ALL = Rules(deny_all=True)


def parse(text: str, token: str) -> Rules:
    """The rules of the group that names `token`, else the `*` group, else none (everything allowed).

    The size limits count only the group that applies to us: a long section for another crawler must not close the site.
    """
    groups: list[_Group] = []
    group: _Group | None = None
    seen_rule = False
    for line in _LINES.split(text.lstrip("\ufeff")):
        line = line.split("#", 1)[0].strip()
        field, sep, value = line.partition(":")
        if not sep:
            continue
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if seen_rule or group is None:
                group, seen_rule = _Group([], [], False), False
                groups.append(group)
            group.agents.append(value.lower())
        elif field in ("allow", "disallow") and group is not None:
            seen_rule = True
            if not value:
                continue
            if len(value) > MAX_PATTERN or value.count("*") > MAX_STARS:
                group.too_big = group.too_big or field == "disallow"
                continue
            group.rules.append(Rule(field == "allow", wire_encode(percent_normalise(value))))
    specific = [g for g in groups if any(a.split("/", 1)[0].strip() == token for a in g.agents)]
    chosen = specific or [g for g in groups if "*" in g.agents]
    if any(g.too_big for g in chosen) or sum(len(g.rules) for g in chosen) > MAX_RULES:
        return DENY_ALL
    return Rules(tuple(r for g in chosen for r in g.rules))
