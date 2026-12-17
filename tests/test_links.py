"""Link health: classification, politeness, caching, budget and how results reach the site.

No network: every server is an httpx.MockTransport."""

import json
import socket
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from atelier import links
from atelier.links import (
    LinkChecker,
    LinkResult,
    all_urls,
    apply_links,
    check_links,
    load_links,
    make_link_client,
    save_links,
)
from atelier.models import (
    DigestItem,
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    Quote,
    make_opportunity,
)
from atelier.tls import ssl_context

TODAY = date(2026, 12, 17)
UA = "research-atelier/0.1"

Reply = tuple[int, dict[str, str], str] | Exception


def dns_error(request: httpx.Request) -> httpx.ConnectError:
    cause = socket.gaierror(socket.EAI_NONAME, "nodename nor servname provided, or not known")
    err = httpx.ConnectError(f"[Errno 8] {cause.strerror}", request=request)
    err.__cause__ = cause
    return err


@dataclass
class Web:
    """(method, url) or url -> reply; unknown URLs answer 200. Records every request."""

    replies: dict[str, Reply] = field(default_factory=dict)
    requests: list[tuple[str, str]] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append((request.method, url))
        assert request.headers["user-agent"] == UA
        reply = self.replies.get(f"{request.method} {url}", self.replies.get(url, (200, {}, "")))
        if isinstance(reply, Exception):
            if str(reply) == "dns":
                raise dns_error(request)
            raise reply
        status, headers, body = reply
        return httpx.Response(status, headers=headers, text=body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self), headers={"User-Agent": UA})


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def checker(
    web: Web,
    clock: Clock | None = None,
    delay: float = 0.0,
    *,
    online: bool = True,
    probes: list[str] | None = None,
    deadline: float = links.CHECK_SECONDS,
) -> LinkChecker:
    clock = clock or Clock()

    def resolve(host: str) -> bool:
        if probes is not None:
            probes.append(host)
        return online

    return LinkChecker(
        web.client(),
        host_delay=delay,
        sleep=clock.sleep,
        clock=clock,
        resolve=resolve,
        deadline=deadline,
    )


def moved(location: str, code: int = 301) -> Reply:
    return (code, {"location": location}, "")


# ---- classification ---------------------------------------------------------------------------


def test_ok_with_head_only() -> None:
    web = Web()
    assert checker(web).check("https://a.edu/x", TODAY) == LinkResult("ok", TODAY, 200)
    assert web.requests == [("HEAD", "https://a.edu/x")]


@pytest.mark.parametrize("code", [404, 410])
def test_404_and_410_are_broken(code: int) -> None:
    web = Web({"https://a.edu/x": (code, {}, "")})
    result = checker(web).check("https://a.edu/x", TODAY)
    assert (result.status, result.code) == ("broken", code)
    # HEAD failed, so GET confirmed it
    assert [m for m, _ in web.requests] == ["HEAD", "GET"]


@pytest.mark.parametrize("code", [405, 501, 400, 500])
def test_head_refused_falls_back_to_get(code: int) -> None:
    web = Web({"HEAD https://a.edu/x": (code, {}, "")})
    assert checker(web).check("https://a.edu/x", TODAY).status == "ok"
    assert [m for m, _ in web.requests] == ["HEAD", "GET"]


def test_dns_failure_is_broken_and_the_host_is_not_asked_again() -> None:
    web = Web({"https://gone.edu/": Exception("dns"), "https://gone.edu/b": Exception("dns")})
    probes: list[str] = []
    c = checker(web, probes=probes)
    first = c.check("https://gone.edu/", TODAY)
    assert first.status == "broken" and "DNS" in first.note
    assert probes == [links.PROBE_HOSTS[0]]  # the network works: a known-good host resolves
    assert c.check("https://gone.edu/b", TODAY).status == "broken"
    assert len(web.requests) == 1


def test_dns_failure_while_the_probe_hosts_fail_too_aborts_the_check() -> None:
    web = Web({"https://gone.edu/": Exception("dns")})
    probes: list[str] = []
    with pytest.raises(links.LinkCheckAborted):
        checker(web, online=False, probes=probes).check("https://gone.edu/", TODAY)
    assert probes == list(links.PROBE_HOSTS)


def test_macos_errno_8_is_a_dns_failure_on_every_platform() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        cause = socket.gaierror(8, "nodename nor servname provided, or not known")
        raise httpx.ConnectError("[Errno 8] lookup failed", request=request) from cause

    c = LinkChecker(
        httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": UA}),
        host_delay=0,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        resolve=lambda _h: True,
    )
    assert c.check("https://gone.edu/", TODAY).status == "broken"


def test_default_resolver_reports_lookup_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_a: object) -> object:
        raise socket.gaierror(socket.EAI_NONAME, "no")

    monkeypatch.setattr("atelier.links.socket.getaddrinfo", fail)
    assert links._resolves("www.uchicago.edu") is False
    monkeypatch.setattr("atelier.links.socket.getaddrinfo", lambda *_a: [])
    assert links._resolves("www.uchicago.edu") is True


