"""Coarse fit tiers: ``core`` / ``maybe`` / ``off-topic`` per item, from ``fit.toml``.

The user's interests and exclusions live in ``fit.toml`` (and, on the You page, in their saved
state, which overrides the file in the browser with the same rules); nothing is hardcoded.
Tiers are rule-based (``RULE``) until a later AI pass, and they never hide anything:

* ``core``: at least one interest matches and no exclusion does;
* ``off-topic``: an exclusion matches and no interest does;
* ``maybe``: both match (the reason names both), or nothing does.

Matching uses the search index's normalisation and plural forms, over the item's search blob
(tags, one-liner, paper titles, summary, lab page, title, department; never the person's name)
plus its description. ``site/app.js`` ports ``tier_of`` and must agree with it.
"""

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from atelier.models import Opportunity
from atelier.search_index import SEP, build_blob, normalize, unique_terms, variants

RULE = "rule-based"
TIERS = ("core", "maybe", "off-topic")


@dataclass(frozen=True)
class Interest:
    label: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class FitConfig:
    enabled: bool = True
    interests: tuple[Interest, ...] = ()
    exclusions: tuple[str, ...] = ()


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"fit: {what} must be a list of text")
    return tuple(v.strip().lower() for v in value if v.strip())


def load_fit(path: Path) -> FitConfig:
    """Read and validate ``path``. Raises OSError (unreadable) or ValueError (invalid)."""
    with path.open("rb") as fh:
        try:
            raw = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    fit: Any = raw.get("fit", {})
    if not isinstance(fit, dict):
        raise ValueError("fit must be a table")  # noqa: TRY004
    enabled = fit.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("fit: enabled must be true or false")  # noqa: TRY004
    exclusions = _strings(fit.get("exclusions", []), "exclusions")
    table: Any = fit.get("interests", {})
    if not isinstance(table, dict):
        raise ValueError("fit: interests must be a table")  # noqa: TRY004
    interests = []
    for label, terms in table.items():
        found = _strings(terms, f"interests.{label}")
        if not found:
            raise ValueError(f"fit: interests.{label} needs at least one term")
        interests.append(Interest(label, found))
    return FitConfig(enabled, tuple(interests), exclusions)


def _text(item: Opportunity) -> str:
    """The normalised text rules match: every blob source and the description, padded."""
    parts = [*build_blob(item).values(), normalize(item.description or "")]
    return f" {SEP.join(p for p in parts if p)} "


def _has(term: str, text: str) -> bool:
    return any(f" {form} " in text for form in variants(term))


def _hit_terms(terms: Iterable[str], text: str) -> list[str]:
    return [t for t in unique_terms(terms) if _has(t, text)]


def tier_of(item: Opportunity, config: FitConfig) -> tuple[str, str] | None:
    """``(tier, one-sentence reason)``; None when the rules are switched off."""
    if not config.enabled:
        return None
    text = _text(item)
    hit_interests = [
        (i.label, _hit_terms(i.terms, text)) for i in config.interests if _hit_terms(i.terms, text)
    ]
    hit_exclusions = _hit_terms(config.exclusions, text)
    interest = hit_interests[0] if hit_interests else None
    if interest and not hit_exclusions:
        return "core", f"{interest[0]}: {interest[1][0]}"
    if hit_exclusions and not interest:
        return "off-topic", f"{hit_exclusions[0]}, with no interest matched"
    if interest:
        return "maybe", f"{interest[0]}, but also {hit_exclusions[0]}"
    return "maybe", "no interest or exclusion matched"


def annotate(items: list[Opportunity], config: FitConfig) -> list[Opportunity]:
    """``items`` with ``fit_tier`` and ``fit_why`` set (order kept, nothing removed)."""
    if not config.enabled:
        return items
    out: list[Opportunity] = []
    for item in items:
        found = tier_of(item, config)
        out.append(item if found is None else replace(item, fit_tier=found[0], fit_why=found[1]))
    return out


def tier_counts(items: Iterable[Opportunity]) -> dict[str, int]:
    counts = dict.fromkeys(TIERS, 0)
    for item in items:
        if item.fit_tier in counts:
            counts[item.fit_tier] += 1
    return counts


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "interest"


def config_json(config: FitConfig) -> dict[str, Any]:
    """The payload form: interests as lens-shaped ``{id, name, topics}`` for the You page."""
    return {
        "rule": RULE,
        "tiers": list(TIERS),
        "enabled": config.enabled,
        "interests": [
            {"id": _slug(i.label), "name": i.label, "topics": list(i.terms)}
            for i in config.interests
        ],
        "exclusions": list(config.exclusions),
    }
