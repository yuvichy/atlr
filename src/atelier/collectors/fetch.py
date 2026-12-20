"""Polite fetching shared by every collector, and the one page-text extraction.

Requests are polite: robots.txt is fetched once per host and honored, requests are spaced by a
configurable delay, and the User-Agent is generic (no email or personal details).

robots.txt is enforced by an in-house matcher (no ``robotparser``): ``*`` and ``$`` wildcards,
longest-match precedence with Allow winning ties, groups for ``research-atelier`` overriding the
``*`` group. Redirects are followed manually (max 5) with a robots check on every hop, including
other hosts. Bodies over MAX_BYTES (decoded) are refused. A missing robots.txt (4xx except 429) allows everything; an unreachable one, a 429 or a
5xx disallows everything. Limitations: no percent-encoding normalization, no Crawl-delay support (we use our
own delay), and only the longest-match rule decides (no per-line ordering).

``page_text`` is the single HTML-to-text extraction: the AI extraction step and ``verify`` must
both use it, or evidence quotes that span inline tags will not match.
"""

import logging
import re
import time
from collections.abc import Callable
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

    def __init__(self, rules: list[tuple[bool, str, re.Pattern[str]]]) -> None:
        self._rules = rules

    @classmethod
    def deny_all(cls) -> "_Robots":
        return cls.parse("User-agent: *\nDisallow: /")

    @classmethod
    def parse(cls, text: str) -> "_Robots":
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        in_rules = False
        for raw in text.splitlines():
            field, sep, value = raw.split("#", 1)[0].partition(":")
            field, value = field.strip().lower(), value.strip()
            if not sep:
                continue
            if field == "user-agent":
                if in_rules:
                    groups.append((agents, rules))
                    agents, rules, in_rules = [], [], False
                agents.append(value.lower())
            elif field in ("allow", "disallow") and agents:
                in_rules = True
                if value:  # an empty Disallow allows everything
                    rules.append((field == "allow", value))
        groups.append((agents, rules))
        token = USER_AGENT.split("/")[0].lower()
        ours = [g for g in groups if token in g[0]] or [g for g in groups if "*" in g[0]]
        return cls([(allow, pat, _compile(pat)) for g in ours for allow, pat in g[1]])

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
    ) -> None:
        self._deadline = deadline  # the clock time after which a body is not read any further
        self._clock = clock
        self._client = client
        self._delay = delay
        self._sleep = time.sleep if sleep is None else sleep
        self._requested = False
        self._robots: dict[str, tuple[_Robots, bool]] = {}

    def _get(self, url: str) -> httpx.Response:
        if self._requested and self._delay > 0:
            self._sleep(self._delay)
        self._requested = True
        headers = {"User-Agent": USER_AGENT}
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
    ) -> httpx.Response:
        # Every hop is checked. Callers that pass no ``allow`` still get the static address
        # guard (no loopback, link-local or private targets), so a redirect cannot reach them.
        check = allow if allow is not None else _static_guard
        for _ in range(MAX_REDIRECTS + 1):
            if not check(url):
                raise SourceFailure(f"untrusted page {url} (not fetched)")
            if check_robots and not self._allowed(name, url, check):
                raise RobotsDisallowed(f"robots.txt disallows {url}")
            resp = self._get(url)
            if not resp.is_redirect:
                return resp
            location = resp.headers.get("location")
            if not location:
                raise SourceFailure(f"redirect without a location from {url}")
            url = urljoin(url, location)
        raise SourceFailure(f"too many redirects for {url}")

    def _rules(self, url: str, allow: Callable[[str], bool] | None = None) -> tuple[_Robots, bool]:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            try:
                resp: httpx.Response | None = self._fetch(
                    origin, f"{origin}/robots.txt", check_robots=False, allow=allow
                )
            except (httpx.HTTPError, SourceFailure):
                resp = None
            if resp is not None and resp.status_code == 200:
                entry = (_Robots.parse(resp.text), True)
            elif resp is not None and 400 <= resp.status_code < 500 and resp.status_code != 429:
                entry = (_Robots.parse(""), True)  # no robots.txt: everything is allowed
            else:  # unreachable or 5xx: be conservative and treat the host as disallowed
                entry = (_Robots.deny_all(), False)
            self._robots[origin] = entry
        return self._robots[origin]

    def _allowed(self, name: str, url: str, allow: Callable[[str], bool] | None = None) -> bool:
        rules, available = self._rules(url, allow)
        parts = urlsplit(url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if rules.allows(target):
            return True
        reason = "disallows" if available else "unavailable (treated as disallowed) for"
        log.warning("%s: robots.txt %s %s; skipped", name, reason, url)
        return False

    def allowed(self, name: str, url: str) -> bool:
        """Whether robots.txt lets us read ``url`` (logged when it does not); used by the
        browser step, which must honour robots.txt too unless a source overrides it."""
        return self._allowed(name, url)

    def page(
        self, name: str, url: str, *, allow: Callable[[str], bool] | None = None
    ) -> FetchedPage:
        """Like ``text`` but also gives the final URL after redirects, and a failing HTTP
        status raises ``HttpFailure`` (a ``SourceFailure``) carrying the status."""
        try:
            resp = self._fetch(name, url, check_robots=True, allow=allow)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise HttpFailure(f"HTTP {status} for {url}", status) from exc
        except httpx.HTTPError as exc:
            raise SourceFailure(f"request failed for {url}: {exc}") from exc
        except (httpx.InvalidURL, ValueError) as exc:  # a malformed link on a page
            raise SourceFailure(f"invalid URL {url!r}: {exc}") from exc
        return FetchedPage(str(resp.request.url), resp.text)

    def text(self, name: str, url: str, *, allow: Callable[[str], bool] | None = None) -> str:
        """Page text after robots checks on every hop; raises SourceFailure (or its subclass
        RobotsDisallowed) instead of returning anything for blocked or failed requests and
        for malformed URLs (``httpx.InvalidURL`` is not an ``httpx.HTTPError``). ``allow``, when
        given, must accept the URL and every redirect hop, else nothing more is requested."""
        return self.page(name, url, allow=allow).text
