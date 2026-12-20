"""Address guard for URLs taken from scraped pages and feeds: keep requests off the user's own
machine and network (loopback, link-local such as cloud metadata, private LAN ranges).

``public_url`` is the static check (scheme, credentials, port, local names, IP literals and
short IP forms). ``safe_url`` adds a DNS check: every address the host resolves to must be
public, so a public-looking name pointing at 127.0.0.1 or 10.x is refused too. A name that does
not resolve (or whose lookup times out) is refused: a slow or failing first lookup must not let a
second lookup answer with a private address.

DNS rebinding: the URL check and the connection would otherwise resolve the name twice, and a
hostile DNS server can answer differently the second time. ``PinnedBackend`` closes that gap: it
is the network backend of the HTTP clients (``pinned_transport``), resolves the name once at
connect time, refuses unless every address is public, and connects to that vetted IP. TLS still
uses the host name (SNI, certificate check) and the Host header is untouched: httpcore passes
the original origin on, only the TCP connect target changes.
"""

import ipaddress
import re
import socket
import threading
import typing
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

import httpcore
import httpx

RESOLVE_TIMEOUT = 5.0
_getaddrinfo = socket.getaddrinfo  # module-level so tests can stub DNS
_NUMERIC_TLD = re.compile(r"\d+|0x[0-9a-f]*")
_LOCAL_HOSTS = re.compile(r"(?:^|\.)(?:localhost|local|internal|lan|home|arpa)$")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")  # RFC 6052: the IPv4 address is the last 32 bits

# ::/96 (IPv4-compatible, deprecated: ::127.0.0.1) and 64:ff9b:1::/48 (RFC 8215 local-use NAT64)
_IPV6_REFUSED = (ipaddress.ip_network("::/96"), ipaddress.ip_network("64:ff9b:1::/48"))

Addresses = Callable[[str], list[str]]


def _public_ip(address: str) -> bool:
    """Whether an IP address is on the public internet. An IPv6 address that wraps an IPv4 one
    (NAT64 64:ff9b::/96, 6to4 2002::/16) is public only when the IPv4 address inside is: the
    wrapped address is what a NAT64 gateway or 6to4 relay connects to. Raises ValueError."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if any(ip in net for net in _IPV6_REFUSED):
            return False
        wrapped = ip.sixtofour
        if wrapped is None and ip in _NAT64:
            wrapped = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if wrapped is not None:
            # judged by the wrapped IPv4 alone: newer Pythons call all of 2002::/16 non-global
            return wrapped.is_global
    return ip.is_global and not ip.is_multicast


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
        return _public_ip(host)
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
            if not _public_ip(raw.split("%", 1)[0]):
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


class PinnedBackend(httpcore.NetworkBackend):
    """httpcore network backend that resolves once, vets every address, and connects to the
    vetted IP itself, so a second (rebinding) DNS answer can never pick the peer."""

    def __init__(
        self,
        inner: httpcore.NetworkBackend | None = None,
        addresses: Addresses | None = None,
    ) -> None:
        self._inner = inner or httpcore.SyncBackend()
        self._addresses = addresses or host_addresses

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[typing.Any] | None = None,
    ) -> httpcore.NetworkStream:
        found = [raw.split("%", 1)[0] for raw in self._addresses(host)]
        if not found or not all(_public_ip_text(raw) for raw in found):
            raise httpcore.ConnectError(f"{host}: no public address; connection refused")
        error: httpcore.ConnectError | None = None
        for ip in found:
            try:
                return self._inner.connect_tcp(
                    ip,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except httpcore.ConnectError as exc:
                error = exc
        assert error is not None  # found is non-empty
        raise error


def _public_ip_text(raw: str) -> bool:
    try:
        return _public_ip(raw)
    except ValueError:
        return False


def pinned_transport(**kwargs: typing.Any) -> httpx.HTTPTransport:
    """An ``httpx.HTTPTransport`` (same arguments) whose connections go through ``PinnedBackend``.
    httpx offers no public hook for the backend, so it is set on the transport's httpcore pool;
    a test fails if a future httpx moves it."""
    transport = httpx.HTTPTransport(**kwargs)
    pool = transport._pool
    if not isinstance(pool, httpcore.ConnectionPool):
        raise RuntimeError("httpx no longer exposes its httpcore connection pool; cannot pin")  # noqa: TRY004
    pool._network_backend = PinnedBackend()
    return transport
