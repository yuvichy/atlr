"""Coarse fit tiers: ``core`` / ``maybe`` / ``off-topic`` per item, from ``fit.toml``.

The user's interests and exclusions live in ``local/fit.toml``, a copy of ``fit.example.toml``
(and, on the You page, in their saved state, which overrides the file in the browser with the
same rules); nothing is hardcoded.
Tiers are rule-based (``RULE``) until a later AI pass, and they never hide anything:

* ``core``: an interest matches what the item says it is about (topic tags, one-liner, title,
  department, description) and no exclusion matches anywhere;
* ``off-topic``: an exclusion matches and no interest does, anywhere;
* ``maybe``: both match (the reason names both), only a ``broad`` interest (a generic one such
  as "ML and AI", listed in ``fit.toml``) matches, an interest appears only in the summary or
  paper titles (a passing mention), or nothing matches. A broad interest still counts as core
  when a specific one matches too.

A topic tag that only an OpenAlex topic search put on a person (their sources hold
``OpenAlex: <tag>``) says what was searched for, not what the person works on. Unless at least
``search_tag_support`` other places (summary, lab page, paper titles, department, description)
also mention it, that tag counts like a passing mention (``0`` switches this off).

Matching uses the search index's normalisation and plural forms, over the item's search blob
(never the person's name) plus its description. ``site/app.js`` ports ``tier_of`` and must agree with it.
"""

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from atelier.models import Opportunity
from atelier.search_index import SEP, build_blob, normalize, unique_terms, variants

# The page's limits (LENS_LIMITS in server.py): a longer file would make the page refuse it.
MAX_INTERESTS, MAX_LABEL, MAX_TERMS, MAX_TERM, MAX_EXCLUSIONS = 30, 40, 40, 60, 40
MAX_SUPPORT = 20
SEARCH_PREFIX = "OpenAlex: "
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
    broad: tuple[str, ...] = ()
    search_tag_support: int = 0


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"fit: {what} must be a list of text")
    out = tuple(v.strip().lower() for v in value if v.strip())
    if any(len(v) > MAX_TERM for v in out):
        raise ValueError(f"fit: {what} terms are at most {MAX_TERM} characters")
    return out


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
    if len(exclusions) > MAX_EXCLUSIONS:
        raise ValueError(f"fit: at most {MAX_EXCLUSIONS} exclusions")
    table: Any = fit.get("interests", {})
    if not isinstance(table, dict):
        raise ValueError("fit: interests must be a table")  # noqa: TRY004
    interests = []
    for label, terms in table.items():
        found = _strings(terms, f"interests.{label}")
        if not found:
            raise ValueError(f"fit: interests.{label} needs at least one term")
        if len(label) > MAX_LABEL or len(found) > MAX_TERMS:
            raise ValueError(
                f"fit: interests.{label} is too long (label {MAX_LABEL}, terms {MAX_TERMS})"
            )
        interests.append(Interest(label, found))
    if len(interests) > MAX_INTERESTS or len({_slug(i.label) for i in interests}) != len(interests):
        raise ValueError(f"fit: at most {MAX_INTERESTS} interests, with distinct names")
    broad = _strings(fit.get("broad", []), "broad")
    unknown = [b for b in broad if b not in {i.label.lower() for i in interests}]
    if unknown:
        raise ValueError(f"fit: broad names interests that do not exist: {unknown}")
    support = fit.get("search_tag_support", 0)
    if isinstance(support, bool) or not isinstance(support, int) or not 0 <= support <= MAX_SUPPORT:
        raise ValueError(f"fit: search_tag_support must be a whole number from 0 to {MAX_SUPPORT}")
    return FitConfig(enabled, tuple(interests), exclusions, broad, support)


STRONG = ("tag", "one_liner", "title", "department")


def _unsupported_search_tags(item: Opportunity, blob: dict[str, str], need: int) -> set[str]:
    """Tags only an OpenAlex topic search put on ``item`` that fewer than ``need`` other
    places (the blob without its tags, plus the description) mention."""
    prefix = len(SEARCH_PREFIX)
    searched = {normalize(s[prefix:]) for s in item.sources if s.startswith(SEARCH_PREFIX)}
    tags = [t for t in blob.get("tag", "").split(SEP) if t in searched]
    if need <= 0 or not tags:
        return set()
    others = [normalize(item.description or "")]
    others += [seg for k, v in blob.items() if k != "tag" for seg in v.split(SEP)]
    return {t for t in tags if sum(_has(t, f" {seg} ") for seg in others) < need}


def _texts(item: Opportunity, need: int = 0) -> tuple[str, str]:
    """The normalised text rules match, padded: ``(strong, all)``. Strong is what the item says
    it is about (topic tags, one-liner, title, department, description); the rest adds the
    summary, lab page and paper titles, which mention many topics in passing, and the tags only
    a search put there (see ``_unsupported_search_tags``)."""
    blob = dict(build_blob(item))
    weak_tags = _unsupported_search_tags(item, blob, need)
    if weak_tags:
        blob["tag"] = SEP.join(t for t in blob["tag"].split(SEP) if t not in weak_tags)
    strong = [blob[k] for k in STRONG if blob.get(k)] + [normalize(item.description or "")]
    rest = [v for k, v in blob.items() if k not in STRONG]
    rest += sorted(weak_tags)
    pad = SEP.join
    return f" {pad(p for p in strong if p)} ", f" {pad(p for p in [*strong, *rest] if p)} "


def _has(term: str, text: str) -> bool:
    return any(f" {form} " in text for form in variants(term))


def _hit_terms(terms: Iterable[str], text: str) -> list[str]:
    return [t for t in unique_terms(terms) if _has(t, text)]


def _broad(interest: Interest, config: FitConfig) -> bool:
    return interest.label.lower() in config.broad


def _first_interest(config: FitConfig, text: str) -> tuple[str, str] | None:
    for interest in config.interests:
        hits = _hit_terms(interest.terms, text)
        if hits:
            return interest.label, hits[0]
    return None


def tier_of(item: Opportunity, config: FitConfig) -> tuple[str, str] | None:
    """``(tier, one-sentence reason)``; None when the rules are switched off."""
    if not config.enabled:
        return None
    strong, everything = _texts(item, config.search_tag_support)
    specific = replace(
        config, interests=tuple(i for i in config.interests if not _broad(i, config))
    )
    main = _first_interest(specific, strong)
    generic = None if main else _first_interest(config, strong)
    passing = None if main or generic else _first_interest(config, everything)
    interest = main or generic or passing
    excluded = _hit_terms(config.exclusions, everything)
    if main and not excluded:
        return "core", f"{main[0]}: {main[1]}"
    if excluded and not interest:
        return "off-topic", f"{excluded[0]}, with no interest matched"
    if interest and excluded:
        return "maybe", f"{interest[0]}, but also {excluded[0]}"
    if generic:
        return "maybe", f"{generic[0]}: {generic[1]}, a broad topic on its own"
    if interest:
        return "maybe", f"{interest[0]}: {interest[1]}, only in the summary or papers"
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
        "broad": list(config.broad),
        "search_tag_support": config.search_tag_support,
    }
