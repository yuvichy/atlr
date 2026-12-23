"""OpenAlex collector: UChicago-affiliated authors with recent works on given topics.

Endpoint: GET https://api.openalex.org/works (no mailto, generic User-Agent).

API key (optional): ``load_api_key`` reads ``OPENALEX_API_KEY`` or ``local/openalex_key`` (one
line; a group/world-readable file gets a warning). ``make_client(key)`` sends it as the
documented ``api_key`` query parameter on every request (help.openalex.org/api/llm-quick-reference,
checked 2026-12-17: "Send as ?api_key=KEY"; a key raises the free budget from $0.10 to $1 a
day), and the caller raises the page cap to ``MAX_PAGES_WITH_KEY``. The key is never logged or
written: error texts go through ``redact`` and httpx's request log through ``_RedactFilter``.
Works are filtered by institution and topic text, then grouped by author locally. Work paging
was chosen over ``group_by=authorships.author.id`` (2026-12-16): grouped counts
include every co-author of a matching work, not only UChicago ones, and return no titles.

Author stats (Task 10d): GET https://api.openalex.org/authors with
``filter=ids.openalex:A1|A2|...`` (at most ``AUTHOR_BATCH`` = 50 ids per request; the API
accepts up to 100 ORed ids, checked 2026-12-17) and ``select=id,cited_by_count,summary_stats``
for ``summary_stats.h_index`` and ``cited_by_count``, plus ``counts_by_year`` (works per year)
for freshness at no extra request. Co-authorship comes from the works ``collect_labs`` already
fetched; no extra requests.

Freshness (people-audit contract, ``Enrichment``): ``collect_labs`` keeps each work's
publication date, so an OpenAlex person carries ``last_work_date`` and their newest
``recent_works_dated``. Those works are only the topic-matching ones, so they never set
``works_24mo`` or ``last_work_year`` (a quiet verdict needs the whole output):
``apply_author_stats`` sets both from ``counts_by_year`` (whole calendar years inside the window
only, so it can undercount; a dated work inside the window raises the count; a person whose own
works were looked up, ``enrich.facts``, keeps that count) and flags
``large_collab`` from the share of works with very long author lists (``LARGE_COLLAB_*``).
"""

import logging
import os
import re
import stat
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import httpx

from atelier.collectors.faculty import normalized_name
from atelier.models import (
    DatedWork,
    Enrichment,
    Opportunity,
    OppType,
    SourceFailure,
    make_opportunity,
)

BASE_URL = "https://api.openalex.org"
USER_AGENT = "research-atelier/0.1"
# OpenAlex institution ids (verified via /institutions on 2026-12-16): University of Chicago,
# UChicago Medical Center, UChicago Medicine Comprehensive Cancer Center. Many medical authors
# list only the latter two, so all are matched (coverage over precision).
UCHICAGO_INSTITUTION_IDS: tuple[str, ...] = ("I40347166", "I4210087865", "I4390039251")
# The partner organizations whose people the directory lists (verified via /institutions on
# 2026-12-22). Argonne's lineage already names the university; the others stand alone.
PARTNER_INSTITUTION_IDS: tuple[str, ...] = (
    "I160992636",  # TTIC
    "I1282105669",  # Argonne
    "I1314696892",  # Fermilab
    "I1338920048",  # MBL
)
DEFAULT_SINCE_YEARS = 3
# Cursor-paging cap per topic: bounds request volume against the free daily budget.
MAX_PAGES = 5
# With an API key the daily budget is ten times larger, so each topic may read more pages.
MAX_PAGES_WITH_KEY = 20
PER_PAGE = 50
MAX_RECENT_WORKS = 5
FRESH_DAYS = 730  # "recent" means the last 24 months
# A large collaboration is told by its author lists, not by output: OpenAlex counts preprint
# versions, datasets and conference papers apart, so a prolific ML author or clinician can pass
# 75 works a year with four authors a paper. Only profiles averaging more than
# LARGE_COLLAB_CHECK_PER_YEAR works a year are checked (one request each), and the profile is
# flagged when at least LARGE_COLLAB_SHARE of its works in the last LARGE_COLLAB_YEARS complete
# years have more than LARGE_COLLAB_AUTHORS authors (OpenAlex ``authors_count`` filter,
# help.openalex.org/data/works/attributes, checked 2026-12-21).
LARGE_COLLAB_AUTHORS = 100
LARGE_COLLAB_CHECK_PER_YEAR = 30
LARGE_COLLAB_SHARE = 0.5
LARGE_COLLAB_YEARS = 5
_SELECT = "id,display_name,publication_date,authorships"
SOURCE_PREFIX = "OpenAlex: "


KEY_ENV = "OPENALEX_API_KEY"
KEY_PARAM = "api_key"
_KEY_IN_TEXT = re.compile(rf"({KEY_PARAM}=)[^&\s'\"]+")
REDACTED = "REDACTED"


def redact(text: str, key: str | None = None) -> str:
    """``text`` with any ``api_key=...`` value (and the literal ``key``, when given) hidden."""
    text = _KEY_IN_TEXT.sub(rf"\g<1>{REDACTED}", text)
    return text.replace(key, REDACTED) if key else text


