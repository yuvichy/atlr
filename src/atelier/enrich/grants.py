"""Active public grants from the NSF Award Search API and NIH RePORTER (free, no key).

Endpoints (docs checked 2026-12-17, see NOTES.md):

* NSF: ``GET https://api.nsf.gov/services/v1/awards.json`` with ``pdPIName`` (PI name),
  ``awardeeName="University of Chicago"``, ``ActiveAwards=true``, ``expDateStart`` (mm/dd/yyyy,
  today), ``rpp`` (25, the maximum) and ``offset``. Response ``{"response": {"metadata":
  {"totalCount"}, "award": [...]}}``; amounts are strings (``estimatedTotalAmt``, else
  ``fundsObligatedAmt``), ``expDate`` is mm/dd/yyyy. ``printFields`` is documented as no longer
  functional, so the full records come back; only id, title, PI name, awardee, end date and
  amount are read (never e-mail addresses).
* NIH: ``POST https://api.reporter.nih.gov/v2/projects/search`` with ``criteria.pi_names``
  (first and last name), ``org_names_exact_match=["UNIVERSITY OF CHICAGO"]``,
  ``include_active_projects=true``, ``project_end_date.from_date`` (today), ``limit`` 50 (the
  system limit) and ``offset``. Response ``{"meta": {"total"}, "results": [...]}``. The docs ask
  for at most one request per second.

Rules (applied identically to both): an award is attached only when it is active (end date on
or after today), the awardee is the University of Chicago (exact, case-insensitive, a leading
"The" ignored) and a PI's ``normalized_name`` equals the person's exactly (never fuzzy). A
name shared by two swept people is ambiguous: neither is queried. On NIH, matching PIs with two
different profile ids are two people: nothing is attached. Amounts are whole US dollars (NIH
``award_amount`` is the latest fiscal year's amount; one record per core project, the latest
fiscal year). Requests carry only the PI's name and the generic User-Agent.

Failures never crash: each source collects its failures into one warning per run, and after
``MAX_CONSECUTIVE_FAILURES`` failures in a row it stops being queried for the rest of the run.
At least ``REQUEST_DELAY`` (1 s) passes between two requests to the same API, both between
people and between the pages of one lookup.
"""

import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any, Protocol

import httpx

from atelier.collectors.faculty import normalized_name
from atelier.models import Enrichment, Grant, Opportunity, OppType, SourceFailure
from atelier.site import clean_text

NSF_URL = "https://api.nsf.gov/services/v1/awards.json"
NSF_AWARD_URL = "https://www.nsf.gov/awardsearch/show-award?AWD_ID={id}"
NIH_URL = "https://api.reporter.nih.gov/v2/projects/search"
NIH_DETAIL_PREFIX = "https://reporter.nih.gov/"
UCHICAGO = "university of chicago"
NSF_RPP = 25
NIH_LIMIT = 50
MAX_PAGES = 4
REQUEST_DELAY = 1.0
MAX_CONSECUTIVE_FAILURES = 3
MAX_GRANT_TITLE = 300
DEFAULT_BUDGET = 60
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


def _key_parts(name: str) -> tuple[str, str, str] | None:
    key = normalized_name(name)
    tokens = key.split()
    if not tokens:
        return None
    return key, tokens[0], tokens[-1]


def _is_uchicago(name: object) -> bool:
    if not isinstance(name, str):
        return False
    text = " ".join(name.casefold().split())
    return text.removeprefix("the ") == UCHICAGO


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


# ---- NSF ---------------------------------------------------------------------------------


def _nsf_award(raw: object, key: str, today: date) -> Grant | None:
    if not isinstance(raw, dict) or not _is_uchicago(raw.get("awardeeName")):
        return None
    pi = raw.get("pdPIName")
    award_id = raw.get("id")
    title = _title(raw.get("title"))
    if not isinstance(pi, str) or normalized_name(pi) != key or title is None:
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
    return Grant("NSF", title, amount, end, NSF_AWARD_URL.format(id=award_id))


