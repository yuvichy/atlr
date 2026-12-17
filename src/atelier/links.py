"""Link health: a polite, cached check of the links the site shows, and how results reach it.

Checking (``check_links``, the pipeline's "check links" step, guarded like every step):

* Which links: every http(s) URL an item shows (``all_urls``: contact page, source URLs, lab
  and quote pages, awards, grants, digest), in item (rank) order.
* When: a link is re-checked ``RECHECK_DAYS`` (7) after its last check, an "unknown" one
  (timeout, TLS, 5xx) after ``UNKNOWN_RECHECK_DAYS`` (1). Results live in ``data/links.json``,
  so a run only checks what is due: never-checked links first, then the oldest.
* Budget: at most ``DEFAULT_BUDGET`` links and ``MAX_SECONDS`` per run; the rest wait for the
  next run (light refreshes run the step too, so the whole site is covered about weekly).
* Politeness: HEAD first, GET only when HEAD is refused (a 4xx/5xx other than 429 or a
  Cloudflare challenge); the generic User-Agent; no redirects followed automatically (at most
  ``MAX_HOPS``, each one spaced); ``HOST_DELAY`` seconds between requests to one host, with
  hosts interleaved so the spacing rarely costs wall-clock time; a host whose name does not
  resolve is not asked again in the same run. robots.txt is not consulted: one HEAD per link
  per week is a link check, not a crawl.
* Offline guard: if no server answered at all, nothing is saved (a laptop without Wi-Fi must
  not mark the whole site broken).

Statuses (``LinkStatus``):

* ``ok``: 2xx (also after a cross-site redirect, e.g. a lab that moved to its own domain; the
  original link is kept);
* ``redirected``: 2xx after a same-site redirect chain (same host ignoring ``www.``; e.g. PME
  ``/faculty/x`` to ``/directory/x``, the NSF trailing slash, http to https). The final URL is
  stored and shown instead, unless the original was a site root and the target is not a mere
  scheme/``www``/slash change, or the target looks like a login page;
* ``wrong_landing``: a same-site redirect that ends on the homepage or an ancestor path of the
  original (an expired page sent to the front page); flagged, never replaced;
* ``bot_blocked``: 401, 403, 429 or a Cloudflare challenge (``cf-mitigated: challenge``, a
  Cloudflare ``server``/``cf-ray`` header on 403/429/503, or a "Just a moment" page). The link
  is kept and never called broken; challenges are never retried;
* ``broken``: 404, 410, or the host name does not resolve (EAI_NONAME, not the temporary
  EAI_AGAIN);
* ``unknown``: anything else (timeouts, TLS and protocol errors, other statuses, redirect
  loops); kept as is and re-checked the next day.

Applying (``apply_links``, pure, used only for the site data; the state keeps what collectors
found, so a link that comes back is restored by the next check):

* redirected URLs are replaced by their final URL everywhere (source URLs de-duplicated);
* a broken or wrong-landing ``contact_url`` of a lab falls back to the next source URL that is
  not broken or wrong-landing and not an OpenAlex page, preferring links checked healthy. With
  no fallback a broken contact page is dropped (None) and a wrong-landing one kept;
* a broken ``profile.lab_url`` is dropped; other quote, award, grant and digest links are only
  marked (they cite where a quote was found);
* ``link_status`` lists every shown or dropped URL that is broken, wrong-landing or
  bot-blocked, as ``(url, status)`` pairs; the site writes it as ``{url: status}``.
"""

import json
import re
import socket
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal, get_args
from urllib.parse import urljoin, urlsplit

import httpx

from atelier.collectors.fetch import USER_AGENT
from atelier.models import Enrichment, LabProfile, Opportunity, OppType, Quote
from atelier.state import atomic_write_json, back_up_corrupt
from atelier.tls import ssl_context

