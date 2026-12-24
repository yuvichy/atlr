"""People as the directory finds them, and the records that are no people (ledger D001, D043).

A few saved "people" are labs a model read off a listing page ("Lantern Lab", "Ada Quill lab (Tide
Physics)"). ``settle`` takes them out of the list of people:

* the person who leads it is in the list: the record folds into them, so its star, note, status and
  old ids follow (``Opportunity.merged_ids``), and the better-evidenced rating stays;
* its leader is known by name only: the record becomes that person, under its own id, so nothing
  saved on it moves;
* nobody is known: it is a lab without a leader, and the lab keeps its id in ``former_ids``.

It also folds the rows the directory knows as one person: one entry whose units or pages are theirs,
or the only entry of their name. Different emails still keep them apart.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace

from atelier.directory_import import Row, name_words, page_key
from atelier.models import Contacts, Opportunity, OppType, from_mail
from atelier.people_dedupe import fold_known
from atelier.person_names import (
    PersonName,
    looks_like_name,
    names_agree,
    parse_lab,
    parse_name,
    strip_credentials,
)
from atelier.research_contract import TYPE_WORDS

_TYPE_END = re.compile(
    rf"\b(?:{'|'.join(TYPE_WORDS)}|Laboratory|research program)\b", re.IGNORECASE
)
_SCHOOL = re.compile(r"\b(?:University|College|Hospital|School)\b", re.IGNORECASE)
_DEPARTMENT_OF = re.compile(r"^(?:[\w.' ]+ )?Department of (?:the )?|^Medicine dept: ")


def is_lab_record(item: Opportunity) -> bool:
    """A record a model read off a page that names a lab or a topic, not a person."""
    if item.type is not OppType.LAB or item.contact_name is not None:
        return False
    if item.origin not in ("ai", "parser"):
        return False
    return bool(_TYPE_END.search(item.title)) or not looks_like_name(item.title)


def named_in(title: str) -> tuple[PersonName, bool] | None:
    """``(name, sure)``: the person a lab record's title names in full ("Ada Quill lab", "Ada Quill, Tide
    Physics", "Quill Lab (Ada Quill, PhD)"). Not ``sure``: the words before "Lab" only look like a name,
    as in "Lantern Language Lab"; somebody else must know that person."""
    lab = parse_lab(title)
    if lab is not None and lab.pi is not None:
        before = parse_name(_TYPE_END.split(title)[0])
        if before.key != lab.pi.key:  # in brackets, or behind a dash
            return None if _SCHOOL.search(lab.pi.display) else (lab.pi, True)
        # "Quill Theory Group - Ada Quill": the words before "Group" only begin like a name
        others = [parse_name(h) for h in lab.hints if looks_like_name(h)]
        first = parse_name(title.split()[0]).surname
        same = next((n for n in others if first in (n.surname, n.given)), None)
        return (same, True) if same else (lab.pi, bool(re.search(r"\blab\b", title)))
    first_part = re.split(r"\s+[\u2013\u2014-]\s+|,|\s+research program", title)[0]
    found = looks_like_name(strip_credentials(first_part)) and first_part != title
    return (parse_name(first_part), True) if found else None


def _unit(name: str) -> str:
    return _DEPARTMENT_OF.sub("", name).casefold()


def _pages(item: Opportunity) -> set[str]:
    found = item.contacts
    urls = [item.contact_url, *item.source_urls]
    if found is not None:
        urls += [found.page_url, found.lab_url]
    return {k for u in urls if (k := page_key(u))}


@dataclass
class _One:
    item: Opportunity
    name: PersonName
    pages: set[str]
    units: set[str]


@dataclass
class People:
    """The people of a list, found again by the name, pages and units another source gives.
    A page several of them have identifies nobody. ``once``: the names (``PersonName.key``) that the
    directory, which lists the whole university, has exactly one person of."""

    items: Sequence[Opportunity]
    once: Collection[str] = ()
    by_surname: dict[str, list[_One]] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)  # every id somebody ever had -> now

    def __post_init__(self) -> None:
        held: dict[str, set[str]] = {}
        for item in self.items:
            if item.type is not OppType.LAB or is_lab_record(item):
                continue
            name = parse_name(item.contact_name or item.title)
            units = {_unit(u) for u in (*item.departments, *item.sources)}
            one = _One(item, name, _pages(item), units)
            for page in one.pages:
                held.setdefault(page, set()).add(name.key)
            self.by_surname.setdefault(name.surname, []).append(one)
            for old in (*item.former_ids, *item.merged_ids):
                self.ids.setdefault(old, item.id)
        for ones in self.by_surname.values():
            for one in ones:
                self.ids[one.item.id] = one.item.id
                one.pages = {p for p in one.pages if len(held[p]) == 1}

    def find(
        self,
        name: PersonName,
        *,
        pages: Iterable[str] = (),
        units: Iterable[str] = (),
        ids: Iterable[str] = (),
        aka: Iterable[str] = (),
    ) -> list[str]:
        """The ids that may be this person, only the best supported ones: a shared page, an id the
        other source gave, a shared unit. An uncommon name written alike needs none of them. ``aka``:
        names the other source knows them by too."""
        names = [name, *map(parse_name, aka)]
        theirs, told = {_unit(u) for u in units}, {self.ids.get(i) for i in ids}
        own = set(pages)
        found: list[tuple[int, str]] = []
        for one in self._called(names):
            agree = _agree(names, one.name)
            known = one.item.id in told
            if agree is None and not known:
                continue
            page, unit = bool(own & one.pages), bool(theirs & one.units)
            common = name.common or one.name.common
            plain = agree == "same" and (not common or name.key in self.once)
            if page or plain or (agree != "middle" and (unit or known)):
                found.append((4 * page + 2 * known + unit, one.item.id))
        best = max((s for s, _ in found), default=0)
        return [i for s, i in found if s == best]

    def _called(self, names: Iterable[PersonName]) -> list["_One"]:
        """Everybody with the surname of one of ``names``."""
        return [
            one
            for s in dict.fromkeys(n.surname for n in names)
            for one in self.by_surname.get(s, ())
        ]

    def has(self, name: PersonName) -> bool:
        """Somebody of this name is listed, whoever they are."""
        return any(names_agree(name, one.name) for one in self.by_surname.get(name.surname, ()))

    def alike(self) -> list[tuple[str, ...]]:
        """Rows of one name that the directory has one person of. Two professors of that name would be
        two entries, for it lists every department. Of a common name only the rows read off a roster
        count: a paper or a grant may be a namesake's elsewhere."""
        out: dict[str, list[str]] = {}
        for ones in self.by_surname.values():
            for one in ones:
                if one.name.key in self.once and (one.item.in_directory or not one.name.common):
                    out.setdefault(one.name.key, []).append(one.item.id)
        return [tuple(ids) for ids in out.values() if len(ids) > 1]

    def supported(self, row: Row) -> list[str]:
        """Every id a directory entry stands for: by a page or a unit of its own, or because the
        survey found it (``ids``: by name and a page or a unit it read)."""
        units, pages = {_unit(u) for u in row["units"]}, set(row["pages"])
        name = parse_name(row["name"])
        names = [name, *map(parse_name, row.get("aka", ()))]
        told = {self.ids.get(i) for i in row["ids"]}
        return [
            one.item.id
            for one in self._called(names)
            if _agree(names, one.name) == "same"
            and (
                pages & one.pages
                or one.item.id in told
                or (units & one.units and (not name.common or name.middles == one.name.middles))
            )
        ]


