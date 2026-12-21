"""MLH's hackathon season list (mlh.com/seasons/<year>/events; mlh.io redirects there).

Checked 2026-12-21: robots.txt of mlh.com disallows only account, admin and invite paths
(``Allow: /``) and carries no rule against reading the list. The page is an Inertia app: the
first page of events sits in the HTML as ``<script data-page="app" type="application/json">``
(``props.upcomingEvents``, 24 events, with ``scrollProps`` naming the next page); the page's own
infinite scroll then asks the same URL with ``?upcoming_page=N`` and the Inertia headers
(``X-Inertia: true``, the page ``version`` and a partial-data request for ``upcomingEvents``)
and gets plain JSON. The adapter does exactly that through the polite ``Fetcher``, page by page
until ``nextPage`` is empty, at most MAX_PAGES (61 events, 3 pages on 2026-12-21).
Edit the year in the registry URL when MLH opens the next season.

Each event becomes one EVENT with ``opp_type = "hackathon"``. MLH lists no application deadline,
so (as for other events) ``deadline`` is the event's own start date, REAL, and ``evidence_quote``
quotes the date range MLH shows. The list never says that travel is reimbursed, so nothing is
marked as such; focus tags such as "Women Only" or "High School Students Only" become
restrictions. Events that have already ended are dropped.
"""

import json
import logging
import re
from dataclasses import replace
from datetime import date, datetime
from typing import Any

from atelier.collectors.boards import clean_url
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

MAX_PAGES = 15  # 24 events a page; a whole season is a handful of pages
_DATA_PAGE = re.compile(r'<script data-page="app" type="application/json">(.*?)</script>', re.S)
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_RANGE_START = re.compile(r"^([A-Z]{3})\s+(\d{1,2})\b")
_ONLY = re.compile(r"\bonly\b|focused", re.IGNORECASE)
_FORMATS = {"physical": "In person", "digital": "Online", "hybrid": "Hybrid"}


def _timestamp(raw: object) -> date | None:
    try:
        return (
            datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
            if isinstance(raw, str)
            else None
        )
    except ValueError:
        return None


def start_day(starts: date, date_range: object) -> date:
    """The first day of the event as MLH shows it ("JAN 08 - 10"): the timestamp is UTC and can
    fall on the next day, so the month and day are read from the range (the year from the
    timestamp, moved by a year if the range is a Dec/Jan neighbour); the timestamp's own date
    when the range cannot be read."""
    found = _RANGE_START.match(date_range) if isinstance(date_range, str) else None
    if found is None or found[1] not in _MONTHS:
        return starts
    month, day = _MONTHS.index(found[1]) + 1, int(found[2])
    best: date | None = None
    for year in (starts.year - 1, starts.year, starts.year + 1):
        try:
            cand = date(year, month, day)
        except ValueError:
            continue
        if best is None or abs((cand - starts).days) < abs((best - starts).days):
            best = cand
    return best if best is not None and abs((best - starts).days) <= 2 else starts


