"""Whole-list tidying before the site (audit of site/data.json, 2026-12-21).

``tidy`` runs once carried and added items have joined this run's: gatherings that a feed typed
as positions become events (``retype_gatherings``), then repeats are folded
(``normalize_repeats.fold_repeats``).

A gathering (``is_gathering``) is a page on an event platform (``EVENT_HOSTS``: Luma, Partiful,
Eventbrite, Meetup) or a title that names one: a webinar, an info session, a title starting
"Meetup", or a title ending in "call" ("Redacted Program", "Monthly
community call"; never "Open Call" or "Call for Proposals", which ask for applications). Only
positions are retyped, never a catalogue entry (curated by hand).
"""

import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from urllib.parse import urlsplit

from atelier.catalogue import SOURCE_NAME as CATALOGUE_SOURCE
from atelier.models import Opportunity, OppType
from atelier.normalize_repeats import fold_repeats

# Event platforms: a page there is a gathering, whatever a feed called it.
EVENT_HOSTS = ("luma.com", "lu.ma", "partiful.com", "meetup.com")
# Eventbrite runs a site per country (eventbrite.com, eventbrite.co.uk, eventbrite.de).
_EVENTBRITE = re.compile(r"^eventbrite\.[a-z.]+$")
_GATHERING_TITLE = re.compile(
    r"\bwebinars?\b|\binfo(?:rmation)?\s+sessions?\b|^meetups?\b|(?<!\bopen\s)\bcalls?\s*$",
    re.IGNORECASE,
)


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def _event_host(host: str) -> bool:
    return bool(_EVENTBRITE.match(host)) or any(
        host == h or host.endswith(f".{h}") for h in EVENT_HOSTS
    )


def is_gathering(item: Opportunity) -> bool:
    """Whether the item is a talk, meetup, webinar or call (see the module docstring)."""
    if any(_event_host(_host(u)) for u in item.source_urls):
        return True
    return bool(_GATHERING_TITLE.search(item.title.strip()))


def retype_gatherings(items: list[Opportunity]) -> list[Opportunity]:
    """``items`` with each gathering typed as a position (and not from the catalogue) made an
    event; everything else as it was."""
    return [
        replace(item, type=OppType.EVENT)
        if item.type is OppType.POSITION
        and CATALOGUE_SOURCE not in item.sources
        and is_gathering(item)
        else item
        for item in items
    ]


def tidy(
    items: list[Opportunity], *, today: date, listing_urls: Iterable[str] = ()
) -> list[Opportunity]:
    """``items`` tidied for the site (see the module docstring)."""
    return fold_repeats(retype_gatherings(items), today=today, listing_urls=listing_urls)
