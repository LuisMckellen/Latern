"""Store.recent_pages: the earlier fetches of one source, newest first, for the diff against the last good page."""
from lantern.store import Store


def test_newest_first_only_rows_with_a_page_for_this_recipe_and_url(tmp_path):
    s = Store(tmp_path / "l.db")
    a = s.add_page_evidence("r", "u", "one")
    s.add_evidence("r", "u", None, "refused: x")  # a refusal row has no page
    s.add_page_evidence("other", "u", "other recipe")
    s.add_page_evidence("r", "v", "other url")
    b = s.add_page_evidence("r", "u", "two")
    now = s.add_page_evidence("r", "u", "three")
    got = s.recent_pages("r", "u", before_id=now)
    assert [g["id"] for g in got] == [b, a] and [g["body"] for g in got] == ["two", "one"]
    assert set(got[0]) == {"id", "time", "body"}


def test_before_id_is_exclusive_and_the_first_fetch_has_nothing_before_it(tmp_path):
    s = Store(tmp_path / "l.db")
    a = s.add_page_evidence("r", "u", "one")
    assert s.recent_pages("r", "u", before_id=a) == []
    assert [g["id"] for g in s.recent_pages("r", "u", before_id=a + 1)] == [a]


def test_limit_caps_the_rows_and_zero_or_negative_gives_none(tmp_path):
    s = Store(tmp_path / "l.db")
    ids = [s.add_page_evidence("r", "u", f"b{i}") for i in range(5)]
    assert [g["id"] for g in s.recent_pages("r", "u", before_id=10**6, limit=2)] == ids[::-1][:2]
    assert s.recent_pages("r", "u", before_id=10**6, limit=0) == []
    assert s.recent_pages("r", "u", before_id=10**6, limit=-3) == []


def test_unknown_source_is_empty(tmp_path):
    assert Store(tmp_path / "l.db").recent_pages("nope", "u", before_id=10) == []


def test_rows_after_lists_later_rows_of_one_source_of_any_kind(tmp_path):
    s = Store(tmp_path / "l.db")
    a = s.add_page_evidence("r", "u", "one")
    other = s.add_page_evidence("r", "v", "other url")
    refusal = s.add_evidence("r", "u", None, "refused: x")
    b = s.add_page_evidence("r", "u", "two")
    assert s.rows_after("r", "u", a, limit=10) == [refusal, b]
    assert s.rows_after("r", "u", a) == [refusal]  # default limit is 1
    assert s.rows_after("r", "u", b) == [] and other not in s.rows_after("r", "u", 0, limit=10)


def test_rows_after_with_zero_or_negative_limit_or_unknown_source_is_empty(tmp_path):
    s = Store(tmp_path / "l.db")
    s.add_page_evidence("r", "u", "one")
    assert s.rows_after("r", "u", 0, limit=0) == [] and s.rows_after("r", "u", 0, limit=-2) == []
    assert s.rows_after("nope", "u", 0) == []


def test_rows_after_without_a_url_covers_every_url_of_the_recipe(tmp_path):
    s = Store(tmp_path / "l.db")
    fetch = s.add_page_evidence("r", "feed", "x")
    entry = s.add_evidence("r", "entry-url", "t", "e")
    s.add_page_evidence("other", "feed", "y")
    assert s.rows_after("r", None, fetch, limit=10) == [entry]
    assert s.rows_after("r", "feed", fetch, limit=10) == []
