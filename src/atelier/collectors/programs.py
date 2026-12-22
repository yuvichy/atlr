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
(``_names``), so a multi-program page an AI cited is never read as one program's page. Only
https pages on uchicago.edu or a configured source's host are read.

Only the page's main content is read (``<main>``, ``<article>`` or ``#content``, else the body
without navigation, sidebars, headers and footers), so other programs' deadlines in a sidebar
never count. From it only upcoming dates stated as deadlines count (``public.deadline_mentions``;
a bare "due", as in "final reports due", never does), and only when the page states exactly one
such date: a hub page listing several programs' deadlines gives no date and no eligibility.
That date fills a missing deadline: real only when the cue names an application ("application
deadline", "apply by", "applications close") and is stated plainly, else unconfirmed. For an
item that already has a deadline it becomes a claim (``normalize.with_claims``), so a page that
disagrees with a listing surfaces as a disagreement. A date that filled a missing deadline
keeps the page's claim alone as its provenance, so a light refresh that re-reads a listing
without a date keeps the page's date (``normalize.refresh_deadline``); a page that merely
agrees with the listing leaves the listing in charge of the date. The item's eligibility tags are added from
the same text (``atelier.eligibility``). A page date is never in the past, so it never makes an
item past.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date
from math import ceil
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from atelier.collectors.discovery import _https_host
from atelier.collectors.fetch import page_text
from atelier.collectors.public import Source, deadline_mentions
from atelier.eligibility import with_eligibility
from atelier.models import (
    DeadlineClaim,
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    Status,
    canonical_url,
    opportunity_id,
)
from atelier.normalize import (
    _TITLE_FILLER,
    FORMER_IDS_CAP,
    PROGRAM_PAGES,
    claims_of,
    title_key,
    title_words,
    with_claims,
)

LABEL = PROGRAM_PAGES
DEFAULT_BUDGET = 25
_SKIPPED_TYPES = (OppType.LAB, OppType.EVENT)


_CONTENT = ("main", "article", "#content")
_CHROME = "nav, aside, footer, header"


def _https(url: str) -> str:
    """``url`` over https (university sites serve both; links often still say http)."""
    return "https" + url[4:] if url[:5].lower() == "http:" else url


def trusted(url: str, hosts: frozenset[str]) -> bool:
    """Whether ``url`` is a plain https page (``discovery._https_host``: no credentials, port,
    ``\\`` or ``%`` in the host) on uchicago.edu (or a subdomain) or one of ``hosts``."""
    host = _https_host(url)
    if host is None:
        return False
    return host in hosts or host == "uchicago.edu" or host.endswith(".uchicago.edu")


def _host_ok(url: str, source: Source) -> bool:
    return trusted(url, frozenset({(urlsplit(source.url).hostname or "").lower()}))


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
                url = _https(urljoin(base, (a.attributes.get("href") or "").strip()))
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
    return any(text_names(item, n.text()) for n in tree.css("h1, title"))


def text_names(item: Opportunity, text: str) -> bool:
    """Whether ``text`` (a heading, a quote) names the item: at least 60% of the item's
    significant title words appear in it (a word may also be the acronym of a run of its
    words)."""
    wanted = set(title_words(item.title))
    if not wanted:
        return False
    words = title_words(text, keep_filler=True)
    have = set(words) | _acronyms([w for w in words if w not in ("for", "of", "and", "the")])
    return len(wanted & have) >= ceil(0.6 * len(wanted))


def quote_names(item: Opportunity, text: str) -> bool:
    """Whether ``text`` (a deadline quote) names the item, strictly: it holds the item's whole
    title as one phrase (filler such as "the" or "for" aside), or the acronym of all of it
    ("REU" for "Research Experiences for Undergraduates"), and no other name word is joined to
    its front, so neither "Physics Fellowship", "Physics REU" nor "Chemistry Summer Research
    Fellowship" ever names "Physics Summer Research Fellowship" or "Summer Research
    Fellowship". An acronym is only ever the title's own, never one of the quote's words."""
    title = title_words(item.title)
    if not title:
        return False
    initials = "".join(
        w[0] for w in title_words(item.title, keep_filler=True) if w not in _NOT_INITIAL
    )
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in folded if not unicodedata.combining(c))
    raw = list(re.finditer(r"[A-Za-z0-9]+", plain))
    kept = [i for i, m in enumerate(raw) if m[0].casefold() not in _TITLE_FILLER]
    words = [raw[i][0].casefold() for i in kept]
    targets = [title, [initials]] if len(title) > 1 else [title]
    for target in targets:
        n = len(target)
        for k in range(len(words) - n + 1):
            if words[k : k + n] == target and not _qualified(plain, raw, kept[k]):
                return True
    return False


