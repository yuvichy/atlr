"""Polite fetching shared by every collector, and the one page-text extraction.

Requests are polite: robots.txt is fetched once per host and honored, requests are spaced by a
configurable delay, and the User-Agent is generic (no email or personal details).

robots.txt is enforced by an in-house matcher (no ``robotparser``): ``*`` and ``$`` wildcards,
longest-match precedence with Allow winning ties, groups for ``research-atelier`` overriding the
``*`` group. Redirects are followed manually (max 5) with a robots check on every hop, including
other hosts. Bodies over MAX_BYTES (decoded) are refused. A missing robots.txt (4xx except 429) allows
everything; an unreachable one, a 429 or a 5xx disallows everything (RFC 9309), but only after one
retry following a short backoff (``Retry-After`` honoured up to ROBOTS_RETRY_AFTER_CAP), and a
transient denial is re-checked after ROBOTS_RECHECK seconds so a long run recovers.

``Crawl-delay`` is honoured per host as max(our delay, the host's value) capped at
``max_crawl_delay`` (default 10 s). The cap is a trade-off: a host asking for 30 s between requests
(voices.uchicago.edu) would cost 30 s x hundreds of pages and stall a run, so we space by at most
10 s: slower than our 1 s default and gentler on that host, but not the full requested delay.
Limitations: no percent-encoding normalization, and only the longest-match rule decides (no
per-line ordering).

``page_text`` is the single HTML-to-text extraction: the AI extraction step and ``verify`` must
both use it, or evidence quotes that span inline tags will not match.
"""

import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser

from atelier.models import SourceFailure
from atelier.netguard import pinned_transport, public_url
from atelier.tls import ssl_context

USER_AGENT = "research-atelier/0.1"
DEFAULT_DELAY = 1.0
MAX_REDIRECTS = 5
MAX_CRAWL_DELAY = 10.0  # cap on a host's robots.txt Crawl-delay (see the module docstring)
ROBOTS_BACKOFF = 2.0  # wait before the one retry of a transient robots.txt failure
ROBOTS_RETRY_AFTER_CAP = 30.0  # longest Retry-After we will wait out
ROBOTS_RECHECK = 600.0  # a transient denial is re-checked after this many seconds
MAX_BYTES = 5 * 1024 * 1024  # decoded body cap per response; larger pages are refused
_NON_TEXT_TAGS = ["script", "style", "noscript", "template"]
# Elements that break a line when rendered: they get spaces around them so words in adjacent
# blocks do not run together, while inline tags (<b>, <em>, <a>) add no space at all.
BLOCK_TAGS = (
    "address,article,aside,blockquote,br,dd,div,dl,dt,figcaption,figure,footer,form,"
    "h1,h2,h3,h4,h5,h6,header,hr,li,main,nav,ol,p,pre,section,table,td,th,tr,ul"
)

log = logging.getLogger(__name__)


_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|em|rem|pt|%)?\s*(?:;|$)|"
    r"(?:left|top|text-indent)\s*:\s*-\d{3,}|clip\s*:\s*rect\(\s*0",
    re.IGNORECASE,
)
_HIDDEN_CLASS = re.compile(r"(?:^|\s)(?:sr-only|visually-hidden|screen-reader-text)(?:\s|$)")


def drop_hidden(tree: LexborHTMLParser) -> None:
    """Remove elements a browser would not show (``hidden``, ``aria-hidden="true"``,
    ``display:none``, ``visibility:hidden``): text planted there is not on the page."""
    for node in tree.css("[hidden],[aria-hidden],[style],[class]"):
        attrs = node.attributes
        if (
            "hidden" in attrs
            or (attrs.get("aria-hidden") or "").strip().lower() == "true"
            or _HIDDEN_STYLE.search(attrs.get("style") or "")
            or _HIDDEN_CLASS.search(attrs.get("class") or "")
        ):
            node.decompose()


