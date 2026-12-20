"""Opt-in browser reading with human assist for bot walls and logins.

Decided 2026-12-17: real Chrome for pages that answer 403 or a bot check, for pages robots.txt
blocks and for sites behind the user's own login; no Chrome window opens during a run, and no
"verify you are human" page is met without the user there.

Tiers, so the user clicks as little as possible (coordinator design, 2026-12-17):

0. Link checks (``links.py``) call a bot-walled link ``"bot_blocked"``: the server is up and
   reachable. No human needed. Both use one challenge definition (``atelier.challenge``).
1. Content pages: real headless Chrome (``channel="chrome"``, Chrome's new headless mode, never
   chrome-headless-shell) on the persistent profile, which often passes a non-interactive
   challenge by itself (a short passive wait, ``CHALLENGE_GRACE``; nothing is clicked or
   retried). Still walled (or refused with a plain 403/429): a recent copy read by
   ``atelier unblock``, else a Wayback Machine snapshot at most ``WAYBACK_MAX_AGE_DAYS`` old
   (availability API). Items parsed from a snapshot are parsed as of the snapshot's date and
   carry ``source_snapshot`` (shown on the site as unconfirmed); the live page is still queued.
2. Only pages still blocked go to ``local/needs_human.json`` for ``atelier unblock``, deadline
   programs first, at most ``MAX_TABS`` tabs per session; the pages are read in that same
   session (Cloudflare clearance usually lasts about 30 minutes, so reusing the cookie in a later
   run is only a bonus).

* Unattended runs (``atelier run`` with the step on) are **headless only**. Sources marked
  ``fetch = "browser"`` are opened in Google Chrome through Playwright (``channel="chrome"``; the
  bundled Chromium when Chrome is missing), with the Chrome sandbox on (``--no-sandbox`` is never
  passed) and the persistent profile in the gitignored ``local/browser-profile/``. A page that
  shows a bot challenge or a login wall is not retried and no window is opened: its URL goes
  into ``local/needs_human.json`` (url, host, reason, first_seen) and the run moves on.
* ``atelier unblock`` (run by the user while at the Mac) opens ONE headed Chrome window on the
  same profile, one tab per queued host. The user clicks the checkbox (or logs in); the command
  reads each tab once it is a real page of its queued host (http(s), status below 400; a
  sign-in only once a signed-in page shows) into ``local/browser-pages.json`` (mode 600) and
  keeps the cookies in the profile. The window closes when every tab is done, on Enter, or at
  the hard ``HUMAN_WAIT_SECONDS`` limit (a timer interrupts a hung session). Headless runs never
  disguise themselves (no borrowed User-Agent). A page read by ``unblock`` is used by the runs
  for ``STORED_DAYS`` days.
* ``atelier browser-login handshake`` is the same flow for the Handshake login page.

Human pace everywhere: one page at a time, at least ``MIN_DELAY`` seconds between page loads and
at most ``MAX_PAGES_CAP`` pages per run. robots.txt is honoured unless the source sets a dated
``robots_override = true``. Nothing here types credentials or solves a challenge.

The rendered HTML is handed to the usual parsers and AI extraction through ``BrowserPages``
(``text(name, url)``, like the HTTP ``Fetcher``). Every outcome is per source and becomes a
coverage row; queued pages are a feed-health item ("N pages need a human click"), not errors.
"""

import _thread
import json
import os
import re
import signal
import threading
import time
import tomllib
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, NamedTuple, Protocol, Self
from urllib.parse import quote, urlsplit

from atelier.challenge import CHALLENGE_MARK, challenge_page
from atelier.collectors.programs import trusted
from atelier.collectors.public import (
    LOGIN_SITES,
    ROBOTS_OVERRIDE_APPROVED,
    Source,
    load_sources,
)
from atelier.models import OppType, SourceFailure
from atelier.state import atomic_write_json

PROFILE_DIR = Path("local") / "browser-profile"
CONFIG_FILE = Path("local") / "browser.toml"
QUEUE_FILE = Path("local") / "needs_human.json"
PAGES_FILE = Path("local") / "browser-pages.json"
CONTACTS_PATH = Path("data") / "contacts.json"  # atelier.enrich.contacts.CONTACTS_FILE
MIN_DELAY = 10.0
# 15 until 2026-12-19; +3 for the Booth, Chemistry and BSD directories; +6 for walled program
# pages of the opportunity catalogue (Harlow x2, Devpost, PQRSS, Halden Scholars, APS CUWQ)
# +15 for bsd-data department rosters (2026-12-19)
MAX_PAGES_CAP = 40
STORED_DAYS = 14
NAV_TIMEOUT_MS = 60_000
IDLE_TIMEOUT_MS = 15_000
SETTLE_MS = 2_000
# A page whose script loads its list late (the BSD faculty list: ~450 characters of text after 6 s,
# ~248,000 after 15 s) can look idle. After the network is idle, keep watching the page's text
# and stop once it has not grown for GROW_STABLE_CHECKS checks GROW_STEP_MS apart, or after
# GROW_CAP_MS at the most (so a page that never stops changing costs a bounded wait).
GROW_STEP_MS = 2_000
GROW_STABLE_CHECKS = 2
GROW_CAP_MS = 30_000
LOOK_TRIES = 3
LOOK_RETRY_MS = 500
HUMAN_WAIT_SECONDS = 600.0
UNBLOCK_HINT = "run `atelier unblock`"
CHALLENGE_GRACE = 15.0  # seconds a non-interactive challenge may take to clear by itself
MAX_TABS = 10
WAYBACK_API = "https://archive.org/wayback/available"
WAYBACK_MAX_AGE_DAYS = 548  # 18 months
WAYBACK = "Wayback Machine"

BrowserStatus = Literal["ok", "failed", "needs_human", "skipped"]
Reason = Literal["bot check", "needs login"]
Kind = Literal["challenge", "login"]