class _RedactFilter(logging.Filter):
    """Hides the key in httpx's "HTTP Request: GET <url>" log lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        clean = redact(message)
        if clean != message:
            record.msg, record.args = clean, ()
        return True


def _install_log_filter() -> None:
    for name in ("httpx", "httpcore"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, _RedactFilter) for f in logger.filters):
            logger.addFilter(_RedactFilter())


def _valid_key(text: str) -> bool:
    return bool(text) and text.isprintable() and not any(c.isspace() for c in text)


def load_api_key(
    path: Path, *, environ: Mapping[str, str] | None = None, warnings: list[str]
) -> str | None:
    """The optional key: ``OPENALEX_API_KEY`` if set, else the one line of ``path``. A malformed
    key is ignored and a group- or world-readable file is still used; both warn, and no warning
    ever contains the key."""
    env = os.environ if environ is None else environ
    from_env = env.get(KEY_ENV, "").strip()
    if from_env:
        if _valid_key(from_env):
            return from_env
        warnings.append(f"OpenAlex: {KEY_ENV} is not a single-word key; ignored")
        return None
    if not path.exists():
        return None
    try:
        mode = path.stat().st_mode
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        warnings.append(f"OpenAlex: could not read {path} ({type(exc).__name__}); no key used")
        return None
    if not _valid_key(text):
        warnings.append(f"OpenAlex: {path} does not hold a single-line key; ignored")
        return None
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        warnings.append(
            f"OpenAlex: {path} is readable by other users of this Mac; run `chmod 600 {path}`"
        )
    return text


def make_client(
    api_key: str | None = None, *, transport: httpx.BaseTransport | None = None
) -> httpx.Client:
    """HTTP client with a generic User-Agent and no personal details; with ``api_key`` every
    request carries it as the ``api_key`` parameter."""
    if api_key:
        _install_log_filter()
    return httpx.Client(
        base_url=BASE_URL,
        headers={"User-Agent": USER_AGENT},
        params={KEY_PARAM: api_key} if api_key else None,
        timeout=30.0,
        follow_redirects=True,
        transport=transport,
    )


def _fail(msg: str) -> SourceFailure:
    return SourceFailure(f"openalex: {msg}")


class _RateLimited(SourceFailure):
    """HTTP 429: rate limit or the free daily budget is used up."""


def _as_dict(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(f"malformed response: {what} is not an object")
    return value


def _as_list(value: object, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise _fail(f"malformed response: {what} is not a list")
    return value


def _fetch_page(
    client: httpx.Client,
    topic: str,
    cursor: str,
    since: date,
    institutions: tuple[str, ...] = UCHICAGO_INSTITUTION_IDS,
    select: str = _SELECT,
) -> dict[str, Any]:
    clean = " ".join(topic.replace(",", " ").replace('"', " ").split())
    params = {
        "filter": (
            f"authorships.institutions.id:{'|'.join(institutions)},"
            f'title_and_abstract.search:"{clean}",from_publication_date:{since.isoformat()}'
        ),
        "select": select,
        "sort": "publication_date:desc",
        "per-page": str(PER_PAGE),
        "cursor": cursor,
    }
    # Failures are raised after the except blocks: the httpx error (its URL carries the API
    # key) must not be chained to them, not even as __context__.
    failure: SourceFailure
    try:
        resp = client.get(f"{BASE_URL}/works", params=params)
        resp.raise_for_status()
        body = resp.json()
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 429:
            failure = _RateLimited(f"openalex: HTTP 429 for topic {topic!r}")
        else:
            failure = _fail(f"HTTP {status} for topic {topic!r}")
    except httpx.HTTPError as exc:
        failure = _fail(f"request failed for topic {topic!r}: {redact(str(exc))}")
    except ValueError:
        failure = _fail(f"invalid JSON for topic {topic!r}")
    else:
        return _as_dict(body, "body")
    raise failure


def _since(today: date, years: int) -> date:
    try:
        return today.replace(year=today.year - years)
    except ValueError:  # Feb 29 in a non-leap target year
        return today.replace(year=today.year - years, day=28)


def _works(
    client: httpx.Client,
    topic: str,
    since: date,
    warnings: list[str],
    max_pages: int,
    institutions: tuple[str, ...] = UCHICAGO_INSTITUTION_IDS,
    select: str = _SELECT,
) -> tuple[list[Any], bool, bool]:
    """Works for one topic, whether the list is complete and whether a later page hit HTTP 429.
    A failure on the first page raises; a failure on a later page keeps the earlier pages and
    warns."""
    works: list[Any] = []
    cursor = "*"
    for page in range(max_pages):
        try:
            body = _fetch_page(client, topic, cursor, since, institutions, select)
            results = _as_list(body.get("results"), "results")
            meta = _as_dict(body.get("meta"), "meta")
        except SourceFailure as exc:
            if page == 0:
                raise
            warnings.append(f"OpenAlex topic '{topic}': stopped after {len(works)} works: {exc}")
            return works, False, isinstance(exc, _RateLimited)
        works.extend(results)
        nxt = meta.get("next_cursor")
        if not isinstance(nxt, str) or not nxt:
            return works, True, False
        cursor = nxt
    count = meta.get("count")
    total = str(count) if isinstance(count, int) else "unknown"
    warnings.append(f"OpenAlex topic '{topic}': truncated at {len(works)} of {total} works")
    return works, True, False


_Hit = tuple[str, str, str, str, str]  # author url, author name, work id, date, title


def _text(obj: dict[str, Any], key: str) -> str | None:
    value = obj.get(key)
    return value if isinstance(value, str) and value else None


def _hits(works: list[Any]) -> tuple[list[_Hit], int, int]:
    """UChicago authorships on the works (other institutions' co-authors are ignored), and how
    many works (no id, title or authorship list) and UChicago authorships (no author id or
    name; OpenAlex leaves unresolved authors without an id) were skipped: one bad record must
    not fail the whole topic. A non-object institution entry is ignored."""
    ours = {f"https://openalex.org/{i}" for i in UCHICAGO_INSTITUTION_IDS}
    hits: list[_Hit] = []
    bad_works = bad_ships = 0
    for work in works:
        work = work if isinstance(work, dict) else {}
        wid, title = _text(work, "id"), _text(work, "display_name")
        ships = work.get("authorships")
        if wid is None or title is None or not isinstance(ships, list):
            bad_works += 1
            continue
        when = _text(work, "publication_date") or ""
        for ship in ships:
            ship = ship if isinstance(ship, dict) else {}
            insts = ship.get("institutions")
            person = ship.get("author")
            if not isinstance(insts, list) or not isinstance(person, dict):
                bad_ships += 1
                continue
            if not {i.get("id") for i in insts if isinstance(i, dict)} & ours:
                continue
            url, name = _text(person, "id"), _text(person, "display_name")
            if url is None or name is None:
                bad_ships += 1
                continue
            hits.append((url, name, wid, when, title))
    return hits, bad_works, bad_ships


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
    coauthors: dict[str, set[str]] | None = None,
    max_pages: int = MAX_PAGES,
    author_works: dict[str, set[str]] | None = None,
    author_latest: dict[str, str] | None = None,
) -> list[Opportunity]:
    """One LAB opportunity per UChicago-affiliated author with works on the topics.

    ``topics`` are the profile's ``openalex_topics`` (specific phrases, not the ranking
    aliases). Only works from the last ``since_years`` years (at least 1) are considered.
    Affiliation is per work (as listed on a retrieved work), so it may be stale.

    Topics are isolated: a topic that fails (HTTP error, 429, malformed data) is reported in
    ``warnings`` and the others continue; ``SourceFailure`` is raised only if every topic fails.
    HTTP 429 (rate limit or daily budget) is the exception: no further request is sent, the
    labs gathered so far are kept, and the remaining topics are reported as failed (skipped).
    Truncation at ``max_pages`` (MAX_PAGES; MAX_PAGES_WITH_KEY with an API key) is reported
    in ``warnings`` too. ``failed`` (when given) receives
    ``source_name(topic)`` for each topic that failed or stopped early, so callers can treat
    its labs as unavailable rather than vanished. ``coauthors`` (when given) receives, for each
    UChicago author, the other UChicago authors on the same fetched works (author URLs).
    ``author_works`` (when given) receives each UChicago author's fetched work ids (over all
    topics): the works on which that author lists a UChicago affiliation. ``author_latest``
    (when given) receives the ISO date of each author's latest such work (``moved`` people
    have none recent; see ``atelier.faculty_check``).
    """
    if since_years < 1:
        raise ValueError(f"since_years must be at least 1, got {since_years}")
    if not topics:
        warnings.append("OpenAlex: no openalex_topics configured; no labs collected")
        return []
    since = _since(today, since_years)
    authors: dict[str, _Author] = {}
    errors: list[str] = []
    for index, topic in enumerate(topics):
        limited = False
        try:
            works, complete, limited = _works(client, topic, since, warnings, max_pages)
            hits, bad_works, bad_ships = _hits(works)
        except SourceFailure as exc:
            errors.append(f"{topic!r}: {exc}")
            warnings.append(f"OpenAlex topic '{topic}' failed: {exc}")
            if failed is not None:
                failed.append(source_name(topic))
            if isinstance(exc, _RateLimited):
                _skip_rest(topics[index + 1 :], errors, warnings, failed)
                break
            continue
        skipped = []
        if bad_works:
            skipped.append(
                f"skipped {bad_works} work{'s' if bad_works > 1 else ''} without an id, a title "
                "or an authorship list"
            )
        if bad_ships:
            skipped.append(
                f"skipped {bad_ships} authorship{'s' if bad_ships > 1 else ''} without an "
                "author id or name"
            )
        if skipped:
            warnings.append(f"OpenAlex topic '{topic}': {'; '.join(skipped)}")
        if not complete and failed is not None:
            failed.append(source_name(topic))
        for url, name, wid, when, title in hits:
            entry = authors.setdefault(url, _Author(url, name))
            if topic not in entry.fields:
                entry.fields.append(topic)
            entry.works[wid] = (when, title)
        if coauthors is not None:
            _record_coauthors(hits, coauthors)
        if author_works is not None:
            for url, _, wid, _, _ in hits:
                author_works.setdefault(url, set()).add(wid)
        if author_latest is not None:
            for url, _, _, when, _ in hits:
                author_latest[url] = max(when, author_latest.get(url, ""))
        if limited:
            _skip_rest(topics[index + 1 :], errors, warnings, failed)
            break
    if len(errors) == len(topics):
        raise _fail(f"every topic failed: {'; '.join(errors)}")
    return [_to_opportunity(a, today) for a in authors.values()]


def _skip_rest(
    rest: Sequence[str], errors: list[str], warnings: list[str], failed: list[str] | None
) -> None:
    """After HTTP 429: the topics not yet fetched are failed, without sending any request."""
    if not rest:
        return
    errors.extend(f"{t!r}: skipped after HTTP 429" for t in rest)
    names = ", ".join(f"'{t}'" for t in rest)
    warnings.append(f"OpenAlex: HTTP 429 (rate limit or daily budget); skipped topics {names}")
    if failed is not None:
        failed.extend(source_name(t) for t in rest)


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def window_start(today: date) -> date:
    """The first day of the 24-month freshness window ending ``today``."""
    return today - timedelta(days=FRESH_DAYS)


def _dated_extras(works: Iterable[tuple[str, str]]) -> Enrichment | None:
    """The newest dated works from (ISO date, title) pairs; None when no work has a valid
    date. No count: these are topic-matching works only (see the module docstring)."""
    dated = sorted(
        ((day, title) for when, title in works if (day := _day(when)) is not None),
        reverse=True,
    )
    if not dated:
        return None
    return Enrichment(
        last_work_date=dated[0][0],
        recent_works_dated=tuple(DatedWork(t, d) for d, t in dated[:MAX_RECENT_WORKS]),
    )


def _to_opportunity(author: _Author, today: date) -> Opportunity:
    recent = sorted(author.works.values(), key=lambda w: w[0], reverse=True)[:MAX_RECENT_WORKS]
    item = make_opportunity(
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
    return replace(item, extras=_dated_extras(author.works.values()))


def _record_coauthors(hits: list[_Hit], coauthors: dict[str, set[str]]) -> None:
    by_work: dict[str, set[str]] = {}
    for url, _, wid, _, _ in hits:
        by_work.setdefault(wid, set()).add(url)
    for authors in by_work.values():
        for url in authors:
            others = authors - {url}
            if others:
                coauthors.setdefault(url, set()).update(others)


# ---- author stats (Task 10d) -------------------------------------------------------------

AUTHOR_BATCH = 50
_AUTHOR_URL = re.compile(r"https://openalex\.org/(A\d+)")
_AUTHOR_ID = re.compile(r"A\d+")


class AuthorStat(NamedTuple):
    """One OpenAlex author's h-index, citation count, ``(year, works)`` counts (ascending
    years; malformed rows dropped) and ``big_works``: their works with more than
    ``LARGE_COLLAB_AUTHORS`` authors in the ``collab_span`` years (None: not checked)."""

    h_index: int | None
    citations: int | None
    years: tuple[tuple[int, int], ...] = ()
    big_works: int | None = None


AuthorStats = dict[str, AuthorStat]  # author URL -> stats


def author_urls(item: Opportunity) -> tuple[str, ...]:
    """The OpenAlex author URLs among an item's source URLs (linked publications)."""
    return tuple(u for u in item.source_urls if _AUTHOR_URL.fullmatch(u))


