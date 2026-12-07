"""The README auditor: a number in a README ("93.5% accuracy", "3x faster", "1,204 tests") with no results file next to it.
A claim is BACKED when its own line links to a plain file that exists inside the folder being audited (a web address cannot be checked, so it backs
nothing). Nothing here runs the code of the repo or reads a file outside it; the README is read with the same limits as a `file` source."""
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from .base import NoData
from .local import read_file
from .noise import tidy

MAX_LINES = 5000
MAX_LINE = 2000
MAX_TEXT = 200
README_NAMES = ("README.md", "README.markdown", "README")

_FENCE = re.compile(r"^ {0,3}(```|~~~)")
_CODE = re.compile(r"`[^`\n]*`")
_LINK = re.compile(r"\[[^\]\n]*\]\((<[^>\n]*>|[^)\s]*)(?:\s+\"[^\"\n]*\")?\)")
_URL = re.compile(r"(?:https?|ftp|file)://\S+|www\.\S+", re.IGNORECASE)
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_NUM = r"(?<![\w.:/-])\d+(?:\.\d+)?"
_PATTERNS = (
    re.compile(_NUM + r"\s?%"),
    re.compile(_NUM + r"\s?[x×](?![\w])(?!\s*\d)"),  # "3x faster", not "2 x 3 grid"
    re.compile(r"(?<![\w.:/-])\d[\d,]*\s+(?:tests?|test cases|benchmarks?|samples|examples)\b", re.IGNORECASE),
    re.compile(r"\b(?:accuracy|f1|auc|precision|recall|score|rmse|mae|loss)\b[^.\n]{0,20}?(?<![\w.:/-])(\d+\.\d+)(?![\w.:/%-])", re.IGNORECASE),
)


@dataclass(frozen=True)
class Claim:
    number: str
    line_no: int
    text: str  # the line, one line of at most MAX_TEXT characters
    targets: tuple[str, ...] = ()  # the link targets on that line

    @property
    def key(self) -> str:
        """What makes this claim the same one next time: the number and its line's words (spacing and the line's place do not count)."""
        return f"{self.number}: {self.text}"


def _normal(line: str) -> str:
    return tidy(re.sub(r"^[\s>#*+-]+", "", line), MAX_TEXT)


def _numbers(line: str) -> list[str]:
    found: list[tuple[int, int, str]] = []
    for pat in _PATTERNS:
        for m in pat.finditer(line):
            g = 1 if pat.groups else 0
            a, b = m.span(g)
            if not any(a < e and s < b for s, e, _ in found):  # the same number is one claim, whichever pattern saw it first
                found.append((a, b, m.group(g).strip()))
    return [n for _, _, n in sorted(found)]


def claims_of(text: str) -> list[Claim]:
    out: list[Claim] = []
    fence = ""
    for no, raw in enumerate(text.splitlines()[:MAX_LINES], start=1):
        line = raw[:MAX_LINE]
        m = _FENCE.match(line)
        if m:
            fence = "" if fence == m.group(1) else fence or m.group(1)
            continue
        if fence:
            continue
        bare = _CODE.sub(" ", line)
        targets = tuple(_target(t) for t in _LINK.findall(bare))
        bare = _URL.sub(" ", _LINK.sub(lambda k: k.group(0).split("](")[0] + "]", bare))
        shown_text = _normal(_CODE.sub(" ", line))
        for n in _numbers(bare):
            out.append(Claim(n, no, shown_text, targets))
    return out


def _target(raw: str) -> str:
    """The path a link names: `<...>` taken off, percent-escapes decoded (`run%201.csv` is `run 1.csv`)."""
    return unquote(raw[1:-1] if raw.startswith("<") and raw.endswith(">") else raw)


def _backs(target: str, root: Path) -> bool:
    t = re.split(r"[#?]", target, maxsplit=1)[0]
    if not t or "\x00" in t or t.startswith("/") or _SCHEME.match(t) or len(t) > 1024:
        return False
    try:
        real_root = os.path.realpath(root)
        path = os.path.realpath(os.path.join(real_root, t))
        return (path.startswith(real_root.rstrip(os.sep) + os.sep) and os.path.isfile(path))
    except (OSError, ValueError):
        return False


def unbacked(claims: list[Claim], root: Path) -> list[Claim]:
    return [c for c in claims if not any(_backs(t, root) for t in c.targets)]


def find_readme(folder: Path) -> tuple[str, str]:
    """(file name, text) of the folder's README. The first name that exists decides: a README that cannot be read is no-data, not a reason to try another."""
    root = os.path.realpath(folder)
    for name in README_NAMES:
        path = os.path.join(root, name)
        if os.path.lexists(path):
            return name, read_file(path, [root])
    raise NoData("readme_missing", "the folder has no README.md, README.markdown or README")