_CHALLENGE_SCAN = 50_000
_LOGIN_PATH = re.compile(r"(?:^|/)(?:login|log_in|sign_in|signin|sso|saml|idp|shibboleth|auth)\b")
_LOGIN_HOST = re.compile(r"(?:^|[.-])(?:login|sso|shibboleth|okta|idp|auth|cas)[.-]")
_PASSWORD_FIELD = re.compile(r"<input[^>]+type=[\"']?password", re.IGNORECASE)
# A sign-in button or link: "Sign in with ...", "Log in", "Single sign-on", "SSO".
_SIGN_IN_BUTTON = re.compile(
    r"<(?:button|a)\b[^>]*>[^<]{0,120}?(?:\b(?:sign|log)\s*(?:in|on)\b|single\s+sign|\bSSO\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SignedIn:
    """What a signed-in page of a LOGIN_SITES site looks like: one of ``hosts`` and a path
    under one of ``paths``. ``saved_paths``: the paths a page the user saved from that site
    (``atelier ingest``) may have, e.g. a filtered Handshake job search."""

    hosts: frozenset[str]
    paths: tuple[str, ...]
    saved_paths: tuple[str, ...] = ()


SIGNED_IN = {
    "handshake": SignedIn(
        frozenset({"uchicago.joinhandshake.com", "app.joinhandshake.com"}),
        ("/stu/",),
        ("/stu/", "/job-search/", "/jobs/"),
    ),
}


class BrowserUnavailable(Exception):
    """The browser could not be started (Playwright or Chrome missing, profile in use)."""


# ---- configuration -----------------------------------------------------------------------


@dataclass(frozen=True)
class BrowserConfig:
    """``local/browser.toml``. Without the file the browser step is off. Runs are always
    headless; only ``atelier unblock`` and ``atelier browser-login`` show a window."""

    enabled: bool = False
    max_pages: int = MAX_PAGES_CAP
    delay: float = MIN_DELAY


def load_browser_config(path: Path) -> BrowserConfig:
    """Read and validate ``local/browser.toml``; a missing file means the step is off."""
    if not path.exists():
        return BrowserConfig()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: invalid TOML: {exc}") from exc
    unknown = sorted(set(data) - {"enabled", "max_pages", "delay_seconds"})
    if unknown:
        raise ValueError(f"browser.toml: unknown settings: {', '.join(unknown)}")
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("browser.toml: enabled must be true or false")  # noqa: TRY004
    pages = data.get("max_pages", MAX_PAGES_CAP)
    if isinstance(pages, bool) or not isinstance(pages, int) or not 1 <= pages <= MAX_PAGES_CAP:
        raise ValueError(
            f"browser.toml: max_pages must be a whole number from 1 to {MAX_PAGES_CAP}"
        )
    delay = data.get("delay_seconds", MIN_DELAY)
    if isinstance(delay, bool) or not isinstance(delay, int | float) or delay < MIN_DELAY:
        raise ValueError(f"browser.toml: delay_seconds must be a number of at least {MIN_DELAY:g}")
    return BrowserConfig(enabled=enabled, max_pages=pages, delay=float(delay))


def login_marker(profile_dir: Path, site: str) -> Path:
    """Written by ``atelier browser-login SITE`` once the user has logged in (no secrets)."""
    return profile_dir / f".logged-in-{site}"


# ---- the human queue and the pages read with human help ----------------------------------


@dataclass(frozen=True)
class NeedsHuman:
    """A page that needs a human click (bot check) or login before it can be read.
    ``priority``: 0 deadline programs (funding, positions), 1 events, 2 people lists."""

    url: str
    host: str
    reason: str
    first_seen: str  # ISO date
    priority: int = 2
    source: str = ""
    login: str = ""  # the LOGIN_SITES entry a sign-in item belongs to


def queue_priority(source: Source) -> int:
    """Deadline programs first, then events, then people lists."""
    return {OppType.FUNDING: 0, OppType.POSITION: 0, OppType.EVENT: 1}.get(source.kind, 2)


def queue_urls(sources: Iterable[Source]) -> frozenset[str]:
    """The only URLs the queue may hold: the pages of the configured browser sources."""
    return frozenset(url for s in sources if s.fetch == "browser" for url in (s.url, *s.pages))


def _under(path: str, prefix: str) -> bool:
    """``path`` is ``prefix`` or below it, segment-wise (``/a/b`` is under ``/a``, ``/ab`` is
    not)."""
    base = prefix.rstrip("/")
    return path.rstrip("/") == base or path.startswith(base + "/")


def saved_page_source(url: str, sources: Iterable[Source]) -> tuple[Source, str] | None:
    """The configured browser source a page the user saved belongs to, with the configured URL
    it matched, or None. Like the queue (``queue_urls``), only http(s) pages of configured
    browser sources count: the same host and a path at or below one of the source's URLs (any
    query string, e.g. a filtered search or ``?page=2``), or, for a sign-in site, one of its
    ``saved_paths`` on one of its hosts. The longest matching path wins."""
    got = urlsplit(url)
    if got.scheme not in ("http", "https") or not got.hostname:
        return None
    host = got.hostname.lower()
    best: tuple[int, Source, str] | None = None
    for source in sources:
        if source.fetch != "browser":
            continue
        for page in (source.url, *source.pages):
            want = urlsplit(page)
            if (
                (want.hostname or "").lower() == host
                and _under(got.path, want.path)
                and (best is None or len(want.path) > best[0])
            ):
                best = (len(want.path), source, page)
        rule = SIGNED_IN.get(source.login or "")
        if rule is not None and host in rule.hosts:
            for prefix in rule.saved_paths:
                if _under(got.path, prefix) and (best is None or len(prefix) > best[0]):
                    best = (len(prefix), source, source.url)
    return (best[1], best[2]) if best is not None else None


def registry_urls(path: Path, *, contacts: Path | None = None) -> frozenset[str]:
    """``queue_urls`` of the registry at ``path`` (none when it cannot be read), plus the
    bot-walled profile pages in the contacts cache at ``contacts`` (``contact_pages``)."""
    extra = contact_pages(contacts) if contacts is not None else frozenset()
    try:
        return queue_urls(load_sources(path)) | extra
    except (OSError, ValueError):
        return extra


# The source name of queued profile pages (``atelier.enrich.contacts``).
CONTACTS_SOURCE = "Contacts"


def _queueable(url: object) -> bool:
    """A profile page the headed browser may open: plain https on uchicago.edu (the page
    URL comes from scraped directories, so nothing else is ever opened)."""
    return isinstance(url, str) and trusted(url, frozenset())


def contact_pages(path: Path) -> frozenset[str]:
    """Profile pages the contacts cache (``data/contacts.json``) marks bot-walled: the only
    profile pages the queue may hold (https on uchicago.edu only, ``_queueable``). An
    unreadable cache gives none."""
    try:
        people = json.loads(path.read_text(encoding="utf-8"))["people"]
        urls = {
            e["contacts"]["page_url"]
            for e in people.values()
            if isinstance(e, dict) and e.get("blocked") is True
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return frozenset()
    return frozenset(u for u in urls if _queueable(u))


def queue_contact_pages(path: Path, urls: Iterable[str], today: date) -> None:
    """Add bot-walled profile pages to the unblock queue (people-list priority; only https
    pages on uchicago.edu, ``_queueable``); a page already queued keeps its first_seen.
    Nothing is written when there are none."""
    wanted = [u for u in dict.fromkeys(urls) if _queueable(u)]
    if not wanted:
        return
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = [NeedsHuman(**e) for e in raw["pages"]]
    except (OSError, ValueError, KeyError, TypeError):
        entries = []
    old = {e.url: e for e in entries}
    for url in wanted:
        first = old[url].first_seen if url in old else today.isoformat()
        entry = NeedsHuman(
            url, urlsplit(url).hostname or "", "bot check", first, 2, CONTACTS_SOURCE
        )
        entries = [e for e in entries if e.url != url] + [entry]
    save_queue(path, entries)


def stored_contact_pages(path: Path, today: date) -> dict[str, str]:
    """Fresh pages read by ``atelier unblock`` (by URL), for profile pages still walled."""
    return {
        url: page.html
        for url, page in load_pages(path).items()
        if page.origin == UNBLOCKED and fresh(page, today)
    }


def _queue_entry(e: Any, allowed: Collection[str]) -> NeedsHuman | None:
    """One queue entry, or None unless it is an http(s) page of a configured browser source
    (the file is local, but it decides what a headed browser opens)."""
    url = str(e["url"])
    login = str(e.get("login", ""))
    priority = e.get("priority", 2)
    if (
        urlsplit(url).scheme not in ("http", "https")
        or url not in allowed
        or (login and login not in LOGIN_SITES)
        or isinstance(priority, bool)
        or not isinstance(priority, int)
    ):
        return None
    host = urlsplit(url).hostname or ""
    return NeedsHuman(
        url, host, str(e["reason"]), str(e["first_seen"]), priority, str(e.get("source", "")), login
    )


def load_queue(path: Path, allowed: Collection[str]) -> list[NeedsHuman]:
    """The queue, keeping only pages in ``allowed`` (``queue_urls``); a missing or unreadable
    file is an empty queue (it is rebuilt by runs)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw["pages"] if isinstance(raw, dict) else None
        found = [_queue_entry(e, allowed) for e in entries or []]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [e for e in found if e is not None]


def save_queue(path: Path, entries: Iterable[NeedsHuman]) -> None:
    """Saved most important first (priority, then oldest)."""
    ordered = sorted(entries, key=lambda e: (e.priority, e.first_seen))
    atomic_write_json(path, {"version": 1, "pages": [asdict(e) for e in ordered]})


def queue_page(
    entries: list[NeedsHuman], url: str, reason: str, today: date, source: Source
) -> list[NeedsHuman]:
    """``entries`` with ``url`` queued (an entry already queued keeps its first_seen)."""
    old = next((e for e in entries if e.url == url), None)
    first = old.first_seen if old else today.isoformat()
    host = urlsplit(url).hostname or ""
    entry = NeedsHuman(
        url, host, reason, first, queue_priority(source), source.name, source.login or ""
    )
    return [e for e in entries if e.url != url] + [entry]


def health_line(path: Path, allowed: Collection[str]) -> str | None:
    """The feed-health item for the site and the CLI, or None when nothing waits."""
    n = len(load_queue(path, allowed))
    if not n:
        return None
    return (
        f"{n} page{'s' if n > 1 else ''} need{'' if n > 1 else 's'} a human click — {UNBLOCK_HINT}"
    )


UNBLOCKED = "unblock"
SAVED = "saved"


class StoredPage(NamedTuple):
    """A page kept in ``browser-pages.json``. ``origin``: ``"unblock"`` (read by ``atelier
    unblock``, keyed by the configured URL and used when the live page is walled) or
    ``"saved"`` (saved by the user in their own Chrome and read by ``atelier ingest``, keyed
    by the URL it was saved from; ``source`` names the source it belongs to and ``page`` the
    configured URL of that source it stands for)."""

    fetched: date
    html: str
    origin: str = UNBLOCKED
    source: str = ""
    page: str = ""


def _stored(v: Any) -> StoredPage:
    origin = str(v.get("origin", UNBLOCKED))
    if origin not in (UNBLOCKED, SAVED):
        raise ValueError(f"unknown origin {origin!r}")
    fetched = date.fromisoformat(str(v["fetched"]))
    source, page = str(v.get("source", "")), str(v.get("page", ""))
    return StoredPage(fetched, str(v["html"]), origin, source, page)


def fresh(page: StoredPage, today: date) -> bool:
    """Read in the last ``STORED_DAYS`` days and not dated after ``today``."""
    return 0 <= (today - page.fetched).days <= STORED_DAYS


def prune_saved(stored: Mapping[str, StoredPage], today: date) -> dict[str, StoredPage]:
    """``stored`` without saved copies that are no longer ``fresh`` (old or future-dated)."""
    return {u: p for u, p in stored.items() if p.origin != SAVED or fresh(p, today)}


def load_pages(path: Path) -> dict[str, StoredPage]:
    """Pages read by ``atelier unblock`` or saved by the user (``atelier ingest``): url ->
    ``StoredPage``. Unreadable file: none."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {str(url): _stored(v) for url, v in raw["pages"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def save_pages(path: Path, pages: Mapping[str, StoredPage]) -> None:
    """Written owner-only (mode 600): pages read while signed in can be personal."""
    payload: dict[str, dict[str, str]] = {}
    for url, page in pages.items():
        entry = {"fetched": page.fetched.isoformat(), "html": page.html}
        if page.origin == SAVED:
            entry |= {"origin": SAVED, "source": page.source, "page": page.page}
        payload[url] = entry
    atomic_write_json(path, {"version": 1, "pages": payload})
    os.chmod(path, 0o600)


def saved_copies(
    stored: Mapping[str, StoredPage], source: Source, today: date
) -> dict[str, StoredPage]:
    """The pages of ``source`` the user saved in the last ``STORED_DAYS`` days."""
    return {
        url: page
        for url, page in stored.items()
        if page.origin == SAVED and page.source == source.name and fresh(page, today)
    }


# ---- results handed to the parsers -------------------------------------------------------


@dataclass(frozen=True)
class BrowserResult:
    """What happened to one source: ``pages`` maps each URL read to its rendered HTML;
    ``snapshots`` maps the URLs that are copies (a Wayback Machine snapshot or a page the user
    saved) to the copy's date; ``saved`` holds the URLs that are the user's saved copies, and
    ``aliases`` maps a configured URL to the saved copy that stands for it."""

    source: str
    status: BrowserStatus
    note: str
    pages: Mapping[str, str] = field(default_factory=dict)
    snapshots: Mapping[str, date] = field(default_factory=dict)
    saved: frozenset[str] = frozenset()
    aliases: Mapping[str, str] = field(default_factory=dict)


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

    def pages(self, name: str) -> Mapping[str, str]:
        """Every page read for source ``name`` (URL -> HTML); none when it was not read."""
        found = self._results.get(name)
        return found.pages if found is not None and found.status == "ok" else {}

    def text(self, name: str, url: str) -> str:
        found = self._results.get(name)
        if found is None:
            raise SourceFailure(f"{url} was not read in the browser")
        url = found.aliases.get(url, url)
        if url not in found.pages:
            raise SourceFailure(found.note if found.status != "ok" else f"{url} was not read")
        return found.pages[url]

    def snapshot(self, name: str, url: str) -> date | None:
        """The date of the copy (Wayback Machine snapshot or saved page) a page came from,
        else None (read live)."""
        found = self._results.get(name)
        return found.snapshots.get(found.aliases.get(url, url)) if found is not None else None

    def oldest_snapshot(self, name: str) -> date | None:
        """The oldest copy date among the pages read for source ``name``, else None."""
        found = self._results.get(name)
        return min(found.snapshots.values(), default=None) if found is not None else None

    def from_saved(self, name: str) -> bool:
        """True when every copy among the source's pages is one the user saved (the site then
        says "your saved copy" instead of "archived copy")."""
        found = self._results.get(name)
        return found is not None and bool(found.saved) and set(found.snapshots) <= found.saved


# ---- detection (pure) ----------------------------------------------------------------------


@dataclass(frozen=True)
class Rendering:
    """One look at the open page."""

    url: str  # after redirects
    status: int | None  # HTTP status of the navigation, None when unknown
    title: str
    html: str
    cf_ray: bool = False  # the response carried Cloudflare's cf-ray header


def is_challenge(page: Rendering) -> bool:
    """A bot check, only on strong signals: a Cloudflare challenge title ("Just a moment",
    "Attention Required", "Performing security verification"), the challenge's
    ``cf_chl_opt`` object, or a 403/503 carrying Cloudflare's cf-ray header."""
    blocked = page.cf_ray and page.status in (403, 503)
    return bool(
        blocked or challenge_page(page.title) or CHALLENGE_MARK in page.html[:_CHALLENGE_SCAN]
    )


def looks_like_login(page: Rendering) -> bool:
    """A login wall: a login/SSO path or host, or a password field on the page."""
    got = urlsplit(page.url)
    return bool(
        _LOGIN_PATH.search(got.path.lower())
        or _LOGIN_HOST.search(got.hostname or "")
        or _PASSWORD_FIELD.search(page.html)
    )


def needs_human(page: Rendering, *, login: bool) -> Reason | None:
    """Why a human must look at ``page`` first, or None when it can be read."""
    if is_challenge(page):
        return "bot check"
    if login and looks_like_login(page):
        return "needs login"
    return None


# ---- the Wayback Machine fallback ------------------------------------------------------------


class PageFetcher(Protocol):
    """The polite HTTP ``Fetcher``: robots.txt decisions and page text."""

    def allowed(self, name: str, url: str) -> bool: ...

    def text(self, name: str, url: str) -> str: ...


def wayback_snapshot(fetcher: PageFetcher, url: str, today: date) -> tuple[date, str] | None:
    """The closest Wayback Machine snapshot of ``url`` (its date and original HTML, through the
    ``id_`` form that leaves out the archive's toolbar), or None when there is no usable one
    (none, older than ``WAYBACK_MAX_AGE_DAYS``, dated after ``today``, or any failure)."""
    try:
        api = f"{WAYBACK_API}?url={quote(url, safe='')}"
        closest = json.loads(fetcher.text(WAYBACK, api))["archived_snapshots"]["closest"]
        stamp = str(closest["timestamp"])
        if not closest.get("available") or str(closest.get("status", "200")) != "200":
            return None
        taken = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))
        if taken > today or (today - taken).days > WAYBACK_MAX_AGE_DAYS:
            return None
        html = fetcher.text(WAYBACK, f"https://web.archive.org/web/{stamp}id_/{url}")
    except (SourceFailure, ValueError, KeyError, TypeError):
        return None
    return (taken, html) if html.strip() else None