def _count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


_STATS_SELECT = "id,cited_by_count,summary_stats,counts_by_year"


def _years(rows: object) -> tuple[tuple[int, int], ...]:
    if not isinstance(rows, list):
        return ()
    found = {
        y: n
        for r in rows
        if isinstance(r, dict)
        and isinstance(y := r.get("year"), int)
        and not isinstance(y, bool)
        and (n := _count(r.get("works_count"))) is not None
    }
    return tuple(sorted(found.items()))


def _author_batch(client: httpx.Client, ids: list[str], select: str = _STATS_SELECT) -> list[Any]:
    """The raw /authors records for one batch of ids."""
    what = "an author batch"
    params = {
        "filter": f"ids.openalex:{'|'.join(ids)}",
        "select": select,
        "per-page": str(AUTHOR_BATCH),
    }
    failure: SourceFailure | None = None  # raised unchained, as in _fetch_page
    try:
        resp = client.get(f"{BASE_URL}/authors", params=params)
        resp.raise_for_status()
        body = _as_dict(resp.json(), "body")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 429:
            failure = _RateLimited(f"openalex: HTTP 429 for {what}")
        else:
            failure = _fail(f"HTTP {status} for {what}")
    except httpx.HTTPError as exc:
        failure = _fail(f"{what} request failed: {redact(str(exc))}")
    except ValueError:
        failure = _fail(f"invalid JSON for {what}")
    if failure is not None:
        raise failure
    return _as_list(body.get("results"), "results")


