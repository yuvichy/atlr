"""Merge duplicates, apply placeholder deadlines, and compute status."""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit

from atelier.catalogue import SOURCE_NAME as CATALOGUE_SOURCE
from atelier.models import (
    DeadlineClaim,
    DeadlineKind,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    canonical_url,
    named_apart_from_mail,
    only_mail,
    round_to_show,
)

RECENT_WORKS_CAP = 5
FORMER_IDS_CAP = 16  # as state.MAX_FORMER_IDS
# Words that do not tell two programs apart in a title.
_FILLER_WORDS = (
    "a an and at for in of on the to uchicago university chicago undergraduate undergraduates "
    "program programs programme"
)
_TITLE_FILLER = frozenset(_FILLER_WORDS.split())


_KIND_RANK = {
    DeadlineKind.REAL: 3,
    DeadlineKind.UNCONFIRMED: 2,
    DeadlineKind.PLACEHOLDER: 1,
    DeadlineKind.NONE: 0,
}


def _deadline_source(base: Opportunity, dup: Opportunity) -> Opportunity:
    """Pick the copy whose deadline, kind and quote win: higher kind, then earlier."""
    rb, rd = _KIND_RANK[base.deadline_kind], _KIND_RANK[dup.deadline_kind]
    if rd != rb:
        return dup if rd > rb else base
    if base.deadline is not None and dup.deadline is not None:
        return dup if dup.deadline < base.deadline else base
    return base


_CLAIM_KINDS = (DeadlineKind.REAL, DeadlineKind.UNCONFIRMED)


def claims_of(item: Opportunity) -> tuple[DeadlineClaim, ...]:
    """The deadline statements behind ``item``: its stored claims, else its own dated
    deadline (real or unconfirmed; never an event date or a placeholder)."""
    if item.deadline_claims:
        return item.deadline_claims
    if item.deadline is None or item.deadline_kind not in _CLAIM_KINDS:
        return ()
    if item.type is OppType.EVENT:
        return ()
    url = item.source_urls[0] if item.source_urls else ""
    source = item.sources[0] if item.sources else ""
    return (DeadlineClaim(item.deadline, item.deadline_kind, item.evidence_quote, url, source),)


def _safer(a: DeadlineClaim, b: DeadlineClaim, today: date | None) -> bool:
    """Whether ``a`` is the safer date of one source: an upcoming date beats a passed one,
    then the earlier date wins."""
    a_up = today is None or a.deadline >= today
    b_up = today is None or b.deadline >= today
    return (not a_up, a.deadline) < (not b_up, b.deadline)


# The source name of claims read from programs' own pages (``programs.LABEL``; defined here
# because programs imports this module).
PROGRAM_PAGES = "program pages"
# The AI steps' source names ("ai-discovery", "ai: <page>"): the least trusted dates.
_AI_SOURCE = re.compile(r"^ai\b", re.IGNORECASE)


def claim_trust(claim: DeadlineClaim) -> int:
    """How far a claim's source is trusted when sources disagree: the curated catalogue or the
    program's own page (2), another listing or feed (1), an AI reading (0)."""
    if claim.source in (CATALOGUE_SOURCE, PROGRAM_PAGES):
        return 2
    return 0 if _AI_SOURCE.match(claim.source) else 1