# ---- reading pages headlessly ----------------------------------------------------------------


class Renderer(Protocol):
    def open(self, url: str) -> Rendering:
        """Navigate to ``url`` and return the page once its document has loaded."""
        ...

    def settle(self) -> Rendering:
        """Wait a moment and look at the page again (without navigating)."""
        ...


class _Skip(Exception):
    def __init__(self, status: BrowserStatus, note: str) -> None:
        super().__init__(note)
        self.status = status
        self.note = note


class _Queued(_Skip):
    def __init__(self, reason: str, note: str) -> None:
        super().__init__("needs_human", note)
        self.reason = reason


@dataclass
class _Pace:
    """Page budget and spacing shared by every page load of the run."""

    max_pages: int
    delay: float
    sleep: Callable[[float], None]
    used: int = 0

    def next_page(self) -> None:
        if self.used >= self.max_pages:
            raise _Skip(
                "skipped", f"browser page budget ({self.max_pages} per run) used up; read next run"
            )
        if self.used:
            self.sleep(self.delay)
        self.used += 1


@dataclass
class _Run:
    config: BrowserConfig
    pace: _Pace
    queue: list[NeedsHuman]
    stored: dict[str, StoredPage]
    today: date
    fetcher: PageFetcher
    clock: Callable[[], float]
    stored_used: list[str] = field(default_factory=list)
    snapshots: dict[str, date] = field(default_factory=dict)
    last_live: Mapping[str, date] = field(default_factory=dict)


