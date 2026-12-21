"""Student profile loaded from a local TOML file.

The optional ``[fit]`` table makes the fit score adjustable (see ``FitConfig`` and README
"Adjusting the fit"); without it the defaults reproduce the original keyword scoring exactly.
"""

import math
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

# Fit methods ``[fit] method`` may name; atelier.rank.SCORERS has one scorer per method. A
# future statement-based "ai" method is added here and in SCORERS (see rank.py).
FIT_METHODS = ("keywords",)


@dataclass(frozen=True)
class FitConfig:
    """Knobs of the fit score. Defaults are the original constants.

    * ``base_match``: score of an item matching one interest (more matches add up to 1.0);
    * ``full_match_terms``: how many matching interests give the full 1.0;
    * ``works_bonus_per_hit`` / ``works_bonus_cap``: bonus per matching recent work (labs only);
    * ``no_match_score``, ``general_score`` (open to all fields, no match), ``excluded_score``;
    * ``term_weights``: optional weight per include term (lower case; default 1, 0 ignores it).
    """

    method: str = "keywords"
    base_match: float = 0.5
    full_match_terms: int = 3
    works_bonus_per_hit: float = 0.03
    works_bonus_cap: float = 0.1
    no_match_score: float = 0.1
    general_score: float = 0.5
    excluded_score: float = 0.05
    term_weights: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class FacultyCheck:
    """Knobs of the faculty check for people found only through OpenAlex (``[faculty_check]``,
    see ``atelier.faculty_check``):

    * ``min_uchicago_works``: UChicago-affiliated works (among those fetched for your topics)
      an author needs, besides OpenAlex listing UChicago as a last known institution;
    * ``show_unverified``: show people who pass only that OpenAlex test (labelled unverified,
      at the bottom); false hides them (they stay in ``data/openalex_unmatched.json``);
    * ``min_h_index``: the OpenAlex h-index that test also needs (0 switches the floor off).
      Default 5: people below it are hidden; people at or above it are shown in the
      unverified bottom group. A floor of 15 separated faculty from trainees best (2026-12-18
      data: h >= 15 kept 243 of 466; sampled students had h 1-7) but hid junior faculty
      (h 5-14), and losing a real chance is worse than some noise at the bottom. Directory
      people are never filtered;
    * ``moved_after_months``: an OpenAlex-only person whose latest UChicago-affiliated work
      (among those fetched) is older than this is marked "moved" (probably left UChicago;
      OpenAlex's last known institution lags). 0 switches the mark off.
    """

    min_uchicago_works: int = 3
    show_unverified: bool = True
    min_h_index: int = 5
    moved_after_months: int = 18


def _default_outside() -> dict[str, str]:
    return {}


def _default_joint() -> dict[str, str]:
    # Not "PME CASE members": that roster lists Argonne staff scientists and visitors as well
    # as UChicago professors (who are on their department's roster too).
    return {}


# Partner institutes whose faculty a UChicago student can work with (TTIC, on campus): someone
# listed only there (and on associate rosters) is "partner", ranked with core faculty.
DEFAULT_PARTNER_DIRECTORIES = ("TTIC",)
# Rosters of associates, affiliates, fellows, visitors and staff rather than faculty: someone
# listed only on these is "trainee" (or "adjunct" with a professorship elsewhere).
DEFAULT_ASSOCIATE_DIRECTORIES = (
    "Kavli Institute for Cosmological Physics associates",
    "Statistics affiliates and visiting scholars",
    "Astronomy and Astrophysics research faculty and associates",
    "PME CASE members",
    "James Franck Institute research staff",
    "Physics research scientists",
    "Computer Science affiliated faculty",
)