def _resolve(
    claims: tuple[DeadlineClaim, ...], today: date | None
) -> tuple[DeadlineClaim, DeadlineKind, tuple[DeadlineClaim, ...]] | None:
    """The shown claim, its kind and the claims to keep, when sources disagree: two sources
    (source name and page) whose own safe dates differ. The shown date is the earliest
    upcoming one (on or after ``today``) of the most trusted sources that have an upcoming
    date (``claim_trust``: the catalogue or the program's page over feeds, feeds over the AI),
    else the earliest; always unconfirmed, and every claim is kept as a note. None when they
    agree."""
    per_origin: dict[tuple[str, str], DeadlineClaim] = {}
    for claim in claims:  # one claim per source and page: its own safe (earliest) date
        origin = (claim.source, claim.url)
        kept = per_origin.get(origin)
        if kept is None or _safer(claim, kept, today):
            per_origin[origin] = claim
    unique = tuple(per_origin.values())
    if len({c.deadline for c in unique}) < 2:
        return None
    ordered = tuple(sorted(unique, key=lambda c: (c.deadline, -_KIND_RANK[c.kind], c.source)))
    upcoming = [c for c in ordered if today is None or c.deadline >= today]
    if upcoming:
        best = max(claim_trust(c) for c in upcoming)
        shown = next(c for c in upcoming if claim_trust(c) == best)
    else:
        shown = ordered[0]
    return shown, DeadlineKind.UNCONFIRMED, ordered


def with_claims(
    item: Opportunity, claims: tuple[DeadlineClaim, ...], today: date | None
) -> Opportunity:
    """``item`` with the disagreement among ``claims`` resolved (``_resolve``): the safe date
    shown unconfirmed with the claims kept, or ``item`` unchanged without claims when they
    agree. Another source that names one of the program's ``rounds`` does not disagree."""
    if item.rounds:
        days = {r.day for r in item.rounds}
        claims = tuple(c for c in claims if c.source == CATALOGUE_SOURCE or c.deadline not in days)
    resolved = _resolve(claims, today)
    if resolved is None:
        return replace(item, deadline_claims=())
    shown, kind, kept = resolved
    return replace(
        item,
        deadline=shown.deadline,
        deadline_kind=kind,
        evidence_quote=shown.quote,
        deadline_claims=kept,
    )


def refresh_deadline(item: Opportunity, again: Opportunity, today: date) -> Opportunity:
    """``item``'s deadline after a fresh read ``again`` of one of its sources: that source's
    claim is replaced and any disagreement with the other sources' claims is resolved again;
    without a disagreement the fresh deadline wins and no claims are kept. When the re-read
    source states no date, the other sources' safest date stands; when that date came from a
    program page (which filled a deadline the listing lacked), its claim is kept alone (shown
    nowhere) so a later re-read without a date cannot wipe it."""
    fresh = replace(
        item,
        deadline=again.deadline,
        deadline_kind=again.deadline_kind,
        evidence_quote=again.evidence_quote,
        deadline_claims=(),
        rounds=again.rounds or item.rounds,
    )
    others = tuple(c for c in item.deadline_claims if c.source not in again.sources)
    own = claims_of(again)
    if own or not others:
        return with_claims(fresh, (*own, *others), today)
    safest = others[0]
    for claim in others[1:]:
        safest = claim if _safer(claim, safest, today) else safest
    return replace(
        fresh,
        deadline=safest.deadline,
        deadline_kind=safest.kind,
        evidence_quote=safest.quote,
        deadline_claims=(safest,) if safest.source == PROGRAM_PAGES else (),
    )


def _union(a: tuple[str, ...], b: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*a, *b)))


def _newest_profile(a: LabProfile | None, b: LabProfile | None) -> LabProfile | None:
    """The most recently checked profile (the base's on a tie); None never wins."""
    if a is None or b is None:
        return a or b
    return b if b.checked > a.checked else a


def _snapshot(a: date | None, b: date | None) -> date | None:
    """An archived-copy mark survives only if every copy is archived (then the oldest)."""
    return None if a is None or b is None else min(a, b)


