"""Events that repeat.

A calendar lists every day of an exhibition, and every session of a workshop that repeats, as an
event of its own. Those with the same name by the same organizer are the dates of one event. A name
is compared without its own date and session number; "Part 1" and "Part 2" are two events. Contests,
and events with no name in common, never belong together.

The state and the site keep every date as an item of its own, with its own marks: each carries the
event's ``series_id``, and ``dates_ahead`` gives the dates that are left. The page draws them as one
row only while it lists what is worth it (``site/worth.js``). The rating step asks about an event
once: ``fold_series`` makes one item of its dates.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date

from atelier.models import Opportunity, OppType, Status
from atelier.search_index import normalize

ONCE = ("hackathon", "competition")
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_OWN_DATE = re.compile(
    rf"\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?\b"
    rf"|\d{{1,2}}(?:st|nd|rd|th)? {_MONTH}\b|20\d\d\b|(?:session|date|day|showing) \d{{1,2}}\b)"
)


def series_name(title: str) -> str:
    """``title`` without its own date, weekday, year and session number."""
    return " ".join(_OWN_DATE.sub(" ", normalize(title)).split())


def series_id(item: Opportunity) -> str | None:
    """The id that every date of an event shares, also the ones still to come; None for what is
    no event, a contest, and a name that is only a date."""
    name = series_name(item.title)
    if item.type is not OppType.EVENT or item.opp_type in ONCE or not name:
        return None
    body = json.dumps([name, normalize(item.organisation or "")], ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _repeating(items: Iterable[Opportunity], today: date) -> list[list[Opportunity]]:
    """The dates still ahead of each event that has two or more, soonest first."""
    groups: dict[str, list[Opportunity]] = {}
    for item in items:
        if item.status is not Status.ACTIVE or item.deadline is None or item.deadline < today:
            continue
        key = series_id(item)
        if key is not None:
            groups.setdefault(key, []).append(item)
    return [
        sorted(found, key=lambda i: (i.deadline or date.max, i.id))
        for found in groups.values()
        if len({i.deadline for i in found}) > 1
    ]


def dates_ahead(
    items: Iterable[Opportunity], today: date
) -> dict[str, list[dict[str, str | None]]]:
    """By the id of each date of a repeating event, all its dates: ``{date, id, url}``."""
    out: dict[str, list[dict[str, str | None]]] = {}
    for found in _repeating(items, today):
        dates = [
            {"date": str(i.deadline), "id": i.id, "url": next(iter(i.source_urls), None)}
            for i in found
        ]
        out.update({i.id: dates for i in found})
    return out


def _others(ids: Iterable[str], own: str) -> tuple[str, ...]:
    return tuple(i for i in dict.fromkeys(ids) if i != own)


def fold_series(items: list[Opportunity], today: date) -> list[Opportunity]:
    """``items`` with each repeating event as one, in the place of its first copy: the text of its
    next date and the id of its last, the one that stays longest; the other ids are its
    ``merged_ids``."""
    row: dict[str, Opportunity] = {}
    for found in _repeating(items, today):
        own = found[-1].id
        one = replace(
            found[0],
            id=own,
            merged_ids=_others((m for i in found for m in (i.id, *i.merged_ids)), own),
            former_ids=_others((f for i in found for f in i.former_ids), own),
        )
        row.update({i.id: one for i in found})
    out: dict[str, Opportunity] = {}
    for item in items:
        one = row.get(item.id, item)
        out.setdefault(one.id, one)
    return list(out.values())
