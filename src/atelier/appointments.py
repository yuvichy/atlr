"""Faculty status: is this person core UChicago faculty the student can join?

Every person (LAB item) gets ``faculty_status`` and a short ``faculty_note`` when there is
something to say (``apply_faculty_status``, run by ``rank``). The site reads these two fields
to pin non-core people in a separate group at the bottom, whatever the sort.

Values (``STATUSES``), decided from data only, first match wins:

* "moved": found only through OpenAlex, passed its affiliation test, but has no UChicago work
  in the last ``[faculty_check] moved_after_months`` (``faculty_check`` "moved"); sorts with
  the unverified people;
* "unverified": found only through OpenAlex and passed only its affiliation test, or kept for
  the user's tracking (``faculty_check`` "affiliation", "tracked" or "kept");
* "elsewhere": the profile summary names another institution as the primary academic home
  ("his main academic home is Westbrook University"), or every directory the person
  is on is an outside one (``FacultyStatus.outside_directories``, e.g. TTIC-only). The place
  counts only when it matches ``FacultyStatus.other_institutions``: a UChicago unit ("the
  Department of Ecology and Evolution", "Chicago Booth", "Pritzker School of Molecular
  Engineering") or an unknown name never makes anyone "elsewhere";
* "emeritus", "visiting", "adjunct" (adjunct, adjoint, courtesy, affiliated): from the
  primary role of the person's verified title (``profile.title``, ``extras.title``: the part
  before the first ";" or ","), or a present-tense phrase about the person in the profile
  summary ("she is a visiting professor", "he holds a courtesy appointment"). An affiliate,
  member or committee role never downgrades someone who also holds a plain professorship;
  a summary phrase after "was", "has been", "formerly", "previously", "served as" (past),
  "trained with", "under", "worked with" (someone else's role) or "also" (a secondary role)
  in the same sentence is ignored;
* "non_tenure_line": the primary role is a lecturer, instructor, research associate,
  clinical, staff scientist or research professional title (often Harris and Medicine
  directory people who may not run a lab), unless the person also holds a plain
  professorship ("Assistant Professor and Clinical Example Lead");
* "core": everyone else. A core person with a joint appointment at a UChicago-operated lab
  (Argonne, Fermilab: named as the primary home, in a directory department such as
  "Chicago Quantum Exchange (Argonne)", or on a ``FacultyStatus.joint_directories``
  directory) stays core with a note such as "Argonne joint appointment".

Configurable in ``[faculty_status]`` (``atelier.profile.FacultyStatus``): ``enabled = false``
marks no one except "unverified" (the faculty check's own label).
"""

import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from atelier.collectors.labstaff import JOINT_DEPARTMENT, is_lab_staff
from atelier.models import Opportunity, OppType
from atelier.profile import FacultyStatus

CORE = "core"
ELSEWHERE = "elsewhere"
ADJUNCT = "adjunct"
EMERITUS = "emeritus"
VISITING = "visiting"
NON_TENURE_LINE = "non_tenure_line"
UNVERIFIED = "unverified"
MOVED = "moved"
STATUSES = (CORE, ELSEWHERE, ADJUNCT, EMERITUS, VISITING, NON_TENURE_LINE, UNVERIFIED, MOVED)
# Sort group: core first, then appointments elsewhere, part-time or off the tenure line, then
# unverified.
GROUP = {
    CORE: 0,
    ELSEWHERE: 1,
    ADJUNCT: 1,
    EMERITUS: 1,
    VISITING: 1,
    NON_TENURE_LINE: 1,
    UNVERIFIED: 2,
    MOVED: 2,
}

UNVERIFIED_CHECKS = frozenset({"affiliation", "moved", "tracked", "kept"})
UNVERIFIED_NOTE = "unverified: not in a UChicago faculty directory"
MOVED_NOTE = "probably moved on: no recent UChicago work; not in a UChicago faculty directory"