def page_text(html: str) -> str:
    """Visible body text: scripts and styles removed, blocks separated by a space, inline
    markup joined as rendered, and all whitespace runs collapsed."""
    tree = LexborHTMLParser(html)
    tree.strip_tags(_NON_TEXT_TAGS, recursive=True)
    drop_hidden(tree)
    for node in tree.css(BLOCK_TAGS):
        node.insert_before(" ")
        node.insert_after(" ")
    body = tree.body  # lexbor always creates one; typed optional
    return " ".join((body.text() if body is not None else "").split())


def make_client() -> httpx.Client:
    """HTTP client with a generic User-Agent and no personal details."""
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=30.0,
        follow_redirects=True,
        verify=ssl_context(),
        transport=pinned_transport(verify=ssl_context()),
    )


class HttpFailure(SourceFailure):
    """The server answered with an error status (``status``); lets a caller tell a dead page
    (404, 410) from a blocked or flaky one."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class FetchedPage:
    """A page read by ``Fetcher.page``: the URL it finally came from (after redirects) and its
    text (the HTML)."""

    url: str
    text: str


class RobotsDisallowed(SourceFailure):
    """The URL (or a redirect hop) is disallowed by robots.txt; it was not fetched."""


class _Robots:
    """robots.txt rules for our User-Agent: ``*`` and ``$`` wildcards, longest match wins,
    Allow beats Disallow on a tie. Groups naming our product token override the ``*`` group."""

    def __init__(
        self, rules: list[tuple[bool, str, re.Pattern[str]]], crawl_delay: float = 0.0
    ) -> None:
        self._rules = rules
        self.crawl_delay = crawl_delay  # seconds between requests the host asks for, or 0

    @classmethod
    def deny_all(cls) -> "_Robots":
        return cls.parse("User-agent: *\nDisallow: /")

    @classmethod
    def parse(cls, text: str) -> "_Robots":
        groups: list[tuple[list[str], list[tuple[bool, str]], list[float]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        delays: list[float] = []
        in_rules = False
        for raw in text.splitlines():
            field, sep, value = raw.split("#", 1)[0].partition(":")
            field, value = field.strip().lower(), value.strip()
            if not sep:
                continue
            if field == "user-agent":
                if in_rules:
                    groups.append((agents, rules, delays))
                    agents, rules, delays, in_rules = [], [], [], False
                agents.append(value.lower())
            elif field in ("allow", "disallow") and agents:
                in_rules = True
                if value:  # an empty Disallow allows everything
                    rules.append((field == "allow", value))
            elif field == "crawl-delay" and agents:  # not a rule: user-agent lines may follow
                try:
                    seconds = float(value)
                except ValueError:
                    continue
                if 0 < seconds < float("inf"):
                    delays.append(seconds)
        groups.append((agents, rules, delays))
        token = USER_AGENT.split("/")[0].lower()
        ours = [g for g in groups if token in g[0]] or [g for g in groups if "*" in g[0]]
        crawl = max((d for g in ours for d in g[2]), default=0.0)
        return cls([(allow, pat, _compile(pat)) for g in ours for allow, pat in g[1]], crawl)

    def allows(self, target: str) -> bool:
        """``target`` is the URL path plus query string."""
        best: tuple[int, bool] | None = None
        for allow, pattern, regex in self._rules:
            if regex.match(target) and (best is None or (len(pattern), allow) > best):
                best = (len(pattern), allow)
        return best is None or best[1]


def _compile(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(regex + (r"\Z" if anchored else ""))


def _static_guard(url: str) -> bool:
    """The static address guard for callers that pass no ``allow``. A malformed URL passes, so
    ``_get`` reports it as an invalid URL (it is never sent)."""
    try:
        urlsplit(url)
    except ValueError:
        return True
    return public_url(url)


class Fetcher:
    """Polite fetching: per-host robots.txt cache, spacing between requests, generic UA.

    Redirects are followed manually (at most MAX_REDIRECTS) and robots.txt is checked on every
    hop, including hops to other hosts.
    """

    def __init__(
        self,
        client: httpx.Client,
        delay: float = DEFAULT_DELAY,
        *,
        sleep: Callable[[float], None] | None = None,
        deadline: Callable[[], float | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        max_crawl_delay: float = MAX_CRAWL_DELAY,
    ) -> None:
        self._max_crawl_delay = max_crawl_delay
        self._deadline = deadline  # the clock time after which a body is not read any further
        self._clock = clock
        self._client = client
        self._delay = delay
        self._sleep = time.sleep if sleep is None else sleep
        self._requested = False
        self._robots: dict[str, tuple[_Robots, bool]] = {}
        self._recheck: dict[str, float] = {}  # origin -> clock time a transient denial may retry
        self._crawl_delay: dict[str, float] = {}  # origin -> capped Crawl-delay above our delay
        self._why: dict[str, str] = {}  # origin -> why robots.txt was unavailable
        self._last: dict[str, float] = {}  # origin -> clock time of its latest request

    def _space(self, url: str) -> None:
        """Wait before a request: the host's Crawl-delay (per host, so other hosts are not
        slowed) when it exceeds our delay, else our own delay between any two requests."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        crawl = self._crawl_delay.get(origin, 0.0)
        if crawl > self._delay and origin in self._last:
            wait = crawl - (self._clock() - self._last[origin])
            if wait > 0:
                self._sleep(wait)
        elif self._requested and self._delay > 0:
            self._sleep(self._delay)
        self._requested = True

    def _get(self, url: str, extra: Mapping[str, str] | None = None) -> httpx.Response:
        self._space(url)
        parts = urlsplit(url)
        self._last[f"{parts.scheme}://{parts.netloc}"] = self._clock()
        headers = {**(extra or {}), "User-Agent": USER_AGENT}
        with self._client.stream("GET", url, headers=headers, follow_redirects=False) as resp:
            declared = resp.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_BYTES:
                raise SourceFailure(f"response larger than {MAX_BYTES} bytes for {url}")
            body = bytearray()
            for chunk in resp.iter_bytes():  # decoded, so a compression bomb is capped too
                limit = self._deadline() if self._deadline is not None else None
                if limit is not None and self._clock() > limit:
                    raise SourceFailure(f"time budget used while reading {url}")
                body += chunk
                if len(body) > MAX_BYTES:
                    raise SourceFailure(f"response larger than {MAX_BYTES} bytes for {url}")
        # The body is already decoded: drop the encoding headers so it is not decoded twice.
        kept = [
            (k, v)
            for k, v in resp.headers.multi_items()
            if k.lower() not in ("content-encoding", "content-length")
        ]
        return httpx.Response(
            resp.status_code, headers=kept, content=bytes(body), request=resp.request
        )

    def _fetch(
        self,
        name: str,
        url: str,
        *,
        check_robots: bool,
        allow: Callable[[str], bool] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        # Every hop is checked. Callers that pass no ``allow`` still get the static address
        # guard (no loopback, link-local or private targets), so a redirect cannot reach them.
        check = allow if allow is not None else _static_guard
        for _ in range(MAX_REDIRECTS + 1):
            if not check(url):
                raise SourceFailure(f"untrusted page {url} (not fetched)")
            if check_robots and not self._allowed(name, url, check):
                raise RobotsDisallowed(f"robots.txt disallows {url}")
            resp = self._get(url, headers)
            if not resp.is_redirect:
                return resp
            location = resp.headers.get("location")
            if not location:
                raise SourceFailure(f"redirect without a location from {url}")
            url = urljoin(url, location)
        raise SourceFailure(f"too many redirects for {url}")

    def _robots_once(
        self, origin: str, allow: Callable[[str], bool] | None
    ) -> tuple[httpx.Response | None, str, bool]:
        """One robots.txt request: the response (None on failure), why it failed or what it
        said, and whether a failure looks transient (timeout, connection error, 429, 5xx)."""
        try:
            resp = self._fetch(origin, f"{origin}/robots.txt", check_robots=False, allow=allow)
        except httpx.TransportError as exc:
            return None, type(exc).__name__, True
        except (httpx.HTTPError, SourceFailure) as exc:
            return None, type(exc).__name__, False
        return resp, f"HTTP {resp.status_code}", resp.status_code == 429 or resp.status_code >= 500

    def _rules(self, url: str, allow: Callable[[str], bool] | None = None) -> tuple[_Robots, bool]:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        due = self._recheck.get(origin)
        if origin in self._robots and (due is None or self._clock() < due):
            return self._robots[origin]
        resp, why, transient = self._robots_once(origin, allow)
        if transient:
            wait = ROBOTS_BACKOFF
            retry_after = resp.headers.get("retry-after", "") if resp is not None else ""
            if retry_after.strip().isdigit():
                wait = min(float(retry_after), ROBOTS_RETRY_AFTER_CAP)
            limit = self._deadline() if self._deadline is not None else None
            if limit is not None:  # never sleep past the per-lab time budget
                wait = min(wait, limit - self._clock())
            if wait > 0:
                self._sleep(wait)
                resp, why, transient = self._robots_once(origin, allow)
        if resp is not None and resp.status_code == 200:
            entry = (_Robots.parse(resp.text), True)
            self._recheck.pop(origin, None)
        elif resp is not None and 400 <= resp.status_code < 500 and resp.status_code != 429:
            entry = (_Robots.parse(""), True)  # no robots.txt: everything is allowed
            self._recheck.pop(origin, None)
        else:  # unreachable or 5xx: be conservative and treat the host as disallowed
            self._why[origin] = why
            entry = (_Robots.deny_all(), False)
            if transient:
                self._recheck[origin] = self._clock() + ROBOTS_RECHECK
            else:
                self._recheck.pop(origin, None)
        crawl = min(entry[0].crawl_delay, self._max_crawl_delay)
        if crawl > 0:
            self._crawl_delay[origin] = crawl
        else:
            self._crawl_delay.pop(origin, None)
        self._robots[origin] = entry
        return entry

    def _allowed(self, name: str, url: str, allow: Callable[[str], bool] | None = None) -> bool:
        rules, available = self._rules(url, allow)
        parts = urlsplit(url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if rules.allows(target):
            return True
        if available:
            log.warning("%s: robots.txt disallows %s; skipped", name, url)
        else:
            why = self._why.get(f"{parts.scheme}://{parts.netloc}", "unknown")
            log.warning(
                "%s: robots.txt unavailable (%s; treated as disallowed) for %s; skipped",
                name,
                why,
                url,
            )
        return False

    def allowed(self, name: str, url: str) -> bool:
        """Whether robots.txt lets us read ``url`` (logged when it does not); used by the
        browser step, which must honour robots.txt too unless a source overrides it."""
        return self._allowed(name, url)

    def page(
        self,
        name: str,
        url: str,
        *,
        allow: Callable[[str], bool] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchedPage:
        """Like ``text`` but also gives the final URL after redirects, and a failing HTTP
        status raises ``HttpFailure`` (a ``SourceFailure``) carrying the status."""
        try:
            resp = self._fetch(name, url, check_robots=True, allow=allow, headers=headers)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise HttpFailure(f"HTTP {status} for {url}", status) from exc
        except httpx.HTTPError as exc:
            raise SourceFailure(f"request failed for {url}: {exc}") from exc
        except (httpx.InvalidURL, ValueError) as exc:  # a malformed link on a page
            raise SourceFailure(f"invalid URL {url!r}: {exc}") from exc
        return FetchedPage(str(resp.request.url), resp.text)

    def text(
        self,
        name: str,
        url: str,
        *,
        allow: Callable[[str], bool] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> str:
        """Page text after robots checks on every hop; raises SourceFailure (or its subclass
        RobotsDisallowed) instead of returning anything for blocked or failed requests and
        for malformed URLs (``httpx.InvalidURL`` is not an ``httpx.HTTPError``). ``allow``, when
        given, must accept the URL and every redirect hop, else nothing more is requested.
        ``headers`` are sent with every hop in addition to the generic User-Agent (which they
        cannot override), e.g. the ``Accept`` of a JSON endpoint."""
        return self.page(name, url, allow=allow, headers=headers).text
