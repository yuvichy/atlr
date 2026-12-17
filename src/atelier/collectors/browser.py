"""Opt-in browser reading: pages that refuse plain HTTP are rendered in a real Chrome.

Sources marked ``fetch = "browser"`` in ``sources.toml`` are opened in
Google Chrome through Playwright (``channel="chrome"``; the bundled Chromium when Chrome is not
installed) with a persistent profile in the gitignored ``local/browser-profile/``, so cookies
and sessions stay on this Mac and never reach git. The run is headed by default (bot challenges
block headless browsers); ``headless = true`` in ``local/browser.toml`` changes that.

Human pace: one page at a time (one site at a time), at least ``MIN_DELAY`` seconds between
pages and at most ``MAX_PAGES_CAP`` pages per run. The browser's own User-Agent is used. A bot
challenge is waited out (never solved or evaded) for ``challenge_timeout`` seconds; if it does
not clear the source is reported as needing a manual visit. robots.txt is honoured unless the
source sets ``robots_override = true`` (an explicit, dated user approval in ``sources.toml``).
Login sources (``login = "handshake"``) are read only after ``atelier browser-login handshake``
recorded a login in the profile; otherwise, or when the session has expired, they are reported
as "needs login". Nothing here ever types credentials.

The rendered HTML is handed to the usual parsers and AI extraction through ``BrowserPages``,
which offers the same ``text(name, url)`` call as the HTTP ``Fetcher``. Every failure is
isolated per source and ends up as a coverage row with a clear reason.
"""

import re
import time
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from atelier.collectors.public import LOGIN_SITES, Source
from atelier.models import SourceFailure

PROFILE_DIR = Path("local") / "browser-profile"
CONFIG_FILE = Path("local") / "browser.toml"
MIN_DELAY = 10.0
MAX_PAGES_CAP = 15
DEFAULT_CHALLENGE_TIMEOUT = 45.0
NAV_TIMEOUT_MS = 60_000
IDLE_TIMEOUT_MS = 15_000
SETTLE_MS = 2_000
LOOK_TRIES = 3
LOOK_RETRY_MS = 500

BrowserStatus = Literal["ok", "failed", "needs_login", "skipped"]

# Interstitials of bot-check services (Cloudflare and the DSI "Please wait... request is being
# verified" page, NOTES.md 2026-12-16). Matched on the title and the start of the HTML.
_CHALLENGE = re.compile(
    r"just a moment|checking your browser|request is being verified|verify(?:ing)? you are "
    r"(?:a )?human|attention required|cf-chl|challenge-platform|cf_chl_opt",
    re.IGNORECASE,
)
_CHALLENGE_TITLE = re.compile(r"^\s*please wait", re.IGNORECASE)
_LOGIN_PATH = re.compile(r"(?:^|/)(?:login|log_in|sign_in|signin|sso|saml|idp|shibboleth|auth)\b")
_LOGIN_HOST = re.compile(r"(?:^|[.-])(?:login|sso|shibboleth|okta|idp|auth|cas)[.-]")
_PASSWORD_FIELD = re.compile(r"<input[^>]+type=[\"']?password", re.IGNORECASE)
_CHALLENGE_SCAN = 50_000


class BrowserUnavailable(Exception):
    """The browser could not be started (Playwright or Chrome missing, profile in use)."""


# ---- configuration -----------------------------------------------------------------------


@dataclass(frozen=True)
class BrowserConfig:
    """``local/browser.toml``. Without the file the browser step is off."""

    enabled: bool = False
    headless: bool = False
    max_pages: int = MAX_PAGES_CAP
    delay: float = MIN_DELAY
    challenge_timeout: float = DEFAULT_CHALLENGE_TIMEOUT


def _flag(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"browser.toml: {key} must be true or false")  # noqa: TRY004
    return value


def _seconds(data: dict[str, Any], key: str, default: float, low: float) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or value < low:
        raise ValueError(f"browser.toml: {key} must be a number of at least {low:g}")
    return float(value)


