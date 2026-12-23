"""Active public grants from the NSF Award Search API and NIH RePORTER (free, no key).

Both are asked for the university's whole list of active awards, not once per person: about 20
requests answer for everybody (260 NSF awards and 623 NIH projects on 2026-12-22). Asking by name
took two requests a person, so a run stopped after its 60 best rated and nearly everyone else
stayed unknown.

Endpoints (docs checked 2026-12-17, lists measured 2026-12-22):

* NSF: ``GET https://api.nsf.gov/services/v1/awards.json`` with ``awardeeName="University of
  Chicago"`` (then TTIC), ``ActiveAwards=true``, ``expDateStart`` (mm/dd/yyyy,
  today), ``rpp`` (25, the maximum) and ``offset``. Response ``{"response": {"metadata":
  {"totalCount"}, "award": [...]}}``; amounts are strings (``estimatedTotalAmt``, else
  ``fundsObligatedAmt``), ``expDate`` is mm/dd/yyyy. ``printFields`` is documented as no longer
  functional, so the full records come back; only id, title, PI name, awardee, end date and
  amount are read (never e-mail addresses).
* NIH: ``POST https://api.reporter.nih.gov/v2/projects/search`` with
  ``criteria.org_names_exact_match``, ``include_active_projects=true``,
  ``project_end_date.from_date`` (today), ``limit`` 100 and ``offset``. Response ``{"meta":
  {"total"}, "results": [...]}``. The docs ask for at most one request per second.

Rules (applied identically to both): an award is attached only when it is active (end date on
or after today), the awardee is the University of Chicago or TTIC (exact, case-insensitive, a
leading "The" ignored) and a PI's ``normalized_name`` equals the person's exactly (never fuzzy).
A name shared by two people of the directory is ambiguous: neither gets one (a record on no
UChicago page is usually a second record of somebody who is on one, and never in the way). On NIH, one name with
two profile ids is two people: nothing is attached. Amounts are whole US dollars (NIH
``award_amount`` is the latest fiscal year's amount; one record per core project, the latest
fiscal year). Requests carry only the organization and the generic User-Agent.

The national laboratories are paid by the Department of Energy, which neither list covers: a
person whose every unit is one of them stays unchecked, never "none found".

Failures never crash: a source that fails gives one warning, what was read before is kept, and
nobody counts as checked until both lists were read to the end. ``REQUEST_DELAY`` (1 s) passes
between two requests to the same API.
"""

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any

import httpx

from atelier.collectors.faculty import normalized_name
from atelier.models import (
    Enrichment,
    Grant,
    Opportunity,
    OppType,
    SourceFailure,
    merge_extras,
)
from atelier.site import clean_text

NSF_URL = "https://api.nsf.gov/services/v1/awards.json"
NSF_AWARD_URL = "https://www.nsf.gov/awardsearch/show-award?AWD_ID={id}"
NIH_URL = "https://api.reporter.nih.gov/v2/projects/search"
NIH_DETAIL_PREFIX = "https://reporter.nih.gov/"
AWARDEES = ("University of Chicago", "Toyota Technological Institute at Chicago")
_AWARDEES = frozenset(a.casefold() for a in AWARDEES)
# Units whose people neither list can answer for (their money is the Department of Energy's).
_OTHER_FUNDERS = ("argonne", "fermilab")
NSF_RPP = 25
NIH_LIMIT = 100
MAX_PAGES = 60  # per list: four times what it holds today
REQUEST_DELAY = 1.0
RECHECK_DAYS = 14
MAX_GRANT_TITLE = 300
MAX_AMOUNT = 10**12  # anything larger is not a real award amount
_NIH_FIELDS = [
    "ProjectNum",
    "CoreProjectNum",
    "FiscalYear",
    "ProjectTitle",
    "AwardAmount",
    "ProjectEndDate",
    "Organization",
    "PrincipalInvestigators",
    "ProjectDetailUrl",
]


def _fail(source: str, msg: str) -> SourceFailure:
    return SourceFailure(f"{source}: {msg}")


def _awardee(name: object) -> bool:
    if not isinstance(name, str):
        return False
    return " ".join(name.casefold().split()).removeprefix("the ") in _AWARDEES


