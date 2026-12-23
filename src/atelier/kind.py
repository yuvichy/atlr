"""What a program is, in one verb and one noun (P15), and what its date means.

The verb says what you do: ``apply``, ``attend`` or ``compete``. The noun says what it is
("fellowship", "REU", "hackathon"), at most 12 characters, from one fixed list. When the noun
would only repeat the verb (a competition, an event, "other") there is none, and the cell is the
verb alone.

The source, in order: the evidence-read reachability row (``reach_kind``/``reach_subtype``),
else a fixed map from the item's ``opp_type`` and ``type``. The map lives here, not in a config
file, because it is a classification and not a preference.

``date_role`` says what the item's one date is: ``"happens"`` (the day the thing takes place:
calendar talks and campus events, and catalogue events whose date text names no apply or
register date, or whose reading's dates hold it), ``"closes"`` (an application or entry
deadline) or None (no date, or the evidence does not decide). The page prints ``on Mar 19``
only for ``"happens"``.
"""

import re
from collections.abc import Mapping
from datetime import date
from typing import Any

from atelier.program_dates import program_span

VERBS = ("apply", "attend", "compete")

#: Every noun the page can print (each at most 12 characters).
NOUNS = (
    "REU",
    "fellowship",
    "internship",
    "research",
    "school",
    "course",
    "bootcamp",
    "scholarship",
    "grant",
    "travel grant",
    "conference",
    "workshop",
    "talk",
    "hackathon",
    "insight day",
    "residency",
    "program",
    "role",
)

# A reachability subtype is free text ("research program (REU)", "summer school", "trading
# competition"): the first rule whose pattern matches names the noun. None: the verb alone.
_SUBTYPE_RULES: tuple[tuple[str, str | None], ...] = (
    (r"travel (?:grant|award|fund|stipend)|conference travel", "travel grant"),
    (r"\breu\b", "REU"),
    (r"insight|discover|first-year|spring week", "insight day"),
    (r"hack|datathon", "hackathon"),
    (r"competition|contest|olympiad|challenge|prize|case comp", None),
    (r"fellow", "fellowship"),
    (r"intern|co-op", "internship"),
    (r"scholar", "scholarship"),
    (r"bootcamp|intensive", "bootcamp"),
    (r"residen", "residency"),
    (r"\bschool\b|institute", "school"),
    (r"course|class|academy|reading group", "course"),
    (r"conference|summit|forum|symposium|congress|convention|expo", "conference"),
    (r"workshop|retreat", "workshop"),
    (r"seminar|talk|lecture|colloqui|panel|info(?:rmation)? session", "talk"),
    (r"grant|award|funding|stipend|loan", "grant"),
    (r"research", "research"),
    (r"\bjob\b|position|\brole\b|assistant|ambassador|volunteer", "role"),
    (r"program|accelerator|incubator|cohort", "program"),
)

# opp_type → (verb, noun), when no reachability row says better.
_OPP_TYPES: dict[str, tuple[str, str | None]] = {
    "hackathon": ("compete", "hackathon"),
    "competition": ("compete", None),
    "bootcamp": ("apply", "bootcamp"),
    "course": ("apply", "course"),
    "first_year_program": ("apply", "program"),
    "internship": ("apply", "internship"),
    "research_program": ("apply", "research"),
    "scholarship": ("apply", "scholarship"),
    "fellowship": ("apply", "fellowship"),
    # a travel grant is an application, whatever the conference
    "conference_travel": ("apply", "travel grant"),
    "grant": ("apply", "grant"),
    "credits_tools": ("apply", "credits"),
    "study_abroad": ("apply", "program"),
    "seminar": ("attend", "talk"),
    "workshop": ("attend", "workshop"),
    "conference": ("attend", "conference"),
    "info_session": ("attend", "talk"),
    "panel": ("attend", "talk"),
    "research_fair": ("attend", None),
}
# talks are "attend" only when the item is an event (a "talk" position is not)
_TALK_TYPES = ("talk", "lecture", "colloquium")
# the calendars whose date is the day of the event (talks.py, campus_events.py)
CALENDAR_SOURCES = ("UChicago events calendar", "UChicago campus events")
_TYPE_NOUN = {"position": "role", "funding": "grant"}
_CLOSES_TEXT = re.compile(
    r"\b(?:apply|applications?|register|registration|rsvp|deadline|due|submit|submissions?|"
    r"sign[- ]?up|nominat\w*|entr(?:y|ies)|closes?)\b",
    re.IGNORECASE,
)


