"""Break-it B1 and B4: robots must be matched against the bytes that go on the wire, and only the group that applies to us may refuse a site."""
import pytest

from kit.mowe_stubs import ALLOW, URL, make_world, robots
from lantern.mowe import Refused
from lantern.mowe.urlcheck import parse_url, wire_encode


@pytest.mark.parametrize("char, wired", [("{", "%7B"), ("}", "%7D"), ('"', "%22"), ("<", "%3C"), (">", "%3E"), ("`", "%60"),
                                          ("|", "%7C"), ("^", "%5E"), ("[", "%5B"), ("]", "%5D")])
def test_unsafe_ascii_in_the_target_is_escaped_before_robots_and_wire(char, wired):
    assert parse_url(f"http://www.example.org/a{char}b?q={char}").target == f"/a{wired}b?q={wired}"


def test_a_lone_percent_in_a_url_is_still_refused_and_in_a_robots_pattern_it_is_escaped():
    with pytest.raises(Refused):
        parse_url("http://www.example.org/100%/x")
    assert wire_encode("/100%/x?q=%zz") == "/100%25/x?q=%25zz"


def test_wire_encode_keeps_the_safe_set_and_valid_escapes():
    safe = "/a-b._~!$&'()*+,;=:@?%7B"
    assert wire_encode(safe) == safe


def test_b1_robots_disallow_on_the_escaped_form_blocks_the_raw_form(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("www.example.org", "/robots.txt", robots("User-agent: *\nDisallow: /a%7Bb%7D\n"))
    with pytest.raises(Refused) as e:
        w.mowe.fetch("rcp", "http://www.example.org/a{b}", ALLOW)
    assert e.value.code == "robots"


def test_b1_robots_disallow_written_raw_blocks_too(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("www.example.org", "/robots.txt", robots("User-agent: *\nDisallow: /a{b}\n"))
    with pytest.raises(Refused) as e:
        w.mowe.fetch("rcp", "http://www.example.org/a%7Bb%7D", ALLOW)
    assert e.value.code == "robots"


def test_b4_five_plus_stars_in_another_agents_group_do_not_refuse_the_site(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("www.example.org", "/robots.txt",
                   robots("User-agent: Googlebot\nDisallow: /a*b*c*d*e*f*g\n\nUser-agent: *\nDisallow:\n"))
    assert w.mowe.fetch("rcp", URL, ALLOW) > 0


def test_b4_many_rules_in_another_agents_group_do_not_refuse_the_site(tmp_path):
    w = make_world(tmp_path)
    text = "User-agent: Googlebot\n" + "".join(f"Disallow: /p{i}\n" for i in range(250)) + "\nUser-agent: *\nDisallow:\n"
    w.transport.on("www.example.org", "/robots.txt", robots(text))
    assert w.mowe.fetch("rcp", URL, ALLOW) > 0


def test_b4_the_same_limits_still_refuse_when_they_sit_in_our_group(tmp_path):
    w = make_world(tmp_path)
    w.transport.on("www.example.org", "/robots.txt", robots("User-agent: *\nDisallow: /a*b*c*d*e*f*g\n"))
    with pytest.raises(Refused) as e:
        w.mowe.fetch("rcp", URL, ALLOW)
    assert e.value.code == "robots"
    w2 = make_world(tmp_path, db="two.db")
    text = "User-agent: *\n" + "".join(f"Disallow: /p{i}\n" for i in range(250))
    w2.transport.on("www.example.org", "/robots.txt", robots(text))
    with pytest.raises(Refused):
        w2.mowe.fetch("rcp", URL, ALLOW)