def _note_for(reason: str, source: Source) -> str:
    if reason == "needs login":
        return f"needs login — run `atelier browser-login {source.login}` or `atelier unblock`"
    return f"needs a human click (bot check) — {UNBLOCK_HINT}"


def _passive_wait(renderer: Renderer, page: Rendering, run: _Run) -> Rendering:
    """Let a non-interactive challenge finish by itself (no click, no reload by us)."""
    deadline = run.clock() + CHALLENGE_GRACE
    while is_challenge(page) and run.clock() < deadline:
        try:
            page = renderer.settle()
        except Exception:  # noqa: BLE001, S112 - the challenge is reloading the page
            continue
    return page


def _fallback(url: str, source: Source, reason: str, run: _Run) -> str:
    """Tier 1 fallbacks for a walled page (a recent ``unblock`` copy, then the Wayback
    Machine for bot checks), else tier 2. A page read from a snapshot stays queued too: only a
    human (or the live page loading again) clears it."""
    stored = run.stored.get(url)
    if (
        stored is not None
        and stored.origin == UNBLOCKED
        and 0 <= (run.today - stored.fetched).days <= STORED_DAYS
    ):
        run.stored_used.append(f"{url} read via `atelier unblock` on {stored.fetched}")
        return stored.html
    run.queue = queue_page(run.queue, url, reason, run.today, source)
    snapshot = wayback_snapshot(run.fetcher, url, run.today) if reason == "bot check" else None
    live = run.last_live.get(source.name)
    if snapshot is not None and live is not None and snapshot[0] <= live:
        snapshot = None  # older than what the last live read gave: keep those items instead
    if snapshot is not None:
        run.stored_used.append(
            f"{url} from a Wayback Machine snapshot of {snapshot[0]} (possibly stale)"
        )
        run.snapshots[url] = snapshot[0]
        return snapshot[1]
    raise _Queued(reason, _note_for(reason, source))