def _item(event: dict[str, Any], source: Source, today: date) -> Opportunity | None:
    name, slug = event.get("name"), event.get("slug")
    starts, ends = _timestamp(event.get("startsAt")), _timestamp(event.get("endsAt"))
    if not isinstance(name, str) or not name.strip() or starts is None:
        return None
    if (ends or starts) < today:
        return None
    site = event.get("websiteUrl")
    url = clean_url(site) if isinstance(site, str) else None
    if url is None and isinstance(slug, str) and re.fullmatch(r"[a-z0-9-]+", slug):
        url = f"https://www.mlh.com/events/{slug}"
    if url is None:
        return None
    first = start_day(starts, event.get("dateRange"))
    shown = event.get("dateRange") if isinstance(event.get("dateRange"), str) else None
    custom = event.get("customFields")
    focus = tuple(
        t.strip()
        for v in (custom.values() if isinstance(custom, dict) else ())
        for t in (v if isinstance(v, list) else [])
        if isinstance(t, str) and t.strip()
    )
    place = event.get("location")
    how = _FORMATS.get(str(event.get("formatType")), None)
    organiser = event.get("organizationName")
    bits = [
        how,
        place if isinstance(place, str) and place else None,
        shown,
        ", ".join(focus) or None,
    ]
    item = make_opportunity(
        id=make_id(name.strip(), key_url=url),
        type=OppType.EVENT,
        title=name.strip(),
        today=today,
        source_urls=(url,),
        deadline=first,
        deadline_kind=DeadlineKind.REAL,
        evidence_quote=f"MLH lists the event on {shown} {first.year}" if shown else None,
        fields=tuple(dict.fromkeys((*source.fields, *(f.lower() for f in focus)))),
        restrictions=tuple(f for f in focus if _ONLY.search(f)),
        paid=None,
        sources=(source.name,),
        general=source.general,
    )
    return replace(
        item,
        opp_type="hackathon",
        organisation=organiser
        if isinstance(organiser, str) and organiser
        else "Major League Hacking",
        description=" · ".join(b for b in bits if b) or None,
        apply_url=url,
        apply_source="page",
    )


def _events(props: object, where: str) -> list[Any]:
    events = props.get("upcomingEvents") if isinstance(props, dict) else None
    if not isinstance(events, list):
        raise SourceFailure(f"{where}: no upcomingEvents list")
    return events


def _next_page(data: dict[str, Any]) -> int | None:
    scroll = data.get("scrollProps")
    scroll = scroll.get("upcomingEvents") if isinstance(scroll, dict) else None
    nxt = scroll.get("nextPage") if isinstance(scroll, dict) else None
    return nxt if isinstance(nxt, int) and not isinstance(nxt, bool) else None


def parse_first(html: str, source: Source) -> tuple[list[Any], str, int | None]:
    """The first page of events, the page ``version`` and the next page number from the HTML.
    SourceFailure when the Inertia payload is missing or changed."""
    found = _DATA_PAGE.search(html)
    try:
        if found is None:
            raise ValueError("no data-page script")
        data = json.loads(found[1])
        version = data["version"]
        events = _events(data["props"], source.name)
    except (ValueError, KeyError, TypeError, SourceFailure) as exc:
        raise SourceFailure(f"{source.name}: not the MLH events page: {exc}") from exc
    if not isinstance(version, str):
        raise SourceFailure(f"{source.name}: the events page has no version")
    return events, version, _next_page(data)


def parse_more(text: str, source: Source) -> tuple[list[Any], int | None]:
    """A later page (Inertia JSON): its events and the next page number."""
    try:
        data = json.loads(text)
        return _events(data["props"], source.name), _next_page(data)
    except (ValueError, KeyError, TypeError, SourceFailure) as exc:
        raise SourceFailure(f"{source.name}: not an MLH events page: {exc}") from exc


def mlh_events(fetcher: Fetcher, source: Source, today: date) -> list[Opportunity]:
    """Every upcoming event of the season list, page by page (at most MAX_PAGES). A failure on
    the first page raises; a later one keeps what was read."""
    events, version, nxt = parse_first(fetcher.text(source.name, source.url), source)
    headers = {
        "X-Inertia": "true",
        "X-Inertia-Version": version,
        "X-Inertia-Partial-Component": "SeasonEvents/Index",
        "X-Inertia-Partial-Data": "upcomingEvents",
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "text/html, application/xhtml+xml",
    }
    read = 1
    while nxt is not None and read < MAX_PAGES:
        try:
            more, nxt = parse_more(
                fetcher.text(source.name, f"{source.url}?upcoming_page={nxt}", headers=headers),
                source,
            )
        except SourceFailure as exc:
            log.warning(
                "%s: page %d failed, keeping the earlier ones: %s", source.name, read + 1, exc
            )
            break
        events += more
        read += 1
    found: dict[str, Opportunity] = {}
    for event in events:
        if isinstance(event, dict) and (item := _item(event, source, today)):
            found.setdefault(item.id, item)
    return list(found.values())


API_PARSERS = {"mlh_events": mlh_events}
