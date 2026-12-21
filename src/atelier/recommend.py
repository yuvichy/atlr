"""Recommendations for the To do page, plus the user's chosen applications.

Rules live in ``local/recommend.toml`` (``[recommend]``; start from ``recommend.example.toml``),
so the user can change them; they are deliberately coarse and transparent, and they never
hide anything (they only annotate):

* ``rec_level = "red"`` ("act this week"): one of the user's chosen applications that closes
  within ``red_days`` (default 14), or a *strong match* that closes within ``red_days``.
* ``rec_level = "yellow"`` ("worth a look"): a strong match closing later (or undated), any
  topic match, or an item in one of ``yellow_categories`` that a first-year can apply to.
  Yellow also follows the item's fit tier (``atelier.fit``, set first): never for an
  ``off-topic`` item; for a ``core`` item when ``core`` is in ``yellow_tiers``; for a ``maybe``
  item when ``maybe`` is in ``yellow_tiers``, else only when it closes within
  ``yellow_maybe_days`` (0: never). Items without a tier (no ``fit.toml``) are not filtered.
  Red ignores the tier.
  Yellow is also timely: a dated item must close (or happen) within ``yellow_days`` (0: no
  limit), and an item with no real date (rolling, placeholder, none) needs a ``first_year``
  in ``yellow_undated_first_year``, so open-ended boards only show when you can surely apply.
* None otherwise, and always for people (labs), items that are past or dismissed, programs
  closed this cycle (``open_status`` "next_year" or "closed"), items a first-year cannot
  apply to (``first_year = "no"``), chosen applications that are not due soon (they are
  already in To do), and items that only match an ``avoid`` term.

A *strong match* hits one of ``strong_topics`` (every topic when empty) and has a
``first_year`` in ``strong_first_year`` (default "yes"; items from outside the catalogue have
none, so they are at most yellow). Topics are whole-word, case-insensitive terms matched in the
title, description, topic fields and category label. Only real or unconfirmed deadlines count
as "closing"; a rolling placeholder never does.

``rec_why`` is one line: the first topic hit (else the category), first-year eligibility,
"funded" when paid, and the date ("closes Jan 10", "closes Jan 10?" when unconfirmed, "on Mar 11"
for events, or "rolling"); e.g. "AI safety · first-year eligible · closes Jan 10".

``[applications]`` lists the user's chosen applications by catalogue id, each with the file
name of its kit in ``local/applications/`` (never the kit's contents) and a stage. The site
shows them in To do; the user's own tracking on the page overrides the seeded stage.
"""

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from atelier.catalogue import CATEGORIES, FIRST_YEAR, entry_id
from atelier.deadline_time import instant_from_iso
from atelier.models import DeadlineKind, Opportunity, OppType, Status
from atelier.normalize import WATCH_STATUSES

LABEL = "Recommendations"
STAGES = ("not started", "working", "submitted", "result")
RED = "red"
YELLOW = "yellow"
CATEGORY_LABELS = {
    "ai_safety": "AI safety",
    "industry": "industry program",
    "fellowship": "fellowship",
    "competition": "competition",
    "travel": "funded travel",
    "ai_tools": "AI credits",
    "other": "opportunity",
}
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_KIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md")
_SEP = " · "


@dataclass(frozen=True)
class Topic:
    label: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class RecommendConfig:
    enabled: bool = True
    red_days: int = 14
    topics: tuple[Topic, ...] = ()
    strong_topics: tuple[str, ...] = ()
    strong_first_year: tuple[str, ...] = ("yes",)
    yellow_categories: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    yellow_tiers: tuple[str, ...] = ("core", "maybe")
    yellow_maybe_days: int = 0
    yellow_days: int = 0
    yellow_undated_first_year: tuple[str, ...] = FIRST_YEAR


@dataclass(frozen=True)
class Application:
    """A chosen application: catalogue ``entry`` id, ``kit`` file name, seeded ``stage``."""

    entry: str
    kit: str | None
    stage: str


@dataclass(frozen=True)
class Recommend:
    config: RecommendConfig
    applications: tuple[Application, ...]


# ---- loading ------------------------------------------------------------------------------