LinkStatus = Literal["ok", "redirected", "wrong_landing", "bot_blocked", "broken", "unknown"]
STATUSES: tuple[LinkStatus, ...] = get_args(LinkStatus)
MARKED: frozenset[str] = frozenset({"broken", "wrong_landing", "bot_blocked"})
_DEAD = frozenset({"broken", "wrong_landing"})
_HEALTHY = frozenset({"ok", "redirected"})

CACHE_VERSION = 1
RECHECK_DAYS = 7
UNKNOWN_RECHECK_DAYS = 1
DEFAULT_BUDGET = 300
MAX_SECONDS = 600.0
HOST_DELAY = 2.0
MAX_HOPS = 5
TIMEOUT = 15.0
_SNIPPET = 4096
_NO_FALLBACK_HOSTS = frozenset({"openalex.org", "api.openalex.org"})
_LOGIN = re.compile(
    r"(?:^|/)(?:login|log-in|signin|sign-in|sso|cas|shibboleth|idp)(?:/|$)", re.IGNORECASE
)
# "No such host" (EAI_NODATA is Linux-only); EAI_AGAIN is temporary and never counts.
_DNS_ERRNOS = frozenset({socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)})
_INDEX = re.compile(r"(?:index|default|home)\.\w+", re.IGNORECASE)
_DNS_MESSAGES = re.compile(
    r"nodename nor servname|Name or service not known|No address associated with hostname"
)


@dataclass(frozen=True)
class LinkResult:
    """One check: the status, the day, the final HTTP status (None without a response), the
    URL to show instead (``redirected``) or where it landed (``wrong_landing``), and a note."""

    status: LinkStatus
    checked: date
    code: int | None = None
    final_url: str | None = None
    note: str = ""


LinkCache = dict[str, LinkResult]


def make_link_client() -> httpx.Client:
    """Client for the link check: generic User-Agent, short timeout, redirects handled by the
    checker, TLS verified with the bundled intermediates (``atelier.tls``)."""
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
        follow_redirects=False,
        verify=ssl_context(),
    )


# ---- which links --------------------------------------------------------------------------


def _web(url: str | None) -> bool:
    return url is not None and urlsplit(url).scheme in ("http", "https")


def _item_urls(item: Opportunity) -> list[str | None]:
    urls: list[str | None] = [item.contact_url, *item.source_urls]
    p = item.profile
    if p is not None:
        urls += [p.lab_url, p.own_words_url, p.undergrad_quote_url, p.strict_rule_url]
        urls += [p.title.url if p.title else None, *(a.url for a in p.awards)]
        urls += [d.url for d in p.digest]
    x = item.extras
    if x is not None:
        urls += [g.url for g in x.grants] + [a.url for a in x.awards] + [d.url for d in x.digest]
    return urls


def all_urls(items: Iterable[Opportunity]) -> list[str]:
    """Every http(s) link the items show, once, in item order."""
    return list(dict.fromkeys(u for i in items for u in _item_urls(i) if _web(u) and u))


# ---- one check ----------------------------------------------------------------------------


def _site(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def _segments(url: str) -> list[str]:
    return [s for s in urlsplit(url).path.split("/") if s]


def _cosmetic(a: str, b: str) -> bool:
    """Only the scheme, a ``www.`` prefix or a trailing slash differ."""

    def key(u: str) -> tuple[str, str, str]:
        parts = urlsplit(u)
        return (_site(u), parts.path.rstrip("/"), parts.query)

    return key(a) == key(b)


def _wrong_landing(start: str, final: str) -> bool:
    """A deep page that ended on the homepage or one of its own ancestor paths."""
    s, f = _segments(start), _segments(final)
    if s and _INDEX.fullmatch(s[-1]):  # /dir/index.html -> /dir/ is the same page
        s = s[:-1]
    return len(f) < len(s) and s[: len(f)] == f


def _replaceable(start: str, final: str) -> bool:
    if _cosmetic(start, final):
        return True
    return bool(_segments(start)) and not _LOGIN.search(urlsplit(final).path)


def _dns_failure(exc: BaseException) -> bool:
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, socket.gaierror):
            return seen.errno in _DNS_ERRNOS
        seen = seen.__cause__ or seen.__context__
    return bool(_DNS_MESSAGES.search(str(exc)))


