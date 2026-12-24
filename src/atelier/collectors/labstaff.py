"""Argonne and Fermilab research staff, from the OpenAlex API (their own sites sit behind a
Cloudflare check, so the staff pages are not read).

The aim is people a student could do research with, not everyone who appears on a paper:

* one query per lab and interest topic: works since ``since_years`` that list the lab's
  OpenAlex institution and match the topic (the request of ``openalex.collect_labs`` with the
  lab's institution; no ``mailto``, generic User-Agent);
* **big collaborations are ignored**: a work with more than ``MAX_TEAM`` authors (or whose
  author list OpenAlex truncated) never counts, so CMS/DUNE/ATLAS-style papers add neither
  works nor topics;
* a **qualifying work** is a small-team work (at most ``MAX_TEAM`` authors) on which the person
  is first or last author, or the team has at most ``SMALL_TEAM`` authors; a person needs
  ``DEFAULT_MIN_WORKS`` of them, and the topics come only from those works;
* ranking: UChicago-joint people first (OpenAlex lists UChicago on one of their fetched works
  or as a last known institution: they can formally supervise a UChicago undergraduate), then
  PI-like people (at least ``PI_YEARS`` active publication years and a last-author work), then
  more last-author works, more qualifying works, a later latest work. At most ``DEFAULT_CAP``
  are kept; fewer is fine (quality over count).

Institution ids were resolved from ``GET /institutions?search=`` on 2026-12-19:
"Argonne National Laboratory" I1282105669 and "Fermi National Accelerator Laboratory"
I1314696892 (the main records; the Advanced Photon Source and Fermilab Accelerator Complex
records are not queried).

People are LAB items (``origin="openalex"``, ``departments`` = the lab's short name plus
``JOINT_DEPARTMENT`` for joint people, source ``OpenAlex lab staff: <lab>``) keyed by their
OpenAlex author URL. Staff without a joint appointment are not UChicago faculty: the faculty
check leaves them alone and ``appointments`` marks them "elsewhere"; joint people stay core with
an "<lab> joint appointment" note. A joint person with the same name as a directory person
(shared work title or joint evidence) is merged into that person by ``merge_lab_staff``.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, NamedTuple

import httpx

from atelier.collectors.faculty import normalized_name
from atelier.collectors.openalex import (
    MAX_PAGES,
    MAX_RECENT_WORKS,
    UCHICAGO_INSTITUTION_IDS,
    _author_records,
    _RateLimited,
    _since,
    _text,
    _works,
)
from atelier.models import (
    Opportunity,
    OppType,
    SourceFailure,
    make_opportunity,
    named_apart_from_mail,
)
from atelier.normalize import RECENT_WORKS_CAP

SOURCE_PREFIX = "OpenAlex lab staff: "
DEFAULT_CAP = 150
DEFAULT_MIN_WORKS = 2
DEFAULT_SINCE_YEARS = 3
MAX_TEAM = 30
SMALL_TEAM = 10
PI_YEARS = 5
JOINT_DEPARTMENT = "UChicago joint"
_URL = "https://openalex.org/"
_SELECT = "id,display_name,publication_date,is_authors_truncated,authorships"


@dataclass(frozen=True)
class StaffLab:
    name: str
    label: str  # short name, stored as the person's department
    institution_id: str


ARGONNE = StaffLab("Argonne National Laboratory", "Argonne", "I1282105669")
FERMILAB = StaffLab("Fermi National Accelerator Laboratory", "Fermilab", "I1314696892")
STAFF_LABS = (ARGONNE, FERMILAB)


def staff_source(lab: StaffLab) -> str:
    """The source name a lab's staff carry in ``Opportunity.sources``."""
    return f"{SOURCE_PREFIX}{lab.name}"


def is_lab_staff(item: Opportunity) -> bool:
    """A person known only from a national-lab staff query (not a UChicago directory person)."""
    return bool(item.sources) and all(s.startswith(SOURCE_PREFIX) for s in item.sources)


class _Staff:
    def __init__(self, url: str, name: str) -> None:
        self.url = url
        self.name = name
        self.labs: list[StaffLab] = []
        self.fields: list[str] = []
        self.works: dict[str, tuple[str, str]] = {}  # qualifying work id -> (date, title)
        self.first = 0
        self.last = 0
        self.small = 0  # qualifying works on a team of at most SMALL_TEAM
        self.joint = False
        self.active_years = 0

    @property
    def pi_like(self) -> bool:
        return self.active_years >= PI_YEARS and self.last > 0

    @property
    def latest(self) -> str:
        return max((d for d, _ in self.works.values()), default="")


class _Hit(NamedTuple):
    url: str
    name: str
    work: str
    date: str
    title: str
    position: str
    team: int
    big: bool
    also_uchicago: bool


def _ids(institutions: object) -> set[str] | None:
    if not isinstance(institutions, list):
        return None
    found = {i.get("id") for i in institutions if isinstance(i, dict)}
    return {v.removeprefix(_URL) for v in found if isinstance(v, str)}