def _read(renderer: Renderer, url: str, source: Source, run: _Run) -> str:
    run.pace.next_page()
    page = _passive_wait(renderer, renderer.open(url), run)
    reason = needs_human(page, login=source.login is not None)
    if reason is None and page.status in (403, 429):  # refused without Cloudflare's markers
        reason = "bot check"
    if reason is not None:
        return _fallback(url, source, reason, run)
    if page.status is not None and page.status >= 400:
        raise _Skip("failed", f"HTTP {page.status} in the browser for {url}")
    if not page.html.strip():
        raise _Skip("failed", f"empty page in the browser for {url}")
    run.queue = [e for e in run.queue if e.url != url]  # readable again: the clearance works
    return page.html


def _gate(
    source: Source, profile_dir: Path, robots_allows: Callable[[str, str], bool]
) -> tuple[BrowserStatus, str] | None:
    """Why ``source`` must not be opened at all, or None."""
    if source.login is not None and not login_marker(profile_dir, source.login).exists():
        return "needs_human", f"needs login — run `atelier browser-login {source.login}` once"
    if not (source.robots_override and source.name in ROBOTS_OVERRIDE_APPROVED):
        for url in (source.url, *source.pages):
            if not robots_allows(source.name, url):
                return "failed", f"robots.txt disallows {url}; not read in the browser"
    return None


def _source_urls(source: Source) -> tuple[str, ...]:
    return tuple(dict.fromkeys((source.url, *source.pages)))


def unsaved_urls(source: Source, copies: Mapping[str, StoredPage]) -> tuple[str, ...]:
    """The configured URLs of ``source`` that no saved copy stands for."""
    covered = {p.page or source.url for p in copies.values()}
    return tuple(u for u in _source_urls(source) if u not in covered)


def saved_result(
    source: Source,
    copies: Mapping[str, StoredPage],
    live: BrowserResult | None = None,
    extra: str = "",
) -> BrowserResult:
    """The result of a source served from the copies the user saved (``saved_copies``), merged
    with what was read live for its other configured URLs (``live``) or why they were not read
    (``extra``). Saved copies are copies: their date is a snapshot date."""
    days = sorted({p.fetched for p in copies.values()})
    when = str(days[0]) if len(days) == 1 else f"{days[0]} to {days[-1]}"
    many = f" ({len(copies)} pages)" if len(copies) > 1 else ""
    note = f"from your saved cop{'ies' if many else 'y'}{many}, {when}"
    urls = _source_urls(source)
    left = unsaved_urls(source, copies)
    if left:
        note = f"partial (saved copy for {len(urls) - len(left)} of {len(urls)} pages): {note}"
    aliases: dict[str, str] = {}
    for url, page in sorted(copies.items()):
        aliases.setdefault(page.page or source.url, url)
    pages = {u: p.html for u, p in copies.items()}
    snapshots = {u: p.fetched for u, p in copies.items()}
    notes = [note]
    if live is not None:
        if live.status == "ok":
            pages = {**live.pages, **pages}
            snapshots = {**live.snapshots, **snapshots}
        notes.append(live.note)
    notes.append(extra)
    return BrowserResult(
        source.name,
        "ok",
        "; ".join(n for n in notes if n),
        pages,
        snapshots,
        frozenset(copies),
        {k: v for k, v in aliases.items() if k != v},
    )


def saved_pages(sources: Iterable[Source], pages_path: Path, today: date) -> BrowserPages | None:
    """The browser sources served from the user's saved copies, for runs without the browser
    step (their other configured URLs are not read); None when there are none."""
    stored = load_pages(pages_path)
    results = [
        saved_result(s, copies)
        for s in sources
        if s.fetch == "browser" and (copies := saved_copies(stored, s, today))
    ]
    return BrowserPages(results) if results else None


def read_sources(
    sources: Iterable[Source],
    open_renderer: Callable[[], AbstractContextManager[Renderer]],
    *,
    config: BrowserConfig,
    profile_dir: Path,
    fetcher: PageFetcher,
    queue_path: Path,
    pages_path: Path,
    today: date,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    last_live: Mapping[str, date] | None = None,
) -> BrowserPages:
    """Read every ``fetch = "browser"`` source headlessly, one page at a time.

    A source that needs a login nobody recorded, or that robots.txt forbids (without
    ``robots_override``), is reported without opening the browser; the browser starts only if
    something is left to read. A bot check or login wall queues the page for ``atelier unblock``
    (or uses its copy from a recent ``unblock``). A source with several URLs keeps the pages that
    loaded. ``queue_path`` is rewritten at the end (pages read fine leave the queue). A source
    with pages the user saved in the last ``STORED_DAYS`` days (``atelier ingest``) is served
    from those copies; only its configured URLs that no saved copy stands for are read (a
    source saved completely is not opened and leaves the queue). ``last_live`` maps a source
    name to the day its items were last read live: a Wayback snapshot dated on or before that day
    is never used (the earlier live items are kept instead).
    """
    wanted = [s for s in sources if s.fetch == "browser"]
    if not wanted:
        return BrowserPages()
    run = _Run(
        config,
        _Pace(config.max_pages, config.delay, sleep),
        load_queue(queue_path, queue_urls(wanted)),
        load_pages(pages_path),
        today,
        fetcher,
        clock,
        last_live=last_live or {},
    )
    results: list[BrowserResult] = []
    to_read: list[tuple[Source, tuple[str, ...], dict[str, StoredPage]]] = []
    for source in wanted:
        copies = saved_copies(run.stored, source, today)
        left = unsaved_urls(source, copies) if copies else _source_urls(source)
        if not left:  # saved completely: served from the copies, nothing waits for a human
            results.append(saved_result(source, copies))
            run.queue = [e for e in run.queue if e.source != source.name]
            continue
        gate = _gate(source, profile_dir, fetcher.allowed)
        if gate is None:
            to_read.append((source, left, copies))
        elif copies:  # the saved copies stand; the other pages cannot be read
            results.append(saved_result(source, copies, extra=gate[1]))
        else:
            results.append(BrowserResult(source.name, gate[0], gate[1]))
            if gate[0] == "needs_human":  # never signed in: the sign-in joins the unblock queue
                run.queue = queue_page(run.queue, source.url, "needs login", today, source)
    if not to_read:
        save_queue(queue_path, run.queue)
        return BrowserPages(results)
    try:
        with open_renderer() as renderer:
            for source, left, copies in to_read:
                live = _read_source(renderer, source, run, left)
                results.append(saved_result(source, copies, live) if copies else live)
    except Exception as exc:  # noqa: BLE001 - start-up or shutdown failure: report, keep reads
        reason = str(exc) if isinstance(exc, BrowserUnavailable) else _describe(exc)
        done = {r.source for r in results}
        for source, _left, copies in to_read:
            if source.name in done:
                continue
            note = f"browser unavailable: {reason}"
            results.append(
                saved_result(source, copies, extra=note)
                if copies
                else BrowserResult(source.name, "failed", note)
            )
    save_queue(queue_path, run.queue)
    return BrowserPages(results)


