"""Coarse fit tiers: ``core`` / ``maybe`` / ``off-topic`` per item, from ``fit.toml``.

The user's interests and exclusions live in ``local/fit.toml``, a copy of ``fit.example.toml``
(and, on the You page, in their saved state, which overrides the file in the browser with the
same rules); nothing is hardcoded.
The same file holds the rules for what Opportunities shows by default (``[worth]``,
``atelier.worth``); without them nothing is hidden. ``[learn]`` says whether the refresh learns the
order of labs of equal fit from your marks (``atelier.me.learn``); without it, it does not.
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
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from atelier.models import Opportunity
from atelier.search_index import SEP, build_blob, normalize, unique_terms, variants
from atelier.worth import WorthConfig, parse_worth

# The page's limits (LENS_LIMITS in server.py): a longer file would make the page refuse it.
MAX_INTERESTS, MAX_LABEL, MAX_TERMS, MAX_TERM, MAX_EXCLUSIONS = 30, 40, 40, 60, 40
MAX_SUPPORT = 20
MAX_AFTER = 1000
MAX_LAB_NAME = 200
SEARCH_PREFIX = "OpenAlex: "
RULE = "rule-based"
TIERS = ("core", "maybe", "off-topic")


@dataclass(frozen=True)
class Interest:
    label: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class LearnConfig:
    """``[learn]``: whether the refresh learns the order of equal labs from your marks
    (``atelier.me.learn``), after how many new marks, and the labs you said you would write to."""

    on: bool = False
    after: int = 5
    liked: tuple[str, ...] = ()


@dataclass(frozen=True)
class FitConfig:
    enabled: bool = True
    interests: tuple[Interest, ...] = ()
    exclusions: tuple[str, ...] = ()
    broad: tuple[str, ...] = ()
    search_tag_support: int = 0
    # ``[fit.threads]``: (interest label, weight 0-1) in file order; empty means "the interests'
    # own order" (see ``thread_weights``)
    threads: tuple[tuple[str, float], ...] = ()
    # ``[worth]``: what is worth your time (``atelier.worth``)
    worth: WorthConfig = field(default_factory=WorthConfig)
    # ``[learn]``: learning from your marks (``atelier.me.learn``)
    learn: LearnConfig = field(default_factory=LearnConfig)


def _learn(table: object) -> LearnConfig:
    if not isinstance(table, dict):
        raise ValueError("learn must be a table")  # noqa: TRY004
    unknown = sorted(table.keys() - {"on", "after", "liked"})
    if unknown:
        raise ValueError(f"learn: unknown settings: {', '.join(unknown)}")
    on, after = table.get("on", LearnConfig.on), table.get("after", LearnConfig.after)
    if not isinstance(on, bool):
        raise ValueError("learn: on must be true or false")  # noqa: TRY004
    if isinstance(after, bool) or not isinstance(after, int) or not 1 <= after <= MAX_AFTER:
        raise ValueError(f"learn: after must be a whole number from 1 to {MAX_AFTER}")
    liked = table.get("liked", [])
    if not isinstance(liked, list) or not all(
        isinstance(name, str) and len(name) <= MAX_LAB_NAME for name in liked
    ):
        raise ValueError("learn: liked must be a list of lab names")
    names = dict.fromkeys(name.strip() for name in liked)
    return LearnConfig(on, after, tuple(name for name in names if name))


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
    threads = _threads(fit.get("threads", {}), [i.label for i in interests])
    worth = parse_worth(raw.get("worth", {}))
    learn = _learn(raw.get("learn", {}))
    return FitConfig(enabled, tuple(interests), exclusions, broad, support, threads, worth, learn)


def _threads(table: object, labels: list[str]) -> tuple[tuple[str, float], ...]:
    if not isinstance(table, dict):
        raise ValueError("fit: threads must be a table of interest name = weight")  # noqa: TRY004
    out = []
    for label, weight in table.items():
        if isinstance(weight, bool) or not isinstance(weight, int | float) or not 0 <= weight <= 1:
            raise ValueError(f"fit: threads.{label} must be a number from 0 to 1")
        if label in labels:  # one naming a removed interest is ignored (the You page removes)
            out.append((str(label), float(weight)))
    return tuple(out)


def thread_weights(config: FitConfig) -> dict[str, float]:
    """How much each interest ("thread") counts when ordering people of equal fit, 0 to 1. With
    no ``[fit.threads]`` table the interests' own order in the file decides: the first weighs
    1, each next one a step less, the last ``1 / n``. With a table, its weights are used and an
    interest it leaves out weighs 0. The evidence rater names each person's thread."""
    if config.threads:
        given = dict(config.threads)
        return {**given, **{i.label: 0.0 for i in config.interests if i.label not in given}}
    n = len(config.interests)
    return {i.label: round(1 - k / n, 4) for k, i in enumerate(config.interests)}


