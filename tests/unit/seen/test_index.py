"""ItemIndex ties seen.py to the store: one paper from arXiv + a lab blog = one item with 2 sources."""
from lantern.seen import ItemIndex
from lantern.store import Store


def make(tmp_path, **kw):
    s = Store(tmp_path / "l.db")
    return s, ItemIndex(s, **kw)


def obs(s, ix, title, url, text=""):
    e = s.add_evidence("r", url, title, text)
    return ix.observe(title, url, e, text=text)


def test_arxiv_paper_and_lab_blog_become_one_item_with_two_sources(tmp_path):
    s, ix = make(tmp_path)
    a = obs(s, ix, "Label models under correlated rules", "https://arxiv.org/abs/2401.00001v1")
    b = obs(s, ix, "Label Models Under Correlated Rules", "https://lab.example/blog/label-models")
    assert a.is_new_item and not b.is_new_item and a.item_id == b.item_id
    assert len(s.item_sources(a.item_id)) == 2


def test_the_same_url_twice_is_not_a_second_source(tmp_path):
    s, ix = make(tmp_path)
    a = obs(s, ix, "T one", "https://lab.example/p")
    b = obs(s, ix, "T one", "https://lab.example/p")
    assert a.item_id == b.item_id and not b.is_new_source
    assert len(s.item_sources(a.item_id)) == 1


def test_false_merge_two_near_titles_with_different_ids_stay_two_items(tmp_path):
    s, ix = make(tmp_path)
    a = obs(s, ix, "Label models under correlated rules", "https://arxiv.org/abs/2401.00001")
    b = obs(s, ix, "Label models under correlated rule", "https://arxiv.org/abs/2401.00002")
    assert a.item_id != b.item_id


def test_blog_first_then_arxiv_merges_and_the_item_learns_the_id(tmp_path):
    s, ix = make(tmp_path)
    blog = obs(s, ix, "Cascades for cheap inference", "https://lab.example/b")
    paper = obs(s, ix, "Cascades for cheap inference", "https://arxiv.org/abs/2402.00007")
    assert blog.item_id == paper.item_id
    assert s.item_id_for_key("arxiv:2402.00007") == blog.item_id


def test_lookup_is_a_read_only_seen_before_check(tmp_path):
    s, ix = make(tmp_path)
    assert ix.lookup("Anything", "https://x.org/a") is None
    obs(s, ix, "Anything", "https://x.org/a")
    assert ix.lookup("Anything", "https://other.org/b") is not None
    assert len(s.all_items()) == 1


def test_an_unrelated_title_is_a_new_item(tmp_path):
    s, ix = make(tmp_path)
    a = obs(s, ix, "Quantised on-device inference", "https://a.org/1")
    b = obs(s, ix, "Prompt injection in agents", "https://a.org/2")
    assert a.item_id != b.item_id


def test_threshold_comes_from_the_constructor(tmp_path):
    s, ix = make(tmp_path, title_threshold=0.99)
    a = obs(s, ix, "Label models under correlated rules", "https://a.org/1")
    b = obs(s, ix, "Label models under correlated rule", "https://a.org/2")
    assert a.item_id != b.item_id
