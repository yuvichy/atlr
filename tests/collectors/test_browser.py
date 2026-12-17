"""The browser step and human assist, with fake renderers and fake Playwright objects.

No real browser runs here and no window opens. One optional integration test drives a real
headless Chrome on a local ``data:`` page; it runs only when ``ATELIER_BROWSER_IT=1``."""

import json
import os
import signal
import threading
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

import pytest

from atelier.collectors import browser
from atelier.collectors.browser import (
    GROW_CAP_MS,
    GROW_STEP_MS,
    MAX_TABS,
    MIN_DELAY,
    BrowserConfig,
    BrowserPages,
    BrowserResult,
    BrowserUnavailable,
    HardLimit,
    NeedsHuman,
    PlaywrightRenderer,
    Renderer,
    Rendering,
    StoredPage,
    Window,
    browser_login,
    browser_step,
    chrome_window,
    enter_waiter,
    headless_tab,
    health_line,
    human_session,
    is_challenge,
    item_kind,
    launch_context,
    load_browser_config,
    load_pages,
    load_queue,
    login_marker,
    looks_like_login,
    needs_human,
    queue_listing,
    queue_page,
    queue_urls,
    read_sources,
    registry_urls,
    save_pages,
    save_queue,
    tab_passed,
    unblock,
    unblock_order,
    wayback_snapshot,
)
from atelier.collectors.public import LOGIN_SITES, Source
from atelier.models import OppType, SourceFailure

TODAY = date(2026, 12, 17)

ARGONNE = Source(
    name="Argonne TULI",
    url="https://www.anl.gov/tuli",
    kind=OppType.FUNDING,
    gated=False,
    selector_hint=None,
    automation="manual",
    fetch="browser",
)
NEURO = Source(
    name="Neurobiology",
    url="https://neurobiology.uchicago.edu/our-faculty",
    kind=OppType.LAB,
    gated=False,
    selector_hint=None,
    automation="manual",
    fetch="browser",
    robots_override=True,
    override_approved=True,
)
HANDSHAKE = Source(
    name="Handshake",
    url="https://uchicago.joinhandshake.com/stu/postings",
    kind=OppType.POSITION,
    gated=True,
    selector_hint=None,
    automation="manual",
    fetch="browser",
    robots_override=True,
    override_approved=True,
    login="handshake",
    pages=("https://uchicago.joinhandshake.com/stu/saved_searches",),
)
HTTP_SOURCE = Source(
    name="Plain",
    url="https://plain.example.edu/",
    kind=OppType.FUNDING,
    gated=False,
    selector_hint="h3",
    automation="auto",
)
ALLOWED = queue_urls([ARGONNE, NEURO, HANDSHAKE])
FIXTURES = Path(__file__).parent.parent / "fixtures"


def page(url: str, html: str = "<html><body><h3>TULI</h3></body></html>", **kw: Any) -> Rendering:
    values: dict[str, Any] = {"url": url, "status": 200, "title": "Page", "html": html}
    values.update(kw)
    return Rendering(**values)


CHALLENGE = Rendering(
    url="https://www.anl.gov/tuli",
    status=403,
    title="Just a moment...",
    html="<html><body><div id='challenge-platform'></div></body></html>",
    cf_ray=True,
)


@dataclass
class FakeRenderer:
    """``open(url)`` answers from ``pages`` (a Rendering or an exception); ``settle()`` answers
    from ``later`` in turn (repeating the last), or raises when the entry is an exception."""

    pages: dict[str, Rendering | Exception] = field(default_factory=dict)
    later: list[Rendering | Exception] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)
    settles: int = 0

    def open(self, url: str) -> Rendering:
        self.opened.append(url)
        found = self.pages.get(url, page(url))
        if isinstance(found, Exception):
            raise found
        return found

    def settle(self) -> Rendering:
        self.settles += 1
        found = self.later[min(self.settles, len(self.later)) - 1]
        if isinstance(found, Exception):
            raise found
        return found


@dataclass
class Clock:
    now: float = 0.0
    step: float = 0.0

    def __call__(self) -> float:
        self.now += self.step
        return self.now


@dataclass
class FakeFetcher:
    """robots decisions and Wayback answers (url -> text, or an exception)."""

    allow: bool = True
    texts: dict[str, str | Exception] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)
    fetched: list[str] = field(default_factory=list)

    def allowed(self, name: str, url: str) -> bool:
        self.asked.append(url)
        return self.allow

    def text(self, name: str, url: str) -> str:
        self.fetched.append(url)
        found = self.texts.get(url, SourceFailure(f"HTTP 404 for {url}"))
        if isinstance(found, Exception):
            raise found
        return found


def opener(renderer: FakeRenderer) -> Any:
    @contextmanager
    def open_it() -> Iterator[Renderer]:
        yield renderer

    return open_it


def never_opened() -> AbstractContextManager[Any]:
    raise AssertionError("the browser must not start")


def run(
    sources: list[Source],
    renderer: FakeRenderer,
    tmp_path: Path,
    *,
    config: BrowserConfig | None = None,
    sleeps: list[float] | None = None,
    clock: Clock | None = None,
    fetcher: FakeFetcher | None = None,
    open_renderer: Any = None,
    last_live: dict[str, date] | None = None,
) -> BrowserPages:
    slept = sleeps if sleeps is not None else []
    return read_sources(
        sources,
        open_renderer or opener(renderer),
        config=config or BrowserConfig(enabled=True),
        profile_dir=tmp_path / "profile",
        fetcher=fetcher or FakeFetcher(),
        queue_path=tmp_path / "needs_human.json",
        pages_path=tmp_path / "browser-pages.json",
        today=TODAY,
        sleep=slept.append,
        clock=clock or Clock(step=1.0),
        last_live=last_live,
    )


def queued_in(folder: Path) -> list[NeedsHuman]:
    return load_queue(folder / "needs_human.json", ALLOWED)


def logged_in(tmp_path: Path) -> None:
    (tmp_path / "profile").mkdir(exist_ok=True)
    login_marker(tmp_path / "profile", "handshake").write_text("x")


# ---- configuration ---------------------------------------------------------------------------


def test_missing_config_means_off(tmp_path: Path) -> None:
    assert load_browser_config(tmp_path / "browser.toml") == BrowserConfig()
    assert BrowserConfig().enabled is False