# words that may stand just before a program's name without making it another program's
_DETERMINERS = frozenset(["this", "our", "your", "their", "its", "each", "all"])
_NOT_INITIAL = ("for", "of", "and", "the")


def _qualified(plain: str, raw: list[re.Match[str]], i: int) -> bool:
    """Whether the word ``raw[i]`` of ``plain`` has another name word joined to its front (only
    spaces between, and neither filler, a determiner nor a number), as "Chemistry" in
    "Chemistry Summer Research Fellowship"."""
    if i == 0:
        return False
    before = raw[i - 1]
    word = before[0].casefold()
    return (
        not plain[before.end() : raw[i].start()].strip()
        and word not in _TITLE_FILLER
        and word not in _DETERMINERS
        and not word.isdigit()
    )


def _own_page(
    item: Opportunity, listing: set[str], blocked: frozenset[str], hosts: frozenset[str]
) -> str | None:
    for url in item.source_urls:
        host = (urlsplit(url).hostname or "").lower()
        if not trusted(url, hosts) or canonical_url(url) in listing:
            continue
        if any(host == b or host.endswith(f".{b}") for b in blocked):
            continue
        return url
    return None


def _content_text(html: str) -> str:
    """The text of the page's main content: ``<main>``, ``<article>`` or ``#content``, else
    the body without navigation, sidebars, headers and footers."""
    tree = LexborHTMLParser(html)
    for selector in _CONTENT:
        node = tree.css_first(selector)
        if node is not None:
            return page_text(node.html or "")
    for node in tree.css(_CHROME):
        node.decompose()
    return page_text(tree.html or "")


def _read(item: Opportunity, html: str, url: str, today: date) -> Opportunity:
    text = _content_text(html)
    mentions = [m for m in deadline_mentions(text) if m.when >= today and not m.bare_due]
    if len({m.when for m in mentions}) > 1:
        return item  # several programs' deadlines (a hub page): nothing is this item's own
    if mentions:
        when, quote = mentions[0].when, mentions[0].quote
        plain = [m for m in mentions if m.application and m.kind is DeadlineKind.REAL]
        if plain:
            quote = plain[0].quote
        kind = DeadlineKind.REAL if plain else DeadlineKind.UNCONFIRMED
        claim = DeadlineClaim(when, kind, quote, url, LABEL)
        if item.deadline_kind in (DeadlineKind.NONE, DeadlineKind.PLACEHOLDER):
            # the page filled the deadline: its claim alone records where the date came from
            item = replace(
                item,
                deadline=when,
                deadline_kind=kind,
                evidence_quote=quote,
                deadline_claims=(claim,),
            )
        else:
            item = with_claims(item, (*claims_of(item), claim), today)
    return with_eligibility(item, text)


def follow_program_pages(
    items: list[Opportunity],
    fetch: Callable[[str], str],
    today: date,
    *,
    listing_urls: Iterable[str],
    blocked_hosts: frozenset[str],
    source_hosts: frozenset[str] = frozenset(),
    warnings: list[str],
    budget: int = DEFAULT_BUDGET,
) -> list[Opportunity]:
    """``items`` with missing deadlines and eligibility tags read from their own pages
    (https pages on uchicago.edu or one of ``source_hosts``)."""
    listing = {canonical_url(u) for u in listing_urls}
    wanted: list[tuple[bool, int, str]] = []
    for index, item in enumerate(items):
        if item.type in _SKIPPED_TYPES or item.status is Status.DISMISSED:
            continue
        url = _own_page(item, listing, blocked_hosts, source_hosts)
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
            out[index] = _read(out[index], html, url, today)
    if failed:
        warnings.append(f"{LABEL}: {failed} page{'s' if failed > 1 else ''} could not be read")
    if len(wanted) > budget:
        left = len(wanted) - budget
        warnings.append(f"{LABEL}: {left} page{'s' if left > 1 else ''} not read (budget)")
    return out
