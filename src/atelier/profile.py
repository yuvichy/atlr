"""Student profile loaded from a local TOML file.

The optional ``[fit]`` table makes the fit score adjustable (see ``FitConfig`` and README
"Adjusting the fit"); without it the defaults reproduce the original keyword scoring exactly.
"""

import math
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
      It separates faculty from trainees (2026-12-18 data: h >= 15 kept 243 of 466; sampled
      students had h 1-7). Directory people are never filtered.
    """

    min_uchicago_works: int = 3
    show_unverified: bool = True
    min_h_index: int = 15


def _default_outside() -> dict[str, str]:
    return {"TTIC": "TTIC", "PME CASE members": "Argonne or a partner lab"}


@dataclass(frozen=True)
class FacultyStatus:
    """Knobs of the faculty-status marker (``[faculty_status]``, see ``atelier.appointments``):

    * ``enabled``: mark people whose primary appointment is elsewhere, adjunct, emeritus or
      visiting (they sort in a group below core faculty); false marks only "unverified";
    * ``outside_directories``: directory (source) name -> institution, for directories of
      people whose primary appointment is outside UChicago; someone listed only on such
      directories is marked "elsewhere" (default: TTIC; PME CASE members, Argonne or a partner
      lab).
    """

    enabled: bool = True
    outside_directories: dict[str, str] = field(default_factory=_default_outside)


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
    return FacultyCheck(min_uchicago_works=works, show_unverified=show, min_h_index=floor)


def _faculty_status(value: object) -> FacultyStatus:
    if not isinstance(value, dict):
        raise ValueError("[faculty_status] must be a table")  # noqa: TRY004
    unknown = sorted(set(value) - {f.name for f in fields(FacultyStatus)})
    if unknown:
        raise ValueError(f"[faculty_status] has unknown settings: {', '.join(unknown)}")
    enabled = value.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("[faculty_status] enabled must be true or false")  # noqa: TRY004
    outside = value.get("outside_directories", _default_outside())
    if not isinstance(outside, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in outside.items()
    ):
        raise ValueError(
            "[faculty_status] outside_directories must be a table of directory = institution"
        )
    return FacultyStatus(enabled=enabled, outside_directories=dict(outside))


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
    )