def _read_source(
    renderer: Renderer, source: Source, run: _Run, urls: tuple[str, ...]
) -> BrowserResult:
    pages: dict[str, str] = {}
    problems: list[str] = []
    status: BrowserStatus = "failed"
    before = len(run.stored_used)
    for url in urls:
        try:
            pages[url] = _read(renderer, url, source, run)
        except _Skip as skip:
            problems.append(skip.note)
            status = skip.status
            if skip.status != "failed":  # a wall or no budget: the other pages fare the same
                break
        except Exception as exc:  # noqa: BLE001 - a browser error must not stop the other sources
            problems.append(f"browser error for {url}: {_describe(exc)}")
    if pages:
        read = f"read in Chrome ({len(pages)} page{'s' if len(pages) > 1 else ''})"
        snapshots = {u: d for u, d in run.snapshots.items() if u in pages}
        note = "; ".join([read, *run.stored_used[before:], *problems])
        return BrowserResult(source.name, "ok", note, pages, snapshots)
    return BrowserResult(source.name, status, "; ".join(dict.fromkeys(problems)))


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


# Chrome must start within this time (Playwright's own default is 3 minutes), so a hung
# start can never hold the run or the window's hard limit open.
LAUNCH_TIMEOUT_MS = 60_000


def launch_context(playwright: Any, profile_dir: Path, *, headless: bool) -> Any:
    """A persistent context in Google Chrome, else the bundled Chromium, both in Chrome's new
    headless mode when headless. The Chrome sandbox stays on (``chromium_sandbox=True``:
    Playwright then does not pass ``--no-sandbox``). Nothing overrides the browser's own
    User-Agent: headless runs do not pretend to be the headed browser."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.chmod(0o700)
    errors: list[str] = []
    # "chromium" (not the default) so the bundled browser also runs Chrome's new headless
    # mode instead of chrome-headless-shell.
    for channel in ("chrome", "chromium"):
        options: dict[str, Any] = {
            "headless": headless,
            "chromium_sandbox": True,
            "timeout": LAUNCH_TIMEOUT_MS,
        }
        options["channel"] = channel
        try:
            return playwright.chromium.launch_persistent_context(str(profile_dir), **options)
        except Exception as exc:  # noqa: BLE001 - try the next browser, then report both
            errors.append(f"{channel}: {_first_line(exc)}")
    raise BrowserUnavailable(
        "could not start Chrome or Chromium (is another atelier browser open? "
        f"`uv run playwright install chromium` installs Chromium): {'; '.join(errors)}"
    )


class PlaywrightRenderer:
    """``Renderer`` over one Playwright page (one tab)."""

    def __init__(self, page: Any) -> None:
        self._page = page
        self._status: int | None = None
        self._cf_ray = False
        page.on("response", self._on_response)

    def _on_response(self, response: Any) -> None:
        """Track the status of the main document, including the reload after a challenge."""
        if response.request.is_navigation_request() and response.frame == self._page.main_frame:
            self._status = int(response.status)
            self._cf_ray = "cf-ray" in {str(k).lower() for k in response.headers}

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
            cf_ray=self._cf_ray,
        )

    def _idle(self) -> None:
        try:
            self._page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
        except Exception:  # noqa: BLE001, S110 - a page that keeps polling is still readable
            pass

    def _text_length(self) -> int:
        return int(self._page.evaluate("document.body ? document.body.innerText.length : 0"))

    def _grow(self) -> None:
        """Wait while the page's text is still growing (hard-capped by GROW_CAP_MS)."""
        try:
            seen, stable, waited = self._text_length(), 0, 0
            while stable < GROW_STABLE_CHECKS and waited < GROW_CAP_MS:
                self._page.wait_for_timeout(GROW_STEP_MS)
                waited += GROW_STEP_MS
                now = self._text_length()
                stable = stable + 1 if now <= seen else 0
                seen = max(seen, now)
        except Exception:  # noqa: BLE001, S110 - mid-navigation: read what is there
            pass

    def open(self, url: str) -> Rendering:
        response = self._page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        self._status = int(response.status) if response is not None else None
        headers = response.headers if response is not None else {}
        self._cf_ray = "cf-ray" in {str(k).lower() for k in headers}
        self._idle()  # let the page's own scripts fetch their data
        self._grow()  # and give a late-loading list time to appear
        return self._look()

    def settle(self) -> Rendering:
        self._page.wait_for_timeout(SETTLE_MS)
        self._idle()
        return self._look()

    def look(self) -> Rendering:
        """The page as it is now (no navigation, no waiting)."""
        return self._look()

    def close(self) -> None:
        self._page.close()


class Window:
    """One Chrome window (a persistent context); ``tab()`` gives its tabs in turn."""

    def __init__(self, context: Any) -> None:
        self._context = context
        self._used = 0

    def tab(self) -> PlaywrightRenderer:
        pages = list(self._context.pages)
        page = pages[0] if self._used == 0 and pages else self._context.new_page()
        self._used += 1
        return PlaywrightRenderer(page)


