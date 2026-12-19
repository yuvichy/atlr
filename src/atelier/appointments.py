"""Faculty status: is this person core UChicago faculty the student can join?

Every person (LAB item) gets ``faculty_status`` and, unless core, a short ``faculty_note``
(``apply_faculty_status``, run by ``rank``). The site reads these two fields to pin non-core
people in a separate group at the bottom, whatever the sort.

Values (``STATUSES``), decided from data only, first match wins:

* "unverified": found only through OpenAlex and passed only its affiliation test, or kept for
  the user's tracking (``faculty_check`` "affiliation" or "tracked");
* "elsewhere": the profile summary names another primary academic home ("his main academic
  home is Westbrook University", "primary appointment at Argonne"), or every directory
  the person is on is an outside one (``FacultyStatus.outside_directories``, e.g. TTIC-only);
* "emeritus", "visiting", "adjunct" (adjunct, adjoint, courtesy, affiliated): from the
  person's verified title (``profile.title``, ``extras.title``) or a phrase in the profile
  summary ("visiting professor", "courtesy appointment");
* "core": everyone else.

Configurable in ``[faculty_status]`` (``atelier.profile.FacultyStatus``): ``enabled = false``
marks no one except "unverified" (the faculty check's own label).
"""

import re
from dataclasses import replace

from atelier.models import Opportunity, OppType
from atelier.profile import FacultyStatus

CORE = "core"
ELSEWHERE = "elsewhere"
ADJUNCT = "adjunct"
EMERITUS = "emeritus"
VISITING = "visiting"
UNVERIFIED = "unverified"
STATUSES = (CORE, ELSEWHERE, ADJUNCT, EMERITUS, VISITING, UNVERIFIED)
# Sort group: core first, then appointments elsewhere or part-time, then unverified.
GROUP = {CORE: 0, ELSEWHERE: 1, ADJUNCT: 1, EMERITUS: 1, VISITING: 1, UNVERIFIED: 2}

UNVERIFIED_CHECKS = frozenset({"affiliation", "tracked"})
UNVERIFIED_NOTE = "unverified: not in a UChicago faculty directory"

_HOME = re.compile(
    r"\b(?:main|primary)\s+(?:academic\s+)?(?:home|appointment|affiliation|position)"
    r"\s+(?:is\s+)?(?:at|with|in|is)?\s*(?P<place>(?:the\s+)?[A-Z][^.;,()]{2,80})"
)
_OURS = re.compile(r"University of Chicago|UChicago|U of C", re.IGNORECASE)
_TITLE_RULES = (
    (EMERITUS, re.compile(r"\bemerit(?:us|a|i)\b", re.IGNORECASE)),
    (VISITING, re.compile(r"\bvisiting\b", re.IGNORECASE)),
    (ADJUNCT, re.compile(r"\b(?:adjunct|adjoint|courtesy|affiliated?)\b", re.IGNORECASE)),
)
_ROLE = r"(?:professor|faculty|scholar|scientist|researcher|appointment|member|lecturer)"
_SUMMARY_RULES = (
    (
        EMERITUS,
        re.compile(rf"\b(?:{_ROLE}\s+emerit(?:us|a)|emerit(?:us|a)\s+{_ROLE})", re.IGNORECASE),
    ),
    (VISITING, re.compile(rf"\bvisiting\s+(?:assistant\s+|associate\s+)?{_ROLE}", re.IGNORECASE)),
    (
        ADJUNCT,
        re.compile(
            rf"\b(?:adjunct|adjoint|courtesy|affiliated)\s+(?:\(\w+\)\s+)?{_ROLE}", re.IGNORECASE
        ),
    ),
)
_NOTES = {
    EMERITUS: "emeritus: retired from active appointment",
    VISITING: "visiting: temporary appointment",
    ADJUNCT: "adjunct or affiliated appointment, not core faculty",
}


def _titles(item: Opportunity) -> list[str]:
    out = []
    if item.profile is not None and item.profile.title is not None:
        out.append(item.profile.title.text)
    if item.extras is not None and item.extras.title:
        out.append(item.extras.title)
    return out


def _elsewhere(item: Opportunity, config: FacultyStatus) -> str | None:
    summary = item.profile.summary if item.profile is not None else None
    match = _HOME.search(summary or "")
    if match is not None and not _OURS.search(match.group("place")):
        place = " ".join(match.group("place").split()).removeprefix("the ")
        return f"primary appointment elsewhere: {place}"
    outside = config.outside_directories
    if item.departments and all(d in outside for d in item.departments):
        places = dict.fromkeys(outside[d] for d in item.departments)
        return f"primary appointment elsewhere: {', '.join(places)}"
    return None


def classify(item: Opportunity, config: FacultyStatus) -> tuple[str | None, str | None]:
    """``(faculty_status, faculty_note)`` for one item; ``(None, None)`` for non-people."""
    if item.type is not OppType.LAB:
        return None, None
    if item.faculty_check in UNVERIFIED_CHECKS:
        return UNVERIFIED, UNVERIFIED_NOTE
    if not config.enabled:
        return CORE, None
    note = _elsewhere(item, config)
    if note is not None:
        return ELSEWHERE, note
    for status, rule in _TITLE_RULES:
        for title in _titles(item):
            if rule.search(title):
                return status, f"{_NOTES[status]} (title: {title.strip()[:60]})"
    summary = item.profile.summary if item.profile is not None else ""
    for status, rule in _SUMMARY_RULES:
        if rule.search(summary or ""):
            return status, _NOTES[status]
    return CORE, None


def apply_faculty_status(items: list[Opportunity], config: FacultyStatus) -> list[Opportunity]:
    out = []
    for item in items:
        status, note = classify(item, config)
        if (status, note) != (item.faculty_status, item.faculty_note):
            item = replace(item, faculty_status=status, faculty_note=note)
        out.append(item)
    return out


def group(item: Opportunity) -> int:
    """0 core (and non-people), 1 appointment elsewhere or part-time, 2 unverified."""
    return GROUP.get(item.faculty_status or CORE, 0)
