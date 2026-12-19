"""One row per real person: cross-listed faculty records are folded into one.

The directory sweep joins a person listed on several directories only when their profile
links share a host or their directories' fields overlap, so a professor cross-listed in two
departments (different hosts, different field words), plus the same person's OpenAlex or
roster record, still shows up as several rows. ``dedupe_people`` runs over the finished people
list and folds records of one person together.

Matching (never on a name alone):

* the *key* is ``person_key``: ``normalized_name`` (accents, titles, degrees, parentheses and
  middle initials ignored) with a leading initial dropped when a full given name follows
  ("A. Name Redacted (Quarry)" -> "Name Redacted"). Only records with the same non-empty key are
  compared; "J. Smith" never matches "John Smith".
* two same-key records are the same person only with *corroboration*: the same email (or the
  same local part on two uchicago.edu addresses, as departments alias one address), the same
  canonical profile, lab or contact page, a shared source URL (an OpenAlex author URL), a shared
  work title, or at least ``MIN_SHARED_FIELDS`` shared topics that are not broad ("machine
  learning", "statistics", ...).
* a *conflict* vetoes the merge: emails that do not match, or one directory listing the name
  with two different links (two people). A group whose members would be joined through a third
  record but conflict with each other is not merged at all.

Pairs with the same key that are not merged are returned as ``ambiguous`` in the report
(``data/people_ambiguous.json``) so they can be checked by hand.

The merged record is the *survivor*: the record whose id was in the previous run (so the person
never re-keys), else a directory record, else the first. Departments, topics, works, source
URLs and sources are unioned; blanks (email, contact page, contacts, faculty status, research
signal, enrichment) are filled from the others; the others' ids, former ids and merged ids
become the survivor's ``merged_ids``, so stars, notes and statuses saved under them follow
(a not-for-me on a merged id never hides the person: see ``Opportunity.merged_ids``).
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from atelier.collectors.faculty import normalized_name
from atelier.models import Contacts, Opportunity, OppType, canonical_url
from atelier.normalize import RECENT_WORKS_CAP
from atelier.state import atomic_write_json

MIN_SHARED_FIELDS = 2
# Topics too broad to show two records are one person.
GENERIC_FIELDS = frozenset(
    {
        "machine learning",
        "statistics",
        "physics",
        "mathematics",
        "computer science",
        "data science",
        "artificial intelligence",
        "biology",
        "chemistry",
        "science",
        "engineering",
        "quantum",
    }
)
_UCHICAGO = "uchicago.edu"


@dataclass(frozen=True)
class Merge:
    """People folded into one: their names and ids (input order) and the surviving id."""

    names: tuple[str, ...]
    ids: tuple[str, ...]
    survivor: str
    departments: tuple[str, ...]


@dataclass(frozen=True)
class Ambiguous:
    """Two records with one name key that were not merged, and why."""

    names: tuple[str, str]
    ids: tuple[str, str]
    reason: str


@dataclass(frozen=True)
class PeopleReport:
    merges: tuple[Merge, ...]
    ambiguous: tuple[Ambiguous, ...]

    @property
    def removed(self) -> int:
        """Rows removed from the list by the merges."""
        return sum(len(m.ids) - 1 for m in self.merges)


def person_key(name: str) -> str:
    """The matching key for a person's name (see the module docstring)."""
    tokens = normalized_name(name).split()
    if len(tokens) >= 3 and len(tokens[0]) == 1 and len(tokens[1]) > 1:
        tokens = tokens[1:]
    return " ".join(tokens)


