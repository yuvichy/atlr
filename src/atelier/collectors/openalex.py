"""OpenAlex collector: UChicago-affiliated authors with recent works on given topics.

Endpoint: GET https://api.openalex.org/works (no key, no mailto, generic User-Agent).
Works are filtered by institution and topic text, then grouped by author locally.
"""

from datetime import date
from typing import Any

import httpx

from atelier.models import DeadlineKind, Opportunity, OppType, SourceFailure, Status, make_id

BASE_URL = "https://api.openalex.org"
USER_AGENT = "research-atelier/0.1"
# OpenAlex institution ids (verified via /institutions on 2026-12-16): University of Chicago,
# UChicago Medical Center, UChicago Medicine Comprehensive Cancer Center. Many medical authors
# list only the latter two, so all are matched (coverage over precision).
UCHICAGO_INSTITUTION_IDS: tuple[str, ...] = ("I40347166", "I4210087865", "I4390039251")
DEFAULT_SINCE_YEARS = 3
# Cursor-paging cap per topic: bounds request volume against the free daily budget.
MAX_PAGES = 5
PER_PAGE = 50
MAX_RECENT_WORKS = 5
_SELECT = "id,display_name,publication_date,authorships"


def make_client() -> httpx.Client:
    """HTTP client with a generic User-Agent and no personal details."""
    return httpx.Client(
        base_url=BASE_URL, headers={"User-Agent": USER_AGENT}, timeout=30.0, follow_redirects=True
    )


def _fail(msg: str) -> SourceFailure:
    return SourceFailure(f"openalex: {msg}")


def _as_dict(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(f"malformed response: {what} is not an object")
    return value


def _as_list(value: object, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise _fail(f"malformed response: {what} is not a list")
    return value


def _str(obj: dict[str, Any], key: str, what: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value:
        raise _fail(f"malformed response: {what}.{key} missing")
    return value


def _fetch_page(client: httpx.Client, topic: str, cursor: str, since: date) -> dict[str, Any]:
    clean = " ".join(topic.replace(",", " ").replace('"', " ").split())
    params = {
        "filter": (
            f"authorships.institutions.id:{'|'.join(UCHICAGO_INSTITUTION_IDS)},"
            f'title_and_abstract.search:"{clean}",from_publication_date:{since.isoformat()}'
        ),
        "select": _SELECT,
        "sort": "publication_date:desc",
        "per-page": str(PER_PAGE),
        "cursor": cursor,
    }
    try:
        resp = client.get(f"{BASE_URL}/works", params=params)
        resp.raise_for_status()
        body = resp.json()
    except httpx.HTTPStatusError as exc:
        raise _fail(f"HTTP {exc.response.status_code} for topic {topic!r}") from exc
    except httpx.HTTPError as exc:
        raise _fail(f"request failed for topic {topic!r}: {exc}") from exc
    except ValueError as exc:
        raise _fail(f"invalid JSON for topic {topic!r}") from exc
    return _as_dict(body, "body")


def _since(today: date, years: int) -> date:
    try:
        return today.replace(year=today.year - years)
    except ValueError:  # Feb 29 in a non-leap target year
        return today.replace(year=today.year - years, day=28)


def _works(
    client: httpx.Client, topic: str, since: date, warnings: list[str] | None
) -> list[dict[str, Any]]:
    works: list[dict[str, Any]] = []
    cursor = "*"
    for _ in range(MAX_PAGES):
        body = _fetch_page(client, topic, cursor, since)
        for item in _as_list(body.get("results"), "results"):
            works.append(_as_dict(item, "work"))
        meta = _as_dict(body.get("meta"), "meta")
        nxt = meta.get("next_cursor")
        if not isinstance(nxt, str) or not nxt:
            return works
        cursor = nxt
    if warnings is not None:
        count = meta.get("count")
        total = str(count) if isinstance(count, int) else "unknown"
        warnings.append(f"OpenAlex topic '{topic}': truncated at {len(works)} of {total} works")
    return works


class _Author:
    def __init__(self, url: str, name: str) -> None:
        self.url = url
        self.name = name
        self.fields: list[str] = []
        self.works: dict[str, tuple[str, str]] = {}  # work id -> (date, title)


def collect_labs(
    client: httpx.Client,
    topics: tuple[str, ...],
    today: date,
    *,
    since_years: int = DEFAULT_SINCE_YEARS,
    warnings: list[str] | None = None,
) -> list[Opportunity]:
    """One LAB opportunity per UChicago-affiliated author with works on the topics.

    Only works from the last ``since_years`` years are considered. Affiliation is per work
    (as listed on a retrieved work), so it may be stale. If paging hits MAX_PAGES with more
    results available, a message is appended to ``warnings`` (when given).
    """
    since = _since(today, since_years)
    authors: dict[str, _Author] = {}
    for topic in topics:
        for work in _works(client, topic, since, warnings):
            wid = _str(work, "id", "work")
            title = _str(work, "display_name", "work")
            when = work.get("publication_date")
            when = when if isinstance(when, str) else ""
            for ship in _as_list(work.get("authorships"), "authorships"):
                ship = _as_dict(ship, "authorship")
                insts = _as_list(ship.get("institutions"), "institutions")
                ids = {_as_dict(i, "institution").get("id") for i in insts}
                if not ids & {f"https://openalex.org/{i}" for i in UCHICAGO_INSTITUTION_IDS}:
                    continue
                person = _as_dict(ship.get("author"), "author")
                url = _str(person, "id", "author")
                entry = authors.setdefault(
                    url, _Author(url, _str(person, "display_name", "author"))
                )
                if topic not in entry.fields:
                    entry.fields.append(topic)
                entry.works[wid] = (when, title)
    return [_to_opportunity(a, today) for a in authors.values()]


def _to_opportunity(author: _Author, today: date) -> Opportunity:
    recent = sorted(author.works.values(), key=lambda w: w[0], reverse=True)[:MAX_RECENT_WORKS]
    return Opportunity(
        # Names alone can collide between distinct authors; the OpenAlex URL disambiguates.
        id=make_id(f"{author.name} ({author.url})", OppType.LAB),
        type=OppType.LAB,
        title=author.name,
        source_urls=(author.url,),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        evidence_quote=None,
        fields=tuple(author.fields),
        restrictions=(),
        paid=None,
        score=0.0,
        maybe=False,
        status=Status.ACTIVE,
        first_seen=today,
        last_checked=today,
        needs_login=False,
        new=False,
        contact_name=None,
        contact_url=None,
        contact_email=None,
        recent_works=tuple(title for _, title in recent),
        why_match="",
    )
