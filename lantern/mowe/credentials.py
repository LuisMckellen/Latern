"""Does an outbound URL carry a credential? Named parameters (api_key, token, password ...) and known secret values, in any percent-encoding."""
import os
import re
from collections.abc import Mapping, Sequence
from urllib.parse import unquote

MIN_SECRET = 4  # a 1-3 character "secret" would match half the web; it is not a secret
MIN_ENV_SECRET = 8  # environment values are guessed by name, so be pickier: "true" under SOME_KEY is not a secret
ENV_SUFFIXES = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "_PAT", "CREDENTIALS", "_AUTH")
_EXACT = {"key", "pwd", "auth", "authorization", "bearer", "sig", "signature", "credential", "credentials", "jwt", "pass", "sid"}
_ENDINGS = ("apikey", "accesskey", "secretkey", "privatekey", "token", "secret", "password", "passwd", "credential", "credentials",
            "authkey", "appkey", "passphrase", "sessionid", "phpsessid", "jwt", "oauth")
_SEGMENTS = re.compile(r"[?&;/#]")


def env_secrets(environ: Mapping[str, str] | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    return [v for k, v in env.items() if k.upper().endswith(ENV_SUFFIXES) and len(v) >= MIN_ENV_SECRET]


def credential_name(name: str) -> bool:
    flat = re.sub(r"[^a-z0-9]", "", unquote(name).lower())
    return flat in _EXACT or flat.endswith(_ENDINGS)


def _decodings(text: str) -> list[str]:
    """The text, then the text percent-decoded once, twice, three times (stops when nothing changes)."""
    seen, cur = [text], text
    for _ in range(3):
        nxt = unquote(cur)
        if nxt == cur:
            break
        seen.append(nxt)
        cur = nxt
    return seen


_LOOSE_USERINFO = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[/\\]*[^/\\?#@]*:[^@]*@")  # `user:pa/ss@host`: a password may hold a delimiter
_SCHEME_LEAD = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[/\\]*")


def has_userinfo(url: str) -> bool:
    """Does the url (in any decoding) start with something like `user:password@host`? Looks at the part before the first / \\ ? #, after an optional scheme."""
    for variant in _decodings(url):
        rest = variant.partition("://")[2] if "://" in variant else _SCHEME_LEAD.sub("", variant, count=1)
        if "@" in re.split(r"[/\\?#]", rest, maxsplit=1)[0] or _LOOSE_USERINFO.match(variant):
            return True
    return False


def carries_secret(url: str, secrets: Sequence[str]) -> bool:
    """True if any decoding of the URL holds a known secret value, or a `name=value` part whose name looks like a credential."""
    known = [s.lower() for s in secrets if len(s) >= MIN_SECRET]
    for variant in _decodings(url):
        low = variant.lower()
        if any(s in low for s in known):
            return True
        for part in _SEGMENTS.split(variant):
            name, eq, value = part.partition("=")
            if eq and value and credential_name(name):
                return True
    return False