def _merge_pair(base: Opportunity, dup: Opportunity, today: date | None = None) -> Opportunity:
    """Combine two copies of one opportunity. Lists are unioned (order kept), single values
    come from the base unless it has none, and flags that mean "a problem" (needs_login,
    stale) survive only if every copy has them. When the copies' sources state different
    deadlines, the earliest (upcoming) one is shown as unconfirmed and every claim is kept."""
    if base.rounds or dup.rounds:  # the list of rounds says which date is next
        src = base if base.rounds else dup
    else:
        src = _deadline_source(base, dup)
    status = Status.DISMISSED if Status.DISMISSED in (base.status, dup.status) else base.status
    merged = replace(
        base,
        source_urls=_union(base.source_urls, dup.source_urls),
        fields=_union(base.fields, dup.fields),
        restrictions=_union(base.restrictions, dup.restrictions),
        recent_works=_union(base.recent_works, dup.recent_works)[:RECENT_WORKS_CAP],
        sources=_union(base.sources, dup.sources),
        former_ids=_union(base.former_ids, dup.former_ids),
        merged_ids=_union(base.merged_ids, dup.merged_ids),
        departments=_union(base.departments, dup.departments),
        profile=_newest_profile(base.profile, dup.profile),
        paid=base.paid if base.paid is not None else dup.paid,
        contact_name=base.contact_name or dup.contact_name,
        contact_url=base.contact_url or dup.contact_url,
        contact_email=base.contact_email or dup.contact_email,
        term=base.term or dup.term,
        needs_login=base.needs_login and dup.needs_login,
        stale=base.stale and dup.stale,
        source_snapshot=_snapshot(base.source_snapshot, dup.source_snapshot),
        saved_copy=base.saved_copy and dup.saved_copy,
        in_directory=base.in_directory or dup.in_directory,
        general=base.general or dup.general,
        deadline=src.deadline,
        deadline_kind=src.deadline_kind,
        evidence_quote=src.evidence_quote,
        first_seen=min(base.first_seen, dup.first_seen),
        last_checked=max(base.last_checked, dup.last_checked),
        score=max(base.score, dup.score),
        status=status,
        category=base.category or dup.category,
        organisation=base.organisation or dup.organisation,
        description=base.description or dup.description,
        eligibility=base.eligibility or dup.eligibility,
        first_year=base.first_year or dup.first_year,
        verified=base.verified or dup.verified,
        open_status=base.open_status or dup.open_status,
        cadence=base.cadence or dup.cadence,
        page_changed=base.page_changed or dup.page_changed,
        opp_type=base.opp_type or dup.opp_type,
        apply_url=base.apply_url or dup.apply_url,
        apply_source=base.apply_source if base.apply_url else dup.apply_source,
        rounds=base.rounds or dup.rounds,
        starts=base.starts or dup.starts,
    )
    merged = named_apart_from_mail(merged, (base, dup))
    return with_claims(merged, (*claims_of(base), *claims_of(dup)), today)


# Which copy names a merged group: directory copies first, then the opportunity catalogue
# (so the user's tracking of a catalogued program keeps one id), parsed pages, OpenAlex, AI.
_ORIGIN_PREFERENCE = ("directory", "catalogue", "parser", "openalex", "ai")


def _identity_key(item: Opportunity) -> tuple[bool, bool, int, str, str, str]:
    origin = item.origin if item.origin in _ORIGIN_PREFERENCE else "ai"
    return (
        not item.in_directory,
        item.type is OppType.LAB and only_mail(item),  # a mail's record is nobody's own
        _ORIGIN_PREFERENCE.index(origin),
        item.id,
        item.type.value,
        item.title,
    )


def _with_identity(merged: Opportunity, copies: list[Opportunity]) -> Opportunity:
    """Give a merged group the id, type, title and contact page of its preferred copy
    (``_identity_key``), so they never depend on the order the collectors produced the copies
    in. A changing id orphans the user's tracking of the item, so it must be a function of the
    group alone; the contact page follows the same copy (for labs it is the id's key), so a
    secondary listing's guessed page never wins by coming first. A preferred copy without a
    contact page keeps the merged one."""
    if len(copies) < 2:
        return merged
    best = min(copies, key=_identity_key)
    former = merged.former_ids
    if best.type is not OppType.LAB:
        # the other copies' ids, so tracking saved under any of them follows the program
        # this run's copies first: trimming keeps the newest ids
        former = _union(tuple(c.id for c in copies), former)
    named = replace(
        merged,
        id=best.id,
        type=best.type,
        title=best.title,
        contact_url=best.contact_url or merged.contact_url,
        former_ids=tuple(i for i in former if i != best.id)[:FORMER_IDS_CAP],
        merged_ids=tuple(i for i in merged.merged_ids if i != best.id)[:FORMER_IDS_CAP],
    )
    return named_apart_from_mail(named, copies)