@dataclass(frozen=True)
class _Reply:
    status: int
    headers: httpx.Headers
    snippet: str = ""

    @property
    def location(self) -> str | None:
        location: str | None = self.headers.get("location")
        return location if self.status in (301, 302, 303, 307, 308) else None

    @property
    def challenge(self) -> bool:
        h = self.headers
        if h.get("cf-mitigated", "").lower() == "challenge":
            return True
        cloudflare = "cf-ray" in h or h.get("server", "").lower() == "cloudflare"
        just_a_moment = "just a moment" in self.snippet.lower()
        return self.status in (403, 429, 503) and (cloudflare or just_a_moment)


class LinkChecker:
    """Checks one link at a time, politely (see the module docstring)."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        host_delay: float = HOST_DELAY,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._delay = host_delay
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self._unresolved: set[str] = set()
        self.responses = 0

    def wait_for(self, url: str) -> float:
        """Seconds until ``url``'s host may be asked again."""
        last = self._last.get(urlsplit(url).hostname or "")
        return 0.0 if last is None else max(0.0, self._delay - (self._clock() - last))

    def _send(self, method: str, url: str) -> _Reply:
        wait = self.wait_for(url)
        if wait > 0:
            self._sleep(wait)
        try:
            with self._client.stream(method, url, follow_redirects=False) as resp:
                snippet = ""
                if method == "GET" and resp.status_code >= 400:
                    for chunk in resp.iter_text():
                        snippet += chunk
                        if len(snippet) >= _SNIPPET:
                            break
                self.responses += 1
                return _Reply(resp.status_code, resp.headers, snippet[:_SNIPPET])
        finally:
            self._last[urlsplit(url).hostname or ""] = self._clock()

    def _request(self, url: str) -> _Reply:
        head = self._send("HEAD", url)
        if head.status < 400 or head.status == 429 or head.challenge:
            return head
        return self._send("GET", url)

    def check(self, url: str, today: date) -> LinkResult:
        current, same_site = url, True
        for _ in range(MAX_HOPS + 1):
            host = urlsplit(current).hostname or ""
            if host in self._unresolved:
                return LinkResult("broken", today, note=f"DNS: {host} not resolved")
            try:
                reply = self._request(current)
                location = reply.location
                if location is not None:
                    nxt = urljoin(current, location)
                    same_site = same_site and _site(nxt) == _site(url)
                    current = nxt
                    continue
            except httpx.HTTPError as exc:
                if _dns_failure(exc):
                    self._unresolved.add(host)
                    return LinkResult("broken", today, note=f"DNS: {host} not resolved")
                return LinkResult("unknown", today, note=f"{type(exc).__name__}: {exc}"[:200])
            except (httpx.InvalidURL, ValueError) as exc:
                return LinkResult("unknown", today, note=f"bad redirect: {exc}"[:200])
            return _classify(url, current, reply, same_site, today)
        return LinkResult("unknown", today, note="too many redirects")


def _classify(start: str, final: str, reply: _Reply, same_site: bool, today: date) -> LinkResult:
    code = reply.status
    if reply.challenge:
        return LinkResult("bot_blocked", today, code, note="Cloudflare challenge")
    if 200 <= code < 300:
        if final != start and same_site:
            if _wrong_landing(start, final):
                return LinkResult("wrong_landing", today, code, final)
            if _replaceable(start, final):
                return LinkResult("redirected", today, code, final)
        return LinkResult("ok", today, code)
    if code in (404, 410):
        return LinkResult("broken", today, code)
    if code in (401, 403, 429):
        return LinkResult("bot_blocked", today, code, note=f"HTTP {code}")
    return LinkResult("unknown", today, code, note=f"HTTP {code}")


# ---- the pass -----------------------------------------------------------------------------


