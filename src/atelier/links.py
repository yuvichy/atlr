"""Link health: a polite, cached check of the links the site shows, and how results reach it.

Checking (``check_links``, the pipeline's "check links" step, guarded like every step):

* Which links: every http(s) URL an item shows (``all_urls``: contact page, source URLs, lab
  and quote pages, awards, grants, digest), in item (rank) order.
* When: a link is re-checked ``RECHECK_DAYS`` (7) after its last check, an "unknown" or
  "suspect" one after ``UNKNOWN_RECHECK_DAYS`` (1), and never before a server's Retry-After
  (capped at ``RETRY_AFTER_CAP_DAYS``). Results live in ``data/links.json``, so a run only
  checks what is due: never-checked links first, then the oldest.
* Budget: at most ``DEFAULT_BUDGET`` links and ``MAX_SECONDS`` per run, and ``CHECK_SECONDS``
  per link (hops and waits included); the rest wait for the next run (light refreshes run the
  step too, so the whole site is covered about weekly).
* Politeness: HEAD first, GET only when HEAD is refused (a 4xx/5xx other than a rate limit or
  a Cloudflare challenge); the generic User-Agent; no redirects followed automatically (at
  most ``MAX_HOPS``, each one spaced); ``HOST_DELAY`` seconds between requests to one host,
  with hosts interleaved so the spacing rarely costs wall-clock time. A rate-limited host
  (429, or 503 with Retry-After) is skipped for the rest of the run. robots.txt is not
  consulted: one HEAD per link per week is a link check, not a crawl.
* Offline guards: a failed DNS lookup is trusted only after a known-good host
  (``PROBE_HOSTS``) resolves; if none does, the pass stops and nothing is saved (macOS reports
  "no network" with the same EAI_NONAME as "no such host"). If no server answered at all and
  no probe succeeded, nothing is saved either.
* Confirmation: a "broken" result (404, 410, no such host) counts only if an earlier day found
  the link broken or suspect too; a first failure is ``suspect``. One outage or one bad
  deploy never drops a link.

Statuses (``LinkStatus``):

* ``ok``: 2xx (also after a cross-site redirect, e.g. a lab that moved to its own domain; the
  original link is kept);
* ``redirected``: 2xx after a same-site redirect chain (same host ignoring ``www.``; e.g. PME
  ``/faculty/x`` to ``/directory/x``, the NSF trailing slash, http to https). The final URL is
  stored and shown instead, unless it is a downgrade to http or changes the explicit port, the
  original was a site root and the target is not a mere scheme/``www``/slash change, or the
  target looks like a login page;
* ``wrong_landing``: a same-site redirect that ends on the homepage or an ancestor path of the
  original (an expired page sent to the front page); flagged, never replaced;
* ``bot_blocked``: 401, 403 or a Cloudflare challenge (``cf-mitigated: challenge``, a
  Cloudflare ``server``/``cf-ray`` header on 403/503, or a challenge page as defined in
  ``atelier.challenge``). The link is kept and never called broken; challenges are never
  retried;
* ``suspect``: a first broken result (see Confirmation); kept, marked, re-checked next day;
* ``broken``: confirmed 404, 410, or a host name that does not resolve (EAI_NONAME, never
  the temporary EAI_AGAIN) while the probe hosts do;
* ``unknown``: anything else (timeouts, TLS and protocol errors, rate limits, other statuses,
  redirect loops, checks over their deadline); kept as is and re-checked the next day (or
  after Retry-After).

Applying (``apply_links``, pure, used only for the site data; the state keeps what collectors
found, so a link that comes back is restored by the next check):

* redirected URLs are replaced by their final URL everywhere (source URLs de-duplicated);
* a broken or wrong-landing ``contact_url`` of a lab falls back to the next source URL that is
  not broken or wrong-landing and not an OpenAlex page, preferring links checked healthy. With
  no fallback a broken contact page is dropped (None) and a wrong-landing one kept;
* a broken source URL is not shown (it stays in ``link_status``), and a person whose every
  UChicago page is broken is marked "moved" when found off the directories, or keeps "core"
  with a note to check (``appointments.apply_link_status``);
* a broken ``profile.lab_url`` is dropped; suspect links and other quote, award, grant and
  digest links are only marked (they cite where a quote was found);
* ``link_status`` lists every shown or dropped URL that is broken, suspect, wrong-landing or
  bot-blocked, as ``(url, status)`` pairs; the site writes it as ``{url: status}``.
"""