def test_dns_failure_recognised_by_message_alone() -> None:
    web = Web({"https://gone.edu/": httpx.ConnectError("Name or service not known")})
    assert checker(web).check("https://gone.edu/", TODAY).status == "broken"


def test_temporary_dns_failure_is_unknown_not_broken() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        cause = socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
        err = httpx.ConnectError("Temporary failure in name resolution", request=request)
        raise err from cause

    c = LinkChecker(
        httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": UA}),
        host_delay=0,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert c.check("https://a.edu/", TODAY).status == "unknown"


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectTimeout("timed out"),
        httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
        httpx.RemoteProtocolError("bad"),
    ],
)
def test_timeouts_tls_and_protocol_errors_are_unknown(exc: Exception) -> None:
    result = checker(Web({"https://a.edu/": exc})).check("https://a.edu/", TODAY)
    assert result.status == "unknown" and type(exc).__name__ in result.note


@pytest.mark.parametrize(
    ("status", "headers", "body"),
    [
        (403, {"cf-ray": "8abc-ORD", "server": "cloudflare"}, ""),
        (403, {}, "<title>Just a moment...</title>"),
        (503, {"server": "cloudflare"}, ""),
        (200, {"cf-mitigated": "challenge"}, ""),
    ],
)
def test_cloudflare_challenges_are_bot_blocked_and_never_retried(
    status: int, headers: dict[str, str], body: str
) -> None:
    web = Web(
        {
            "HEAD https://lab.org/": (status, headers, ""),  # HEAD has no body
            "GET https://lab.org/": (status, headers, body),
        }
    )
    result = checker(web).check("https://lab.org/", TODAY)
    assert result.status == "bot_blocked"
    assert "Cloudflare" in result.note
    # A header-visible challenge stops at HEAD; a body-only one costs the single GET that
    # revealed it. Never more.
    assert [m for m, _ in web.requests] == ["HEAD"] if headers else ["HEAD", "GET"]


@pytest.mark.parametrize("code", [401, 403])
def test_refusals_are_bot_blocked_never_broken(code: int) -> None:
    web = Web({"https://anl.gov/x": (code, {}, "")})
    result = checker(web).check("https://anl.gov/x", TODAY)
    assert (result.status, result.code) == ("bot_blocked", code)


def test_429_on_head_is_not_retried_with_get() -> None:
    web = Web({"https://a.edu/": (429, {}, "")})
    checker(web).check("https://a.edu/", TODAY)
    assert web.requests == [("HEAD", "https://a.edu/")]


@pytest.mark.parametrize(
    ("status", "headers", "days"),
    [
        (429, {}, 1),
        (429, {"cf-ray": "1"}, 1),
        (429, {"retry-after": "172800"}, 2),
        (429, {"retry-after": "30"}, 1),
        (429, {"retry-after": "99999999"}, links.RETRY_AFTER_CAP_DAYS),
        (429, {"retry-after": "Sun, 20 Dec 2026 00:00:00 GMT"}, 3),
        (429, {"retry-after": "soon"}, 1),
        (503, {"retry-after": "86400"}, 1),
    ],
)
def test_rate_limits_are_unknown_honour_retry_after_and_pause_the_host(
    status: int, headers: dict[str, str], days: int
) -> None:
    web = Web({"https://a.edu/1": (status, headers, "")})
    c = checker(web)
    first = c.check("https://a.edu/1", TODAY)
    assert (first.status, first.code) == ("unknown", status)
    assert first.not_before == TODAY + timedelta(days=days)
    # the rest of the host waits for the next run; other hosts go on
    second = c.check("https://a.edu/2", TODAY)
    assert second.status == "unknown" and second.not_before == first.not_before
    assert c.check("https://b.edu/", TODAY).status == "ok"
    assert [u for _, u in web.requests] == ["https://a.edu/1", "https://b.edu/"]


def test_503_without_retry_after_is_an_ordinary_unknown() -> None:
    web = Web({"https://a.edu/1": (503, {}, "")})
    c = checker(web)
    assert c.check("https://a.edu/1", TODAY).not_before is None
    c.check("https://a.edu/2", TODAY)
    assert len([u for _, u in web.requests if u == "https://a.edu/2"]) == 1


def test_a_slow_check_stops_at_its_deadline() -> None:
    clock = Clock()
    web = Web({"https://a.edu/1": moved("/2"), "https://a.edu/2": moved("/3")})
    result = checker(web, clock, delay=30.0, deadline=45.0).check("https://a.edu/1", TODAY)
    assert result == LinkResult("unknown", TODAY, note="check took too long")
    assert [u for _, u in web.requests] == ["https://a.edu/1", "https://a.edu/2"]


def test_other_status_is_unknown() -> None:
    result = checker(Web({"https://a.edu/": (502, {}, "")})).check("https://a.edu/", TODAY)
    assert (result.status, result.code) == ("unknown", 502)