def test_config_file_enables_and_sets_every_knob(tmp_path: Path) -> None:
    path = tmp_path / "browser.toml"
    path.write_text("max_pages = 5\ndelay_seconds = 20\n")
    assert load_browser_config(path) == BrowserConfig(enabled=True, max_pages=5, delay=20.0)
    path.write_text("enabled = false\n")
    assert load_browser_config(path).enabled is False


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("enabled = ", "invalid TOML"),
        ("headless = false\n", "unknown settings: headless"),  # runs are always headless
        ("max_pages = 41\n", "max_pages"),
        ("max_pages = 0\n", "max_pages"),
        ("max_pages = true\n", "max_pages"),
        ('enabled = "yes"\n', "enabled"),
        ("delay_seconds = 2\n", "delay_seconds must be a number of at least 10"),
        ("delay_seconds = true\n", "delay_seconds"),
    ],
)
def test_bad_config_is_rejected(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "browser.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        load_browser_config(path)


def test_human_pace_limits() -> None:
    # 15 pages until 2026-12-19, then 18 for the Booth, Chemistry and BSD directories, then
    # 24 for six walled program pages of the opportunity catalogue, then 40 for the bsd-data department rosters
    assert MIN_DELAY >= 10 and browser.MAX_PAGES_CAP <= 40 and MAX_TABS <= 10
    assert browser.PROFILE_DIR == Path("local") / "browser-profile"
    assert browser.HUMAN_WAIT_SECONDS == 600


# ---- the queue and the stored pages ----------------------------------------------------------


def entry(url: str, priority: int = 0, first: str = "2026-12-10", **kw: Any) -> NeedsHuman:
    return NeedsHuman(url, urlsplit(url).hostname or "", "bot check", first, priority, **kw)


def test_queue_round_trip_keeps_first_seen_and_orders_by_importance(tmp_path: Path) -> None:
    path = tmp_path / "needs_human.json"
    assert load_queue(path, ALLOWED) == [] and health_line(path, ALLOWED) is None
    queue = queue_page([], NEURO.url, "bot check", date(2026, 12, 1), NEURO)
    queue = queue_page(queue, ARGONNE.url, "bot check", date(2026, 12, 5), ARGONNE)
    queue = queue_page(queue, NEURO.url, "bot check", TODAY, NEURO)  # again: first_seen kept
    save_queue(path, queue)
    loaded = load_queue(path, ALLOWED)
    assert [e.url for e in loaded] == [ARGONNE.url, NEURO.url]  # deadline programs first
    assert loaded[1].first_seen == "2026-12-01" and loaded[1].priority == 2
    assert loaded[0] == NeedsHuman(
        ARGONNE.url, "www.anl.gov", "bot check", "2026-12-05", 0, "Argonne TULI", ""
    )
    raw = json.loads(path.read_text())["pages"][0]
    assert {"url", "host", "reason", "first_seen"} <= set(raw)
    assert health_line(path, ALLOWED) == "2 pages need a human click — run `atelier unblock`"
    save_queue(path, loaded[:1])
    assert health_line(path, ALLOWED) == "1 page needs a human click — run `atelier unblock`"


def test_queue_urls_are_the_browser_sources_pages() -> None:
    assert queue_urls([ARGONNE, HTTP_SOURCE, HANDSHAKE]) == {
        ARGONNE.url,
        HANDSHAKE.url,
        *HANDSHAKE.pages,
    }


def test_registry_urls_reads_the_registry_or_gives_none(tmp_path: Path) -> None:
    registry = tmp_path / "sources.toml"
    assert registry_urls(registry) == frozenset()  # missing
    registry.write_text("not toml [")
    assert registry_urls(registry) == frozenset()
    registry.write_text(
        '[[source]]\nname = "A"\nurl = "https://a.example.edu/"\nkind = "funding"\n'
        'automation = "manual"\nfetch = "browser"\n'
    )
    assert registry_urls(registry) == {"https://a.example.edu/"}


@pytest.mark.parametrize(
    "bad",
    [
        {"url": "https://evil.example/x"},  # not a configured source
        {"url": "file:///etc/passwd"},
        {"url": "javascript:alert(1)"},
        {"url": "http://www.anl.gov/tuli"},  # not exactly the configured URL
        {"login": "myspace"},  # not a known sign-in site
        {"priority": "high"},
    ],
)
def test_queue_keeps_only_configured_http_pages(tmp_path: Path, bad: dict[str, object]) -> None:
    path = tmp_path / "needs_human.json"
    good = asdict(entry(ARGONNE.url))
    tampered = {**asdict(entry(NEURO.url)), **bad}
    path.write_text(json.dumps({"version": 1, "pages": [good, tampered]}))
    assert [e.url for e in load_queue(path, ALLOWED)] == [ARGONNE.url]


def test_queue_host_comes_from_the_url(tmp_path: Path) -> None:
    path = tmp_path / "needs_human.json"
    forged = {**asdict(entry(ARGONNE.url)), "host": "evil.example"}
    path.write_text(json.dumps({"version": 1, "pages": [forged]}))
    assert load_queue(path, ALLOWED)[0].host == "www.anl.gov"


@pytest.mark.parametrize("text", ["not json", '{"pages": [{"url": 1}]}', "[]", '{"pages": 3}'])
def test_unreadable_queue_is_empty(tmp_path: Path, text: str) -> None:
    path = tmp_path / "needs_human.json"
    path.write_text(text)
    assert load_queue(path, ALLOWED) == []


def test_pages_store_round_trip_private_and_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "browser-pages.json"
    assert load_pages(path) == {}
    save_pages(path, {ARGONNE.url: StoredPage(TODAY, "<p>x</p>")})
    assert load_pages(path) == {ARGONNE.url: StoredPage(TODAY, "<p>x</p>")}
    assert path.stat().st_mode & 0o777 == 0o600  # pages read while signed in stay private
    path.chmod(0o644)
    save_pages(path, {})
    assert path.stat().st_mode & 0o777 == 0o600
    path.write_text('{"pages": {"u": {"fetched": "soon"}}}')
    assert load_pages(path) == {}


# ---- results ---------------------------------------------------------------------------------


def test_browser_pages_read_like_a_fetcher() -> None:
    pages = BrowserPages(
        [
            BrowserResult(ARGONNE.name, "ok", "read", {ARGONNE.url: "<p>x</p>"}),
            BrowserResult(NEURO.name, "needs_human", "needs a human click"),
        ]
    )
    assert [r.source for r in pages] == [ARGONNE.name, NEURO.name]
    assert pages.text(ARGONNE.name, ARGONNE.url) == "<p>x</p>"
    assert pages.readable(ARGONNE) and not pages.readable(NEURO)
    assert not pages.readable(replace(ARGONNE, fetch="http"))
    assert not pages.readable(HANDSHAKE)
    assert pages.result("nope") is None
    with pytest.raises(SourceFailure, match="human click"):
        pages.text(NEURO.name, NEURO.url)
    with pytest.raises(SourceFailure, match="was not read"):
        pages.text(ARGONNE.name, "https://www.anl.gov/other")
    with pytest.raises(SourceFailure, match="not read in the browser"):
        pages.text("nope", "https://x.example/")


# ---- pure detection ----------------------------------------------------------------------------


REAL_CHALLENGE = (FIXTURES / "cf_challenge.html").read_text()
NORMAL_CF_PAGE = (FIXTURES / "cf_normal_page.html").read_text()


@pytest.mark.parametrize(
    "rendering",
    [
        CHALLENGE,
        page("https://x.edu/", title="Just a moment..."),
        page("https://x.edu/", title="Attention Required! | Cloudflare"),
        page("https://x.edu/", title="Performing security verification"),
        page("https://x.edu/", status=200, title="", html=REAL_CHALLENGE),  # cf_chl_opt
        page("https://x.edu/", status=403, html="<p>Forbidden</p>", cf_ray=True),
        page("https://x.edu/", status=503, html="<p>busy</p>", cf_ray=True),
    ],
)
def test_challenge_detected(rendering: Rendering) -> None:
    assert is_challenge(rendering)
    assert needs_human(rendering, login=False) == "bot check"


def test_real_challenge_fixture_is_a_challenge_with_its_own_title() -> None:
    title = REAL_CHALLENGE.split("<title>")[1].split("</title>")[0]
    assert is_challenge(
        page("https://www.anl.gov/tuli", status=403, title=title, html=REAL_CHALLENGE, cf_ray=True)
    )


@pytest.mark.parametrize(
    "rendering",
    [
        # A normal Cloudflare-served page that loads Cloudflare's bot-detection script from
        # /cdn-cgi/challenge-platform/: readable, not a challenge.
        page("https://www.anl.gov/tuli", title="TULI | Argonne", html=NORMAL_CF_PAGE, cf_ray=True),
        page("https://x.edu/", html='<script src="/cdn-cgi/challenge-platform/x"></script>'),
        page("https://x.edu/", html='<div class="cf-turnstile" data-sitekey="k"></div>'),
        page("https://x.edu/", title="Please wait...", html="<p>Please wait for March 1</p>"),
        page("https://x.edu/", html="<p>Please verify you are human by email</p>"),
        page("https://x.edu/", status=403, html="<p>Forbidden</p>"),  # no cf-ray: plain 403
        page("https://x.edu/", status=200, cf_ray=True),  # Cloudflare-served normal page
    ],
)
def test_not_a_challenge(rendering: Rendering) -> None:
    assert not is_challenge(rendering)


def test_login_detection() -> None:
    assert looks_like_login(page("https://uchicago.joinhandshake.com/login"))
    assert looks_like_login(page("https://shibboleth.uchicago.edu/idp/profile/SAML2"))
    assert looks_like_login(page("https://x.edu/a", html='<input type="password" name="p">'))
    assert not looks_like_login(page("https://app.joinhandshake.com/stu/postings"))
    wall = page("https://uchicago.joinhandshake.com/login")
    assert needs_human(wall, login=True) == "needs login"
    assert needs_human(wall, login=False) is None
    assert needs_human(page("https://x.edu/"), login=True) is None


SIGN_IN = NeedsHuman(
    HANDSHAKE.url, "uchicago.joinhandshake.com", "needs login", "", 0, HANDSHAKE.name, "handshake"
)
POSTINGS = "https://app.joinhandshake.com/stu/postings"


@pytest.mark.parametrize(
    ("rendering", "passed"),
    [
        (page(ARGONNE.url), True),
        (page("https://www.anl.gov/tuli?ref=1", status=304), True),  # same host, below 400
        (CHALLENGE, False),
        (page(ARGONNE.url, html="  "), False),
        (page(ARGONNE.url, status=403), False),  # a plain 403 is no pass
        (page(ARGONNE.url, status=None), False),  # main-document status unknown
        (page("chrome-error://chromewebdata/"), False),  # Chrome's own error page
        (page("about:blank"), False),
        (page("data:text/html,<p>x</p>"), False),
        (page("https://evil.example/tuli"), False),  # left the queued host
        (page("https://www.anl.gov.evil.example/tuli"), False),
    ],
)
def test_challenge_tab_passes_only_on_a_real_page_of_its_host(
    rendering: Rendering, passed: bool
) -> None:
    assert tab_passed(rendering, entry(ARGONNE.url)) is passed


@pytest.mark.parametrize(
    ("rendering", "passed"),
    [
        (page(POSTINGS), True),
        (page("https://uchicago.joinhandshake.com/stu/saved_searches"), True),
        (page("https://uchicago.joinhandshake.com/login"), False),
        (page("https://app.joinhandshake.com/explore"), False),  # no known signed-in path
        (page(POSTINGS, html='<form><input type="password" name="p"></form>'), False),
        (page(POSTINGS, html='<a href="/auth">Sign in with UChicago</a>'), False),  # SSO button
        (page(POSTINGS, html="<button class='x'>\n Log in\n</button>"), False),
        (page(POSTINGS, status=401), False),
        (page(POSTINGS, title="Just a moment..."), False),
        (page("https://app.joinhandshake.com.evil.example/stu/postings"), False),
    ],
)
def test_sign_in_tab_passes_only_when_signed_in(rendering: Rendering, passed: bool) -> None:
    assert tab_passed(rendering, SIGN_IN) is passed


def test_sign_in_tab_of_a_site_without_a_signed_in_rule_never_passes() -> None:
    assert not tab_passed(page(POSTINGS), replace(SIGN_IN, login="elsewhere"))


def test_every_sign_in_site_has_a_signed_in_rule() -> None:
    assert set(browser.SIGNED_IN) == set(LOGIN_SITES)


def test_unblock_order_puts_deadline_programs_first_and_caps_tabs() -> None:
    queue = [
        entry("https://people.edu/a", priority=2, first="2026-12-01"),
        entry("https://events.edu/a", priority=1, first="2026-12-01"),
        entry("https://grants.edu/new", priority=0, first="2026-12-15"),
        entry("https://grants.edu/old", priority=0, first="2026-12-02"),
    ]
    assert [e.url for e in unblock_order(queue)] == [
        "https://grants.edu/old",
        "https://grants.edu/new",
        "https://events.edu/a",
        "https://people.edu/a",
    ]
    many = [entry(f"https://h{i}.edu/", first=f"2026-12-{i + 1:02d}") for i in range(14)]
    assert len(unblock_order(many)) == MAX_TABS == 10
    assert unblock_order(many)[0].url == "https://h0.edu/"


def test_queue_listing_and_kinds(tmp_path: Path) -> None:
    path = tmp_path / "needs_human.json"
    login = replace(entry(HANDSHAKE.url, priority=0), reason="needs login", login="handshake")
    save_queue(path, [entry(NEURO.url, priority=2), login])
    assert item_kind(login) == "login" and item_kind(entry(NEURO.url)) == "challenge"
    assert queue_listing(path, ALLOWED) == [
        {
            "url": HANDSHAKE.url,
            "host": "uchicago.joinhandshake.com",
            "kind": "login",
            "priority": 0,
        },
        {"url": NEURO.url, "host": "neurobiology.uchicago.edu", "kind": "challenge", "priority": 2},
    ]


# ---- the Wayback Machine fallback ------------------------------------------------------------

API = "https://archive.org/wayback/available?url=https%3A%2F%2Fwww.anl.gov%2Ftuli"
SNAP = "https://web.archive.org/web/20261201120000id_/https://www.anl.gov/tuli"


def wayback_answer(stamp: str = "20261201120000", **extra: object) -> str:
    closest: dict[str, object] = {"available": True, "status": "200", "timestamp": stamp}
    closest.update(extra)
    return json.dumps({"archived_snapshots": {"closest": closest}})


def test_wayback_snapshots_older_than_eighteen_months_are_never_used() -> None:
    assert browser.WAYBACK_MAX_AGE_DAYS == 548
    edge = TODAY - timedelta(days=548)
    stamp = edge.strftime("%Y%m%d") + "000000"
    fetcher = FakeFetcher(texts={API: wayback_answer(stamp)})
    fetcher.texts[SNAP.replace("20261201120000", stamp)] = "<p>edge</p>"
    assert wayback_snapshot(fetcher, ARGONNE.url, TODAY) == (edge, "<p>edge</p>")
    old = (TODAY - timedelta(days=549)).strftime("%Y%m%d") + "000000"
    stale = FakeFetcher(texts={API: wayback_answer(old)})
    stale.texts[SNAP.replace("20261201120000", old)] = "<p>old</p>"
    assert wayback_snapshot(stale, ARGONNE.url, TODAY) is None


def test_wayback_snapshot_dated_after_today_is_never_used() -> None:
    future = SNAP.replace("20261201120000", "20261218000000")
    fetcher = FakeFetcher(texts={API: wayback_answer("20261218000000"), future: "<p>x</p>"})
    assert wayback_snapshot(fetcher, ARGONNE.url, TODAY) is None
    assert fetcher.fetched == [API]  # the snapshot itself is never fetched


def test_wayback_snapshot_uses_the_raw_closest_copy() -> None:
    fetcher = FakeFetcher(texts={API: wayback_answer(), SNAP: "<p>archived</p>"})
    assert wayback_snapshot(fetcher, ARGONNE.url, TODAY) == (date(2026, 12, 1), "<p>archived</p>")
    assert fetcher.fetched == [API, SNAP]


@pytest.mark.parametrize(
    "texts",
    [
        {},  # the API failed
        {API: "not json"},
        {API: json.dumps({"archived_snapshots": {}})},  # nothing archived
        {API: wayback_answer(available=False)},
        {API: wayback_answer(status="404")},
        {API: wayback_answer(stamp="20200101000000")},  # too old
        {API: wayback_answer(stamp="20261017000000")},  # 61 days: older than the 60-day limit
        {API: wayback_answer()},  # the snapshot itself failed
        {API: wayback_answer(), SNAP: "   "},
    ],
)
def test_wayback_snapshot_gives_up_quietly(texts: dict[str, str | Exception]) -> None:
    assert wayback_snapshot(FakeFetcher(texts=texts), ARGONNE.url, TODAY) is None


# ---- headless reading ----------------------------------------------------------------------------


def test_reads_each_page_once_at_human_pace(tmp_path: Path) -> None:
    renderer = FakeRenderer()
    sleeps: list[float] = []
    second = replace(ARGONNE, name="Argonne internships", url="https://www.anl.gov/interns")
    pages = run([ARGONNE, HTTP_SOURCE, second], renderer, tmp_path, sleeps=sleeps)
    assert renderer.opened == [ARGONNE.url, second.url]  # the http source is never opened
    assert sleeps == [MIN_DELAY]  # nothing before the first page, the delay between pages
    first = pages.result(ARGONNE.name)
    assert first is not None and first.status == "ok" and first.note == "read in Chrome (1 page)"
    assert "TULI" in pages.text(second.name, second.url)
    assert pages.result(HTTP_SOURCE.name) is None
    assert queued_in(tmp_path) == []


def test_no_browser_sources_never_starts_the_browser(tmp_path: Path) -> None:
    pages = run([HTTP_SOURCE], FakeRenderer(), tmp_path, open_renderer=never_opened)
    assert list(pages) == []
    assert not (tmp_path / "needs_human.json").exists()


def test_page_budget_skips_the_rest(tmp_path: Path) -> None:
    sources = [replace(ARGONNE, name=f"S{i}", url=f"https://www.anl.gov/{i}") for i in range(3)]
    pages = run(sources, FakeRenderer(), tmp_path, config=BrowserConfig(enabled=True, max_pages=2))
    last = pages.result("S2")
    assert last is not None and last.status == "skipped"
    assert "page budget (2 per run) used up" in last.note


def test_non_interactive_challenge_clears_by_itself(tmp_path: Path) -> None:
    renderer = FakeRenderer(
        {ARGONNE.url: CHALLENGE}, later=[RuntimeError("context destroyed"), page(ARGONNE.url)]
    )
    pages = run([ARGONNE], renderer, tmp_path)
    result = pages.result(ARGONNE.name)
    assert result is not None and result.status == "ok" and renderer.settles == 2
    assert renderer.opened == [ARGONNE.url]  # waited, never reloaded


def test_walled_page_is_queued_without_retry_or_window(tmp_path: Path) -> None:
    renderer = FakeRenderer({ARGONNE.url: CHALLENGE}, later=[CHALLENGE])
    fetcher = FakeFetcher()
    pages = run([ARGONNE], renderer, tmp_path, clock=Clock(step=5.0), fetcher=fetcher)
    result = pages.result(ARGONNE.name)
    assert result is not None and result.status == "needs_human"
    assert result.note == "needs a human click (bot check) — run `atelier unblock`"
    assert renderer.opened == [ARGONNE.url] and renderer.settles <= 3
    assert fetcher.fetched == [API]  # the Wayback Machine was asked first
    (queued,) = queued_in(tmp_path)
    assert (queued.url, queued.reason, queued.first_seen, queued.priority) == (
        ARGONNE.url,
        "bot check",
        "2026-12-17",
        0,
    )


def test_recent_unblock_copy_beats_the_wayback_machine(tmp_path: Path) -> None:
    save_pages(
        tmp_path / "browser-pages.json", {ARGONNE.url: StoredPage(date(2026, 12, 10), "<p>u</p>")}
    )
    renderer = FakeRenderer({ARGONNE.url: CHALLENGE}, later=[CHALLENGE])
    fetcher = FakeFetcher()
    pages = run([ARGONNE], renderer, tmp_path, clock=Clock(step=20.0), fetcher=fetcher)
    result = pages.result(ARGONNE.name)
    assert result is not None and result.status == "ok"
    assert pages.text(ARGONNE.name, ARGONNE.url) == "<p>u</p>"
    assert "read via `atelier unblock` on 2026-12-10" in result.note
    assert fetcher.fetched == [] and queued_in(tmp_path) == []


def test_stale_copy_falls_back_to_a_dated_wayback_snapshot(tmp_path: Path) -> None:
    save_pages(
        tmp_path / "browser-pages.json", {ARGONNE.url: StoredPage(date(2026, 11, 1), "<p>old</p>")}
    )
    renderer = FakeRenderer({ARGONNE.url: CHALLENGE}, later=[CHALLENGE])
    fetcher = FakeFetcher(texts={API: wayback_answer(), SNAP: "<p>archived</p>"})
    pages = run([ARGONNE], renderer, tmp_path, clock=Clock(step=20.0), fetcher=fetcher)
    result = pages.result(ARGONNE.name)
    assert result is not None and result.status == "ok"
    assert pages.text(ARGONNE.name, ARGONNE.url) == "<p>archived</p>"
    assert "Wayback Machine snapshot of 2026-12-01 (possibly stale)" in result.note
    # The parsers get the snapshot's date, and the live page still waits for a human.
    assert result.snapshots == {ARGONNE.url: date(2026, 12, 1)}
    assert pages.snapshot(ARGONNE.name, ARGONNE.url) == date(2026, 12, 1)
    assert pages.snapshot(ARGONNE.name, "https://www.anl.gov/other") is None
    assert pages.snapshot("nope", ARGONNE.url) is None
    (queued,) = queued_in(tmp_path)
    assert (queued.url, queued.reason) == (ARGONNE.url, "bot check")


@pytest.mark.parametrize("live", [date(2026, 12, 1), date(2026, 12, 10)])
def test_snapshot_not_newer_than_the_last_live_read_is_never_used(
    tmp_path: Path, live: date
) -> None:
    fetcher = FakeFetcher(texts={API: wayback_answer(), SNAP: "<p>archived</p>"})
    renderer = FakeRenderer({ARGONNE.url: CHALLENGE}, later=[CHALLENGE])
    pages = run(
        [ARGONNE],
        renderer,
        tmp_path,
        clock=Clock(step=20.0),
        fetcher=fetcher,
        last_live={ARGONNE.name: live},
    )
    result = pages.result(ARGONNE.name)
    assert result is not None and result.status == "needs_human"
    assert result.snapshots == {}
    assert [e.url for e in queued_in(tmp_path)] == [ARGONNE.url]


def test_snapshot_newer_than_the_last_live_read_is_used(tmp_path: Path) -> None:
    fetcher = FakeFetcher(texts={API: wayback_answer(), SNAP: "<p>archived</p>"})
    renderer = FakeRenderer({ARGONNE.url: CHALLENGE}, later=[CHALLENGE])
    pages = run(
        [ARGONNE],
        renderer,
        tmp_path,
        clock=Clock(step=20.0),
        fetcher=fetcher,
        last_live={ARGONNE.name: date(2026, 11, 30), "other": date(2026, 12, 15)},
    )
    assert pages.snapshot(ARGONNE.name, ARGONNE.url) == date(2026, 12, 1)


def test_live_pages_have_no_snapshot_date(tmp_path: Path) -> None:
    pages = run([ARGONNE], FakeRenderer(), tmp_path)
    assert pages.snapshot(ARGONNE.name, ARGONNE.url) is None


@pytest.mark.parametrize("status", [403, 429])
def test_plain_refusal_takes_the_wayback_then_queue_path(tmp_path: Path, status: int) -> None:
    refused = page(ARGONNE.url, status=status, html="<p>Forbidden</p>")  # no Cloudflare
    fetcher = FakeFetcher(texts={API: wayback_answer(), SNAP: "<p>archived</p>"})
    pages = run([ARGONNE], FakeRenderer({ARGONNE.url: refused}), tmp_path, fetcher=fetcher)
    assert pages.text(ARGONNE.name, ARGONNE.url) == "<p>archived</p>"
    assert pages.snapshot(ARGONNE.name, ARGONNE.url) == date(2026, 12, 1)
    assert [e.url for e in queued_in(tmp_path)] == [ARGONNE.url]
    nothing = run([ARGONNE], FakeRenderer({ARGONNE.url: refused}), tmp_path / "b")
    result = nothing.result(ARGONNE.name)
    assert result is not None and result.status == "needs_human"


def test_never_signed_in_source_joins_the_queue_without_opening(tmp_path: Path) -> None:
    pages = run([HANDSHAKE], FakeRenderer(), tmp_path, open_renderer=never_opened)
    result = pages.result(HANDSHAKE.name)
    assert result is not None and result.status == "needs_human"
    assert "atelier browser-login handshake" in result.note
    (queued,) = queued_in(tmp_path)
    assert (queued.reason, queued.login, queued.priority) == ("needs login", "handshake", 0)


def test_signed_in_source_reads_its_pages(tmp_path: Path) -> None:
    logged_in(tmp_path)
    renderer = FakeRenderer()
    pages = run([HANDSHAKE], renderer, tmp_path)
    result = pages.result(HANDSHAKE.name)
    assert result is not None and result.status == "ok" and len(result.pages) == 2
    assert result.note == "read in Chrome (2 pages)"
    assert renderer.opened == [HANDSHAKE.url, *HANDSHAKE.pages]


def test_expired_login_is_queued_and_stops(tmp_path: Path) -> None:
    logged_in(tmp_path)
    wall = page("https://uchicago.joinhandshake.com/login")
    renderer = FakeRenderer({HANDSHAKE.url: wall})
    fetcher = FakeFetcher()
    pages = run([HANDSHAKE], renderer, tmp_path, fetcher=fetcher)
    result = pages.result(HANDSHAKE.name)
    assert result is not None and result.status == "needs_human"
    assert result.note.startswith("needs login")
    assert renderer.opened == [HANDSHAKE.url] and fetcher.fetched == []  # no Wayback for logins
    assert queued_in(tmp_path)[0].reason == "needs login"


def test_page_readable_again_leaves_the_queue(tmp_path: Path) -> None:
    save_queue(
        tmp_path / "needs_human.json",
        [entry(ARGONNE.url), entry(NEURO.url), entry("https://evil.example/")],
    )
    run([ARGONNE, replace(NEURO, fetch="http", automation="auto")], FakeRenderer(), tmp_path)
    assert queued_in(tmp_path) == []  # read again, no longer a browser source, not configured
    save_queue(tmp_path / "needs_human.json", [entry(ARGONNE.url), entry(NEURO.url)])
    run([ARGONNE, NEURO], FakeRenderer({NEURO.url: CHALLENGE}, later=[CHALLENGE]), tmp_path)
    assert [e.url for e in queued_in(tmp_path)] == [NEURO.url]


def test_robots_is_honoured_unless_overridden(tmp_path: Path) -> None:
    fetcher = FakeFetcher(allow=False)
    renderer = FakeRenderer()
    pages = run([ARGONNE, NEURO], renderer, tmp_path, fetcher=fetcher)
    blocked = pages.result(ARGONNE.name)
    assert blocked is not None and blocked.status == "failed"
    assert blocked.note == f"robots.txt disallows {ARGONNE.url}; not read in the browser"
    assert fetcher.asked == [ARGONNE.url]  # NEURO has robots_override: never asked
    assert renderer.opened == [NEURO.url]
    unapproved = replace(ARGONNE, robots_override=True)  # built in code, past the loader
    refused = run([unapproved], FakeRenderer(), tmp_path, fetcher=fetcher).result(ARGONNE.name)
    assert refused is not None and refused.status == "failed"  # robots.txt still decides


@pytest.mark.parametrize(
    ("rendering", "note"),
    [
        (page(ARGONNE.url, status=500), f"HTTP 500 in the browser for {ARGONNE.url}"),
        (page(ARGONNE.url, status=404), f"HTTP 404 in the browser for {ARGONNE.url}"),
        (page(ARGONNE.url, html="  "), f"empty page in the browser for {ARGONNE.url}"),
    ],
)
def test_bad_pages_fail_with_a_reason(tmp_path: Path, rendering: Rendering, note: str) -> None:
    pages = run([ARGONNE], FakeRenderer({ARGONNE.url: rendering}), tmp_path)
    result = pages.result(ARGONNE.name)
    assert result is not None and (result.status, result.note) == ("failed", note)


def test_browser_errors_are_isolated_per_page(tmp_path: Path) -> None:
    logged_in(tmp_path)
    renderer = FakeRenderer(
        {
            ARGONNE.url: TimeoutError("Timeout 60000ms exceeded.\nCall log: ..."),
            HANDSHAKE.pages[0]: RuntimeError(""),
        }
    )
    pages = run([ARGONNE, HANDSHAKE], renderer, tmp_path)
    failed = pages.result(ARGONNE.name)
    assert failed is not None and failed.status == "failed"
    assert (
        failed.note == f"browser error for {ARGONNE.url}: TimeoutError: Timeout 60000ms exceeded."
    )
    partial = pages.result(HANDSHAKE.name)
    assert partial is not None and partial.status == "ok" and list(partial.pages) == [HANDSHAKE.url]
    assert partial.note.endswith("RuntimeError: no details")


def test_browser_that_cannot_start_fails_every_source(tmp_path: Path) -> None:
    def broken() -> AbstractContextManager[Renderer]:
        raise BrowserUnavailable("could not start Chrome or Chromium")

    pages = run([ARGONNE, NEURO], FakeRenderer(), tmp_path, open_renderer=broken)
    for source in (ARGONNE, NEURO):
        result = pages.result(source.name)
        assert result is not None and result.status == "failed"
        assert result.note == "browser unavailable: could not start Chrome or Chromium"


def test_crash_at_shutdown_keeps_what_was_read(tmp_path: Path) -> None:
    renderer = FakeRenderer()

    @contextmanager
    def crashing() -> Iterator[Renderer]:
        yield renderer
        raise RuntimeError("browser closed unexpectedly")

    result = run([ARGONNE], renderer, tmp_path, open_renderer=crashing).result(ARGONNE.name)
    assert result is not None and result.status == "ok"

    @contextmanager
    def dies_early() -> Iterator[Renderer]:
        raise RuntimeError("boom")
        yield renderer  # pragma: no cover - never reached

    result = run([ARGONNE], renderer, tmp_path, open_renderer=dies_early).result(ARGONNE.name)
    assert result is not None and result.note == "browser unavailable: RuntimeError: boom"


# ---- the Playwright adapter, with fake Playwright objects -------------------------------------


MAIN_FRAME = object()


@dataclass
class FakeRequest:
    navigation: bool = True

    def is_navigation_request(self) -> bool:
        return self.navigation


@dataclass
class FakeResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    request: FakeRequest = field(default_factory=FakeRequest)
    frame: object = MAIN_FRAME


@dataclass
class FakePage:
    url: str = "about:blank"
    html: str = "<html><body>ok</body></html>"
    title_text: str = "Title"
    response: FakeResponse | None = field(default_factory=lambda: FakeResponse(200))
    idle_error: bool = False
    lengths: list[int] = field(default_factory=lambda: [100])  # innerText length per look
    calls: list[str] = field(default_factory=list)
    closed: bool = False
    main_frame: object = MAIN_FRAME
    handlers: list[Any] = field(default_factory=list)

    def on(self, event: str, handler: Any) -> None:
        assert event == "response"
        self.handlers.append(handler)

    def respond(self, response: FakeResponse) -> None:
        """A response arrives (e.g. the reload after a challenge passed)."""
        for handler in self.handlers:
            handler(response)

    def goto(self, url: str, *, wait_until: str, timeout: float) -> FakeResponse | None:
        self.calls.append(f"goto {url} {wait_until} {timeout:g}")
        self.url = url
        if self.response is not None:
            self.respond(self.response)
        return self.response

    def wait_for_load_state(self, state: str, *, timeout: float) -> None:
        self.calls.append(f"idle {state}")
        if self.idle_error:
            raise TimeoutError("still busy")

    def wait_for_timeout(self, timeout: float) -> None:
        self.calls.append(f"wait {timeout:g}")

    def evaluate(self, script: str) -> int:
        self.calls.append("length")
        return self.lengths.pop(0) if len(self.lengths) > 1 else self.lengths[0]

    def title(self) -> str:
        return self.title_text

    def content(self) -> str:
        return self.html

    def close(self) -> None:
        self.closed = True


@dataclass
class FakeContext:
    pages: list[Any] = field(default_factory=list)
    closed: bool = False
    made: list[Any] = field(default_factory=list)
    factory: Any = FakePage

    def new_page(self) -> Any:
        fresh = self.factory()
        self.made.append(fresh)
        return fresh

    def close(self) -> None:
        self.closed = True


@dataclass
class FakeChromium:
    context: FakeContext = field(default_factory=FakeContext)
    fail: tuple[str, ...] = ()
    launches: list[dict[str, Any]] = field(default_factory=list)

    def launch_persistent_context(self, user_data_dir: str, **options: Any) -> FakeContext:
        self.launches.append({"dir": user_data_dir, **options})
        if options.get("channel") in self.fail:
            raise RuntimeError(f"Executable doesn't exist for {options.get('channel')}\nmore")
        return self.context


@dataclass
class FakePlaywright:
    chromium: FakeChromium = field(default_factory=FakeChromium)
    entered: int = 0
    exited: int = 0

    def __enter__(self) -> Self:
        self.entered += 1
        return self

    def __exit__(self, *exc: object) -> None:
        self.exited += 1


def test_launch_prefers_chrome_new_headless_with_sandbox_and_private_profile(
    tmp_path: Path,
) -> None:
    fake = FakePlaywright()
    profile = tmp_path / "local" / "browser-profile"
    assert launch_context(fake, profile, headless=True) is fake.chromium.context
    assert fake.chromium.launches == [
        {
            "dir": str(profile),
            "headless": True,
            "chromium_sandbox": True,  # Playwright then never passes --no-sandbox
            "timeout": browser.LAUNCH_TIMEOUT_MS,
            "channel": "chrome",
        }  # no user_agent: nothing disguises the headless browser
    ]
    assert profile.is_dir() and profile.stat().st_mode & 0o077 == 0


def test_launch_falls_back_to_new_headless_chromium_then_reports(tmp_path: Path) -> None:
    fake = FakePlaywright(FakeChromium(fail=("chrome",)))
    launch_context(fake, tmp_path / "p", headless=False)
    # "chromium", not the default channel: never chrome-headless-shell
    assert [launch["channel"] for launch in fake.chromium.launches] == ["chrome", "chromium"]
    broken = FakePlaywright(FakeChromium(fail=("chrome", "chromium")))
    with pytest.raises(BrowserUnavailable, match="chrome: Executable doesn't exist for chrome;"):
        launch_context(broken, tmp_path / "p", headless=False)


def test_renderer_opens_waits_for_scripts_and_settles() -> None:
    fake = FakePage(response=FakeResponse(403, {"CF-Ray": "x"}))
    renderer = PlaywrightRenderer(fake)
    first = renderer.open("https://x.edu/a")
    assert first == Rendering("https://x.edu/a", 403, "Title", fake.html, cf_ray=True)
    assert fake.calls == [
        "goto https://x.edu/a domcontentloaded 60000",
        "idle networkidle",
        "length",
        "wait 2000",
        "length",
        "wait 2000",
        "length",
    ]  # a page whose text is stable is read after two quiet checks
    fake.idle_error = True  # a page that keeps polling is still read
    assert renderer.settle().status == 403  # still the challenge response
    assert fake.calls[-2:] == ["wait 2000", "idle networkidle"]
    fake.respond(FakeResponse(200, request=FakeRequest(navigation=False)))  # a script
    fake.respond(FakeResponse(200, frame=object()))  # an iframe's document
    assert renderer.look().status == 403
    fake.respond(FakeResponse(200))  # the challenge passed: the page reloaded
    later = renderer.settle()
    assert later.status == 200 and not later.cf_ray
    fake.response = None
    assert renderer.open("https://x.edu/b").status is None
    assert renderer.look().url == "https://x.edu/b"
    renderer.close()
    assert fake.closed


def test_renderer_waits_while_a_late_list_is_still_growing() -> None:
    # the BSD faculty list: ~450 characters, then ~248,000 once its script has loaded the list
    fake = FakePage(lengths=[450, 450, 248_000, 248_000, 248_000])
    PlaywrightRenderer(fake).open("https://x.edu/")
    assert fake.calls.count("wait 2000") == 4  # one growth resets the quiet count
    fake = FakePage(lengths=[10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150, 160])
    PlaywrightRenderer(fake).open("https://x.edu/")
    assert fake.calls.count("wait 2000") == GROW_CAP_MS // GROW_STEP_MS  # never-ending: capped


def test_renderer_reads_what_is_there_when_the_page_navigates_while_watching() -> None:
    class Navigating(FakePage):
        def evaluate(self, script: str) -> int:
            raise RuntimeError("Execution context was destroyed")

    assert PlaywrightRenderer(Navigating()).open("https://x.edu/").title == "Title"


def test_renderer_retries_a_look_during_navigation() -> None:
    class Navigating(FakePage):
        fails: int = 0

        def title(self) -> str:
            if self.fails:
                self.fails -= 1
                raise RuntimeError("Execution context was destroyed")
            return "Title"

    fake = Navigating()
    fake.fails = 2
    assert PlaywrightRenderer(fake).open("https://x.edu/").title == "Title"
    assert fake.calls.count("wait 500") == 2
    fake.fails = 5
    with pytest.raises(RuntimeError, match="destroyed"):
        PlaywrightRenderer(fake).settle()


def test_window_reuses_the_first_tab_then_opens_new_ones() -> None:
    first = FakePage()
    context = FakeContext(pages=[first])
    window = Window(context)
    window.tab().open("https://a.edu/")
    window.tab().open("https://b.edu/")
    assert first.url == "https://a.edu/" and context.made[0].url == "https://b.edu/"
    empty = FakeContext()
    Window(empty).tab()
    assert len(empty.made) == 1


def test_chrome_window_always_closes(tmp_path: Path) -> None:
    fake = FakePlaywright()
    with (
        pytest.raises(RuntimeError),
        chrome_window(tmp_path / "p", headless=True, start=lambda: fake),
    ):
        raise RuntimeError("boom")
    assert fake.chromium.context.closed and (fake.entered, fake.exited) == (1, 1)
    broken = FakePlaywright(FakeChromium(fail=("chrome", "chromium")))
    with (
        pytest.raises(BrowserUnavailable),
        chrome_window(tmp_path / "p", headless=True, start=lambda: broken),
    ):
        pass  # pragma: no cover - never entered
    assert (broken.entered, broken.exited) == (1, 1)


def test_unattended_runs_are_plain_headless_chrome(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    (profile).mkdir()
    (profile / ".user-agent").write_text("Mozilla/5.0 Chrome/140\n")  # left by an old version
    fake = FakePlaywright()
    with headless_tab(profile, start=lambda: fake) as tab:
        tab.open("https://x.edu/")
    (launch,) = fake.chromium.launches
    assert launch["headless"] is True and "user_agent" not in launch
    assert not hasattr(browser, "saved_user_agent")


def test_sync_playwright_is_only_created_not_started() -> None:
    assert hasattr(browser._sync_playwright(), "__enter__")


def test_browser_step_reads_through_one_headless_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions: list[Path] = []
    renderer = FakeRenderer()

    @contextmanager
    def fake_tab(profile_dir: Path) -> Iterator[Renderer]:
        sessions.append(profile_dir)
        yield renderer

    monkeypatch.setattr(browser, "headless_tab", fake_tab)
    step = browser_step(BrowserConfig(enabled=True), tmp_path, today=lambda: TODAY)
    pages = step([ARGONNE], FakeFetcher())
    assert sessions == [tmp_path / "local" / "browser-profile"] and pages.readable(ARGONNE)
    assert (tmp_path / "local" / "needs_human.json").exists()


# ---- human assist ------------------------------------------------------------------------------


def test_enter_waiter_reports_enter_and_survives_no_terminal() -> None:
    pressed = enter_waiter(lambda _p: "", "")
    for _ in range(200):
        if pressed():
            break
        time.sleep(0.005)
    assert pressed()

    def no_tty(_prompt: str) -> str:
        raise EOFError

    silent = enter_waiter(no_tty, "")
    time.sleep(0.02)
    assert not silent()


class ClearsAfter(FakePage):
    """A tab whose challenge clears after ``rounds`` looks."""

    rounds: int = 1
    looks: int = 0

    def title(self) -> str:
        self.looks += 1
        return "Just a moment..." if self.looks <= self.rounds else "TULI"


def stuck_tab() -> ClearsAfter:
    tab = ClearsAfter()
    tab.rounds = 10**6
    return tab


def test_session_reads_and_closes_each_tab_as_it_passes() -> None:
    a, b = ClearsAfter(), ClearsAfter()
    a.rounds, b.rounds = 0, 2
    context = FakeContext(pages=[a], factory=lambda: b)
    sleeps: list[float] = []
    result = human_session(
        Window(context),
        [entry("https://a.edu/"), entry("https://b.edu/")],
        pressed=lambda: False,
        clock=Clock(step=1.0),
        sleep=sleeps.append,
    )
    assert result.finished_by == "done" and result.open_left == ()
    assert set(result.done) == {"https://a.edu/", "https://b.edu/"}
    assert a.closed and b.closed
    assert sleeps == [2.0]  # one wait: b passes on the second round


def test_session_ends_on_enter_or_timeout_leaving_blocked_tabs() -> None:
    by_enter = human_session(
        Window(FakeContext(pages=[stuck_tab()])),
        [entry("https://a.edu/")],
        pressed=lambda: True,
        clock=Clock(),
        sleep=lambda _s: None,
    )
    assert (by_enter.finished_by, by_enter.open_left) == ("enter", ("https://a.edu/",))
    by_time = human_session(
        Window(FakeContext(pages=[stuck_tab()])),
        [entry("https://a.edu/")],
        pressed=lambda: False,
        clock=Clock(step=301.0),
        sleep=lambda _s: None,
    )
    assert (by_time.finished_by, dict(by_time.done)) == ("timeout", {})


def test_session_deadline_starts_before_the_tabs_open() -> None:
    """Slow tabs eat into the ten minutes: once they are up, no more tabs open."""
    context = FakeContext(pages=[stuck_tab()], factory=stuck_tab)
    result = human_session(
        Window(context),
        [entry("https://a.edu/"), entry("https://b.edu/"), entry("https://c.edu/")],
        pressed=lambda: False,
        clock=Clock(step=700.0),  # the first tab alone takes longer than the whole limit
        sleep=lambda _s: None,
    )
    assert result.finished_by == "timeout"
    assert context.made == []  # only the first tab was ever opened
    assert result.open_left == ("https://a.edu/", "https://b.edu/", "https://c.edu/")


def test_session_records_progress_as_tabs_pass() -> None:
    a = ClearsAfter()
    a.rounds = 0
    progress: dict[str, str] = {}
    human_session(
        Window(FakeContext(pages=[a])),
        [entry("https://a.edu/")],
        pressed=lambda: False,
        clock=Clock(step=1.0),
        sleep=lambda _s: None,
        done=progress,
    )
    assert list(progress) == ["https://a.edu/"]


LOOK_FAILS = 3  # one full failed look (LOOK_TRIES attempts) before the page answers


def test_session_survives_tab_errors() -> None:
    class Flaky(FakePage):
        looks: int = 0

        def goto(self, url: str, *, wait_until: str, timeout: float) -> FakeResponse | None:
            self.url = url
            self.respond(FakeResponse(200))  # the document came, its scripts did not finish
            raise TimeoutError("slow")

        def title(self) -> str:
            self.looks += 1
            if self.looks <= LOOK_FAILS:
                raise RuntimeError("navigating")
            return "Fine"

        def close(self) -> None:
            raise RuntimeError("already gone")

    result = human_session(
        Window(FakeContext(pages=[Flaky()])),
        [entry("https://a.edu/")],
        pressed=lambda: False,
        clock=Clock(step=1.0),
        sleep=lambda _s: None,
    )
    assert result.finished_by == "done"


def test_hard_limit_fires_once_and_is_cancelled_on_exit() -> None:
    fired = threading.Event()
    with HardLimit(0.01, interrupt=fired.set) as limit:
        assert fired.wait(5)
    assert limit.fired
    calls: list[int] = []
    with HardLimit(30, interrupt=lambda: calls.append(1)) as quiet:
        pass
    assert not quiet.fired and calls == []
    late = HardLimit(30, interrupt=lambda: calls.append(1))
    late._fire()  # a timer that fires after the session ended does nothing
    assert not late.fired and calls == []


def test_hard_limit_is_off_before_the_window_closes(tmp_path: Path) -> None:
    limits: list[HardLimit] = []

    def make_limit(seconds: float) -> HardLimit:
        limits.append(HardLimit(seconds))
        return limits[-1]

    active_at_close: list[bool] = []

    class Closing(FakeContext):
        def close(self) -> None:
            active_at_close.append(limits[0]._active)
            super().close()

    fake = FakePlaywright(FakeChromium(Closing(pages=[FakePage(html="<p>x</p>")])))
    browser._headed_session(
        tmp_path,
        [entry("https://a.edu/")],
        pressed=lambda: True,
        start=lambda: fake,
        sleep=lambda _s: None,
        clock=Clock(step=1.0),
        timeout=30,
        limit=make_limit,
    )
    assert active_at_close == [False]  # the timer can never interrupt the window closing


def test_hard_limit_interrupts_the_main_thread() -> None:
    with pytest.raises(KeyboardInterrupt), HardLimit(0.01) as limit:
        for _ in range(2000):
            time.sleep(0.005)
    assert limit.fired


def test_hard_limit_interrupts_even_when_sigint_is_ignored() -> None:
    """Background jobs and nohup start with SIGINT ignored, which makes interrupt_main a no-op;
    the limit must still fire, and the old handler comes back afterwards."""
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with pytest.raises(KeyboardInterrupt), HardLimit(0.01) as limit:
            for _ in range(2000):
                time.sleep(0.005)
        assert limit.fired
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGINT, previous)


def test_hard_limit_off_the_main_thread_leaves_signals_alone() -> None:
    seen: list[object] = []

    def run() -> None:
        with HardLimit(60, interrupt=lambda: None):
            seen.append(signal.getsignal(signal.SIGINT))

    worker = threading.Thread(target=run)
    worker.start()
    worker.join()
    assert seen == [signal.getsignal(signal.SIGINT)]


PEOPLE = replace(NEURO, name="People", url="https://people.edu/")
UNBLOCK_SOURCES = [PEOPLE, HANDSHAKE]
UNBLOCK_URLS = queue_urls(UNBLOCK_SOURCES)


def _queue_for_unblock(root: Path) -> None:
    save_queue(
        root / "local" / "needs_human.json",
        [
            entry("https://people.edu/", priority=2),
            replace(entry(HANDSHAKE.url, priority=0), reason="needs login", login="handshake"),
            entry("https://evil.example/", priority=0),  # not configured: never opened
        ],
    )


def _queued_for_unblock(root: Path) -> list[NeedsHuman]:
    return load_queue(root / "local" / "needs_human.json", UNBLOCK_URLS)


class SignsIn(FakePage):
    def title(self) -> str:
        self.url = POSTINGS  # the user signed in
        return "Postings"


def test_unblock_reads_passed_tabs_records_login_and_closes_the_window(tmp_path: Path) -> None:
    _queue_for_unblock(tmp_path)
    people = FakePage(html="<p>people</p>")
    fake = FakePlaywright(FakeChromium(FakeContext(pages=[SignsIn()], factory=lambda: people)))
    said: list[str] = []
    summary = unblock(
        tmp_path,
        UNBLOCK_SOURCES,
        today=TODAY,
        say=said.append,
        start=lambda: fake,
        sleep=lambda _s: None,
        clock=Clock(step=1.0),
        pressed=lambda: False,
    )
    assert summary == {"done": 2, "still_blocked": 0, "timed_out": 0}
    assert fake.chromium.context.closed and fake.exited == 1  # the window never stays open
    assert fake.chromium.launches[0]["headless"] is False  # the one visible window
    assert fake.chromium.launches[0]["timeout"] == browser.LAUNCH_TIMEOUT_MS  # startup bounded
    assert len(fake.chromium.context.made) == 1  # two tabs: evil.example was never opened
    profile = tmp_path / "local" / "browser-profile"
    assert login_marker(profile, "handshake").exists()
    assert not (profile / ".user-agent").exists()
    assert _queued_for_unblock(tmp_path) == []
    stored = load_pages(tmp_path / "local" / "browser-pages.json")
    assert stored["https://people.edu/"] == StoredPage(TODAY, "<p>people</p>")
    assert "Tabs close by themselves" in said[0]


def test_unblock_timeout_keeps_the_rest_queued_and_closes_the_window(tmp_path: Path) -> None:
    _queue_for_unblock(tmp_path)
    other = stuck_tab()
    fake = FakePlaywright(FakeChromium(FakeContext(pages=[stuck_tab()], factory=lambda: other)))
    summary = unblock(
        tmp_path,
        UNBLOCK_SOURCES,
        today=TODAY,
        say=lambda _s: None,
        start=lambda: fake,
        sleep=lambda _s: None,
        clock=Clock(step=200.0),
        pressed=lambda: False,
    )
    assert summary == {"done": 0, "still_blocked": 0, "timed_out": 2}
    assert fake.chromium.context.closed and fake.exited == 1
    assert len(_queued_for_unblock(tmp_path)) == 2


def test_unblock_hard_limit_closes_a_session_stuck_past_the_deadline(tmp_path: Path) -> None:
    """The clock never moves (a hung page), so only the timer can end the session."""
    _queue_for_unblock(tmp_path)
    other = stuck_tab()
    fake = FakePlaywright(FakeChromium(FakeContext(pages=[stuck_tab()], factory=lambda: other)))
    summary = unblock(
        tmp_path,
        UNBLOCK_SOURCES,
        today=TODAY,
        say=lambda _s: None,
        start=lambda: fake,
        sleep=lambda _s: time.sleep(0.005),
        clock=Clock(),
        pressed=lambda: False,
        timeout=0.05,
    )
    assert summary == {"done": 0, "still_blocked": 0, "timed_out": 2}
    assert fake.chromium.context.closed and fake.exited == 1


def test_ctrl_c_closes_the_window_and_keeps_what_passed(tmp_path: Path) -> None:
    _queue_for_unblock(tmp_path)

    class CtrlC(FakePage):
        looks: int = 0

        def title(self) -> str:  # the user presses Ctrl-C after the tabs opened
            self.looks += 1
            if self.looks > 1:
                raise KeyboardInterrupt
            return "Just a moment..."

    fake = FakePlaywright(FakeChromium(FakeContext(pages=[SignsIn()], factory=CtrlC)))
    with pytest.raises(KeyboardInterrupt):
        unblock(
            tmp_path,
            UNBLOCK_SOURCES,
            today=TODAY,
            say=lambda _s: None,
            start=lambda: fake,
            sleep=lambda _s: None,
            clock=Clock(step=1.0),
            pressed=lambda: False,
        )
    assert fake.chromium.context.closed and fake.exited == 1
    assert login_marker(tmp_path / "local" / "browser-profile", "handshake").exists()
    assert [e.url for e in _queued_for_unblock(tmp_path)] == ["https://people.edu/"]


def test_ctrl_c_during_sign_in_closes_the_window(tmp_path: Path) -> None:
    class CtrlC(FakePage):
        def title(self) -> str:
            raise KeyboardInterrupt

    fake = FakePlaywright(FakeChromium(FakeContext(pages=[CtrlC()])))
    with pytest.raises(KeyboardInterrupt):
        _login(tmp_path, fake)
    assert fake.chromium.context.closed and fake.exited == 1
    assert not login_marker(tmp_path / "profile", "handshake").exists()


def test_unblock_finished_by_enter_counts_still_blocked(tmp_path: Path) -> None:
    _queue_for_unblock(tmp_path)
    other = stuck_tab()
    fake = FakePlaywright(FakeChromium(FakeContext(pages=[stuck_tab()], factory=lambda: other)))
    summary = unblock(
        tmp_path,
        UNBLOCK_SOURCES,
        today=TODAY,
        say=lambda _s: None,
        start=lambda: fake,
        sleep=lambda _s: None,
        clock=Clock(),
        pressed=lambda: True,
    )
    assert summary == {"done": 0, "still_blocked": 2, "timed_out": 0}
    assert fake.chromium.context.closed


def test_unblock_with_nothing_queued_or_no_browser(tmp_path: Path) -> None:
    said: list[str] = []
    assert unblock(tmp_path, UNBLOCK_SOURCES, today=TODAY, say=said.append, start=never_opened) == {
        "done": 0,
        "still_blocked": 0,
        "timed_out": 0,
    }
    assert said == ["Nothing needs a human click."]
    _queue_for_unblock(tmp_path)
    broken = FakePlaywright(FakeChromium(fail=("chrome", "chromium")))
    summary = unblock(
        tmp_path,
        UNBLOCK_SOURCES,
        today=TODAY,
        say=said.append,
        start=lambda: broken,
        pressed=lambda: False,
    )
    assert summary == {"done": 0, "still_blocked": 2, "timed_out": 0}
    assert said[-1].startswith("atelier: could not start Chrome")


def _login(tmp_path: Path, fake: FakePlaywright, site: str = "handshake") -> tuple[int, list[str]]:
    said: list[str] = []
    code = browser_login(
        site,
        tmp_path / "profile",
        say=said.append,
        start=lambda: fake,
        sleep=lambda _s: None,
        clock=Clock(step=1000.0),
        pressed=lambda: False,
    )
    return code, said


def test_login_records_the_login_once_the_tab_passes(tmp_path: Path) -> None:
    tab = SignsIn()
    fake = FakePlaywright(FakeChromium(FakeContext(pages=[tab])))
    code, said = _login(tmp_path, fake)
    assert code == 0 and tab.calls[0].startswith("goto https://uchicago.joinhandshake.com/login")
    assert fake.chromium.launches[0]["headless"] is False and fake.chromium.context.closed
    assert login_marker(tmp_path / "profile", "handshake").exists()
    assert "never in git" in said[-1]


def test_login_still_on_the_login_page_records_nothing(tmp_path: Path) -> None:
    fake = FakePlaywright(FakeChromium(FakeContext(pages=[FakePage()])))  # stays on /login
    code, said = _login(tmp_path, fake)
    assert code == 1 and "nothing recorded" in said[-1] and fake.chromium.context.closed
    assert not login_marker(tmp_path / "profile", "handshake").exists()


def test_login_unknown_site_or_no_browser(tmp_path: Path) -> None:
    code, said = _login(tmp_path, FakePlaywright(), site="myspace")
    assert code == 2 and "unknown site 'myspace'" in said[0]
    code, said = _login(tmp_path, FakePlaywright(FakeChromium(fail=("chrome", "chromium"))))
    assert code == 1 and said[-1].startswith("atelier: could not start Chrome")


# ---- optional: a real headless browser -------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("ATELIER_BROWSER_IT") != "1", reason="set ATELIER_BROWSER_IT=1 to run"
)
def test_real_headless_chrome_renders_a_local_page(tmp_path: Path) -> None:  # pragma: no cover
    html = "<html><head><title>T</title></head><body><h3>Hello</h3></body></html>"
    local = replace(ARGONNE, url=f"data:text/html,{html}", robots_override=True)
    pages = run(
        [local],
        FakeRenderer(),
        tmp_path,
        open_renderer=lambda: headless_tab(tmp_path / "profile"),
    )
    result = pages.result(local.name)
    assert result is not None and result.status == "ok", result
    assert "Hello" in pages.text(local.name, local.url)


