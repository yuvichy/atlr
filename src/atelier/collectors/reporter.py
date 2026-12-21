"""NIH RePORTER collector: UChicago principal investigators with recent NIH projects.

A public roster of medical-school people that does not depend on any faculty directory (the
BSD directory feed is robots-disallowed). It only ADDS people: unfunded faculty are missing,
so the directories stay the primary list wherever they can be read.

Endpoint (docs https://api.reporter.nih.gov/ checked 2026-12-19: public, no key, no robots.txt
(404); asks for at most one request per second and big jobs outside weekday business hours):
``POST https://api.reporter.nih.gov/v2/projects/search`` with
``criteria.org_names_exact_match`` (the plain ``org_names`` filter is fuzzy and returns
University of Illinois at Chicago and Loyola), ``criteria.fiscal_years`` (the current and the
previous US fiscal year, which begins on 1 October), ``limit`` 100 (the maximum is 500; small pages are kinder) and
``offset``. Response ``{"meta": {"total"}, "results": [...]}``. Requests carry only the
organisation and years plus the generic User-Agent.

Rules: one LAB record per RePORTER PI profile (the name is the dedupe key; people are folded
with ``normalized_name``). Only projects whose organisation is the University of Chicago count (name, UEI or DUNS), and
a PI is kept only as the contact PI of such a project or with a RePORTER title: untitled
non-contact PIs of multi-PI projects are usually collaborators at other institutions.
Trainees are left out: fellowship projects (activity code F) and a
PI whose RePORTER title says student, candidate, postdoc or fellow. ``departments`` is
RePORTER's department field in title case, ``fields`` the most frequent project terms,
``source_urls`` the RePORTER project pages. Projects are grants, not papers: each project
still running (``project_end_date`` on or after today) becomes an NIH ``Grant`` in
``extras.grants`` with its end date, amount and latest fiscal year, and ``recent_works`` stays
empty (a project title listed as a "recent paper" misled the page and the research signal).
"""

import json
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

import httpx

from atelier.collectors.faculty import normalized_name
from atelier.enrich.grants import _dollars
from atelier.models import (
    Enrichment,
    Grant,
    Opportunity,
    OppType,
    SourceFailure,
    make_id,
    make_opportunity,
)
from atelier.netguard import pinned_transport
from atelier.tls import ssl_context

URL = "https://api.reporter.nih.gov/v2/projects/search"
USER_AGENT = "research-atelier/0.1"
SOURCE = "NIH RePORTER"
# Spellings of the university in the ``org_name`` field. RePORTER currently uses only the
# first (measured 2026-12-19: the others return zero projects); an extra exact name is free.
ORG_NAMES: tuple[str, ...] = (
    "UNIVERSITY OF CHICAGO",
    "UNIVERSITY OF CHICAGO MEDICAL CENTER",
    "THE UNIVERSITY OF CHICAGO",
)
UCHICAGO_UEI = "ZUE9HKT2CLC9"  # as RePORTER lists them (org_ueis / org_duns), measured 2026-12-21
UCHICAGO_DUNS = "005421136"
FISCAL_YEARS = 2
PAGE = 100  # small pages: RePORTER asks big jobs to be gentle (one request a second)
MAX_PAGES = 40  # 4,000 projects; the API refuses offsets past 14,999
MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # decoded body cap per response
MAX_TOTAL_BYTES = 40 * 1024 * 1024  # and for the whole run
DELAY = 1.0
MAX_TERMS = 6
MAX_TITLES = 5
_FIELDS = [
    "ProjectNum",
    "FiscalYear",
    "ProjectTitle",
    "Organization",
    "PrincipalInvestigators",
    "ProjectDetailUrl",
    "PrefTerms",
    "ProjectEndDate",
    "AwardAmount",
]
_DETAIL = "https://reporter.nih.gov/project-details/"
_TRAINEE = re.compile(r"student|candidate|post\s?-?doc|fellow|trainee|resident", re.IGNORECASE)
_GENERIC_TERMS = frozenset(
    {"award", "clinical", "data", "development", "ensure", "chicago", "research", "collaborations"}
)


def fiscal_year(today: date) -> int:
    """The US federal fiscal year containing ``today`` (it starts on 1 October)."""
    return today.year + (1 if today.month >= 10 else 0)


def make_client(*, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """HTTP client with a generic User-Agent and no personal details. Connections go through
    the project's pinned transport (public addresses only, as for every other collector); the
    API does not redirect, so redirects are not followed."""
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=60.0,
        follow_redirects=False,
        verify=ssl_context(),
        transport=transport or pinned_transport(verify=ssl_context()),
    )


def _fail(msg: str) -> SourceFailure:
    return SourceFailure(f"NIH RePORTER: {msg}")