def _due(result: LinkResult | None, today: date) -> bool:
    if result is None:
        return True
    age = (today - result.checked).days
    limit = UNKNOWN_RECHECK_DAYS if result.status == "unknown" else RECHECK_DAYS
    return not 0 <= age < limit


def _interleave(urls: list[str]) -> list[str]:
    """Round-robin over hosts, keeping each host's order (and hosts in first-seen order)."""
    by_host: dict[str, list[str]] = {}
    for url in urls:
        by_host.setdefault(urlsplit(url).hostname or "", []).append(url)
    out: list[str] = []
    queues = list(by_host.values())
    while queues:
        out += [q.pop(0) for q in queues]
        queues = [q for q in queues if q]
    return out


def _summary(found: LinkCache, left: int) -> str | None:
    bad = [u for u, r in found.items() if r.status in _DEAD]
    blocked = sum(r.status == "bot_blocked" for r in found.values())
    if not (bad or blocked or left):
        return None
    parts = [f"{len(found)} links checked"]
    if bad:
        shown = ", ".join(bad[:5]) + (", ..." if len(bad) > 5 else "")
        parts.append(f"{len(bad)} broken or landing on a homepage ({shown})")
    else:
        parts.append("none broken")
    if blocked:
        parts.append(f"{blocked} bot-blocked (kept)")
    text = "Link check: " + ", ".join(parts)
    return text + (f"; {left} left for later runs" if left else "")