# ---- review advisories ------------------------------------------------------------------------


@dataclass
class RecordingChromium(FakeChromium):
    events: list[str] = field(default_factory=list)

    def launch_persistent_context(self, user_data_dir: str, **options: Any) -> FakeContext:
        self.events.append("launch")
        return super().launch_persistent_context(user_data_dir, **options)


class RecordingLimit(HardLimit):
    """A hard limit whose timer never runs; it records when it is entered and left."""

    def __init__(self, seconds: float, events: list[str]) -> None:
        super().__init__(seconds, interrupt=lambda: None)
        self.events = events

    def __enter__(self) -> Self:
        self.events.append("limit on")
        return self

    def __exit__(self, *exc: object) -> None:
        self.events.append("limit off")


def test_hard_limit_starts_once_the_window_is_open(tmp_path: Path) -> None:
    tab = ClearsAfter()
    tab.rounds = 0
    chromium = RecordingChromium(FakeContext(pages=[tab]))
    fake = FakePlaywright(chromium)
    result = browser._headed_session(
        tmp_path / "profile",
        [entry("https://a.edu/")],
        pressed=lambda: False,
        start=lambda: fake,
        sleep=lambda _s: None,
        clock=Clock(step=1.0),
        timeout=600.0,
        limit=lambda seconds: RecordingLimit(seconds, chromium.events),
    )
    assert result.finished_by == "done" and set(result.done) == {"https://a.edu/"}
    assert chromium.events == ["launch", "limit on", "limit off"]
    assert fake.chromium.context.closed  # closed after the limit was left


