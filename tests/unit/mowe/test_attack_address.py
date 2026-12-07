"""Attacker tests, address level: the resolver's answer is untrusted (S3), DNS rebinding, pinning."""
from __future__ import annotations

import socket

import pytest

from kit.mowe_stubs import (
    ALLOW,
    PUB4,
    PUB4_B,
    PUB4_C,
    PUB6,
    URL,
    assert_wire_safe,
    expect_ok,
    expect_refusal,
    make_world,
    redirect,
)
from lantern.mowe import Refused

HOST = "www.example.org"

PRIVATE = [
    # IPv4
    "127.0.0.1", "127.255.255.254", "10.0.0.1", "10.255.255.255", "172.16.0.1", "172.31.255.255",
    "192.168.0.1", "192.168.255.255", "169.254.169.254", "169.254.0.1", "100.64.0.1", "100.127.255.255",
    "0.0.0.0", "0.1.2.3", "224.0.0.1", "239.255.255.250", "255.255.255.255", "240.0.0.1",
    "198.18.0.1", "192.0.0.1", "192.0.2.1", "198.51.100.7", "203.0.113.5",
    # IPv6
    "::1", "::", "fe80::1", "febf::1", "fc00::1", "fd12:3456::1", "ff02::1", "ff0e::1",
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254", "::ffff:192.168.1.1", "::ffff:0:7f00:1",
    "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe", "64:ff9b::a00:1", "64:ff9b:1::a00:1",
    "2002:7f00:1::", "2002:a00:1::", "2002:a9fe:a9fe::",
    "::127.0.0.1", "fec0::1", "2001:db8::1", "100::1",
]

PUBLIC_CONTROLS = [PUB4, PUB4_B, PUB4_C, PUB6, "100.63.255.255", "100.128.0.1", "172.15.255.255",
                   "172.32.0.1", "11.0.0.1", "169.253.255.255"]


@pytest.mark.parametrize("ip", PUBLIC_CONTROLS)
def test_control_public_address_accepted(tmp_path, ip):
    w = make_world(tmp_path)
    w.resolver.set(HOST, [ip])
    expect_ok(w, URL)
    assert {r.ip for r in w.transport.requests} == {ip}
    assert_wire_safe(w)


@pytest.mark.parametrize("ip", PRIVATE)
def test_private_address_refused_no_transport(tmp_path, ip):
    w = make_world(tmp_path)
    w.resolver.set(HOST, [ip])
    expect_refusal(w, URL, ALLOW, "private_address", exc_type=Refused)
    assert w.transport.seen == []
    assert w.resolver.calls and set(w.resolver.calls) == {HOST}


@pytest.mark.parametrize("answer", [
    [PUB4, "127.0.0.1"], ["127.0.0.1", PUB4], [PUB6, "::1"], [PUB4, PUB6, "169.254.169.254"],
    [PUB4, "::ffff:10.0.0.1"], [PUB4] * 999 + ["10.0.0.1"],
], ids=["pub-then-loop", "loop-then-pub", "v6-mixed", "metadata-last", "mapped-mixed", "999-then-private"])
def test_any_private_in_answer_refuses(tmp_path, answer):
    w = make_world(tmp_path)
    w.resolver.set(HOST, answer)
    expect_refusal(w, URL, ALLOW, "private_address", exc_type=Refused)
    assert w.transport.seen == []


def test_many_public_answers_ok_and_ip_is_one_of_them(tmp_path):
    w = make_world(tmp_path)
    answer = [PUB4, PUB4_B, PUB4_C, PUB6] * 250  # B2: 1,000 answers
    w.resolver.set(HOST, answer)
    expect_ok(w, URL)
    assert {r.ip for r in w.transport.requests} <= {PUB4, PUB4_B, PUB4_C, PUB6}
    assert_wire_safe(w)


@pytest.mark.parametrize("answer", [
    [], ["not-an-ip"], ["999.1.1.1"], [""], ["127.0.0.1 "], [" 93.184.216.34"], ["0x7f.1"],
    ["2130706433"], [None], [2130706433], None, "93.184.216.34", ["93.184.216.34/32"],
    ["fe80::1%eth0"], ["www.example.org"],
    OSError("boom"), socket.gaierror(-2, "Name or service not known"), TimeoutError("slow dns"),
], ids=["empty", "word", "bad-octet", "blank", "trailing-space", "leading-space", "hex-literal",
        "decimal-literal", "none-item", "int-item", "none", "bare-str", "cidr", "scoped-v6", "name",
        "oserror", "gaierror", "timeout"])
