"""End-phase security review M1: raw HTML from a feed (a double-encoded title) never reaches a brief or digest line as a tag."""
from lantern.brief import _bullet, clean
from lantern.fetchers.feeds import parse_feed

EVIL = ("New result &amp;lt;a href=https://evil.example/x&amp;gt;arxiv.org/abs/2412.00001&amp;lt;/a&amp;gt; "
        "&amp;lt;img src=https://evil.example/p.gif&amp;gt; &amp;lt;javascript:alert(1)&amp;gt;")
FEED = f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title><link>https://lab.example/</link><item><title>{EVIL}</title><link>https://lab.example/p</link><guid>g1</guid></item></channel></rss>'


def test_a_double_encoded_feed_title_comes_out_of_the_bullet_with_no_tag() -> None:
    title = parse_feed(FEED)[0].title
    line = _bullet(clean(title), "lab-blog", 42, "https://lab.example/p")
    assert "<a " not in line and "<img" not in line and "<javascript" not in line and "</a>" not in line
    assert line.count("<") == 1 and line.endswith("<https://lab.example/p> [ev:42]")


def test_clean_leaves_no_angle_bracket_whatever_the_text() -> None:
    assert "<" not in clean("a <b> c <https://x.example> d") and ">" not in clean("a <b> c <https://x.example> d")


def test_clean_keeps_ordinary_text_and_the_length_cap() -> None:
    assert clean("Gemma 3n: small, fast & open") == "Gemma 3n: small, fast & open"
    assert len(clean("x" * 500, 140)) == 140
