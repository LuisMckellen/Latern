"""Is this address one Möwe may connect to? Only global unicast addresses pass; everything private, local, reserved or tunnelled to such a place is refused."""
import ipaddress
from collections.abc import Sequence
from typing import Any

from .errors import FetchFailed, Refused

IPv4 = ipaddress.IPv4Address
IPv6 = ipaddress.IPv6Address
_GLOBAL_V6 = ipaddress.IPv6Network("2000::/3")
_TEREDO = ipaddress.IPv6Network("2001::/32")


def parse_ip(text: object) -> IPv4 | IPv6 | None:
    """A strictly written address (no spaces, no zone id, no prefix), or None."""
    if not isinstance(text, str) or not text.isascii() or not text or text != text.strip() or "%" in text or "/" in text:
        return None
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def is_public(ip: IPv4 | IPv6) -> bool:
    if isinstance(ip, IPv4):
        return ip.is_global and not (ip.is_private or ip.is_multicast or ip.is_reserved or ip.is_loopback
                                     or ip.is_link_local or ip.is_unspecified)
    if ip.ipv4_mapped is not None:
        return is_public(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        return is_public(ip.sixtofour)
    if ip not in _GLOBAL_V6 or ip in _TEREDO:
        return False
    return ip.is_global and not (ip.is_private or ip.is_multicast or ip.is_reserved or ip.is_loopback
                                 or ip.is_link_local or ip.is_unspecified or ip.is_site_local)


def check_answer(host: str, answer: Any) -> list[str]:
    """The resolver's answer for `host` -> the list of address texts, all public; Refused/FetchFailed otherwise.

    One bad entry spoils the whole answer: a host that points anywhere private is not fetched at all.
    """
    if not isinstance(answer, (list, tuple)) or not answer:
        raise FetchFailed("dns", f"no address for {host}")
    bad_text = False
    for item in answer:
        ip = parse_ip(item)
        if ip is None:
            bad_text = True
        elif not is_public(ip):
            raise Refused("private_address", f"{host} points to a non-public address ({ip})")
    if bad_text:
        raise FetchFailed("dns", f"{host} gave an address that is not an address")
    return list(answer)


def pick(addresses: Sequence[str]) -> str:
    """The one address the connection is pinned to: the first the resolver gave."""
    return addresses[0]
