"""End-phase review, finding 1: two titles with no id that differ only in a version number are two items (a patch release, a model point release)."""
import pytest

from lantern.seen import ItemRef, same_item


def ref(title: str) -> ItemRef:
    return ItemRef(title, frozenset())


@pytest.mark.parametrize("a, b", [
    ("Introducing Claude Opus 4.5", "Introducing Claude Opus 4.1"),
    ("rclone v1.72.1", "rclone v1.72.2"),
    ("rclone v1.72.0", "rclone v1.72.1"),
    ("Rust 1.91.0", "Rust 1.91.1"),
    ("tauri v2.9.4", "tauri v2.9.5"),
    ("@tauri-apps/cli v2.9.4", "@tauri-apps/cli v2.9.5"),
    ("Introducing GPT-5.1", "Introducing GPT-5"),
    ("Gemma 3n", "Gemma 3"),
])
def test_titles_that_differ_in_a_version_number_are_not_the_same_item(a, b):
    assert not same_item(ref(a), ref(b)) and not same_item(ref(b), ref(a))


@pytest.mark.parametrize("a, b", [
    ("Introducing Claude Opus 4.5", "introducing claude opus 4.5!"),
    ("Label Models Under Correlated Rules", "Label models under correlated rules"),
    ("Gemma 3n", "gemma 3n"),
])
def test_the_same_numbers_with_a_near_title_still_merge(a, b):
    assert same_item(ref(a), ref(b))


def test_a_number_on_one_side_only_does_not_block_a_merge_of_a_blog_and_its_paper():
    assert same_item(ref("Label Models Under Correlated Rules"), ItemRef("Label models under correlated rules", frozenset({"arxiv:2401.00001"})))
