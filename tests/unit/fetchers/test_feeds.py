"""RSS, arXiv and GitHub release feeds from recorded-format fixtures. A feed body is data: it never reaches the network or the disk."""
import builtins
import urllib.request

import pytest
from kit.fetch_kit import fixture

from lantern.fetchers.base import NoData
from lantern.fetchers.feeds import parse_feed


def keys(entries) -> list[str]:
    return [e.key for e in entries]


def test_rss_entries_keyed_by_guid_with_plain_text() -> None:
    entries = parse_feed(fixture("rss_v1.xml"))
    assert keys(entries) == ["https://blog.example.org/label-models", "post-2"]
    first = entries[0]
    assert first.title == "Label models without labels"
    assert first.url == "https://blog.example.org/label-models"
    assert "weak supervision" in first.text
    assert "<" not in first.text and "alert" not in first.text


def test_arxiv_key_is_the_id_without_the_version() -> None:
    v1 = parse_feed(fixture("arxiv_v1.atom"))
    v2 = parse_feed(fixture("arxiv_v2.atom"))
    assert keys(v1) == ["arxiv:2401.00001", "arxiv:2401.00002"]
    assert "arxiv:2401.00001" in keys(v2)  # v2 of a known paper is the same key
    assert v2[0].title == "On-device Cascades"


def test_github_releases_key_is_the_entry_id() -> None:
    entries = parse_feed(fixture("releases_v2.atom"))
    assert keys(entries) == ["tag:github.com,2008:Repository/1/v1.2.4", "tag:github.com,2008:Repository/1/v1.2.3"]
    assert entries[0].title == "v1.2.4"
    assert entries[0].url.endswith("/releases/tag/v1.2.4")
    assert "<" not in entries[0].text


def test_an_entry_with_no_id_falls_back_to_link_then_title() -> None:
    body = ("<rss version='2.0'><channel><title>t</title>"
            "<item><title>only a title</title></item>"
            "<item><title>with link</title><link>https://blog.example.org/l</link></item></channel></rss>")
    assert keys(parse_feed(body)) == ["only a title", "https://blog.example.org/l"]


def test_an_entry_with_nothing_to_key_on_is_skipped() -> None:
    body = "<rss version='2.0'><channel><title>t</title><item><description>x</description></item><item><title>ok</title></item></channel></rss>"
    assert keys(parse_feed(body)) == ["ok"]


@pytest.mark.parametrize("body", ["", "hello world, not a feed", "<html><body>hi</body></html>", "<rss version='2.0'><channel><title>t</title></channel></rss>",
                                  '{"json": true}', "\x00\x01\x02", "<rss><channel><item>"])
def test_not_a_feed_or_no_entries_is_no_data(body: str) -> None:
    with pytest.raises(NoData) as e:
        parse_feed(body)
    assert e.value.code in {"not_a_feed", "empty_feed"}


def test_entry_count_is_capped() -> None:
    items = "".join(f"<item><title>t{i}</title><guid>g{i}</guid></item>" for i in range(250))
    entries = parse_feed(f"<rss version='2.0'><channel><title>t</title>{items}</channel></rss>")
    assert len(entries) == 200


def test_a_feed_body_that_is_a_url_or_a_path_is_never_fetched_or_opened(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    secret = tmp_path / "secret.xml"
    secret.write_text("<rss version='2.0'><channel><title>t</title><item><title>leak</title><guid>leak</guid></item></channel></rss>")

    def boom(*a, **k):
        raise AssertionError("the feed body reached the network or the disk")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    real_open = builtins.open

    def guarded(file, *a, **k):
        if str(file) == str(secret):
            boom()
        return real_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", guarded)
    for body in ("http://169.254.169.254/latest/meta-data/", "https://blog.example.org/feed.xml", str(secret), f"file://{secret}"):
        with pytest.raises(NoData):
            parse_feed(body)


def test_an_external_entity_is_not_resolved(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a, **k):
        raise AssertionError("an entity reached the network")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    entries = parse_feed(fixture("feed_xxe.xml"))
    for e in entries:
        assert "root:" not in e.title + e.text
        assert "meta-data" not in e.title + e.text
