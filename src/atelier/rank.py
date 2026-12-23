"""Rank opportunities by topical fit only.

Score never depends on restrictions, pay, class year, citizenship, selectivity
or deadline closeness. Weak matches are kept; nothing is dropped.

The fit method is pluggable: ``profile.fit.method`` names a scorer in ``SCORERS``. Only
``"keywords"`` exists today (whole-word interest matching, with the knobs of
``atelier.profile.FitConfig``; its defaults are the original constants).

Extension point: a future ``method = "ai"`` (scoring against the student's statement) is a
function ``(items, profile) -> items`` that sets ``score``, ``maybe`` and ``why_match`` on every
item and drops none. Register it in ``SCORERS`` and add its name to
``atelier.profile.FIT_METHODS``; scorers take the whole list so such a method can batch its
calls (and fall back to ``keyword_fit`` when unavailable).
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date

from atelier.appointments import UNVERIFIED_CHECKS, apply_faculty_status, group
from atelier.models import Opportunity, OppType
from atelier.profile import FitConfig, Profile

Scorer = Callable[[Sequence[Opportunity], Profile], list[Opportunity]]

# The default knobs, kept as names for readers and older imports.
_DEFAULTS = FitConfig()
NO_MATCH_SCORE = _DEFAULTS.no_match_score
GENERAL_SCORE = _DEFAULTS.general_score
EXCLUDED_SCORE = _DEFAULTS.excluded_score
BASE_MATCH = _DEFAULTS.base_match
FULL_MATCH_TERMS = _DEFAULTS.full_match_terms
WORKS_BONUS_PER_HIT = _DEFAULTS.works_bonus_per_hit
WORKS_BONUS_CAP = _DEFAULTS.works_bonus_cap


def _term_in(term: str, text: str) -> bool:
    """True if every word of term appears as a whole word (optional plural) in text (case-insensitive)."""
    words = term.lower().split()
    return bool(words) and all(re.search(rf"\b{re.escape(w)}(?:s|es)?\b", text) for w in words)


def _matched_terms(terms: tuple[str, ...], text: str) -> list[str]:
    return [t.lower() for t in terms if _term_in(t, text)]


def _text(item: Opportunity) -> str:
    return " ".join((*item.fields, item.title, *item.recent_works)).lower()


def _keyword_score(item: Opportunity, profile: Profile) -> Opportunity:
    fit = profile.fit
    weights = fit.term_weights
    # A term weighted 0 is switched off: it neither matches nor earns a works bonus.
    include = tuple(t for t in profile.include_fields if weights.get(t.lower(), 1.0) > 0)
    text = _text(item)
    hits = _matched_terms(include, text)
    if hits:
        weighted = sum(weights.get(t, 1.0) for t in hits)
        value = fit.base_match + (1 - fit.base_match) * min(1.0, weighted / fit.full_match_terms)
        if item.type is OppType.LAB:
            n_works = sum(any(_term_in(t, w.lower()) for t in include) for w in item.recent_works)
            value += min(fit.works_bonus_cap, fit.works_bonus_per_hit * n_works)
        return replace(
            item,
            score=min(1.0, value),
            maybe=False,
            why_match=f"Matches your interests: {', '.join(hits)}",
        )
    if item.general:
        return replace(item, score=fit.general_score, maybe=False, why_match="Open to all fields")
    excluded = _matched_terms(profile.exclude_fields, text)
    if excluded:
        return replace(
            item,
            score=fit.excluded_score,
            maybe=True,
            why_match=f"Mostly outside your interests ({', '.join(excluded)})",
        )
    return replace(
        item,
        score=fit.no_match_score,
        maybe=False,
        why_match="",  # D180: what did not match is never said, so there is nothing to say
    )


def keyword_fit(items: Sequence[Opportunity], profile: Profile) -> list[Opportunity]:
    """The ``"keywords"`` method: whole-word matching of the profile's interests."""
    return [_keyword_score(i, profile) for i in items]


SCORERS: dict[str, Scorer] = {"keywords": keyword_fit}


def score(item: Opportunity, profile: Profile) -> Opportunity:
    """One item scored with the profile's fit method."""
    return SCORERS[profile.fit.method]([item], profile)[0]


def unverified(item: Opportunity) -> bool:
    """Found only through OpenAlex and not verified (``faculty_check``)."""
    return item.faculty_check in UNVERIFIED_CHECKS


def _labelled(item: Opportunity) -> Opportunity:
    """A non-core person says why first in "why listed" (fit score unchanged)."""
    raw = item.faculty_note or ""
    note = raw[:1].upper() + raw[1:] + "."
    if not raw or item.why_match.startswith(note):
        return item
    return replace(item, why_match=f"{note} {item.why_match}".strip())


def _sort_key(item: Opportunity) -> tuple[int, float, bool, date, str]:
    return (group(item), -item.score, item.deadline is None, item.deadline or date.max, item.title)


def rank(items: list[Opportunity], profile: Profile) -> list[Opportunity]:
    """Score with the profile's fit method, mark each person's faculty status
    (``atelier.appointments``), then sort by fit within groups: core faculty and everything
    else first, then people with a primary appointment elsewhere or a part-time one, then
    unverified people, whatever their fit."""
    scored = SCORERS[profile.fit.method](items, profile)
    marked = apply_faculty_status(scored, profile.faculty_status)
    return sorted((_labelled(i) for i in marked), key=_sort_key)