# ---- pages the user saved (atelier ingest) ---------------------------------------------------


CCRF_DB = replace(
    ARGONNE,
    name="CCRF database",
    url="https://ccrf.uchicago.edu/undergraduate-research/research-opportunity-search",
)
ARGONNE_INTERNS = replace(ARGONNE, name="Argonne interns", url="https://www.anl.gov/tuli/interns")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (CCRF_DB.url, (CCRF_DB, CCRF_DB.url)),
        (f"{CCRF_DB.url}?type[]=mentor&page=2", (CCRF_DB, CCRF_DB.url)),
        (f"{CCRF_DB.url}/", (CCRF_DB, CCRF_DB.url)),
        ("http://www.anl.gov/tuli", (ARGONNE, ARGONNE.url)),
        (
            "https://WWW.ANL.GOV/tuli/interns?x=1",
            (ARGONNE_INTERNS, ARGONNE_INTERNS.url),
        ),
        (
            "https://www.anl.gov/tuli/other",
            (ARGONNE, ARGONNE.url),
        ),  # below the TULI page
        (
            "https://uchicago.joinhandshake.com/job-search/90000001?page=1&per_page=25",
            (HANDSHAKE, HANDSHAKE.url),
        ),
        ("https://app.joinhandshake.com/jobs/42", (HANDSHAKE, HANDSHAKE.url)),
        (
            "https://uchicago.joinhandshake.com/stu/saved_searches",
            (HANDSHAKE, HANDSHAKE.pages[0]),
        ),
        ("https://uchicago.joinhandshake.com/stu/events", (HANDSHAKE, HANDSHAKE.url)),
        ("https://uchicago.joinhandshake.com/login", None),
        ("https://www.anl.gov/tulix", None),  # not segment-wise below /tuli
        ("https://www.anl.gov/", None),
        ("https://plain.example.edu/", None),  # not a browser source
        ("ftp://www.anl.gov/tuli", None),
        ("https:///tuli", None),
        ("https://evil.example/?u=https://www.anl.gov/tuli", None),
    ],
)
def test_saved_page_source_matches_host_and_path_of_browser_sources(
    url: str, expected: tuple[Source, str] | None
) -> None:
    sources = [CCRF_DB, ARGONNE, ARGONNE_INTERNS, HANDSHAKE, HTTP_SOURCE, NEURO]
    assert browser.saved_page_source(url, sources) == expected


