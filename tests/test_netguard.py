import socket
import threading
from typing import Any

import httpcore
import pytest

from atelier import netguard
from atelier.netguard import public_url, resolves_public, safe_url


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://lab.example.org/", True),
        ("https://8.8.8.8/", True),
        ("ftp://lab.example.org/", False),
        ("https://lab.example.org:8443/", False),
        ("http://127.0.0.1/", False),
        ("http://169.254.169.254/latest", False),
        ("http://192.168.1.1/", False),
        ("http://127.1/", False),
        ("http://localhost/", False),
    ],
)
def test_public_url_is_the_shared_static_guard(url: str, ok: bool) -> None:
    assert public_url(url) is ok


def test_any_port_allows_an_explicit_port_but_not_a_private_host() -> None:
    assert public_url("https://lab.example.org:8443/", any_port=True)
    assert not public_url("http://127.0.0.1:8000/", any_port=True)
    assert not public_url("https://lab.example.org:99999/", any_port=True)


def test_contacts_reexports_the_same_guard() -> None:
    from atelier.enrich import contacts

    assert contacts.public_url is public_url


@pytest.mark.parametrize(
    "addresses,ok",
    [
        (["93.184.216.34"], True),
        (["93.184.216.34", "10.0.0.5"], False),
        (["127.0.0.1"], False),
        (["169.254.169.254"], False),
        (["fe80::1%en0"], False),
        (["2606:4700::6810:84e5"], True),
        ([], False),  # unresolved (or lookup timed out): refused, never retried by the client
        (["not-an-ip"], False),
    ],
)
def test_resolves_public(addresses: list[str], ok: bool) -> None:
    assert resolves_public("lab.example.org", addresses=lambda _h: addresses) is ok


def test_safe_url_catches_a_public_name_that_resolves_to_a_private_address() -> None:
    assert safe_url("https://lab.example.org/", addresses=lambda _h: ["93.184.216.34"])
    assert not safe_url("https://evil.example.org/", addresses=lambda _h: ["127.0.0.1"])
    assert not safe_url("http://127.0.0.1/", addresses=lambda _h: ["93.184.216.34"])
    assert not safe_url("http://lab.example.org/", https_only=True)


def test_safe_url_uses_the_default_resolver() -> None:  # stubbed public by conftest
    assert safe_url("https://lab.example.org/")


def test_host_addresses_reads_getaddrinfo(monkeypatch: pytest.MonkeyPatch) -> None:
    def lookup(host: str, port: object, *a: Any, **k: Any) -> list[Any]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 443, 0, 0)),
        ]

    monkeypatch.setattr(netguard, "_getaddrinfo", lookup)
    assert netguard.host_addresses("x.example.org") == ["10.1.2.3", "::1"]
    assert not safe_url("https://x.example.org/")


def test_host_addresses_is_empty_on_lookup_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(host: str, port: object, *a: Any, **k: Any) -> list[Any]:
        raise socket.gaierror(socket.EAI_NONAME, "not known")

    monkeypatch.setattr(netguard, "_getaddrinfo", fails)
    assert netguard.host_addresses("nope.example.org") == []


def test_host_addresses_gives_up_after_its_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()

    def hangs(host: str, port: object, *a: Any, **k: Any) -> list[Any]:
        release.wait(5)
        return []

    monkeypatch.setattr(netguard, "_getaddrinfo", hangs)
    monkeypatch.setattr(netguard, "RESOLVE_TIMEOUT", 0.05)
    try:
        assert netguard.host_addresses("slow.example.org") == []
    finally:
        release.set()


@pytest.mark.parametrize(
    "url",
    [
        "https://:secret@lab.example.org/",
        "https://user@lab.example.org/",
        "https://@lab.example.org/",
    ],
)
def test_public_url_refuses_any_userinfo_even_with_an_empty_user_name(url: str) -> None:
    assert not public_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://[64:ff9b::7f00:1]/",  # NAT64 wrapping 127.0.0.1
        "https://[64:ff9b::a9fe:a9fe]/",  # NAT64 wrapping 169.254.169.254 (cloud metadata)
        "https://[64:ff9b::c0a8:101]/",  # NAT64 wrapping 192.168.1.1
        "https://[2002:7f00:1::]/",  # 6to4 wrapping 127.0.0.1
        "https://[2002:a9fe:a9fe::]/",  # 6to4 wrapping 169.254.169.254
        "https://[2002:c0a8:101::]/",  # 6to4 wrapping 192.168.1.1
    ],
)
def test_public_url_refuses_nat64_and_6to4_wrapped_private_ipv4(url: str) -> None:
    assert not public_url(url)


def test_public_url_allows_nat64_and_6to4_wrapped_public_ipv4() -> None:
    assert public_url("https://[64:ff9b::808:808]/")  # NAT64 wrapping 8.8.8.8
    assert public_url("https://[2002:808:808::]/")  # 6to4 wrapping 8.8.8.8


def test_resolves_public_refuses_a_name_resolving_to_a_wrapped_loopback() -> None:
    assert not resolves_public("lab.example.org", addresses=lambda host: ["64:ff9b::7f00:1"])
    assert not resolves_public("lab.example.org", addresses=lambda host: ["2002:7f00:1::"])
    assert resolves_public("lab.example.org", addresses=lambda host: ["2002:808:808::"])