def _scan(works: list[Any], lab: StaffLab) -> tuple[list[_Hit], int, int]:
    """The lab's authorships on the works, plus how many works and authorships were skipped
    as malformed."""
    hits: list[_Hit] = []
    bad_works = bad_ships = 0
    ours = set(UCHICAGO_INSTITUTION_IDS)
    for item in works:
        work = item if isinstance(item, dict) else {}
        wid, title = _text(work, "id"), _text(work, "display_name")
        ships = work.get("authorships")
        if wid is None or title is None or not isinstance(ships, list):
            bad_works += 1
            continue
        when = _text(work, "publication_date") or ""
        big = len(ships) > MAX_TEAM or work.get("is_authors_truncated") is True
        for ship in ships:
            ship = ship if isinstance(ship, dict) else {}
            insts = _ids(ship.get("institutions"))
            person = ship.get("author")
            if insts is None or not isinstance(person, dict):
                bad_ships += 1
                continue
            if lab.institution_id not in insts:
                continue
            url, name = _text(person, "id"), _text(person, "display_name")
            if url is None or name is None:
                bad_ships += 1
                continue
            position = _text(ship, "author_position") or "middle"
            hits.append(
                _Hit(url, name, wid, when, title, position, len(ships), big, bool(insts & ours))
            )
    return hits, bad_works, bad_ships


def collect_lab_staff(
    client: httpx.Client,
    labs: tuple[StaffLab, ...],
    topics: tuple[str, ...],
    today: date,
    *,
    warnings: list[str],
    failed: list[str] | None = None,
    joint: set[str] | None = None,
    evidence: dict[str, str] | None = None,
    since_years: int = DEFAULT_SINCE_YEARS,
    min_works: int = DEFAULT_MIN_WORKS,
    cap: int = DEFAULT_CAP,
    max_pages: int = MAX_PAGES,
) -> list[Opportunity]:
    """Staff of ``labs`` with at least ``min_works`` qualifying works on ``topics`` since
    ``since_years`` years ago (see the module docstring), at most ``cap`` people, best first.

    A lab or topic that fails is reported in ``warnings`` and the lab's source name goes to
    ``failed`` (its people are then carried, not dropped); the others continue. After HTTP 429
    no further request is sent and the remaining labs are reported failed. ``joint`` (when
    given) receives the author URLs with a UChicago affiliation (a fetched work or a last
    known institution); ``evidence`` (when given) receives one line per kept person saying why
    they passed.
    """
    if since_years < 1:
        raise ValueError(f"since_years must be at least 1, got {since_years}")
    if not topics:
        warnings.append("OpenAlex lab staff: no openalex_topics configured; no staff collected")
        return []
    since = _since(today, since_years)
    people: dict[str, _Staff] = {}
    uchicago_seen: set[str] = set()
    limited = False
    for lab in labs:
        if limited:
            _fail_lab(lab, "skipped after HTTP 429", warnings, failed)
            continue
        lab_failed = False
        for topic in topics:
            local: list[str] = []
            try:
                works, complete, limited = _works(
                    client, topic, since, local, max_pages, (lab.institution_id,), _SELECT
                )
            except SourceFailure as exc:
                local.append(f"topic '{topic}' failed: {exc}")
                complete, works = False, []
                limited = isinstance(exc, _RateLimited)
            warnings.extend(f"{lab.label}: {w}" for w in local)
            lab_failed = lab_failed or not complete
            hits, bad_works, bad_ships = _scan(works, lab)
            if bad_works or bad_ships:
                warnings.append(
                    f"{lab.label}: topic '{topic}': skipped {bad_works} malformed works and "
                    f"{bad_ships} malformed authorships"
                )
            for hit in hits:
                if hit.also_uchicago:
                    uchicago_seen.add(hit.url)
                if hit.big or not (hit.position in ("first", "last") or hit.team <= SMALL_TEAM):
                    continue  # a collaboration paper, or a middle author on a mid-size team
                entry = people.setdefault(hit.url, _Staff(hit.url, hit.name))
                if lab not in entry.labs:
                    entry.labs.append(lab)
                if topic not in entry.fields:
                    entry.fields.append(topic)
                if hit.work not in entry.works:
                    entry.works[hit.work] = (hit.date, hit.title)
                    entry.first += hit.position == "first" and hit.team > 1
                    entry.last += hit.position == "last"
                    entry.small += hit.team <= SMALL_TEAM
            if limited:
                break
        if lab_failed and failed is not None:
            failed.append(staff_source(lab))
    candidates = [p for p in people.values() if len(p.works) >= min_works]
    _enrich(client, candidates, uchicago_seen, today, warnings)
    candidates.sort(key=lambda p: p.name)
    candidates.sort(key=lambda p: p.latest, reverse=True)
    candidates.sort(key=lambda p: (p.last, len(p.works)), reverse=True)
    candidates.sort(key=lambda p: (p.joint, p.pi_like), reverse=True)
    chosen = candidates[:cap]
    if joint is not None:
        joint.update(p.url for p in chosen if p.joint)
    if evidence is not None:
        evidence.update((p.url, _why(p)) for p in chosen)
    return [_to_opportunity(p, today) for p in chosen]


