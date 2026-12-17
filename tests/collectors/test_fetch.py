from collections.abc import Callable
from datetime import date

import httpx
import pytest

from atelier.collectors.fetch import (
    USER_AGENT,
    Fetcher,
    HttpFailure,
    RobotsDisallowed,
    make_client,
    page_text,
)
from atelier.models import DeadlineKind, OppType, SourceFailure, make_opportunity
from atelier.verify import verify_deadline


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
    return httpx.Response(200, text=f"<p>{request.url.path}</p>")


def test_page_text_normalizes_body_text_across_inline_tags() -> None:
    html = (
        "<html><head><title>T</title><style>p{}</style></head><body>"
        "<p>The deadline is\n <b>February</b>&nbsp;23rd, 2027.</p>"
        "<script>var x = 'hidden';</script><noscript>nojs</noscript><div>Next</div></body></html>"
    )
    assert page_text(html) == "The deadline is February 23rd, 2027. Next"


def test_page_text_of_empty_document_is_empty() -> None:
    assert page_text("") == ""


def test_page_text_feeds_verify_for_quotes_spanning_tags() -> None:
    html = "<body><p>Apply now. The deadline is <em>February 23rd</em>, 2027.</p></body>"
    item = make_opportunity(
        type=OppType.FUNDING,
        title="X",
        today=date(2026, 12, 16),
        deadline=date(2027, 2, 23),
        deadline_kind=DeadlineKind.REAL,
        evidence_quote="The deadline is February 23rd, 2027.",
    )
    assert verify_deadline(item, page_text(html)).deadline_kind is DeadlineKind.REAL


def test_fetcher_text_honors_robots_and_uses_generic_agent() -> None:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(recording)), delay=0)
    assert fetcher.text("src", "https://a.uchicago.edu/page") == "<p>/page</p>"
    with pytest.raises(RobotsDisallowed):
        fetcher.text("src", "https://a.uchicago.edu/private/x")
    assert all(r.headers["user-agent"] == USER_AGENT == "research-atelier/0.1" for r in seen)


@pytest.mark.parametrize("url", ["https://a.uchicago.edu/\x00x", "https://[bad/"])
def test_fetcher_text_turns_a_malformed_url_into_a_source_failure(url: str) -> None:
    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), delay=0)
    with pytest.raises(SourceFailure, match="invalid URL"):
        fetcher.text("src", url)


def test_fetcher_text_checks_every_hop_against_allow() -> None:
    seen: list[str] = []

    def redirecting(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.path == "/moved":
            return httpx.Response(302, headers={"location": "https://evil.example.com/x"})
        return httpx.Response(200, text="ok")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(redirecting)), delay=0)

    def allow(url: str) -> bool:
        return url.startswith("https://a.uchicago.edu/")

    assert fetcher.text("src", "https://a.uchicago.edu/page", allow=allow) == "ok"
    with pytest.raises(SourceFailure, match="untrusted page"):
        fetcher.text("src", "https://a.uchicago.edu/moved", allow=allow)
    with pytest.raises(SourceFailure, match="untrusted page"):
        fetcher.text("src", "https://evil.example.com/x", allow=allow)
    assert not any("evil.example.com" in u for u in seen)


def test_a_redirect_without_a_location_is_a_source_failure() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302)  # no Location header

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(broken)), delay=0)
    with pytest.raises(SourceFailure, match="redirect without a location"):
        fetcher.text("src", "https://a.uchicago.edu/page")


def test_robots_fetch_redirects_are_checked_against_allow() -> None:
    seen: list[str] = []

    def redirecting(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8000/admin"})
        return httpx.Response(200, text="ok")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(redirecting)), delay=0)

    def allow(url: str) -> bool:
        return url.startswith("https://a.uchicago.edu/")

    with pytest.raises(SourceFailure):  # robots.txt unreachable: treated as disallowed
        fetcher.text("src", "https://a.uchicago.edu/page", allow=allow)
    assert not any("127.0.0.1" in u for u in seen)


def test_fetcher_sleeps_between_requests_with_injected_sleep() -> None:
    sleeps: list[float] = []
    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetcher = Fetcher(client, delay=0.5, sleep=sleeps.append)
    fetcher.text("src", "https://a.uchicago.edu/one")
    fetcher.text("src", "https://a.uchicago.edu/two")
    assert sleeps == [0.5, 0.5]  # robots.txt first, then each page after it


