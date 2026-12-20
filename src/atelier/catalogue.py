"""The curated opportunity catalogue: ``opportunities.toml``, beyond UChicago research.

Each ``[[opportunity]]`` (field reference at the top of the file) becomes one item of the
normal pipeline (``catalogue_items``): kind position, funding or event, ``origin="catalogue"``,
source ``SOURCE_NAME``, plus the catalogue fields (category, first_year, verified, open_status,
...). The item id is derived from the entry's slug alone (``entry_id``), so the user's stars,
notes and statuses survive any edit to the entry; merged copies found elsewhere (a listing, the
AISafety.com feed) take the catalogue's id (``normalize._ORIGIN_PREFERENCE``).

Loading is strict: an invalid entry raises ``ValueError`` naming it, and the pipeline records
the catalogue as a failed source (its items from the last run are then carried over).
"""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.models import DeadlineKind, Opportunity, OppType, make_id, make_opportunity

SOURCE_NAME = "Opportunity catalogue"
CATEGORIES = ("ai_safety", "industry", "fellowship", "competition", "travel", "ai_tools", "other")
OPEN_STATUSES = ("open", "upcoming", "rolling", "next_year", "closed", "unknown")
FIRST_YEAR = ("yes", "no", "unclear")
TRACKS = ("stable", "listing", "rss", "api", "manual")
KINDS = {"position": OppType.POSITION, "funding": OppType.FUNDING, "event": OppType.EVENT}
DEADLINE_KINDS = {"real": DeadlineKind.REAL, "unconfirmed": DeadlineKind.UNCONFIRMED}
UNVERIFIED = "unverified"
APPLY_SOURCES = ("page", "search")
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_TYPE_SLUG = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")


@dataclass(frozen=True)
class OppTypeDef:
    """One opportunity type (``[opp_types.<slug>]``): its label for the page and the
    whole-word title keywords that infer it for items from outside the catalogue (the first
    type with a matching keyword wins, in file order)."""

    slug: str
    label: str
    keywords: tuple[str, ...]


DEFAULT_OPP_TYPES = (
    OppTypeDef("hackathon", "Hackathon", ("hackathon", "hacks", "datathon")),
    OppTypeDef("competition", "Competition", ("competition", "prize", "olympiad", "contest")),
    OppTypeDef("bootcamp", "Training bootcamp", ("bootcamp", "intensive")),
    OppTypeDef("course", "Course", ("course", "reading group", "academy", "summer school")),
    OppTypeDef(
        "first_year_program",
        "First-year program / flyout",
        ("first-year", "flyout", "insight", "discover", "launchpad", "futurefocus"),
    ),
    OppTypeDef("internship", "Internship", ("internship", "intern")),
    OppTypeDef("research_program", "Research program", ("reu", "research program", "lab")),
    OppTypeDef("scholarship", "Scholarship", ("scholarship", "scholars")),
    OppTypeDef("fellowship", "Fellowship", ("fellowship", "fellows", "residency")),
    OppTypeDef(
        "conference_travel", "Conference / travel grant", ("conference", "travel", "summit")
    ),
    OppTypeDef("grant", "Grant / funding", ("grant", "stipend", "fund", "funding")),
    OppTypeDef("credits_tools", "Credits / tools", ("credits", "compute", "student plan")),
    OppTypeDef("other", "Other", ()),
)
FALLBACK_OPP_TYPE = "other"


@dataclass(frozen=True)
class PageCheckConfig:
    """``[page_check]``: re-read "stable" and "rss" official pages (at most ``budget`` per
    full run, each at most every ``interval_days``) and flag the ones that changed."""

    enabled: bool = True
    budget: int = 20
    interval_days: int = 7


@dataclass(frozen=True)
class Entry:
    """One validated ``[[opportunity]]``; ``verified`` is an ISO date or "unverified",
    ``open_status`` the file's ``status``."""

    id: str
    ref: str
    name: str
    organisation: str
    category: str
    kind: OppType
    url: str
    also_urls: tuple[str, ...]
    description: str
    eligibility: str
    first_year: str
    open_status: str
    track: str
    verified: str
    deadline: date | None
    deadline_kind: DeadlineKind
    cadence: str | None
    paid: bool | None
    fields: tuple[str, ...]
    opp_type: str | None = None
    apply_url: str | None = None
    apply_source: str | None = None