@contextmanager
def chrome_window(
    profile_dir: Path,
    *,
    headless: bool,
    start: Callable[[], AbstractContextManager[Any]] = _sync_playwright,
) -> Iterator[Window]:
    """Chrome on the persistent profile, closed afterwards (also on errors and Ctrl-C)."""
    with start() as playwright:
        context = launch_context(playwright, profile_dir, headless=headless)
        try:
            yield Window(context)
        finally:
            context.close()


@contextmanager
def headless_tab(
    profile_dir: Path, *, start: Callable[[], AbstractContextManager[Any]] = _sync_playwright
) -> Iterator[Renderer]:
    """The unattended runs' browser: plain headless Chrome on the persistent profile."""
    with chrome_window(profile_dir, headless=True, start=start) as window:
        yield window.tab()


class BrowserStep(Protocol):
    def __call__(
        self,
        sources: list[Source],
        fetcher: PageFetcher,
        *,
        last_live: Mapping[str, date] | None = None,
    ) -> BrowserPages: ...


def browser_step(
    config: BrowserConfig,
    root: Path,
    *,
    today: Callable[[], date] = date.today,
) -> BrowserStep:
    """The pipeline's browser step: ``step(sources, robots_allows)`` reads the browser sources
    in one headless Chrome session on ``root``'s profile, queue and stored pages; ``fetcher`` is
    the polite HTTP fetcher (robots.txt decisions and the Wayback Machine fallback)."""
    profile_dir = root / PROFILE_DIR

    def step(
        sources: list[Source],
        fetcher: PageFetcher,
        *,
        last_live: Mapping[str, date] | None = None,
    ) -> BrowserPages:
        return read_sources(
            sources,
            lambda: headless_tab(profile_dir),
            config=config,
            profile_dir=profile_dir,
            fetcher=fetcher,
            queue_path=root / QUEUE_FILE,
            pages_path=root / PAGES_FILE,
            today=today(),
            last_live=last_live,
        )

    return step


# ---- human assist: atelier unblock / atelier browser-login -----------------------------------


def item_kind(entry: NeedsHuman) -> Kind:
    """``"login"`` for sign-in pages, ``"challenge"`` for bot checks."""
    return "login" if entry.reason == "needs login" else "challenge"


def unblock_order(queue: Iterable[NeedsHuman], limit: int = MAX_TABS) -> list[NeedsHuman]:
    """The items one ``unblock`` session opens: most important first (deadline programs, then
    events, then people lists; oldest first within a priority), at most ``limit``."""
    return sorted(queue, key=lambda e: (e.priority, e.first_seen, e.url))[:limit]


def _signed_in(page: Rendering, site: str) -> bool:
    """A signed-in page of ``site``: a known host and path, no login form, no sign-in button."""
    rule = SIGNED_IN.get(site)
    got = urlsplit(page.url)
    return (
        rule is not None
        and (got.hostname or "") in rule.hosts
        and got.path.startswith(rule.paths)
        and not looks_like_login(page)
        and not _SIGN_IN_BUTTON.search(page.html)
    )


def tab_passed(page: Rendering, entry: NeedsHuman) -> bool:
    """A tab is done only when it shows a real page: an http(s) URL (no ``chrome-error://`` or
    ``about:blank``) whose main document answered below 400, no challenge, some text; a bot
    check must be on the queued host, and a sign-in must show a signed-in page of its site."""
    got = urlsplit(page.url)
    if (
        got.scheme not in ("http", "https")
        or page.status is None
        or page.status >= 400
        or not page.html.strip()
        or is_challenge(page)
    ):
        return False
    if item_kind(entry) == "login":
        return _signed_in(page, entry.login)
    return (got.hostname or "") == entry.host


def queue_listing(path: Path, allowed: Collection[str]) -> list[dict[str, object]]:
    """``atelier unblock --list --json``: the queue in session order; opens nothing."""
    queue = load_queue(path, allowed)
    return [
        {"url": e.url, "host": e.host, "kind": item_kind(e), "priority": e.priority}
        for e in unblock_order(queue, limit=len(queue))
    ]


def enter_waiter(ask: Callable[[str], str], prompt: str) -> Callable[[], bool]:
    """``pressed()`` turns true once the user pressed Enter (read on a background thread)."""
    event = threading.Event()

    def wait() -> None:
        try:
            ask(prompt)
        except EOFError:  # no terminal: only the tabs and the timeout can end the session
            return
        event.set()

    threading.Thread(target=wait, daemon=True).start()
    return event.is_set


@dataclass(frozen=True)
class SessionResult:
    """``done``: URL -> rendered HTML of every tab that passed; ``finished_by``: "done",
    "enter", "timeout" or "interrupted" (Ctrl-C)."""

    done: Mapping[str, str]
    open_left: tuple[str, ...]
    finished_by: str


def human_session(
    window: Any,
    items: list[NeedsHuman],
    *,
    pressed: Callable[[], bool],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    timeout: float = HUMAN_WAIT_SECONDS,
    done: dict[str, str] | None = None,
) -> SessionResult:
    """One tab per item in ``window``. The deadline starts before the first tab opens (slow
    tabs count; no tab opens after it). Each round looks at every open tab: a tab that passed
    (``tab_passed``) is read right away into ``done`` and closed. The session ends when every
    tab is done, the user pressed Enter, or ``timeout`` seconds passed; the caller closes the
    window (``HardLimit`` covers a call that hangs)."""
    done = {} if done is None else done
    deadline = clock() + timeout
    tabs: dict[str, Any] = {}
    entries = {e.url: e for e in items}
    for entry in items:
        if tabs and clock() >= deadline:
            break
        tab = window.tab()
        try:
            tab.open(entry.url)
        except Exception:  # noqa: BLE001, S110 - a slow page: it is looked at again below
            pass
        tabs[entry.url] = tab
    unopened = tuple(e.url for e in items if e.url not in tabs)
    while True:
        for url, tab in list(tabs.items()):
            try:
                page = tab.look()
            except Exception:  # noqa: BLE001, S112 - navigating: look again next round
                continue
            if tab_passed(page, entries[url]):
                done[url] = page.html
                del tabs[url]
                _close(tab)
        if not tabs and not unopened:
            return SessionResult(done, (), "done")
        if pressed():
            return SessionResult(done, (*tabs, *unopened), "enter")
        if not tabs or clock() >= deadline:
            return SessionResult(done, (*tabs, *unopened), "timeout")
        sleep(SETTLE_MS / 1000)


def _close(tab: Any) -> None:
    try:
        tab.close()
    except Exception:  # noqa: BLE001, S110 - the window closes it anyway
        pass