def _enrich(
    client: httpx.Client,
    people: list[_Staff],
    uchicago_seen: set[str],
    today: date,
    warnings: list[str],
) -> None:
    """Fill ``joint`` and ``active_years`` from the works already read and one /authors lookup
    (counts per year, last known institutions). A failed lookup warns; those people count as
    short-record and joint only when a fetched work lists UChicago."""
    for person in people:
        person.joint = person.url in uchicago_seen
    records = _author_records(
        client,
        (p.url for p in people),
        "id,counts_by_year,last_known_institutions",
        warnings,
        "lab staff records",
    )
    by_url = {str(r["id"]): r for r in records}
    ours = {f"{_URL}{i}" for i in UCHICAGO_INSTITUTION_IDS}
    for person in people:
        record = by_url.get(person.url)
        if record is None:
            continue
        known = record.get("last_known_institutions")
        if isinstance(known, list) and any(
            isinstance(i, dict) and i.get("id") in ours for i in known
        ):
            person.joint = True
        years = record.get("counts_by_year")
        if isinstance(years, list):
            person.active_years = len(
                {
                    y["year"]
                    for y in years
                    if isinstance(y, dict)
                    and isinstance(y.get("year"), int)
                    and isinstance(y.get("works_count"), int)
                    and y["works_count"] > 0
                    and y["year"] <= today.year
                }
            )


def _why(person: _Staff) -> str:
    parts = [
        (
            f"{len(person.works)} qualifying small-team works "
            f"({person.last} as last author, {person.first} as first)"
        ),
        f"{person.active_years} active publication years",
    ]
    if person.joint:
        parts.append("UChicago joint affiliation")
    if person.pi_like:
        parts.append("PI-like")
    return "; ".join(parts)


def _fail_lab(lab: StaffLab, why: str, warnings: list[str], failed: list[str] | None) -> None:
    warnings.append(f"{lab.label}: {why}")
    if failed is not None:
        failed.append(staff_source(lab))


def _to_opportunity(person: _Staff, today: date) -> Opportunity:
    recent = sorted(person.works.values(), key=lambda w: w[0], reverse=True)[:MAX_RECENT_WORKS]
    item = make_opportunity(
        type=OppType.LAB,
        title=person.name,
        today=today,
        source_urls=(person.url,),
        fields=tuple(person.fields),
        recent_works=tuple(title for _, title in recent),
        sources=tuple(staff_source(lab) for lab in person.labs),
        origin="openalex",
    )
    departments = tuple(lab.label for lab in person.labs)
    return replace(
        item, departments=(*departments, JOINT_DEPARTMENT) if person.joint else departments
    )


def _union(*groups: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v for group in groups for v in group))


def merge_lab_staff(
    people: list[Opportunity], staff: list[Opportunity], *, joint: set[str]
) -> list[Opportunity]:
    """``people`` plus the lab staff who are not already in them.

    Staff whose name matches exactly one existing (non-staff) person are merged into that
    person (a joint appointment) when the OpenAlex author is in ``joint`` or shares a work
    title with them; the person keeps their id, name and contacts and gains the lab's source,
    department and works. Everyone else (a same name with no evidence, an ambiguous name, a new
    name) is appended as their own person."""
    index: dict[str, list[int]] = {}
    for i, person in enumerate(people):
        key = normalized_name(person.title)
        if key and not is_lab_staff(person):
            index.setdefault(key, []).append(i)
    result = list(people)
    extra: list[Opportunity] = []
    for item in staff:
        matches = index.get(normalized_name(item.title), [])
        if len(matches) == 1 and _same_person(result[matches[0]], item, joint):
            result[matches[0]] = _attach(result[matches[0]], item)
        else:
            extra.append(item)
    return result + extra


def _same_person(person: Opportunity, item: Opportunity, joint: set[str]) -> bool:
    if any(u in joint for u in item.source_urls):
        return True
    titles = {t.casefold() for t in person.recent_works}
    return any(t.casefold() in titles for t in item.recent_works)


def _attach(person: Opportunity, item: Opportunity) -> Opportunity:
    joined = replace(
        person,
        recent_works=_union(person.recent_works, item.recent_works)[:RECENT_WORKS_CAP],
        fields=_union(person.fields, item.fields),
        source_urls=_union(person.source_urls, item.source_urls),
        sources=_union(person.sources, item.sources),
        departments=_union(
            person.departments, (d for d in item.departments if d != JOINT_DEPARTMENT)
        ),
    )
    return named_apart_from_mail(joined, (person, item))
