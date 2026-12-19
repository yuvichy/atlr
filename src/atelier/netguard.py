"""Address guard for URLs taken from scraped pages and feeds: keep requests off the user's own
machine and network (loopback, link-local such as cloud metadata, private LAN ranges).

``public_url`` is the static check (scheme, credentials, port, local names, IP literals and
short IP forms). ``safe_url`` adds a DNS check: every address the host resolves to must be
public, so a public-looking name pointing at 127.0.0.1 or 10.x is refused too. A name that does
not resolve (or whose lookup times out) is refused: a slow or failing first lookup must not let a
second lookup answer with a private address. Limitation: the request resolves the name again, so
a DNS-rebinding server could still answer differently the second time; pinning the connection to
the checked address would close that gap.
"""

import ipaddress
import re
import socket
import threading
from collections.abc import Callable
from urllib.parse import urlsplit

RESOLVE_TIMEOUT = 5.0
_getaddrinfo = socket.getaddrinfo  # module-level so tests can stub DNS
_NUMERIC_TLD = re.compile(r"\d+|0x[0-9a-f]*")
_LOCAL_HOSTS = re.compile(r"(?:^|\.)(?:localhost|local|internal|lan|home|arpa)$")

Addresses = Callable[[str], list[str]]


def public_url(url: str, *, https_only: bool = False, any_port: bool = False) -> bool:
    """Whether a page (or a redirect hop) may be fetched: http(s) (https with ``https_only``),
    no credentials, no explicit port unless ``any_port``, a host name that is not local, and no
    IP literal outside the public internet. No DNS lookup (see ``safe_url``)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    schemes = ("https",) if https_only else ("http", "https")
    if parts.scheme not in schemes or not host or "@" in parts.netloc:  # any userinfo
        return False
    if port is not None and not any_port:
        return False
    if _LOCAL_HOSTS.search(host):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        # A numeric last label is a short IP form the resolver still accepts (127.1).
        return "." in host and not _NUMERIC_TLD.fullmatch(host.rsplit(".", 1)[-1])


def host_addresses(host: str) -> list[str]:
    """The addresses ``host`` resolves to; empty when the lookup fails or takes longer than
    ``RESOLVE_TIMEOUT`` (getaddrinfo has no timeout, so it runs in an abandoned daemon thread)."""
    found: list[str] = []

    def lookup() -> None:
        try:
            infos = _getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            return
        found.extend(str(info[4][0]) for info in infos)

    worker = threading.Thread(target=lookup, daemon=True)
    worker.start()
    worker.join(RESOLVE_TIMEOUT)
    return list(found) if not worker.is_alive() else []


def resolves_public(host: str, *, addresses: Addresses | None = None) -> bool:
    """Whether every address of ``host`` is on the public internet (an unparsable one is not).
    False when nothing resolves: the request is refused rather than retried by the client."""
    found = (addresses or host_addresses)(host)
    if not found:
        return False
    for raw in found:
        try:
            if not ipaddress.ip_address(raw.split("%", 1)[0]).is_global:
                return False
        except ValueError:
            return False
    return True


def safe_url(
    url: str,
    *,
    https_only: bool = False,
    any_port: bool = False,
    addresses: Addresses | None = None,
) -> bool:
    """``public_url`` plus the DNS check of ``resolves_public``."""
    if not public_url(url, https_only=https_only, any_port=any_port):
        return False
    host = (urlsplit(url).hostname or "").rstrip(".")
    return resolves_public(host, addresses=addresses)
