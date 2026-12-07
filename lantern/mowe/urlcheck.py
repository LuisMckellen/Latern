"""Read one URL strictly. Anything odd is refused before DNS or the network: Möwe fetches only plain http/https on the default port to a named, allowed host."""
import re
from collections.abc import Sequence
from dataclasses import dataclass

from publicsuffixlist import PublicSuffixList

from .errors import Refused

MAX_URL = 2048
MAX_HOST = 253
DEFAULT_PORT = {"http": 80, "https": 443}
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*):")
_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_NUMBER = re.compile(r"0[xX][0-9a-fA-F]*|[0-9]+")  # the last label of an IPv4 spelled in decimal, octal or hex ("127.1", "0x7f", "2130706433")
_PERCENT = re.compile(r"%([0-9A-Fa-f]{2})")
_WIRE_SAFE = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~!$&'()*+,;=:@/?%")
_LONE_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")
_PSL = PublicSuffixList()  # the list is bundled with the package: no network at run time
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    target: str  # path and query, never a fragment; always starts with "/"


def _bad_chars(text: str) -> bool:
    return any(ord(c) <= 0x20 or ord(c) >= 0x7F or c == "\\" for c in text)


def percent_normalise(text: str) -> str:
    """Percent-escapes of unreserved characters become the character, the rest get upper-case hex (so "%2e%2e" cannot hide a ".." from robots)."""
    def one(m: "re.Match[str]") -> str:
        ch = chr(int(m.group(1), 16))
        return ch if ch in _UNRESERVED else "%" + m.group(1).upper()
    return _PERCENT.sub(one, text)


def wire_encode(text: str) -> str:
    """Escape what an http client would escape on the wire ({ } " < > ` | ^ [ ] and a lone %), so robots rules are matched against the exact bytes sent."""
    text = _LONE_PERCENT.sub("%25", text)
    return "".join(c if c in _WIRE_SAFE else "".join(f"%{b:02X}" for b in c.encode("utf-8", "surrogatepass")) for c in text)


def _dot_segments(path: str) -> str:
    out: list[str] = []
    parts = path.split("/")
    for i, seg in enumerate(parts):
        if seg == ".":
            if i == len(parts) - 1:
                out.append("")
        elif seg == "..":
            if len(out) > 1:
                out.pop()
            if i == len(parts) - 1:
                out.append("")
        else:
            out.append(seg)
    return "/".join(out) or "/"


def normalise_target(rest: str) -> str:
    """`rest` is what follows the authority (path, query, maybe a fragment) -> a clean request target."""
    rest = rest.split("#", 1)[0]
    path, question, query = rest.partition("?")
    if not path.startswith("/"):
        path = "/" + path
    path = _dot_segments(wire_encode(percent_normalise(path)))
    return path + (question + wire_encode(percent_normalise(query)) if question else "")


def clean_host(host: str) -> str:
    """A host name in lower case, or Refused. IP literals (any spelling) are refused with their own code, before anything else about the name."""
    if _NUMBER.fullmatch(host.rstrip(".").rsplit(".", 1)[-1]):
        raise Refused("ip_literal", "an address instead of a host name")
    if not host or host.endswith(".") or len(host) > MAX_HOST:
        raise Refused("url", "bad host name")
    host = host.lower()
    for label in host.split("."):
        if not _LABEL.fullmatch(label) or label.startswith("xn--"):
            raise Refused("url", "host name has an invalid label")
    return host


def parse_url(url: object) -> Target:
    if not isinstance(url, str):
        raise Refused("url", "the url must be text")
    m = _SCHEME.match(url)
    if not m:
        raise Refused("url", "no scheme (only absolute http and https urls)")
    scheme = m.group(1).lower()
    if scheme not in DEFAULT_PORT:
        raise Refused("scheme", "only http and https")
    if len(url) > MAX_URL:
        raise Refused("url", f"longer than {MAX_URL} characters")
    if _bad_chars(url):
        raise Refused("url", "control, space, backslash or non-ASCII character")
    after = url[m.end():]
    if not after.startswith("//"):
        raise Refused("url", "expected // after the scheme")
    after = after[2:]
    end = min((i for i in (after.find("/"), after.find("?"), after.find("#")) if i >= 0), default=len(after))
    authority, rest = after[:end], after[end:]
    if "@" in authority:
        raise Refused("url", "user information in the url")
    if authority.startswith("["):
        raise Refused("ip_literal" if ":" in authority else "url", "a bracketed address instead of a host name")
    if authority.count(":") > 1:
        raise Refused("url", "more than one port")
    host_text, colon, port_text = authority.partition(":")
    host = clean_host(host_text)
    port = DEFAULT_PORT[scheme]
    if colon:
        if not port_text.isascii() or not port_text.isdigit() or str(int(port_text)) != port_text:
            raise Refused("url", "the port is not a plain number")
        if int(port_text) != port:
            raise Refused("port", f"only the default port ({port}) for {scheme}")
    if "%" in _PERCENT.sub("", rest):
        raise Refused("url", "bad percent escape")
    return Target(scheme, host, port, normalise_target(rest))


def allow_entry_problem(entry: object) -> str | None:
    """Why an allow entry is refused, or None when it is fine. A host name, or `*.name` with at least two labels after the star
    (so `*.org` and `*` open nothing) whose name is not a public suffix (`*.github.io`, `*.co.uk`, `*.herokuapp.com` open every tenant)."""
    if not isinstance(entry, str) or entry != entry.strip() or not entry:
        return "must be a host name like www.example.org, or *.example.org (a star plus at least two labels)"
    entry = entry.lower()
    star = entry.startswith("*.")
    base = entry[2:] if star else entry
    if star and base.count(".") < 1:
        return "a star needs at least two labels after it, like *.example.org"
    try:
        if clean_host(base) != base:
            return "must be a plain lower-case host name like www.example.org, or *.example.org"
    except Refused:
        return "must be a host name like www.example.org, or *.example.org (a star plus at least two labels)"
    if star and _PSL.publicsuffix(base) == base:
        return f"*.{base}: {base} is a public suffix, so the star would open every site under it; name one site, like *.example.{base}"
    return None


def allow_entry_ok(entry: object) -> bool:
    return allow_entry_problem(entry) is None


def host_allowed(host: str, allow: Sequence[str]) -> bool:
    for raw_entry in allow:
        if not allow_entry_ok(raw_entry):
            continue
        entry = raw_entry.lower()
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False
