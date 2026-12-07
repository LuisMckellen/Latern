"""Seen-before: same arXiv id or DOI = same item; else normalised-title similarity >= threshold (only when a side has no id)."""
import pytest

from lantern.seen import DEFAULT_TITLE_THRESHOLD, ItemRef, extract_ids, normalise_id, normalise_title, same_item, title_similarity


@pytest.mark.parametrize("raw, want", [
    ("arXiv:2401.01234", "arxiv:2401.01234"),
    ("https://arxiv.org/abs/2401.01234v3", "arxiv:2401.01234"),
    ("https://arxiv.org/pdf/2401.01234v2.pdf", "arxiv:2401.01234"),
    ("2401.01234v12", "arxiv:2401.01234"),
    ("cs/0101001", "arxiv:cs/0101001"),
    ("https://arxiv.org/abs/cs.LG/0101001v2", "arxiv:cs/0101001"),
    ("https://doi.org/10.1145/3548606.3560675", "doi:10.1145/3548606.3560675"),
    ("DOI:10.1145/3548606.3560675", "doi:10.1145/3548606.3560675"),
    ("10.1145/ABC.DEF", "doi:10.1145/abc.def"),
])
def test_normalise_id(raw, want):
    assert normalise_id(raw) == want


@pytest.mark.parametrize("raw", ["", "   ", "hello", "2401.1", "10.12/", "https://example.com/abs/123"])
def test_normalise_id_rejects_non_ids(raw):
    assert normalise_id(raw) is None


def test_extract_ids_finds_ids_in_urls_and_text():
    found = extract_ids("https://arxiv.org/abs/2401.01234v2", "also doi:10.1145/3548606.3560675 and arXiv:2401.01234")
    assert found == frozenset({"arxiv:2401.01234", "doi:10.1145/3548606.3560675"})
    assert extract_ids("https://example.com/blog", "no ids here, version 2024.5") == frozenset()


def test_normalise_title():
    assert normalise_title("  Label  Models: Under—Correlated Rules! ") == "label models under correlated rules"
    assert normalise_title("Ｃａｆé 🎵") == normalise_title("café 🎵")
    assert normalise_title("") == ""


def test_title_similarity_bounds():
    assert title_similarity("a b c", "a b c") == 1.0
    assert title_similarity("", "") == 0.0            # nothing to compare is never "the same"
    assert title_similarity("abc", "") == 0.0
    assert 0.0 < title_similarity("weak supervision", "weak labels") < 1.0


def test_same_arxiv_id_is_one_item_whatever_the_title():
    a = ItemRef("A paper", extract_ids("https://arxiv.org/abs/2401.01234v1"))
    b = ItemRef("Completely different words", extract_ids("arXiv:2401.01234v2"))
    assert same_item(a, b)


def test_same_doi_is_one_item():
    a = ItemRef("X", frozenset({"doi:10.1/abc"}))
    b = ItemRef("Y", frozenset({"doi:10.1/abc", "arxiv:2401.00001"}))
    assert same_item(a, b)


def test_false_merge_two_papers_with_near_titles_and_different_ids_stay_apart():
    a = ItemRef("Label models under correlated rules", frozenset({"arxiv:2401.00001"}))
    b = ItemRef("Label models under correlated rule", frozenset({"arxiv:2401.00002"}))
    assert title_similarity(a.title, b.title) >= DEFAULT_TITLE_THRESHOLD
    assert not same_item(a, b)


def test_blog_without_id_merges_with_paper_by_title_at_or_above_threshold():
    blog = ItemRef("Label Models Under Correlated Rules", frozenset())
    paper = ItemRef("Label models under correlated rules", frozenset({"arxiv:2401.00001"}))
    assert same_item(blog, paper) and same_item(paper, blog)


def test_threshold_is_a_parameter_and_the_boundary_holds():
    a = ItemRef("abcdefghij", frozenset())
    b = ItemRef("abcdefghix", frozenset())          # 0.9 similar
    sim = title_similarity(a.title, b.title)
    assert same_item(a, b, threshold=sim)
    assert not same_item(a, b, threshold=sim + 0.001)


def test_empty_titles_never_merge():
    assert not same_item(ItemRef("", frozenset()), ItemRef("", frozenset()))
    assert not same_item(ItemRef("!!!", frozenset()), ItemRef("???", frozenset()))
