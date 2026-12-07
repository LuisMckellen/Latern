"""The local file fetcher reads inside the allowed roots only (I4), and only text."""
import os
from pathlib import Path

import pytest

from lantern.fetchers.base import NoData
from lantern.fetchers.local import MAX_FILE_BYTES, read_file


@pytest.fixture
def root(tmp_path: Path) -> Path:
    r = tmp_path / "root"
    r.mkdir()
    return r


def code(path: str, roots: list[Path]) -> str:
    with pytest.raises(NoData) as e:
        read_file(path, roots)
    return e.value.code


def test_a_text_file_inside_the_root_is_read(root: Path) -> None:
    (root / "notes.txt").write_text("alpha\nbeta\n", encoding="utf-8")
    assert read_file(str(root / "notes.txt"), [root]) == "alpha\nbeta\n"


def test_tilde_is_expanded_to_home(root: Path, tmp_path: Path) -> None:
    home = Path(os.environ["HOME"])
    (home / "r.md").write_text("hi", encoding="utf-8")
    assert read_file("~/r.md", [home]) == "hi"


def test_a_path_outside_every_root_is_refused(root: Path, tmp_path: Path) -> None:
    other = tmp_path / "elsewhere.txt"
    other.write_text("x", encoding="utf-8")
    assert code(str(other), [root]) == "file_outside"


def test_dot_dot_cannot_climb_out_of_the_root(root: Path, tmp_path: Path) -> None:
    (tmp_path / "up.txt").write_text("x", encoding="utf-8")
    assert code(str(root / ".." / "up.txt"), [root]) == "file_outside"
    assert code(str(root / "sub" / ".." / ".." / "up.txt"), [root]) == "file_outside"


def test_a_symlink_that_leaves_the_root_is_refused(root: Path, tmp_path: Path) -> None:
    target = tmp_path / "outside.txt"
    target.write_text("secret", encoding="utf-8")
    (root / "link.txt").symlink_to(target)
    assert code(str(root / "link.txt"), [root]) == "file_outside"
    (root / "dirlink").symlink_to(tmp_path)
    assert code(str(root / "dirlink" / "outside.txt"), [root]) == "file_outside"


def test_a_symlink_that_stays_inside_the_root_is_fine(root: Path) -> None:
    (root / "real.txt").write_text("ok", encoding="utf-8")
    (root / "alias.txt").symlink_to(root / "real.txt")
    assert read_file(str(root / "alias.txt"), [root]) == "ok"


def test_a_root_prefix_that_is_only_a_name_prefix_is_not_inside(root: Path, tmp_path: Path) -> None:
    sibling = tmp_path / "root-evil"
    sibling.mkdir()
    (sibling / "a.txt").write_text("x", encoding="utf-8")
    assert code(str(sibling / "a.txt"), [root]) == "file_outside"


def test_no_roots_means_nothing_is_readable(root: Path) -> None:
    (root / "a.txt").write_text("x", encoding="utf-8")
    assert code(str(root / "a.txt"), []) == "file_outside"


def test_missing_file_directory_and_fifo_are_no_data(root: Path) -> None:
    assert code(str(root / "nope.txt"), [root]) == "file_missing"
    (root / "d").mkdir()
    assert code(str(root / "d"), [root]) == "file_not_regular"
    os.mkfifo(root / "pipe")
    assert code(str(root / "pipe"), [root]) == "file_not_regular"  # never opened, so it cannot hang


def test_size_limit_minus_one_limit_plus_one(root: Path) -> None:
    for size, ok in ((MAX_FILE_BYTES - 1, True), (MAX_FILE_BYTES, True), (MAX_FILE_BYTES + 1, False)):
        p = root / f"f{size}.txt"
        p.write_bytes(b"a" * size)
        if ok:
            assert len(read_file(str(p), [root])) == size
        else:
            assert code(str(p), [root]) == "file_too_large"


def test_binary_and_non_utf8_files_are_no_data(root: Path) -> None:
    (root / "nul.txt").write_bytes(b"abc\x00def")
    (root / "latin.txt").write_bytes("caf\xe9".encode("latin-1"))
    assert code(str(root / "nul.txt"), [root]) == "file_not_text"
    assert code(str(root / "latin.txt"), [root]) == "file_not_text"


def test_an_empty_file_is_empty_text(root: Path) -> None:
    (root / "e.txt").write_bytes(b"")
    assert read_file(str(root / "e.txt"), [root]) == ""


@pytest.mark.parametrize("bad", ["", "a\x00b", "x" * 5000])
def test_a_junk_path_is_no_data_not_a_crash(root: Path, bad: str) -> None:
    with pytest.raises(NoData):
        read_file(bad, [root])