# ---- redirects --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "final"),
    [
        ("https://pme.uchicago.edu/faculty/azra", "https://pme.uchicago.edu/directory/azra"),
        (
            "https://www.nsf.gov/awardsearch/show-award?AWD_ID=1",
            "https://www.nsf.gov/awardsearch/show-award/?AWD_ID=1",
        ),
        ("http://quilllab.example.com/", "https://quilllab.example.com/"),
        ("https://maflaestaeniostlab.org/", "https://www.maflaestaeniostlab.org/"),
    ],
)
def test_same_site_redirect_stores_the_final_url(start: str, final: str) -> None:
    web = Web({start: moved(final)})
    result = checker(web).check(start, TODAY)
    assert result == LinkResult("redirected", TODAY, 200, final_url=final)


def test_same_site_chain_resolves_to_its_end_and_relative_locations_work() -> None:
    start = "http://pme.uchicago.edu/faculty/azra"
    web = Web(
        {
            start: moved("https://pme.uchicago.edu/faculty/azra", 308),
            "https://pme.uchicago.edu/faculty/azra": moved("/directory/azra", 302),
        }
    )
    result = checker(web).check(start, TODAY)
    assert result.final_url == "https://pme.uchicago.edu/directory/azra"


def test_cross_site_redirect_is_ok_and_not_replaced() -> None:
    start = "https://voices.uchicago.edu/wiplutiveart"
    web = Web({start: moved("https://wiplutiveart.psd.uchicago.edu/")})
    assert checker(web).check(start, TODAY) == LinkResult("ok", TODAY, 200)


@pytest.mark.parametrize(
    "final",
    [
        "https://www.toyota-ti.ac.jp/",
        "https://www.toyota-ti.ac.jp/english/",
        "https://toyota-ti.ac.jp/english/research",
    ],
)
def test_redirect_to_the_homepage_or_an_ancestor_is_a_wrong_landing(final: str) -> None:
    start = "https://www.toyota-ti.ac.jp/english/research/staff/elec/post-00.html"
    result = checker(Web({start: moved(final)})).check(start, TODAY)
    assert (result.status, result.final_url) == ("wrong_landing", final)


def test_root_redirect_to_a_login_page_is_ok_and_not_replaced() -> None:
    start = "https://uchicago.joinhandshake.com/"
    web = Web({start: moved("https://uchicago.joinhandshake.com/login")})
    assert checker(web).check(start, TODAY).status == "ok"


def test_deep_redirect_to_a_login_page_is_not_replaced() -> None:
    start = "https://a.edu/intranet/page"
    web = Web({start: moved("https://a.edu/sso/login?next=/intranet/page")})
    assert checker(web).check(start, TODAY) == LinkResult("ok", TODAY, 200)


@pytest.mark.parametrize(
    ("start", "final"),
    [
        ("https://a.edu/p", "http://a.edu/p"),
        ("https://a.edu/old", "http://a.edu/new"),
        ("https://a.edu/p", "https://a.edu:8443/p"),
        ("http://a.edu:8080/p", "http://a.edu/p"),
    ],
)
def test_downgrades_and_port_changes_are_never_stored(start: str, final: str) -> None:
    result = checker(Web({start: moved(final)})).check(start, TODAY)
    assert (result.status, result.final_url) in {("ok", None), ("unknown", None)}


def test_root_redirect_with_only_cosmetic_change_is_replaced() -> None:
    start = "http://lambda-lab.example.edu"
    web = Web({start: moved("https://lambda-lab.example.edu/")})
    assert checker(web).check(start, TODAY).final_url == "https://lambda-lab.example.edu/"


def test_redirect_to_a_dead_page_is_broken() -> None:
    start = "https://a.edu/old"
    web = Web({start: moved("https://a.edu/new"), "https://a.edu/new": (404, {}, "")})
    assert checker(web).check(start, TODAY).status == "broken"


def test_redirect_loop_is_unknown() -> None:
    web = Web({"https://a.edu/1": moved("https://a.edu/2"), "https://a.edu/2": moved("/1")})
    assert checker(web).check("https://a.edu/1", TODAY).note == "too many redirects"


def test_redirect_with_a_bad_location_is_unknown() -> None:
    web = Web({"https://a.edu/1": moved("http://[bad")})
    assert checker(web).check("https://a.edu/1", TODAY).status == "unknown"


# ---- politeness -------------------------------------------------------------------------------


def test_requests_to_one_host_are_spaced_and_other_hosts_are_not() -> None:
    clock = Clock()
    c = checker(Web(), clock, delay=2.0)
    c.check("https://a.edu/1", TODAY)
    c.check("https://b.edu/1", TODAY)
    clock.now += 0.5
    c.check("https://a.edu/2", TODAY)
    assert clock.sleeps == [1.5]


def test_make_link_client_is_generic_unredirected_and_verifies_with_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, object]] = []
    real = httpx.Client

    def recording(**kwargs: object) -> httpx.Client:
        seen.append(kwargs)
        return real()

    monkeypatch.setattr("atelier.links.httpx.Client", recording)
    make_link_client().close()
    (kw,) = seen
    assert kw["verify"] is ssl_context()
    assert kw["headers"] == {"User-Agent": UA}
    assert kw["follow_redirects"] is False


# ---- the pass: due links, budget, offline guard, cache -----------------------------------------


