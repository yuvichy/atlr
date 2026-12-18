"""Deterministic parsers for listing pages that the user saves from their own Chrome
(``atelier ingest``) or that the browser step reads: Handshake job searches and the CCRF
research opportunity database.

A source opts in with ``adapter = "handshake_jobs"`` or ``adapter = "ccrf_search"`` in
``sources.toml``. Each parser gets every page read for the source (URL -> HTML; one saved file
per results page) and returns its items, deduplicated across pages. A page without results (an
empty search form, another Handshake view) gives no items and no error; when no page of a source
gives any, the source goes to the AI step as before.

Handshake job search (observed in a page saved 2026-12-17 from
``/job-search/<id>?page=1&per_page=25``): one ``div[data-hook="job-result-card | <id>"]`` per
posting, with the employer as the logo's ``alt`` and the title in the element the card's
``role="region"`` is labelled by; the line under the title reads "$4K/yr · Internship · Jun
6—Aug 12" (pay, type, work dates; never a deadline). Only the posting open in the right-hand
pane (``data-hook="right-content"``) shows "Apply by March 2, 2027 at 5:00 PM". Postings are
linked as ``https://<host>/jobs/<id>`` (sign-in needed) and deduplicated by that id.

CCRF database (Drupal 7 view ``research_opportunity_search``, observed in a page saved
2026-12-17): ``.view-content > .views-row`` holds one teaser per entry; its node class gives the
type (``node-research-opportunity``, ``node-research-funding``, ``node-mentor``, other types such
as labs and centres), ``h2 a`` the title and link. Teasers show no department; a deadline is
read only when the teaser states one. Entries are deduplicated by link across result pages.
"""

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from datetime import date
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from atelier.collectors.faculty import normalized_name
from atelier.collectors.public import Source, _norm_text, parse_deadline
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    canonical_url,
    make_opportunity,
    named_apart_from_mail,
    opportunity_id,
)
from atelier.normalize import FORMER_IDS_CAP

Parser = Callable[[Mapping[str, str], Source, date], list[Opportunity]]

_CARD = 'div[data-hook^="job-result-card"]'
_CARD_ID = re.compile(r"job-result-card\s*\|\s*(\d+)")
_JOB_LINK = re.compile(r"/jobs/(\d+)")


def _text(node: LexborNode | None) -> str:
    return _norm_text(node.text(separator=" ")) if node is not None else ""


def _posting(
    source: Source,
    host: str,
    job_id: str,
    title: str,
    employer: str,
    line: str,
    today: date,
    found: tuple[date, str, DeadlineKind] | None,
) -> Opportunity:
    url = f"https://{host}/jobs/{job_id}"
    name = f"{title} ({employer})" if employer else title
    paid = False if "unpaid" in line.lower() else (True if "$" in line else None)
    return make_opportunity(
        id=opportunity_id(OppType.POSITION, name, key_url=url),
        type=OppType.POSITION,
        title=name,
        today=today,
        source_urls=(url,),
        deadline=found[0] if found else None,
        deadline_kind=found[2] if found else DeadlineKind.NONE,
        evidence_quote=found[1] if found else None,
        fields=source.fields,
        paid=paid,
        needs_login=True,
        sources=(source.name,),
        general=source.general,
    )


def _card(card: LexborNode) -> tuple[str, str, str, str] | None:
    """(id, title, employer, pay/type/dates line) of one result card, or None."""
    match = _CARD_ID.search(card.attributes.get("data-hook") or "")
    region = card.css_first('[role="region"]')
    if match is None or region is None:
        return None
    label = region.attributes.get("aria-labelledby") or ""
    heading = card.css_first(f'[id="{label}"]') if label else None
    title = _text(heading)
    if not title:
        return None
    logo = card.css_first("img[alt]")
    employer = _norm_text(logo.attributes.get("alt") or "") if logo is not None else ""
    if not employer:
        employer = _text(region.css_first("span"))
    line = _text(heading.next) if heading is not None and heading.next is not None else ""
    return match[1], title, employer, line


def _open_posting(
    tree: LexborHTMLParser, today: date
) -> tuple[str, str, str, tuple[date, str, DeadlineKind] | None] | None:
    """(id, title, employer, deadline) of the posting open in the right-hand pane."""
    pane = tree.css_first('[data-hook="right-content"]')
    link = None
    if pane is not None:
        link = next((a for a in pane.css("a[href]") if a.css_first("h1") is not None), None)
    match = _JOB_LINK.search(link.attributes.get("href") or "") if link is not None else None
    if pane is None or link is None or match is None or link.parent is None:
        return None
    employer = next(
        (
            _norm_text(a.attributes.get("aria-label") or "")
            for a in pane.css('a[href*="/e/"]')
            if a.attributes.get("aria-label")
        ),
        "",
    )
    return match[1], _text(link), employer, parse_deadline(_text(link.parent), today)


def handshake_jobs(pages: Mapping[str, str], source: Source, today: date) -> list[Opportunity]:
    """Postings on saved Handshake job-search (or job) pages, one per posting id."""
    found: dict[str, tuple[str, str, str, str]] = {}  # id -> host, title, employer, line
    deadlines: dict[str, tuple[date, str, DeadlineKind]] = {}
    for url, html in pages.items():
        host = (urlsplit(url).hostname or "").lower()
        tree = LexborHTMLParser(html)
        for node in tree.css(_CARD):
            card = _card(node)
            if card is not None and card[0] not in found:
                found[card[0]] = (host, card[1], card[2], card[3])
        open_ = _open_posting(tree, today)
        if open_ is not None:
            job_id, title, employer, deadline = open_
            if job_id not in found and title:
                found[job_id] = (host, title, employer, "")
            if deadline is not None:
                deadlines[job_id] = deadline
    return [
        _posting(source, host, job_id, title, employer, line, today, deadlines.get(job_id))
        for job_id, (host, title, employer, line) in found.items()
    ]