def _author_records(
    client: httpx.Client, urls: Iterable[str], select: str, warnings: list[str], label: str
) -> list[dict[str, Any]]:
    """Every /authors record (objects with a string id) for the author URLs among ``urls``,
    ``AUTHOR_BATCH`` ids per request (ids de-duplicated and sorted). A failed batch (HTTP
    error, 429, bad JSON or shape) loses only its own authors; after an HTTP 429 no further
    batch is sent. All failures and skips together give one warning naming ``label``."""
    ids = sorted({m.group(1) for u in urls if (m := _AUTHOR_URL.fullmatch(u))})
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    batches = [ids[i : i + AUTHOR_BATCH] for i in range(0, len(ids), AUTHOR_BATCH)]
    skipped = 0
    for n, batch in enumerate(batches):
        try:
            found = _author_batch(client, batch, select)
        except _RateLimited as exc:
            errors.append(str(exc))
            skipped = len(batches) - n - 1
            break
        except SourceFailure as exc:
            errors.append(str(exc))
            continue
        records += [r for r in found if isinstance(r, dict) and isinstance(r.get("id"), str)]
    if errors:
        stopped = f"; {skipped} remaining batches skipped after the rate limit" if skipped else ""
        warnings.append(
            f"OpenAlex {label}: {len(errors)} of {len(batches)} batches failed "
            f"(first: {errors[0]}){stopped}"
        )
    return records


def collab_span(today: date) -> range:
    """The ``LARGE_COLLAB_YEARS`` complete calendar years before ``today``."""
    return range(today.year - LARGE_COLLAB_YEARS, today.year)


def _span_works(years: Iterable[tuple[int, int]], today: date) -> int:
    span = collab_span(today)
    return sum(n for y, n in years if y in span)


def _big_works(client: httpx.Client, aid: str, today: date) -> int:
    """How many of author ``aid``'s works in ``collab_span`` have more than
    ``LARGE_COLLAB_AUTHORS`` authors (one /works request, ``meta.count`` only)."""
    span = collab_span(today)
    params = {
        "filter": f"author.id:{aid},authors_count:>{LARGE_COLLAB_AUTHORS},"
        f"from_publication_date:{span[0]}-01-01,to_publication_date:{span[-1]}-12-31",
        "select": "id",
        "per-page": "1",
    }
    failure: SourceFailure | None = None
    count: int | None = None
    try:
        resp = client.get(f"{BASE_URL}/works", params=params)
        resp.raise_for_status()
        count = _count(_as_dict(_as_dict(resp.json(), "body").get("meta"), "meta").get("count"))
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        failure = (_RateLimited if status == 429 else SourceFailure)(
            f"openalex: HTTP {status} for an author-list check"
        )
    except httpx.HTTPError as exc:
        failure = _fail(f"author-list check failed: {redact(str(exc))}")
    except ValueError:
        failure = _fail("invalid JSON for an author-list check")
    if failure is not None:
        raise failure
    if count is None:
        raise _fail("no count for an author-list check")
    return count


def _check_big_works(
    client: httpx.Client, out: AuthorStats, today: date, warnings: list[str]
) -> None:
    """Fill ``big_works`` for the profiles averaging more than
    ``LARGE_COLLAB_CHECK_PER_YEAR`` works a year in ``collab_span``; a failed check leaves
    it None (never flagged) and stops after HTTP 429. One warning for all failures."""
    floor = LARGE_COLLAB_CHECK_PER_YEAR * LARGE_COLLAB_YEARS
    due = sorted(u for u, s in out.items() if _span_works(s.years, today) > floor)
    errors: list[str] = []
    skipped = 0
    for n, url in enumerate(due):
        try:
            big = _big_works(client, url.rsplit("/", 1)[-1], today)
        except _RateLimited as exc:
            errors.append(str(exc))
            skipped = len(due) - n - 1
            break
        except SourceFailure as exc:
            errors.append(str(exc))
            continue
        out[url] = out[url]._replace(big_works=big)
    if errors:
        stopped = f"; {skipped} profiles skipped after the rate limit" if skipped else ""
        warnings.append(
            f"OpenAlex large-collaboration check: {len(errors)} of {len(due)} profiles failed "
            f"(first: {errors[0]}){stopped}; those are not flagged"
        )