# Places that are another institution when a profile names them as someone's primary home
# (regular expressions, searched case-sensitively in the named place). UChicago units never
# match: departments, schools (Booth, Pritzker/PME, Crown, Harris), institutes, UChicago
# Medicine, MBL; Argonne and Fermilab are UChicago-operated (joint appointments, still core).
DEFAULT_OTHER_INSTITUTIONS = (
    r"\bUniversity of (?!Chicago\b)[A-Z]",
    r"\b[A-Z][\w.&'-]*(?: State)? University\b",
    r"\bInstitute of Technology\b",
    r"\bToyota Technological Institute\b|\bTTIC\b",
    r"\b[A-Z][\w'-]+ College\b",
    r"\bNational Laborator(?:y|ies)\b",
    r"\bETH\b|\bMax Planck\b|\bHoward Hughes\b|\bJanelia\b|\bHelmholtz\b|\bFraunhofer\b",
    (
        r"\b(?:Harvard|Stanford|Princeton|Yale|Columbia|Cornell|Johns Hopkins|Northwestern"
        r"|Caltech|MIT|NYU|UCLA|Berkeley|Rice|Duke|Penn State|Courant)\b"
    ),
    r"\b(?:Google|Microsoft|Amazon|Meta|IBM|Apple|NVIDIA|OpenAI|DeepMind)\b",
)


@dataclass(frozen=True)
class FacultyStatus:
    """Knobs of the faculty-status marker (``[faculty_status]``, see ``atelier.appointments``):

    * ``enabled``: mark people whose primary appointment is elsewhere, adjunct, emeritus or
      visiting (they sort in a group below core faculty); false marks only "unverified";
    * ``outside_directories``: directory (source) name -> institution, for directories of
      people whose primary appointment is outside UChicago; someone listed only on such
      directories is marked "elsewhere" (default: none);
    * ``joint_directories``: directory name -> lab, for directories of joint appointees of a
      UChicago-operated lab; they stay core with a note "<lab> joint appointment" (default:
      none);
    * ``partner_directories``: directories of a partner institute's faculty (default: TTIC);
      someone listed only there (and on associate rosters) is "partner", ranked with core;
    * ``associate_directories``: rosters of associates, affiliates, fellows, visitors and
      staff (``DEFAULT_ASSOCIATE_DIRECTORIES``); someone listed only there is "trainee", or
      "adjunct" when their title is a professorship;
    * ``other_institutions``: regular expressions for another institution; a profile naming
      a primary home ("primary appointment is at ...") gives "elsewhere" only when the place
      matches one (default ``DEFAULT_OTHER_INSTITUTIONS``). Any other place (a UChicago unit,
      an unknown name) never does.
    """

    enabled: bool = True
    outside_directories: dict[str, str] = field(default_factory=_default_outside)
    joint_directories: dict[str, str] = field(default_factory=_default_joint)
    other_institutions: tuple[str, ...] = DEFAULT_OTHER_INSTITUTIONS
    partner_directories: tuple[str, ...] = DEFAULT_PARTNER_DIRECTORIES
    associate_directories: tuple[str, ...] = DEFAULT_ASSOCIATE_DIRECTORIES


@dataclass(frozen=True)
class Researchers:
    """Knobs of the researchers-only view (``[researchers]``, see ``atelier.researchers`` and
    ``atelier.enrich.contacts``):

    * ``only_active``: show only people with a research signal; people whose every check
      answered with no signal move to ``data/non_research_faculty.json`` (anyone you track or
      starred always stays; unknown never moves). False shows everyone;
    * ``min_recent_works`` / ``recent_years``: OpenAlex works needed in the last N years;
    * ``lab_page_counts``, ``grant_counts``, ``profile_text_counts``: whether a lab link, an
      active NSF/NIH grant or research wording on the profile page each count as a signal;
    * ``search``: look up a lab link with a web search when the profile page has none (marked
      "unverified (found by search)");
    * ``budget``: profile pages (and searches) read per run; ``max_age_days``: re-read a page
      after this many days.
    """

    only_active: bool = True
    min_recent_works: int = 2
    recent_years: int = 3
    lab_page_counts: bool = True
    grant_counts: bool = True
    profile_text_counts: bool = True
    search: bool = True
    budget: int = 400
    max_age_days: int = 60


_RESEARCHER_MINIMUMS = {"min_recent_works": 1, "recent_years": 1, "budget": 0, "max_age_days": 1}