def lab(contact: str | None, *sources: str, profile: LabProfile | None = None) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB,
        title="Azra Example",
        today=TODAY,
        contact_url=contact,
        source_urls=sources,
    )
    return replace(item, profile=profile)


def profile(**kw: object) -> LabProfile:
    base = LabProfile(
        lab_url=None,
        summary=None,
        own_words=None,
        own_words_url=None,
        tags=(),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=TODAY,
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def test_all_urls_collects_every_shown_link_once_in_item_order() -> None:
    p = profile(
        lab_url="https://lab.org/",
        own_words_url="https://lab.org/about",
        undergrad_quote_url="https://lab.org/join",
        strict_rule_url="https://lab.org/rules",
        title=Quote("Professor", "https://dept.edu/azra"),
        awards=(Quote("Prize", "https://prize.org/"),),
        digest=(DigestItem("x", "https://digest.org/"),),
    )
    extras = Enrichment(
        grants=(Grant("NSF", "g", None, TODAY, "https://nsf.gov/a"),),
        awards=(Quote("Prize", "https://prize.org/"),),
        digest=(DigestItem("y", "https://d2.org/"),),
    )
    item = replace(lab("https://dept.edu/azra", "https://dept.edu/azra", "inbox:msg"), profile=p)
    item = replace(item, extras=extras)
    other = lab(None, "https://dept.edu/azra", "mailto:x@y.edu")
    assert all_urls([item, other]) == [
        "https://dept.edu/azra",
        "https://lab.org/",
        "https://lab.org/about",
        "https://lab.org/join",
        "https://lab.org/rules",
        "https://prize.org/",
        "https://digest.org/",
        "https://nsf.gov/a",
        "https://d2.org/",
    ]


def run(
    web: Web,
    items: list[Opportunity],
    cache: dict[str, LinkResult] | None = None,
    *,
    today: date = TODAY,
    **kw: object,
) -> tuple[dict[str, LinkResult], list[str]]:
    warnings: list[str] = []
    clock = Clock()
    kw.setdefault("resolve", lambda _h: True)
    out = check_links(
        web.client(),
        items,
        cache or {},
        today,
        sleep=clock.sleep,
        clock=clock,
        warnings=warnings,
        **kw,  # type: ignore[arg-type]
    )
    return out, warnings


def test_pass_checks_due_links_only_and_prunes_links_no_longer_shown() -> None:
    fresh = LinkResult("ok", TODAY - timedelta(days=3), 200)
    old = LinkResult("ok", TODAY - timedelta(days=links.RECHECK_DAYS), 200)
    flaky = LinkResult("unknown", TODAY - timedelta(days=1), 502)
    future = LinkResult("ok", TODAY + timedelta(days=30), 200)
    cache = {
        "https://a.edu/fresh": fresh,
        "https://a.edu/old": old,
        "https://a.edu/flaky": flaky,
        "https://a.edu/future": future,
        "https://a.edu/gone-from-site": fresh,
    }
    items = [lab(None, "https://a.edu/fresh", "https://a.edu/old", "https://a.edu/flaky")]
    items.append(lab(None, "https://a.edu/future", "https://a.edu/new"))
    web = Web()
    out, _ = run(web, items, cache)
    checked = [u for _, u in web.requests]
    assert checked == [
        "https://a.edu/future",  # a date in the future counts as never checked
        "https://a.edu/new",
        "https://a.edu/old",
        "https://a.edu/flaky",
    ]
    assert out["https://a.edu/fresh"] is fresh
    assert out["https://a.edu/old"] == LinkResult("ok", TODAY, 200)
    assert "https://a.edu/gone-from-site" not in out


def test_budget_limits_checks_per_run_and_hosts_are_interleaved() -> None:
    urls = ["https://a.edu/1", "https://a.edu/2", "https://a.edu/3", "https://b.edu/1"]
    web = Web()
    out, warnings = run(web, [lab(None, *urls)], budget=3)
    assert [u for _, u in web.requests] == ["https://a.edu/1", "https://b.edu/1", "https://a.edu/2"]
    assert set(out) == {"https://a.edu/1", "https://a.edu/2", "https://b.edu/1"}
    assert warnings == ["Link check: 3 links checked, none broken; 1 left for later runs"]


def test_time_budget_stops_the_pass() -> None:
    urls = [f"https://a.edu/{n}" for n in range(5)]
    web = Web()
    out, warnings = run(web, [lab(None, *urls)], host_delay=10.0, max_seconds=25.0)
    assert len(web.requests) == 3  # 0 s, 10 s, 20 s; the 4th would start at 30 s
    assert len(out) == 3
    assert "2 left for later runs" in warnings[0]


def test_summary_names_broken_and_blocked_links() -> None:
    web = Web(
        {
            "https://a.edu/dead": (404, {}, ""),
            "https://b.edu/home": moved("https://b.edu/"),
            "https://c.edu/x": (403, {}, ""),
        }
    )
    items = [lab(None, "https://a.edu/dead", "https://b.edu/home", "https://c.edu/x")]
    _, warnings = run(web, items)
    assert warnings == [
        (
            "Link check: 3 links checked, 1 broken or landing on a homepage "
            "(https://b.edu/home), 1 possibly broken (confirmed on a later day), "
            "1 bot-blocked (kept)"
        )
    ]


def test_nothing_due_means_no_requests_and_no_warning() -> None:
    cache = {"https://a.edu/": LinkResult("ok", TODAY, 200)}
    web = Web()
    out, warnings = run(web, [lab(None, "https://a.edu/")], cache)
    assert out == cache and web.requests == [] and warnings == []


def test_offline_run_keeps_the_old_results() -> None:
    """Every request failing without any answer (no network) must not change the cache."""
    old = LinkResult("ok", TODAY - timedelta(days=30), 200)
    web = Web(
        {"https://a.edu/": httpx.ConnectTimeout("t"), "https://b.edu/": httpx.ConnectTimeout("t")}
    )
    out, warnings = run(
        web, [lab(None, "https://a.edu/", "https://b.edu/")], {"https://a.edu/": old}
    )
    assert out == {"https://a.edu/": old}
    assert warnings == ["Link check: no server answered (offline?); results not saved"]


@pytest.mark.parametrize(
    ("start", "final", "safe"),
    [
        ("https://a.edu/p", "https://a.edu/q", True),
        ("http://a.edu/p", "https://a.edu/p", True),
        ("https://a.edu/p", "http://a.edu/p", False),
        ("https://a.edu/p", "https://a.edu:8443/p", False),
        ("https://a.edu/p", "https://a.edu:bad/p", False),
    ],
)
def test_safe_target(start: str, final: str, safe: bool) -> None:
    assert links._safe_target(start, final) is safe


def test_a_first_failure_is_suspect_and_only_a_later_day_confirms_it() -> None:
    """M1: one 404 (or one DNS miss) never drops a link for a week."""
    url = "https://psych.edu/directory/Gaudry-reamegraim"
    web = Web({url: (404, {}, "")})
    items = [lab(url, url)]
    day1, _ = run(web, items)
    assert day1[url].status == "suspect"
    # the same day nothing is due again; forcing it still does not confirm
    same_day, _ = run(
        web,
        items,
        {url: replace(day1[url], checked=TODAY - timedelta(days=1))},
        today=TODAY - timedelta(days=1),
    )
    assert same_day[url].status == "suspect"
    day2, _ = run(web, items, day1, today=TODAY + timedelta(days=1))
    assert day2[url].status == "broken"
    still, _ = run(web, items, day2, today=TODAY + timedelta(days=8))
    assert still[url].status == "broken"
    # it came back: healthy again at once
    back, _ = run(Web(), items, still, today=TODAY + timedelta(days=15))
    assert back[url].status == "ok"


def test_partial_dns_outage_marks_links_suspect_not_broken() -> None:
    """H1: one host's DNS fails while the network works: suspect first, broken only after a
    second failure on a later day; other hosts are unaffected."""
    web = Web({"https://gone.edu/a": Exception("dns"), "https://gone.edu/b": Exception("dns")})
    items = [lab(None, "https://gone.edu/a", "https://gone.edu/b", "https://ok.edu/")]
    day1, _ = run(web, items)
    assert {u: r.status for u, r in day1.items()} == {
        "https://gone.edu/a": "suspect",
        "https://gone.edu/b": "suspect",
        "https://ok.edu/": "ok",
    }
    day2, _ = run(web, items, day1, today=TODAY + timedelta(days=1))
    assert day2["https://gone.edu/a"].status == "broken"


def test_offline_dns_aborts_the_pass_and_saves_nothing() -> None:
    """H1: macOS offline also says EAI_NONAME; the probe hosts failing too means offline."""
    old = LinkResult("ok", TODAY - timedelta(days=30), 200)
    cache = {"https://a.edu/": old, "https://gone-from-site.edu/": old}
    web = Web({"https://b.edu/": (200, {}, ""), "https://a.edu/": Exception("dns")})
    out, warnings = run(
        web, [lab(None, "https://b.edu/", "https://a.edu/")], cache, resolve=lambda _h: False
    )
    assert out == cache
    assert warnings == [
        "Link check: DNS fails for known-good hosts too (offline?); results not saved"
    ]


def test_retry_after_delays_the_next_check_within_the_cap() -> None:
    url = "https://a.edu/"
    waiting = LinkResult("unknown", TODAY, 429, not_before=TODAY + timedelta(days=3))
    web = Web()
    out, _ = run(web, [lab(None, url)], {url: waiting}, today=TODAY + timedelta(days=2))
    assert web.requests == [] and out[url] is waiting
    run(web, [lab(None, url)], {url: waiting}, today=TODAY + timedelta(days=3))
    assert len(web.requests) == 1
    # a not_before beyond the cap (a corrupt or hostile file) is ignored
    far = replace(waiting, not_before=TODAY + timedelta(days=400))
    run(web, [lab(None, url)], {url: far}, today=TODAY + timedelta(days=2))
    assert len(web.requests) == 2


def test_suspect_links_are_kept_and_marked_in_the_site_copy() -> None:
    page = "https://a.edu/p"
    p = profile(lab_url="https://lab.org/")
    item = replace(lab(page, page, "https://a.edu/other"), profile=p)
    (out,) = apply_links([item], {page: res("suspect"), "https://lab.org/": res("suspect")})
    assert out.contact_url == page
    assert out.profile is not None and out.profile.lab_url == "https://lab.org/"
    assert dict(out.link_status) == {page: "suspect", "https://lab.org/": "suspect"}


def test_cache_round_trip_and_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "data" / "links.json"
    assert load_links(path, today=TODAY, warnings=[]) == {}
    cache = {
        "https://a.edu/": LinkResult("redirected", TODAY, 200, "https://a.edu/x", ""),
        "https://b.edu/": LinkResult("broken", TODAY, None, None, "DNS: b.edu not resolved"),
        "https://c.edu/": LinkResult("unknown", TODAY, 429, None, "", TODAY + timedelta(days=2)),
    }
    path.parent.mkdir()
    save_links(path, cache)
    assert load_links(path, today=TODAY, warnings=[]) == cache
    assert json.loads(path.read_text())["version"] == links.CACHE_VERSION


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        '{"version": 99, "links": {}}',
        '{"version": 1, "links": []}',
        '{"version": 1, "links": {"https://a.edu/": {"status": "fine", "checked": "2026-12-17"}}}',
        '{"version": 1, "links": {"https://a.edu/": {"status": "ok", "checked": 5}}}',
        (
            '{"version": 1, "links": {"https://a.edu/": {"status": "ok", "checked": "2026-12-17", '
            '"code": "200"}}}'
        ),
        '{"version": 1, "links": {"https://a.edu/": "ok"}}',
        (
            '{"version": 1, "links": {"https://a.edu/": {"status": "redirected", '
            '"checked": "2026-12-17", "final_url": "javascript:alert(1)"}}}'
        ),
        (
            '{"version": 1, "links": {"https://a.edu/": {"status": "ok", '
            '"checked": "2026-12-17", "not_before": 7}}}'
        ),
        (
            '{"version": 1, "links": {"https://a.edu/": {"status": "ok", "checked": "2026-12-17", '
            '"final_url": 3}}}'
        ),
    ],
)
def test_corrupt_cache_is_moved_aside(tmp_path: Path, body: str) -> None:
    path = tmp_path / "links.json"
    path.write_text(body, encoding="utf-8")
    warnings: list[str] = []
    assert load_links(path, today=TODAY, warnings=warnings) == {}
    assert warnings and not path.exists()


