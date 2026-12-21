"""The 80,000 Hours job board (jobs.80000hours.org), read through the search API its page calls.

Checked 2026-12-21: robots.txt of jobs.80000hours.org is ``Disallow:`` empty for every robot and
80000hours.org's terms of use say nothing about reading the board by program (they only note
that the board's links lead to third-party sites). The board has no RSS or sitemap feed
(``/rss.xml`` and ``/feed`` are 404). Its page is a Nuxt app that searches an Algolia index
straight from the browser; the page's own config (``window.__NUXT__.config``) names the
application, the public search-only key and the index. So the adapter reads the board page
once for that config (nothing is hard-coded, a rotated key is picked up) and then pages through
``GET https://<app>-dsn.algolia.net/1/indexes/<index>`` (robots.txt of that host: 404, nothing
disallowed), 200 hits a page, at most MAX_PAGES (~1,000 live postings, 5 pages), through the
polite ``Fetcher``.

Kept (for a first-year student, so no one-line filter hides a program): internships,
fellowships, courses, funding and volunteering; career-development roles; anything tagged
"Entry-level" or titled like an internship, fellowship, research assistant or trainee. Dropped:
postings that need a Master's or doctorate (the board's own ``tags_degree_required`` without
"Undergraduate degree or less") and postings already closed. ``closes_at`` is the board's own
closing date, so it is a REAL deadline; a posting without one is undated.
"""

import json
import logging
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote

from atelier.collectors.boards import clean_url, plain
from atelier.collectors.fetch import Fetcher
from atelier.collectors.public import Source
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    make_id,
    make_opportunity,
)

log = logging.getLogger(__name__)

MAX_PAGES = 10  # 200 hits a page; ~1,000 live postings are 5 pages
PER_PAGE = 200
ATTRIBUTES = (
    "title,company_name,company_url,url_external,closes_at,evergreen,salary,tags_role_type,"
    "tags_area,tags_skill,tags_exp_required,tags_degree_required,tags_location_80k,"
    "tags_location_type,career_development_role,description_short,post_pk"
)
_CONFIG = {
    "app": re.compile(r'algoliaApplicationId:"([A-Z0-9]{6,16})"'),
    "key": re.compile(r'algoliaApiKey:"([0-9a-f]{32})"'),
    "index": re.compile(r'algoliaJobsIndex:"([a-z0-9_]{1,40})"'),
}
PROGRAM_ROLES = frozenset({"Internship", "Fellowship", "Course", "Funding", "Volunteering"})
_TITLE = re.compile(
    r"\b(?:intern(?:ship)?s?|fellow(?:ship)?s?|research assistant|trainee|apprentice(?:ship)?|"
    r"scholar(?:ship)?s?|early[- ]career|graduate program(?:me)?|student)\b",
    re.IGNORECASE,
)
_OPP_TYPE = {
    "Internship": "internship",
    "Fellowship": "fellowship",
    "Course": "course",
    "Funding": "grant",
}
AREA_FIELDS = {
    "AI safety & policy": ("AI safety", "AI governance"),
    "Biosecurity & pandemic preparedness": ("biosecurity",),
    "Other policy-focused": ("policy",),
    "Technical": ("technical",),
    "Nuclear security": ("nuclear security",),
    "Macrostrategy": ("global priorities",),
}
SKILL_FIELDS = {
    "Research": "research",
    "Software engineering": "computer science",
    "Policy": "policy",
    "Data": "data science",
}
UNDERGRAD = "Undergraduate degree or less"


def _strings(raw: object) -> tuple[str, ...]:
    return tuple(s for s in raw if isinstance(s, str)) if isinstance(raw, list) else ()


def board_config(page: str) -> tuple[str, str, str]:
    """(application id, search key, jobs index) from the board page's config; SourceFailure
    when the page does not carry them."""
    app, key, index = (_CONFIG[k].search(page) for k in ("app", "key", "index"))
    if app is None or key is None or index is None:
        raise SourceFailure("80,000 Hours: the board page no longer names its search index")
    return app.group(1), key.group(1), index.group(1)


def search_url(app: str, key: str, index: str, page: int) -> str:
    return (
        f"https://{app}-dsn.algolia.net/1/indexes/{index}?x-algolia-application-id={app}"
        f"&x-algolia-api-key={key}&hitsPerPage={PER_PAGE}&page={page}&query="
        f"&attributesToRetrieve={quote(ATTRIBUTES, safe=',_')}"
        "&attributesToHighlight=&attributesToSnippet="
    )


def relevant(hit: dict[str, Any]) -> bool:
    """Whether a posting suits an undergraduate (see the module docstring)."""
    degrees = _strings(hit.get("tags_degree_required"))
    if degrees and UNDERGRAD not in degrees:
        return False
    roles = set(_strings(hit.get("tags_role_type")))
    title = hit.get("title")
    return bool(
        roles & PROGRAM_ROLES
        or hit.get("career_development_role") is True
        or "Entry-level" in _strings(hit.get("tags_exp_required"))
        or (isinstance(title, str) and _TITLE.search(title))
    )