import json
import math
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal, get_args
from urllib.parse import urljoin, urlsplit

import httpx

from atelier.appointments import apply_link_status
from atelier.challenge import challenge_page
from atelier.collectors.fetch import USER_AGENT
from atelier.models import Enrichment, LabProfile, Opportunity, OppType, Quote
from atelier.netguard import Addresses, pinned_transport, safe_url
from atelier.state import atomic_write_json, back_up_corrupt
from atelier.tls import ssl_context

LinkStatus = Literal[
    "ok", "redirected", "wrong_landing", "bot_blocked", "suspect", "broken", "unknown"
]
STATUSES: tuple[LinkStatus, ...] = get_args(LinkStatus)
MARKED: frozenset[str] = frozenset({"broken", "wrong_landing", "bot_blocked", "suspect"})
_SHORT_TTL = frozenset({"unknown", "suspect"})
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
CHECK_SECONDS = 60.0  # one link, all hops and waits included
RETRY_AFTER_CAP_DAYS = 7
# Hosts whose names must resolve on any working connection: if none does, a DNS failure means
# we are offline (or DNS is down), not that a link is dead.
PROBE_HOSTS = ("www.uchicago.edu", "www.wikipedia.org")
RESOLVE_TIMEOUT = 5.0  # seconds per probe lookup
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
    URL to show instead (``redirected``) or where it landed (``wrong_landing``), a note, and
    the first day it may be re-checked when a server asked us to wait (Retry-After)."""

    status: LinkStatus
    checked: date
    code: int | None = None
    final_url: str | None = None
    note: str = ""
    not_before: date | None = None  # honour Retry-After: do not re-check before this day


LinkCache = dict[str, LinkResult]


class LinkCheckAborted(Exception):
    """DNS fails for the known-good probe hosts too: offline, so nothing may be concluded."""


def _lookup(host: str, done: list[bool]) -> None:
    try:
        socket.getaddrinfo(host, 443)
    except OSError:
        return
    done.append(True)


def _resolves(host: str) -> bool:
    """Whether ``host`` resolves within ``RESOLVE_TIMEOUT`` seconds (getaddrinfo has no
    timeout of its own, so it runs in a daemon thread that is abandoned if it hangs)."""
    done: list[bool] = []
    worker = threading.Thread(target=_lookup, args=(host, done), daemon=True)
    worker.start()
    worker.join(RESOLVE_TIMEOUT)
    return bool(done)


def make_link_client() -> httpx.Client:
    """Client for the link check: generic User-Agent, short timeout, redirects handled by the
    checker, TLS verified with the bundled intermediates (``atelier.tls``)."""
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
        follow_redirects=False,
        verify=ssl_context(),
        transport=pinned_transport(verify=ssl_context()),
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


def _safe_target(start: str, final: str) -> bool:
    """Never store a downgrade (https to http) or a changed explicit port."""
    a, b = urlsplit(start), urlsplit(final)
    if a.scheme == "https" and b.scheme != "https":
        return False
    try:
        return a.port == b.port
    except ValueError:  # a malformed port
        return False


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
    if not _safe_target(start, final):
        return False
    if _cosmetic(start, final):
        return True
    return bool(_segments(start)) and not _LOGIN.search(urlsplit(final).path)


def _dns_failure(exc: BaseException) -> bool:
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, socket.gaierror) and seen.errno in _DNS_ERRNOS:
            return True
        if _DNS_MESSAGES.search(str(seen)):  # macOS errno 8 text, Linux texts
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _retry_after_days(value: str | None, today: date) -> int:
    """Days to wait before re-checking: Retry-After (seconds or an HTTP date), at least 1 and
    at most ``RETRY_AFTER_CAP_DAYS``; 1 when missing or unreadable."""
    days = 1
    if value is not None:
        text = value.strip()
        try:
            if text.isascii() and text.isdigit() and len(text) <= 10:
                days = math.ceil(int(text) / 86400)
            else:
                days = (parsedate_to_datetime(text).date() - today).days
        except (ValueError, TypeError, OverflowError):
            days = 1
    return min(max(days, 1), RETRY_AFTER_CAP_DAYS)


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
    def rate_limited(self) -> bool:
        return self.status == 429 or (self.status == 503 and "retry-after" in self.headers)

    @property
    def challenge(self) -> bool:
        h = self.headers
        if h.get("cf-mitigated", "").lower() == "challenge":
            return True
        cloudflare = "cf-ray" in h or h.get("server", "").lower() == "cloudflare"
        return self.status in (403, 429, 503) and (cloudflare or challenge_page(self.snippet))


class LinkChecker:
    """Checks one link at a time, politely (see the module docstring)."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        host_delay: float = HOST_DELAY,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        resolve: Callable[[str], bool] = _resolves,
        deadline: float = CHECK_SECONDS,
        addresses: Addresses | None = None,
    ) -> None:
        self._client = client
        self._delay = host_delay
        self._sleep = sleep
        self._clock = clock
        self._resolve = resolve
        self._deadline = deadline
        self._addresses = addresses
        self._last: dict[str, float] = {}
        self._unresolved: set[str] = set()
        self._paused: dict[str, date] = {}  # rate-limited hosts: skipped for the rest of the run
        self.responses = 0
        self.online_confirmed = False  # a probe host resolved during this run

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
        if head.status < 400 or head.rate_limited or head.challenge:
            return head
        return self._send("GET", url)

    def _online(self) -> bool:
        if not self.online_confirmed:
            self.online_confirmed = any(self._resolve(host) for host in PROBE_HOSTS)
        return self.online_confirmed

    def check(self, url: str, today: date) -> LinkResult:
        """One link's raw result (``check_links`` turns a first "broken" into "suspect").
        Raises LinkCheckAborted when DNS fails for the probe hosts too (offline)."""
        current, same_site, started = url, True, self._clock()
        for _ in range(MAX_HOPS + 1):
            if not safe_url(current, any_port=True, addresses=self._addresses):
                return LinkResult("unknown", today, note="non-public address")
            host = urlsplit(current).hostname or ""
            if host in self._unresolved:
                return LinkResult("broken", today, note=f"DNS: {host} not resolved")
            if host in self._paused:
                note = f"{host} rate-limited this run; skipped"
                return LinkResult("unknown", today, note=note, not_before=self._paused[host])
            if self._clock() - started + self.wait_for(current) > self._deadline:
                return LinkResult("unknown", today, note="check took too long")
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
                    if not self._online():
                        raise LinkCheckAborted(f"DNS fails for {host} and the probe hosts") from exc
                    self._unresolved.add(host)
                    return LinkResult("broken", today, note=f"DNS: {host} not resolved")
                return LinkResult("unknown", today, note=f"{type(exc).__name__}: {exc}"[:200])
            except (httpx.InvalidURL, ValueError) as exc:
                return LinkResult("unknown", today, note=f"bad redirect: {exc}"[:200])
            if reply.rate_limited:
                wait = _retry_after_days(reply.headers.get("retry-after"), today)
                self._paused[host] = today + timedelta(days=wait)
                note = f"HTTP {reply.status}: rate-limited; re-check in {wait} day(s)"
                return LinkResult(
                    "unknown", today, reply.status, note=note, not_before=self._paused[host]
                )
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
    if code in (401, 403):
        return LinkResult("bot_blocked", today, code, note=f"HTTP {code}")
    return LinkResult("unknown", today, code, note=f"HTTP {code}")