def saved_page(fetched: date, html: str, source: Source, page: str = "") -> StoredPage:
    return StoredPage(fetched, html, "saved", source.name, page or source.url)


def test_store_keeps_the_origin_and_refuses_unknown_ones(tmp_path: Path) -> None:
    path = tmp_path / "browser-pages.json"
    pages = {
        ARGONNE.url: StoredPage(TODAY, "<p>u</p>"),
        "https://www.anl.gov/tuli?x=1": saved_page(TODAY, "<p>s</p>", ARGONNE),
    }
    save_pages(path, pages)
    raw = json.loads(path.read_text())["pages"]
    assert raw[ARGONNE.url] == {"fetched": "2026-12-17", "html": "<p>u</p>"}  # as before
    assert raw["https://www.anl.gov/tuli?x=1"]["origin"] == "saved"
    assert raw["https://www.anl.gov/tuli?x=1"]["page"] == ARGONNE.url
    assert load_pages(path) == pages
    raw[ARGONNE.url]["origin"] = "elsewhere"
    path.write_text(json.dumps({"pages": raw}))
    assert load_pages(path) == {}


def test_saved_copies_are_fresh_pages_of_that_source_and_stale_ones_are_pruned() -> None:
    stored = {
        "https://www.anl.gov/tuli?a": saved_page(date(2026, 12, 3), "<p>a</p>", ARGONNE),
        "https://www.anl.gov/tuli?old": saved_page(date(2026, 12, 2), "<p>o</p>", ARGONNE),
        "https://www.anl.gov/tuli?future": saved_page(date(2026, 12, 18), "<p>f</p>", ARGONNE),
        ARGONNE.url: StoredPage(date(2026, 1, 1), "<p>unblock</p>"),
        "https://www.anl.gov/tuli/interns": saved_page(TODAY, "<p>i</p>", ARGONNE_INTERNS),
    }
    assert list(browser.saved_copies(stored, ARGONNE, TODAY)) == ["https://www.anl.gov/tuli?a"]
    assert set(browser.prune_saved(stored, TODAY)) == {
        "https://www.anl.gov/tuli?a",
        ARGONNE.url,  # unblock copies are not pruned here
        "https://www.anl.gov/tuli/interns",
    }


