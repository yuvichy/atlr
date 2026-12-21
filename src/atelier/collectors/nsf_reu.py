"""Every active NSF REU Site, one opportunity each, from NSF's public Award API.

Sources compared on 2026-12-20: NSF's own REU search (``/funding/initiatives/reu/search``) is
disallowed in nsf.gov's robots.txt and ``etap.nsf.gov`` (the application portal) is ``Disallow: /``
for every robot, so neither is read. ``api.nsf.gov/services/v1/awards.json`` has no robots.txt
(404, so everything is allowed) and returns, per award, the title, host institution and city,
state, PI, start and end dates and the abstract. It has NO application deadline and no site
URL (the abstract usually names the program page, which is taken when present); no deadline is
invented, the item is simply undated.

``GET ...?keyword="REU Site"&expDateStart=<today>&rpp=25&offset=N`` lists the awards whose
text mentions an REU site and that have not expired (~720 on 2026-12-20, 29 pages). Only those whose
title names an REU site or "Research Experiences for Undergraduates" are kept (centres such as an
MRSEC merely mention REU), then those matching the ``[source.disciplines]`` keywords of the
registry entry; an award renewed under a new number is one site (the latest award wins).
Read through the polite ``Fetcher``, one page after another, at most MAX_PAGES.
"""

import json
import logging
import re
from dataclasses import replace
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from atelier.collectors.fetch import Fetcher
from atelier.collectors.public import Source
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    canonical_url,
    make_id,
    make_opportunity,
)
from atelier.netguard import public_url

log = logging.getLogger(__name__)

ABSTRACT_HITS = 2
MAX_PAGES = 40  # 25 awards a page; ~720 awards are 29 pages
AWARD_PAGE = "https://www.nsf.gov/awardsearch/show-award?AWD_ID="
ELIGIBILITY = "US citizens, nationals or permanent residents (NSF REU rule); apply to the site"
CITIZENSHIP = "US citizens or permanent residents"
_REU_TITLE = re.compile(
    r"\bREU[\s/-]*(?:RET\s*)?Sites?\b|^REU\b|Research Experiences? for Undergraduates",
    re.IGNORECASE,
)
_SUPPLEMENT = re.compile(r"^collaborative research", re.IGNORECASE)
_PREFIX = re.compile(
    r"^(?:(?:renewal|collaborative research|center|research infrastructure)\s*:\s*)+", re.IGNORECASE
)
_URL = re.compile(r"https?://[^\s)>\]\"',;]+")
_NOT_A_SITE_HOST = ("nsf.gov", "nsfetap.org", "doi.org")
_STIPEND = re.compile(r"\bstipends?\b", re.IGNORECASE)


def _is_site(title: str) -> bool:
    """An REU site's own award: the title names it. A "Collaborative Research: REU: ..." award is
    a supplement to a research grant, not a program to apply to."""
    return bool(_REU_TITLE.search(title)) and not (
        _SUPPLEMENT.match(title) and not re.search(r"\bsites?\b", title, re.IGNORECASE)
    )


def _tidy(name: str) -> str:
    """ "OHIO STATE UNIVERSITY, THE" -> "The Ohio State University"; mixed case is kept."""
    name = " ".join(name.split())
    if name.isupper():
        name = name.title()
    return f"The {name[:-5]}" if name.lower().endswith(", the") else name


def _site_url(abstract: str) -> str | None:
    """The program's own page when the abstract names one (not NSF, ETAP or a DOI)."""
    for found in _URL.findall(abstract):
        url: str = found.rstrip(".")
        host = (urlsplit(url).hostname or "").lower()
        ok = not any(host == h or host.endswith("." + h) for h in _NOT_A_SITE_HOST)
        if ok and public_url(url):
            return url
    return None


def _hits(words: tuple[str, ...], text: str) -> int:
    """How many of the keywords occur in ``text`` (case-insensitive, at a word start; keywords
    under four letters also at a word end, so "AI" is not "air")."""
    return sum(
        bool(re.search(rf"\b{re.escape(w)}{r'\b' if len(w) < 4 else ''}", text, re.IGNORECASE))
        for w in words
    )


def _matches(
    disciplines: tuple[tuple[str, tuple[str, ...]], ...], title: str, abstract: str
) -> list[str]:
    """The field tags of a site: one keyword in the title, or two different keywords of the field
    in the abstract (one stray word such as "computational" is not a discipline)."""
    return [
        field
        for field, words in disciplines
        if _hits(words, title) >= 1 or _hits(words, abstract) >= ABSTRACT_HITS
    ]