def author_stats(
    client: httpx.Client,
    urls: Iterable[str],
    *,
    warnings: list[str],
    today: date | None = None,
) -> AuthorStats:
    """h-index, citation count and yearly work counts per OpenAlex author URL (batched as in
    ``_author_records``; anything that is not an author URL is ignored), plus ``big_works``
    for prolific profiles (``_check_big_works``; ``today`` defaults to the current date). A
    value that is missing or malformed is None (a malformed year row is dropped). Failures
    give one warning; those people show no citation data."""
    out: AuthorStats = {}
    notes: list[str] = []
    for raw in _author_records(client, urls, _STATS_SELECT, notes, "author stats"):
        stats = raw.get("summary_stats")
        h = _count(stats.get("h_index")) if isinstance(stats, dict) else None
        out[raw["id"]] = AuthorStat(
            h, _count(raw.get("cited_by_count")), _years(raw.get("counts_by_year"))
        )
    warnings += [f"{n}; those people show no citation data" for n in notes]
    _check_big_works(client, out, today or date.today(), warnings)
    return out


def author_institutions(
    client: httpx.Client,
    urls: Iterable[str],
    *,
    warnings: list[str],
    h_indexes: dict[str, int | None] | None = None,
) -> dict[str, frozenset[str]]:
    """OpenAlex's ``last_known_institutions`` per author URL, as short institution ids
    ("I40347166"); a malformed list is empty. Batched as in ``_author_records``: an author
    whose batch failed is missing from the result (unknown, not "none"). ``h_indexes`` (when
    given) receives each answered author's ``summary_stats.h_index`` (None if malformed)."""
    out: dict[str, frozenset[str]] = {}
    notes: list[str] = []
    select = "id,last_known_institutions,summary_stats"
    for raw in _author_records(client, urls, select, notes, "last known institutions"):
        insts = raw.get("last_known_institutions")
        ids = (
            {
                i["id"].rsplit("/", 1)[-1]
                for i in insts
                if isinstance(i, dict) and isinstance(i.get("id"), str)
            }
            if isinstance(insts, list)
            else set()
        )
        out[raw["id"]] = frozenset(ids)
        if h_indexes is not None:
            stats = raw.get("summary_stats")
            h_indexes[raw["id"]] = _count(stats.get("h_index")) if isinstance(stats, dict) else None
    warnings += [f"{n}; those authors count as not verified" for n in notes]
    return out


def _large_collab(years: dict[int, int], big: int | None, today: date) -> bool:
    """At least ``LARGE_COLLAB_SHARE`` of the works in ``collab_span`` have very long author
    lists (``big``; None: not checked, so not flagged)."""
    total = _span_works(years.items(), today)
    return big is not None and total > 0 and big >= LARGE_COLLAB_SHARE * total


def _fresh_from_years(
    extras: Enrichment, years: dict[int, int], big: int | None, today: date
) -> Enrichment:
    """``extras`` with ``last_work_year``, ``works_24mo`` and ``large_collab`` from summed yearly
    counts; the dated works inside the window win when there are more of them (a whole-year
    count misses the start of the window), and a dated work's year counts as worked."""
    first = window_start(today)
    counted = sum(n for y, n in years.items() if date(y, 1, 1) >= first and y <= today.year)
    dated = sum(1 for w in extras.recent_works_dated if first <= w.date <= today)
    worked = [y for y, n in years.items() if n > 0]
    if extras.last_work_date is not None:
        worked.append(extras.last_work_date.year)
    return replace(
        extras,
        works_24mo=max(counted, dated) if extras.works_checked is None else extras.works_24mo,
        last_work_year=max(worked, default=None),
        large_collab=_large_collab(years, big, today),
    )


def apply_author_stats(
    items: list[Opportunity], stats: AuthorStats, *, today: date | None = None
) -> list[Opportunity]:
    """Set ``extras.h_index``/``citations`` on LAB items from their author URLs, and the
    freshness fields from their yearly counts (``today`` defaults to each item's
    ``last_checked``, the run's day). A person linked to several OpenAlex profiles (one person
    split by OpenAlex) gets the sum of the citations and yearly counts and the largest
    h-index, dated with that day (``citations_checked``). Items with no stats are unchanged."""
    out: list[Opportunity] = []
    for item in items:
        found = [stats[u] for u in author_urls(item) if u in stats]
        hs = [s.h_index for s in found if s.h_index is not None]
        cites = [s.citations for s in found if s.citations is not None]
        years: dict[int, int] = {}
        for s in found:
            for y, n in s.years:
                years[y] = years.get(y, 0) + n
        bigs = [s.big_works for s in found if s.big_works is not None]
        if item.type is not OppType.LAB or not (hs or cites or years):
            out.append(item)
            continue
        day = today or item.last_checked
        extras = replace(
            item.extras or Enrichment(),
            h_index=max(hs) if hs else None,
            citations=sum(cites) if cites else None,
            citations_checked=day if cites else None,
        )
        if years:
            extras = _fresh_from_years(extras, years, sum(bigs) if bigs else None, day)
        out.append(replace(item, extras=extras))
    return out


# ---- recent works per person (researchers-only view) ----------------------------------------


def _name_tokens(name: str) -> tuple[str, str] | None:
    """(first, last) of a name: degrees after a comma, parentheses, punctuation and middle
    initials dropped, case and accents folded (``faculty.normalized_name``)."""
    tokens = normalized_name(name.split(",")[0]).split()
    return (tokens[0], tokens[-1]) if len(tokens) >= 2 else None