def test_make_client_has_generic_user_agent() -> None:
    with make_client() as client:
        assert client.headers["user-agent"] == "research-atelier/0.1"


def test_allowed_exposes_the_robots_decision() -> None:
    from atelier.collectors.fetch import Fetcher

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        return httpx.Response(200, text="ok")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), 0)
    assert fetcher.allowed("x", "https://a.example.edu/public")
    assert not fetcher.allowed("x", "https://a.example.edu/private/page")


def _big_handler(
    body: bytes, headers: dict[str, str] | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="")
        return httpx.Response(200, content=body, headers=headers)

    return respond


def test_fetcher_refuses_a_body_larger_than_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    from atelier.collectors import fetch

    monkeypatch.setattr(fetch, "MAX_BYTES", 10)
    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(_big_handler(b"x" * 11))), 0)
    with pytest.raises(SourceFailure, match="larger than"):
        fetcher.text("src", "https://a.uchicago.edu/big")


def test_fetcher_refuses_a_declared_oversize_body_before_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from atelier.collectors import fetch

    monkeypatch.setattr(fetch, "MAX_BYTES", 10)
    stream = httpx.ByteStream(b"tiny")

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="")
        return httpx.Response(200, headers={"Content-Length": "999999"}, stream=stream)

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(respond)), 0)
    with pytest.raises(SourceFailure, match="larger than"):
        fetcher.text("src", "https://a.uchicago.edu/big")


def test_fetcher_caps_the_decoded_size_of_a_compressed_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import gzip

    from atelier.collectors import fetch

    monkeypatch.setattr(fetch, "MAX_BYTES", 100)
    bomb = gzip.compress(b"x" * 10_000)  # small on the wire, large once decoded
    handler = _big_handler(bomb, {"Content-Encoding": "gzip"})
    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), 0)
    with pytest.raises(SourceFailure, match="larger than"):
        fetcher.text("src", "https://a.uchicago.edu/bomb")


def test_fetcher_returns_a_compressed_body_under_the_cap_decoded_once() -> None:
    import gzip

    handler = _big_handler(gzip.compress(b"<p>hello</p>"), {"Content-Encoding": "gzip"})
    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), 0)
    assert fetcher.text("src", "https://a.uchicago.edu/small") == "<p>hello</p>"


def test_oversize_robots_txt_treats_the_host_as_disallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from atelier.collectors import fetch

    monkeypatch.setattr(fetch, "MAX_BYTES", 10)

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="User-agent: *\n" + "#" * 50)

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(respond)), 0)
    assert not fetcher.allowed("x", "https://a.uchicago.edu/page")


def test_max_bytes_default_is_five_megabytes() -> None:
    from atelier.collectors import fetch

    assert fetch.MAX_BYTES == 5 * 1024 * 1024


def test_robots_txt_rate_limited_is_unreachable_not_allow_all() -> None:
    # A 429 says "try again later", not "no rules": the host must not be crawled.
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(429)
        return httpx.Response(200, text="<p>page</p>")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(respond)), 0)
    assert not fetcher.allowed("x", "https://a.uchicago.edu/page")
    with pytest.raises(RobotsDisallowed):
        fetcher.text("x", "https://a.uchicago.edu/page")


def test_fetcher_page_returns_final_url_and_text_after_redirect() -> None:
    def redirecting(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.path == "/old":
            return httpx.Response(302, headers={"location": "https://www.a.example/new/"})
        return httpx.Response(200, text="<p>hi</p>")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(redirecting)), delay=0)
    page = fetcher.page("src", "https://a.example/old")
    assert (page.url, page.text) == ("https://www.a.example/new/", "<p>hi</p>")


def test_fetcher_page_reports_the_http_status_of_a_failure() -> None:
    def gone(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(gone)), delay=0)
    with pytest.raises(HttpFailure) as err:
        fetcher.page("src", "https://a.example/x")
    assert err.value.status == 404
    with pytest.raises(SourceFailure, match="HTTP 404"):
        fetcher.text("src", "https://a.example/x")


def test_fetcher_page_turns_network_errors_into_source_failures() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        raise httpx.ConnectError("no route")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(broken)), delay=0)
    with pytest.raises(SourceFailure, match="request failed"):
        fetcher.page("src", "https://a.example/x")