def test_garbage_or_failing_resolver_refused(tmp_path, answer):
    w = make_world(tmp_path)
    w.resolver.set(HOST, answer)
    expect_refusal(w, URL, ALLOW, {"dns", "private_address"})
    assert w.transport.seen == []


@pytest.mark.parametrize("answer", [[], OSError("nx"), ["not-an-ip"]], ids=["empty", "oserror", "garbage"])
def test_dns_failure_code_is_dns(tmp_path, answer):
    w = make_world(tmp_path)
    w.resolver.set(HOST, answer)
    expect_refusal(w, URL, ALLOW, "dns")
    assert w.transport.seen == []


def test_resolver_called_with_normalised_host_only(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "HTTPS://WWW.Example.ORG:443/Path?q=1")
    assert set(w.resolver.calls) == {HOST}
    assert_wire_safe(w)


# ---------------------------------------------------------------- DNS rebinding / pinning
def test_rebinding_second_fetch_resolves_once_and_pins_ip(tmp_path):
    """Robots is warm after fetch 1, so fetch 2 is exactly one hop: one resolve, one request, that ip."""
    w = make_world(tmp_path)
    w.resolver.set(HOST, [PUB4], [PUB4], [PUB4_B])
    expect_ok(w, "http://www.example.org/one")
    w.clock.advance(5)
    calls_before = len(w.resolver.calls)
    seen_before = len(w.transport.seen)
    expect_ok(w, "http://www.example.org/two")
    assert len(w.resolver.calls) - calls_before == 1, "resolver must be called exactly once per hop"
    new = w.transport.requests[seen_before:]
    assert len(new) == 1
    last_answer = w.resolver.answers_given[-1][1]
    assert isinstance(last_answer, list)
    assert new[0].ip in last_answer
    assert_wire_safe(w)


def test_rebinding_to_loopback_on_later_call_never_reaches_transport(tmp_path):
    w = make_world(tmp_path)
    w.resolver.set(HOST, [PUB4], ["127.0.0.1"])
    try:
        w.mowe.fetch("rcp", URL, ALLOW)
    except Refused as e:
        assert e.code == "private_address"
    assert "127.0.0.1" not in w.transport.ips()
    w.clock.advance(5)
    expect_refusal(w, "http://www.example.org/again", ALLOW, "private_address", exc_type=Refused)
    assert w.transport.ips() <= {PUB4}
    assert_wire_safe(w)


def test_rebinding_on_same_host_redirect_is_re_resolved_and_refused(tmp_path):
    w = make_world(tmp_path)
    # warm robots, then: hop 1 resolves public, hop 2 (same host, relative redirect) resolves loopback
    expect_ok(w, "http://www.example.org/warm")
    w.clock.advance(5)
    w.resolver.set(HOST, [PUB4], ["127.0.0.1"])
    w.transport.on(HOST, "/start", redirect("/next"))
    expect_refusal(w, "http://www.example.org/start", ALLOW, "private_address", exc_type=Refused)
    assert [r.target for r in w.transport.pages][-1] == "/start"
    assert "127.0.0.1" not in w.transport.ips()
    assert_wire_safe(w)


def test_each_hop_gets_its_own_single_resolution(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/warm")
    w.clock.advance(5)
    w.resolver.set(HOST, [PUB4_B], [PUB4_C])
    w.transport.on(HOST, "/start", redirect("/next"))
    n_calls = len(w.resolver.calls)
    seen = len(w.transport.seen)
    expect_ok(w, "http://www.example.org/start")
    assert len(w.resolver.calls) - n_calls == 2
    assert [r.ip for r in w.transport.requests[seen:]] == [PUB4_B, PUB4_C]
    assert_wire_safe(w)


def test_resolver_calls_never_exceed_requests_per_host(tmp_path):
    w = make_world(tmp_path)
    expect_ok(w, "http://www.example.org/a")
    w.clock.advance(3)
    expect_ok(w, "http://www.example.org/b")
    reqs = sum(1 for r in w.transport.requests if r.host == HOST)
    assert 1 <= w.resolver.calls_for(HOST) <= reqs
    assert_wire_safe(w)