def _title(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(clean_text(value).split())[:MAX_GRANT_TITLE].rstrip()
    return text or None


def _dollars(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= MAX_AMOUNT else None
    if not isinstance(value, str):
        return None
    try:
        amount = Decimal(value.strip().replace(",", "").lstrip("$"))
    except InvalidOperation:
        return None
    return int(amount) if amount.is_finite() and 0 <= amount <= MAX_AMOUNT else None


def _request(source: str, send: Callable[[], httpx.Response]) -> dict[str, Any]:
    try:
        resp = send()
        resp.raise_for_status()
        body = resp.json()
    except httpx.HTTPStatusError as exc:
        raise _fail(source, f"HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise _fail(source, f"request failed: {exc}") from exc
    except ValueError as exc:
        raise _fail(source, "invalid JSON") from exc
    if not isinstance(body, dict):
        raise _fail(source, "malformed response: body is not an object")
    return body


def _sorted(grants: list[Grant]) -> list[Grant]:
    return sorted(
        grants, key=lambda g: (g.amount is None, -(g.amount or 0), g.end, g.source, g.title)
    )


Named = tuple[str, Grant]  # the PI's normalized name and one award


# ---- NSF ---------------------------------------------------------------------------------


def _nsf_award(raw: object, today: date) -> Named | None:
    if not isinstance(raw, dict) or not _awardee(raw.get("awardeeName")):
        return None
    pi = raw.get("pdPIName")
    award_id = raw.get("id")
    title = _title(raw.get("title"))
    key = normalized_name(pi) if isinstance(pi, str) else ""
    if not key or title is None:
        return None
    if not isinstance(award_id, str) or not award_id.isdigit():
        return None
    try:
        end = datetime.strptime(str(raw.get("expDate")), "%m/%d/%Y").date()
    except ValueError:
        return None
    if end < today:
        return None
    amount = _dollars(raw.get("estimatedTotalAmt"))
    if amount is None:
        amount = _dollars(raw.get("fundsObligatedAmt"))
    return key, Grant("NSF", title, amount, end, NSF_AWARD_URL.format(id=award_id))


def _nsf_page(
    client: httpx.Client, awardee: str, today: date, page: int
) -> tuple[list[object], int]:
    params = {
        "awardeeName": f'"{awardee}"',
        "ActiveAwards": "true",
        "expDateStart": today.strftime("%m/%d/%Y"),
        "rpp": str(NSF_RPP),
        "offset": str(page * NSF_RPP),
    }
    body = _request("NSF", partial(client.get, NSF_URL, params=params))
    response = body.get("response")
    if not isinstance(response, dict):
        raise _fail("NSF", "malformed response: no response object")
    awards = response.get("award", [])
    meta = response.get("metadata")
    total = meta.get("totalCount") if isinstance(meta, dict) else None
    if not isinstance(awards, list) or not isinstance(total, int):
        raise _fail("NSF", "malformed response: no award list or no total")
    return awards, total


# ---- NIH ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Project:
    number: str
    year: int
    people: tuple[tuple[str, object], ...]  # (normalized name, RePORTER profile id) of each PI
    grant: Grant


def _nih_project(raw: object, today: date) -> _Project | None:
    if not isinstance(raw, dict):
        return None
    org = raw.get("organization")
    if not isinstance(org, dict) or not _awardee(org.get("org_name")):
        return None
    pis = raw.get("principal_investigators")
    if not isinstance(pis, list):
        return None
    people = tuple(
        (key, p.get("profile_id"))
        for p in pis
        if isinstance(p, dict) and (key := normalized_name(str(p.get("full_name", ""))))
    )
    title = _title(raw.get("project_title"))
    url = raw.get("project_detail_url")
    end_raw = raw.get("project_end_date")
    if not people or title is None or not isinstance(url, str) or not isinstance(end_raw, str):
        return None
    if not url.startswith(NIH_DETAIL_PREFIX) or clean_text(url) != url:
        return None
    try:
        end = date.fromisoformat(end_raw[:10])
    except ValueError:
        return None
    if end < today:
        return None
    number = raw.get("core_project_num") or raw.get("project_num") or f"{title}|{url}"
    given = raw.get("fiscal_year")
    year = given if isinstance(given, int) else None
    grant = Grant("NIH", title, _dollars(raw.get("award_amount")), end, url, year)
    return _Project(str(number), year or 0, people, grant)


def _nih_page(client: httpx.Client, today: date, page: int) -> tuple[list[object], int]:
    payload = {
        "criteria": {
            "org_names_exact_match": [a.upper() for a in AWARDEES],
            "include_active_projects": True,
            "project_end_date": {"from_date": today.isoformat()},
        },
        "include_fields": _NIH_FIELDS,
        "offset": page * NIH_LIMIT,
        "limit": NIH_LIMIT,
    }
    body = _request("NIH", partial(client.post, NIH_URL, json=payload))
    results = body.get("results")
    meta = body.get("meta")
    total = meta.get("total") if isinstance(meta, dict) else None
    if not isinstance(results, list) or not isinstance(total, int):
        raise _fail("NIH", "malformed response: no results list or no total")
    return results, total


def _nih_named(projects: Iterable[_Project]) -> list[Named]:
    """One award per PI and core project (the latest fiscal year); a name with two profile ids
    is two people and gets none."""
    ids: dict[str, set[object]] = {}
    latest: dict[tuple[str, str], _Project] = {}
    for project in projects:
        for key, profile in project.people:
            ids.setdefault(key, set()).add(profile)
            at = (key, project.number)
            if at not in latest or project.year > latest[at].year:
                latest[at] = project
    return [(key, p.grant) for (key, _), p in latest.items() if len(ids[key]) == 1]


# ---- per run -----------------------------------------------------------------------------


def _pages(
    source: str,
    read: Callable[[int], tuple[list[object], int]],
    size: int,
    pause: Callable[[], None],
    warnings: list[str],
) -> tuple[list[object], bool]:
    """Every row of one list, and whether it was read to the end. A page that fails is asked for
    once more, because everybody waits for the whole list; a second failure keeps the pages
    before it and gives one warning."""
    rows: list[object] = []
    for page in range(MAX_PAGES):
        if page:
            pause()
        try:
            try:
                found, total = read(page)
            except SourceFailure:
                pause()
                found, total = read(page)
        except SourceFailure as exc:
            warnings.append(f"{source} grants: stopped after {len(rows)} awards ({exc})")
            return rows, False
        rows += found
        if (page + 1) * size >= total:
            return rows, True
    warnings.append(f"{source} grants: stopped at {len(rows)} awards; the list is longer")
    return rows, False


@dataclass(frozen=True)
class Awards:
    """The active awards by the PI's ``normalized_name``. ``complete``: both lists were read to
    the end, so a name that is not in it has none."""

    by_name: Mapping[str, tuple[Grant, ...]]
    complete: bool


def active_awards(
    client: httpx.Client,
    today: date,
    *,
    warnings: list[str],
    delay: float = REQUEST_DELAY,
    sleep: Callable[[float], None] = time.sleep,
) -> Awards:
    """Both lists, read politely (see the module docstring)."""
    pause = partial(sleep, delay)
    named: list[Named] = []
    complete = True
    for n, awardee in enumerate(AWARDEES):
        if n:
            pause()
        rows, whole = _pages(
            "NSF", partial(_nsf_page, client, awardee, today), NSF_RPP, pause, warnings
        )
        named += [a for raw in rows if (a := _nsf_award(raw, today)) is not None]
        complete = complete and whole
    rows, whole = _pages("NIH", partial(_nih_page, client, today), NIH_LIMIT, pause, warnings)
    named += _nih_named(p for raw in rows if (p := _nih_project(raw, today)) is not None)
    by_name: dict[str, list[Grant]] = {}
    for key, grant in named:
        by_name.setdefault(key, []).append(grant)
    return Awards({k: tuple(_sorted(g)) for k, g in by_name.items()}, complete and whole)


def _covered(item: Opportunity) -> bool:
    """The lists can answer for the person: not every unit of theirs is a national laboratory."""
    units = [d.casefold() for d in item.departments]
    return not units or any(not any(o in u for o in _OTHER_FUNDERS) for u in units)


def grants_due(items: Iterable[Opportunity], today: date) -> bool:
    """Nobody was checked in the last ``RECHECK_DAYS``."""
    days = [i.extras.grants_checked_on for i in items if i.extras is not None]
    last = max((d for d in days if d is not None), default=None)
    return last is None or today - last >= timedelta(days=RECHECK_DAYS)


def collect_grants(
    client: httpx.Client,
    items: list[Opportunity],
    today: date,
    *,
    warnings: list[str],
    delay: float = REQUEST_DELAY,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Opportunity]:
    """Attach active NSF and NIH grants to LAB items (same order; other items unchanged).

    People whose normalized name is empty or shared with another person get nothing (one warning
    counts them), and neither do people only at a national laboratory. When both lists were read
    to the end everyone else is checked on ``today`` (``grants_checked``,
    ``grants_checked_on``) and holds exactly what the lists say; after a failure what was found is
    added to what they had and the days stay as they were.
    """
    people: dict[str, list[Opportunity]] = {}
    for item in items:
        if item.type is OppType.LAB:
            people.setdefault(normalized_name(item.contact_name or item.title), []).append(item)
    if not any(people):
        return items
    one: dict[str, Opportunity] = {}
    shared = 0
    for key, same in people.items():
        listed = [i for i in same if i.in_directory] or same
        if key and len(listed) == 1:
            one[key] = listed[0]
        elif key:
            shared += len(listed)
    if shared:
        warnings.append(
            f"grants: {shared} people share a name with another person; "
            "no grants attached to them (ambiguous)"
        )
    awards = active_awards(client, today, warnings=warnings, delay=delay, sleep=sleep)
    attached: dict[str, Enrichment] = {}
    for key, item in one.items():
        if not _covered(item):
            continue
        extras = item.extras or Enrichment()
        grants = awards.by_name.get(key, ())
        if awards.complete:
            extras = replace(extras, grants=grants, grants_checked=True, grants_checked_on=today)
        elif grants:
            merged = merge_extras(extras, Enrichment(grants=grants))
            assert merged is not None  # both sides are given
            extras = merged
        attached[item.id] = extras
    return [replace(i, extras=attached[i.id]) if i.id in attached else i for i in items]