# ---- applying results to the site data --------------------------------------------------------


def res(status: links.LinkStatus, final: str | None = None) -> LinkResult:
    return LinkResult(status, TODAY, None, final)


def test_no_results_leave_items_unchanged() -> None:
    item = lab("https://a.edu/p", "https://a.edu/p")
    assert apply_links([item], {}) == [item]


def test_broken_contact_falls_back_to_the_next_healthy_source_url() -> None:
    guessed = "https://psych.edu/directory/Gaudry-reamegraim"
    real = "https://psych.edu/directory/gaudry-j-reamegraim"
    item = lab(guessed, guessed, "https://openalex.org/A1", real)
    (out,) = apply_links([item], {guessed: res("broken"), real: res("ok")})
    assert out.contact_url == real
    assert out.source_urls == ("https://openalex.org/A1", real)  # the dead page is not shown
    assert out.link_status == ((guessed, "broken"),)
    assert out.id == item.id


def test_fallback_prefers_checked_healthy_links_over_unchecked_or_blocked() -> None:
    dead, blocked, unchecked, good = (f"https://a.edu/{n}" for n in ("d", "b", "u", "g"))
    item = lab(dead, dead, blocked, unchecked, good)
    cache = {dead: res("broken"), blocked: res("bot_blocked"), good: res("redirected", good + "2")}
    (out,) = apply_links([item], cache)
    assert out.contact_url == good + "2"
    (out,) = apply_links([item], {dead: res("broken"), blocked: res("bot_blocked")})
    assert out.contact_url == blocked