# First-name nicknames (formal and short forms that name the same person). A three-letter
# prefix rule joined different people ("Christine"/"Christopher", "Xiaoyu"/"Xiaoming"), so
# only these pairs count, and only when exactly one record matches (``_matching``).
_NICKNAME_GROUPS: tuple[frozenset[str], ...] = tuple(
    frozenset(g.split())
    for g in (
        "alexander alex",
        "andrew andy drew",
        "anthony tony",
        "benjamin ben",
        "charles charlie chuck",
        "christopher chris",
        "daniel dan danny",
        "david dave",
        "edward ed eddie ted",
        "elizabeth liz beth betsy",
        "frederic frederick fred",
        "gregory greg",
        "james jim jimmy jamie",
        "jeffrey jeff",
        "jennifer jen jenny",
        "jonathan jon",
        "joseph joe",
        "katherine kate katie kathy",
        "kenneth ken",
        "lawrence larry",
        "margaret maggie peggy",
        "matthew matt",
        "michael mike",
        "nathan nathaniel nati nate",
        "nicholas nick",
        "patricia patty trish",
        "patrick pat",
        "peter pete",
        "rebecca becky",
        "richard rich rick dick",
        "robert rob bob bobby",
        "samuel sam",
        "stephen steven steve",
        "susan sue",
        "thomas tom",
        "timothy tim",
        "victoria vicky",
        "william will bill billy",
    )
)


def _nicknames(a: str, b: str) -> bool:
    return a != b and any(a in g and b in g for g in _NICKNAME_GROUPS)


def _same_person(want: tuple[str, str], name: object) -> bool:
    """Same last name and the same first name, or a first initial that agrees."""
    got = _name_tokens(name) if isinstance(name, str) else None
    if got is None or got[1] != want[1]:
        return False
    a, b = sorted((got[0], want[0]), key=len)
    return a == b or (len(a) == 1 and b.startswith(a))


def _nickname_of(want: tuple[str, str], name: object) -> bool:
    got = _name_tokens(name) if isinstance(name, str) else None
    return got is not None and got[1] == want[1] and _nicknames(got[0], want[0])


def _matching(want: tuple[str, str], records: Iterable[object]) -> list[dict[str, Any]]:
    """The records named like ``want`` (``_same_person``); when none is, the single record
    whose first name is a known nickname of it ("Vicky" and "Victoria"). Two nickname matches
    are two different people as far as we can tell: none is taken."""
    found = [r for r in records if isinstance(r, dict)]
    same = [r for r in found if _same_person(want, r.get("display_name"))]
    if same:
        return same
    nick = [r for r in found if _nickname_of(want, r.get("display_name"))]
    return nick if len(nick) == 1 else []


def _recent_total(records: Sequence[dict[str, Any]], since_year: int) -> int | None:
    """Works since ``since_year`` summed over ``records``; None when no record carries a
    ``counts_by_year`` list (OpenAlex said nothing about the years: unknown, not zero)."""
    if not any(isinstance(r.get("counts_by_year"), list) for r in records):
        return None
    return sum(_recent(r, since_year) for r in records)


def _recent(record: dict[str, Any], since_year: int) -> int:
    rows = record.get("counts_by_year")
    if not isinstance(rows, list):
        return 0
    return sum(
        n
        for r in rows
        if isinstance(r, dict)
        and isinstance(y := r.get("year"), int)
        and y >= since_year
        and (n := _count(r.get("works_count"))) is not None
    )


def _author_search(
    client: httpx.Client, name: str, select: str = "id,display_name,counts_by_year"
) -> list[Any]:
    """The /authors records named like ``name`` with a UChicago affiliation."""
    params = {
        "search": name,
        "filter": f"affiliations.institution.id:{'|'.join(UCHICAGO_INSTITUTION_IDS)}",
        "select": select,
        "per-page": "10",
    }
    failure: SourceFailure | None = None  # raised unchained, as in _fetch_page
    try:
        resp = client.get(f"{BASE_URL}/authors", params=params)
        resp.raise_for_status()
        body = _as_dict(resp.json(), "body")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        failure = (_RateLimited if status == 429 else SourceFailure)(
            f"openalex: HTTP {status} for an author search"
        )
    except httpx.HTTPError as exc:
        failure = _fail(f"author search failed: {redact(str(exc))}")
    except ValueError:
        failure = _fail("invalid JSON for an author search")
    if failure is not None:
        raise failure
    return _as_list(body.get("results"), "results")


def recent_work_counts(
    client: httpx.Client,
    people: Mapping[str, tuple[str, Sequence[str]]],
    *,
    since_year: int,
    warnings: list[str],
) -> dict[str, int | None]:
    """OpenAlex works from ``since_year`` on, per person key. ``people`` maps a key to the
    person's name and their OpenAlex author URLs. With author URLs the records are fetched in
    batches; otherwise one UChicago-filtered author search per person, summing the records
    with the same name (OpenAlex splits people). None means unknown: the lookup failed, or
    the search found UChicago authors but none with this name (a name variant), or the
    records carry no yearly counts. After HTTP 429 nothing more is requested; all
    failures give one warning."""
    out: dict[str, int | None] = {key: None for key in people}
    linked = {k: urls for k, (_, urls) in people.items() if urls}
    if linked:
        notes: list[str] = []
        records = {
            r["id"]: r
            for r in _author_records(
                client,
                [u for urls in linked.values() for u in urls],
                "id,counts_by_year",
                notes,
                "recent works",
            )
        }
        warnings += notes
        for key, urls in linked.items():
            found = [records[u] for u in urls if u in records]
            if found:
                out[key] = _recent_total(found, since_year)
    errors: list[str] = []
    wanted = {k: (n, t) for k, (n, urls) in people.items() if not urls and (t := _name_tokens(n))}
    limited = False
    for key, (name, want) in wanted.items():
        if limited:
            break
        try:
            found = _author_search(client, " ".join(name.split(",")[0].split()))
        except _RateLimited as exc:
            errors.append(str(exc))
            limited = True
            continue
        except SourceFailure as exc:
            errors.append(str(exc))
            continue
        mine = _matching(want, found)
        if mine:
            out[key] = _recent_total(mine, since_year)
    if errors:
        stop = "; stopped after the rate limit" if limited else ""
        warnings.append(
            f"OpenAlex recent works: {len(errors)} of {len(wanted)} author searches failed "
            f"(first: {errors[0]}){stop}"
        )
    return out


# ---- what a person works on (people with no profile text) ---------------------------------

MAX_OVERVIEW_TOPICS = 6
MAX_OVERVIEW_WORKS = 8