def _table(value: object, what: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a table")  # noqa: TRY004
    return value


def _strings(raw: dict[str, Any], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    value = raw.get(key, list(default))
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError(f"recommend: {key} must be a list of non-empty strings")
    return tuple(v.strip() for v in value)


def _subset(values: tuple[str, ...], allowed: Iterable[str], key: str) -> tuple[str, ...]:
    allowed = tuple(allowed)
    wrong = [v for v in values if v not in allowed]
    if wrong:
        raise ValueError(f"recommend: {key} has unknown values {wrong}; allowed: {allowed}")
    return values


FIT_TIERS = ("core", "maybe")


def _days(raw: dict[str, Any], key: str, default: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"recommend: {key} must be a whole number of days (0 or more)")
    return value


def _config(raw: dict[str, Any]) -> RecommendConfig:
    default = RecommendConfig()
    enabled = raw.get("enabled", default.enabled)
    if not isinstance(enabled, bool):
        raise ValueError("recommend: enabled must be true or false")  # noqa: TRY004
    red_days = raw.get("red_days", default.red_days)
    if isinstance(red_days, bool) or not isinstance(red_days, int) or red_days < 0:
        raise ValueError("recommend: red_days must be a whole number of days (0 or more)")
    yellow_days = {
        key: _days(raw, key, getattr(default, key)) for key in ("yellow_maybe_days", "yellow_days")
    }
    topics: list[Topic] = []
    for label, terms in _table(raw.get("topics"), "recommend: topics").items():
        if not isinstance(terms, list) or not terms or not all(isinstance(t, str) for t in terms):
            raise ValueError(f"recommend: topics.{label} must be a non-empty list of terms")
        topics.append(Topic(label, tuple(t.strip().lower() for t in terms if t.strip())))
    return RecommendConfig(
        enabled=enabled,
        red_days=red_days,
        topics=tuple(topics),
        strong_topics=_subset(
            _strings(raw, "strong_topics", ()), (t.label for t in topics), "strong_topics"
        ),
        strong_first_year=_subset(
            _strings(raw, "strong_first_year", default.strong_first_year),
            FIRST_YEAR,
            "strong_first_year",
        ),
        yellow_categories=_subset(
            _strings(raw, "yellow_categories", ()), CATEGORIES, "yellow_categories"
        ),
        avoid=tuple(t.lower() for t in _strings(raw, "avoid", ())),
        yellow_tiers=_subset(
            _strings(raw, "yellow_tiers", default.yellow_tiers), FIT_TIERS, "yellow_tiers"
        ),
        yellow_undated_first_year=_subset(
            _strings(raw, "yellow_undated_first_year", default.yellow_undated_first_year),
            FIRST_YEAR,
            "yellow_undated_first_year",
        ),
        **yellow_days,
    )


def _stage(value: object, key: str) -> str:
    if value not in STAGES:
        raise ValueError(f"applications: {key} must be one of {', '.join(STAGES)}")
    return str(value)


def _applications(raw: dict[str, Any]) -> tuple[Application, ...]:
    default_stage = _stage(raw.get("default_stage", STAGES[0]), "default_stage")
    chosen = raw.get("chosen", [])
    if not isinstance(chosen, list):
        raise ValueError("applications: chosen must be an array of tables")  # noqa: TRY004
    out: list[Application] = []
    for n, entry in enumerate(chosen, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"applications: chosen {n} must be a table")  # noqa: TRY004
        slug = entry.get("entry")
        if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
            raise ValueError(f"applications: chosen {n}: entry must be a catalogue id")
        kit = entry.get("kit")
        if kit is not None and (not isinstance(kit, str) or not _KIT.fullmatch(kit)):
            raise ValueError(
                f"applications: chosen {n}: kit must be a file name in local/applications/ "
                "ending in .md (no folders)"
            )
        stage = _stage(entry.get("stage", default_stage), f"chosen {n} stage")
        if any(a.entry == slug for a in out):
            raise ValueError(f"applications: {slug} is chosen twice")
        out.append(Application(slug, kit, stage))
    return tuple(out)


def load_recommend(path: Path) -> Recommend:
    """Read and validate ``path``. Raises OSError (unreadable) or ValueError (invalid)."""
    with path.open("rb") as fh:
        try:
            raw = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    return Recommend(
        _config(_table(raw.get("recommend"), "recommend")),
        _applications(_table(raw.get("applications"), "applications")),
    )


# ---- annotating ---------------------------------------------------------------------------


def _has(term: str, text: str) -> bool:
    return re.search(rf"\b{re.escape(term)}(?:s|es)?\b", text) is not None


def _text(item: Opportunity) -> str:
    label = CATEGORY_LABELS.get(item.category or "", "")
    return " ".join((item.title, item.description or "", *item.fields, label)).lower()


def _hits(item: Opportunity, config: RecommendConfig) -> list[str]:
    text = _text(item)
    return [t.label for t in config.topics if any(_has(term, text) for term in t.terms)]


def _due_day(item: Opportunity) -> date | None:
    """The day a dated item is due on this machine's clock: the local day of its exact instant
    (``assessment.deadline_at``; 11:59 PM AoE is the next morning in New York), else its
    stated deadline day. Placeholders and undated items have none."""
    if item.deadline_kind not in (DeadlineKind.REAL, DeadlineKind.UNCONFIRMED):
        return None
    found = item.assessment
    instant = instant_from_iso(found.deadline_at, None) if found is not None else None
    return instant.astimezone().date() if instant is not None else item.deadline


def _days_left(item: Opportunity, today: date) -> int | None:
    day = _due_day(item)
    return (day - today).days if day is not None else None


def _when(item: Opportunity, today: date) -> str | None:
    day_of = _due_day(item)
    if day_of is not None:
        day = f"{day_of:%b} {day_of.day}"
        mark = "?" if item.deadline_kind is DeadlineKind.UNCONFIRMED else ""
        return f"on {day}{mark}" if item.type is OppType.EVENT else f"closes {day}{mark}"
    return "rolling" if item.open_status == "rolling" else None


def _why(head: str, item: Opportunity, today: date) -> str:
    parts = [head]
    if item.first_year == "yes":
        parts.append("first-year eligible")
    elif item.first_year == "unclear":
        parts.append("first-year: unclear")
    if item.paid:
        parts.append("funded")
    when = _when(item, today)
    if when:
        parts.append(when)
    return _SEP.join(parts)


def _worth_a_look(item: Opportunity, config: RecommendConfig, days: int | None) -> bool:
    """Whether the item's fit tier and timing let it be yellow (see the module doc)."""
    tier = item.fit_tier
    if tier == "off-topic":
        return False
    if tier == "core" and "core" not in config.yellow_tiers:
        return False
    soon = days is not None and 0 <= days <= config.yellow_maybe_days
    if tier == "maybe" and "maybe" not in config.yellow_tiers and not soon:
        return False
    if days is None:
        return item.first_year in config.yellow_undated_first_year
    return config.yellow_days == 0 or days <= config.yellow_days


def _level(item: Opportunity, config: RecommendConfig, today: date) -> tuple[str | None, str]:
    """(level, head of the why line) for an item that may be recommended."""
    hits = _hits(item, config)
    if not hits and any(_has(term, _text(item)) for term in config.avoid):
        return None, ""
    days = _days_left(item, today)
    soon = days is not None and 0 <= days <= config.red_days
    strong_set = set(config.strong_topics) or {t.label for t in config.topics}
    strong = bool(strong_set & set(hits)) and item.first_year in config.strong_first_year
    if strong and soon:
        return RED, hits[0]
    worth = _worth_a_look(item, config, days)
    if strong and worth:
        return YELLOW, hits[0]
    if hits and worth:
        return YELLOW, hits[0]
    if item.category in config.yellow_categories and item.first_year == "yes" and worth:
        return YELLOW, CATEGORY_LABELS[item.category]
    return None, ""


def _recommended(item: Opportunity, config: RecommendConfig, today: date) -> Opportunity:
    blocked = (
        not config.enabled
        or item.type is OppType.LAB
        or item.status is not Status.ACTIVE
        or item.open_status in WATCH_STATUSES
    )
    if blocked:
        return item
    if item.application:
        days = _days_left(item, today)
        if days is not None and 0 <= days <= config.red_days:
            why = _SEP.join(w for w in ("your application", _when(item, today)) if w)
            return replace(item, rec_level=RED, rec_why=why)
        return item
    if item.first_year == "no":
        return item
    level, head = _level(item, config, today)
    if level is None:
        return item
    return replace(item, rec_level=level, rec_why=_why(head, item, today))


def annotate(
    items: list[Opportunity], rec: Recommend, today: date, *, warnings: list[str]
) -> list[Opportunity]:
    """``items`` with the chosen applications marked (``application``, ``stage``, ``kit``)
    and ``rec_level``/``rec_why`` set by the rules above (order kept, nothing removed). A
    chosen entry that matches no item (by id, a former id or a merged id) is a warning."""
    by_id = {entry_id(a.entry): a for a in rec.applications}
    found: set[str] = set()
    out: list[Opportunity] = []
    for item in items:
        keys = (item.id, *item.former_ids, *item.merged_ids)
        app = next((by_id[k] for k in keys if k in by_id), None)
        if app is not None:
            found.add(app.entry)
            item = replace(item, application=True, stage=app.stage, kit=app.kit)
        out.append(_recommended(item, rec.config, today))
    warnings.extend(
        f"Chosen application {a.entry!r} is not in the opportunity catalogue"
        for a in rec.applications
        if a.entry not in found
    )
    return out
