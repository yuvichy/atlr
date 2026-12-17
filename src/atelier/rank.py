"""Rank opportunities by topical fit only.

Score never depends on restrictions, pay, class year, citizenship, selectivity
or deadline closeness. Weak matches are kept; nothing is dropped.
"""

import re
from dataclasses import replace
from datetime import date

from atelier.models import Opportunity, OppType
from atelier.profile import Profile

NO_MATCH_SCORE = 0.1
# Items open to students of every field (college-wide programmes) with no topical match. This is
# about relevance to everyone, not ease: restrictions and pay never change it.
GENERAL_SCORE = 0.5
EXCLUDED_SCORE = 0.05
BASE_MATCH = 0.5
FULL_MATCH_TERMS = 3
WORKS_BONUS_PER_HIT = 0.03
WORKS_BONUS_CAP = 0.1


def _term_in(term: str, text: str) -> bool:
    """True if every word of term appears as a whole word (optional plural) in text (case-insensitive)."""
    words = term.lower().split()
    return bool(words) and all(re.search(rf"\b{re.escape(w)}(?:s|es)?\b", text) for w in words)


def _matched_terms(terms: tuple[str, ...], text: str) -> list[str]:
    return [t.lower() for t in terms if _term_in(t, text)]


def _text(item: Opportunity) -> str:
    return " ".join((*item.fields, item.title, *item.recent_works)).lower()


def score(item: Opportunity, profile: Profile) -> Opportunity:
    text = _text(item)
    hits = _matched_terms(profile.include_fields, text)
    if hits:
        value = BASE_MATCH + (1 - BASE_MATCH) * min(1.0, len(hits) / FULL_MATCH_TERMS)
        if item.type is OppType.LAB:
            n_works = sum(
                any(_term_in(t, w.lower()) for t in profile.include_fields)
                for w in item.recent_works
            )
            value += min(WORKS_BONUS_CAP, WORKS_BONUS_PER_HIT * n_works)
        return replace(
            item,
            score=min(1.0, value),
            maybe=False,
            why_match=f"Matches your interests: {', '.join(hits)}",
        )
    if item.general:
        return replace(item, score=GENERAL_SCORE, maybe=False, why_match="Open to all fields")
    excluded = _matched_terms(profile.exclude_fields, text)
    if excluded:
        return replace(
            item,
            score=EXCLUDED_SCORE,
            maybe=True,
            why_match=f"Mostly outside your interests ({', '.join(excluded)})",
        )
    return replace(
        item,
        score=NO_MATCH_SCORE,
        maybe=False,
        why_match="No match with your interests",
    )


def _sort_key(item: Opportunity) -> tuple[float, bool, date, str]:
    return (-item.score, item.deadline is None, item.deadline or date.max, item.title)


def rank(items: list[Opportunity], profile: Profile) -> list[Opportunity]:
    return sorted((score(i, profile) for i in items), key=_sort_key)
