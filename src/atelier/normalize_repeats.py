"""Fold repeats across the whole item list, after carry-over (or a light refresh's additions).

The per-run dedupe (``normalize.merge_duplicates``, ``dedupe.fold_into_catalogue``,
``dedupe.fold_cycles``, ``program_dedupe.fold_programs``) only sees this run's fresh items.
Items carried over from the last state (a stale AI wording of a program, a feed item whose
source failed this run) and items a light refresh adds never met them, so each stayed a row of
its own: the audit of 2026-12-21 found the CCRF Commons Summer scholars four times and the PME
REU three times, all copies of one page. ``fold_repeats`` runs the same steps over every
non-lab item that is not dismissed (a dismissed copy is left alone, so a not-for-me never
spreads to the program), plus ``fold_hackathons``: one hackathon listed by MLH and Devpost
under the very same title, dated at most ``HACKATHON_DAYS`` apart (start vs submission end),
by organisers that may be one (the listers' own names are not organisers). Labs are never
touched (``people_dedupe`` owns them).
Copies whose stated date has passed (or that are already past) fold only among themselves:
an old cycle's passed date must never replace an open, rolling or undated program's state and
mark it past.
Last, ids of live items are dropped from every other item's former and merged ids
(``drop_live_aliases``).
"""

from collections.abc import Iterable
from dataclasses import replace
from datetime import date

from atelier.dedupe import fold_cycles, fold_into_catalogue
from atelier.models import DeadlineKind, Opportunity, OppType, Status
from atelier.normalize import (
    _different_institutions,
    _institution,
    merge_duplicates,
    title_words,
)
from atelier.program_dedupe import fold_programs

HACKATHON_DAYS = 3
# Organisation names the hackathon listers give their own listings.
LISTERS = frozenset({"major league hacking", "mlh", "devpost"})


def _organiser(item: Opportunity) -> set[frozenset[str]]:
    if (item.organisation or "").strip().casefold() in LISTERS:
        return set()
    org = _institution(item)
    return {org} if org else set()


def _same_hackathon(a: Opportunity, b: Opportunity) -> bool:
    for item in (a, b):
        if item.type is not OppType.EVENT or item.opp_type != "hackathon" or not item.deadline:
            return False
    assert a.deadline is not None and b.deadline is not None
    words = title_words(a.title, keep_filler=True)
    return (
        bool(words)
        and words == title_words(b.title, keep_filler=True)
        and abs((a.deadline - b.deadline).days) <= HACKATHON_DAYS
        and not _different_institutions(_organiser(a), _organiser(b))
    )


def fold_hackathons(items: list[Opportunity], *, today: date) -> list[Opportunity]:
    """``items`` with each hackathon listed twice (``_same_hackathon``) folded into its first
    listing by a real organiser (else its first listing); the copy's id becomes a former id."""
    target: dict[int, int] = {}
    for n, item in enumerate(items):
        for m in range(n):
            if m not in target and _same_hackathon(items[m], item):
                target[n] = m
                break
    if not target:
        return items
    out = list(items)
    for n, m in sorted(target.items()):
        head, copy = out[m], items[n]
        if not _organiser(head) and _organiser(copy):
            head, copy = copy, head
        renamed = replace(copy, id=head.id, former_ids=(copy.id, *copy.former_ids))
        (out[m],) = merge_duplicates([head, renamed], today=today)
    return [item for n, item in enumerate(out) if n not in target]


def _members(item: Opportunity) -> set[str]:
    return {item.id, *item.former_ids, *item.merged_ids}


def drop_live_aliases(items: list[Opportunity]) -> list[Opportunity]:
    """``items`` with every former or merged id that is another item's own id dropped: an old,
    later split merge left it there, and the site and calendar would otherwise show that live
    item's rating, evidence or entries on this one. Untouched items come back as they were."""
    own = {item.id for item in items}

    def keep(ids: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(i for i in ids if i not in own)

    return [
        replace(item, former_ids=keep(item.former_ids), merged_ids=keep(item.merged_ids))
        if (set(item.former_ids) | set(item.merged_ids)) & own
        else item
        for item in items
    ]


def _passed(item: Opportunity, today: date) -> bool:
    """Whether the item is past, or its stated (not placeholder) date has gone by."""
    return item.status is Status.PAST or (
        item.deadline_kind is not DeadlineKind.PLACEHOLDER
        and item.deadline is not None
        and item.deadline < today
    )


def _fold(items: list[Opportunity], *, today: date, listing: tuple[str, ...]) -> list[Opportunity]:
    if not items:
        return []
    folded = merge_duplicates(items, listing_urls=listing, today=today)
    folded, _ = fold_into_catalogue(folded, today=today, listing_urls=listing)
    folded, _ = fold_cycles(folded, today=today)
    folded, _ = fold_programs(folded, today=today)
    return fold_hackathons(folded, today=today)


def fold_repeats(
    items: list[Opportunity], *, today: date, listing_urls: Iterable[str] = ()
) -> list[Opportunity]:
    """``items`` with repeats among the non-lab, non-dismissed items folded (see the module
    docstring). Each folded program takes the place of its first copy; the list is returned
    as is when nothing folds."""
    listing = tuple(listing_urls)
    pool = [i for i in items if i.type is not OppType.LAB and i.status is not Status.DISMISSED]
    live = [i for i in pool if not _passed(i, today)]
    passed = [i for i in pool if _passed(i, today)]
    folded = _fold(live, today=today, listing=listing) + _fold(passed, today=today, listing=listing)
    if len(folded) == len(pool):
        return drop_live_aliases(items)
    # An item's own id outranks every id it lists: a live item that an old, later split merge
    # left in another's former or merged ids is still its own row.
    own = {item.id: n for n, item in enumerate(folded)}
    owner = {i: n for n, item in enumerate(folded) for i in _members(item) if i not in own}
    owner |= own
    placed: set[int] = set()
    out: list[Opportunity] = []
    in_pool = {id(i) for i in pool}
    for item in items:
        if id(item) not in in_pool:
            out.append(item)
            continue
        n = owner.get(item.id)  # None: absorbed, its id trimmed from the capped id lists
        if n is not None and n not in placed:
            placed.add(n)
            out.append(folded[n])
    # never lose a folded item that no input copy points at
    out.extend(f for n, f in enumerate(folded) if n not in placed)
    return drop_live_aliases(out)
