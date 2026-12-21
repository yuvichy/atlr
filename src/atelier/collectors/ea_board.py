"""The EA Opportunities Board (effectivealtruism.org/opportunities), from the JSON its page loads.

The board used to be an Airtable-backed Pory site (ea-internships.pory.app); that address now
redirects to ``www.effectivealtruism.org/opportunities``, a Next.js page that reads one JSON
list, ``GET /api/opportunities`` (about 1,100 live opportunities, 2 MB, no paging). Checked
2026-12-21: robots.txt of effectivealtruism.org is ``Disallow:`` empty for every robot and the
site publishes no terms against reading it. Read once through the polite ``Fetcher``.

Kept: every fellowship, internship, funding call, event, course, contest, volunteering, advising
and independent-project listing, plus jobs only when they are tagged "Entry-level" or titled
like an internship, fellowship, research assistant or trainee. Dropped: listings whose
``education`` is set and names neither an undergraduate degree nor high school, and listings
whose ``applicationDeadline`` has passed. ``applicationDeadline`` (an ISO date, set on ~15% of
the listings) is the deadline and REAL; listings without one are undated. Items with the same
apply link as another listing (or as the 80,000 Hours board) share one id.
"""

import json
import logging
import re
from dataclasses import replace
from datetime import date
from typing import Any

from atelier.collectors.boards import clean_url, plain
from atelier.collectors.eighty_k import AREA_FIELDS, SKILL_FIELDS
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

PROGRAM_TYPES = frozenset(
    {
        "Fellowship",
        "Internship",
        "Funding",
        "Event",
        "Course",
        "Contest",
        "Volunteer",
        "Advising",
        "Independent project",
    }
)
_OPP_TYPE = {
    "Internship": "internship",
    "Fellowship": "fellowship",
    "Funding": "grant",
    "Course": "course",
    "Contest": "competition",
}
_TITLE = re.compile(
    r"\b(?:intern(?:ship)?s?|fellow(?:ship)?s?|research assistant|trainee|apprentice(?:ship)?|"
    r"scholar(?:ship)?s?|early[- ]career|student)\b",
    re.IGNORECASE,
)
_CONFERENCE = re.compile(r"\b(?:conference|summit|EAG\w*|EA Global)\b", re.IGNORECASE)
STUDENT_EDUCATION = ("Undergraduate degree", "High school")


def _strings(raw: object) -> tuple[str, ...]:
    return tuple(s for s in raw if isinstance(s, str)) if isinstance(raw, list) else ()


def relevant(entry: dict[str, Any]) -> bool:
    """Whether a listing suits an undergraduate (see the module docstring)."""
    education = _strings(entry.get("education"))
    if education and not any(e in education for e in STUDENT_EDUCATION):
        return False
    types = set(_strings(entry.get("opportunityTypes")))
    title = entry.get("title")
    return bool(
        types & PROGRAM_TYPES
        or "Entry-level" in _strings(entry.get("experience"))
        or (isinstance(title, str) and _TITLE.search(title))
    )


def _deadline(raw: object) -> date | None:
    try:
        return date.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


def _kind(types: tuple[str, ...], title: str) -> tuple[OppType, str]:
    if "Event" in types and not (set(types) & {"Fellowship", "Internship", "Funding"}):
        return OppType.EVENT, "conference_travel" if _CONFERENCE.search(title) else "other"
    kind = OppType.FUNDING if "Funding" in types else OppType.POSITION
    for t in types:
        if t in _OPP_TYPE:
            return kind, _OPP_TYPE[t]
    return kind, "internship" if re.search(r"\bintern", title, re.IGNORECASE) else "other"


def _item(entry: dict[str, Any], source: Source, today: date) -> Opportunity | None:
    title, link = entry.get("title"), entry.get("applicationLink")
    url = clean_url(link) if isinstance(link, str) else None
    if not isinstance(title, str) or not title.strip() or url is None or not relevant(entry):
        return None
    deadline = _deadline(entry.get("applicationDeadline"))
    if deadline is not None and deadline < today:
        return None
    types = _strings(entry.get("opportunityTypes"))
    kind, opp_type = _kind(types, title)
    areas = _strings(entry.get("causeAreasBucketed")) or _strings(entry.get("causeAreas"))
    tags = [f for a in areas for f in AREA_FIELDS.get(a, (a.lower(),))]
    tags += [SKILL_FIELDS[s] for s in _strings(entry.get("skillSet")) if s in SKILL_FIELDS]
    orgs = _strings(entry.get("organization"))
    org = orgs[0] if orgs else None
    where = entry.get("location")
    where = where.strip() if isinstance(where, str) and where.strip() else None
    salary = entry.get("salaryOriginal")
    salary = salary.strip() if isinstance(salary, str) and salary.strip() else None
    levels = ", ".join(_strings(entry.get("experience")))
    bits = [
        org,
        where,
        ", ".join(types) or None,
        salary,
        plain(entry.get("description"), 200) or None,
    ]
    item = make_opportunity(
        id=make_id(title.strip(), key_url=url),
        type=kind,
        title=title.strip(),
        today=today,
        source_urls=(url,),
        deadline=deadline,
        deadline_kind=DeadlineKind.REAL if deadline else DeadlineKind.NONE,
        evidence_quote=f"Application deadline {deadline.isoformat()} (EA Opportunities Board)"
        if deadline
        else None,
        fields=tuple(dict.fromkeys((*source.fields, *tags))),
        paid=True if salary and "Volunteer" not in types else None,
        sources=(source.name,),
        general=source.general,
    )
    return replace(
        item,
        opp_type=opp_type,
        category="ai_safety" if "AI safety & policy" in areas else None,
        organisation=org,
        description=" · ".join(b for b in bits if b) or None,
        eligibility=f"Experience asked: {levels}" if levels else None,
        first_year="unclear",
        apply_url=url,
        apply_source="page",
    )


def parse_listing(text: str, source: Source, today: date) -> list[Opportunity]:
    """The board's JSON list as opportunities, one per distinct apply link. Anything but a JSON
    list raises SourceFailure."""
    try:
        entries = json.loads(text)
    except ValueError as exc:
        raise SourceFailure(f"{source.name}: not JSON: {exc}") from exc
    if not isinstance(entries, list):
        raise SourceFailure(f"{source.name}: not the board's JSON list")
    found: dict[str, Opportunity] = {}
    for entry in entries:
        if isinstance(entry, dict) and (item := _item(entry, source, today)):
            found.setdefault(item.id, item)
    return list(found.values())


def ea_board_api(fetcher: Fetcher, source: Source, today: date) -> list[Opportunity]:
    """Every relevant listing of the board (one request)."""
    return parse_listing(fetcher.text(source.name, source.url), source, today)


API_PARSERS = {"ea_board_api": ea_board_api}