def _opp_type(roles: tuple[str, ...], title: str) -> str:
    for role in roles:
        if role in _OPP_TYPE:
            return _OPP_TYPE[role]
    return "internship" if re.search(r"\bintern", title, re.IGNORECASE) else "other"


def _paid(salary: str | None, roles: tuple[str, ...]) -> bool | None:
    """False for the board's "Unpaid", True for any other stated salary or stipend (not for
    volunteering), else None."""
    if salary is None:
        return None
    if salary.lower().startswith("unpaid"):
        return False
    return None if "Volunteering" in roles else True


def _closes(raw: object) -> date | None:
    if not isinstance(raw, int | float) or isinstance(raw, bool):
        return None
    try:
        return datetime.fromtimestamp(raw, UTC).date()
    except (OverflowError, OSError, ValueError):
        return None


def _item(hit: dict[str, Any], source: Source, today: date) -> Opportunity | None:
    title, link = hit.get("title"), hit.get("url_external")
    url = clean_url(link) if isinstance(link, str) else None
    if not isinstance(title, str) or not title.strip() or url is None:
        return None
    closes = _closes(hit.get("closes_at"))
    if hit.get("evergreen") is True:
        closes = None
    if closes is not None and closes < today:
        return None
    if not relevant(hit):
        return None
    roles = _strings(hit.get("tags_role_type"))
    areas = _strings(hit.get("tags_area"))
    tags = [f for a in areas for f in AREA_FIELDS.get(a, (a.lower(),))]
    tags += [SKILL_FIELDS[s] for s in _strings(hit.get("tags_skill")) if s in SKILL_FIELDS]
    company = hit.get("company_name")
    company = company.strip() if isinstance(company, str) and company.strip() else None
    where = next(iter(_strings(hit.get("tags_location_80k"))), "")
    salary = hit.get("salary")
    salary = salary.strip() if isinstance(salary, str) and salary.strip() else None
    summary = plain(hit.get("description_short"), 200)
    levels = ", ".join(_strings(hit.get("tags_exp_required")))
    bits = [company, where or None, salary, summary or None]
    item = make_opportunity(
        id=make_id(title.strip(), key_url=url),
        type=OppType.FUNDING if "Funding" in roles else OppType.POSITION,
        title=title.strip(),
        today=today,
        source_urls=(url,),
        deadline=closes,
        deadline_kind=DeadlineKind.REAL if closes else DeadlineKind.NONE,
        evidence_quote=f"Closes {closes.isoformat()} (80,000 Hours job board)" if closes else None,
        fields=tuple(dict.fromkeys((*source.fields, *tags))),
        paid=_paid(salary, roles),
        sources=(source.name,),
        general=source.general,
    )
    return replace(
        item,
        opp_type=_opp_type(roles, title),
        category="ai_safety" if "AI safety & policy" in areas else None,
        organisation=company,
        description=" · ".join(b for b in bits if b) or None,
        eligibility=f"Experience asked: {levels}" if levels else None,
        first_year="unclear",
        apply_url=url,
        apply_source="page",
    )


def parse_page(text: str, source: Source, today: date) -> tuple[list[Opportunity], int]:
    """One search response: the kept postings and ``nbPages``. Anything but the expected JSON
    raises SourceFailure."""
    try:
        data = json.loads(text)
        hits, pages = data["hits"], data["nbPages"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceFailure(f"{source.name}: not the board's search JSON: {exc}") from exc
    if not isinstance(hits, list) or not isinstance(pages, int):
        raise SourceFailure(f"{source.name}: not the board's search JSON")
    return [i for h in hits if isinstance(h, dict) and (i := _item(h, source, today))], pages


def board_api(fetcher: Fetcher, source: Source, today: date) -> list[Opportunity]:
    """Every relevant posting of the board, page by page (at most MAX_PAGES). A failure on the
    first page raises; a later one keeps what was read."""
    app, key, index = board_config(fetcher.text(source.name, source.url))
    found: dict[str, Opportunity] = {}
    pages = 1
    page = 0
    while page < min(pages, MAX_PAGES):
        try:
            items, pages = parse_page(
                fetcher.text(source.name, search_url(app, key, index, page)), source, today
            )
        except SourceFailure as exc:
            if page == 0:
                raise
            log.warning(
                "%s: page %d failed, keeping %d read: %s", source.name, page, len(found), exc
            )
            break
        for item in items:
            found.setdefault(item.id, item)
        page += 1
    return list(found.values())


API_PARSERS = {"eighty_k_api": board_api}