def subtype_noun(subtype: str) -> str | None:
    """The noun for a reachability subtype, or None when it would repeat the verb."""
    low = subtype.lower()
    for pattern, noun in _SUBTYPE_RULES:
        if re.search(pattern, low):
            return noun
    return None


def is_calendar(item: dict[str, Any]) -> bool:
    """A talk or campus event off a calendar: its date is the day it happens."""
    if item.get("type") != "event":
        return False
    sources = item.get("sources") or ()
    return (
        item.get("category") == "campus_event"
        or any(s in CALENDAR_SOURCES for s in sources)
        or bool(item.get("speakers"))
    )


def kind_of(
    item: dict[str, Any], reach_kind: str | None = None, reach_subtype: str | None = None
) -> dict[str, str | None] | None:
    """``{"verb", "noun"}`` for a program (noun None: the verb alone), None for a person.

    A reachability row's kind wins; its subtype gives the noun when it names one (else the
    fixed map's noun for the item's own type)."""
    if item.get("type") == "lab":
        return None
    verb, noun = _fallback(item)
    if reach_kind in VERBS:
        verb = reach_kind
        sub = subtype_noun(reach_subtype) if reach_subtype else None
        # "other" names nothing: an application keeps the noun of its own type (D103)
        blank = _repeats(reach_subtype) and not (verb == "apply" and noun)
        noun = sub if sub is not None or blank else noun
    # a talk you apply to is days of seminars, not something you walk into (D103)
    if verb == "apply" and noun == "talk":
        noun = "seminar"
    return {"verb": verb, "noun": noun}


def _repeats(subtype: str | None) -> bool:
    """A subtype that only repeats its verb (a competition, an event, "other")."""
    if not subtype:
        return False
    low = subtype.lower()
    return bool(re.search(r"competition|contest|olympiad|challenge|prize|\bevent\b|other", low))


def _fallback(item: dict[str, Any]) -> tuple[str, str | None]:
    opp = item.get("opp_type")
    kind = item.get("type")
    if isinstance(opp, str) and opp in _OPP_TYPES:
        return _OPP_TYPES[opp]
    if kind == "event" and (opp in _TALK_TYPES or is_calendar(item)):
        return "attend", "talk" if opp in _TALK_TYPES else None
    return "apply", _TYPE_NOUN.get(str(kind)) if opp in (None, "other") else "program"


def kind_text(kind: dict[str, str | None] | None) -> str:
    """``apply · fellowship``, or the verb alone; "" for none."""
    if not kind:
        return ""
    verb = kind.get("verb") or ""
    noun = kind.get("noun")
    return f"{verb} · {noun}" if noun else verb


def date_role(item: dict[str, Any], reading: Mapping[str, Any] | None = None) -> str | None:
    """``"happens"``, ``"closes"`` or None (no date, or the evidence does not decide).

    A catalogue event whose own date text is empty is decided by its reachability
    ``reading``: a date inside the dates the reading's duration names is the day it happens
    (for an attend or compete reading), a date before them closes, and an apply reading's
    date closes."""
    if item.get("type") == "lab" or not item.get("deadline"):
        return None
    if item.get("deadline_kind") == "placeholder":
        return None
    if is_calendar(item):
        return "happens"
    if item.get("type") == "event" and item.get("origin") == "catalogue":
        assessment = item.get("assessment") or {}
        text = assessment.get("deadline_text") or item.get("evidence_quote") or ""
        if not text.strip():
            return _role_from_reading(str(item["deadline"]), reading)
        return "closes" if _CLOSES_TEXT.search(text) else "happens"
    return "closes"


def _role_from_reading(deadline: str, reading: Mapping[str, Any] | None) -> str | None:
    if not reading:
        return None
    try:
        day = date.fromisoformat(deadline[:10])
    except ValueError:
        return None
    span = program_span(str(reading.get("duration") or ""), day)
    if span is not None and day < span.start:
        return "closes"
    if span is not None and day <= span.end and reading.get("kind") in ("attend", "compete"):
        return "happens"
    return "closes" if reading.get("kind") == "apply" and span is None else None