def test_broken_contact_without_fallback_is_dropped_but_reported() -> None:
    """Breabrean: only the stale physics page; treat the 404 as no link."""
    page = "https://physics.edu/people/profile/gwendolen-breabrean/"
    (out,) = apply_links([lab(page, page)], {page: res("broken")})
    assert out.contact_url is None
    assert out.link_status == ((page, "broken"),)


def test_wrong_landing_contact_falls_back_or_stays_marked() -> None:
    page = "https://ti.ac.jp/english/staff/post-00.html"
    other = "https://dept.ti.ac.jp/ukhusliom"
    (out,) = apply_links(
        [lab(page, page, other)], {page: res("wrong_landing", "https://ti.ac.jp/")}
    )
    assert out.contact_url == other
    (out,) = apply_links([lab(page, page)], {page: res("wrong_landing", "https://ti.ac.jp/")})
    assert out.contact_url == page and out.link_status == ((page, "wrong_landing"),)


def test_non_lab_broken_contact_is_dropped_without_fallback() -> None:
    page, program = "https://a.edu/contact", "https://a.edu/program"
    item = make_opportunity(
        type=OppType.FUNDING, title="Grant", today=TODAY, contact_url=page, source_urls=(program,)
    )
    (out,) = apply_links([item], {page: res("broken")})
    assert out.contact_url is None


