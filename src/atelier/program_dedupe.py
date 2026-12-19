"""Fold one program listed by several sources into one row.

``dedupe.fold_into_catalogue`` only catches a copy that shares a site (or the organisation)
with a *catalogue* entry, and ``fold_cycles`` only repeats on one site. The same program often
reaches us from the catalogue, the CCRF pages, Career Advancement and the AI step under titles
that differ in brackets ("($5,500 stipend)", "(final deadline)"), plurals, acronym expansions
("Old Estuary Island (OEI)" vs "OEI") and years. ``fold_programs`` folds such copies:

* ``core_tokens``: the title's words without brackets, stop and noise words, months, a season
  before a year, "cohort" and years, trailing plural "s" removed, and a spelled-out acronym
  ("Tidal Upper Lagoon Internship" next to "TULI") replaced by the acronym;
* two items are one program when their core names match and they share a site, or (different
  sites) one name equals or contains the other with at least three words; an item with a
  different year in its title is another cycle; two catalogue entries are never folded;
* deadlines at most 14 days apart (on one site a missing date is no obstacle; on different
  sites both must be dated and close, or both name the same organisation), or the same page (one page listing several dates folds, and the safe date is kept unconfirmed
  with every claim, as ``normalize.merge_duplicates`` does).

The primary is the catalogue entry, else the item with the most trustworthy date, else the
one found by most sources. Its title, id and dates stay; the copies' eligibility, notes,
links and sources are filled in. The copies' ids become the primary's ``merged_ids`` (not
``former_ids``): stars, notes and statuses saved under them follow, but a not-for-me on a copy
never hides the program, and the move is undone on the page when the copy is listed again
(``moved_from`` in ``site/app.js``). Folds are reported in ``data/program_dedupe.json``.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from atelier.catalogue import SOURCE_NAME
from atelier.dedupe import (
    _YEAR,
    CYCLE_WORDS,
    MONTHS,
    STOP_WORDS,
    _hosts,
    _urls,
    name_tokens,
)
from atelier.models import DeadlineClaim, DeadlineKind, Opportunity, OppType
from atelier.normalize import TITLE_DEADLINE_DAYS, claims_of, merge_duplicates
from atelier.state import atomic_write_json

MERGED_CAP = 32
NOISE = frozenset(["uchicago", "university", "chicago", "final", "deadline", "stipend"])
# Words too common to make a one-word name mean anything on its own.
SEASONS = frozenset(["spring", "summer", "fall", "autumn", "winter"])
_SEASON_YEAR = re.compile(
    r"\b(?:spring|summer|fall|autumn|winter)\s+(?=(?:19|20)\d\d\b)", re.IGNORECASE
)
_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_ACRONYM = re.compile(r"^[A-Z][A-Z0-9]{1,7}$")
_KIND_RANK = {
    DeadlineKind.REAL: 3,
    DeadlineKind.UNCONFIRMED: 2,
    DeadlineKind.PLACEHOLDER: 1,
    DeadlineKind.NONE: 0,
}


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    return "".join(c for c in folded if not unicodedata.combining(c))


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word


def _acronyms(title: str) -> list[str]:
    inside = re.findall(r"\(([^)]*)\)", title)
    bare = re.findall(r"[A-Za-z0-9]+", _BRACKETS.sub(" ", title))
    return [w for w in (*inside, *bare) if _ACRONYM.match(w)]


def _expansion(words: list[str], acronym: str) -> list[int]:
    """Indices of the words that spell ``acronym`` (stop words skipped), else none."""
    letters = acronym.lower()
    solid = [n for n, w in enumerate(words) if w not in STOP_WORDS]
    for start in range(len(solid) - len(letters) + 1):
        run = solid[start : start + len(letters)]
        if "".join(words[n][0] for n in run) == letters:
            return run
    return []


def core_tokens(title: str) -> set[str]:
    """The program's name (see the module docstring)."""
    text = _plain(title)
    words = re.findall(r"[a-z0-9]+", _SEASON_YEAR.sub(" ", _BRACKETS.sub(" ", text)).casefold())
    drop: set[int] = set()
    acronyms = {a.casefold() for a in _acronyms(text)}
    for acronym in sorted(acronyms):
        drop |= {n for n in _expansion(words, acronym) if words[n] != acronym}
    named = {w.casefold() for w in re.findall(r"\(([A-Za-z0-9]+)\)", text)}  # "(Fermilab)"
    words = [*words, *(a for a in sorted(acronyms | named) if a not in words)]
    return {
        _stem(w)
        for n, w in enumerate(words)
        if n not in drop
        and w not in STOP_WORDS
        and w not in NOISE
        and w not in MONTHS
        and w not in CYCLE_WORDS
        and not _YEAR.fullmatch(w)
    }


def _years(item: Opportunity) -> set[str]:
    return set(_YEAR.findall(item.title))


def _catalogued(item: Opportunity) -> bool:
    return SOURCE_NAME in item.sources


def _eligible(item: Opportunity) -> bool:
    return item.type in (OppType.POSITION, OppType.FUNDING)


def _same_name(a: set[str], b: set[str], *, one_site: bool) -> bool:
    """One name equals or contains the other, and what only the longer one adds is not a
    season ("Summer" vs the academic-year grant). Contained names need two words on one site,
    three on different sites; equal names need three on different sites."""
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    if not small or not small <= large or (large - small) & SEASONS:
        return False
    if small == large:
        return one_site or len(small) >= 3
    if one_site:
        return len(small) >= 2
    return len(small) >= 3


def _days(item: Opportunity) -> set[date]:
    return {c.deadline for c in claims_of(item)}


