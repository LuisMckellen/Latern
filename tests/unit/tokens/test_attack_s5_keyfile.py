"""S1/S2/D3/I4 attacks on the key file: format, 0600 from the first moment, never regenerated or overwritten, every bad file refused
with KeyFileError whose text never holds the key, symlink/FIFO/directory tricks, threads racing the first creation."""
import os
import stat
import threading
import traceback
from pathlib import Path

import pytest

from lantern.tokens import KEY_BYTES, KeyFileError, key_path, load_or_create_key

HEXKEY = "ab" * 32


def snapshot(p: Path) -> tuple:
    st = os.lstat(p)
    data = p.read_bytes() if stat.S_ISREG(st.st_mode) else None
    return (st.st_ino, st.st_mtime_ns, st.st_mode, data)


def full_text(exc: BaseException) -> str:
    return "".join(traceback.format_exception(exc)) + repr(exc.args)


def test_key_path_is_hmac_key_in_the_folder(tmp_path: Path) -> None:
    assert key_path(tmp_path) == tmp_path / "hmac.key"


def test_first_call_makes_the_folder_and_a_64_hex_line(tmp_path: Path) -> None:
    folder = tmp_path / "deep" / "state"
    key = load_or_create_key(folder)
    raw = key_path(folder).read_bytes()
    assert isinstance(key, bytes) and len(key) == KEY_BYTES == 32
    assert len(raw) == 65 and raw.endswith(b"\n") and raw[:64] == raw[:64].lower() and bytes.fromhex(raw[:64].decode()) == key


def test_later_calls_return_the_same_bytes_and_never_rewrite(tmp_path: Path) -> None:
    k1 = load_or_create_key(tmp_path)
    before = snapshot(key_path(tmp_path))
    for _ in range(5):
        assert load_or_create_key(tmp_path) == k1
    assert snapshot(key_path(tmp_path)) == before


def test_two_folders_get_two_keys(tmp_path: Path) -> None:
    assert load_or_create_key(tmp_path / "x") != load_or_create_key(tmp_path / "y")


def test_an_existing_good_file_is_read_not_replaced(tmp_path: Path) -> None:
    p = key_path(tmp_path)
    p.write_text(HEXKEY + "\n")
    os.chmod(p, 0o600)
    before = snapshot(p)
    assert load_or_create_key(tmp_path) == bytes.fromhex(HEXKEY)
    assert snapshot(p) == before


def test_an_owner_read_only_file_is_fine(tmp_path: Path) -> None:
    p = key_path(tmp_path)
    p.write_text(HEXKEY + "\n")
    os.chmod(p, 0o400)
    assert load_or_create_key(tmp_path) == bytes.fromhex(HEXKEY)


@pytest.mark.parametrize("umask", [0o000, 0o022, 0o077])
def test_the_file_is_0600_whatever_the_umask(tmp_path: Path, umask: int) -> None:
    old = os.umask(umask)
    try:
        load_or_create_key(tmp_path)
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(key_path(tmp_path)).st_mode) == 0o600


def test_never_a_moment_with_wider_rights(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Under umask 0, every file created in the folder is created 0600 (os.open mode) and is never chmod'ed down from a wider mode."""
    bad: list[str] = []
    real_open, real_chmod, real_fchmod = os.open, os.chmod, os.fchmod

    def spy_open(path, flags, mode=0o777, *a, **kw):
        if flags & os.O_CREAT and str(tmp_path) in str(os.path.abspath(path)) and mode & 0o077:
            bad.append(f"open {path} mode {oct(mode)}")
        return real_open(path, flags, mode, *a, **kw)

    def spy_chmod(path, mode, *a, **kw):
        try:
            cur = stat.S_IMODE(os.stat(path).st_mode)
            if cur & 0o077:
                bad.append(f"chmod {path} from {oct(cur)}")
        except OSError:
            pass
        return real_chmod(path, mode, *a, **kw)

    def spy_fchmod(fd, mode):
        cur = stat.S_IMODE(os.fstat(fd).st_mode)
        if cur & 0o077:
            bad.append(f"fchmod from {oct(cur)}")
        return real_fchmod(fd, mode)

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "chmod", spy_chmod)
    monkeypatch.setattr(os, "fchmod", spy_fchmod)
    old = os.umask(0)
    try:
        load_or_create_key(tmp_path)
    finally:
        os.umask(old)
    assert bad == []
    assert stat.S_IMODE(os.stat(key_path(tmp_path)).st_mode) == 0o600
    assert {p.name for p in tmp_path.iterdir()} - {"home"} == {"hmac.key"}, "a temp file was left behind"  # "home" is the conftest isolation folder