# ---- connection pinning (DNS rebinding) --------------------------------------------------------


class _Inner:
    """Stands in for httpcore's backend: records the host it was asked to connect to."""

    def __init__(self, fail: set[str] | None = None) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail = fail or set()

    def connect_tcp(self, host: str, port: int, **kw: Any) -> str:
        self.calls.append((host, port))
        if host in self.fail:
            raise httpcore.ConnectError("refused")
        return f"stream:{host}"


def _backend(found: list[str], inner: _Inner) -> tuple[netguard.PinnedBackend, list[str]]:
    lookups: list[str] = []

    def addresses(host: str) -> list[str]:
        lookups.append(host)
        return found

    return netguard.PinnedBackend(inner=inner, addresses=addresses), lookups  # type: ignore[arg-type]


def test_connects_to_the_vetted_address_not_the_name() -> None:
    inner = _Inner()
    backend, lookups = _backend(["93.184.216.34"], inner)
    assert backend.connect_tcp("lab.example.org", 443) == "stream:93.184.216.34"
    assert inner.calls == [("93.184.216.34", 443)]
    assert lookups == ["lab.example.org"]  # resolved once; the connect never re-resolves


@pytest.mark.parametrize(
    "found",
    [[], ["127.0.0.1"], ["93.184.216.34", "10.0.0.5"], ["169.254.169.254"], ["nonsense"]],
)
def test_refuses_when_any_address_is_not_public(found: list[str]) -> None:
    inner = _Inner()
    backend, _ = _backend(found, inner)
    with pytest.raises(httpcore.ConnectError):
        backend.connect_tcp("rebind.example.org", 443)
    assert inner.calls == []  # nothing was connected


def test_falls_through_to_the_next_public_address() -> None:
    inner = _Inner(fail={"93.184.216.34"})
    backend, _ = _backend(["93.184.216.34", "2606:2800:220:1::1"], inner)
    assert backend.connect_tcp("lab.example.org", 80) == "stream:2606:2800:220:1::1"
    assert [h for h, _ in inner.calls] == ["93.184.216.34", "2606:2800:220:1::1"]


def test_raises_the_last_error_when_every_address_fails() -> None:
    inner = _Inner(fail={"93.184.216.34"})
    backend, _ = _backend(["93.184.216.34"], inner)
    with pytest.raises(httpcore.ConnectError, match="refused"):
        backend.connect_tcp("lab.example.org", 443)


def test_scope_ids_are_stripped_before_the_check_and_connect() -> None:
    inner = _Inner()
    backend, _ = _backend(["2606:2800:220:1::1%en0"], inner)
    backend.connect_tcp("lab.example.org", 443)
    assert inner.calls == [("2606:2800:220:1::1", 443)]


def test_default_backend_resolves_through_the_module_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        netguard, "_getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("127.0.0.1", 443))]
    )
    with pytest.raises(httpcore.ConnectError):
        netguard.PinnedBackend().connect_tcp("rebind.example.org", 443)


def test_pinned_transport_uses_the_guarded_backend() -> None:
    transport = netguard.pinned_transport()
    assert isinstance(transport._pool._network_backend, netguard.PinnedBackend)


def test_a_rebinding_name_cannot_reach_loopback() -> None:
    """End to end through httpx: the first (checked) lookup says public, the connect-time one
    says 127.0.0.1; the connection is refused because the backend does its own single lookup."""
    import httpx

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    answers = iter([["127.0.0.1"]])
    backend = netguard.PinnedBackend(addresses=lambda host: next(answers))
    transport = netguard.pinned_transport()
    transport._pool._network_backend = backend
    try:
        with httpx.Client(transport=transport) as client, pytest.raises(httpx.ConnectError):
            client.get(f"http://rebind.example.org:{port}/")
        server.settimeout(0.2)
        with pytest.raises(socket.timeout):
            server.accept()  # no connection ever arrived
    finally:
        server.close()


def test_the_real_clients_are_pinned() -> None:
    from atelier.collectors.fetch import make_client
    from atelier.links import make_link_client

    for client in (make_client(), make_link_client()):
        backend = client._transport._pool._network_backend  # type: ignore[attr-defined]
        assert isinstance(backend, netguard.PinnedBackend)
        client.close()


@pytest.mark.parametrize(
    "address",
    [
        "224.0.0.1",
        "239.255.255.250",
        "ff02::1",
        "ff0e::1",
        "::127.0.0.1",
        "::8.8.8.8",
        "64:ff9b:1::1",
        "64:ff9b:1:ffff::1",
    ],
)
def test_multicast_ipv4_compatible_and_local_use_nat64_are_not_public(address: str) -> None:
    assert netguard._public_ip(address) is False
    assert not resolves_public("h.example.org", addresses=lambda h: [address])


def test_pinned_transport_raises_not_asserts_when_the_pool_moves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    class Odd(httpx.HTTPTransport):
        def __init__(self, **kw: Any) -> None:
            super().__init__(**kw)
            self._pool = object()  # type: ignore[assignment]

    monkeypatch.setattr(netguard.httpx, "HTTPTransport", Odd)
    with pytest.raises(RuntimeError, match="connection pool"):
        netguard.pinned_transport()