def load_browser_config(path: Path) -> BrowserConfig:
    """Read and validate ``local/browser.toml``; a missing file means the step is off."""
    if not path.exists():
        return BrowserConfig()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: invalid TOML: {exc}") from exc
    unknown = sorted(
        set(data) - {"enabled", "headless", "max_pages", "delay_seconds", "challenge_timeout"}
    )
    if unknown:
        raise ValueError(f"browser.toml: unknown settings: {', '.join(unknown)}")
    pages = data.get("max_pages", MAX_PAGES_CAP)
    if isinstance(pages, bool) or not isinstance(pages, int) or not 1 <= pages <= MAX_PAGES_CAP:
        raise ValueError(
            f"browser.toml: max_pages must be a whole number from 1 to {MAX_PAGES_CAP}"
        )
    return BrowserConfig(
        enabled=_flag(data, "enabled", True),
        headless=_flag(data, "headless", False),
        max_pages=pages,
        delay=_seconds(data, "delay_seconds", MIN_DELAY, MIN_DELAY),
        challenge_timeout=_seconds(data, "challenge_timeout", DEFAULT_CHALLENGE_TIMEOUT, 5.0),
    )


def login_marker(profile_dir: Path, site: str) -> Path:
    """Written by ``atelier browser-login SITE`` once the user has logged in (no secrets)."""
    return profile_dir / f".logged-in-{site}"


# ---- results handed to the parsers -------------------------------------------------------


@dataclass(frozen=True)
class BrowserResult:
    """What happened to one source: ``pages`` maps each URL read to its rendered HTML."""

    source: str
    status: BrowserStatus
    note: str
    pages: Mapping[str, str] = field(default_factory=dict)


class BrowserPages:
    """The rendered pages of one run, read like the HTTP ``Fetcher`` (``text(name, url)``)."""

    def __init__(self, results: Iterable[BrowserResult] = ()) -> None:
        self._results = {r.source: r for r in results}

    def __iter__(self) -> Iterator[BrowserResult]:
        return iter(self._results.values())

    def result(self, name: str) -> BrowserResult | None:
        return self._results.get(name)

    def readable(self, source: Source) -> bool:
        """True when ``source`` is a browser source that was read this run."""
        found = self._results.get(source.name)
        return source.fetch == "browser" and found is not None and found.status == "ok"

    def text(self, name: str, url: str) -> str:
        found = self._results.get(name)
        if found is None:
            raise SourceFailure(f"{url} was not read in the browser")
        if url not in found.pages:
            raise SourceFailure(found.note if found.status != "ok" else f"{url} was not read")
        return found.pages[url]


# ---- reading pages -----------------------------------------------------------------------


@dataclass(frozen=True)
class Rendering:
    """One look at the open page."""

    url: str  # after redirects
    status: int | None  # HTTP status of the navigation, None when unknown
    title: str
    html: str


class Renderer(Protocol):
    def open(self, url: str) -> Rendering:
        """Navigate to ``url`` and return the page once its document has loaded."""
        ...

    def settle(self) -> Rendering:
        """Wait a moment (a challenge may be clearing) and look at the page again."""
        ...


def is_challenge(page: Rendering) -> bool:
    head = page.html[:_CHALLENGE_SCAN]
    return bool(
        _CHALLENGE.search(page.title)
        or _CHALLENGE_TITLE.search(page.title)
        or _CHALLENGE.search(head)
    )


def looks_like_login(page: Rendering) -> bool:
    """A login wall: a login/SSO path or host, or a password field on the page."""
    got = urlsplit(page.url)
    return bool(
        _LOGIN_PATH.search(got.path.lower())
        or _LOGIN_HOST.search(got.hostname or "")
        or _PASSWORD_FIELD.search(page.html)
    )


class _Skip(Exception):
    def __init__(self, status: BrowserStatus, note: str) -> None:
        super().__init__(note)
        self.status = status
        self.note = note


@dataclass
class _Pace:
    """Page budget and spacing shared by every source of the run."""

    config: BrowserConfig
    sleep: Callable[[float], None]
    used: int = 0

    def next_page(self) -> None:
        if self.used >= self.config.max_pages:
            raise _Skip(
                "skipped",
                f"browser page budget ({self.config.max_pages} per run) used up; read next run",
            )
        if self.used:
            self.sleep(self.config.delay)
        self.used += 1


def _read(
    renderer: Renderer,
    url: str,
    source: Source,
    pace: _Pace,
    clock: Callable[[], float],
) -> str:
    pace.next_page()
    page = renderer.open(url)
    deadline = clock() + pace.config.challenge_timeout
    error: str | None = None
    while is_challenge(page):
        if clock() >= deadline:
            last = f" (last browser error: {error})" if error else ""
            raise _Skip(
                "failed",
                f"bot check did not clear within {pace.config.challenge_timeout:g} s; "
                f"needs a manual visit{last}",
            )
        try:
            page = renderer.settle()
        except Exception as exc:  # noqa: BLE001 - a reloading challenge page: look again
            error = _describe(exc)
    if source.login is not None and looks_like_login(page):
        raise _Skip(
            "needs_login",
            f"needs login (session expired): run `atelier browser-login {source.login}`",
        )
    if page.status is not None and page.status >= 400:
        raise _Skip("failed", f"HTTP {page.status} in the browser for {url}")
    if not page.html.strip():
        raise _Skip("failed", f"empty page in the browser for {url}")
    return page.html


