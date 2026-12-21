"""Devpost hackathons through Devpost's public JSON listing (``/api/hackathons``).

``devpost.com/hackathons`` itself sits behind a Cloudflare check, but the JSON the page is built
from does not: ``GET /api/hackathons?status[]=upcoming&status[]=open&page=N`` returns nine
hackathons a page plus ``meta.total_count`` (observed 2026-12-20: 149 hackathons, HTTP 200,
robots.txt of devpost.com is ``Disallow:`` empty for ``*``). It is read through the polite
``Fetcher`` (robots.txt, delay, generic User-Agent), one page after another, at most MAX_PAGES.

Each hackathon becomes one EVENT with ``opp_type = "hackathon"``; its title, own page, the end of
its submission period (the deadline: ``submission_period_dates`` reads "Sep 29 - Dec 16, 2026",
"Dec 16 - 28, 2026" or "Mar 20, 2027"), themes (as fields), organiser, place and prize pool.
"""

import json
import logging
import re
from dataclasses import replace
from datetime import date
from html import unescape
from typing import Any
from urllib.parse import urlsplit

from atelier.collectors.fetch import Fetcher
from atelier.collectors.public import Source
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    canonical_url,
    make_id,
    make_opportunity,
)

log = logging.getLogger(__name__)

MAX_PAGES = 25  # Devpost lists ~9 a page; 149 open or upcoming hackathons are ~17 pages
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1
    )
}
_END = re.compile(r"^(?:(?P<month>[A-Z][a-z]{2})\s+)?(?P<day>\d{1,2}),\s*(?P<year>\d{4})$")
_START_MONTH = re.compile(r"^([A-Z][a-z]{2})\b")
_TAGS = re.compile(r"<[^>]+>")
_ZERO_PRIZE = re.compile(r"[^\d]*0+[^\d]*$")


def submission_end(text: str) -> date | None:
    """The last day of a submission period such as "Sep 29 - Dec 16, 2026", "Dec 16 - 28, 2026"
    (month taken from the start) or "Mar 20, 2027"; None for anything else."""
    parts = [p.strip() for p in text.split(" - ")]
    found = _END.match(parts[-1])
    if found is None:
        return None
    month = found["month"] or (_START_MONTH.match(parts[0]) or [None, None])[1]
    if month not in _MONTHS:
        return None
    try:
        return date(int(found["year"]), _MONTHS[month], int(found["day"]))
    except ValueError:
        return None


def _prize(raw: object) -> str | None:
    """ "$<span data-currency-value>120,000</span>" -> "$120,000"; None when zero or missing."""
    text = " ".join(unescape(_TAGS.sub("", raw if isinstance(raw, str) else "")).split())
    return None if not text or _ZERO_PRIZE.match(text) else text


def _item(entry: dict[str, Any], source: Source, today: date) -> Opportunity | None:
    title, url = entry.get("title"), entry.get("url")
    if not isinstance(title, str) or not title.strip() or not isinstance(url, str):
        return None
    host = (urlsplit(url).hostname or "").lower()
    if not url.startswith("https://") or not (
        host == "devpost.com" or host.endswith(".devpost.com")
    ):
        return None  # only Devpost's own pages are linked
    period = entry.get("submission_period_dates")
    period = period if isinstance(period, str) else ""
    end = submission_end(period)
    located = entry.get("displayed_location")
    place = located.get("location") if isinstance(located, dict) else None
    themes = tuple(
        t["name"].strip().lower()
        for t in entry.get("themes") or []
        if isinstance(t, dict) and isinstance(t.get("name"), str)
    )
    organiser = entry.get("organization_name")
    prize = _prize(entry.get("prize_amount"))
    bits = [
        place if isinstance(place, str) else None,
        f"{prize} in prizes" if prize else None,
        f"by {organiser}" if isinstance(organiser, str) and organiser else None,
    ]
    item = make_opportunity(
        id=make_id(title.strip(), key_url=canonical_url(url)),
        type=OppType.EVENT,
        title=title.strip(),
        today=today,
        source_urls=(canonical_url(url),),
        deadline=end,
        deadline_kind=DeadlineKind.REAL if end else DeadlineKind.NONE,
        evidence_quote=f"Submission period: {period}" if end else None,
        fields=tuple(dict.fromkeys((*source.fields, *themes))),
        paid=None,
        sources=(source.name,),
        general=source.general,
    )
    return replace(
        item,
        opp_type="hackathon",
        organisation=organiser if isinstance(organiser, str) and organiser else "Devpost",
        description=" · ".join(b for b in bits if b) or None,
    )


def _safe_item(entry: dict[str, Any], source: Source, today: date) -> Opportunity | None:
    """``_item``, or None when one hackathon has a wrong-typed field (it must not cost the rest)."""
    try:
        return _item(entry, source, today)
    except (TypeError, AttributeError, ValueError, KeyError) as exc:
        log.warning("%s: skipped a malformed hackathon: %s", source.name, exc)
        return None


def parse_page(text: str, source: Source, today: date) -> tuple[list[Opportunity], int | None]:
    """One API response: its hackathons and ``meta.total_count`` (None when absent).
    A response that is not the expected JSON raises SourceFailure."""
    try:
        data = json.loads(text)
        entries = data["hackathons"]
        total = (data.get("meta") or {}).get("total_count")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SourceFailure(f"{source.name}: not the Devpost hackathons JSON: {exc}") from exc
    if not isinstance(entries, list):
        raise SourceFailure(f"{source.name}: not the Devpost hackathons JSON")
    items = [i for e in entries if isinstance(e, dict) and (i := _safe_item(e, source, today))]
    return items, total if isinstance(total, int) else None


def devpost_api(fetcher: Fetcher, source: Source, today: date) -> list[Opportunity]:
    """Every open or upcoming hackathon, page by page until a page is empty, ``total_count`` is
    reached or MAX_PAGES. A failure on the first page raises; a later one keeps what was read."""
    found: list[Opportunity] = []
    seen = 0
    for page in range(1, MAX_PAGES + 1):
        url = source.url if page == 1 else f"{source.url}&page={page}"
        try:
            text = fetcher.text(source.name, url)
            items, total = parse_page(text, source, today)
        except SourceFailure as exc:
            if page == 1:
                raise
            log.warning("%s: page %d failed, keeping the %d read: %s", source.name, page, seen, exc)
            break
        if not items:
            break
        found += items
        seen += len(items)
        if total is not None and seen >= total:
            break
    return found


API_PARSERS = {"devpost_api": devpost_api}