def test_broken_lab_url_is_dropped_others_are_marked_and_redirects_replaced() -> None:
    p = profile(
        lab_url="https://sandlab.cs.edu/",
        own_words_url="https://ccrf.edu/x",
        undergrad_quote_url="https://old.edu/join",
        strict_rule_url=None,
        title=Quote("Professor", "https://pme.edu/faculty/azra"),
        awards=(Quote("Prize", "https://pme.edu/faculty/azra"),),
        digest=(DigestItem("x", "https://dead.org/"),),
    )
    extras = Enrichment(
        grants=(Grant("NSF", "g", None, TODAY, "https://nsf.gov/show-award?AWD_ID=1"),),
        awards=(Quote("Prize", "https://dead.org/"),),
        digest=(DigestItem("y", "https://ok.org/"),),
    )
    item = replace(lab("http://pme.edu/faculty/azra", "http://pme.edu/faculty/azra"), profile=p)
    item = replace(item, extras=extras)
    cache = {
        "https://sandlab.cs.edu/": res("broken"),
        "https://ccrf.edu/x": res("bot_blocked"),
        "https://old.edu/join": res("wrong_landing", "https://old.edu/"),
        "http://pme.edu/faculty/azra": res("redirected", "https://pme.edu/directory/azra"),
        "https://pme.edu/faculty/azra": res("redirected", "https://pme.edu/directory/azra"),
        "https://dead.org/": res("broken"),
        "https://nsf.gov/show-award?AWD_ID=1": res(
            "redirected", "https://nsf.gov/show-award/?AWD_ID=1"
        ),
        "https://ok.org/": res("ok"),
    }
    (out,) = apply_links([item], cache)
    assert out.contact_url == "https://pme.edu/directory/azra"
    assert out.source_urls == ("https://pme.edu/directory/azra",)
    assert out.profile is not None and out.extras is not None
    assert out.profile.lab_url is None
    assert out.profile.own_words_url == "https://ccrf.edu/x"
    assert out.profile.undergrad_quote_url == "https://old.edu/join"
    assert out.profile.title == Quote("Professor", "https://pme.edu/directory/azra")
    assert out.profile.awards == (Quote("Prize", "https://pme.edu/directory/azra"),)
    assert out.profile.digest == (DigestItem("x", "https://dead.org/"),)
    assert out.extras.grants[0].url == "https://nsf.gov/show-award/?AWD_ID=1"
    assert out.extras.awards == (Quote("Prize", "https://dead.org/"),)
    assert dict(out.link_status) == {
        "https://sandlab.cs.edu/": "broken",
        "https://ccrf.edu/x": "bot_blocked",
        "https://old.edu/join": "wrong_landing",
        "https://dead.org/": "broken",
    }


def test_redirects_that_collide_dedupe_source_urls() -> None:
    a, b = "http://a.edu/p", "https://a.edu/p"
    (out,) = apply_links([lab(None, a, b)], {a: res("redirected", b)})
    assert out.source_urls == (b,)


def test_challenge_text_is_found_in_a_long_body_and_reading_stops_early() -> None:
    body = "<title>Just a moment...</title>" + "x" * 20000
    web = Web({"https://lab.org/": (403, {}, body)})
    result = checker(web).check("https://lab.org/", TODAY)
    assert result.status == "bot_blocked" and "Cloudflare" in result.note


def test_healthy_lab_url_is_kept_and_redirects_are_replaced() -> None:
    p = profile(lab_url="http://lab.org/azra")
    item = replace(lab(None, "https://a.edu/x"), profile=p)
    (out,) = apply_links([item], {"http://lab.org/azra": res("redirected", "https://lab.org/azra")})
    assert out.profile is not None and out.profile.lab_url == "https://lab.org/azra"
    assert out.link_status == ()


def test_index_page_to_its_directory_is_not_a_wrong_landing() -> None:
    start = "https://home.ttic.edu/~mmexample/index.html"
    web = Web({start: moved("https://home.ttic.edu/~mmexample/")})
    result = checker(web).check(start, TODAY)
    assert (result.status, result.final_url) == ("redirected", "https://home.ttic.edu/~mmexample/")


@pytest.mark.parametrize(
    "value",
    ["²", "1²", "٣", "9" * 5000, "\x00", "", "   ", "-5", "1e9", "Mon, 99 Foo 2026 25:61:61 GMT"],
)
def test_unreadable_retry_after_means_one_day_and_never_crashes(value: str) -> None:
    """N1: "²".isdigit() is True but int("²") raises; a huge number must not overflow."""
    assert links._retry_after_days(value, TODAY) == 1