def test_a_source_saved_completely_is_served_without_opening_and_leaves_the_queue(
    tmp_path: Path,
) -> None:
    save_pages(
        tmp_path / "browser-pages.json",
        {
            "https://www.anl.gov/tuli?page=1": saved_page(date(2026, 12, 15), "<p>1</p>", ARGONNE),
            "https://www.anl.gov/tuli?page=2": saved_page(TODAY, "<p>2</p>", ARGONNE),
        },
    )
    save_queue(tmp_path / "needs_human.json", [entry(ARGONNE.url, source=ARGONNE.name)])
    pages = run([ARGONNE], FakeRenderer(), tmp_path, open_renderer=never_opened)
    tuli = pages.result(ARGONNE.name)
    assert tuli is not None and tuli.status == "ok"
    assert tuli.note == "from your saved copies (2 pages), 2026-12-15 to 2026-12-17"
    assert dict(pages.pages(ARGONNE.name)) == {
        "https://www.anl.gov/tuli?page=1": "<p>1</p>",
        "https://www.anl.gov/tuli?page=2": "<p>2</p>",
    }
    # Saved copies are copies: dated, and the configured URL reads the copy standing for it.
    assert pages.text(ARGONNE.name, ARGONNE.url) == "<p>1</p>"
    assert pages.snapshot(ARGONNE.name, ARGONNE.url) == date(2026, 12, 15)
    assert pages.oldest_snapshot(ARGONNE.name) == date(2026, 12, 15)
    assert pages.from_saved(ARGONNE.name)
    assert queued_in(tmp_path) == []