class HardLimit:
    """A timer that interrupts the main thread (like Ctrl-C) after ``seconds`` if the block is
    still running, so a hung page cannot keep the visible window open: the interrupt unwinds
    through ``chrome_window``, which closes the window. ``fired`` tells a timeout from a real
    Ctrl-C. Cancelled when the block ends."""

    def __init__(
        self, seconds: float, interrupt: Callable[[], None] = _thread.interrupt_main
    ) -> None:
        self.seconds = seconds
        self.fired = False
        self._interrupt = interrupt
        self._active = False
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True

    def _fire(self) -> None:
        with self._lock:
            if not self._active:
                return
            self.fired = True
            self._interrupt()

    def __enter__(self) -> Self:
        # interrupt_main is a no-op while SIGINT is ignored (background jobs, nohup), which
        # would leave a stuck window open; on the main thread, restore Python's handler for
        # the life of the block.
        self._saved_handler: Any = None
        if threading.current_thread() is threading.main_thread():
            handler = signal.getsignal(signal.SIGINT)
            if handler in (signal.SIG_IGN, signal.SIG_DFL, None):
                self._saved_handler = handler
                signal.signal(signal.SIGINT, signal.default_int_handler)
        self._active = True
        self._timer.start()
        return self

    def __exit__(self, *exc: object) -> None:
        with self._lock:
            self._active = False
        self._timer.cancel()
        if self._saved_handler is not None:
            signal.signal(signal.SIGINT, self._saved_handler)


def _headed_session(
    profile_dir: Path,
    items: list[NeedsHuman],
    *,
    pressed: Callable[[], bool],
    start: Callable[[], AbstractContextManager[Any]],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    timeout: float,
    limit: Callable[[float], HardLimit] = HardLimit,
) -> SessionResult:
    """One visible window for ``items``; always closed, also at the hard limit and on Ctrl-C
    (then ``finished_by`` is "timeout" or "interrupted" and ``done`` keeps what passed). The
    hard-limit timer starts once the window is open (a slow Chrome start does not eat the
    user's time) and runs inside the window context, so it is cancelled before the window
    closes and can never interrupt the close itself."""
    done: dict[str, str] = {}
    hard = limit(timeout)
    try:
        with chrome_window(profile_dir, headless=False, start=start) as window, hard:
            return human_session(
                window, items, pressed=pressed, clock=clock, sleep=sleep, timeout=timeout, done=done
            )
    except KeyboardInterrupt:
        left = tuple(e.url for e in items if e.url not in done)
        return SessionResult(done, left, "timeout" if hard.fired else "interrupted")


def unblock(
    root: Path,
    sources: Iterable[Source],
    *,
    today: date,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
    start: Callable[[], AbstractContextManager[Any]] = _sync_playwright,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    pressed: Callable[[], bool] | None = None,
    timeout: float = HUMAN_WAIT_SECONDS,
) -> dict[str, int]:
    """``atelier unblock``: open ONE headed Chrome window with a tab per queued item (bot checks
    and sign-ins of the configured browser ``sources``, at most ``MAX_TABS``, most important
    first), read each page the moment its tab passes and close that tab, and close the window
    when every tab is done, on Enter or at the hard ``timeout``. Returns the summary {done,
    still_blocked, timed_out}; whatever did not pass stays queued. Sign-ins record the site's
    login marker; cookies stay in the profile. Passwords are typed by the user into the page
    and never touched here. Ctrl-C closes the window, keeps what passed, and re-raises."""
    profile_dir, queue_path, pages_path = root / PROFILE_DIR, root / QUEUE_FILE, root / PAGES_FILE
    queue = load_queue(queue_path, queue_urls(sources) | contact_pages(root / CONTACTS_PATH))
    items = unblock_order(queue)
    summary = {"done": 0, "still_blocked": len(queue), "timed_out": 0}
    if not items:
        say("Nothing needs a human click.")
        return summary
    say(
        f"Chrome opens {len(items)} tab{'s' if len(items) > 1 else ''}: click each checkbox or "
        "sign in. Tabs close by themselves when done; press Enter to finish early."
    )
    try:
        result = _headed_session(
            profile_dir,
            items,
            pressed=pressed or enter_waiter(ask, ""),
            start=start,
            sleep=sleep,
            clock=clock,
            timeout=timeout,
        )
    except BrowserUnavailable as exc:
        say(f"atelier: {exc}")
        return summary
    stored = prune_saved(load_pages(pages_path), today)
    for url, html in result.done.items():
        stored[url] = StoredPage(today, html)
        entry = next(e for e in items if e.url == url)
        if entry.login:
            login_marker(profile_dir, entry.login).write_text("logged in via atelier unblock\n")
    save_pages(pages_path, stored)
    left = [e for e in queue if e.url not in result.done]
    save_queue(queue_path, left)
    if result.finished_by == "interrupted":
        raise KeyboardInterrupt
    timed_out = len(result.open_left) if result.finished_by == "timeout" else 0
    return {
        "done": len(result.done),
        "still_blocked": len(left) - timed_out,
        "timed_out": timed_out,
    }


def browser_login(
    site: str,
    profile_dir: Path,
    *,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
    start: Callable[[], AbstractContextManager[Any]] = _sync_playwright,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    pressed: Callable[[], bool] | None = None,
    timeout: float = HUMAN_WAIT_SECONDS,
) -> int:
    """``atelier browser-login SITE``: the same session for one sign-in tab (the site's login
    page). The login is recorded only once the tab shows a signed-in page."""
    url = LOGIN_SITES.get(site)
    if url is None:
        say(f"atelier: unknown site {site!r}; known: {', '.join(sorted(LOGIN_SITES))}")
        return 2
    item = NeedsHuman(url, urlsplit(url).hostname or "", "needs login", "", 0, site, site)
    say(f"Sign in to {site} in the Chrome window; it closes by itself afterwards.")
    try:
        result = _headed_session(
            profile_dir,
            [item],
            pressed=pressed or enter_waiter(ask, "(or press Enter to give up) "),
            start=start,
            sleep=sleep,
            clock=clock,
            timeout=timeout,
        )
    except BrowserUnavailable as exc:
        say(f"atelier: {exc}")
        return 1
    if result.finished_by == "interrupted":
        raise KeyboardInterrupt
    if not result.done:
        say("Still on the login page; nothing recorded. Try again.")
        return 1
    login_marker(profile_dir, site).write_text("logged in via atelier browser-login\n")
    say(f"Login to {site} recorded in {profile_dir} (cookies stay in that folder, never in git).")
    return 0
