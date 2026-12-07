"""The rule grammar for a recipe's `when:`. A hand-written tokenizer and recursive-descent parser build a small tuple AST from a whitelist; evaluation
walks that tree. No `eval`, no `getattr`, no attribute access on anything the rule text names.

    expr    := or
    or      := and ('or' and)*
    and     := not ('and' not)*
    not     := 'not' not | cmp
    cmp     := operand [('<' | '>' | 'contains') operand]
    operand := NUMBER | STRING | 'value' | 'changed' | 'seen_before' | 'last.' KEY | CALL | '(' expr ')'
    CALL    := 'matches_topic' '(' STRING ')' | 'days_until' '(' operand ')' | 'size_gb' '(' ')'
    KEY     := value | hash | time

`seen_before` is a boolean name the caller supplies (the seen-before index), not a keyword. A comparison with something that is not a number is False, never an
error: no data means no alert.
"""
import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

MAX_LEN = 500
MAX_DEPTH = 20
LAST_KEYS = ("value", "hash", "time")
NAMES = ("value", "changed", "seen_before")
FUNCS = ("matches_topic", "days_until", "size_gb")


class RuleError(ValueError):
    """A rule that does not parse (or cannot run). The only error this module raises."""


@dataclass
class RuleContext:
    value: object = None
    text: str = ""
    last: dict | None = None
    seen_before: bool = False
    size_gb: float | None = None  # GB a model file needs (file + headroom); None when the thing has no size
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


_TOKEN = re.compile(r"""\s*(?:(?P<num>-?\d+(?:\.\d+)?)|(?P<str>"[^"\\\x00-\x1f]*"|'[^'\\\x00-\x1f]*')|(?P<word>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)|(?P<op>[<>()]|,))""")
_KEYWORDS = {"and", "or", "not", "contains"}


def _tokens(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pos = 0
    n = len(text)
    while pos < n:
        if text[pos:].strip() == "":
            break
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise RuleError(f"unexpected character {text[pos:].lstrip()[:1]!r} at position {pos + len(text[pos:]) - len(text[pos:].lstrip())}")
        pos = m.end()
        kind = m.lastgroup or ""
        out.append((kind, m.group(kind)))
    return out


class _Parser:
    def __init__(self, toks: list[tuple[str, str]]):
        self.t = toks
        self.i = 0
        self.depth = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ("end", "")

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def enter(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise RuleError(f"rule nested too deep (more than {MAX_DEPTH} levels)")

    def leave(self):
        self.depth -= 1

    def expect(self, value: str):
        kind, v = self.take()
        if v != value or kind not in ("op", "word"):
            raise RuleError(f"expected {value!r} but found {v or 'the end of the rule'!r}")

    def expr(self):
        self.enter()
        node = self.or_()
        self.leave()
        return node

    def or_(self):
        node = self.and_()
        while self.peek() == ("word", "or"):
            self.take()
            node = ("or", node, self.and_())
        return node

    def and_(self):
        node = self.not_()
        while self.peek() == ("word", "and"):
            self.take()
            node = ("and", node, self.not_())
        return node

    def not_(self):
        if self.peek() == ("word", "not"):
            self.take()
            self.enter()
            node = ("not", self.not_())
            self.leave()
            return node
        return self.cmp()

    def cmp(self):
        left = self.operand()
        kind, v = self.peek()
        if (kind, v) in (("op", "<"), ("op", ">"), ("word", "contains")):
            self.take()
            return (v, left, self.operand())
        return left

    def operand(self):
        kind, v = self.take()
        if kind == "num":
            return ("num", float(v))
        if kind == "str":
            return ("str", v[1:-1])
        if kind == "op" and v == "(":
            node = self.expr()
            self.expect(")")
            return node
        if kind == "word":
            if v.startswith("last."):
                key = v[5:]
                if key not in LAST_KEYS:
                    raise RuleError(f"last.{key} is not allowed (use one of last.{', last.'.join(LAST_KEYS)})")
                return ("last", key)
            if "." in v:
                raise RuleError(f"{v!r} is not a rule name")
            if v in NAMES:
                return ("name", v)
            if v in FUNCS:
                return self.call(v)
            if v == "last":
                raise RuleError("`last` needs a key: last.value, last.hash or last.time")
            if v in _KEYWORDS:
                raise RuleError(f"{v!r} is not valid here")
            raise RuleError(f"unknown name {v!r}")
        raise RuleError(f"unexpected {v or 'end of the rule'!r}")

    def call(self, fn: str):
        self.expect("(")
        if fn == "size_gb":
            if self.peek() != ("op", ")"):
                raise RuleError("size_gb takes no argument: write size_gb()")
            self.take()
            return ("size_gb",)
        if fn == "matches_topic":
            kind, v = self.take()
            if kind != "str":
                raise RuleError("matches_topic needs one quoted topic, like matches_topic(\"weak supervision\")")
            node = ("matches_topic", v[1:-1])
        else:
            if self.peek() == ("op", ")"):
                raise RuleError("days_until needs a date value")
            self.enter()
            node = ("days_until", self.operand())
            self.leave()
        if self.peek() == ("op", ","):
            raise RuleError(f"{fn} takes exactly one argument")
        self.expect(")")
        return node


def parse(text: str):
    """Rule text -> AST. Raises RuleError for anything outside the grammar."""
    if not isinstance(text, str):
        raise RuleError("a rule must be text")
    if len(text) > MAX_LEN:
        raise RuleError(f"rule too long ({len(text)} characters, the limit is {MAX_LEN})")
    if any(ord(c) < 32 and c not in "\t\n" for c in text):
        raise RuleError("rule holds a control character")
    toks = _tokens(text)
    if not toks:
        raise RuleError("rule is empty")
    p = _Parser(toks)
    node = p.or_()
    if p.i != len(toks):
        raise RuleError(f"unexpected {p.peek()[1]!r} after the end of the rule")
    return node


def normalise_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s)).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", s).split())


