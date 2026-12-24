"""The smart-filter search index (``item.search_blob``) and the reference matcher.

A smart filter is a list of concepts (an interest plus its expansion, see
``atelier.smart_filters``). A person or program matches when any concept appears, as whole
words, in any part of its search blob. This module is the reference: the site's JS port must
give exactly the same answers, checked against ``tests/fixtures/smart_filter_vectors.json``.
The full spec is in ``docs/smart-filters-api.md``; in short:

``normalize(text)``
    1. Unicode NFKD; 2. remove combining marks U+0300-U+036F; 3. lower-case (full Unicode
    mapping, as Python ``str.lower`` and JS ``toLowerCase``); 4. every run of characters other
    than ``a-z`` and ``0-9`` becomes one space; 5. strip leading and trailing spaces.

``build_blob(item)``
    An object with up to seven keys, in ``SOURCES`` order, each a normalised text in which
    separate entries (tags, paper titles, departments) are joined by `` | ``. Keys with no text
    are left out. A segment already present under an earlier key (or earlier in the same key)
    is dropped. The person's name is never included (a professor named Field would otherwise
    match "field").

``variants(term)``
    The normalised term plus simple plural forms of its last word (only when that word is at
    least three ASCII letters): ``+s``, ``+es``; ``y`` after a consonant -> ``ies``; ``ies``
    -> ``y``; ``es`` -> drop ``es``; ``s`` (not ``ss``) -> drop ``s``. Junk forms such as
    ``processs`` are harmless (they never occur in text). Sorted, unique.

``match(terms, blob)``
    For each term in order (normalised; empty and repeated normalised terms skipped): the
    sources in ``SOURCES`` order whose padded text ``" " + text + " "`` contains
    ``" " + form + " "`` for some form in ``variants(term)``. Terms with no source are left
    out. Because ``|`` never occurs in a normalised term, a phrase cannot span two entries.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import TypedDict

from atelier.models import Opportunity, OppType

SOURCES = ("tag", "one_liner", "paper", "summary", "lab_page", "title", "department")
SEP = " | "
# Size bounds (characters of normalised text; ``papers`` is a count). Summaries average about
# 410 characters and lab-page words about 70 on the 2026-12-18 data, so these rarely bind.
LIMITS = {"summary": 1200, "lab_page": 600, "paper": 300, "papers": 8, "segment": 200}

_COMBINING = re.compile("[\u0300-\u036f]")
_NON_WORD = re.compile("[^a-z0-9]+")
_ASCII_WORD = re.compile("[a-z]{3,}")


class Hit(TypedDict):
    term: str
    where: list[str]


def normalize(text: str) -> str:
    """Lower-case ASCII words separated by single spaces (see the module doc)."""
    folded = _COMBINING.sub("", unicodedata.normalize("NFKD", text)).lower()
    return _NON_WORD.sub(" ", folded).strip()


def names_one(names: Iterable[str], *texts: object) -> bool:
    """Whether one of ``texts`` holds one of ``names``, as whole words."""
    padded = [f" {normalize(t)} " for t in texts if isinstance(t, str) and t]
    wanted = [normalize(n) for n in names]
    return any(f" {n} " in text for n in wanted if n for text in padded)


def _trim(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` characters, at a word boundary when there is one."""
    if len(text) <= limit:
        return text
    if text[limit] == " ":
        return text[:limit].rstrip()
    head = text[:limit]
    cut = head.rfind(" ")
    return head[:cut] if cut > 0 else head


def _title(item: Opportunity) -> str | None:
    """The academic title for a person (verified profile quote, else the enrichment's); the
    item title (the program's name) for anything else."""
    if item.type is not OppType.LAB:
        return item.title
    if item.profile is not None and item.profile.title is not None:
        return item.profile.title.text
    return item.extras.title if item.extras is not None else None


def _raw_sources(item: Opportunity) -> dict[str, list[tuple[str, int]]]:
    """Each source's raw texts with their length limit, before normalising."""
    seg = LIMITS["segment"]
    p = item.profile
    tags = [*(p.tags if p is not None else ()), *item.fields]
    title = _title(item)
    return {
        "tag": [(t, seg) for t in tags],
        "one_liner": [(p.one_liner, seg)] if p is not None and p.one_liner else [],
        "paper": [(w, LIMITS["paper"]) for w in item.recent_works[: LIMITS["papers"]]],
        "summary": [(p.summary, LIMITS["summary"])] if p is not None and p.summary else [],
        "lab_page": [(p.own_words, LIMITS["lab_page"])] if p is not None and p.own_words else [],
        "title": [(title, seg)] if title else [],
        "department": [(d, seg) for d in item.departments],
    }


def build_blob(item: Opportunity) -> dict[str, str]:
    """The item's search blob: ``{source: "seg | seg"}`` (see the module doc)."""
    raw = _raw_sources(item)
    seen: set[str] = set()
    blob: dict[str, str] = {}
    for source in SOURCES:
        segments: list[str] = []
        for text, limit in raw[source]:
            seg = _trim(normalize(text), limit)
            if seg and seg not in seen:
                seen.add(seg)
                segments.append(seg)
        if segments:
            blob[source] = SEP.join(segments)
    return blob


def variants(term: str) -> list[str]:
    """The normalised term and the plural forms of its last word, sorted (module doc)."""
    norm = normalize(term)
    if not norm:
        return []
    head, _, word = norm.rpartition(" ")
    prefix = f"{head} " if head else ""
    forms = {word}
    if _ASCII_WORD.fullmatch(word):
        forms.update({word + "s", word + "es"})
        if word.endswith("y") and word[-2] not in "aeiou":
            forms.add(word[:-1] + "ies")
        if word.endswith("ies") and len(word) > 4:
            forms.add(word[:-3] + "y")
        if word.endswith("es") and len(word) > 3:
            forms.add(word[:-2])
        if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
            forms.add(word[:-1])
    return sorted(prefix + f for f in forms)


def unique_terms(terms: Iterable[str]) -> list[str]:
    """The normalised, non-empty terms in order, each once."""
    out: list[str] = []
    for term in terms:
        norm = normalize(term)
        if norm and norm not in out:
            out.append(norm)
    return out


def match(terms: Sequence[str], blob: Mapping[str, str]) -> list[Hit]:
    """Which terms hit the blob, and where (see the module doc)."""
    padded = {s: f" {blob[s]} " for s in SOURCES if s in blob}
    hits: list[Hit] = []
    for term in unique_terms(terms):
        needles = [f" {form} " for form in variants(term)]
        where = [s for s, text in padded.items() if any(n in text for n in needles)]
        if where:
            hits.append({"term": term, "where": where})
    return hits
