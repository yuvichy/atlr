"""OpenAlex collector: UChicago-affiliated authors with recent works on given topics.

Endpoint: GET https://api.openalex.org/works (no key, no mailto, generic User-Agent).
Works are filtered by institution and topic text, then grouped by author locally. Work paging
was chosen over ``group_by=authorships.author.id`` (see NOTES.md, 2026-12-16): grouped counts
include every co-author of a matching work, not only UChicago ones, and return no titles.
"""

from datetime import date
from typing import Any

import httpx

from atelier.models import Opportunity, OppType, SourceFailure, make_opportunity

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
SOURCE_PREFIX = "OpenAlex: "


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
    client: httpx.Client, topic: str, since: date, warnings: list[str]
) -> tuple[list[dict[str, Any]], bool]:
    """Works for one topic and whether the list is complete. A failure on the first page
    raises; a failure on a later page keeps the earlier pages and warns."""
    works: list[dict[str, Any]] = []
    cursor = "*"
    for page in range(MAX_PAGES):
        try:
            body = _fetch_page(client, topic, cursor, since)
            results = [_as_dict(item, "work") for item in _as_list(body.get("results"), "results")]
            meta = _as_dict(body.get("meta"), "meta")
        except SourceFailure as exc:
            if page == 0:
                raise
            warnings.append(f"OpenAlex topic '{topic}': stopped after {len(works)} works: {exc}")
            return works, False
        works.extend(results)
        nxt = meta.get("next_cursor")
        if not isinstance(nxt, str) or not nxt:
            return works, True
        cursor = nxt
    count = meta.get("count")
    total = str(count) if isinstance(count, int) else "unknown"
    warnings.append(f"OpenAlex topic '{topic}': truncated at {len(works)} of {total} works")
    return works, True


_Hit = tuple[str, str, str, str, str]  # author url, author name, work id, date, title


def _hits(works: list[dict[str, Any]]) -> list[_Hit]:
    """UChicago authorships on the works (other institutions' co-authors are ignored)."""
    ours = {f"https://openalex.org/{i}" for i in UCHICAGO_INSTITUTION_IDS}
    hits: list[_Hit] = []
    for work in works:
        wid = _str(work, "id", "work")
        title = _str(work, "display_name", "work")
        when = work.get("publication_date")
        when = when if isinstance(when, str) else ""
        for ship in _as_list(work.get("authorships"), "authorships"):
            ship = _as_dict(ship, "authorship")
            insts = _as_list(ship.get("institutions"), "institutions")
            if not {_as_dict(i, "institution").get("id") for i in insts} & ours:
                continue
            person = _as_dict(ship.get("author"), "author")
            hits.append(
                (
                    _str(person, "id", "author"),
                    _str(person, "display_name", "author"),
                    wid,
                    when,
                    title,
                )
            )
    return hits


class _Author:
    def __init__(self, url: str, name: str) -> None:
        self.url = url
        self.name = name
        self.fields: list[str] = []
        self.works: dict[str, tuple[str, str]] = {}  # work id -> (date, title)


def source_name(topic: str) -> str:
    """The source name a topic's labs carry in ``Opportunity.sources``."""
    return f"{SOURCE_PREFIX}{topic}"


def collect_labs(
    client: httpx.Client,
    topics: tuple[str, ...],
    today: date,
    *,
    warnings: list[str],
    since_years: int = DEFAULT_SINCE_YEARS,
    failed: list[str] | None = None,
) -> list[Opportunity]:
    """One LAB opportunity per UChicago-affiliated author with works on the topics.

    ``topics`` are the profile's ``openalex_topics`` (specific phrases, not the ranking
    aliases). Only works from the last ``since_years`` years (at least 1) are considered.
    Affiliation is per work (as listed on a retrieved work), so it may be stale.

    Topics are isolated: a topic that fails (HTTP error, 429, malformed data) is reported in
    ``warnings`` and the others continue; ``SourceFailure`` is raised only if every topic fails.
    Truncation at MAX_PAGES is reported in ``warnings`` too. ``failed`` (when given) receives
    ``source_name(topic)`` for each topic that failed or stopped early, so callers can treat
    its labs as unavailable rather than vanished.
    """
    if since_years < 1:
        raise ValueError(f"since_years must be at least 1, got {since_years}")
    if not topics:
        warnings.append("OpenAlex: no openalex_topics configured; no labs collected")
        return []
    since = _since(today, since_years)
    authors: dict[str, _Author] = {}
    errors: list[str] = []
    for topic in topics:
        try:
            works, complete = _works(client, topic, since, warnings)
            hits = _hits(works)
        except SourceFailure as exc:
            errors.append(f"{topic!r}: {exc}")
            warnings.append(f"OpenAlex topic '{topic}' failed: {exc}")
            if failed is not None:
                failed.append(source_name(topic))
            continue
        if not complete and failed is not None:
            failed.append(source_name(topic))
        for url, name, wid, when, title in hits:
            entry = authors.setdefault(url, _Author(url, name))
            if topic not in entry.fields:
                entry.fields.append(topic)
            entry.works[wid] = (when, title)
    if len(errors) == len(topics):
        raise _fail(f"every topic failed: {'; '.join(errors)}")
    return [_to_opportunity(a, today) for a in authors.values()]


def _to_opportunity(author: _Author, today: date) -> Opportunity:
    recent = sorted(author.works.values(), key=lambda w: w[0], reverse=True)[:MAX_RECENT_WORKS]
    return make_opportunity(
        # Keyed by the OpenAlex author URL (names collide); enrich_contacts re-keys a lab by
        # its contact page once one is found (see the id contract in models.py).
        type=OppType.LAB,
        title=author.name,
        today=today,
        source_urls=(author.url,),
        fields=tuple(author.fields),
        recent_works=tuple(title for _, title in recent),
        sources=tuple(source_name(t) for t in author.fields),
        origin="openalex",
    )
