"""The README auditor's detector: a number with no results file. Pure text plus a temp folder; no network, no clock."""
import os
from pathlib import Path

import pytest

from lantern.fetchers.audit import MAX_LINES, claims_of, find_readme, unbacked
from lantern.fetchers.base import NoData


def repo(tmp_path: Path, readme: str, files: tuple[str, ...] = ()) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    for f in files:
        p = tmp_path / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("results\n", encoding="utf-8")
    return tmp_path


def numbers(readme: str) -> list[str]:
    return [c.number for c in claims_of(readme)]


@pytest.mark.parametrize("line,number", [
    ("The label model reaches 93.5% accuracy on the test set.", "93.5%"),
    ("It is 3x faster than the baseline.", "3x"),
    ("About 2.5× less memory.", "2.5×"),
    ("We run 1,204 tests on every commit.", "1,204 tests"),
    ("Accuracy 0.93 on the held-out split.", "0.93"),
    ("- F1: 0.871", "0.871"),
])
def test_a_number_claim_is_found(line: str, number: str) -> None:
    assert numbers(line) == [number]


@pytest.mark.parametrize("line", [
    "Needs Python 3.12 and v1.4.2 of the tool.",
    "Released on 2031-01-02 at 10:30.",
    "Listens on 127.0.0.1:8500.",
    "See https://example.org/results/93%25 for details.",
    "Run `pytest --cov=95%` first.",
    "Version 2.0 is out; the 3rd slice ships next.",
    "Step 3. Then step 4.",
    "",
])
def test_things_that_look_like_numbers_but_are_not_claims_are_skipped(line: str) -> None:
    assert numbers(line) == []


def test_a_fenced_block_is_not_a_claim() -> None:
    text = "intro\n```\n99% of everything\n```\n~~~sh\n5x faster\n~~~\nafter: 7% done\n"
    assert numbers(text) == ["7%"]


def test_an_unclosed_fence_hides_the_rest_not_the_whole_file() -> None:
    assert numbers("12% before\n```\n99% inside, never closed\n") == ["12%"]


def test_a_claim_with_a_link_to_a_file_in_the_repo_is_backed(tmp_path: Path) -> None:
    root = repo(tmp_path, "Reaches 93.5% accuracy ([results](results/run1.json)).\nAlso 80% recall.\n", ("results/run1.json",))
    assert [c.number for c in unbacked(claims_of((root / "README.md").read_text()), root)] == ["80%"]


@pytest.mark.parametrize("target", [
    "results/missing.json",           # no such file
    "../outside.json",                # leaves the repo
    "/etc/passwd",                    # absolute
    "https://example.org/r.json",     # a web page cannot be checked, so it backs nothing
    "results",                        # a folder is not a results file
    "mailto:a@b.c",
    "results/run1.json\x00",
    "",
])
def test_a_link_that_is_not_an_existing_file_inside_the_repo_backs_nothing(tmp_path: Path, target: str) -> None:
    root = repo(tmp_path / "r", f"Reaches 93.5% accuracy ([results]({target})).\n", ("results/run1.json",))
    (tmp_path / "outside.json").write_text("x", encoding="utf-8")
    assert [c.number for c in unbacked(claims_of((root / "README.md").read_text()), root)] == ["93.5%"]


def test_a_symlink_that_leaves_the_repo_backs_nothing(tmp_path: Path) -> None:
    out = tmp_path / "secret.json"
    out.write_text("x", encoding="utf-8")
    root = repo(tmp_path / "r", "Reaches 93.5% ([r](link.json)).\n")
    os.symlink(out, root / "link.json")
    assert len(unbacked(claims_of((root / "README.md").read_text()), root)) == 1


def test_a_link_with_an_anchor_or_query_still_backs_when_the_file_exists(tmp_path: Path) -> None:
    root = repo(tmp_path, "Reaches 93.5% ([r](results/run1.json#L3)) and 4x ([r](results/run1.json?raw=1)).\n", ("results/run1.json",))
    assert unbacked(claims_of((root / "README.md").read_text()), root) == []


def test_two_claims_on_one_line_are_two_claims_and_one_link_backs_both(tmp_path: Path) -> None:
    root = repo(tmp_path, "93% accuracy and 4x speed ([r](r.json)).\nplain 5% here\n", ("r.json",))
    cs = claims_of((root / "README.md").read_text())
    assert [c.number for c in cs] == ["93%", "4x", "5%"] and [c.number for c in unbacked(cs, root)] == ["5%"]


def test_a_claim_has_a_stable_key_that_ignores_spacing_and_line_moves() -> None:
    a = claims_of("intro\n\n- Reaches   93.5%  accuracy.\n")[0]
    b = claims_of("- Reaches 93.5% accuracy.\n")[0]
    assert a.key == b.key and a.line_no == 3 and b.line_no == 1


def test_a_huge_readme_is_read_only_up_to_the_line_cap() -> None:
    text = "\n".join(["filler"] * (MAX_LINES + 10) + ["99% late claim"])
    assert numbers(text) == []


def test_a_very_long_line_is_capped_and_still_has_a_key() -> None:
    [c] = claims_of("94% " + "x" * 50_000)
    assert len(c.key) < 400 and len(c.text) <= 200


# ---- the file itself
def test_no_readme_is_a_no_data_verdict_with_a_code(tmp_path: Path) -> None:
    with pytest.raises(NoData) as e:
        find_readme(tmp_path)
    assert e.value.code == "readme_missing"


def test_a_readme_that_is_a_folder_or_binary_or_too_big_is_no_data(tmp_path: Path) -> None:
    (tmp_path / "README.md").mkdir()
    with pytest.raises(NoData):
        find_readme(tmp_path)
    (tmp_path / "README.md").rmdir()
    (tmp_path / "README.md").write_bytes(b"abc\x00def")
    with pytest.raises(NoData) as e:
        find_readme(tmp_path)
    assert e.value.code == "file_not_text"
    (tmp_path / "README.md").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    with pytest.raises(NoData) as e2:
        find_readme(tmp_path)
    assert e2.value.code == "file_too_large"


def test_a_readme_that_is_a_symlink_out_of_the_folder_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "other.md"
    outside.write_text("99% secret\n", encoding="utf-8")
    root = tmp_path / "r"
    root.mkdir()
    os.symlink(outside, root / "README.md")
    with pytest.raises(NoData) as e:
        find_readme(root)
    assert e.value.code == "file_outside"


def test_readme_md_is_preferred_to_a_bare_readme(tmp_path: Path) -> None:
    (tmp_path / "README").write_text("1% old\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("2% new\n", encoding="utf-8")
    assert find_readme(tmp_path)[0] == "README.md"


@pytest.mark.parametrize("link", ["results/run%201.csv", "<results/run 1.csv>", "<results/run%201.csv>", "results/run%201.csv#top"])
def test_a_link_to_a_file_with_a_space_backs_the_claim_however_it_is_written(tmp_path: Path, link: str) -> None:
    root = repo(tmp_path, f"Accuracy 93.5% ([log]({link})).\n", ("results/run 1.csv",))
    assert unbacked(claims_of((root / "README.md").read_text()), root) == []


def test_an_encoded_dot_dot_still_cannot_leave_the_folder(tmp_path: Path) -> None:
    root = repo(tmp_path / "in", "Accuracy 93.5% ([log](%2e%2e/out.csv)).\n")
    (tmp_path / "out.csv").write_text("x", encoding="utf-8")
    assert len(unbacked(claims_of((root / "README.md").read_text()), root)) == 1