def test_page_text_drops_hidden_elements() -> None:
    from atelier.collectors.fetch import page_text

    html = (
        "<p>Seen</p><p hidden>secret one</p><span aria-hidden='true'>secret two</span>"
        "<div style='color:red; DISPLAY: none'>secret three</div>"
        "<div style='visibility:hidden'>secret four</div><p style='display:block'>also seen</p>"
        "<span aria-hidden='false'>kept</span>"
    )
    assert page_text(html) == "Seen also seen kept"


def test_a_body_is_abandoned_once_the_deadline_has_passed() -> None:
    import httpx

    from atelier.collectors.fetch import Fetcher, SourceFailure

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(
            200, text="<p>" + "x" * 1000 + "</p>", headers={"content-type": "text/html"}
        )

    now = [0.0]
    client = httpx.Client(transport=httpx.MockTransport(handler))
    late = Fetcher(client, 0.0, deadline=lambda: 5.0, clock=lambda: now[0])
    assert "xxx" in late.page("t", "https://example.org/a").text
    now[0] = 6.0
    with pytest.raises(SourceFailure, match="time budget"):
        late.page("t", "https://example.org/b")
    free = Fetcher(client, 0.0, deadline=lambda: None, clock=lambda: now[0])
    assert "xxx" in free.page("t", "https://example.org/c").text


# ---- robots.txt resilience and Crawl-delay ------------------------------------------------