def _gate(
    source: Source, profile_dir: Path, robots_allows: Callable[[str, str], bool]
) -> tuple[BrowserStatus, str] | None:
    """Why ``source`` must not be opened at all, or None."""
    if source.login is not None and not login_marker(profile_dir, source.login).exists():
        return "needs_login", f"needs login: run `atelier browser-login {source.login}` once"
    if not source.robots_override:
        for url in (source.url, *source.pages):
            if not robots_allows(source.name, url):
                return "failed", f"robots.txt disallows {url}; not read in the browser"
    return None


def read_sources(
    sources: Iterable[Source],
    open_renderer: Callable[[], AbstractContextManager[Renderer]],
    *,
    config: BrowserConfig,
    profile_dir: Path,
    robots_allows: Callable[[str, str], bool],
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> BrowserPages:
    """Read every ``fetch = "browser"`` source, one page at a time, and report each one.

    Sources that need a login nobody recorded, or that robots.txt forbids (without
    ``robots_override``), are reported without opening the browser; the browser starts only if
    something is left to read. A source with several URLs keeps the pages that loaded.
    """
    wanted = [s for s in sources if s.fetch == "browser"]
    results: list[BrowserResult] = []
    to_read: list[Source] = []
    for source in wanted:
        gate = _gate(source, profile_dir, robots_allows)
        if gate is None:
            to_read.append(source)
        else:
            results.append(BrowserResult(source.name, gate[0], gate[1]))
    if not to_read:
        return BrowserPages(results)
    pace = _Pace(config, sleep)
    try:
        with open_renderer() as renderer:
            for source in to_read:
                results.append(_read_source(renderer, source, pace, clock))
    except Exception as exc:  # noqa: BLE001 - start-up or shutdown failure: report, keep reads
        reason = str(exc) if isinstance(exc, BrowserUnavailable) else _describe(exc)
        done = {r.source for r in results}
        results += [
            BrowserResult(s.name, "failed", f"browser unavailable: {reason}")
            for s in to_read
            if s.name not in done
        ]
    return BrowserPages(results)


def _read_source(
    renderer: Renderer, source: Source, pace: _Pace, clock: Callable[[], float]
) -> BrowserResult:
    pages: dict[str, str] = {}
    problems: list[str] = []
    status: BrowserStatus = "failed"
    for url in (source.url, *source.pages):
        try:
            pages[url] = _read(renderer, url, source, pace, clock)
        except _Skip as skip:
            problems.append(skip.note)
            status = skip.status
            if skip.status != "failed":  # no login or no budget: the other pages fare the same
                break
        except Exception as exc:  # noqa: BLE001 - a browser error must not stop the other sources
            problems.append(f"browser error for {url}: {_describe(exc)}")
    if pages:
        read = f"read in Chrome ({len(pages)} page{'s' if len(pages) > 1 else ''})"
        return BrowserResult(source.name, "ok", "; ".join([read, *problems]), pages)
    return BrowserResult(source.name, status, "; ".join(problems))


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {_first_line(exc)}"


def _first_line(exc: Exception) -> str:
    text = str(exc).strip()
    return text.splitlines()[0][:200] if text else "no details"


# ---- the real browser (Playwright) ---------------------------------------------------------


def _sync_playwright() -> AbstractContextManager[Any]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - playwright is a project dependency
        raise BrowserUnavailable("Playwright is not installed (run `uv sync`)") from exc
    return sync_playwright()


def launch_context(playwright: Any, profile_dir: Path, *, headless: bool) -> Any:
    """A persistent context in Google Chrome, else the bundled Chromium."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.chmod(0o700)
    errors: list[str] = []
    for channel in ("chrome", None):
        options: dict[str, Any] = {"headless": headless}
        if channel is not None:
            options["channel"] = channel
        try:
            return playwright.chromium.launch_persistent_context(str(profile_dir), **options)
        except Exception as exc:  # noqa: BLE001 - try the next browser, then report both
            errors.append(f"{channel or 'chromium'}: {_first_line(exc)}")
    raise BrowserUnavailable(
        "could not start Chrome or Chromium (is another atelier browser open? "
        f"`uv run playwright install chromium` installs Chromium): {'; '.join(errors)}"
    )


class PlaywrightRenderer:
    """``Renderer`` over one Playwright page."""

    def __init__(self, page: Any) -> None:
        self._page = page
        self._status: int | None = None

    def _look(self) -> Rendering:
        """The page now; retried while a navigation (e.g. a challenge reload) is under way."""
        for _ in range(LOOK_TRIES - 1):
            try:
                return self._snapshot()
            except Exception:  # noqa: BLE001 - the page is navigating: look again shortly
                self._page.wait_for_timeout(LOOK_RETRY_MS)
        return self._snapshot()

    def _snapshot(self) -> Rendering:
        return Rendering(
            url=str(self._page.url),
            status=self._status,
            title=str(self._page.title()),
            html=str(self._page.content()),
        )

    def _idle(self) -> None:
        try:
            self._page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
        except Exception:  # noqa: BLE001, S110 - a page that keeps polling is still readable
            pass

    def open(self, url: str) -> Rendering:
        response = self._page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        self._status = int(response.status) if response is not None else None
        self._idle()  # let the page's own scripts fetch its data
        return self._look()

    def settle(self) -> Rendering:
        self._page.wait_for_timeout(SETTLE_MS)
        self._status = None  # the challenge page's status no longer applies
        self._idle()
        return self._look()


class _Session(AbstractContextManager[Renderer]):
    def __init__(
        self,
        profile_dir: Path,
        headless: bool,
        start: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        self._profile_dir = profile_dir
        self._headless = headless
        self._start = start
        self._playwright: AbstractContextManager[Any] | None = None
        self._context: Any = None

    def __enter__(self) -> Renderer:
        self._playwright = self._start()
        playwright = self._playwright.__enter__()
        try:
            self._context = launch_context(playwright, self._profile_dir, headless=self._headless)
        except BrowserUnavailable:
            self._playwright.__exit__(None, None, None)
            raise
        pages = self._context.pages
        page = pages[0] if pages else self._context.new_page()
        return PlaywrightRenderer(page)

    def __exit__(self, *exc: object) -> None:
        try:
            self._context.close()
        finally:
            assert self._playwright is not None
            self._playwright.__exit__(None, None, None)


def chrome_session(
    profile_dir: Path,
    *,
    headless: bool,
    start: Callable[[], AbstractContextManager[Any]] = _sync_playwright,
) -> AbstractContextManager[Renderer]:
    """One Chrome window for the whole run (closed afterwards, including on errors)."""
    return _Session(profile_dir, headless, start)


def browser_login(
    site: str,
    profile_dir: Path,
    *,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
    start: Callable[[], AbstractContextManager[Any]] = _sync_playwright,
) -> int:
    """Open ``site``'s login page in the persistent profile, headed, and wait until the user
    says they are done. The login is recorded only when the page has left the login screen."""
    url = LOGIN_SITES.get(site)
    if url is None:
        say(f"atelier: unknown site {site!r}; known: {', '.join(sorted(LOGIN_SITES))}")
        return 2
    try:
        with chrome_session(profile_dir, headless=False, start=start) as renderer:
            renderer.open(url)
            ask(f"Log in to {site} in the Chrome window, then press Enter here: ")
            page = renderer.settle()
    except BrowserUnavailable as exc:
        say(f"atelier: {exc}")
        return 1
    if looks_like_login(page):
        say(f"Still on a login page ({page.url}); nothing recorded. Try again.")
        return 1
    login_marker(profile_dir, site).write_text("logged in via atelier browser-login\n")
    say(f"Login to {site} recorded in {profile_dir} (cookies stay in that folder, never in git).")
    return 0


BrowserStep = Callable[[list[Source], Callable[[str, str], bool]], BrowserPages]


def browser_step(config: BrowserConfig, profile_dir: Path) -> BrowserStep:
    """The pipeline's browser step: ``step(sources, robots_allows)`` reads the browser
    sources in one Chrome session with ``config``."""

    def step(sources: list[Source], robots_allows: Callable[[str, str], bool]) -> BrowserPages:
        return read_sources(
            sources,
            lambda: chrome_session(profile_dir, headless=config.headless),
            config=config,
            profile_dir=profile_dir,
            robots_allows=robots_allows,
        )

    return step