STRONG = ("tag", "one_liner", "title", "department")


def _unsupported_search_tags(
    sources: Iterable[str], description: str | None, blob: dict[str, str], need: int
) -> set[str]:
    """Tags only an OpenAlex topic search put on an item that fewer than ``need`` other
    places (the blob without its tags, plus the description) mention."""
    prefix = len(SEARCH_PREFIX)
    searched = {normalize(s[prefix:]) for s in sources if s.startswith(SEARCH_PREFIX)}
    tags = [t for t in blob.get("tag", "").split(SEP) if t in searched]
    if need <= 0 or not tags:
        return set()
    others = [normalize(description or "")]
    others += [seg for k, v in blob.items() if k != "tag" for seg in v.split(SEP)]
    return {t for t in tags if sum(_has(t, f" {seg} ") for seg in others) < need}


def _texts(
    blob: Mapping[str, str], sources: Iterable[str], description: str | None, need: int
) -> tuple[str, str]:
    """The normalised text rules match, padded: ``(strong, all)``. Strong is what the item says
    it is about (topic tags, one-liner, title, department, description); the rest adds the
    summary, lab page and paper titles, which mention many topics in passing, and the tags only
    a search put there (see ``_unsupported_search_tags``)."""
    blob = dict(blob)
    weak_tags = _unsupported_search_tags(sources, description, blob, need)
    if weak_tags:
        blob["tag"] = SEP.join(t for t in blob["tag"].split(SEP) if t not in weak_tags)
    strong = [blob[k] for k in STRONG if blob.get(k)] + [normalize(description or "")]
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
    return tier_of_blob(build_blob(item), item.sources, item.description, config)


def tier_of_blob(
    blob: Mapping[str, str], sources: Iterable[str], description: str | None, config: FitConfig
) -> tuple[str, str] | None:
    """``tier_of`` for something already written to the site (its ``search_blob``)."""
    if not config.enabled:
        return None
    strong, everything = _texts(blob, sources, description, config.search_tag_support)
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
        "threads": [{"name": k, "weight": w} for k, w in thread_weights(config).items()],
    }


def match_thread(text: str, interests: Iterable[tuple[str, Iterable[str]]]) -> str | None:
    """The label of the first interest (in the order given) one of whose terms ``text``
    mentions, as whole words; None when none does. Used to place an older evidence rating that
    names no thread."""
    padded = f" {normalize(text)} "
    for label, terms in interests:
        if _hit_terms(terms, padded):
            return label
    return None


# -- the tier from an evidence rating ------------------------------------------------------------


def evidence_tier(evidence: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """``(tier, reason)`` from an evidence rating (``atelier me evidence``), None without a fit.
    Fit 4-5 is core, 3 maybe, 1-2 off-topic; a person who builds AI (``ai_role`` "builds_ai",
    as exported: a role the text did not back is "uncertain") moves up one tier, since machine
    learning itself is one of the student's threads, so an ML researcher rated 3 is core and
    one rated 2 is maybe. "studies_ai" gets no step: it covers law, policy and ethics, and a
    surgeon's "robotic-assisted" study could pass for it. The keyword tier is only the
    fallback: it calls a robotic surgeon core on the word "robotic" and an ML professor maybe."""
    fit = (evidence or {}).get("fit")
    if isinstance(fit, bool) or not isinstance(fit, int):
        return None
    step = 1 if (evidence or {}).get("ai_role") == "builds_ai" else 0
    level = min(fit + step, 5)
    tier = "core" if level >= 4 else "maybe" if level == 3 else "off-topic"
    return tier, f"AI rating: fit {fit} of 5"


def add_evidence_tier(items: Iterable[dict[str, Any]]) -> None:
    """Set each site item's ``fit_tier`` and ``fit_why`` from its ``evidence`` when that has a
    fit; items without one keep the keyword tier."""
    for item in items:
        found = evidence_tier(item.get("evidence"))
        if found is not None:
            item["fit_tier"], item["fit_why"] = found