def _read_capped(resp: httpx.Response, budget: list[int]) -> bytes:
    """The decoded body, refused when it exceeds ``MAX_RESPONSE_BYTES`` or would take the
    run's total (``budget``, bytes still allowed, updated in place) past ``MAX_TOTAL_BYTES``."""
    declared = resp.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
        raise _fail(f"response larger than {MAX_RESPONSE_BYTES} bytes")
    body = bytearray()
    for chunk in resp.iter_bytes():  # decoded, so a compression bomb is capped too
        body += chunk
        if len(body) > MAX_RESPONSE_BYTES:
            raise _fail(f"response larger than {MAX_RESPONSE_BYTES} bytes")
    if len(body) > budget[0]:
        raise _fail(f"more than {MAX_TOTAL_BYTES} bytes in total")
    budget[0] -= len(body)
    return bytes(body)


def _page(client: httpx.Client, years: list[int], offset: int, budget: list[int]) -> dict[str, Any]:
    payload = {
        "criteria": {"org_names_exact_match": list(ORG_NAMES), "fiscal_years": years},
        "include_fields": _FIELDS,
        "offset": offset,
        "limit": PAGE,
    }
    failure: SourceFailure
    try:
        with client.stream("POST", URL, json=payload) as resp:
            if resp.status_code != 200:
                raise httpx.HTTPStatusError("status", request=resp.request, response=resp)
            raw = _read_capped(resp, budget)
        body = json.loads(raw)
    except httpx.HTTPStatusError as exc:
        failure = _fail(f"HTTP {exc.response.status_code}")
    except httpx.HTTPError as exc:
        failure = _fail(f"request failed ({type(exc).__name__})")
    except ValueError:
        failure = _fail("invalid JSON")
    else:
        if isinstance(body, dict):
            return body
        failure = _fail("malformed response: body is not an object")
    raise failure


@dataclass(frozen=True)
class _Project:
    year: int
    title: str
    url: str
    end: date | None
    amount: int | None


@dataclass
class _Person:
    name: str
    profile_id: int
    lead: bool = False  # contact PI, or RePORTER gives a title, on a UChicago project
    departments: Counter[str] = field(default_factory=Counter)
    terms: Counter[str] = field(default_factory=Counter)
    projects: dict[str, _Project] = field(default_factory=dict)  # by project number


def _display(full_name: str) -> str:
    name = " ".join(full_name.split())
    return name.title() if name.isupper() else name