def _union(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _emails(item: Opportunity) -> set[str]:
    found = {item.contact_email, item.contacts.email if item.contacts else None}
    return {e.strip().casefold() for e in found if e and "@" in e}


def _same_email(a: str, b: str) -> bool:
    if a == b:
        return True
    (la, _, da), (lb, _, db) = a.partition("@"), b.partition("@")
    return la == lb and all(d == _UCHICAGO or d.endswith("." + _UCHICAGO) for d in (da, db))


def _pages(item: Opportunity) -> set[str]:
    urls = {item.contact_url, *item.source_urls}
    if item.contacts:
        urls |= {item.contacts.lab_url, item.contacts.page_url}
    return {canonical_url(u) for u in urls if u}


def _titles(item: Opportunity) -> set[str]:
    return {" ".join(w.casefold().split()) for w in item.recent_works}


def _topics(item: Opportunity) -> set[str]:
    return {f.casefold().strip() for f in item.fields} - GENERIC_FIELDS


def _evidence(a: Opportunity, b: Opportunity) -> str | None:
    if any(_same_email(x, y) for x in _emails(a) for y in _emails(b)):
        return "email"
    if _pages(a) & _pages(b):
        return "page"
    if _titles(a) & _titles(b):
        return "work"
    if len(_topics(a) & _topics(b)) >= MIN_SHARED_FIELDS:
        return "topics"
    return None


def _conflict(a: Opportunity, b: Opportunity) -> str | None:
    ea, eb = _emails(a), _emails(b)
    if ea and eb and not any(_same_email(x, y) for x in ea for y in eb):
        return "different emails"
    if (
        set(a.sources) & set(b.sources)
        and a.contact_url
        and b.contact_url
        and canonical_url(a.contact_url) != canonical_url(b.contact_url)
    ):
        return "one directory lists the name with two different links"
    return None


def _survivor(group: list[tuple[int, Opportunity]], previous: Collection[str]) -> int:
    return min(
        range(len(group)),
        key=lambda n: (group[n][1].id not in previous, not group[n][1].in_directory, n),
    )


def _first[T](values: Iterable[T | None]) -> T | None:
    return next((v for v in values if v is not None), None)


def _contacts(head: Opportunity, rest: list[Opportunity]) -> Contacts | None:
    pool = [c for c in (head.contacts, *(o.contacts for o in rest)) if c is not None]
    if not pool:
        return None
    out = pool[0]
    for other in pool[1:]:
        if not out.email and other.email:
            out = replace(out, email=other.email, email_url=other.email_url)
        if not out.lab_url and other.lab_url:
            out = replace(out, lab_url=other.lab_url, lab_status=other.lab_status)
        if not out.page_url and other.page_url:
            out = replace(
                out,
                page_url=other.page_url,
                page_read=other.page_read,
                title=out.title or other.title,
                research_text=out.research_text or other.research_text,
                checked=out.checked or other.checked,
            )
    return out


def _status(head: Opportunity, rest: list[Opportunity]) -> tuple[str | None, str | None]:
    """The faculty status and its note: the head's, unless it has none or is "unverified" and
    another record knows better (then that record's note goes with it)."""
    donors = [head, *rest]
    best = next((o for o in donors if o.faculty_status not in (None, "unverified")), None)
    if best is None:
        best = head
    note = best.faculty_note or _first(o.faculty_note for o in donors)
    return best.faculty_status, note


def _fold(group: list[Opportunity], survivor: int) -> Opportunity:
    head = group[survivor]
    rest = [o for n, o in enumerate(group) if n != survivor]
    everyone = [head, *rest]
    status, note = _status(head, rest)
    active = [o.research_active for o in everyone if o.research_active is not None]
    directory = _first(o for o in everyone if o.in_directory)
    ids = _union(i for o in rest for i in (o.id, *o.former_ids, *o.merged_ids))
    return replace(
        head,
        fields=_union(f for o in everyone for f in o.fields),
        departments=_union(d for o in everyone for d in o.departments),
        source_urls=_union(u for o in everyone for u in o.source_urls),
        sources=_union(s for o in everyone for s in o.sources),
        recent_works=_union(w for o in everyone for w in o.recent_works)[:RECENT_WORKS_CAP],
        merged_ids=_union(i for i in (*head.merged_ids, *ids) if i != head.id),
        contact_url=head.contact_url or _first(o.contact_url for o in rest),
        contact_email=head.contact_email or _first(o.contact_email for o in rest),
        contacts=_contacts(head, rest),
        faculty_status=status,
        faculty_note=note,
        faculty_check=head.faculty_check or _first(o.faculty_check for o in rest),
        research_active=(True if True in active else (active[0] if active else None)),
        research_evidence=_union(e for o in everyone for e in o.research_evidence),
        extras=head.extras or _first(o.extras for o in rest),
        profile=head.profile or _first(o.profile for o in rest),
        why_match=head.why_match or _first(o.why_match for o in rest) or "",
        first_seen=min(o.first_seen for o in everyone),
        in_directory=directory is not None,
        origin=head.origin if head.in_directory or directory is None else directory.origin,
    )


def _components(
    bucket: list[tuple[int, Opportunity]],
) -> tuple[list[list[int]], list[Ambiguous]]:
    """Groups of positions in ``bucket`` that are one person, and the unmerged pairs."""
    parent = list(range(len(bucket)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    reasons: dict[tuple[int, int], str] = {}
    for i, (_, a) in enumerate(bucket):
        for j in range(i + 1, len(bucket)):
            b = bucket[j][1]
            veto = _conflict(a, b)
            proof = None if veto else _evidence(a, b)
            if proof:
                parent[max(find(i), find(j))] = min(find(i), find(j))
            else:
                reasons[(i, j)] = veto or "same name, no corroboration"
    groups: dict[int, list[int]] = {}
    for i in range(len(bucket)):
        groups.setdefault(find(i), []).append(i)
    merged: list[list[int]] = []
    split: set[int] = set()
    for members in groups.values():
        clash = {
            (i, j): v
            for i in members
            for j in members
            if i < j and (v := _conflict(bucket[i][1], bucket[j][1]))
        }
        if clash:
            split |= set(members)
            for pair, v in clash.items():
                reasons[pair] = f"{v} (joined through a third record)"
        elif len(members) > 1:
            merged.append(members)
    singles = [m for ms in groups.values() for m in ms if m in split or len(ms) == 1]
    unmerged = [
        Ambiguous(
            (bucket[i][1].title, bucket[j][1].title),
            (bucket[i][1].id, bucket[j][1].id),
            reasons[(i, j)],
        )
        for (i, j) in sorted(reasons)
        if i in singles and j in singles
    ]
    return merged, unmerged


def dedupe_people(
    items: list[Opportunity], *, previous_ids: Collection[str] = ()
) -> tuple[list[Opportunity], PeopleReport]:
    """Fold records of one person into one (see the module docstring). Other items and people
    with an empty name key pass through; a merged person sits where their first record was."""
    buckets: dict[str, list[tuple[int, Opportunity]]] = {}
    for n, item in enumerate(items):
        key = person_key(item.contact_name or item.title) if item.type is OppType.LAB else ""
        if key:
            buckets.setdefault(key, []).append((n, item))
    replaced: dict[int, Opportunity] = {}
    gone: set[int] = set()
    merges: list[Merge] = []
    ambiguous: list[Ambiguous] = []
    for bucket in buckets.values():
        if len(bucket) < 2:
            continue
        groups, unmerged = _components(bucket)
        ambiguous += unmerged
        for members in groups:
            group = [bucket[m] for m in members]
            pick = _survivor(group, previous_ids)
            folded = _fold([o for _, o in group], pick)
            replaced[group[0][0]] = folded
            gone |= {n for n, _ in group[1:]}
            merges.append(
                Merge(
                    tuple(o.title for _, o in group),
                    tuple(o.id for _, o in group),
                    folded.id,
                    folded.departments,
                )
            )
    out = [replaced.get(n, item) for n, item in enumerate(items) if n not in gone]
    return out, PeopleReport(tuple(merges), tuple(ambiguous))


def save_report(
    path: Path, merges: Iterable[Merge], ambiguous: Iterable[Ambiguous], today: date
) -> None:
    """Write ``data/people_dedupe.json``: who was folded together and the same-name pairs that
    were left apart for lack of proof."""
    atomic_write_json(
        path,
        {
            "version": 1,
            "date": today.isoformat(),
            "merged": [
                {
                    "names": list(m.names),
                    "ids": list(m.ids),
                    "survivor": m.survivor,
                    "departments": list(m.departments),
                }
                for m in merges
            ],
            "ambiguous": [
                {"names": list(a.names), "ids": list(a.ids), "reason": a.reason} for a in ambiguous
            ],
        },
    )