def _agree(names: Iterable[PersonName], other: PersonName) -> str | None:
    """How ``other`` agrees with the one of ``names`` it agrees with best."""
    ways = [w for n in names if (w := names_agree(n, other))]
    return min(ways, key=("same", "nickname", "initial", "middle").index, default=None)


def once_named(rows: Iterable[Row]) -> frozenset[str]:
    """The names only one entry of the directory has."""
    seen = Counter(parse_name(r["name"]).key for r in rows)
    return frozenset(key for key, n in seen.items() if n == 1)


def _lab_of(record: Opportunity, labs: Sequence[Row]) -> Row | None:
    """The directory's lab a record stands for, found by its site or its name."""
    pages = _pages(record)
    words = name_words(record.title)
    hits = [lab for lab in labs if page_key(lab["url"]) in pages]
    if len(hits) != 1:
        hits = [
            r for r in labs if words and words in {name_words(n) for n in (r["name"], *r["aka"])}
        ]
    return hits[0] if len(hits) == 1 else None


def _holder(record: Opportunity, people: Iterable[Opportunity]) -> list[str]:
    """The people whose own lab link is the record's."""
    link = page_key(record.contacts.lab_url) if record.contacts else None
    profile = page_key(record.profile.lab_url) if record.profile else None
    keys = {k for k in (link, profile) if k}
    return [
        p.id
        for p in people
        if p.type is OppType.LAB
        and not is_lab_record(p)
        and p.contacts is not None
        and page_key(p.contacts.lab_url) in keys
        and p.faculty_status != "trainee"
    ]