def _item(entry: dict[str, Any], source: Source, today: date) -> tuple[Opportunity, date] | None:
    award_id, raw_title, abstract = entry.get("id"), entry.get("title"), entry.get("abstractText")
    if not isinstance(award_id, str) or not isinstance(raw_title, str) or not _is_site(raw_title):
        return None
    abstract = abstract if isinstance(abstract, str) else ""
    title = " ".join(_PREFIX.sub("", raw_title).split())
    tags = _matches(source.disciplines, title, abstract)
    if source.disciplines and not tags:
        return None
    host = entry.get("awardeeName")
    organisation = _tidy(host) if isinstance(host, str) and host.strip() else "NSF"
    city, state = entry.get("awardeeCity"), entry.get("awardeeStateCode")
    place = ", ".join(
        p.title() if p.isupper() and len(p) > 2 else p
        for p in (city, state)
        if isinstance(p, str) and p
    )
    pi = entry.get("pdPIName")
    bits = [
        organisation,
        place or None,
        f"PI {pi}" if isinstance(pi, str) and pi else None,
        "NSF REU site: apply through the site's page or NSF ETAP",
    ]
    page = canonical_url(AWARD_PAGE + award_id)
    site = _site_url(abstract)
    item = make_opportunity(
        id=make_id(title, key_url=page),
        type=OppType.POSITION,
        title=title,
        today=today,
        source_urls=(canonical_url(site) if site else page,),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        fields=tuple(dict.fromkeys((*source.fields, *tags))),
        restrictions=(CITIZENSHIP,),
        paid=True if _STIPEND.search(abstract) else None,
        sources=(source.name,),
        general=source.general,
    )
    item = replace(
        item,
        opp_type="research_program",
        category="fellowship",
        organisation=organisation,
        description=" · ".join(b for b in bits if b),
        eligibility=ELIGIBILITY,
        first_year="unclear",
        apply_url=canonical_url(site) if site else None,
        apply_source="page" if site else None,
    )
    return item, _started(entry)


def _safe_item(
    entry: dict[str, Any], source: Source, today: date
) -> tuple[Opportunity, date] | None:
    """``_item``, or None when one award has a wrong-typed field (it must not cost the rest)."""
    try:
        return _item(entry, source, today)
    except (TypeError, AttributeError, ValueError, KeyError) as exc:
        log.warning("%s: skipped a malformed award: %s", source.name, exc)
        return None


def _started(entry: dict[str, Any]) -> date:
    text = entry.get("startDate")
    try:
        month, day, year = str(text).split("/")
        return date(int(year), int(month), int(day))
    except ValueError:
        return date.min


def parse_page(
    text: str, source: Source, today: date
) -> tuple[list[tuple[Opportunity, date]], int, int]:
    """One API response: the sites in it with their award start dates, how many awards it held
    and ``totalCount``. A response that is not the expected JSON (or carries a service error)
    raises SourceFailure."""
    try:
        response = json.loads(text)["response"]
        if "serviceNotification" in response:
            raise SourceFailure(f"{source.name}: {response['serviceNotification']}")
        awards = response.get("award", [])
        total = response["metadata"]["totalCount"] if awards else 0
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SourceFailure(f"{source.name}: not the NSF Award API JSON: {exc}") from exc
    if not isinstance(awards, list) or not isinstance(total, int):
        raise SourceFailure(f"{source.name}: not the NSF Award API JSON")
    rows = [r for e in awards if isinstance(e, dict) and (r := _safe_item(e, source, today))]
    return rows, len(awards), total


def dedupe(rows: list[tuple[Opportunity, date]]) -> list[Opportunity]:
    """A site renewed under a new award number is listed once: the latest-starting award wins."""
    best: dict[tuple[str, str | None], tuple[Opportunity, date]] = {}
    for item, started in rows:
        key = (" ".join(item.title.lower().split()), item.organisation)
        if key not in best or started > best[key][1]:
            best[key] = (item, started)
    return [i for i, _ in best.values()]


def nsf_reu_api(fetcher: Fetcher, source: Source, today: date) -> list[Opportunity]:
    """Every active REU site: pages of awards from offset 1 until ``totalCount`` is reached, an
    empty page or MAX_PAGES. A failure on the first page raises; a later one keeps what was read."""
    rows: list[tuple[Opportunity, date]] = []
    base = f"{source.url}&expDateStart={today:%m/%d/%Y}"
    offset = 1
    for page in range(1, MAX_PAGES + 1):
        try:
            text = fetcher.text(source.name, f"{base}&offset={offset}")
            found, count, total = parse_page(text, source, today)
        except SourceFailure as exc:
            if page == 1:
                raise
            log.warning(
                "%s: page %d failed, keeping %d sites: %s", source.name, page, len(rows), exc
            )
            break
        rows += found
        offset += count
        if count == 0 or offset > total:
            break
    return dedupe(rows)


API_PARSERS = {"nsf_reu_api": nsf_reu_api}