def nsf_grants(
    client: httpx.Client,
    name: str,
    today: date,
    *,
    sleep: Callable[[float], None] = time.sleep,
    delay: float = REQUEST_DELAY,
) -> list[Grant]:
    """Active NSF awards at the University of Chicago whose PI is exactly ``name`` (after
    normalisation). Raises SourceFailure on HTTP errors or an unexpected response shape."""
    parts = _key_parts(name)
    if parts is None:
        return []
    key, first, last = parts
    grants: list[Grant] = []
    for page in range(MAX_PAGES):
        if page:
            sleep(delay)
        params = {
            "pdPIName": f"{first} {last}",
            "awardeeName": '"University of Chicago"',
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
        if not isinstance(awards, list):
            raise _fail("NSF", "malformed response: award is not a list")
        grants.extend(g for a in awards if (g := _nsf_award(a, key, today)) is not None)
        meta = response.get("metadata")
        total = meta.get("totalCount") if isinstance(meta, dict) else None
        if not isinstance(total, int) or (page + 1) * NSF_RPP >= total:
            break
    return _sorted(grants)


# ---- NIH ---------------------------------------------------------------------------------


def _nih_project(raw: object, key: str, today: date) -> tuple[str, int, set[object], Grant] | None:
    """(project key, fiscal year, matching PI profile ids, grant) or None."""
    if not isinstance(raw, dict):
        return None
    org = raw.get("organization")
    if not isinstance(org, dict) or not _is_uchicago(org.get("org_name")):
        return None
    pis = raw.get("principal_investigators")
    if not isinstance(pis, list):
        return None
    ids = {
        p.get("profile_id")
        for p in pis
        if isinstance(p, dict) and normalized_name(str(p.get("full_name", ""))) == key
    }
    title = _title(raw.get("project_title"))
    url = raw.get("project_detail_url")
    end_raw = raw.get("project_end_date")
    if not ids or title is None or not isinstance(url, str) or not isinstance(end_raw, str):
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
    year = raw.get("fiscal_year")
    grant = Grant("NIH", title, _dollars(raw.get("award_amount")), end, url)
    return str(number), year if isinstance(year, int) else 0, ids, grant


def nih_grants(
    client: httpx.Client,
    name: str,
    today: date,
    *,
    sleep: Callable[[float], None] = time.sleep,
    delay: float = REQUEST_DELAY,
) -> list[Grant]:
    """Active NIH projects at the University of Chicago with ``name`` (exact after
    normalisation) among the PIs, one per core project (latest fiscal year). Matching PIs
    with different profile ids mean two people: nothing is returned. Raises SourceFailure on
    HTTP errors or an unexpected response shape."""
    parts = _key_parts(name)
    if parts is None:
        return []
    key, first, last = parts
    found: dict[str, tuple[int, Grant]] = {}
    people: set[object] = set()
    for page in range(MAX_PAGES):
        if page:
            sleep(delay)
        payload = {
            "criteria": {
                "pi_names": [{"first_name": first, "last_name": last}],
                "org_names_exact_match": ["UNIVERSITY OF CHICAGO"],
                "include_active_projects": True,
                "project_end_date": {"from_date": today.isoformat()},
            },
            "include_fields": _NIH_FIELDS,
            "offset": page * NIH_LIMIT,
            "limit": NIH_LIMIT,
        }
        body = _request("NIH", partial(client.post, NIH_URL, json=payload))
        results = body.get("results")
        meta = body.get("meta", {})
        if not isinstance(results, list) or not isinstance(meta, dict):
            raise _fail("NIH", "malformed response: results or meta has the wrong type")
        for raw in results:
            parsed = _nih_project(raw, key, today)
            if parsed is None:
                continue
            number, year, ids, grant = parsed
            people |= ids
            if number not in found or year > found[number][0]:
                found[number] = (year, grant)
        total = meta.get("total")
        if not isinstance(total, int) or (page + 1) * NIH_LIMIT >= total:
            break
    if len(people) > 1:
        return []
    return _sorted([g for _, g in found.values()])


# ---- per run -----------------------------------------------------------------------------


class _Lookup(Protocol):
    def __call__(
        self,
        client: httpx.Client,
        name: str,
        today: date,
        *,
        sleep: Callable[[float], None],
        delay: float,
    ) -> list[Grant]: ...


class _Source:
    def __init__(
        self,
        name: str,
        lookup: _Lookup,
        delay: float,
        sleep: Callable[[float], None],
    ) -> None:
        self.name = name
        self.lookup = lookup
        self.delay = delay
        self.sleep = sleep
        self.calls = 0
        self.attempts = 0
        self.errors: list[str] = []
        self.streak = 0

    def grants(self, client: httpx.Client, person: str, today: date) -> list[Grant] | None:
        """The person's grants, or None when the lookup failed or the source was given up."""
        self.attempts += 1
        if self.streak >= MAX_CONSECUTIVE_FAILURES:
            self.errors.append("skipped after repeated failures")
            return None
        if self.calls:
            self.sleep(self.delay)
        self.calls += 1
        try:
            found = self.lookup(client, person, today, sleep=self.sleep, delay=self.delay)
        except SourceFailure as exc:
            self.streak += 1
            self.errors.append(str(exc))
            return None
        self.streak = 0
        return found

    def report(self, warnings: list[str]) -> None:
        if self.errors:
            warnings.append(
                f"{self.name} grants: {len(self.errors)} of {self.attempts} lookups failed "
                f"(first: {self.errors[0]}); grants from {self.name} may be missing"
            )


def collect_grants(
    client: httpx.Client,
    items: list[Opportunity],
    today: date,
    *,
    warnings: list[str],
    budget: int = DEFAULT_BUDGET,
    delay: float = REQUEST_DELAY,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Opportunity]:
    """Attach active NSF and NIH grants to LAB items (same order; other items unchanged).

    People whose normalized name is empty or shared with another swept person are never
    queried (one warning counts them). Of the rest, at most ``budget`` people are queried,
    highest fit first (ties by id); the others are counted in one warning. ``delay`` seconds
    pass between two requests to the same API. ``extras.grants_checked`` is True only when
    both sources answered for the person; grants found by one source are kept either way.
    """
    labs = [i for i in items if i.type is OppType.LAB]
    keys: dict[str, list[Opportunity]] = {}
    for item in labs:
        keys.setdefault(normalized_name(item.contact_name or item.title), []).append(item)
    shared = sum(len(v) for k, v in keys.items() if k and len(v) > 1)
    if shared:
        warnings.append(
            f"grants: {shared} people share a name with another swept person; "
            "no grants attached to them (ambiguous)"
        )
    eligible = [v[0] for k, v in keys.items() if k and len(v) == 1]
    ordered = sorted(eligible, key=lambda i: (-i.score, i.id))
    chosen = ordered[: max(budget, 0)]
    if len(ordered) > len(chosen):
        warnings.append(f"grants: {len(ordered) - len(chosen)} people not checked for grants")
    nsf = _Source("NSF", nsf_grants, delay, sleep)
    nih = _Source("NIH", nih_grants, delay, sleep)
    attached: dict[str, Enrichment] = {}
    for item in chosen:
        name = item.contact_name or item.title
        results = [nsf.grants(client, name, today), nih.grants(client, name, today)]
        grants = _sorted([g for found in results if found for g in found])
        attached[item.id] = replace(
            item.extras or Enrichment(),
            grants=tuple(grants),
            grants_checked=all(found is not None for found in results),
        )
    nsf.report(warnings)
    nih.report(warnings)
    return [replace(i, extras=attached[i.id]) if i.id in attached else i for i in items]
