"""Regression tests for the security review (fix wave 1). No network: every server
is an httpx.MockTransport."""

from collections.abc import Iterator

import httpx
import pytest

from atelier import pipeline
from atelier.collectors.fetch import MAX_BYTES, Fetcher
from atelier.models import SourceFailure


def test_caching_transport_refuses_a_body_over_the_cap() -> None:
    big = b"x" * (MAX_BYTES + 1)
    inner = httpx.MockTransport(lambda request: httpx.Response(200, content=big))
    client = httpx.Client(transport=pipeline.CachingTransport(inner))
    with pytest.raises(httpx.ReadError, match="larger than"):
        client.get("https://a.example.edu/p")


def test_caching_transport_still_serves_a_body_under_the_cap() -> None:
    inner = httpx.MockTransport(lambda request: httpx.Response(200, content=b"page"))
    client = httpx.Client(transport=pipeline.CachingTransport(inner))
    assert client.get("https://a.example.edu/p").content == b"page"


def test_fetcher_refuses_a_redirect_to_a_private_address_without_allow() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), delay=0)
    with pytest.raises(SourceFailure, match="untrusted page"):
        fetcher.text("test", "https://lab.example.edu/people")


class _FakeClock:
    """A wall clock that only moves when the test (or a fake body) advances it."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _TrickleBody(httpx.SyncByteStream):
    """An endless body that sends one byte every 10 fake seconds: under the size cap, and
    never idle long enough for a read timeout."""

    def __init__(self, clock: _FakeClock) -> None:
        self._clock = clock
        self.chunks = 0

    def __iter__(self) -> "Iterator[bytes]":
        while True:
            if self.chunks >= 1000:  # a missing deadline must fail the test, not hang it
                raise AssertionError("the body was read for 1000 chunks with no deadline")
            self._clock.now += 10.0
            self.chunks += 1
            yield b"x"


def test_caching_transport_stops_a_trickling_body_at_the_request_deadline() -> None:
    clock = _FakeClock()
    body = _TrickleBody(clock)
    inner = httpx.MockTransport(lambda request: httpx.Response(200, stream=body))
    client = httpx.Client(transport=pipeline.CachingTransport(inner, clock=clock))
    with pytest.raises(httpx.ReadTimeout, match="30 s"):
        client.get("https://a.example.edu/slow")
    assert body.chunks <= 4  # stopped by the deadline, long before the 5 MB cap


def test_caching_transport_keeps_a_body_that_finishes_before_the_deadline() -> None:
    clock = _FakeClock()

    class Slow(httpx.SyncByteStream):
        def __iter__(self) -> "Iterator[bytes]":
            for part in (b"ab", b"cd", b"ef"):
                clock.now += 5.0  # 15 fake seconds in total: under the 30 s deadline
                yield part

    inner = httpx.MockTransport(lambda request: httpx.Response(200, stream=Slow()))
    client = httpx.Client(transport=pipeline.CachingTransport(inner, clock=clock))
    assert client.get("https://a.example.edu/ok").content == b"abcdef"


@pytest.mark.parametrize("status", [302, 404])
def test_caching_transport_stops_a_trickling_error_or_redirect_body(status: int) -> None:
    # Only 200 GET bodies used to be read under the deadline; httpx reads the rest with only its
    # per-chunk timeout, so a trickling 302 or 404 could hold the worker without limit.
    clock = _FakeClock()
    body = _TrickleBody(clock)
    inner = httpx.MockTransport(lambda request: httpx.Response(status, stream=body))
    client = httpx.Client(transport=pipeline.CachingTransport(inner, clock=clock))
    with pytest.raises(httpx.ReadTimeout, match="30 s"):
        client.get("https://a.example.edu/slow", follow_redirects=False)
    assert body.chunks <= 4