BAD_CONTENT = {
    "empty": b"",
    "newline_only": b"\n",
    "short": HEXKEY[:62].encode() + b"\n",
    "no_newline": HEXKEY.encode(),
    "long": HEXKEY.encode() + b"ab\n",
    "two_lines": HEXKEY.encode() + b"\n" + HEXKEY.encode() + b"\n",
    "crlf": HEXKEY.encode() + b"\r\n",
    "leading_space": b" " + HEXKEY[1:].encode() + b"\n",
    "non_hex": HEXKEY[:63].encode() + b"z\n",
    "nul": HEXKEY[:63].encode() + b"\x00\n",
    "uppercase": HEXKEY.upper().encode() + b"\n",
    "binary_32": bytes(range(32)),
    "utf8_junk": "é".encode() * 32 + b"\n",
}


@pytest.mark.parametrize("name", list(BAD_CONTENT))
def test_a_bad_file_is_refused_and_never_overwritten(tmp_path: Path, name: str) -> None:
    p = key_path(tmp_path)
    p.write_bytes(BAD_CONTENT[name])
    os.chmod(p, 0o600)
    before = snapshot(p)
    with pytest.raises(KeyFileError) as e:
        load_or_create_key(tmp_path)
    assert snapshot(p) == before, "the bad key file was changed or regenerated"
    assert HEXKEY[:40] not in full_text(e.value).lower()


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o601, 0o660, 0o644, 0o610, 0o602, 0o666, 0o700 | 0o020])
def test_any_group_or_other_bit_is_refused_and_the_key_is_not_in_the_error(tmp_path: Path, mode: int) -> None:
    p = key_path(tmp_path)
    p.write_text(HEXKEY + "\n")
    os.chmod(p, mode)
    before = snapshot(p)
    with pytest.raises(KeyFileError) as e:
        load_or_create_key(tmp_path)
    assert snapshot(p) == before, "the file mode or content was 'fixed' silently"
    assert HEXKEY not in full_text(e.value).lower() and HEXKEY[:16] not in full_text(e.value).lower()


def test_a_symlink_to_a_good_key_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.key"
    target.write_text(HEXKEY + "\n")
    os.chmod(target, 0o600)
    (tmp_path / "state").mkdir()
    key_path(tmp_path / "state").symlink_to(target)
    before = snapshot(target)
    with pytest.raises(KeyFileError) as e:
        load_or_create_key(tmp_path / "state")
    assert snapshot(target) == before and key_path(tmp_path / "state").is_symlink()
    assert HEXKEY not in full_text(e.value).lower()


def test_a_dangling_symlink_is_refused_and_its_target_never_created(tmp_path: Path) -> None:
    target = tmp_path / "attacker" / "planted.key"
    target.parent.mkdir()
    (tmp_path / "state").mkdir()
    key_path(tmp_path / "state").symlink_to(target)
    with pytest.raises(KeyFileError):
        load_or_create_key(tmp_path / "state")
    assert not target.exists(), "the key was written through a symlink"
    assert key_path(tmp_path / "state").is_symlink()


def test_a_directory_in_place_of_the_file_is_refused(tmp_path: Path) -> None:
    key_path(tmp_path).mkdir()
    with pytest.raises(KeyFileError):
        load_or_create_key(tmp_path)
    assert key_path(tmp_path).is_dir() and list(key_path(tmp_path).iterdir()) == []


def test_a_fifo_is_refused_without_hanging(tmp_path: Path) -> None:
    os.mkfifo(key_path(tmp_path), 0o600)
    box: dict = {}

    def go() -> None:
        try:
            box["ok"] = load_or_create_key(tmp_path)
        except BaseException as exc:  # noqa: BLE001
            box["exc"] = exc

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(3)
    if t.is_alive():  # unblock the reader so the thread can end, then fail
        fd = os.open(key_path(tmp_path), os.O_WRONLY | os.O_NONBLOCK)
        os.close(fd)
        t.join(3)
        pytest.fail("load_or_create_key blocked on a FIFO")
    assert isinstance(box.get("exc"), KeyFileError), box


def test_a_folder_path_that_is_a_file_is_a_key_file_error(tmp_path: Path) -> None:
    f = tmp_path / "notadir"
    f.write_text("x")
    with pytest.raises(KeyFileError):
        load_or_create_key(f)
    assert f.read_text() == "x"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unwritable_folder_is_a_key_file_error(tmp_path: Path) -> None:
    folder = tmp_path / "ro"
    folder.mkdir()
    os.chmod(folder, 0o500)
    try:
        with pytest.raises(KeyFileError):
            load_or_create_key(folder)
        assert not key_path(folder).exists()
    finally:
        os.chmod(folder, 0o700)


def test_threads_racing_the_first_creation_end_with_one_key(tmp_path: Path) -> None:
    for round_no in range(10):
        folder = tmp_path / f"r{round_no}"
        barrier = threading.Barrier(6)
        got: list = []

        def go() -> None:
            barrier.wait()
            try:
                got.append(load_or_create_key(folder).hex())
            except BaseException as exc:  # noqa: BLE001
                got.append(exc)

        ts = [threading.Thread(target=go) for _ in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        assert all(isinstance(g, str) for g in got), got
        assert len(set(got)) == 1 and key_path(folder).read_text() == got[0] + "\n"
        assert {p.name for p in folder.iterdir()} == {"hmac.key"}