@dataclass(frozen=True)
class Catalogue:
    entries: tuple[Entry, ...]
    page_check: PageCheckConfig
    opp_types: tuple[OppTypeDef, ...] = DEFAULT_OPP_TYPES
    aisafety_feed: bool = False
    talks_feed: bool = False
    campus_feed: bool = False


def entry_id(slug: str) -> str:
    """The item id of a catalogue entry: a function of its slug alone."""
    return make_id(f"catalogue {slug}")


def _text(raw: dict[str, Any], key: str, label: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: {key} is required and must be a non-empty string")
    return value.strip()


def _choice(raw: dict[str, Any], key: str, label: str, allowed: tuple[str, ...]) -> str:
    value = raw.get(key)
    if value not in allowed:
        raise ValueError(f"{label}: {key} must be one of {', '.join(allowed)} (got {value!r})")
    return str(value)


def _url(value: object, label: str, key: str, allow_http: bool) -> str:
    schemes = ("https", "http") if allow_http else ("https",)
    parts = urlsplit(value) if isinstance(value, str) else None
    if parts is None or parts.scheme not in schemes or not parts.netloc:
        raise ValueError(f"{label}: {key} must be an absolute {' or '.join(schemes)} URL")
    return str(value)


def _flag(raw: dict[str, Any], key: str, label: str) -> bool | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, bool):
        raise ValueError(f"{label}: {key} must be true or false")
    return value


def _strings(raw: dict[str, Any], key: str, label: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{label}: {key} must be a list of strings")
    return tuple(value)


def _verified(raw: dict[str, Any], label: str) -> str:
    value = raw.get("verified")
    if isinstance(value, date):
        return value.isoformat()
    if value == UNVERIFIED:
        return UNVERIFIED
    raise ValueError(f'{label}: verified must be a date or "{UNVERIFIED}"')


def _deadline(raw: dict[str, Any], label: str) -> tuple[date | None, DeadlineKind]:
    value, kind = raw.get("deadline"), raw.get("deadline_kind")
    if value is None:
        if kind is not None:
            raise ValueError(f"{label}: deadline_kind needs a deadline")
        return None, DeadlineKind.NONE
    if not isinstance(value, date):
        raise ValueError(f"{label}: deadline must be a date (YYYY-MM-DD)")  # noqa: TRY004
    if kind not in DEADLINE_KINDS:
        raise ValueError(f"{label}: deadline_kind must be one of {', '.join(DEADLINE_KINDS)}")
    return value, DEADLINE_KINDS[str(kind)]


def _apply_source(raw: dict[str, Any], label: str) -> str | None:
    """Where ``apply_url`` was found: "page" (on the official page, the default) or "search"
    (a web search, e.g. for a page that blocks automated reading)."""
    if "apply_url" not in raw:
        if "apply_source" in raw:
            raise ValueError(f"{label}: apply_source needs an apply_url")
        return None
    return _choice({"apply_source": "page", **raw}, "apply_source", label, APPLY_SOURCES)


def _entry(raw: object, n: int, types: tuple[OppTypeDef, ...] = DEFAULT_OPP_TYPES) -> Entry:
    label = f"opportunity {n}"
    if not isinstance(raw, dict):
        raise ValueError(f"{label}: each opportunity must be a table")  # noqa: TRY004
    slug = _text(raw, "id", label)
    if not _SLUG.fullmatch(slug):
        raise ValueError(f"{label}: id must be a lower-case slug (a-z, 0-9, hyphens)")
    label = f"{label} ({slug})"
    allow_http = _flag(raw, "allow_http", label) or False
    deadline, deadline_kind = _deadline(raw, label)
    cadence = raw.get("cadence")
    if cadence is not None and (not isinstance(cadence, str) or not cadence.strip()):
        raise ValueError(f"{label}: cadence must be a non-empty string")
    if deadline is None and cadence is None:
        raise ValueError(f"{label}: an undated opportunity needs a cadence")
    verified = _verified(raw, label)
    if deadline_kind is DeadlineKind.REAL and verified == UNVERIFIED:
        raise ValueError(f"{label}: a real deadline needs a verified date (else unconfirmed)")
    return Entry(
        id=slug,
        ref=_text(raw, "ref", label),
        name=_text(raw, "name", label),
        organisation=_text(raw, "organisation", label),
        category=_choice(raw, "category", label, CATEGORIES),
        kind=KINDS[_choice(raw, "kind", label, tuple(KINDS))],
        url=_url(raw.get("url"), label, "url", allow_http),
        also_urls=tuple(
            _url(u, label, "also_urls", allow_http) for u in _strings(raw, "also_urls", label)
        ),
        description=_text(raw, "description", label),
        eligibility=_text(raw, "eligibility", label),
        first_year=_choice(raw, "first_year", label, FIRST_YEAR),
        open_status=_choice(raw, "status", label, OPEN_STATUSES),
        track=_choice(raw, "track", label, TRACKS),
        verified=verified,
        deadline=deadline,
        deadline_kind=deadline_kind,
        cadence=cadence.strip() if cadence is not None else None,
        paid=_flag(raw, "paid", label),
        fields=_strings(raw, "fields", label),
        opp_type=(
            _choice(raw, "opp_type", label, tuple(t.slug for t in types))
            if "opp_type" in raw
            else None
        ),
        apply_url=(
            _url(raw["apply_url"], label, "apply_url", allow_http) if "apply_url" in raw else None
        ),
        apply_source=_apply_source(raw, label),
    )


def _opp_types(raw: object) -> tuple[OppTypeDef, ...]:
    if raw is None:
        return DEFAULT_OPP_TYPES
    if not isinstance(raw, dict):
        raise ValueError("opp_types must be a table of [opp_types.<slug>] tables")  # noqa: TRY004
    out: list[OppTypeDef] = []
    for slug, spec in raw.items():
        what = f"opp_types.{slug}"
        if not _TYPE_SLUG.fullmatch(slug) or not isinstance(spec, dict):
            raise ValueError(f"{what}: needs a snake_case slug and a table")
        label, keywords = spec.get("label"), spec.get("keywords", [])
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"{what}: label is required")
        if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
            raise ValueError(f"{what}: keywords must be a list of strings")
        out.append(OppTypeDef(slug, label.strip(), tuple(k.lower() for k in keywords)))
    return tuple(out)


