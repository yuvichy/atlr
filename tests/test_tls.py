"""TLS trust: certifi's roots plus the bundled intermediates, verification always on.

No network: the incomplete-chain failure is reproduced with a mocked SSL error, and the fix is
checked by inspecting the SSL context."""

import hashlib
import re
import ssl
from datetime import date

import httpx
import pytest

from atelier import tls
from atelier.collectors.fetch import Fetcher, RobotsDisallowed, make_client
from atelier.models import SourceFailure

CA3_SHA256 = "9c0f288eaabb71405701020c972f8159446296078d38591c68499b12ce379444"
VERIFY_FAILED = (
    "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer "
    "certificate (_ssl.c:1000)"
)


def _pem_blocks(text: str) -> list[str]:
    return re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", text, re.DOTALL)


def test_incomplete_chain_makes_the_fetcher_fail_without_the_fix() -> None:
    """Reproduces people.cs.uchicago.edu with a default (certifi-only) context. The handshake
    already fails on robots.txt, so the host is treated as disallowed and the page is reported
    as a robots.txt skip, not as a TLS problem: the failure is easy to miss."""
    seen: list[str] = []

    def handshake_fails(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        raise httpx.ConnectError(VERIFY_FAILED, request=request)

    fetcher = Fetcher(
        httpx.Client(transport=httpx.MockTransport(handshake_fails)), delay=0, sleep=lambda _s: None
    )
    with pytest.raises(RobotsDisallowed):
        fetcher.text("lab", "https://people.cs.uchicago.edu/~someone/")
    assert seen == ["/robots.txt", "/robots.txt"]  # a connection error is retried once
    # A host whose robots.txt is fine still fails on the page itself.
    seen.clear()

    def page_fails(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        raise httpx.ConnectError(VERIFY_FAILED, request=request)

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(page_fails)), delay=0)
    with pytest.raises(SourceFailure, match="CERTIFICATE_VERIFY_FAILED"):
        fetcher.text("lab", "https://people.cs.uchicago.edu/~someone/")


def test_bundle_holds_only_the_pinned_intermediate_and_no_key() -> None:
    text = tls.INTERMEDIATES.read_text(encoding="ascii")
    assert "PRIVATE KEY" not in text
    blocks = _pem_blocks(text)
    assert len(blocks) == 1
    der = ssl.PEM_cert_to_DER_cert(blocks[0])
    assert hashlib.sha256(der).hexdigest() == CA3_SHA256


def test_context_verifies_and_trusts_the_intermediate_chained_to_a_certifi_root() -> None:
    ctx = tls.ssl_context()
    assert ctx.verify_mode is ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    certs = ctx.get_ca_certs()
    ca3 = [c for c in certs if "'InCommon RSA OV SSL CA 3'" in str(c["subject"])]
    assert len(ca3) == 1
    root = "'Sectigo Public Server Authentication Root R46'"
    assert root in str(ca3[0]["issuer"])
    # The intermediate's issuer root is in certifi too, so the chain ends at a real root.
    assert any(root in str(c["subject"]) for c in certs)
    assert ssl.cert_time_to_seconds(str(ca3[0]["notAfter"])) > ssl.cert_time_to_seconds(
        f"Jan  1 00:00:00 {date.today().year} GMT"
    )
    assert len(certs) > 100  # certifi's roots are still there


def test_context_is_built_once() -> None:
    assert tls.ssl_context() is tls.ssl_context()


def test_fetch_make_client_uses_the_context(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []
    real = httpx.Client

    def recording(**kwargs: object) -> httpx.Client:
        seen.append(kwargs.get("verify"))
        return real()

    monkeypatch.setattr("atelier.collectors.fetch.httpx.Client", recording)
    make_client().close()
    assert seen == [tls.ssl_context()]


def test_partial_chain_trust_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bundled intermediate must chain to a certifi root; it is never a trust anchor
    itself, even where the default context allows partial chains (Python 3.13+)."""
    real = httpx.create_ssl_context

    def partial_by_default() -> ssl.SSLContext:
        ctx = real()
        ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        return ctx

    monkeypatch.setattr("atelier.tls.httpx.create_ssl_context", partial_by_default)
    assert not tls.build_context().verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
    assert not tls.ssl_context().verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