_HOME = re.compile(
    r"\b(?:main|primary)\s+(?:academic\s+)?(?:home|appointment|affiliation|position)"
    r"\s+(?:is\s+)?(?:at|with|in|is)?\s*(?P<place>(?:the\s+)?[A-Z][^.;,()]{2,80})"
)
_OURS = re.compile(r"University of Chicago|UChicago|U of C\b", re.IGNORECASE)
_JOINT_LABS = (
    ("Argonne", re.compile(r"\bArgonne\b", re.IGNORECASE)),
    ("Fermilab", re.compile(r"\bFermilab\b|\bFermi National\b", re.IGNORECASE)),
)
_ADJUNCT_WORDS = re.compile(r"\b(?:adjunct|adjoint|courtesy|affiliated?)\b", re.IGNORECASE)
_AFFILIATE_ONLY = re.compile(r"\b(?:affiliated?|member|committee)\b", re.IGNORECASE)
_TITLE_RULES = (
    (EMERITUS, re.compile(r"\bemerit(?:us|a|i)\b", re.IGNORECASE)),
    (VISITING, re.compile(r"\bvisiting\b", re.IGNORECASE)),
    (ADJUNCT, _ADJUNCT_WORDS),
    (
        NON_TENURE_LINE,
        re.compile(
            r"\b(?:lecturer|instructor|research\s+associate(?!\s+professor)|clinical"
            r"|staff\s+scientist|research\s+professional)\b",
            re.IGNORECASE,
        ),
    ),
)
_STATUS_WORD = re.compile(r"(?:emerit(?:us|a|i)|visiting|adjunct)", re.IGNORECASE)
_PROFESSOR = re.compile(r"\b(?:assistant\s+|associate\s+)?professor\b", re.IGNORECASE)
_NOT_PLAIN = re.compile(
    r"emerit|visiting|adjunct|adjoint|courtesy|affiliat|clinical|lecturer|instructor",
    re.IGNORECASE,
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
        re.compile(rf"\b(?:adjunct|adjoint|courtesy)\s+(?:\(\w+\)\s+)?{_ROLE}", re.IGNORECASE),
    ),
)
# Words before a summary phrase (same sentence) that make it not the person's current role.
_NOT_CURRENT = re.compile(
    r"\b(?:was|were|has\s+been|have\s+been|had\s+been|formerly|previously|former|served\s+as"
    r"|trained\s+(?:with|under)|studied\s+(?:with|under)|under|worked\s+with|mentored\s+by"
    r"|advised\s+by|also)\b",
    re.IGNORECASE,
)
_NOTES = {
    EMERITUS: "emeritus: retired from active appointment",
    VISITING: "visiting: temporary appointment",
    ADJUNCT: "adjunct or affiliated appointment, not core faculty",
    NON_TENURE_LINE: "non-tenure-line title, may not run a lab",
}


def _titles(item: Opportunity) -> list[str]:
    out = []
    if item.profile is not None and item.profile.title is not None:
        out.append(item.profile.title.text)
    if item.extras is not None and item.extras.title:
        out.append(item.extras.title)
    return out


def _roles(title: str) -> list[str]:
    return [r.strip() for r in re.split(r"[;,]", title) if r.strip()]


def _primary_role(roles: list[str]) -> str:
    """The first role, with a bare status word that follows it ("Professor, Emeritus")."""
    primary = roles[0]
    if len(roles) > 1 and _STATUS_WORD.fullmatch(roles[1]):
        primary = f"{primary} {roles[1]}"
    return primary


def _rank(role: str) -> str:
    """The rank part of a role: the words before " of " ("Professor" in "Professor of
    Clinical Pharmacology", where "Clinical" names the field, not the rank)."""
    return re.split(r"\s+of\s+", role, maxsplit=1)[0]


def _plain_professor(role: str) -> bool:
    return bool(_PROFESSOR.search(role)) and not _NOT_PLAIN.search(_rank(role))


def _title_status(title: str) -> str | None:
    roles = _roles(title)
    if not roles:
        return None
    primary = _primary_role(roles)
    # every plain professorship held: other roles, or "Assistant Professor and Clinical ..."
    professor = any(_plain_professor(r) for r in [*roles, *re.split(r"\band\b|&", primary)])
    for status, rule in _TITLE_RULES:
        # clinical, instructor, lecturer...: only the rank counts, never the field after "of"
        if not rule.search(_rank(primary) if status == NON_TENURE_LINE else primary):
            continue
        affiliate = status == ADJUNCT and _AFFILIATE_ONLY.search(primary)
        if (affiliate or status == NON_TENURE_LINE) and professor:
            return None
        return status
    return None


def _current(summary: str, start: int) -> bool:
    """The phrase at ``start`` is about the person's current role (see module docstring)."""
    sentence = max(summary.rfind(c, 0, start) for c in ".;!?") + 1
    return not _NOT_CURRENT.search(summary[sentence:start])


def _summary_status(summary: str) -> str | None:
    for status, rule in _SUMMARY_RULES:
        if any(_current(summary, m.start()) for m in rule.finditer(summary)):
            return status
    return None