def check_links(
    client: httpx.Client,
    items: list[Opportunity],
    cache: LinkCache,
    today: date,
    *,
    warnings: list[str],
    budget: int = DEFAULT_BUDGET,
    max_seconds: float = MAX_SECONDS,
    host_delay: float = HOST_DELAY,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> LinkCache:
    """Check the due links (see the module docstring) and return the cache for the links the
    items show now (links no longer shown are dropped)."""
    urls = all_urls(items)
    position = {u: n for n, u in enumerate(urls)}

    def priority(url: str) -> tuple[int, date, int]:
        r = cache.get(url)
        if r is None or r.checked > today:
            return (0, date.min, position[url])
        return (1, r.checked, position[url])

    due = _interleave(sorted((u for u in urls if _due(cache.get(u), today)), key=priority))
    checker = LinkChecker(client, host_delay=host_delay, sleep=sleep, clock=clock)
    start = clock()
    found: LinkCache = {}
    for url in due[:budget]:
        if clock() - start + checker.wait_for(url) > max_seconds:
            break
        found[url] = checker.check(url, today)
    if found and checker.responses == 0:
        warnings.append("Link check: no server answered (offline?); results not saved")
        found = {}
    else:
        summary = _summary(found, len(due) - len(found))
        if summary is not None:
            warnings.append(summary)
    merged = {**cache, **found}
    return {u: merged[u] for u in urls if u in merged}


# ---- cache file ---------------------------------------------------------------------------


def _result(raw: object) -> LinkResult:
    if not isinstance(raw, dict):
        raise TypeError("link entry is not an object")
    status, checked = raw["status"], raw["checked"]
    code, final, note = raw.get("code"), raw.get("final_url"), raw.get("note", "")
    if status not in STATUSES or not isinstance(checked, str):
        raise ValueError("bad link status or date")
    if code is not None and (not isinstance(code, int) or isinstance(code, bool)):
        raise TypeError("code is not an integer")
    if (final is not None and not isinstance(final, str)) or not isinstance(note, str):
        raise TypeError("final_url or note is not a string")
    return LinkResult(status, date.fromisoformat(checked), code, final, note)


def load_links(path: Path, *, today: date, warnings: list[str]) -> LinkCache:
    """The cache, empty if missing; a corrupt file is moved aside with a warning."""
    if not path.exists():
        return {}
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
            raise ValueError("unsupported links file shape or version")
        entries = data.get("links")
        if not isinstance(entries, dict):
            raise TypeError("links is not an object")
        return {str(url): _result(raw) for url, raw in entries.items()}
    except (OSError, ValueError, KeyError, TypeError):
        back_up_corrupt(path, today, warnings)
        return {}


def save_links(path: Path, cache: LinkCache) -> None:
    atomic_write_json(
        path,
        {
            "version": CACHE_VERSION,
            "links": {
                url: {
                    "status": r.status,
                    "checked": r.checked.isoformat(),
                    "code": r.code,
                    "final_url": r.final_url,
                    "note": r.note,
                }
                for url, r in sorted(cache.items())
            },
        },
    )


# ---- applying results ---------------------------------------------------------------------


class _Applier:
    def __init__(self, cache: LinkCache) -> None:
        self._cache = cache
        self.marks: dict[str, str] = {}

    def status(self, url: str | None) -> str | None:
        result = self._cache.get(url) if url is not None else None
        return result.status if result is not None else None

    def fix(self, url: str) -> str:
        result = self._cache.get(url)
        if result is None:
            return url
        if result.status == "redirected" and result.final_url:
            return result.final_url
        if result.status in MARKED:
            self.marks[url] = result.status
        return url

    def fix_opt(self, url: str | None) -> str | None:
        return None if url is None else self.fix(url)

    def drop_if_broken(self, url: str | None) -> str | None:
        if url is not None and self.status(url) == "broken":
            self.marks[url] = "broken"
            return None
        return self.fix_opt(url)

    def quote(self, q: Quote) -> Quote:
        return replace(q, url=self.fix(q.url))


def _fallback(item: Opportunity, contact: str, a: _Applier) -> str | None:
    candidates = [
        u
        for u in item.source_urls
        if u != contact
        and a.status(u) not in _DEAD
        and _site(u) not in _NO_FALLBACK_HOSTS
        and _web(u)
    ]
    healthy = [u for u in candidates if a.status(u) in _HEALTHY]
    picks = healthy or candidates
    return a.fix(picks[0]) if picks else None


def _contact(item: Opportunity, a: _Applier) -> str | None:
    contact = item.contact_url
    status = a.status(contact)
    if contact is None or status not in _DEAD:
        return a.fix_opt(contact)
    a.marks[contact] = status
    fallback = _fallback(item, contact, a) if item.type is OppType.LAB else None
    if fallback is not None:
        return fallback
    return None if status == "broken" else contact


def _profile(p: LabProfile | None, a: _Applier) -> LabProfile | None:
    if p is None:
        return None
    return replace(
        p,
        lab_url=a.drop_if_broken(p.lab_url),
        own_words_url=a.fix_opt(p.own_words_url),
        undergrad_quote_url=a.fix_opt(p.undergrad_quote_url),
        strict_rule_url=a.fix_opt(p.strict_rule_url),
        title=a.quote(p.title) if p.title is not None else None,
        awards=tuple(a.quote(q) for q in p.awards),
        digest=tuple(replace(d, url=a.fix(d.url)) for d in p.digest),
    )


def _extras(x: Enrichment | None, a: _Applier) -> Enrichment | None:
    if x is None:
        return None
    return replace(
        x,
        grants=tuple(replace(g, url=a.fix(g.url)) for g in x.grants),
        awards=tuple(a.quote(q) for q in x.awards),
        digest=tuple(replace(d, url=a.fix(d.url)) for d in x.digest),
    )


def _apply(item: Opportunity, cache: LinkCache) -> Opportunity:
    a = _Applier(cache)
    contact = _contact(item, a)
    return replace(
        item,
        contact_url=contact,
        source_urls=tuple(dict.fromkeys(a.fix(u) for u in item.source_urls)),
        profile=_profile(item.profile, a),
        extras=_extras(item.extras, a),
        link_status=tuple(sorted(a.marks.items())),
    )


def apply_links(items: list[Opportunity], cache: LinkCache) -> list[Opportunity]:
    """The items as the site should show them (see the module docstring)."""
    if not cache:
        return items
    return [_apply(i, cache) for i in items]