# ---- the pass -----------------------------------------------------------------------------


def _due(result: LinkResult | None, today: date) -> bool:
    if result is None:
        return True
    if result.not_before is not None and today < result.not_before <= result.checked + (
        timedelta(days=RETRY_AFTER_CAP_DAYS)
    ):
        return False
    age = (today - result.checked).days
    limit = UNKNOWN_RECHECK_DAYS if result.status in _SHORT_TTL else RECHECK_DAYS
    return not 0 <= age < limit


def _confirm(raw: LinkResult, previous: LinkResult | None, today: date) -> LinkResult:
    """A "broken" result counts only when an earlier day also found it broken or suspect;
    a first failure is "suspect" (kept, marked, re-checked the next day)."""
    if raw.status != "broken":
        return raw
    confirmed_before = (
        previous is not None
        and previous.status in ("broken", "suspect")
        and previous.checked < today
    )
    if confirmed_before:
        return raw
    return replace(
        raw, status="suspect", note=(raw.note + "; " if raw.note else "") + "unconfirmed"
    )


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
    suspect = sum(r.status == "suspect" for r in found.values())
    blocked = sum(r.status == "bot_blocked" for r in found.values())
    if not (bad or suspect or blocked or left):
        return None
    parts = [f"{len(found)} links checked"]
    if bad:
        shown = ", ".join(bad[:5]) + (", ..." if len(bad) > 5 else "")
        parts.append(f"{len(bad)} broken or landing on a homepage ({shown})")
    else:
        parts.append("none broken")
    if suspect:
        parts.append(f"{suspect} possibly broken (confirmed on a later day)")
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
    resolve: Callable[[str], bool] = _resolves,
    addresses: Addresses | None = None,
) -> LinkCache:
    """Check the due links (see the module docstring) and return the cache for the links the
    items show now (links no longer shown are dropped). Offline (no server answered, or DNS
    fails for the probe hosts too), the given cache is returned unchanged."""
    urls = all_urls(items)
    position = {u: n for n, u in enumerate(urls)}

    def priority(url: str) -> tuple[int, date, int]:
        r = cache.get(url)
        if r is None or r.checked > today:
            return (0, date.min, position[url])
        return (1, r.checked, position[url])

    due = _interleave(sorted((u for u in urls if _due(cache.get(u), today)), key=priority))
    checker = LinkChecker(
        client,
        host_delay=host_delay,
        sleep=sleep,
        clock=clock,
        resolve=resolve,
        addresses=addresses,
    )
    start = clock()
    found: LinkCache = {}
    try:
        for url in due[:budget]:
            if clock() - start + checker.wait_for(url) > max_seconds:
                break
            found[url] = _confirm(checker.check(url, today), cache.get(url), today)
    except LinkCheckAborted:
        warnings.append(
            "Link check: DNS fails for known-good hosts too (offline?); results not saved"
        )
        return dict(cache)
    if found and checker.responses == 0 and not checker.online_confirmed:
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
    not_before = raw.get("not_before")
    if status not in STATUSES or not isinstance(checked, str):
        raise ValueError("bad link status or date")
    if code is not None and (not isinstance(code, int) or isinstance(code, bool)):
        raise TypeError("code is not an integer")
    if (final is not None and not isinstance(final, str)) or not isinstance(note, str):
        raise TypeError("final_url or note is not a string")
    if final is not None and not _web(final):
        raise ValueError("final_url is not an http(s) URL")
    if not_before is not None and not isinstance(not_before, str):
        raise TypeError("not_before is not a string")
    return LinkResult(
        status,
        date.fromisoformat(checked),
        code,
        final,
        note,
        date.fromisoformat(not_before) if not_before is not None else None,
    )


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
        cache: LinkCache = {}
        for url, raw in entries.items():
            result = _result(raw)
            if result.final_url is not None and not _safe_target(str(url), result.final_url):
                raise ValueError("cached redirect downgrades https or changes the port")
            cache[str(url)] = result
        return cache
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
                    "not_before": r.not_before.isoformat() if r.not_before else None,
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
    sources = tuple(dict.fromkeys(a.fix(u) for u in item.source_urls))
    shown = tuple(dict.fromkeys(a.fix(u) for u in item.source_urls if a.status(u) != "broken"))
    checked = apply_link_status(replace(item, link_status=tuple(sorted(a.marks.items()))))
    return replace(
        checked,
        contact_url=contact,
        source_urls=shown if len(shown) < len(sources) else sources,
        profile=_profile(item.profile, a),
        extras=_extras(item.extras, a),
        link_status=tuple(sorted(a.marks.items())),
    )


def apply_links(items: list[Opportunity], cache: LinkCache) -> list[Opportunity]:
    """The items as the site should show them (see the module docstring)."""
    if not cache:
        return items
    return [_apply(i, cache) for i in items]
