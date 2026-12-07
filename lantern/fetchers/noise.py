"""One line of page text, cleaned: control and bidi characters gone, white space collapsed, and the parts of a page that change by themselves (dates,
times, "3 hours ago", visitor and comment counters) masked, so only a real change shows up as a change. Version strings and plain numbers are kept."""
import re
import unicodedata

MAX_ITEM_CHARS = 300

_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_ISO = r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
_DATES = [
    re.compile(_ISO),
    re.compile(rf"\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?\b", re.IGNORECASE),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}(?:,?\s+\d{{4}})?\b", re.IGNORECASE),
    re.compile(r"\b\d{1,4}[/.]\d{1,2}[/.]\d{2,4}\b"),
]
_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\b\.?)?", re.IGNORECASE)
_AGO = re.compile(r"\b(?:(?:posted|updated|published|added|edited)\s+)?(?:(?:\d+|an?|one)\s+(?:second|minute|hour|day|week|month|year)s?\s+ago|just\s+now)\b", re.IGNORECASE)
_COUNTER_WORDS = ("comments?|views?|visitors?|stars?|likes?|shares?|replies|reply|points?|votes?|upvotes?|followers?|downloads?|readers?|reads|watching|subscribers?|members?")
_COUNTER = re.compile(rf"(?<![\w.])\d[\d,.]*[kKmMbB]?\s+(?:{_COUNTER_WORDS})\b", re.IGNORECASE)
_SPACE = re.compile(r"\s+")


def tidy(text: object, limit: int = MAX_ITEM_CHARS) -> str:
    """Text as one plain line: no control, format (bidi, zero-width) or surrogate characters, white space collapsed, cut at `limit`. Case and letters unchanged."""
    s = str(text)
    s = "".join(" " if c.isspace() else c for c in s if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    return _SPACE.sub(" ", s).strip()[:limit].strip()


def _mask(s: str, keep_dates: bool) -> str:
    if not keep_dates:
        for rx in _DATES:
            s = rx.sub("[date]", s)
        s = _TIME.sub("[time]", s)
        s = _AGO.sub("[ago]", s)
    return _COUNTER.sub("[count]", s)


def clean_line(text: object, keep_dates: bool = False) -> str:
    s = tidy(unicodedata.normalize("NFKC", str(text)), 10 * MAX_ITEM_CHARS)
    for _ in range(3):  # masking one thing can leave another unmasked ("[date] 3:04"); a few passes reach a fixed point
        masked = _mask(s, keep_dates)
        if masked == s:
            break
        s = masked
    return tidy(s, MAX_ITEM_CHARS)


_PLACEHOLDER = re.compile(r"\s*\[(?:date|time|ago|count)\]")


def shown(line: str) -> str:
    """A cleaned line as the owner should read it: the masks (`[ago]`, `[count]`...) taken out. Only for display; comparing always uses the masked line."""
    plain = tidy(_PLACEHOLDER.sub("", line))
    return plain or line