def _close(a: set[date], b: set[date]) -> bool:
    return min(abs((x - y).days) for x in a for y in b) <= TITLE_DEADLINE_DAYS


def _org(item: Opportunity) -> set[str]:
    return name_tokens(item.organisation or "")


def same_program(
    a: Opportunity,
    b: Opportunity,
    days_a: set[date] | None = None,
    days_b: set[date] | None = None,
) -> bool:
    """Whether two eligible items are one program. ``days_*`` are the dates each item's page
    lists (default its own). On one site a missing date is no obstacle; on different sites
    the dates must both exist and be close, or both items name the same organisation."""
    if _catalogued(a) and _catalogued(b):
        return False
    ya, yb = _years(a), _years(b)
    if ya and yb and not ya & yb:
        return False
    same_page = bool(_urls(a) & _urls(b))
    one_site = same_page or bool(_hosts(a) & _hosts(b))
    if not _same_name(core_tokens(a.title), core_tokens(b.title), one_site=one_site):
        return False
    da = _days(a) if days_a is None else days_a
    db = _days(b) if days_b is None else days_b
    if same_page:
        return True
    if one_site:
        return not da or not db or _close(da, db)
    if da and db and _close(da, db):
        return True
    return bool(_org(a)) and _org(a) == _org(b)


def _trust(item: Opportunity) -> tuple[bool, int, bool, int, str]:
    return (
        not _catalogued(item),
        -_KIND_RANK[item.deadline_kind],
        item.eligibility is None,
        -len(item.sources),
        item.id,
    )


@dataclass(frozen=True)
class ProgramMerge:
    """Items folded into one program: ids and titles (primary first) and the surviving id."""

    survivor: str
    ids: tuple[str, ...]
    titles: tuple[str, ...]


def _clusters(items: list[Opportunity], cand: list[int]) -> list[list[int]]:
    """Groups of candidates in which *every* pair is the same program (complete link: a chain
    A~B~C never glues A to C). An item joins the first group it matches throughout; the most
    trustworthy item starts a group. A page that lists several dates counts them all when
    its items are compared."""
    ordered = sorted(cand, key=lambda n: _trust(items[n]))
    page = {n: _urls(items[n]) for n in cand}
    days = {
        n: set().union(*(_days(items[m]) for m in cand if page[m] & page[n])) | _days(items[n])
        for n in cand
    }
    groups: list[list[int]] = []
    for n in ordered:
        for group in groups:
            if all(same_program(items[n], items[m], days[n], days[m]) for m in group):
                group.append(n)
                break
        else:
            groups.append([n])
    return [g for g in groups if len(g) > 1]


def _keep_deadlines(merged: Opportunity, group: list[Opportunity], today: date) -> Opportunity:
    """``merged`` with every distinct dated deadline of the group kept as a claim, labelled by
    the quote or else the title of the listing it came from (``merge_duplicates`` keeps one
    claim per source page, so a page listing a priority and a final date would lose one). The
    earliest upcoming date is shown, unconfirmed; one agreed date leaves no claims."""
    found: dict[date, DeadlineClaim] = {}
    for member in group:
        for c in claims_of(member):
            label = c.quote or member.title
            found.setdefault(c.deadline, replace(c, quote=label))
    if len(found) < 2:
        return merged
    ordered = tuple(found[d] for d in sorted(found))
    shown = next((c for c in ordered if c.deadline >= today), ordered[0])
    return replace(
        merged,
        deadline=shown.deadline,
        deadline_kind=DeadlineKind.UNCONFIRMED,
        evidence_quote=shown.quote,
        deadline_claims=ordered,
    )


def _fold(group: list[Opportunity], today: date) -> tuple[Opportunity, ProgramMerge]:
    ordered = sorted(group, key=_trust)
    head, rest = ordered[0], ordered[1:]
    copy_ids = tuple(dict.fromkeys(i for c in rest for i in (c.id, *c.former_ids, *c.merged_ids)))
    renamed = [replace(c, id=head.id, former_ids=(), merged_ids=()) for c in rest]
    (merged,) = merge_duplicates([head, *renamed], today=today)
    ids = tuple(dict.fromkeys((*merged.merged_ids, *copy_ids)))
    merged = _keep_deadlines(merged, ordered, today)
    folded = replace(
        merged,
        former_ids=head.former_ids,
        merged_ids=tuple(i for i in ids if i != head.id)[:MERGED_CAP],
    )
    return folded, ProgramMerge(
        head.id, (head.id, *(c.id for c in rest)), tuple(c.title for c in ordered)
    )


def fold_programs(
    items: list[Opportunity], *, today: date
) -> tuple[list[Opportunity], list[ProgramMerge]]:
    """``items`` with every program listed more than once folded into one row (see the module
    docstring), and the folds made. The list is returned as is when nothing folds."""
    cand = [n for n, i in enumerate(items) if _eligible(i)]
    groups = _clusters(items, cand)
    if not groups:
        return items, []
    out = list(items)
    gone: set[int] = set()
    merges: list[ProgramMerge] = []
    for members in groups:
        folded, merge = _fold([items[n] for n in members], today)
        at = next(n for n in members if items[n].id == merge.survivor)
        out[at] = folded
        gone |= set(members) - {at}
        merges.append(merge)
    return [i for n, i in enumerate(out) if n not in gone], merges


def save_report(path: Path, merges: Iterable[ProgramMerge], today: date) -> None:
    """Write ``data/program_dedupe.json``: every group of listings folded into one program."""
    atomic_write_json(
        path,
        {
            "version": 1,
            "date": today.isoformat(),
            "merged": [
                {"survivor": m.survivor, "ids": list(m.ids), "titles": list(m.titles)}
                for m in merges
            ],
        },
    )
