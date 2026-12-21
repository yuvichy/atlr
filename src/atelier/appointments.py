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
* "non_tenure_line": the primary role is a lecturer, instructor, instructional professor
  (the teaching track), research associate,
  clinical, staff scientist or research professional title (often Harris and Medicine
  directory people who may not run a lab), unless the person also holds a plain
  professorship ("Assistant Professor and Clinical Example Lead");
* "moved" (also): the profile summary or one-liner names a current place at another
  institution ("has moved to Westbrook University", "is now based in ... at the Helmholtz
  Institute", "joined Westbrook University ... in July 2026" with a recent year); a person on no
  UChicago faculty roster has a lab site at another university (``*.edu``, ``*.ac.*``; a
  partner-institute person is "elsewhere" instead); or every UChicago page of a person found
  off the directories is a confirmed broken link (someone still on a directory stays core
  with the note "check: UChicago profile page is gone");
* "incoming": a future start at UChicago ("joins UChicago ... in January 2027", note
  "incoming Jan 2027") or a title that says incoming; ranked with core;
* "trainee" (postdoc, associate/teaching fellow, visiting scholar, assistant scientist,
  manager, PhD student): from the title or a present-tense summary phrase ("she is a
  postdoctoral fellow"), or listed only on ``FacultyStatus.associate_directories`` rosters
  (an affiliate roster, or a professorship title, gives "adjunct" instead);
* "partner": listed only on ``FacultyStatus.partner_directories`` (TTIC) and associate
  rosters; ranked with core, note "partner institute: TTIC";
* "unverified" (also): found by a model or NIH RePORTER, with no UChicago page;
* "core": everyone else. A core person with a joint appointment at a UChicago-operated lab
  (Argonne, Fermilab: named as the primary home, in a directory department such as
  "Chicago Quantum Exchange (Argonne)", or on a ``FacultyStatus.joint_directories``
  directory) stays core with a note such as "Argonne joint appointment".

Emeritus or retired counts anywhere in a title (``profile.title``, ``extras.title`` and the
profile page's ``contacts.title``) and in the summary or one-liner ("a retired research
professor"); a past administrative role ("Emeritus Dean") does not.

Configurable in ``[faculty_status]`` (``atelier.profile.FacultyStatus``): ``enabled = false``
marks no one except "unverified" (the faculty check's own label).
"""

import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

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
PARTNER = "partner"
TRAINEE = "trainee"
INCOMING = "incoming"
STATUSES = (
    CORE,
    ELSEWHERE,
    ADJUNCT,
    EMERITUS,
    VISITING,
    NON_TENURE_LINE,
    UNVERIFIED,
    MOVED,
    PARTNER,
    TRAINEE,
    INCOMING,
)
# Sort group: core (with partner-institute faculty and incoming hires) first, then
# appointments elsewhere, part-time, trainees or off the tenure line, then unverified.
GROUP = {
    CORE: 0,
    PARTNER: 0,
    INCOMING: 0,
    ELSEWHERE: 1,
    ADJUNCT: 1,
    EMERITUS: 1,
    VISITING: 1,
    NON_TENURE_LINE: 1,
    TRAINEE: 1,
    UNVERIFIED: 2,
    MOVED: 2,
}

UNVERIFIED_CHECKS = frozenset({"affiliation", "moved", "tracked", "kept"})
UNVERIFIED_NOTE = "unverified: not in a UChicago faculty directory"
MOVED_NOTE = "probably moved on: no recent UChicago work; not in a UChicago faculty directory"

_HOME = re.compile(
    r"\b(?:main|primary)\s+(?:academic\s+)?(?:home|appointment|affiliation|position|post)"
    r"\s+(?:is\s+)?(?:now\s+)?(?:at|with|in|is)?\s*(?P<place>(?:the\s+)?[A-Z][^.;,()]{2,80})"
)
_OURS = re.compile(r"University of Chicago|UChicago|U of C\b", re.IGNORECASE)
_JOINT_LABS = (
    ("Argonne", re.compile(r"\bArgonne\b", re.IGNORECASE)),
    ("Fermilab", re.compile(r"\bFermilab\b|\bFermi National\b", re.IGNORECASE)),
)
_ADJUNCT_WORDS = re.compile(r"\b(?:adjunct|adjoint|courtesy|affiliated?)\b", re.IGNORECASE)
_AFFILIATE_ONLY = re.compile(r"\b(?:affiliated?|member|committee)\b", re.IGNORECASE)
# Emeritus or retired anywhere in a title ("Professor, Emeritus", "Emeritus/Emerita,
# Professor", "Research Professor (Retired)"), but not a past administrative role
# ("Professor of Economics, Emeritus Dean of the College").
_EMERITUS_ANYWHERE = re.compile(
    r"\bemerit(?:us|a|i)\b(?!\s+(?:dean|director|chair|provost|president|vice))|\bretired\b",
    re.IGNORECASE,
)
_TRAINEE_WORDS = (
    r"post-?doc\w*|associate\s+fellow|teaching\s+fellow|visiting\s+scholar|assistant\s+scientist"
    r"|ph\.?\s?d\.?\s+(?:student|candidate)|graduate\s+student|manager"
)
_TITLE_RULES = (
    (EMERITUS, re.compile(r"\bemerit(?:us|a|i)\b", re.IGNORECASE)),
    (TRAINEE, re.compile(rf"\b(?:{_TRAINEE_WORDS})\b", re.IGNORECASE)),
    (VISITING, re.compile(r"\bvisiting\b", re.IGNORECASE)),
    (ADJUNCT, _ADJUNCT_WORDS),
    (
        NON_TENURE_LINE,
        re.compile(
            r"\b(?:lecturer|instructor|instructional|research\s+associate(?!\s+professor)|clinical"
            r"|staff\s+scientist|research\s+professional)\b",
            re.IGNORECASE,
        ),
    ),
)
_STATUS_WORD = re.compile(r"(?:emerit(?:us|a|i)|visiting|adjunct)", re.IGNORECASE)
_PROFESSOR = re.compile(r"\b(?:assistant\s+|associate\s+)?professor\b", re.IGNORECASE)
_NOT_PLAIN = re.compile(
    r"emerit|visiting|adjunct|adjoint|courtesy|affiliat|clinical|lecturer|instructor"
    r"|instructional",
    re.IGNORECASE,
)
_ROLE = r"(?:professor|faculty|scholar|scientist|researcher|appointment|member|lecturer)"
# A gap of up to three words that are not "former"/"previous" ("is a [senior] postdoc").
_GAP = r"(?:(?!former\b|previous\b|ex-)[\w'’/()-]+\s+){0,3}?"
_SUMMARY_RULES = (
    (
        EMERITUS,
        re.compile(
            rf"\b(?:{_ROLE}\s+emerit(?:us|a)|(?:emerit(?:us|a)|retired)\s+(?:[\w-]+\s+){{0,2}}?"
            rf"{_ROLE}|is\s+(?:now\s+)?(?:an?\s+|the\s+)?{_GAP}(?:emerit(?:us|a)|retired)\b)",
            re.IGNORECASE,
        ),
    ),
    (
        TRAINEE,
        re.compile(
            r"\bis\s+(?:currently\s+)?an?\s+" + _GAP + r"(?:post-?doc\w*|associate\s+fellow"
            r"|teaching\s+fellow|staff\s+scientist|research\s+staff|graduate\s+student"
            r"|ph\.?\s?d\.?\s+student)",
            re.IGNORECASE,
        ),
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
    TRAINEE: "trainee or staff, not faculty",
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
    if item.contacts is not None and item.contacts.title:
        out.append(item.contacts.title)
    return out


def _texts(item: Opportunity) -> list[str]:
    """What the app's own profile text says about the person: summary and one-liner."""
    if item.profile is None:
        return []
    return [t for t in (item.profile.summary, item.profile.one_liner) if t]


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
    if _EMERITUS_ANYWHERE.search(title):
        return EMERITUS
    primary = _primary_role(roles)
    # every plain professorship held: other roles, or "Assistant Professor and Clinical ..."
    professor = any(_plain_professor(r) for r in [*roles, *re.split(r"\band\b|&", primary)])
    for status, rule in _TITLE_RULES:
        # clinical, instructor, lecturer...: only the rank counts, never the field after "of"
        if not rule.search(_rank(primary) if status == NON_TENURE_LINE else primary):
            continue
        affiliate = status == ADJUNCT and _AFFILIATE_ONLY.search(primary)
        if (affiliate or status in (NON_TENURE_LINE, TRAINEE)) and professor:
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


Status = tuple[str | None, str | None]


def classify(item: Opportunity, config: FacultyStatus) -> Status:
    """``(faculty_status, faculty_note)`` for one item; ``(None, None)`` for non-people.
    First match wins: the faculty check, a primary home elsewhere, a departure (profile
    text, a lab site at another university, every UChicago profile page gone), an incoming
    start date, the title, the profile text, the rosters, then the UChicago-page check for
    people found without a directory."""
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
    found = (
        _departure(item, config)
        or _lab_elsewhere(item, config)
        or link_departure(item)
        or _incoming(item)
        or _by_title(item)
        or _by_text(item)
        or _by_roster(item, config)
        or _directoryless(item)
    )
    if found is not None:
        return found
    if _profiles_gone(item):
        return CORE, PROFILE_GONE_NOTE
    return CORE, _joint_note(item, config, home_lab)


def _by_title(item: Opportunity) -> Status | None:
    for title in _titles(item):
        status = _title_status(title)
        if status is not None:
            return status, f"{_NOTES[status]} (title: {title.strip()[:60]})"
    return None


def _by_text(item: Opportunity) -> Status | None:
    for text in _texts(item):
        status = _summary_status(text)
        if status is not None:
            return status, _NOTES[status]
    return None


# ---- rosters ----------------------------------------------------------------------------


def _core_rosters(item: Opportunity, config: FacultyStatus) -> list[str]:
    """The person's directories that list faculty (not partner, associate, outside or
    national-lab staff ones)."""
    other = {
        *config.partner_directories,
        *config.associate_directories,
        *config.outside_directories,
        *config.joint_directories,
    }
    return [d for d in item.departments if d not in other and not _joint(d)]


_AFFILIATES = re.compile(r"\baffiliat", re.IGNORECASE)


def _by_roster(item: Opportunity, config: FacultyStatus) -> Status | None:
    if not item.departments or _core_rosters(item, config):
        return None
    partners = [d for d in item.departments if d in config.partner_directories]
    if partners:
        return PARTNER, f"partner institute: {', '.join(dict.fromkeys(partners))}"
    associates = [d for d in item.departments if d in config.associate_directories]
    if not associates:
        return None
    where = ", ".join(dict.fromkeys(associates))
    professor = any(_plain_professor(r) for t in _titles(item) for r in _roles(t))
    if professor or any(_AFFILIATES.search(d) for d in associates):
        # an affiliate roster lists professors of other units (and other institutions)
        return ADJUNCT, f"listed only as an associate or affiliate ({where})"
    return TRAINEE, f"trainee or staff listing, not faculty ({where})"


# ---- departures ---------------------------------------------------------------------------

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = r"(?P<month>(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+)?"
_YEAR = re.compile(r"\b(20\d\d)\b")
# A move stated as current ("has moved to", "is now at", "now based in"), or a bare "joined" /
# "moved to" that counts only with a recent year in the same sentence.
_MOVE = re.compile(
    r"\b(?:(?P<now>(?:has|have)\s+(?:since\s+)?(?:moved|relocated)\s+to|(?:has|have)\s+joined"
    r"|(?:is|are)\s+now\s+(?:based\s+)?(?:at|with|in)|now\s+(?:based\s+)?at"
    r"|(?:is|are)\s+now\s+(?:an?\s+)?[^.;]{0,60}?\s+at)|(?P<bare>joined|moved\s+to))"
    r"\s+(?P<place>[^.;]{2,160})",
    re.IGNORECASE,
)
# Where the named place ends: a contrast or a new clause ("..., while her UChicago pages").
_PLACE_END = re.compile(r",?\s+(?:while|but|whereas|although|though|so|and\s+(?:his|her|their))\b")
RECENT_YEARS = 2
DEPARTURE_NOTE = "probably moved on: "
PROFILE_GONE = "UChicago profile page is gone"
PROFILE_GONE_NOTE = f"check: {PROFILE_GONE} (still on a directory)"


def _reference_year(item: Opportunity) -> int:
    return item.last_checked.year


def _sentence(text: str, start: int, end: int) -> str:
    first = max(text.rfind(c, 0, start) for c in ".;!?") + 1
    last = min([i for i in (text.find(c, end) for c in ".;!?") if i >= 0] or [len(text)])
    return text[first:last]


def _departure(item: Opportunity, config: FacultyStatus) -> Status | None:
    """``moved`` when the profile text names a current place at another institution."""
    for text in _texts(item):
        for match in _MOVE.finditer(text):
            if not _current(text, match.start()):
                continue
            place = _PLACE_END.split(match.group("place"), maxsplit=1)[0].strip()
            if _OURS.search(place) or not any(
                re.search(p, place) for p in config.other_institutions
            ):
                continue
            sentence = _sentence(text, match.start(), match.end())
            if match.group("bare") and not any(
                int(y) >= _reference_year(item) - RECENT_YEARS for y in _YEAR.findall(sentence)
            ):
                continue
            said = " ".join(match.group(0).split())
            return MOVED, f"{DEPARTURE_NOTE}profile says {_PLACE_END.split(said)[0][:80]}"
    return None


# Hosts of UChicago and its partners and operated labs: a lab site there is not elsewhere.
_OUR_HOSTS = (
    "uchicago.edu",
    "uchospitals.edu",
    "uchicagomedicine.org",
    "chicagobooth.edu",
    "ttic.edu",
    "mbl.edu",
    "anl.gov",
    "fnal.gov",
)
_UNIVERSITY_HOST = re.compile(r"\.edu$|\.ac\.[a-z]{2}$|\.edu\.[a-z]{2}$")


def _ours(host: str) -> bool:
    return any(host == h or host.endswith("." + h) for h in _OUR_HOSTS)


def _lab_urls(item: Opportunity) -> list[str]:
    urls = [
        item.profile.lab_url if item.profile is not None else None,
        item.contacts.lab_url if item.contacts is not None else None,
        item.lab_crawl.lab_url if item.lab_crawl is not None else None,
    ]
    return [u for u in urls if u]


def _lab_elsewhere(item: Opportunity, config: FacultyStatus) -> Status | None:
    """A lab site at another university, for someone on no UChicago faculty roster:
    ``elsewhere`` for partner-institute faculty (adjoint TTIC faculty), else ``moved``."""
    if _core_rosters(item, config):
        return None
    for url in _lab_urls(item):
        host = (urlsplit(url).hostname or "").lower()
        if _UNIVERSITY_HOST.search(host) and not _ours(host):
            school = ".".join(host.split(".")[-3 if re.search(r"\.(?:ac|edu)\.", host) else -2 :])
            if any(d in config.partner_directories for d in item.departments):
                return ELSEWHERE, f"primary appointment elsewhere: {school}"
            return MOVED, f"{DEPARTURE_NOTE}lab site is at {school}"
    return None


def _uchicago_urls(item: Opportunity) -> list[str]:
    urls = [*item.source_urls, item.contact_url]
    if item.contacts is not None:
        urls.append(item.contacts.page_url)
    return list(dict.fromkeys(u for u in urls if u and _ours(urlsplit(u).hostname or "")))


def _profiles_gone(item: Opportunity) -> bool:
    """Every UChicago page of the person is a confirmed broken link (``link_status``)."""
    broken = {u for u, status in item.link_status if status == "broken"}
    urls = _uchicago_urls(item)
    return bool(urls) and all(u in broken for u in urls)


def link_departure(item: Opportunity) -> Status | None:
    """``moved`` when every UChicago page of a person found off the directories is gone.
    (Someone still on a directory stays core with a note to check.)"""
    if item.type is OppType.LAB and not item.in_directory and _profiles_gone(item):
        return MOVED, f"{DEPARTURE_NOTE}{PROFILE_GONE}"
    return None


def apply_link_status(item: Opportunity) -> Opportunity:
    """``item`` after the link check (``link_status`` filled, see ``atelier.links``): a core
    person whose every UChicago page is broken becomes "moved" when found off the
    directories, or keeps "core" with a note to check. Other statuses are left alone."""
    if item.type is not OppType.LAB or item.faculty_status not in (None, CORE):
        return item
    moved = link_departure(item)
    if moved is not None:
        return replace(item, faculty_status=moved[0], faculty_note=moved[1])
    if item.faculty_note is None and _profiles_gone(item):
        return replace(item, faculty_note=PROFILE_GONE_NOTE)
    return item


# Origins with no page of their own: a model's suggestion, an NIH grant record. (A "parser"
# person comes from a UChicago lab listing, which is a UChicago page.)
_DIRECTORYLESS = frozenset({"ai", "reporter"})
NO_PAGE_NOTE = "unverified: no UChicago profile page found"


def _directoryless(item: Opportunity) -> Status | None:
    """People found by a model or NIH RePORTER (not a directory) need a UChicago page to
    count as core."""
    if item.origin in _DIRECTORYLESS and not item.in_directory and not _uchicago_urls(item):
        return UNVERIFIED, NO_PAGE_NOTE
    return None


# ---- incoming ---------------------------------------------------------------------------

_START = re.compile(
    r"\b(?:joins|will\s+join|is\s+joining|starts|will\s+start|begins|will\s+begin|arrives"
    r"|will\s+arrive)\b[^.;]{0,80}?\b" + _MONTH + r"(?P<year>20\d\d)\b",
    re.IGNORECASE,
)
_INCOMING_TITLE = re.compile(r"\bincoming\b", re.IGNORECASE)
_AT_UCHICAGO = re.compile(
    rf"{_OURS.pattern}|\bthe\s+(?:department|faculty)\b|\b(?:her|his|their)\s+appointment\b",
    re.IGNORECASE,
)


def _incoming(item: Opportunity) -> Status | None:
    """``incoming`` for a future start at UChicago ("joins UChicago ... in January 2027") or
    a title that says incoming."""
    today = item.last_checked
    for text in _texts(item):
        for match in _START.finditer(text):
            if not _AT_UCHICAGO.search(_sentence(text, match.start(), match.end())):
                continue  # joining an institute or another university, not a UChicago start
            year = int(match.group("year"))
            month = match.group("month")
            number = _MONTHS.index(month.strip()[:3].lower()) + 1 if month else 12
            if (year, number) > (today.year, today.month):
                when = f"{_MONTHS[number - 1].title()} {year}" if month else str(year)
                return INCOMING, f"incoming {when}"
    if any(_INCOMING_TITLE.search(t) for t in _titles(item)):
        return INCOMING, "incoming"
    return None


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