def test_a_partly_saved_source_reads_its_other_pages(tmp_path: Path) -> None:
    logged_in(tmp_path)
    save_pages(
        tmp_path / "browser-pages.json",
        {
            "https://uchicago.joinhandshake.com/job-search/1": saved_page(
                TODAY, "<p>j</p>", HANDSHAKE
            )
        },
    )
    renderer = FakeRenderer()
    pages = run([HANDSHAKE], renderer, tmp_path)
    assert renderer.opened == [HANDSHAKE.pages[0]]  # only the page no saved copy stands for
    result = pages.result(HANDSHAKE.name)
    assert result is not None and result.status == "ok"
    assert result.note == (
        "partial (saved copy for 1 of 2 pages): from your saved copy, 2026-12-17; "
        "read in Chrome (1 page)"
    )
    assert set(result.pages) == {
        "https://uchicago.joinhandshake.com/job-search/1",
        HANDSHAKE.pages[0],
    }
    assert pages.snapshot(HANDSHAKE.name, HANDSHAKE.pages[0]) is None  # read live
    assert pages.from_saved(HANDSHAKE.name)  # the only copy is the user's
    assert pages.oldest_snapshot(HANDSHAKE.name) == TODAY


def test_a_partly_saved_source_keeps_its_copies_when_the_rest_fails(tmp_path: Path) -> None:
    logged_in(tmp_path)
    save_pages(
        tmp_path / "browser-pages.json",
        {
            "https://uchicago.joinhandshake.com/job-search/1": saved_page(
                TODAY, "<p>j</p>", HANDSHAKE
            )
        },
    )
    broken = FakeRenderer({HANDSHAKE.pages[0]: page(HANDSHAKE.pages[0], status=500)})
    result = run([HANDSHAKE], broken, tmp_path).result(HANDSHAKE.name)
    assert result is not None and result.status == "ok"
    assert result.note.endswith(f"HTTP 500 in the browser for {HANDSHAKE.pages[0]}")
    assert list(result.pages) == ["https://uchicago.joinhandshake.com/job-search/1"]

    @contextmanager
    def no_chrome() -> Iterator[Renderer]:
        raise BrowserUnavailable("Chrome is missing")
        yield FakeRenderer()  # pragma: no cover

    down = run([HANDSHAKE], FakeRenderer(), tmp_path, open_renderer=no_chrome)
    result = down.result(HANDSHAKE.name)
    assert result is not None and result.status == "ok"
    assert result.note.endswith("browser unavailable: Chrome is missing")


