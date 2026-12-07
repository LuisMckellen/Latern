"""Mutation slice: every KeyFileError and ValueError says which file or value and why (the command prints it to the owner), a 65-byte file
without its newline is refused, a file swapped between the look and the open is refused, and the key file is opened no-follow, close-on-exec,
and created exclusive. Each test below has a failure path: the refused input or the failing system call."""
import errno
import os
import re
from pathlib import Path

import pytest

from lantern.tokens import KeyFileError, key_path, load_or_create_key, make_token

HEXKEY = "ab" * 32
NONCE = "0123456789abcdef" * 2


def good_file(folder: Path, text: str = HEXKEY + "\n", mode: int = 0o600) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = key_path(folder)
    p.write_text(text)
    os.chmod(p, mode)
    return p


def refused(folder: Path) -> str:
    with pytest.raises(KeyFileError) as e:
        load_or_create_key(folder)
    return str(e.value)


def test_65_bytes_without_the_final_newline_is_refused(tmp_path: Path) -> None:
    p = good_file(tmp_path, HEXKEY + "a")
    msg = refused(tmp_path)
    assert msg == f"{p} is not a key file (expected 64 hex characters and a newline)"


@pytest.mark.parametrize("text, reason", [
    (HEXKEY[:62] + "\n", "is not a key file (expected 64 hex characters and a newline)"),
    ("é" * 32 + "\n", "is not a key file (expected 64 hex characters and a newline)"),
    (HEXKEY.upper() + "\n", "is not a key file (expected 64 lower-case hex characters)"),
], ids=["short", "not-ascii", "upper"])
def test_a_bad_file_names_its_path_and_the_reason(tmp_path: Path, text: str, reason: str) -> None:
    p = good_file(tmp_path, text)
    assert refused(tmp_path) == f"{p} {reason}"


def test_a_directory_in_place_of_the_file_names_the_reason(tmp_path: Path) -> None:
    key_path(tmp_path).mkdir()
    assert refused(tmp_path) == f"{key_path(tmp_path)} is not a regular file"


def test_a_file_swapped_between_the_look_and_the_open_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """lstat saw one regular file; the open finds another regular file (the name was swapped): refused, its key not used."""
    p = good_file(tmp_path)
    other = good_file(tmp_path / "other")
    real_lstat = os.lstat
    monkeypatch.setattr(os, "lstat", lambda path, *a, **kw: real_lstat(other if Path(path) == p else path, *a, **kw))
    assert refused(tmp_path) == f"{p} changed while it was opened"


def test_a_symlink_swapped_in_after_the_look_is_not_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """lstat saw the regular target; by the open the name is a symlink to it: the open must not follow it."""
    target = good_file(tmp_path / "elsewhere")
    (tmp_path / "state").mkdir()
    p = key_path(tmp_path / "state")
    p.symlink_to(target)
    real_lstat = os.lstat
    monkeypatch.setattr(os, "lstat", lambda path, *a, **kw: real_lstat(target if Path(path) == p else path, *a, **kw))
    msg = refused(tmp_path / "state")
    assert msg.startswith(f"cannot open {p}: ") and "symbolic links" in msg.lower()


def test_a_key_file_nobody_may_read_names_the_os_reason(tmp_path: Path) -> None:
    p = good_file(tmp_path, mode=0o000)
    assert refused(tmp_path) == f"cannot open {p}: Permission denied"


def test_a_folder_that_cannot_be_made_names_the_os_reason(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    folder = tmp_path / "file" / "state"
    assert refused(folder) == f"cannot use folder {folder}: Not a directory"


def test_a_folder_with_no_write_right_names_the_os_reason(tmp_path: Path) -> None:
    folder = tmp_path / "ro"
    folder.mkdir(mode=0o500)
    try:
        assert refused(folder) == f"cannot write in {folder}: Permission denied"
    finally:
        os.chmod(folder, 0o700)


def test_a_key_that_cannot_be_looked_at_names_the_os_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = key_path(tmp_path)
    real_lstat = os.lstat

    def lstat(path, *a, **kw):
        if Path(path) == p:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real_lstat(path, *a, **kw)

    monkeypatch.setattr(os, "lstat", lstat)
    assert refused(tmp_path) == f"cannot look at {p}: Permission denied"


def test_a_link_that_fails_names_the_os_reason_and_leaves_no_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def link(*a, **kw):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "link", link)
    assert refused(tmp_path) == f"cannot write {key_path(tmp_path)}: Operation not permitted"
    assert [x.name for x in tmp_path.iterdir() if x.name.startswith(".hmac.key.")] == []


def _bare_oserror(*a, **kw):
    raise OSError("no errno")  # strerror is None


@pytest.mark.parametrize("site", ["mkdir", "lstat", "create", "link", "open"])
def test_an_os_error_without_a_reason_says_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, site: str) -> None:
    folder = tmp_path / "state"
    p = key_path(folder)
    if site == "mkdir":
        monkeypatch.setattr(Path, "mkdir", _bare_oserror)
        want = f"cannot use folder {folder}: error"
    elif site == "lstat":
        real_lstat = os.lstat
        monkeypatch.setattr(os, "lstat", lambda path, *a, **kw: _bare_oserror() if Path(path) == p else real_lstat(path, *a, **kw))
        want = f"cannot look at {p}: error"
    elif site == "create":
        real_open = os.open
        monkeypatch.setattr(os, "open", lambda path, flags, *a, **kw: _bare_oserror() if flags & os.O_CREAT else real_open(path, flags, *a, **kw))
        want = f"cannot write in {folder}: error"
    elif site == "link":
        monkeypatch.setattr(os, "link", _bare_oserror)
        want = f"cannot write {p}: error"
    else:
        good_file(folder)
        real_open = os.open
        monkeypatch.setattr(os, "open", lambda path, flags, *a, **kw: _bare_oserror() if Path(path) == p else real_open(path, flags, *a, **kw))
        want = f"cannot open {p}: error"
    assert refused(folder) == want


def test_a_temp_file_that_cannot_be_removed_does_not_fail_the_new_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "unlink", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.EBUSY, "Device or resource busy")))
    key = load_or_create_key(tmp_path)
    assert len(key) == 32 and key_path(tmp_path).read_text() == key.hex() + "\n"


def test_the_key_file_is_opened_no_follow_close_on_exec_and_created_exclusive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    real_open = os.open

    def spy(path, flags, *a, **kw):
        if str(tmp_path) in str(path):
            seen.append(flags)
        return real_open(path, flags, *a, **kw)

    monkeypatch.setattr(os, "open", spy)
    load_or_create_key(tmp_path)
    create, read = seen
    assert create & os.O_CREAT and create & os.O_EXCL and create & os.O_CLOEXEC and create & os.O_WRONLY
    assert read & os.O_NOFOLLOW and read & os.O_CLOEXEC and not read & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)


@pytest.mark.parametrize("args, message", [
    ((b"k" * 31, 1, NONCE), "the key must be at least 32 bytes"),
    ((b"k" * 32, 0, NONCE), "alert_id must be a whole number from 1 to 2**63-1"),
    ((b"k" * 32, 1, NONCE.upper()), "nonce must be 32 lower-case hex characters"),
], ids=["key", "alert_id", "nonce"])
def test_make_token_says_what_was_wrong(args: tuple, message: str) -> None:
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        make_token(*args)