_CCRF_TYPES = {
    "node-research-funding": OppType.FUNDING,
    "node-mentor": OppType.LAB,
}


def _ccrf_entry(row: LexborNode, page_url: str, source: Source, today: date) -> Opportunity | None:
    node = row.css_first(".node")
    link = row.css_first("h2 a[href]")
    title = _text(link)
    if node is None or link is None or not title:
        return None
    classes = (node.attributes.get("class") or "").split()
    kind = next((t for c, t in _CCRF_TYPES.items() if c in classes), OppType.POSITION)
    url = urljoin(page_url, (link.attributes.get("href") or "").strip())
    if urlsplit(url).scheme not in ("http", "https"):  # javascript:, mailto: and the like
        return None
    found = parse_deadline(_text(row), today)
    person = kind is OppType.LAB
    return make_opportunity(
        id=opportunity_id(kind, title, key_url=url),
        type=kind,
        title=title,
        today=today,
        source_urls=(url,),
        deadline=found[0] if found else None,
        deadline_kind=found[2] if found else DeadlineKind.NONE,
        evidence_quote=found[1] if found else None,
        fields=source.fields,
        contact_name=title if person else None,
        contact_url=url if person else None,
        sources=(source.name,),
        general=source.general,
    )


def ccrf_search(pages: Mapping[str, str], source: Source, today: date) -> list[Opportunity]:
    """Entries on saved CCRF database result pages (opportunities, funding, mentors), one per
    link. The search form alone gives none."""
    items: dict[str, Opportunity] = {}
    for url, html in pages.items():
        tree = LexborHTMLParser(html)
        for row in tree.css(".view-id-research_opportunity_search .view-content > .views-row"):
            item = _ccrf_entry(row, url, source, today)
            if item is not None:
                items.setdefault(canonical_url(item.source_urls[0]), item)
    return list(items.values())


_GROUP_SUFFIX = re.compile(
    r"\s+(?:theory\s+|research\s+)?(?:lab|laboratory|group)\s*$", re.IGNORECASE
)
_TITLE_PARTS = re.compile(r"\s+[-\u2013\u2014]\s+|:\s+")


def roster_name_keys(title: str) -> set[str]:
    """Name keys a roster entry the AI titled may carry: the whole title and each part around a
    dash, with any "(…)" part also tried on its own ("Harlow Lab – Example Organ (Rhun Wogrir Harlow)",
    "Lusk Lab – Lowri Lusk (Dept A)") and a trailing "Lab"/"Laboratory"/"Research Group"
    dropped. Keys of fewer than two words (a bare surname) are never used."""
    bare = re.sub(r"\([^)]*\)", " ", title)
    parts = [*re.findall(r"\(([^)]*)\)", title), bare, *_TITLE_PARTS.split(bare)]
    keys = {normalized_name(_GROUP_SUFFIX.sub("", part)) for part in parts}
    return {k for k in keys if len(k.split()) >= 2}


def _merged(person: Opportunity, dup: Opportunity) -> tuple[str, ...]:
    """``person``'s merged ids plus the folded duplicate's id and older ids: tracking saved on
    the duplicate follows the person, but (being merged ids, not former ids) never a
    dismissal of it (``Opportunity.merged_ids``)."""
    ids = dict.fromkeys((*person.merged_ids, dup.id, *dup.former_ids, *dup.merged_ids))
    ids.pop(person.id, None)
    return tuple(ids)[:FORMER_IDS_CAP]


def attach_listed_people(
    items: list[Opportunity], listed_sources: Collection[str]
) -> list[Opportunity]:
    """People found on a listing (CCRF mentors) who match exactly one directory person by
    ``normalized_name`` are folded into that person: the listing's link and source name are
    added to the directory record, and the listing's own record is dropped. So are people the
    AI read off a roster page (origin "ai", no contact page of their own) whose title names
    exactly one directory person (``roster_name_keys``). Anyone else stays a person of their
    own."""
    directory: dict[str, list[int]] = {}
    for i, item in enumerate(items):
        if item.type is OppType.LAB and item.in_directory:
            key = normalized_name(item.contact_name or item.title)
            if key:
                directory.setdefault(key, []).append(i)
    out = list(items)
    drop: set[int] = set()
    for i, item in enumerate(items):
        if item.type is not OppType.LAB or item.in_directory:
            continue
        if set(item.sources) & set(listed_sources):
            keys = {normalized_name(item.contact_name or item.title)}
        elif item.origin == "ai" and item.contact_url is None:
            keys = roster_name_keys(item.title)
        else:
            continue
        match = {j for k in keys for j in directory.get(k, [])}
        if len(match) != 1:
            continue
        (at,) = match
        person = out[at]
        joined = replace(
            person,
            source_urls=tuple(dict.fromkeys((*person.source_urls, *item.source_urls))),
            sources=tuple(dict.fromkeys((*person.sources, *item.sources))),
            merged_ids=_merged(person, item),
        )
        out[at] = named_apart_from_mail(joined, (person, item))
        drop.add(i)
    return [item for i, item in enumerate(out) if i not in drop]


LISTING_ADAPTERS: dict[str, Parser] = {
    "handshake_jobs": handshake_jobs,
    "ccrf_search": ccrf_search,
}