def _as_person(record: Opportunity, name: PersonName) -> Opportunity:
    """A lab record as the person who leads it: the same id, with the lab's name on their contacts."""
    contacts = record.contacts or Contacts()
    if contacts.lab_name is None and contacts.lab_url is not None:
        contacts = replace(contacts, lab_name=record.title)
    # a name read off the title of a mail's lab is the mail's word: no source of people gave it
    known = None if from_mail(record) else name.display
    return replace(record, title=name.display, contact_name=known, contacts=contacts)


def settle(
    items: Sequence[Opportunity],
    labs: Sequence[Row],
    people: Sequence[Row],
    together: Iterable[tuple[str, ...]] = (),
) -> tuple[list[Opportunity], list[Opportunity]]:
    """``(items, records)``: the list without the records that are labs (see the module docstring), and
    the ones nobody is known to lead. ``labs`` and ``people`` are the directory's rows; ``together`` are
    more groups of ids that are one person."""
    now = People(items, once_named(people))
    into: dict[str, list[str]] = {}  # survivor -> what folds into it
    left: list[Opportunity] = []
    renamed: dict[str, Opportunity] = {}
    for record in items:
        if not is_lab_record(record):
            continue
        lab = _lab_of(record, labs)
        led = [p["name"] for p in lab["leaders"] if p["role"] == "leader"] if lab else []
        who, sure = named_in(record.title) or (None, False)
        if who is not None and not sure and not now.has(who) and who.key not in now.once:
            who = None
        if who is None and len(led) == 1:
            who = parse_name(led[0])
        pages = (
            {*_pages(record), *(k for k in [page_key(lab["url"])] if lab and k)}
            if lab
            else _pages(record)
        )
        units = (*record.sources, *record.departments, *(lab["units"] if lab else ()))
        found = (
            now.find(who, pages=pages, units=units)
            if who
            else []
            if led
            else _holder(record, items)
        )
        if len(found) == 1:
            into.setdefault(found[0], []).append(record.id)
        elif who is not None and not now.has(who):
            renamed[record.id] = _as_person(record, who)
        else:
            left.append(record)
    gone = {r.id for r in left}
    kept = [renamed.get(i.id, i) for i in items if i.id not in gone]
    # two records of one leader who had none: one person
    twice: dict[str, list[str]] = {}
    for item in renamed.values():
        twice.setdefault(parse_name(item.title).key, []).append(item.id)
    groups = [[to, *these] for to, these in into.items()]
    groups += [ids for ids in twice.values() if len(ids) > 1]
    kept = fold_known(kept, groups, always=True)
    again = People(kept, once_named(people))
    pairs = {tuple(ids) for row in people if len(ids := again.supported(row)) > 1}
    kept = fold_known(kept, sorted({*pairs, *together}))
    said = [[again.ids.get(i, i) for i in row["same"]] for row in people if row.get("same")]
    kept = fold_known(kept, said, sure=True)
    return fold_known(kept, People(kept, once_named(people)).alike()), left