def test_saved_copy_covers_a_never_signed_in_source(tmp_path: Path) -> None:
    save_pages(
        tmp_path / "browser-pages.json",
        {
            "https://uchicago.joinhandshake.com/job-search/1": saved_page(
                TODAY, "<p>j</p>", HANDSHAKE
            )
        },
    )
    pages = run([HANDSHAKE], FakeRenderer(), tmp_path, open_renderer=never_opened)
    result = pages.result(HANDSHAKE.name)
    assert result is not None and result.status == "ok"
    assert result.note == (
        "partial (saved copy for 1 of 2 pages): from your saved copy, 2026-12-17; "
        "needs login — run `atelier browser-login handshake` once"
    )
    assert queued_in(tmp_path) == []  # the sign-in is not queued while the copy is fresh


def test_a_saved_copy_is_not_an_unblock_fallback(tmp_path: Path) -> None:
    """A stale saved copy keyed by the configured URL is not used when the page is walled."""
    save_pages(
        tmp_path / "browser-pages.json",
        {ARGONNE.url: saved_page(date(2026, 11, 1), "<p>old save</p>", ARGONNE)},
    )
    renderer = FakeRenderer({ARGONNE.url: CHALLENGE}, later=[CHALLENGE])
    pages = run([ARGONNE], renderer, tmp_path, clock=Clock(step=20.0))
    result = pages.result(ARGONNE.name)
    assert result is not None and result.status == "needs_human"


def test_saved_pages_without_the_browser_step(tmp_path: Path) -> None:
    path = tmp_path / "browser-pages.json"
    assert browser.saved_pages([ARGONNE], path, TODAY) is None
    save_pages(path, {ARGONNE.url: saved_page(TODAY, "<p>s</p>", ARGONNE)})
    assert browser.saved_pages([HTTP_SOURCE], path, TODAY) is None
    pages = browser.saved_pages([ARGONNE, HTTP_SOURCE], path, TODAY)
    assert pages is not None and [r.source for r in pages] == [ARGONNE.name]
    assert pages.readable(ARGONNE) and pages.pages("nope") == {}


def test_pages_of_a_source_that_was_not_read_are_empty() -> None:
    pages = BrowserPages([BrowserResult(ARGONNE.name, "needs_human", "walled")])
    assert pages.pages(ARGONNE.name) == {}


def test_from_saved_only_when_every_copy_is_the_users() -> None:
    mixed = BrowserResult(
        ARGONNE.name,
        "ok",
        "x",
        {"a": "<p>a</p>", "b": "<p>b</p>"},
        {"a": date(2026, 12, 16), "b": date(2026, 12, 1)},
        frozenset({"a"}),
    )
    wayback = BrowserResult(NEURO.name, "ok", "x", {"b": "<p>b</p>"}, {"b": date(2026, 12, 1)})
    pages = BrowserPages([mixed, wayback])
    assert not pages.from_saved(ARGONNE.name)  # a Wayback snapshot is mixed in
    assert not pages.from_saved(NEURO.name) and not pages.from_saved("nope")
    assert pages.oldest_snapshot(ARGONNE.name) == date(2026, 12, 1)
    assert pages.oldest_snapshot("nope") is None
