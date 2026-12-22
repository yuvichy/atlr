"""Whole-list tidying before the site (audit of site/data.json, 2026-12-21).

``tidy`` runs once carried and added items have joined this run's: junk is dropped
(``is_junk``), gatherings that a feed typed as positions become events
(``retype_gatherings``), dates about a year or more ahead are unconfirmed
(``unconfirm_distant``), then repeats are folded (``normalize_repeats.fold_repeats``).

A source's REAL date more than ``FAR_DAYS`` ahead is unconfirmed: Devpost listed "Jan 07 - 09,
2028" and "Dec 20, 2027" for hackathons due within weeks, and a board gave a job 2028-09-30.
The date is kept (it may be right) but never shown as confirmed; catalogue dates are curated
and stay as they are. Nothing here moves a date to another year.

Junk (``is_junk``; labs are never junk, ``people_dedupe`` owns them) is narrow on purpose, like
``discovery._LIST_TITLE``: a page that lists other opportunities (a title starting "List of",
naming a job, jobs, opportunities or career board, or a talent directory to submit a profile
to), and a hackathon whose title is only a test marker ("hacks test", "Testing hackathon";
never "Turing Test Hackathon") or a single lowercase word without
"hack" or "jam" in it ("plus", "evensonarisnord": Devpost drafts left public).

A gathering (``is_gathering``) is a page on an event platform (``EVENT_HOSTS``: Luma, Partiful,
Eventbrite, Meetup) or a title that names one: a webinar, an info session, a title starting
"Meetup", or a title ending in "call" ("PauseExample Arcadia First Country Call", "Monthly
community call"; never "Open Call" or "Call for Proposals", which ask for applications). Only
positions are retyped, never a catalogue entry (curated by hand).
"""

import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from urllib.parse import urlsplit

from atelier.catalogue import SOURCE_NAME as CATALOGUE_SOURCE
from atelier.models import DeadlineKind, Opportunity, OppType
from atelier.normalize_repeats import fold_repeats

# Event platforms: a page there is a gathering, whatever a feed called it.
EVENT_HOSTS = ("luma.com", "lu.ma", "partiful.com", "meetup.com")
# Eventbrite runs a site per country (eventbrite.com, eventbrite.co.uk, eventbrite.de).
_EVENTBRITE = re.compile(r"^eventbrite\.[a-z.]+$")
_GATHERING_TITLE = re.compile(
    r"\bwebinars?\b|\binfo(?:rmation)?\s+sessions?\b|^meetups?\b|(?<!\bopen\s)\bcalls?\s*$",
    re.IGNORECASE,
)

_LIST_PAGE = re.compile(
    r"^(?:an?\s+)?list\s+of\b|\b(?:jobs?|opportunit(?:y|ies)|careers?)\s+boards?\b"
    r"|\btalent\s+directory\b",
    re.IGNORECASE,
)
# A test page's title is "test" or "testing" plus at most two generic words ("hacks test",
# "Testing hackathon", "My Test Event"); "Turing Test Hackathon" names a real event.
_TEST_WORD = re.compile(r"test(?:ing)?")
_TEST_FILLER = frozenset(
    {"a", "my", "the", "hack", "hacks", "hackathon", "event", "page", "draft", "demo", "devpost"}
)


def _test_title(title: str) -> bool:
    words = re.findall(r"[a-z0-9]+", title.casefold())
    tests = [w for w in words if _TEST_WORD.fullmatch(w)]
    return len(tests) == 1 and len(words) <= 3 and set(words) - set(tests) <= _TEST_FILLER


_PLACEHOLDER = re.compile(r"[a-z]+")
_NAMED = re.compile(r"hack|jam")


def is_junk(item: Opportunity) -> bool:
    """Whether the item is a listing page or a test or placeholder hackathon (see the module
    docstring)."""
    if item.type is OppType.LAB:
        return False
    title = item.title.strip()
    if _LIST_PAGE.search(title):
        return True
    if item.opp_type != "hackathon":
        return False
    placeholder = _PLACEHOLDER.fullmatch(title) and not _NAMED.search(title)
    return bool(_test_title(title) or placeholder)


# About eleven months: a feed's date further ahead is more likely a wrong year than a plan.
FAR_DAYS = 330


def unconfirm_distant(items: list[Opportunity], today: date) -> list[Opportunity]:
    """``items`` with each non-catalogue REAL date more than ``FAR_DAYS`` ahead unconfirmed."""
    return [
        replace(item, deadline_kind=DeadlineKind.UNCONFIRMED)
        if item.deadline_kind is DeadlineKind.REAL
        and item.deadline is not None
        and (item.deadline - today).days > FAR_DAYS
        and CATALOGUE_SOURCE not in item.sources
        else item
        for item in items
    ]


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
    kept = [item for item in items if not is_junk(item)]
    kept = unconfirm_distant(retype_gatherings(kept), today)
    return fold_repeats(kept, today=today, listing_urls=listing_urls)