# Query parameters that only track a click (mailing lists, ads, shares), never name a page.
_TRACKING = re.compile(
    r"^(?:utm_\w+|mc_cid|mc_eid|gclid|fbclid|msclkid|igshid|ref|ref_src|rcm|trk|si|_hsenc|_hsmi"
    r"|mkt_tok)$",
    re.IGNORECASE,
)


def match_url(url: str) -> str:
    """A page's address for matching copies: ``canonical_url`` without the scheme, a leading
    "www.", the trailing slash and the tracking query parameters (``_TRACKING``); the path's
    case and the other query parameters are kept. Never an id (ids use ``canonical_url``)."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k)])
    return host + parts.path.rstrip("/") + (f"?{query}" if query else "")


def _url_keys(item: Opportunity, *, loose: bool = False) -> set[str]:
    """Canonical URLs that identify the item (``match_url`` forms when ``loose``). Labs only
    meet labs (their person page or contact page); other types meet each other whatever type
    each collector gave them."""
    space = "lab" if item.type is OppType.LAB else "item"
    urls = [*item.source_urls]
    if item.type is OppType.LAB and item.contact_url:
        urls.append(item.contact_url)
    key = match_url if loose else canonical_url
    return {f"{space}:{key(u)}" for u in urls}


_ACRONYM_LABEL = re.compile(r"\(\s*[A-Z][A-Z0-9&.]{1,7}\s*\)")
# Title-only matches need deadlines this close (or one side undated): further apart they are
# different cycles or programs; closer, they are one program whose sources disagree.
TITLE_DEADLINE_DAYS = 14


@lru_cache(maxsize=50_000)  # each program is compared with every other
def _title_words(title: str) -> tuple[str, ...]:
    folded = unicodedata.normalize("NFKD", _ACRONYM_LABEL.sub(" ", title))
    plain = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    words = re.findall(r"[a-z0-9]+", plain)
    return tuple(words)


def title_words(title: str, *, keep_filler: bool = False) -> list[str]:
    """The words of a title in order: case, accents and punctuation ignored, an acronym label
    in parentheses ("(LURS)") dropped, and (unless ``keep_filler``) filler such as
    "Undergraduate ... Program" left out. Other qualifiers in parentheses ("(Summer)",
    "(Academic Year)") are kept: they tell programs apart."""
    return [w for w in _title_words(title) if keep_filler or w not in _TITLE_FILLER]


def title_key(title: str) -> str | None:
    """The significant words of a program title, sorted (``title_words``); None when fewer
    than two words are left, which is too little to call two programs the same."""
    words = set(title_words(title))
    return " ".join(sorted(words)) if len(words) >= 2 else None


_GLOBAL_TITLE_WORDS = 4
_NSF_AWARD = re.compile(r"[?&]AWD_ID=(\d+)", re.IGNORECASE)


def _institution(item: Opportunity) -> frozenset[str]:
    return frozenset(title_words(item.organisation or ""))


def _award_ids(item: Opportunity) -> frozenset[str]:
    return frozenset(m for u in item.source_urls for m in _NSF_AWARD.findall(u))


def _different_institutions(a: set[frozenset[str]], b: set[frozenset[str]]) -> bool:
    """Whether two groups are known to be at different institutions: each names one and no name
    of one is contained in a name of the other ("Example State University-North" and
    "Example Polytechnic University-South" are two sites with one program title)."""
    return bool(a and b) and not any(x <= y or y <= x for x in a for y in b)


def _title_keys(item: Opportunity) -> set[str]:
    """Programs (not labs, not events) with the same significant title words on the same site
    are one program listed twice (e.g. a parsed page and an AI find with a guessed URL). On a
    site, the site's own name is ignored ("CCRF Commons ..." on ccrf.uchicago.edu). A title of
    at least four significant words is specific enough to match on any site."""
    if item.type in (OppType.LAB, OppType.EVENT):
        return set()
    words = title_words(item.title)
    keys: set[str] = set()
    if len(set(words)) >= _GLOBAL_TITLE_WORDS:
        keys.add("title:" + " ".join(sorted(set(words))))
    for url in item.source_urls:
        host = (urlsplit(url).hostname or "").lower()
        local = set(words) - {host.split(".")[0]}
        if host and len(local) >= 2:
            keys.add(f"title:{' '.join(sorted(local))}@{host}")
    return keys


def _listing_keys(items: list[Opportunity], *, loose: bool = False) -> set[str]:
    """URL keys that one source attaches to two or more distinct items: a listing page."""
    seen: dict[tuple[str, str], str] = {}
    shared: set[str] = set()
    for item in items:
        for source in item.sources:
            for key in _url_keys(item, loose=loose):
                first = seen.setdefault((source, key), item.id)
                if first != item.id:
                    shared.add(key)
    return shared


def merge_duplicates(
    items: list[Opportunity], *, listing_urls: Iterable[str] = (), today: date | None = None
) -> list[Opportunity]:
    """Merge items sharing an id, then items sharing a canonical item-level URL, then items
    sharing a ``match_url`` (the same page with or without "www.", a trailing slash or tracking
    parameters; only when the organisations are compatible or the titles share a word), then
    programs with the same significant title words on the same site (``_title_keys``).

    Listing-page URLs never merge anything: those in ``listing_urls`` (e.g. the registry's
    page URLs) and any URL one source attaches to several distinct items. Order follows each
    group's first occurrence; the first copy is the merge base for the other single values,
    but the id, type and title come from the preferred copy (``_with_identity``), whatever
    the input order. ``today`` lets a disagreement between sources prefer an upcoming date
    over a passed one (``_resolve``).
    """
    by_id: dict[str, Opportunity] = {}
    copies: dict[str, list[Opportunity]] = {}
    for item in items:
        existing = by_id.get(item.id)
        by_id[item.id] = item if existing is None else _merge_pair(existing, item, today)
        copies.setdefault(item.id, []).append(item)
    merged = list(by_id.values())
    members = [copies[m.id] for m in merged]

    listing = tuple(listing_urls)
    excluded = {
        f"{space}:{key(u)}"
        for u in listing
        for space in ("lab", "item")
        for key in (canonical_url, match_url)
    }
    excluded |= _listing_keys(merged) | _listing_keys(merged, loose=True)
    parent = list(range(len(merged)))
    # Per union-find root: the dates of the group's EVENT members. Occurrences of a recurring
    # event share a page but not a date, so two groups whose event-date sets are both non-empty
    # and differ never unite. Checked against whole groups, so the result does not depend on
    # input order. Non-event deadlines (e.g. an extended one) never block a merge, and an event
    # and a non-event item on the same own page merge (same page, probably mistyped).
    dates = [
        {item.deadline} if item.type is OppType.EVENT and item.deadline is not None else set()
        for item in merged
    ]

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # Per root: the program deadlines of the group (title-only matches check them).
    deadlines = [{c.deadline for c in claims_of(item)} for item in merged]

    def far_apart(a: set[date], b: set[date]) -> bool:
        return bool(a and b) and min(abs((x - y).days) for x in a for y in b) > (
            TITLE_DEADLINE_DAYS
        )

    # Per root: the institutions and NSF award ids of the group. Two programs with one title
    # (every NSF REU site is "REU Site: ...") are one only if they may be at one institution
    # and under one award; a shared URL is still proof enough.
    orgs = [{o} if (o := _institution(item)) else set() for item in merged]
    awards = [set(_award_ids(item)) for item in merged]
    # Per root: the significant title words of the group (a URL variant checks them).
    names = [set(title_words(item.title)) for item in merged]

    def unite(i: int, j: int, *, by_title: bool = False, variant: bool = False) -> None:
        ri, rj = find(i), find(j)  # equal roots fall through harmlessly
        if dates[ri] and dates[rj] and dates[ri] != dates[rj]:
            return
        # a URL variant (www, tracking) is one page only for a compatible organisation or name
        if (
            variant
            and ri != rj
            and _different_institutions(orgs[ri], orgs[rj])
            and not names[ri] & names[rj]
        ):
            return
        if by_title and ri != rj:
            if _different_institutions(orgs[ri], orgs[rj]):
                return
            renewal = bool(orgs[ri] & orgs[rj])  # same institution, new award number
            if awards[ri] and awards[rj] and not awards[ri] & awards[rj] and not renewal:
                return
        if by_title and ri != rj and far_apart(deadlines[ri], deadlines[rj]):
            return
        root, child = min(ri, rj), max(ri, rj)
        parent[child] = root
        deadlines[root] |= deadlines[child]
        orgs[root] |= orgs[child]
        awards[root] |= awards[child]
        dates[root] |= dates[child]
        names[root] |= names[child]

    owners: dict[str, list[int]] = {}
    for i, item in enumerate(merged):  # pages first, so title checks see whole URL groups
        for key in sorted(_url_keys(item) - excluded):
            for j in owners.setdefault(key, []):
                unite(j, i)
            owners[key].append(i)
    for i, item in enumerate(merged):  # then the same pages written differently
        for key in sorted(_url_keys(item, loose=True) - excluded):
            for j in owners.setdefault(f"~{key}", []):
                unite(j, i, variant=True)
            owners[f"~{key}"].append(i)
    for i, item in enumerate(merged):
        for key in sorted(_title_keys(item)):
            for j in owners.setdefault(key, []):
                unite(j, i, by_title=True)
            owners[key].append(i)

    groups: dict[int, Opportunity] = {}
    group_copies: dict[int, list[Opportunity]] = {}
    for i, item in enumerate(merged):
        root = find(i)
        groups[root] = item if root not in groups else _merge_pair(groups[root], item, today)
        group_copies.setdefault(root, []).extend(members[i])
    return [_with_identity(g, group_copies[root]) for root, g in groups.items()]


# Catalogue programs closed for this cycle (the next-year watchlist): never "due in 14 days".
WATCH_STATUSES = frozenset({"next_year", "closed"})


def apply_placeholders(items: list[Opportunity], today: date) -> list[Opportunity]:
    """Drop every placeholder date: an item with no real or unconfirmed date is undated
    (``DeadlineKind.NONE``, no ``deadline``), never given a made-up one such as today + 14
    days (which showed as "due Jan 2", sorted among real dates and counted as closing soon).
    A placeholder written by an earlier run is cleared too. ``today`` is kept for the step
    signature."""
    del today
    return [
        replace(item, deadline=None, deadline_kind=DeadlineKind.NONE)
        if item.deadline_kind == DeadlineKind.PLACEHOLDER
        else item
        for item in items
    ]


# Explicit wording that a program's applications are closed ("Autumn 2027 applications closed
# 19 Oct 2026", "no longer accepting applications", "closed on 1 December"); "close on <date>"
# (a deadline) and "closed on Fridays"-style office hours are not it.
_CLOSED = re.compile(
    r"\b(?:applications?|registrations?|submissions?|nominations?|window)\s+"
    r"(?:(?:is|are|has|have)\s+(?:now\s+)?(?:been\s+)?)?closed\b"
    r"|\bno\s+longer\s+accepting\b",
    re.IGNORECASE,
)
# A next opening named alongside ("the next opens June 30", "cycle opens Mar 9", "interest
# form for future sessions", "will reopen", "the next round"): a watchlist item, never past.
_REOPENS = re.compile(
    r"\b(?:re-?)?opens\b|\bwill\s+(?:re-?)?open\b|\breopen"
    r"|\b(?:next|future|upcoming)\s+(?:[\w-]+\s+){0,2}"
    r"(?:cycles?|rounds?|sessions?|cohorts?|calls?|years?|deadlines?|windows?)\b",
    re.IGNORECASE,
)
_MONTH_NUMBERS = {
    m: n
    for n, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
    )
}
# The date right after the closed wording, in its clause: "24 Nov 2026", "in November 2026",
# "on December 4th, 2026", "1 December" (no year: this year).
_CLOSED_ON = re.compile(
    r"\A[\s,:]*(?:on\s+|in\s+)?(?:(?P<d1>\d{1,2})\s+)?"
    r"(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
    r"(?:\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?)?,?(?:\s+(?P<year>(?:19|20)\d\d))?",
    re.IGNORECASE,
)


def _closed_on(rest: str, today: date) -> date | None:
    """The date ``rest`` opens with (``_CLOSED_ON``), or None."""
    m = _CLOSED_ON.match(rest)
    if m is None:
        return None
    day = int(m["d1"] or m["d2"] or 1)
    year = int(m["year"]) if m["year"] else today.year
    try:
        return date(year, _MONTH_NUMBERS[m["month"][:3].lower()], day)
    except ValueError:
        return None


def is_closed(item: Opportunity, today: date) -> bool:
    """Whether the item's description or evidence says in so many words that applications
    are closed (``_CLOSED``) and nothing says they will open again: never a catalogue entry
    (its curated ``open_status`` rules), an item with a deadline claim or a stated (confirmed or
    not, never a placeholder) date on or after ``today`` (an event has no claims: a full one
    still happens), a text naming a next opening (``_REOPENS``), or a closing date stated
    right after the wording that is still ahead."""
    if CATALOGUE_SOURCE in item.sources:
        return False
    if any(c.deadline >= today for c in claims_of(item)):
        return False
    if (
        item.deadline_kind in (DeadlineKind.REAL, DeadlineKind.UNCONFIRMED)
        and item.deadline
        and item.deadline >= today
    ):
        return False
    for text in (item.description, item.evidence_quote):
        if not text or _REOPENS.search(text):
            continue
        for m in _CLOSED.finditer(text):
            when = _closed_on(text[m.end() :], today)
            if when is None or when < today:
                return True
    return False


def next_round(item: Opportunity, today: date) -> Opportunity:
    """``item`` with the date of its next open round, when the one it shows is over. A date that is
    none of its rounds (a page read later, another source) stands."""
    if item.deadline not in {r.day for r in item.rounds}:
        return item
    shown = round_to_show(item.rounds, today)
    if shown.day <= item.deadline:
        return item
    return replace(item, deadline=shown.day, evidence_quote=None, deadline_claims=())


def _over(item: Opportunity, today: date) -> bool:
    """Whether the deadline of ``item`` has passed on ``today``."""
    if item.deadline is None:
        return False
    days = [r.last_day() for r in item.rounds if r.day == item.deadline]
    return max(days, default=item.deadline) < today


def _status_for(item: Opportunity, today: date) -> Status:
    if item.status == Status.DISMISSED:
        return Status.DISMISSED
    if item.type is not OppType.LAB and is_closed(item, today):
        return Status.PAST  # stated closed, and nothing says it opens again
    if item.deadline_kind == DeadlineKind.PLACEHOLDER:
        return Status.ACTIVE
    return Status.PAST if _over(item, today) else Status.ACTIVE


def apply_status(items: list[Opportunity], today: date) -> list[Opportunity]:
    """Recompute status: past for dated, non-placeholder, elapsed items, and for items stated
    stated closed (``is_closed``). A program with several rounds shows the next (``next_round``)."""
    shown = [next_round(item, today) for item in items]
    return [replace(item, status=_status_for(item, today)) for item in shown]