RateLimited = _RateLimited  # OpenAlex answered HTTP 429: stop asking for this run


def _names(rows: object, key: str, limit: int) -> tuple[str, ...]:
    if not isinstance(rows, list):
        return ()
    found = [r.get(key) for r in rows if isinstance(r, dict)]
    return tuple(
        dict.fromkeys(" ".join(n.split()) for n in found if isinstance(n, str) and n.strip())
    )[:limit]


def author_overview(
    client: httpx.Client, name: str, urls: Sequence[str], *, since_year: int
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(topics, titles)`` of a person's OpenAlex record: the main research topics and their
    most cited works since ``since_year``. The record is found by its author URL, else by a
    UChicago-filtered name search (same first and last name only). ``((), ())`` when nothing is
    found; ``SourceFailure`` (``RateLimited`` for HTTP 429) when OpenAlex fails."""
    ids = sorted({m.group(1) for u in urls if (m := _AUTHOR_URL.fullmatch(u))})
    records: list[Any]
    if ids:
        records = _author_batch(client, ids, "id,display_name,topics")
    else:
        want = _name_tokens(name)
        if want is None:
            return (), ()
        found = _author_search(
            client, " ".join(name.split(",")[0].split()), "id,display_name,topics"
        )
        records = _matching(want, found)
    mine = [r for r in records if isinstance(r, dict) and isinstance(r.get("id"), str)]
    if not mine:
        return (), ()
    topics: list[str] = []
    for r in mine:
        topics += _names(r.get("topics"), "display_name", MAX_OVERVIEW_TOPICS)
    found_ids = {r["id"].rsplit("/", 1)[-1] for r in mine}
    author_ids = "|".join(sorted(i for i in found_ids if _AUTHOR_ID.fullmatch(i)))
    if not author_ids:
        return (), ()
    params = {
        "filter": f"author.id:{author_ids},from_publication_date:{since_year}-01-01",
        "sort": "cited_by_count:desc",
        "select": "title,publication_year",
        "per-page": str(MAX_OVERVIEW_WORKS),
    }
    failure: SourceFailure | None = None
    try:
        resp = client.get(f"{BASE_URL}/works", params=params)
        resp.raise_for_status()
        body = _as_dict(resp.json(), "body")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        failure = (RateLimited if status == 429 else SourceFailure)(
            f"openalex: HTTP {status} for works"
        )
    except httpx.HTTPError as exc:
        failure = _fail(f"works request failed: {redact(str(exc))}")
    except ValueError:
        failure = _fail("invalid JSON for works")
    if failure is not None:
        raise failure
    titles = _names(body.get("results"), "title", MAX_OVERVIEW_WORKS)
    return tuple(dict.fromkeys(topics))[:MAX_OVERVIEW_TOPICS], titles


# ---- a person's own dated works (enrich.facts) --------------------------------------------

HOME_INSTITUTION_IDS = (*UCHICAGO_INSTITUTION_IDS, *PARTNER_INSTITUTION_IDS)
NAMES_PER_SEARCH = 40  # with their short forms well under the 100 values a filter takes
# A search costs ten times a filtered list ($0.001 against $0.0001 of the $1 a day, measured
# 2026-12-22), whatever number of names it holds: names are asked for together.
SEARCH_PAGE = 200
MAX_SEARCH_PAGES = 3
WORKS_PAGE = 50
AUTHORS_LISTED = 100  # a list answer names at most this many authors of a work
# Papers, preprints and books; not datasets, errata, peer reviews, front matter or grants.
WORK_TYPES = ("article", "preprint", "review", "book", "book-chapter", "report")


def _get(client: httpx.Client, path: str, params: dict[str, str], what: str) -> dict[str, Any]:
    """One OpenAlex answer. Failures raise unchained, as in ``_fetch_page``."""
    failure: SourceFailure
    try:
        resp = client.get(f"{BASE_URL}{path}", params=params)
        resp.raise_for_status()
        return _as_dict(resp.json(), "body")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        kind = _RateLimited if status == 429 else SourceFailure
        failure = kind(f"openalex: HTTP {status} for {what}")
    except httpx.HTTPError as exc:
        failure = _fail(f"{what} failed: {redact(str(exc))}")
    except ValueError:
        failure = _fail(f"invalid JSON for {what}")
    raise failure


def _short_id(value: object) -> str:
    return value.rsplit("/", 1)[-1] if isinstance(value, str) else ""


def _at_home(institutions: object) -> bool:
    """One of ``institutions`` (or an organization it belongs to) is the university or a partner."""
    if not isinstance(institutions, list):
        return False
    ids = {
        _short_id(i)
        for inst in institutions
        if isinstance(inst, dict)
        for i in (inst.get("id"), *(inst.get("lineage") or ()))
    }
    return not ids.isdisjoint(HOME_INSTITUTION_IDS)


def _name_forms(want: tuple[str, str]) -> list[str]:
    """First and last name as searched for (a middle initial would have to match too), and with
    each short form of the first name: a search for "William" does not find "Bill"."""
    first, last = want
    short = sorted({n for g in _NICKNAME_GROUPS if first in g for n in g} - {first})
    return [f"{f} {last}" for f in (first, *short)]


_DASH = re.compile(r"\s*[-\u2010-\u2015]\s*")


def _double_given(name: str) -> str:
    """The given name when it is written with a hyphen ("Suo-Fen" of "Suo-Fen Tarn"), else "";
    matching on first and last word alone would call her "Suo Tarn"."""
    first = _DASH.sub("-", name.strip()).split(" ")[0]
    return first.replace("-", "").casefold() if "-" in first else ""


def _can_be(want: tuple[str, str], name: str, shown: str) -> bool:
    """The record shown as ``shown`` can be the person ``name`` (see ``authors_named``)."""
    given = _double_given(name), _double_given(shown)
    if any(given) and given[0] != given[1]:
        return False
    return _same_person(want, shown) or _nickname_of(want, shown)


def authors_named(client: httpx.Client, names: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """For each name, the /authors records of that name (the first name in full or a known short
    form of it, ``_nickname_of``) whose last known institution is the university or a partner. At
    most ``NAMES_PER_SEARCH`` names go into one search. Raises ``SourceFailure``."""
    out: dict[str, list[dict[str, Any]]] = {n: [] for n in names}
    wanted = {n: t for n in names if (t := _name_tokens(n)) is not None and len(t[0]) > 1}
    todo = list(wanted)
    for at in range(0, len(todo), NAMES_PER_SEARCH):
        batch = todo[at : at + NAMES_PER_SEARCH]
        asked = [form for n in batch for form in _name_forms(wanted[n])]
        records: list[Any] = []
        for page in range(1, MAX_SEARCH_PAGES + 1):
            body = _get(
                client,
                "/authors",
                {
                    "filter": f"display_name.search:{'|'.join(asked)},"
                    f"affiliations.institution.id:{'|'.join(HOME_INSTITUTION_IDS)}",
                    "select": "id,display_name,works_count,last_known_institutions,topics",
                    "per-page": str(SEARCH_PAGE),
                    "page": str(page),
                },
                "an author search",
            )
            found = _as_list(body.get("results"), "results")
            records += found
            if len(found) < SEARCH_PAGE:
                break
        here = [
            r
            for r in records
            if isinstance(r, dict)
            and _AUTHOR_URL.fullmatch(str(r.get("id")))
            and _at_home(r.get("last_known_institutions"))
            and len((_name_tokens(str(r.get("display_name"))) or ("",))[0]) > 1
        ]
        for name in batch:
            out[name] = [r for r in here if _can_be(wanted[name], name, r["display_name"])]
    return out


def published_here_as(client: httpx.Client, name: str, today: date) -> bool:
    """Whether a work of the last 24 months names somebody here with this surname and first
    initial, under whatever author record. Asked before a person is called quiet: OpenAlex splits
    people ("Will" and "Wilhelmina") and one half can look idle for years. A list too long to read
    whole counts as yes. Raises ``SourceFailure``."""
    want = _name_tokens(name)
    if want is None:
        return True
    body = _get(
        client,
        "/works",
        {
            "filter": f"raw_author_name.search:{want[1]},"
            f"authorships.institutions.lineage:{'|'.join(HOME_INSTITUTION_IDS)},"
            f"from_publication_date:{window_start(today).isoformat()},"
            f"to_publication_date:{today.isoformat()}",
            "select": "id,authorships",
            "per-page": str(SEARCH_PAGE),
        },
        "a surname check",
    )
    works = [w for w in _as_list(body.get("results"), "results") if isinstance(w, dict)]
    if len(works) >= SEARCH_PAGE:
        return True
    for work in works:
        ships = work.get("authorships")
        for ship in ships if isinstance(ships, list) else ():
            if not isinstance(ship, dict) or not _at_home(ship.get("institutions")):
                continue
            author = ship.get("author")
            shown = author.get("display_name") if isinstance(author, dict) else None
            got = _name_tokens(shown) if isinstance(shown, str) else None
            if got is not None and got[1] == want[1] and got[0][0] == want[0][0]:
                return True
    return False


def _exact_day(value: object) -> date | None:
    """The day a work came out. January 1 is what OpenAlex writes when it knows only the year,
    so it is no date: nothing is shown with a day nobody stated."""
    day = _day(value) if isinstance(value, str) else None
    return None if day is None or (day.month, day.day) == (1, 1) else day


class PersonWorks(NamedTuple):
    """The works of the last 24 months that name the person at the university or a partner:
    ``dated`` the newest with their pages, ``total`` all of them (at least: one page is read).
    ``elsewhere`` counts works of the record that name another place, usually a namesake's."""

    dated: tuple[DatedWork, ...]
    total: int
    elsewhere: int


def _author_at_home(ships: object, ids: Collection[str]) -> bool:
    """The authorship of one of ``ids`` lists the university or a partner. An author missing from
    a list cut at ``AUTHORS_LISTED`` names is taken on the record's word."""
    rows = [s for s in ships if isinstance(s, dict)] if isinstance(ships, list) else []
    mine = [
        s for s in rows if isinstance(a := s.get("author"), dict) and _short_id(a.get("id")) in ids
    ]
    if not mine:
        return len(rows) >= AUTHORS_LISTED
    return any(_at_home(s.get("institutions")) for s in mine)


def person_works(client: httpx.Client, urls: Iterable[str], today: date) -> PersonWorks:
    """What the authors ``urls`` (one person) published in the window. A record often holds a
    namesake's papers too, so a work counts only when it lists the person here (measured on seven
    records, 2026-12-22: the works that did not were other people's, or from an earlier post).
    Raises ``SourceFailure``."""
    ids = sorted({m.group(1) for u in urls if (m := _AUTHOR_URL.fullmatch(u))})
    body = _get(
        client,
        "/works",
        {
            "filter": f"author.id:{'|'.join(ids)},"
            f"from_publication_date:{window_start(today).isoformat()},"
            f"to_publication_date:{today.isoformat()},is_retracted:false,"
            f"type:{'|'.join(WORK_TYPES)}",
            "select": "id,doi,display_name,publication_date,authorships",
            "sort": "publication_date:desc",
            "per-page": str(WORKS_PAGE),
        },
        "a person's works",
    )
    seen: set[str] = set()
    dated: list[DatedWork] = []
    elsewhere = 0
    for raw in _as_list(body.get("results"), "results"):
        work = raw if isinstance(raw, dict) else {}
        title = " ".join((_text(work, "display_name") or "").split())
        page = _text(work, "doi") or _text(work, "id") or ""
        if not title or not page.startswith("https://"):
            continue
        if not _author_at_home(work.get("authorships"), ids):
            elsewhere += 1
            continue
        if title.casefold() in seen:
            continue  # a preprint and its paper: the newest stands for both
        seen.add(title.casefold())
        day = _exact_day(work.get("publication_date"))
        if day is not None:
            dated.append(DatedWork(title, day, page))
    newest = sorted(dated, key=lambda w: w.date, reverse=True)[:MAX_RECENT_WORKS]
    return PersonWorks(tuple(newest), len(seen), elsewhere)
