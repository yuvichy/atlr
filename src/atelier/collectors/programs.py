"""Program pages: give AI-extracted items their own page, then read own pages for what the
listing did not say.

``link_own_pages``: the AI step reads a listing as plain text, so items it extracts there have
no page of their own (they are listed under, and scoped by, the listing). The listing's own
links name many of them: an item whose title matches exactly one link's text gets that page
(on uchicago.edu or the listing's own site), is re-keyed by it (id contract in models.py) and
keeps its listing-scoped id in ``former_ids``. With an own page it merges with other copies
of the same program (``merge_duplicates`` merges by URL).

``follow_program_pages``: for programs with an own page we may fetch (not a listing, not a
blocked host), the page is read through the polite fetcher, at most ``budget`` pages per run
(undated items first). A page counts only when its ``<h1>`` or ``<title>`` names the program
(``_names``), so a multi-program page an AI cited is never read as one program's page. A
missing deadline is then taken from the page (``public.parse_deadline``: real only when stated
plainly) and its eligibility tags are added (``atelier.eligibility``).
"""

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date
from math import ceil
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from atelier.collectors.fetch import page_text
from atelier.collectors.public import Source, parse_deadline
from atelier.eligibility import with_eligibility
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    Status,
    canonical_url,
    opportunity_id,
)
from atelier.normalize import FORMER_IDS_CAP, title_key, title_words

LABEL = "program pages"
DEFAULT_BUDGET = 25
_SKIPPED_TYPES = (OppType.LAB, OppType.EVENT)


def _host_ok(url: str, source: Source) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return False
    own = (urlsplit(source.url).hostname or "").lower()
    return host == own or host == "uchicago.edu" or host.endswith(".uchicago.edu")


def _same_title(a: str, b: str) -> bool:
    plain_a, plain_b = " ".join(a.casefold().split()), " ".join(b.casefold().split())
    if plain_a and plain_a == plain_b:
        return True
    key = title_key(a)
    return key is not None and key == title_key(b)


def _anchors(pages: Iterable[str], base: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for html in pages:
        for a in LexborHTMLParser(html).css("a[href]"):
            text = " ".join(a.text().split())
            try:
                url = urljoin(base, (a.attributes.get("href") or "").strip())
                urlsplit(url).hostname  # noqa: B018 - raises on a malformed host
            except ValueError:
                continue
            if text:
                found.append((text, url))
    return found


def link_own_pages(
    items: list[Opportunity], pages: Iterable[str], source: Source
) -> list[Opportunity]:
    """``items`` (extracted from ``source``'s ``pages``) with own pages from the listing's
    links where exactly one link names an item; a page two items would share is left alone."""
    listing = canonical_url(source.url)
    anchors = _anchors(pages, source.url)
    targets: dict[int, str] = {}
    for index, item in enumerate(items):
        if item.type in _SKIPPED_TYPES or tuple(map(canonical_url, item.source_urls)) != (listing,):
            continue
        urls = {
            canonical_url(url): url
            for text, url in anchors
            if _same_title(text, item.title) and _host_ok(url, source)
        }
        urls.pop(listing, None)
        if len(urls) == 1:
            targets[index] = next(iter(urls.values()))
    shared = Counter(canonical_url(u) for u in targets.values())
    out: list[Opportunity] = []
    for index, item in enumerate(items):
        url = targets.get(index)
        if url is None or shared[canonical_url(url)] > 1:
            out.append(item)
            continue
        new_id = opportunity_id(item.type, item.title, date=item.deadline, key_url=url)
        former = tuple(dict.fromkeys((item.id, *item.former_ids)))[:FORMER_IDS_CAP]
        out.append(replace(item, id=new_id, source_urls=(url,), former_ids=former))
    return out


def _acronyms(words: list[str]) -> set[str]:
    """Initials of every run of two or more words ("Old Estuary Island" gives "oei")."""
    return {
        "".join(w[0] for w in words[i:j])
        for i in range(len(words))
        for j in range(i + 2, len(words) + 1)
    }


def _names(item: Opportunity, html: str) -> bool:
    """Whether the page's ``<h1>`` or ``<title>`` names the item: at least 60% of the item's
    significant title words appear in one of them (a word may also be the acronym of a run of
    its words, as "REU" for "Research Experiences for Undergraduates")."""
    tree = LexborHTMLParser(html)
    headings = [n.text() for n in tree.css("h1, title")]
    wanted = set(title_words(item.title))
    if not wanted:
        return False
    for heading in headings:
        words = title_words(heading, keep_filler=True)
        have = set(words) | _acronyms([w for w in words if w not in ("for", "of", "and", "the")])
        if len(wanted & have) >= ceil(0.6 * len(wanted)):
            return True
    return False


def _own_page(item: Opportunity, listing: set[str], blocked: frozenset[str]) -> str | None:
    for url in item.source_urls:
        host = (urlsplit(url).hostname or "").lower()
        if urlsplit(url).scheme not in ("http", "https") or canonical_url(url) in listing:
            continue
        if any(host == b or host.endswith(f".{b}") for b in blocked):
            continue
        return url
    return None


def _read(item: Opportunity, html: str, today: date) -> Opportunity:
    text = page_text(html)
    if item.deadline_kind in (DeadlineKind.NONE, DeadlineKind.PLACEHOLDER):
        found = parse_deadline(text, today)
        if found is not None:
            item = replace(item, deadline=found[0], deadline_kind=found[2], evidence_quote=found[1])
    return with_eligibility(item, text)


def follow_program_pages(
    items: list[Opportunity],
    fetch: Callable[[str], str],
    today: date,
    *,
    listing_urls: Iterable[str],
    blocked_hosts: frozenset[str],
    warnings: list[str],
    budget: int = DEFAULT_BUDGET,
) -> list[Opportunity]:
    """``items`` with missing deadlines and eligibility tags read from their own pages."""
    listing = {canonical_url(u) for u in listing_urls}
    wanted: list[tuple[bool, int, str]] = []
    for index, item in enumerate(items):
        if item.type in _SKIPPED_TYPES or item.status is Status.DISMISSED:
            continue
        url = _own_page(item, listing, blocked_hosts)
        if url is not None:
            wanted.append((item.deadline is not None, index, url))
    wanted.sort()
    out = list(items)
    failed = 0
    for _dated, index, url in wanted[:budget]:
        try:
            html = fetch(url)
        except SourceFailure:
            failed += 1
            continue
        if _names(out[index], html):
            out[index] = _read(out[index], html, today)
    if failed:
        warnings.append(f"{LABEL}: {failed} page{'s' if failed > 1 else ''} could not be read")
    if len(wanted) > budget:
        left = len(wanted) - budget
        warnings.append(f"{LABEL}: {left} page{'s' if left > 1 else ''} not read (budget)")
    return out