def _joint(place: str) -> str | None:
    return next((lab for lab, rule in _JOINT_LABS if rule.search(place)), None)


def _home(item: Opportunity, config: FacultyStatus) -> tuple[str | None, str | None]:
    """(elsewhere note, joint lab) from the primary home the summary names, if any."""
    summary = item.profile.summary if item.profile is not None else None
    match = _HOME.search(summary or "")
    if match is None:
        return None, None
    place = " ".join(match.group("place").split()).removeprefix("the ")
    lab = _joint(place)
    if lab is not None or _OURS.search(place):
        return None, lab
    if any(re.search(p, place) for p in config.other_institutions):
        return f"primary appointment elsewhere: {place}", None
    return None, None


def _elsewhere(item: Opportunity, config: FacultyStatus) -> str | None:
    outside = config.outside_directories
    if item.departments and all(d in outside for d in item.departments):
        places = dict.fromkeys(outside[d] for d in item.departments)
        return f"primary appointment elsewhere: {', '.join(places)}"
    if is_lab_staff(item) and JOINT_DEPARTMENT not in item.departments:
        # national-lab staff from OpenAlex, not on any UChicago page and not a joint appointee
        return f"primary appointment elsewhere: {', '.join(dict.fromkeys(item.departments))}"
    return None


def _joint_note(item: Opportunity, config: FacultyStatus, home_lab: str | None) -> str | None:
    labs = [home_lab] if home_lab else []
    for department in item.departments:
        if department in config.joint_directories:
            labs.append(config.joint_directories[department])
        else:
            labs += [lab for lab, rule in _JOINT_LABS if rule.search(department)]
    return f"{labs[0]} joint appointment" if labs else None


def classify(item: Opportunity, config: FacultyStatus) -> tuple[str | None, str | None]:
    """``(faculty_status, faculty_note)`` for one item; ``(None, None)`` for non-people."""
    if item.type is not OppType.LAB:
        return None, None
    if item.faculty_check == "moved":
        return MOVED, MOVED_NOTE
    if item.faculty_check in UNVERIFIED_CHECKS:
        return UNVERIFIED, UNVERIFIED_NOTE
    if not config.enabled:
        return CORE, None
    note, home_lab = _home(item, config)
    note = note or _elsewhere(item, config)
    if note is not None:
        return ELSEWHERE, note
    for title in _titles(item):
        status = _title_status(title)
        if status is not None:
            return status, f"{_NOTES[status]} (title: {title.strip()[:60]})"
    summary = item.profile.summary if item.profile is not None else None
    status = _summary_status(summary or "")
    if status is not None:
        return status, _NOTES[status]
    return CORE, _joint_note(item, config, home_lab)


def apply_faculty_status(items: list[Opportunity], config: FacultyStatus) -> list[Opportunity]:
    out = []
    for item in items:
        status, note = classify(item, config)
        if (status, note) != (item.faculty_status, item.faculty_note):
            item = replace(item, faculty_status=status, faculty_note=note)
        out.append(item)
    return out


def group(item: Opportunity) -> int:
    """0 core (and non-people), 1 appointment elsewhere, part-time or off the tenure line,
    2 unverified."""
    return GROUP.get(item.faculty_status or CORE, 0)


# A person's ``tiebreak`` (``me.evidence.add_tiebreak``: activity, undergrad openness, prestige:
# at most about 111) is lowered by this much per sort group, so at equal fit a verified core
# person always sorts above one with an appointment elsewhere, and above an unverified or moved
# OpenAlex-only person, whatever their activity or prestige.
GROUP_TIEBREAK_PENALTY = 1000.0


def add_status_tiebreak(items: Sequence[dict[str, Any]]) -> None:
    """Lower each site item's ``tiebreak`` by ``GROUP_TIEBREAK_PENALTY`` times its sort
    ``group`` (``faculty_status``): 0 core, 1 appointment elsewhere / part-time, 2 unverified
    or moved. Items without a tiebreak (no evidence rating) are left alone. Run after
    ``add_tiebreak``; it never changes ``fit``. Every item also gets ``rank_group``."""
    for item in items:
        tiebreak = item.get("tiebreak")
        rank_group = GROUP.get(str(item.get("faculty_status") or CORE), 0)
        item["rank_group"] = rank_group  # for a site sort that ranks group before fit
        if isinstance(tiebreak, int | float) and not isinstance(tiebreak, bool):
            item["tiebreak"] = round(tiebreak - GROUP_TIEBREAK_PENALTY * rank_group, 4)