_PLAIN_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def _num(x):
    if isinstance(x, bool) or x is None:
        return None
    if not isinstance(x, (int, float)):
        text = str(x).strip()
        if not _PLAIN_NUMBER.fullmatch(text):
            return None  # no "inf", "nan", "1_000"
        x = text
    try:
        v = float(x)
    except OverflowError:  # an int too big for a float
        return None
    return v if math.isfinite(v) else None  # "1e400" is inf


def _text(x) -> str:
    """A value as text; a whole number written in a rule (parsed as float) keeps its written form: 2024, not 2024.0."""
    return str(int(x)) if isinstance(x, float) and x.is_integer() else str(x)


def _days_until(x, now: datetime):
    if x is None:
        return None
    try:
        d = date.fromisoformat(str(x).strip()[:10])
    except ValueError:
        return None
    return (d - now.date()).days


def _eval(node, c: RuleContext):
    op = node[0]
    if op == "num" or op == "str":
        return node[1]
    if op == "name":
        if node[1] == "value":
            return c.value
        if node[1] == "seen_before":
            return bool(c.seen_before)
        # the store keeps values as text; no data now is never a change
        return c.last is not None and c.value is not None and str(c.last.get("value")) != str(c.value)
    if op == "last":
        return None if c.last is None else c.last.get(node[1])
    if op == "and":
        return bool(_eval(node[1], c)) and bool(_eval(node[2], c))
    if op == "or":
        return bool(_eval(node[1], c)) or bool(_eval(node[2], c))
    if op == "not":
        return not _eval(node[1], c)
    if op in ("<", ">"):
        a, b = _num(_eval(node[1], c)), _num(_eval(node[2], c))
        if a is None or b is None:
            return False
        return a < b if op == "<" else a > b
    if op == "contains":
        a, b = _eval(node[1], c), _eval(node[2], c)
        return a is not None and b is not None and _text(b).casefold() in _text(a).casefold()
    if op == "matches_topic":
        topic = normalise_text(node[1])
        return bool(topic) and f" {topic} " in f" {normalise_text(c.text)} "
    if op == "days_until":
        return _days_until(_eval(node[1], c), c.now)
    if op == "size_gb":
        return c.size_gb
    raise RuleError(f"unknown rule node {op!r}")


def evaluate(rule, ctx: RuleContext) -> bool:
    """Run a rule (text or a parsed AST) on a context. Returns a real bool."""
    node = parse(rule) if isinstance(rule, str) else rule
    return bool(_eval(node, ctx))