def _feeds(raw: object) -> tuple[bool, bool, bool]:
    """``[feeds] aisafety = true`` switches on the AISafety.com collector,
    ``uchicago_events = true`` the talks from the UChicago events calendar and
    ``campus_events = true`` the campus and club events (``collectors.campus_events``)."""
    if raw is None:
        return False, False, False
    if not isinstance(raw, dict):
        raise ValueError("feeds must be a table")  # noqa: TRY004
    out: list[bool] = []
    for key in ("aisafety", "uchicago_events", "campus_events"):
        if not isinstance(raw.get(key, False), bool):
            raise ValueError(f"feeds: {key} must be true or false")  # noqa: TRY004
        out.append(bool(raw.get(key, False)))
    return out[0], out[1], out[2]


def _page_check(raw: object) -> PageCheckConfig:
    if raw is None:
        return PageCheckConfig()
    if not isinstance(raw, dict):
        raise ValueError("page_check must be a table")  # noqa: TRY004
    default = PageCheckConfig()
    enabled = raw.get("enabled", default.enabled)
    if not isinstance(enabled, bool):
        raise ValueError("page_check: enabled must be true or false")  # noqa: TRY004
    numbers: dict[str, int] = {}
    for key, low in (("budget", 0), ("interval_days", 1)):
        value = raw.get(key, getattr(default, key))
        if isinstance(value, bool) or not isinstance(value, int) or value < low:
            raise ValueError(f"page_check: {key} must be a whole number of at least {low}")
        numbers[key] = value
    return PageCheckConfig(enabled, numbers["budget"], numbers["interval_days"])


