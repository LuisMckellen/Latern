"""Reaction tokens: the HMAC key file, nonces, `make_token` and `verify_token`.

The phone's button sends back {alert_id, action, token}. The token is an HMAC of the alert id and a per-alert nonce that only Lantern's store knows,
so the hub (which only relays) can neither forge nor check one. The key lives in `<home>/hmac.key`, mode 0600, and is never regenerated over a bad file:
a key that silently changed would make every open alert's button dead without a word."""
import contextlib
import hashlib
import hmac
import os
import re
import secrets
import stat
from datetime import timedelta
from pathlib import Path

KEY_BYTES = 32
TOKEN_TTL = timedelta(days=3)
MAX_ID = 2**63 - 1
_DOMAIN = b"lantern-reaction-v1\x00"
_HEX_KEY = re.compile(r"[0-9a-f]{64}")
_NONCE = re.compile(r"[0-9a-f]{32}")
_TOKEN = re.compile(r"[0-9a-f]{64}")
_FILE_SIZE = KEY_BYTES * 2 + 1


class KeyFileError(Exception):
    pass


def key_path(folder: Path) -> Path:
    return Path(folder) / "hmac.key"


def _read_key(path: Path) -> bytes:
    """The key in an existing file, or KeyFileError. Never follows a symlink, never accepts group/other access, never echoes the content."""
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode):
            raise KeyFileError(f"{path} is not a regular file")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except OSError as e:
        raise KeyFileError(f"cannot open {path}: {e.strerror or 'error'}") from None
    with os.fdopen(fd, "rb") as f:
        after = os.fstat(f.fileno())
        if not stat.S_ISREG(after.st_mode) or (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino):
            raise KeyFileError(f"{path} changed while it was opened")
        if after.st_mode & 0o077:
            raise KeyFileError(f"{path} must not be readable by group or other (chmod 600)")
        raw = f.read(_FILE_SIZE + 1)
    if len(raw) != _FILE_SIZE or not raw.endswith(b"\n"):
        raise KeyFileError(f"{path} is not a key file (expected 64 hex characters and a newline)")
    try:
        text = raw[:-1].decode("ascii")
    except UnicodeDecodeError:
        raise KeyFileError(f"{path} is not a key file (expected 64 hex characters and a newline)") from None
    if not _HEX_KEY.fullmatch(text):
        raise KeyFileError(f"{path} is not a key file (expected 64 lower-case hex characters)")
    return bytes.fromhex(text)


def load_or_create_key(folder: Path) -> bytes:
    """The key, made on first use. The file appears whole and 0600 in one step (a temp file, then a hard link), so two processes starting together
    end with one key and nobody ever reads half a file."""
    folder = Path(folder)
    path = key_path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as e:
        raise KeyFileError(f"cannot use folder {folder}: {e.strerror or 'error'}") from None
    try:
        os.lstat(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        raise KeyFileError(f"cannot look at {path}: {e.strerror or 'error'}") from None
    else:
        return _read_key(path)
    tmp = folder / f".hmac.key.{os.getpid()}.{secrets.token_hex(4)}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0), 0o600)
    except OSError as e:
        raise KeyFileError(f"cannot write in {folder}: {e.strerror or 'error'}") from None
    try:
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(secrets.token_hex(KEY_BYTES).encode() + b"\n")
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass  # another process won the race: use its key
        except OSError as e:
            raise KeyFileError(f"cannot write {path}: {e.strerror or 'error'}") from None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
    return _read_key(path)


def new_nonce() -> str:
    return secrets.token_hex(16)


def _id_ok(alert_id: object) -> bool:
    return isinstance(alert_id, int) and not isinstance(alert_id, bool) and 1 <= alert_id <= MAX_ID


def make_token(key: bytes, alert_id: int, nonce: str) -> str:
    if not isinstance(key, bytes) or len(key) < KEY_BYTES:
        raise ValueError("the key must be at least 32 bytes")
    if not _id_ok(alert_id):
        raise ValueError("alert_id must be a whole number from 1 to 2**63-1")
    if not isinstance(nonce, str) or not _NONCE.fullmatch(nonce):
        raise ValueError("nonce must be 32 lower-case hex characters")
    return hmac.new(key, _DOMAIN + str(alert_id).encode() + b"\x00" + nonce.encode(), hashlib.sha256).hexdigest()


def verify_token(key: bytes, alert_id: object, nonce: object, token: object) -> bool:
    """True only for exactly the token `make_token` gives. Never raises, whatever it is handed."""
    try:
        if not isinstance(token, str) or len(token) != 64 or not _TOKEN.fullmatch(token):
            return False
        return hmac.compare_digest(make_token(key, alert_id, nonce), token)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001 - any junk input is simply "no"
        return False