def _dept(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = " ".join(value.split()).title().replace(" & ", " and ")
    return text.replace("/", " / ")


def _terms(value: object) -> list[str]:
    if not isinstance(value, str):
        return []
    found = (t.strip() for t in value.split(";"))
    return [t for t in found if t and t.casefold() not in _GENERIC_TERMS]


def _trainee(project_num: str, title: object) -> bool:
    return project_num.lstrip("0123456789")[:1] == "F" or (
        isinstance(title, str) and bool(_TRAINEE.search(title))
    )


def _uchicago(org: dict[str, Any]) -> bool:
    """The project's organisation is the University of Chicago: its name is one of
    ``ORG_NAMES``, or its UEI or DUNS is the university's."""
    name = org.get("org_name")
    if isinstance(name, str) and " ".join(name.upper().split()) in ORG_NAMES:
        return True
    return bool(
        {*_ids(org.get("org_ueis")), *_ids(org.get("org_duns"))} & {UCHICAGO_UEI, UCHICAGO_DUNS}
    )


def _end(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _ids(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _add(people: dict[int, _Person], raw: object) -> bool:
    """Add one project record; False when it is unusable (counted by the caller)."""
    if not isinstance(raw, dict):
        return False
    num, title, url = (
        raw.get("project_num"),
        raw.get("project_title"),
        raw.get("project_detail_url"),
    )
    year, pis = raw.get("fiscal_year"), raw.get("principal_investigators")
    org = raw.get("organization")
    if not (
        isinstance(num, str)
        and isinstance(title, str)
        and isinstance(url, str)
        and url.startswith(_DETAIL)
        and isinstance(year, int)
        and isinstance(pis, list)
        and isinstance(org, dict)
    ):
        return False
    if not _uchicago(org):
        return True  # a project of another institution: no grant, no person
    dept = _dept(org.get("dept_type"))
    terms = _terms(raw.get("pref_terms"))
    project = _Project(
        year,
        " ".join(title.split()),
        url,
        _end(raw.get("project_end_date")),
        _dollars(raw.get("award_amount")),
    )
    for pi in pis:
        if not isinstance(pi, dict):
            continue
        pid, full = pi.get("profile_id"), pi.get("full_name")
        if not isinstance(pid, int) or not isinstance(full, str) or not normalized_name(full):
            continue
        if _trainee(num, pi.get("title")):
            continue
        person = people.setdefault(pid, _Person(_display(full), pid))
        person.lead = person.lead or pi.get("is_contact_pi") is True or bool(pi.get("title"))
        if dept:
            person.departments[dept] += 1
        person.terms.update(terms)
        old = person.projects.get(num)
        if old is None or year > old.year:
            person.projects[num] = project
    return True


COMMON_SHARE = 0.05  # a term on more than this share of people is boilerplate ("Address")
MIN_PEOPLE_FOR_COMMON = 50


def _top_terms(person: _Person, frequency: Counter[str], total: int) -> tuple[str, ...]:
    """The person's most telling terms: boilerplate on more than ``COMMON_SHARE`` of all people
    is dropped (once there are enough people to tell), then most repeated across their own
    projects, then rarest overall."""
    terms = person.terms
    if total >= MIN_PEOPLE_FOR_COMMON:
        terms = Counter({t: n for t, n in terms.items() if frequency[t] <= COMMON_SHARE * total})
    ranked = sorted(terms, key=lambda t: (-terms[t], frequency[t], t))
    return tuple(ranked[:MAX_TERMS])


def _grants(projects: list[_Project], today: date) -> tuple[Grant, ...]:
    """The projects still running on ``today`` as NIH grants (newest fiscal year first, one
    per title)."""
    out: dict[str, Grant] = {}
    for p in projects:
        if p.end is not None and p.end >= today and p.title not in out:
            out[p.title] = Grant("NIH", p.title, p.amount, p.end, p.url, p.year)
    return tuple(out.values())[:MAX_TITLES]


def _opportunity(person: _Person, today: date, frequency: Counter[str], total: int) -> Opportunity:
    projects = sorted(person.projects.values(), key=lambda p: (-p.year, p.title))
    depts = tuple(d for d, _ in person.departments.most_common(1))
    item = make_opportunity(
        type=OppType.LAB,
        title=person.name,
        today=today,
        id=make_id("", key_url=f"https://reporter.nih.gov/person/{person.profile_id}"),
        source_urls=tuple(dict.fromkeys(p.url for p in projects[:MAX_TITLES])),
        fields=_top_terms(person, frequency, total),
        sources=(SOURCE,),
        origin="reporter",
    )
    grants = _grants(projects, today)
    return replace(item, departments=depts, extras=Enrichment(grants=grants) if grants else None)


def collect_reporter(
    client: httpx.Client,
    today: date,
    *,
    warnings: list[str],
    sleep: Callable[[float], None] = time.sleep,
    delay: float = DELAY,
) -> list[Opportunity]:
    """One LAB record per UChicago PI with a project in the current or previous fiscal year,
    ordered by name. The first page failing raises ``SourceFailure``; a later failure keeps
    the earlier pages and warns."""
    this = fiscal_year(today)
    years = list(range(this - FISCAL_YEARS + 1, this + 1))
    people: dict[int, _Person] = {}
    bad = 0
    total = 0
    budget = [MAX_TOTAL_BYTES]
    for n in range(MAX_PAGES):
        if n:
            sleep(delay)
        try:
            body = _page(client, years, n * PAGE, budget)
        except SourceFailure as exc:
            if n == 0:
                raise
            warnings.append(f"{exc}; stopped after {n * PAGE} projects")
            break
        results = body.get("results")
        meta = body.get("meta")
        if not isinstance(results, list) or not isinstance(meta, dict):
            if n == 0:
                raise _fail("malformed response: no results list")
            warnings.append(f"{SOURCE}: malformed page {n + 1}; stopped")
            break
        bad += sum(not _add(people, r) for r in results)
        found = meta.get("total")
        total = found if isinstance(found, int) else 0
        if (n + 1) * PAGE >= total:
            break
    else:
        warnings.append(f"{SOURCE}: truncated at {MAX_PAGES * PAGE} of {total} projects")
    if bad:
        warnings.append(f"{SOURCE}: skipped {bad} unusable project record{'s' if bad > 1 else ''}")
    # A multi-PI project lists collaborators from other institutions as non-contact PIs
    # (RePORTER gives no per-PI organisation): without a lead role or a title they are not
    # shown as UChicago people.
    ordered = sorted((p for p in people.values() if p.lead), key=lambda p: normalized_name(p.name))
    frequency = Counter(t for p in ordered for t in p.terms)
    return [_opportunity(p, today, frequency, len(ordered)) for p in ordered]


def by_department(items: Sequence[Opportunity]) -> Counter[str]:
    """People per department (for the run's coverage note)."""
    return Counter(d for i in items for d in i.departments)
