"""Mutation slice for the address check. A zone id is refused even on a global address, and the checks after `is_global` still hold
when `is_global` itself is wrong. Python's table behind is_global has changed between releases (3.12.4 and 3.13 moved whole ranges),
so each flag is tested on its own, on an address whose is_global is forced to True."""
import ipaddress
from typing import Any

import pytest

from lantern.mowe.address import is_public, parse_ip

FLAGS4 = ["is_private", "is_multicast", "is_reserved", "is_loopback", "is_link_local", "is_unspecified"]
FLAGS6 = [*FLAGS4, "is_site_local"]


def forced(base: type, value: str, *, is_global: bool, flag: str | None = None) -> Any:
    """An address of the real class whose is_global (and at most one flag) give the answer the test picks."""
    attrs = {"is_global": property(lambda self: is_global)}
    for f in FLAGS6 if base is ipaddress.IPv6Address else FLAGS4:
        attrs[f] = property(lambda self, on=(f == flag): on)
    return type("Forced", (base,), attrs)(value)


@pytest.mark.parametrize("text", ["2606:4700::1%1", "2606:4700::1%eth0", "8.8.8.8%1"])
def test_a_zone_id_is_refused_even_on_a_global_address(text: str) -> None:
    assert parse_ip(text) is None
    assert parse_ip(text.split("%")[0]) is not None  # control: without the zone id it is an address


@pytest.mark.parametrize("flag", FLAGS4)
def test_each_ipv4_flag_refuses_even_when_is_global_says_yes(flag: str) -> None:
    assert is_public(forced(ipaddress.IPv4Address, "8.8.8.8", is_global=True)) is True  # control
    assert is_public(forced(ipaddress.IPv4Address, "8.8.8.8", is_global=True, flag=flag)) is False


@pytest.mark.parametrize("flag", FLAGS6)
def test_each_ipv6_flag_refuses_even_when_is_global_says_yes(flag: str) -> None:
    assert is_public(forced(ipaddress.IPv6Address, "2606:4700::1", is_global=True)) is True  # control
    assert is_public(forced(ipaddress.IPv6Address, "2606:4700::1", is_global=True, flag=flag)) is False


@pytest.mark.parametrize("base, value", [(ipaddress.IPv4Address, "8.8.8.8"), (ipaddress.IPv6Address, "2606:4700::1")], ids=["v4", "v6"])
def test_not_global_is_refused_even_with_no_flag_set(base: type, value: str) -> None:
    assert is_public(forced(base, value, is_global=False)) is False


@pytest.mark.parametrize("value", ["2001::1", "2001:0:ffff::1", "4000::1", "fc00::1", "::2"], ids=["teredo", "teredo-end", "outside-2000", "ula", "low"])
def test_teredo_and_addresses_outside_2000_slash_3_are_refused_even_when_is_global_says_yes(value: str) -> None:
    assert is_public(forced(ipaddress.IPv6Address, value, is_global=True)) is False