def _researchers(value: object) -> Researchers:
    if not isinstance(value, dict):
        raise ValueError("[researchers] must be a table")  # noqa: TRY004
    unknown = sorted(set(value) - {f.name for f in fields(Researchers)})
    if unknown:
        raise ValueError(f"[researchers] has unknown settings: {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for f in fields(Researchers):
        if f.name not in value:
            continue
        raw = value[f.name]
        if f.name in _RESEARCHER_MINIMUMS:
            low = _RESEARCHER_MINIMUMS[f.name]
            if isinstance(raw, bool) or not isinstance(raw, int) or raw < low:
                raise ValueError(f"[researchers] {f.name} must be a whole number of at least {low}")
        elif not isinstance(raw, bool):
            raise ValueError(f"[researchers] {f.name} must be true or false")
        values[f.name] = raw
    return Researchers(**values)


@dataclass
class Profile:
    class_year: int
    citizenship: str
    pay: str
    include_fields: tuple[str, ...]
    exclude_fields: tuple[str, ...]
    openalex_topics: tuple[str, ...] = ()
    fit: FitConfig = field(default_factory=FitConfig)
    faculty_check: FacultyCheck = field(default_factory=FacultyCheck)
    faculty_status: FacultyStatus = field(default_factory=FacultyStatus)
    researchers: Researchers = field(default_factory=Researchers)


# OpenAlex search phrases must be specific: short acronyms ("ai", "cs", "ml") match noise.
MIN_TOPIC_LENGTH = 4
_UNIT_KNOBS = (
    "base_match",
    "works_bonus_per_hit",
    "works_bonus_cap",
    "no_match_score",
    "general_score",
    "excluded_score",
)


def _openalex_topics(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(
        isinstance(t, str) and len(t.strip()) >= MIN_TOPIC_LENGTH for t in value
    ):
        raise ValueError(
            "openalex_topics must be a list of specific phrases "
            f"(at least {MIN_TOPIC_LENGTH} characters; not acronyms such as 'ai', 'cs', 'ml')"
        )
    return tuple(t.strip() for t in value)


def _number(value: object) -> float | None:
    """A finite number (TOML also allows ``inf`` and ``nan``), else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _term_weights(value: object, include: tuple[str, ...]) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ValueError("[fit] term_weights must be a table of term = weight")  # noqa: TRY004
    terms = {t.lower() for t in include}
    weights: dict[str, float] = {}
    for term, raw in value.items():
        weight = _number(raw)
        if weight is None or weight < 0:
            raise ValueError(f"[fit] term_weights: {term!r} needs a finite number of at least 0")
        if term.lower() not in terms:
            raise ValueError(f"[fit] term_weights: {term!r} is not in include_fields")
        weights[term.lower()] = weight
    return weights


def _fit(value: object, include: tuple[str, ...]) -> FitConfig:
    if not isinstance(value, dict):
        raise ValueError("[fit] must be a table")  # noqa: TRY004
    table: dict[str, Any] = value
    known = {f.name for f in fields(FitConfig)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(f"[fit] has unknown settings: {', '.join(unknown)}")
    method = table.get("method", "keywords")
    if method not in FIT_METHODS:
        raise ValueError(f"[fit] method must be one of {FIT_METHODS}")
    values: dict[str, Any] = {"method": method}
    for knob in _UNIT_KNOBS:
        if knob in table:
            number = _number(table[knob])
            if number is None or not 0.0 <= number <= 1.0:
                raise ValueError(f"[fit] {knob} must be a number from 0 to 1")
            values[knob] = number
    if "full_match_terms" in table:
        terms = table["full_match_terms"]
        if isinstance(terms, bool) or not isinstance(terms, int) or terms < 1:
            raise ValueError("[fit] full_match_terms must be a whole number of at least 1")
        values["full_match_terms"] = terms
    if "term_weights" in table:
        values["term_weights"] = _term_weights(table["term_weights"], include)
    return FitConfig(**values)


def _faculty_check(value: object) -> FacultyCheck:
    if not isinstance(value, dict):
        raise ValueError("[faculty_check] must be a table")  # noqa: TRY004
    unknown = sorted(set(value) - {f.name for f in fields(FacultyCheck)})
    if unknown:
        raise ValueError(f"[faculty_check] has unknown settings: {', '.join(unknown)}")
    works = value.get("min_uchicago_works", FacultyCheck.min_uchicago_works)
    if isinstance(works, bool) or not isinstance(works, int) or works < 1:
        raise ValueError("[faculty_check] min_uchicago_works must be a whole number of at least 1")
    show = value.get("show_unverified", FacultyCheck.show_unverified)
    if not isinstance(show, bool):
        raise ValueError("[faculty_check] show_unverified must be true or false")  # noqa: TRY004
    floor = value.get("min_h_index", FacultyCheck.min_h_index)
    if isinstance(floor, bool) or not isinstance(floor, int) or floor < 0:
        raise ValueError("[faculty_check] min_h_index must be a whole number of at least 0")
    months = value.get("moved_after_months", FacultyCheck.moved_after_months)
    if isinstance(months, bool) or not isinstance(months, int) or months < 0:
        raise ValueError("[faculty_check] moved_after_months must be a whole number of at least 0")
    return FacultyCheck(
        min_uchicago_works=works,
        show_unverified=show,
        min_h_index=floor,
        moved_after_months=months,
    )


def _faculty_status(value: object) -> FacultyStatus:
    if not isinstance(value, dict):
        raise ValueError("[faculty_status] must be a table")  # noqa: TRY004
    unknown = sorted(set(value) - {f.name for f in fields(FacultyStatus)})
    if unknown:
        raise ValueError(f"[faculty_status] has unknown settings: {', '.join(unknown)}")
    enabled = value.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("[faculty_status] enabled must be true or false")  # noqa: TRY004
    outside = _directory_table(value, "outside_directories", _default_outside(), "institution")
    joint = _directory_table(value, "joint_directories", _default_joint(), "lab")
    other = value.get("other_institutions", list(DEFAULT_OTHER_INSTITUTIONS))
    if not isinstance(other, list) or not all(isinstance(p, str) and _compiles(p) for p in other):
        raise ValueError(
            "[faculty_status] other_institutions must be a list of regular expressions"
        )
    return FacultyStatus(
        enabled=enabled,
        outside_directories=outside,
        joint_directories=joint,
        other_institutions=tuple(other),
        partner_directories=_directory_list(
            value, "partner_directories", DEFAULT_PARTNER_DIRECTORIES
        ),
        associate_directories=_directory_list(
            value, "associate_directories", DEFAULT_ASSOCIATE_DIRECTORIES
        ),
    )


def _directory_list(value: dict[str, Any], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    names = value.get(key, list(default))
    if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError(f"[faculty_status] {key} must be a list of directory names")
    return tuple(names)


def _directory_table(
    value: dict[str, Any], key: str, default: dict[str, str], what: str
) -> dict[str, str]:
    table = value.get(key, default)
    if not isinstance(table, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in table.items()
    ):
        raise ValueError(f"[faculty_status] {key} must be a table of directory = {what}")
    return dict(table)


def _compiles(pattern: str) -> bool:
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def load_profile(path: Path) -> Profile:
    if not path.is_file():
        raise FileNotFoundError(f"profile file not found: {path}")
    data = tomllib.loads(path.read_text())
    include = tuple(data.get("include_fields", []))
    return Profile(
        class_year=int(data["class_year"]),
        citizenship=str(data["citizenship"]),
        pay=str(data["pay"]),
        include_fields=include,
        exclude_fields=tuple(data.get("exclude_fields", [])),
        openalex_topics=_openalex_topics(data.get("openalex_topics", [])),
        fit=_fit(data.get("fit", {}), include),
        faculty_check=_faculty_check(data.get("faculty_check", {})),
        faculty_status=_faculty_status(data.get("faculty_status", {})),
        researchers=_researchers(data.get("researchers", {})),
    )