def test_unreadable_retry_after_does_not_fail_the_pass() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # raw bytes on the wire, as a server would send them
        return httpx.Response(429, headers=[(b"retry-after", "²".encode())])

    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": UA})
    warnings: list[str] = []
    out = check_links(
        client,
        [lab(None, "https://a.edu/")],
        {},
        TODAY,
        warnings=warnings,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        resolve=lambda _h: True,
    )
    assert out["https://a.edu/"].status == "unknown"
    assert out["https://a.edu/"].not_before == TODAY + timedelta(days=1)


def test_default_resolver_gives_up_after_its_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    release = threading.Event()

    def hangs(*_a: object) -> object:
        release.wait(5)
        return []

    monkeypatch.setattr("atelier.links.socket.getaddrinfo", hangs)
    monkeypatch.setattr(links, "RESOLVE_TIMEOUT", 0.05)
    try:
        assert links._resolves("www.uchicago.edu") is False
    finally:
        release.set()


def test_cached_downgrade_redirect_is_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "links.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "links": {
                    "https://a.edu/": {
                        "status": "redirected",
                        "checked": "2026-12-17",
                        "final_url": "http://a.edu/",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    warnings: list[str] = []
    assert load_links(path, today=TODAY, warnings=warnings) == {}
    assert warnings


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/admin", "http://169.254.169.254/latest", "http://192.168.1.1/"]
)
def test_a_private_address_is_never_requested(url: str) -> None:
    web = Web()
    result = checker(web).check(url, TODAY)
    assert result == LinkResult("unknown", TODAY, note="non-public address")
    assert web.requests == []


def test_a_redirect_to_a_private_address_is_not_followed() -> None:
    start = "https://pme.uchicago.edu/faculty/azra"
    web = Web({start: moved("http://169.254.169.254/latest/meta-data")})
    result = checker(web).check(start, TODAY)
    assert result == LinkResult("unknown", TODAY, note="non-public address")
    assert [u for _, u in web.requests] == [start]


def test_a_public_name_resolving_to_a_private_address_is_not_requested() -> None:
    web = Web()
    c = LinkChecker(
        web.client(),
        host_delay=0,
        resolve=lambda _h: True,
        addresses=lambda h: ["10.0.0.7"] if h == "intranet.example.org" else ["93.184.216.34"],
    )
    result = c.check("https://intranet.example.org/", TODAY)
    assert result.note == "non-public address" and web.requests == []
    assert c.check("https://lab.example.org/", TODAY).status == "ok"


def test_a_link_with_an_explicit_port_is_still_checked() -> None:
    web = Web()
    assert checker(web).check("https://lab.example.org:8443/x", TODAY).status == "ok"


def test_check_links_passes_the_address_guard_through() -> None:
    url, ok = "https://intranet.example.org/", "https://lab.example.org/"
    web = Web()

    def addresses(host: str) -> list[str]:
        return ["10.0.0.7"] if host == "intranet.example.org" else ["93.184.216.34"]

    got, _ = run(web, [lab(None, url, ok)], addresses=addresses)
    assert got[url].note == "non-public address" and got[ok].status == "ok"
    assert all(u != url for _, u in web.requests)


def test_a_gaierror_with_a_dns_errno_is_a_dns_failure_whatever_its_text() -> None:
    import socket

    from atelier.links import _dns_failure

    exc = socket.gaierror(socket.EAI_NONAME, "opaque resolver text")
    assert _dns_failure(exc)


# ---- broken pages are not shown as sources; a person whose UChicago pages are all gone ------


def test_broken_source_urls_are_hidden_but_kept_in_link_status() -> None:
    dead, alive = "https://dept.uchicago.edu/azra", "https://efi.uchicago.edu/azra"
    item = replace(lab(alive, dead, alive), faculty_status="core", in_directory=True)
    (out,) = apply_links([item], {dead: res("broken"), alive: res("ok")})
    assert out.source_urls == (alive,)
    assert out.link_status == ((dead, "broken"),)
    assert (out.faculty_status, out.faculty_note) == ("core", None)  # one UChicago page lives


def test_every_uchicago_page_gone_marks_a_person_off_the_directories_moved() -> None:
    dead = "https://medicine.uchicago.edu/faculty/azra-example"
    grant = "https://reporter.example.gov/project/1"
    item = replace(lab(dead, dead, grant), faculty_status="core", in_directory=False)
    (out,) = apply_links([item], {dead: res("broken")})
    assert out.faculty_status == "moved"
    assert out.faculty_note == "probably moved on: UChicago profile page is gone"
    assert out.source_urls == (grant,)
    listed = replace(item, in_directory=True)
    (out,) = apply_links([listed], {dead: res("broken")})
    assert out.faculty_status == "core"
    assert out.faculty_note == "check: UChicago profile page is gone (still on a directory)"
    noted = replace(listed, faculty_note="Argonne joint appointment")
    (out,) = apply_links([noted], {dead: res("broken")})
    assert out.faculty_note == "Argonne joint appointment"
    emeritus = replace(item, faculty_status="emeritus", faculty_note="emeritus")
    (out,) = apply_links([emeritus], {dead: res("broken")})
    assert (out.faculty_status, out.faculty_note) == ("emeritus", "emeritus")
    (out,) = apply_links([replace(item, faculty_status=None)], {dead: res("suspect")})
    assert out.faculty_status is None