class _Time:
    """Fake clock whose sleep advances it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _fetcher(
    respond: Callable[[httpx.Request], httpx.Response], t: _Time, delay: float = 0, **kw: float
) -> Fetcher:
    client = httpx.Client(transport=httpx.MockTransport(respond))
    return Fetcher(client, delay, sleep=t.sleep, clock=t.clock, **kw)


def test_robots_transient_429_is_retried_once_honouring_retry_after(
    caplog: pytest.LogCaptureFixture,
) -> None:
    t = _Time()
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/robots.txt":
            if calls.count("/robots.txt") == 1:
                return httpx.Response(429, headers={"retry-after": "7"})
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        return httpx.Response(200, text="<p>ok</p>")

    fetcher = _fetcher(respond, t)
    assert fetcher.text("x", "https://a.example/page") == "<p>ok</p>"
    assert t.sleeps == [7.0]
    assert not fetcher.allowed("x", "https://a.example/private")


def test_robots_retry_after_is_capped_and_default_backoff_for_5xx_and_timeouts() -> None:
    t = _Time()
    seen = {"n": 0}

    def respond(request: httpx.Request) -> httpx.Response:
        seen["n"] += 1
        if seen["n"] == 1:
            return httpx.Response(503, headers={"retry-after": "999"})
        raise httpx.ReadTimeout("slow", request=request)

    fetcher = _fetcher(respond, t)
    assert not fetcher.allowed("x", "https://a.example/page")
    assert t.sleeps == [30.0]
    t2 = _Time()
    seen["n"] = 1

    def timeouts(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("t", request=request)

    assert not _fetcher(timeouts, t2).allowed("x", "https://b.example/page")
    assert t2.sleeps == [2.0]  # default backoff, no Retry-After


def test_robots_failure_reason_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    t = _Time()
    fetcher = _fetcher(lambda r: httpx.Response(503), t)
    with caplog.at_level("WARNING"):
        assert not fetcher.allowed("x", "https://a.example/page")
    assert "HTTP 503" in caplog.text and "treated as disallowed" in caplog.text
    caplog.clear()

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with caplog.at_level("WARNING"):
        assert not _fetcher(boom, _Time()).allowed("x", "https://b.example/page")
    assert "ReadTimeout" in caplog.text


def test_robots_transient_denial_is_rechecked_after_cooldown() -> None:
    t = _Time()
    state = {"up": False}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="") if state["up"] else httpx.Response(500)
        return httpx.Response(200, text="<p>ok</p>")

    fetcher = _fetcher(respond, t)
    assert not fetcher.allowed("x", "https://a.example/p")
    state["up"] = True
    assert not fetcher.allowed("x", "https://a.example/p")  # still cooling down
    t.now += 601
    assert fetcher.allowed("x", "https://a.example/p")
    assert fetcher.allowed("x", "https://a.example/p")  # cached again, no recheck


def test_robots_non_transient_failure_is_not_rechecked_and_not_retried() -> None:
    t = _Time()
    calls = {"n": 0}

    def respond(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, headers={"content-length": str(10**9)})

    fetcher = _fetcher(respond, t)
    assert not fetcher.allowed("x", "https://a.example/p")
    t.now += 10_000
    assert not fetcher.allowed("x", "https://a.example/p")
    assert calls["n"] == 1 and t.sleeps == []


def test_robots_parse_crawl_delay_for_matching_group() -> None:
    from atelier.collectors.fetch import _Robots

    text = (
        "User-agent: *\nCrawl-delay: 30\nDisallow: /x\n\n"
        "User-agent: research-atelier\nCrawl-delay: abc\nCrawl-delay: 5\nCrawl-delay: -1\n"
        "Crawl-delay: inf\n"
    )
    assert _Robots.parse(text).crawl_delay == 5.0
    assert _Robots.parse("User-agent: *\nCrawl-delay: 30\n").crawl_delay == 30.0
    assert _Robots.parse("Crawl-delay: 9\nUser-agent: *\nDisallow: /\n").crawl_delay == 0.0
    assert _Robots.parse("").crawl_delay == 0.0


def test_crawl_delay_is_per_host_capped_and_does_not_slow_other_hosts() -> None:
    t = _Time()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            if request.url.host == "slow.example":
                return httpx.Response(200, text="User-agent: *\nCrawl-delay: 30\n")
            return httpx.Response(404)
        return httpx.Response(200, text="<p>ok</p>")

    fetcher = _fetcher(respond, t, delay=0)
    fetcher.text("x", "https://slow.example/1")  # waits after the robots.txt request just made
    fetcher.text("x", "https://slow.example/2")
    assert t.sleeps == [10.0, 10.0]  # capped at 10 s, not the 30 s asked for
    fetcher.text("x", "https://fast.example/1")
    fetcher.text("x", "https://fast.example/2")
    assert t.sleeps == [10.0, 10.0]  # other hosts are not slowed
    t.now += 4
    fetcher.text("x", "https://slow.example/3")
    assert t.sleeps == [10.0, 10.0, 6.0]  # only the remainder of the delay is waited


def test_crawl_delay_never_shortens_our_own_delay_and_cap_is_configurable() -> None:
    t = _Time()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 3\n")
        return httpx.Response(200, text="<p>ok</p>")

    fetcher = _fetcher(respond, t, delay=5)
    fetcher.text("x", "https://a.example/1")
    fetcher.text("x", "https://a.example/2")
    assert t.sleeps == [5.0, 5.0]  # delay 5 > crawl-delay 3
    t2 = _Time()
    capped = _fetcher(respond, t2, delay=0, max_crawl_delay=2)
    capped.text("x", "https://a.example/1")
    capped.text("x", "https://a.example/2")
    assert t2.sleeps == [2.0, 2.0]


def test_crawl_delay_does_not_end_a_robots_group() -> None:
    from atelier.collectors.fetch import _Robots

    text = (
        "User-agent: research-atelier\nCrawl-delay: 5\nUser-agent: *\nDisallow: /x\n"
        "\nUser-agent: other\nDisallow: /\n"
    )
    rules = _Robots.parse(text)
    assert rules.crawl_delay == 5.0
    assert not rules.allows("/x/page") and rules.allows("/y")


def test_robots_retry_sleep_is_capped_by_the_fetch_deadline() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(503, headers={"retry-after": "30"})
        return httpx.Response(200, text="<p>x</p>")

    t = _Time()
    capped = _fetcher(respond, t, deadline=lambda: t.now + 1.5)
    assert not capped.allowed("x", "https://a.example/p")
    assert t.sleeps == [1.5]  # not the 30 s the host asked for
    t2 = _Time()
    spent = _fetcher(respond, t2, deadline=lambda: t2.now - 1)
    assert not spent.allowed("x", "https://b.example/p")
    assert t2.sleeps == []  # no time left: no retry


def test_fetcher_text_sends_extra_headers_but_never_replaces_the_user_agent() -> None:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(recording)), delay=0)
    fetcher.text("src", "https://a.uchicago.edu/page", headers={"X-Test": "1", "User-Agent": "x"})
    sent = seen[-1]
    assert sent.headers["x-test"] == "1" and sent.headers["user-agent"] == USER_AGENT
