"""Findings 12-14 of the chat-A code review: ids in DOIs with a query, arXiv DOIs, punctuation after an id."""
from lantern.seen import ItemRef, extract_ids, same_item


def test_r12_a_doi_with_a_query_or_fragment_is_the_same_doi():
    plain = extract_ids("https://doi.org/10.1000/abc")
    assert extract_ids("https://doi.org/10.1000/abc?utm_source=feed") == plain
    assert extract_ids("https://doi.org/10.1000/abc#ref") == plain
    assert plain == {"doi:10.1000/abc"}


def test_r13_an_arxiv_doi_and_the_arxiv_url_are_the_same_paper():
    a = ItemRef("Attention Is All You Need", extract_ids("https://doi.org/10.48550/arXiv.1706.03762"))
    b = ItemRef("Attention Is All You Need", extract_ids("https://arxiv.org/abs/1706.03762"))
    assert a.ids == {"arxiv:1706.03762"}
    assert same_item(a, b)


def test_r13_two_different_arxiv_papers_still_do_not_merge():
    a = ItemRef("Same title", extract_ids("https://doi.org/10.48550/arXiv.1706.03762"))
    b = ItemRef("Same title", extract_ids("https://arxiv.org/abs/1706.03763"))
    assert not same_item(a, b)


def test_r14_an_arxiv_id_followed_by_punctuation_is_found():
    assert extract_ids("see arXiv:2401.12345.") == {"arxiv:2401.12345"}
    assert extract_ids("see arXiv:2401.12345, and") == {"arxiv:2401.12345"}
    assert extract_ids("read https://arxiv.org/abs/1706.03762, then") == {"arxiv:1706.03762"}
    assert extract_ids("read https://arxiv.org/abs/1706.03762.") == {"arxiv:1706.03762"}
