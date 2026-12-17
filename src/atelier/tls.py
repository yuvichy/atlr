"""TLS trust for outgoing requests: certifi's roots plus a few bundled intermediates.

Some servers send an incomplete or wrong certificate chain. Browsers repair this by fetching the
missing intermediate from the leaf's AIA "CA Issuers" URL; Python's ``ssl`` (OpenSSL) does not,
so verification fails. Observed 2026-12-17: ``people.cs.uchicago.edu`` sends "InCommon RSA
Server CA" instead of "InCommon RSA OV SSL CA 3", which signed its leaf.

The fix supplies the missing intermediate (``certs/intermediates.pem``) on top of certifi's
roots. Verification stays fully on (``CERT_REQUIRED``, hostname checks): the intermediate is
only a chain-building aid and still has to chain to a certifi root. Chosen over ``truststore``
(the macOS system store, which does AIA fetching) because it adds no dependency, behaves the
same on every OS and in CI, and trusts exactly one auditable, pinned certificate. The cost: a
new broken server needs its intermediate added here by hand (see the file's header).
"""

import ssl
from functools import cache
from pathlib import Path

import httpx

INTERMEDIATES = Path(__file__).resolve().parent / "certs" / "intermediates.pem"


@cache
def ssl_context() -> ssl.SSLContext:
    """httpx's default verifying context (certifi) with the bundled intermediates added."""
    ctx = httpx.create_ssl_context()
    ctx.load_verify_locations(cafile=str(INTERMEDIATES))
    return ctx
