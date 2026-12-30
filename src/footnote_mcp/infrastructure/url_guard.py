"""Decides which URLs the server may fetch on a caller's behalf.

Only http(s) is ever fetched: Chromium would otherwise open ``file://`` paths.
The hosted server also refuses non-public addresses, so that an API key does not
grant access to the network the server runs in. Local stdio use keeps them,
because reading a page from localhost is legitimate there.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from urllib.parse import urlsplit

BLOCK_PRIVATE_ENV = "FOOTNOTE_BLOCK_PRIVATE_NETWORK"

# Browsers and curl disagree with urlsplit about these, so the host checked here
# might not be the host contacted.
_AMBIGUOUS_CHARS_RE = re.compile(r"[\\\s\x00-\x1f\x7f]")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class BlockedURLError(ValueError):
    """The URL is outside what this server may fetch."""


def private_network_blocked() -> bool:
    return os.getenv(BLOCK_PRIVATE_ENV, "0").strip().lower() in ("1", "true", "yes", "on")


def is_public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.strip("[]").split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if ip in _NAT64:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded:
            return is_public_ip(str(embedded))
    return ip.is_global and not ip.is_multicast


def check_url(url: str) -> None:
    """Raise BlockedURLError unless ``url`` may be requested."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError as exc:
        raise BlockedURLError("invalid URL") from exc
    if parts.scheme not in ("http", "https") or not host or _AMBIGUOUS_CHARS_RE.search(url):
        raise BlockedURLError("only valid http and https URLs can be fetched")
    if not private_network_blocked():
        return
    try:
        addresses = {str(info[4][0]) for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError) as exc:
        raise BlockedURLError(f"cannot resolve host {host}") from exc
    if not addresses or not all(is_public_ip(address) for address in addresses):
        raise BlockedURLError(f"{host} is not a public address")


def check_connected_ip(address: str) -> None:
    """Check the address a response really came from.

    Covers redirects and DNS answers that changed after ``check_url``.
    """
    if private_network_blocked() and not is_public_ip(address):
        raise BlockedURLError("the response came from a non-public address")