def load_catalogue(path: Path) -> Catalogue:
    """Read and validate ``path``. Raises OSError (unreadable) or ValueError (invalid)."""
    with path.open("rb") as fh:
        try:
            raw = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    listed = raw.get("opportunity", [])
    if not isinstance(listed, list):
        raise ValueError("opportunity must be an array of tables ([[opportunity]])")  # noqa: TRY004
    types = _opp_types(raw.get("opp_types"))
    entries = tuple(_entry(e, n, types) for n, e in enumerate(listed, 1))
    seen: set[str] = set()
    names: dict[tuple[str, ...], str] = {}
    for e in entries:
        if e.id in seen:
            raise ValueError(f"duplicate id {e.id!r} in {path.name}")
        seen.add(e.id)
        key = name_key(e.name)
        if key in names:
            raise ValueError(
                f"duplicate program {e.id!r} in {path.name}: same name as {names[key]!r}"
            )
        names[key] = e.id
    aisafety, talks, campus = _feeds(raw.get("feeds"))
    return Catalogue(entries, _page_check(raw.get("page_check")), types, aisafety, talks, campus)


def name_key(name: str) -> tuple[str, ...]:
    """A program name with case, punctuation and word order ignored: two entries with the
    same key are the same program listed twice."""
    return tuple(sorted(set(re.findall(r"[a-z0-9]+", name.casefold()))))


def _after_verified(changed: date | None, verified: str) -> date | None:
    if changed is None or verified == UNVERIFIED:
        return changed
    return changed if changed > date.fromisoformat(verified) else None


def catalogue_items(
    catalogue: Catalogue, today: date, *, changed: Mapping[str, date] | None = None
) -> list[Opportunity]:
    """One item per entry. ``changed`` maps official URLs the page check saw change to the
    day it saw it; an entry is marked ``page_changed`` when that day is after its
    ``verified`` date (re-verifying the entry and moving the date clears the mark)."""
    seen_changed = changed or {}
    items: list[Opportunity] = []
    for e in catalogue.entries:
        item = make_opportunity(
            type=e.kind,
            title=e.name,
            today=today,
            id=entry_id(e.id),
            source_urls=(e.url, *e.also_urls),
            deadline=e.deadline,
            deadline_kind=e.deadline_kind,
            fields=e.fields,
            paid=e.paid,
            sources=(SOURCE_NAME,),
            origin="catalogue",
        )
        items.append(
            replace(
                item,
                category=e.category,
                organisation=e.organisation,
                description=e.description,
                eligibility=e.eligibility,
                first_year=e.first_year,
                verified=e.verified,
                open_status=e.open_status,
                cadence=e.cadence,
                page_changed=_after_verified(seen_changed.get(e.url), e.verified),
                opp_type=e.opp_type,
                apply_url=e.apply_url,
                apply_source=e.apply_source,
            )
        )
    return items


def refresh_entry(item: Opportunity, again: Opportunity) -> Opportunity:
    """``item`` (last run's) with the catalogue data of a fresh copy ``again``: title, type,
    pay and every catalogue field, so edits to ``opportunities.toml`` show without a full run.
    The deadline is left to ``normalize.refresh_deadline``. ``again`` without catalogue data
    (no category) leaves ``item`` unchanged."""
    if again.category is None:
        return item
    return replace(
        item,
        title=again.title,
        type=again.type,
        paid=again.paid,
        category=again.category,
        organisation=again.organisation,
        description=again.description,
        eligibility=again.eligibility,
        first_year=again.first_year,
        verified=again.verified,
        open_status=again.open_status,
        cadence=again.cadence,
        page_changed=again.page_changed,
        opp_type=again.opp_type,
        apply_url=again.apply_url,
        apply_source=again.apply_source,
    )


def infer_opp_type(item: Opportunity, types: tuple[OppTypeDef, ...]) -> str | None:
    """``item``'s type: its own, else the first type with a whole-word keyword in its title,
    else "grant" for funding and "other" for the rest. People (labs) have none."""
    if item.type is OppType.LAB:
        return None
    if item.opp_type is not None:
        return item.opp_type
    title = item.title.lower()
    for t in types:
        if any(re.search(rf"\b{re.escape(k)}(?:s|es)?\b", title) for k in t.keywords):
            return t.slug
    slugs = {t.slug for t in types}
    if item.type is OppType.FUNDING and "grant" in slugs:
        return "grant"
    return FALLBACK_OPP_TYPE


def typed(items: list[Opportunity], types: tuple[OppTypeDef, ...]) -> list[Opportunity]:
    """``items`` with every missing ``opp_type`` inferred (``infer_opp_type``)."""
    return [replace(i, opp_type=infer_opp_type(i, types)) for i in items]
