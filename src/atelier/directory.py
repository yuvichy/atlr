"""``private-data/directory.json``: every person and lab with sources, laid over the saved people
(DESIGN 53, 54). ``atlr directory import`` writes the file (``atelier.directory_import``); this module
turns its names into the ids of today and builds the labs the page lists.

A lab comes from, in this order of trust: a verified row of ``labs.toml``, the directory, and the lab
names already read off people's own pages, so the page has every lab atlr knows also without the
file. A page that many people share (a division's home) is nobody's lab (D008).

An id is a hash of organization, name and first leader. One lab under two names is one row where its
leader and its site or name prove it (``_one_each``), and the old ids stay with it. Two labs with one id
and two sites stop the load; ``directory-fixes.toml`` says which one is right.
"""

import json
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TypedDict, cast

from atelier.directory_import import (
    BY_HAND,
    Row,
    apart,
    bare,
    lab_org,
    name_words,
    one_leaders_lab,
    page_key,
    same_person,
    site_key,
)
from atelier.directory_import import SCHEMA as FILE_SCHEMA
from atelier.enrich.labs_file import Labs
from atelier.fields import MAX_OTHERS, FieldList, place
from atelier.lab_kind import (
    LAB_WORDS,
    calls_itself_a_lab,
    is_somebodys,
    lab_kind,
    says_what_it_is,
)
from atelier.lab_records import People, once_named, settle
from atelier.labname import clean_lab_name, longer_name, name_key, other_names, short_name
from atelier.leave import Leave
from atelier.models import LAB_UNCONFIRMED, LAB_VERIFIED, Opportunity, OppType
from atelier.people_dedupe import SHARED_HOST_SURNAMES
from atelier.person_names import PersonName, fold, names_agree, parse_name
from atelier.quotes import survey_words, without_notes
from atelier.research_contract import (
    MAX_LINE,
    TYPE_WORDS,
    ArtSoftware,
    Dated,
    Lab,
    LabCoverage,
    Member,
    PersonFacts,
    PersonLab,
    Quoted,
    Role,
    Undergrads,
    lab_id,
)
from atelier.work_line import plain_line, starts_with_filler

FILE_NAME = "directory.json"
LINES_NAME = "short-lines.json"
RECENT_DAYS = 731  # "recent" is the last 24 months
MAX_RECENT = 5


class DirectoryError(ValueError):
    """The file cannot be used; the message names the record. Two labs with one id raise it:
    they are never merged by themselves."""


@dataclass(frozen=True)
class Directory:
    """``people``: the new facts by current item id. ``labs`` includes the ones ``labs.toml`` and
    collected lab names give, so the page has every lab atlr knows also without the file. ``art``:
    what an art professor makes, shows and teaches, by item id."""

    labs: tuple[Lab, ...]
    people: dict[str, PersonFacts]
    coverage: LabCoverage | None
    art: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(eq=False)
class _Draft:
    """A lab while its sources are laid over each other."""

    name: str
    org: str
    url: str | None
    checked: str
    sources: list[str]
    leaders: list[str] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)  # the names of those who had an id
    members: list[Member] = field(default_factory=list)
    former: list[str] = field(default_factory=list)
    gone: list[bool] = field(default_factory=list)  # of each leader without an id: did they leave
    urls: set[str] = field(default_factory=set)  # its sites, as ``site_key``
    by_hand: bool = False  # ``labs.toml`` names its leader
    names: set[tuple[str, ...]] = field(default_factory=set)
    called: list[str] = field(default_factory=list)  # every name a source gives it, as written
    row: Row = field(default_factory=dict)

    def role(self, person: str) -> str | None:
        if person in self.leaders:
            return "leader"
        return next((m["role"] for m in self.members if m["id"] == person), None)

    def led_by(self, names: Mapping[str, str]) -> list[PersonName]:
        """Everybody who leads it, with an id or without."""
        others = [m["name"] for m in self.members if m["role"] == "leader"]
        return [parse_name(n) for n in (*(names[p] for p in self.leaders), *others)]

    def has(self, name: PersonName) -> bool:
        """Somebody of this name is in the lab."""
        known = [*self.linked, *(m["name"] for m in self.members)]
        return any(same_person(name, parse_name(n)) or name.display == n for n in known)

    def tie(self, person: str, name: str, role: str) -> None:
        """``person`` has ``role`` here, whatever they had before; nobody stands twice, also not under
        their name alone."""
        own = parse_name(name)
        self.members = [
            m
            for m in self.members
            if m["id"] != person
            and not (m["id"] is None and same_person(own, parse_name(m["name"])))
        ]
        self.leaders = [p for p in self.leaders if p != person]
        if role == "leader":
            self.leaders.append(person)
            self.linked.append(name)
        else:
            self.members.append({"id": person, "name": name, "role": cast(Role, role)})


def _read(path: Path) -> Row:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"labs": [], "people": [], "coverage": None}
    except (OSError, ValueError) as exc:
        raise DirectoryError(f"{path.name}: cannot be read: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("schema") != FILE_SCHEMA:
        raise DirectoryError(f"{path.name}: not a directory of schema {FILE_SCHEMA}")
    if not all(isinstance(raw.get(k), list) for k in ("labs", "people")):
        raise DirectoryError(f"{path.name}: needs lists of labs and people")
    return raw


# ---- pages that are nobody's lab ----------------------------------------------------------------

_LISTING = re.compile(r"/(?:people|directory|faculty|members|team)(?:/|$)", re.IGNORECASE)


def shared_pages(items: Iterable[Opportunity]) -> frozenset[str]:
    """Lab links that are no lab (as ``page_key``): the home page of a site that people of four
    surnames or more link or have their profile page on, when none of them is known to lead it. A
    division's home stood as the lab of fifty people; a lab's own site is shared by its members too,
    but its crawl names who leads it."""
    seen: dict[str, set[str]] = {}
    links: set[str] = set()
    led: set[str] = set()
    for item in items:
        if item.type is not OppType.LAB:
            continue
        surname = parse_name(item.contact_name or item.title).surname
        found, crawl = item.contacts, item.lab_crawl
        for url in (item.contact_url, found.page_url if found else None):
            key = page_key(url)
            if key and "/" in key:
                seen.setdefault(key.split("/", 1)[0], set()).add(surname)
        own = found.lab_url if found else None
        for url in (own, item.profile.lab_url if item.profile else None):
            if key := page_key(url):
                links.add(key)
                seen.setdefault(key, set()).add(surname)
        if found is not None and found.lab_status == LAB_VERIFIED:
            led.add(page_key(own) or "")
        if crawl is not None and crawl.lab_check == "verified":
            led.add(page_key(crawl.lab_url) or "")
    return frozenset(
        k for k in links - led if "/" not in k and len(seen.get(k, ())) >= SHARED_HOST_SURNAMES
    )


def _without_shared(item: Opportunity, shared: Collection[str]) -> Opportunity:
    found, profile, crawl = item.contacts, item.profile, item.lab_crawl
    if found is not None and page_key(found.lab_url) in shared and found.lab_status != LAB_VERIFIED:
        name = found.lab_name if found.lab_name_status == LAB_VERIFIED else None
        item = replace(item, contacts=replace(found, lab_url=None, lab_status=None, lab_name=name))
    if profile is not None and page_key(profile.lab_url) in shared:
        item = replace(item, profile=replace(profile, lab_url=None))
    if crawl is not None and page_key(crawl.lab_url) in shared:
        item = replace(item, lab_crawl=None)
    return item


# ---- labs ---------------------------------------------------------------------------------------


def _from_rows(
    rows: Sequence[Row], people: People, names: Mapping[str, str], warnings: list[str]
) -> list[_Draft]:
    out = []
    for row in rows:
        try:
            draft = _Draft(
                row["name"], row["org"], row["url"], row["checked"], list(row["sources"])
            )
            draft.names = {name_words(n) for n in (row["name"], *row["aka"])}
            draft.called = [n for n in row["aka"] if n != row.get("was")]
            staff = [p for p in row["leaders"] if p["role"] != "leader"]
            for one in (
                *[p for p in row["leaders"] if p["role"] == "leader"],
                *staff,
                *row["members"],
            ):
                name = parse_name(one["name"])
                found = people.find(
                    name,
                    pages=one.get("pages", ()),
                    units=(*row["units"], *one.get("units", ())),
                    ids=one.get("ids", ()),
                    aka=one.get("aka", ()),
                )
                if len(found) == 1:
                    if draft.role(found[0]) is None:
                        draft.tie(found[0], names[found[0]], one["role"])
                elif not draft.has(name):
                    draft.members.append({"id": None, "name": one["name"], "role": one["role"]})
                    if one["role"] == "leader":
                        draft.gone.append(one.get("status") == "left")
            draft.row = row
            draft.urls = {k for k in [site_key(row["url"])] if k}
            if not draft.sources:
                raise ValueError("no source")
            out.append(draft)
        except (KeyError, TypeError, ValueError) as exc:
            named = row.get("name") if isinstance(row, dict) else row
            warnings.append(f"{FILE_NAME}: lab {named!r} left out: {type(exc).__name__}: {exc}")
    return out


class _Labs:
    """The drafts, found by site or by name. ``out``: what the survey left out, and why."""

    def __init__(self, drafts: list[_Draft], out: Sequence[Row] = ()) -> None:
        self.all = drafts
        self.out = out

    def left_out(self, name: str, url: str | None, *, verified: bool = False) -> bool:
        """Somebody looked at this one and it is no lab of ours: a name atlr read off a page does not
        bring it back. A row of ``labs.toml`` (``verified``) gives way only to a hand and to a lab that
        says it is another university's."""
        reasons = {BY_HAND, "at another university"} if verified else None
        words, site = name_words(name), site_key(url)
        return any(
            (reasons is None or o["why"] in reasons)
            and (
                (site is not None and site in {site_key(o.get("url")), site_key(o.get("site"))})
                # "Lee Group" there says nothing about the Lee Group here
                or (len(words) > 1 and name_words(o.get("name", "")) == words)
                and not apart(o.get("url"), url)
            )
            for o in self.out
        )

    def find(self, name: str | None, url: str | None, person: str) -> list[_Draft]:
        """The labs with this site, else with this name; of several, the ones ``person`` is in."""
        page, words = page_key(url), name_words(name or "")
        here = [d for d in self.all if page and page_key(d.url) == page]
        called = [d for d in self.all if words and words in d.names]
        if not any(d in called for d in here) and any(d.role(person) for d in called):
            here = []  # the site of a project of theirs; the lab of this name is the one meant
        for hits in (here, called):
            hits = [d for d in hits if d.role(person)] or hits
            hits = [d for d in hits if words in d.names] or hits
            if hits:
                return hits
        return []


_ELSEWHERE = re.compile(r"\.(?:edu|gov|ac\.[a-z]{2}|edu\.[a-z]{2})$")
_LAB_AT_END = re.compile(rf"(?:{'|'.join(TYPE_WORDS)}|Laboratory)\)?$", re.IGNORECASE)


def _own_name(name: str, fields: FieldList) -> tuple[str, str | None]:
    """``(name, place)`` of a row of ``labs.toml``, which writes the place of a lab that is not at home
    behind its name: "Lantern Lab, Argonne" is the Lantern Lab."""
    own, _, where = name.rpartition(", ")
    if own and (fields.org_of(where) or _LAB_AT_END.search(re.sub(r" \([^)]*\)$", "", own))):
        return own, where
    return name, None


def _led_together(items: Sequence[Opportunity], labs: Labs) -> list[tuple[str, ...]]:
    """Rows of one name that ``labs.toml`` says lead one lab: one person."""
    names = {i.id: parse_name(i.contact_name or i.title) for i in items if i.type is OppType.LAB}
    led: dict[str, list[str]] = {}
    for person, rows in labs.items():
        for row in rows:
            if row.role == "leader" and person in names:
                led.setdefault(row.lab_name, []).append(person)
    return [
        (a, b)
        for ids in led.values()
        for n, a in enumerate(ids)
        for b in ids[n + 1 :]
        if names_agree(names[a], names[b]) not in (None, "middle")
    ]


def _org(name: str, url: str | None, evidence: str | None, fields: FieldList) -> str | None:
    """Where a lab stands, from its own name and address, then the page that names it. None: at another
    university, which stays a fact about the person."""
    in_name = re.search(r"\(([^()]*(?:University|College)[^()]*)\)", name)
    if in_name is not None:
        return lab_org(in_name.group(1), None, fields)
    own = fields.org_of(name) or fields.org_of_url(url)
    if own is not None:
        return own
    host = re.sub(r"^\w+://(?:sites\.google\.com/)?(?:a/)?([^/:]+).*$", r"\1", url or "")
    return None if _ELSEWHERE.search(host) else fields.org_of_url(evidence) or fields.home


def _verified(
    drafts: _Labs,
    labs: Labs,
    people: People,
    names: Mapping[str, str],
    facts: Mapping[str, PersonFacts],
    fields: FieldList,
) -> None:
    """The rows of ``labs.toml`` win: the person's role, and for a leader the lab's name and site."""
    for given, rows in labs.items():
        person = people.ids.get(given)
        if person is None:
            continue
        for row in rows:
            name, place_ = _own_name(row.lab_name, fields)
            page = page_key(row.lab_url)
            found = [
                d
                for d in drafts.find(name, row.lab_url, person)
                if d.role(person) or not (page and d.url and page_key(d.url) != page)
            ]
            draft = found[0] if found else None
            if draft is None or (len(found) > 1 and not draft.role(person)):
                org = (
                    fields.org_of(place_)
                    if place_
                    else _org(name, row.lab_url, row.evidence_url, fields)
                )
                if org == fields.home and not fields.org_of_url(row.lab_url) and not place_:
                    said = fields.org_of(name) or fields.org_of_url(row.evidence_url)
                    org = said or facts[person]["org"]  # a site of its own: where its leader works
                if org is None or drafts.left_out(name, row.lab_url, verified=True):
                    continue
                draft = _Draft(name, org, row.lab_url, row.checked.isoformat(), [])
                drafts.all.append(draft)
            if row.role == "leader":
                taken = any(d is not draft and page and page_key(d.url) == page for d in drafts.all)
                draft.called.append(draft.name)
                draft.name, draft.by_hand = name, True
                draft.url = draft.url if taken and draft.url else row.lab_url or draft.url
            draft.names.add(name_words(name))
            draft.called.append(name)
            if draft.role(person) != row.role:
                draft.tie(person, names[person], row.role)
            draft.sources = list(dict.fromkeys((*draft.sources, row.evidence_url)))
            draft.checked = max(draft.checked, row.checked.isoformat())


_LAB_WORD = re.compile(
    r"\b(?:lab|labs|laboratory|group|center|centre|institute|studio)\b|lab$", re.IGNORECASE
)
_NO_NAME = re.compile(
    r"recruiting|skip to|welcome|home\s*page|\bis\b|\bdepartment\b", re.IGNORECASE
)


def _collected(item: Opportunity) -> tuple[str | None, str | None, str]:
    """``(name, site, role)`` of the lab atlr already read for ``item``: a name verified by hand or read
    from the site the page links; ("", None: nothing certain)."""
    found, crawl = item.contacts, item.lab_crawl
    if found is not None and found.lab_name_status == LAB_VERIFIED:
        return found.lab_name, found.lab_url, "leader"
    link = found.lab_url if found is not None and found.lab_status not in LAB_UNCONFIRMED else None
    name = clean_lab_name(found.lab_name) if found is not None and link else None
    role = "leader"
    if crawl is not None:
        checked = crawl.lab_check
        if checked in ("mismatch", "dead"):
            return None, None, "member"
        link = link or crawl.lab_url
        name = name or clean_lab_name(crawl.lab_name)
        role = "leader" if checked == "verified" else "member"
    if item.faculty_status == "trainee":
        role = "member"
    if name is not None and (not _LAB_WORD.search(name) or _NO_NAME.search(name)):
        name = None
    return name, link, role


def _add_collected(
    drafts: _Labs, items: Iterable[Opportunity], facts: Mapping[str, PersonFacts], fields: FieldList
) -> None:
    for item in items:
        name, url, role = _collected(item)
        name, place_ = _own_name(name, fields) if name else (None, None)
        if (name is None and url is None) or (place_ and fields.org_of(place_) is None):
            continue
        hits = drafts.find(name, url, item.id)
        if len(hits) > 1:
            continue  # several labs could be meant: say none
        draft = hits[0] if hits else None
        found = item.contacts
        page = found.page_url if found is not None else None
        if draft is None and name is not None and (role == "leader" or item.lab_crawl is None):
            org = _org(name, url, None, fields)
            if org == fields.home and fields.org_of_url(url) is None:
                org = facts[item.id][
                    "org"
                ]  # a site of its own says nothing: where its leader works
            source = url or page or item.contact_url
            about_one = url is not None and _LISTING.search(url)  # a page about one member of a lab
            if org is None or source is None or about_one or item.faculty_status == "trainee":
                continue
            if drafts.left_out(name, url):
                continue
            read = item.lab_crawl.checked if item.lab_crawl else found.checked if found else None
            draft = _Draft(name, org, url, (read or item.last_checked).isoformat(), [source])
            draft.names.add(name_words(name))
            drafts.all.append(draft)
            role = "leader"
        if draft is not None and draft.role(item.id) is None:
            # a second name on a lab that has its leaders is somebody who works there
            draft.tie(item.id, item.title, role if not draft.leaders else "member")


def _records(drafts: _Labs, records: Iterable[Opportunity], fields: FieldList) -> None:
    """The saved records that are labs nobody is known to lead: their id stays with the lab."""
    for record in records:
        found = record.contacts
        url = (found.lab_url if found else None) or (
            record.profile.lab_url if record.profile else None
        )
        hits = drafts.find(record.title, url, record.id)
        draft = hits[0] if hits else None
        if draft is None:
            source = url or next(iter(record.source_urls), None)
            org = _org(record.title, url, source, fields)
            if source is None or org is None or drafts.left_out(record.title, url):
                continue
            draft = _Draft(record.title, org, url, record.last_checked.isoformat(), [source])
            draft.names.add(name_words(record.title))
            draft.row = {"units": list(record.departments)}
            drafts.all.append(draft)
        draft.former += [record.id, *record.former_ids, *record.merged_ids]


_SIGNALS = {
    "welcomes": "open",
    "has undergrads": "has",
    "past undergrads": "had",
    "not taking": "no",
}


def _quoted(said: Row | None) -> Row | None:
    """A survey's sentence, and whether it is the page's own (D030, ``quotes.survey_words``). What was
    read by hand says so itself, also that the page is silent."""
    if not said:
        return None
    if "own" in said or not said["quote"]:
        return said
    words, own = survey_words(said["quote"])
    return {**said, "quote": words, "own": own}


def _undergrads(draft: _Draft, leaders: Iterable[Opportunity]) -> Undergrads | None:
    """What the lab's own site says: the directory's quote, else the crawl's of the same site. A
    crawl that read it and found nothing is "–": read, not stated."""
    given = draft.row.get("undergrads")
    if given:
        return cast(Undergrads, _quoted(given))
    for item in leaders:
        crawl = item.lab_crawl
        if (
            crawl is None
            or crawl.lab_check != "verified"
            or page_key(crawl.lab_url) != page_key(draft.url)
        ):
            continue
        day = crawl.checked.isoformat()
        code = _SIGNALS.get(crawl.signal)
        if code and crawl.evidence:
            url = crawl.source_url or crawl.lab_url
            own = crawl.evidence_kind != "summary"  # a list of names the crawler put together
            said = {"code": code, "quote": crawl.evidence, "url": url, "checked": day, "own": own}
            return cast(Undergrads, said)
        if crawl.signal == "none found" and crawl.pages:
            return {"code": "–", "quote": None, "url": None, "checked": day}
    return None


def _placed(
    draft: _Draft, facts: Mapping[str, PersonFacts], fields: FieldList
) -> tuple[list[str], str | None]:
    """The lab's fields and where they come from: its own, its units', else its first leader's."""
    own = [f for f in draft.row.get("fields") or () if f in fields.ids]
    if own:
        return own, draft.row.get("field_source") or "directory"
    unit = fields.of_departments(draft.row.get("units") or ())
    if unit is not None:
        return [unit], "department"
    for leader in draft.leaders:
        theirs = facts[leader]
        if theirs["field_main"]:
            return [theirs["field_main"], *theirs["field_others"]], theirs["field_source"]
    return [], None


def _units(draft: _Draft, by_id: Mapping[str, Opportunity], fields: FieldList) -> list[str]:
    """The departments of the lab, written as the people's are when one of theirs is the same."""
    units = list(draft.row.get("units") or ())
    if not units:
        units = [
            d for p in draft.leaders for d in by_id[p].departments if d not in fields.guest_lists
        ]
    return list(dict.fromkeys(units))


def _absorb(draft: _Draft, twin: _Draft, names: Mapping[str, str]) -> None:
    """``twin`` is the same lab: what only it knows comes along, and its id and names stay with the lab,
    so that a star or a note saved on it is found again. A name verified by hand wins."""
    draft.former += [_id(twin), *twin.former]
    draft.called += [*twin.called, twin.name, draft.name]
    if twin.by_hand and not draft.by_hand:
        draft.name, draft.url, draft.by_hand = twin.name, twin.url or draft.url, True
    draft.url = draft.url or twin.url
    draft.names |= twin.names
    draft.urls |= twin.urls | {k for k in [site_key(twin.url)] if k}
    for person in twin.leaders:
        if draft.role(person) != "leader":
            draft.tie(person, names[person], "leader")
    for m in twin.members:
        if m["id"] is not None and draft.role(m["id"]) is None:
            draft.tie(m["id"], m["name"], m["role"])
        elif m["id"] is None and not draft.has(parse_name(m["name"])):
            draft.members.append(m)
    draft.gone += twin.gone[: sum(m["role"] == "leader" for m in draft.members) - len(draft.gone)]
    draft.sources = list(dict.fromkeys((*draft.sources, *twin.sources)))
    draft.checked = max(draft.checked, twin.checked)
    draft.row = {**twin.row, **{k: v for k, v in draft.row.items() if v}}


def _one_lab(a: _Draft, b: _Draft, names: Mapping[str, str]) -> bool:
    """Whether two drafts of one organization are one lab: the same leader leads both and
    ``one_leaders_lab`` says so, or one of them names no leader, the names are the same words, and
    nothing contradicts it."""
    if apart(a.url, b.url):
        return False
    alike = name_words(a.name) == name_words(b.name)
    one, two = a.led_by(names), b.led_by(names)
    if not one or not two:
        shared = {u.casefold() for u in a.row.get("units") or ()} & {
            u.casefold() for u in b.row.get("units") or ()
        }
        return alike and (len(name_words(a.name)) > 1 or bool(shared))
    if a.leaders and b.leaders and not set(a.leaders) & set(b.leaders):
        return False  # two people, also when they have one name
    if not any(same_person(x, y) for x in one for y in two):
        return False
    alone = len(one) == len(two) == 1
    return alike or (alone and one_leaders_lab((a.name, a.url), (b.name, b.url), one[0]))


def _one_each(drafts: list[_Draft], names: Mapping[str, str]) -> list[_Draft]:
    """Each lab once. The sources name one lab two ways ("Quill Lab" in the survey, "Quill Research
    Group" on a page atlr read). One that could be two others is neither."""

    # a name that says only whose lab it is comes after the names it could stand for
    def says_whose(d: _Draft) -> bool:
        led = d.led_by(names)
        return len(led) == 1 and bare(d.name, d.url, led[0])

    drafts = sorted(drafts, key=says_whose)
    out: list[_Draft] = []
    near: dict[tuple[str, object], list[_Draft]] = {}
    for draft in drafts:
        keys = {
            (draft.org, k)
            for k in (name_words(draft.name), *(n.surname for n in draft.led_by(names)))
        }
        close = {id(d): d for k in keys for d in near.get(k, ())}
        twins = [d for d in close.values() if _one_lab(d, draft, names)]
        if len(twins) == 1:
            _absorb(twins[0], draft, names)
            draft = twins[0]
        else:
            out.append(draft)
        for key in keys:
            if draft not in near.setdefault(key, []):
                near[key].append(draft)
    return out


def _past(draft: _Draft, by_id: Mapping[str, Opportunity]) -> str | None:
    """Why one can no longer join it, in the word its row shows: a reader saw that, or everybody who
    leads it has left."""
    if draft.row.get("status_by_hand") or draft.row.get("past"):
        return cast(str | None, draft.row.get("past"))
    left = [by_id[p].faculty_status == "moved" for p in draft.leaders] + draft.gone
    return "leader has left" if left and all(left) else None


class _What(TypedDict):
    kind: str | None
    program: bool


def _what(
    draft: _Draft, ids: list[str], fields: FieldList, past: str | None, others: Collection[str]
) -> _What:
    """What the record is, and whether it stands with the labs (``lab_kind``). Where neither a reader
    nor the name says it: a lab known from its professor's own page is one, and so is a professor's
    named work at home in a field that works in labs; all else is a program. What a reader calls a lab
    though its name has no such word is one only when somebody leads it. A lab of the ``past`` does not
    stand with the labs of today, and says why."""
    if past is not None:
        return {"kind": past, "program": True}
    if draft.name.casefold() in {o.casefold() for o in others}:
        return {"kind": None, "program": True}  # a whole laboratory, not a lab in it
    if draft.row.get("kind_by_hand"):
        said = str(draft.row["kind"])
        return {
            "kind": None if says_what_it_is(draft.name) else said,
            "program": said not in LAB_WORDS,
        }
    kind, lab = lab_kind(draft.name, draft.row.get("kind"))
    if lab and (
        not says_what_it_is(draft.name) or draft.row.get("kind") in ("project", "facility")
    ):
        led = [parse_name(n).surname for n in draft.linked]
        led += [parse_name(m["name"]).surname for m in draft.members if m["role"] == "leader"]
        plain = re.sub(r"[^a-z]", "", fold(draft.name))
        named = not is_somebodys(draft.name) or any(surname in plain for surname in led)
        lab = calls_itself_a_lab(draft.name) or (bool(led) and named)
    if lab is None:
        at_home = draft.org == fields.home and bool(draft.leaders)
        lab = not draft.row or (at_home and bool(ids) and ids[0] in fields.lab_fields)
    return {"kind": kind if lab or kind not in LAB_WORDS else None, "program": not lab}


def _id(draft: _Draft) -> str:
    return lab_id(draft.org, draft.name, draft.leaders[0] if draft.leaders else None)


def _short(draft: _Draft, others: Collection[str]) -> str:
    """The lab's name in a row, never its leader's: "Ada Quill (Tide Lab)" is the Tide Lab."""
    short = short_name(draft.name, others)
    inner = re.search(r"\(([^()]*)\)", draft.name)
    if inner and says_what_it_is(inner.group(1)) and short in draft.linked:
        return short_name(inner.group(1), others)
    return short


def _tell_apart(labs: Iterable[Lab]) -> None:
    """Two labs never go by one short name when their own names differ: then each shows more of it."""
    for longer in (longer_name, lambda name: name):
        by_short: dict[str, list[Lab]] = {}
        for lab in labs:
            by_short.setdefault(lab["short"].casefold(), []).append(lab)
        for same in by_short.values():
            if len({" ".join(name_words(lab["name"])) or lab["name"] for lab in same}) > 1 or (
                len({lab["name"].casefold() for lab in same}) == len(same) > 1
            ):
                for lab in same:
                    lab["short"] = longer(lab["name"])


def _name_others(labs: Iterable[Lab], drafts: Mapping[str, _Draft], orgs: Iterable[str]) -> None:
    """What else each lab is called, once every lab has the names its row shows."""
    labs = list(labs)
    taken = {name_key(n) for lab in labs for n in (lab["name"], lab["short"])}
    taken |= {name_key(o) for o in orgs}
    for lab in labs:
        draft = drafts[lab["id"]]
        people = [*draft.linked, *(m["name"] for m in lab["members"] if m["role"] == "leader")]
        own = (lab["name"], lab["short"])
        lab["other_names"] = other_names(draft.called, own, people=people, taken=taken)


def own_line(item: Opportunity) -> str | None:
    """The line atlr wrote and checked for somebody (``enrich.one_liner``). None: no such line, or only a
    paper's title of theirs."""
    profile = item.profile
    if profile is None or profile.stub or not profile.one_liner_key:
        return None
    return profile.one_liner or None


def _work(
    draft: _Draft, by_id: Mapping[str, Opportunity], alone: bool, program: bool
) -> str | None:
    """What a lab works on (D027, D004): its own sentence without a filler opening. When that is all the
    survey had for the one lab of its only leader, the better line atlr has on them stays."""
    said = draft.row.get("works_on")
    line, _ = plain_line(said)
    if said and starts_with_filler(said) and alone and not program:
        return own_line(by_id[draft.leaders[0]]) or line
    return line


def _art_software(row: Row) -> ArtSoftware | None:
    """How somebody joins art and software. The survey often gave the line on their work as the
    evidence, so that one loses its filler opening too (D027)."""
    said = row.get("art_software")
    if not said:
        return None
    return cast(ArtSoftware, {**said, "evidence": plain_line(said["evidence"])[0]})


def _led_alone(drafts: Iterable[_Draft]) -> set[str]:
    """The people who are the only leader of the only lab they lead."""
    led = [(d.leaders, any(m["role"] == "leader" for m in d.members)) for d in drafts if d.leaders]
    times = Counter(p for leaders, _ in led for p in leaders)
    return {ls[0] for ls, unknown in led if len(ls) == 1 and not unknown and times[ls[0]] == 1}


def _built(
    draft: _Draft,
    by_id: Mapping[str, Opportunity],
    facts: Mapping[str, PersonFacts],
    fields: FieldList,
    alone: set[str],
    others: Collection[str],
) -> Lab:
    ids, source = _placed(draft, facts, fields)
    row = draft.row
    since = (date.fromisoformat(draft.checked) - timedelta(days=RECENT_DAYS)).isoformat()
    recent = [cast(Dated, e) for e in row.get("recent") or () if e["date"] >= since][:MAX_RECENT]
    past = _past(draft, by_id)
    what = _what(draft, ids, fields, past, others)
    return {
        "id": _id(draft),
        "former_ids": list(dict.fromkeys(draft.former)),
        "name": draft.name,
        "short": _short(draft, others),
        "other_names": [],  # when every lab has its names (``_name_others``)
        **what,
        "url": draft.url,
        "org": draft.org,
        "joint": [o for o in row.get("joint") or () if o != draft.org],
        "units": _units(draft, by_id, fields),
        "field_main": ids[0] if ids else None,
        "field_others": ids[1 : 1 + MAX_OTHERS],
        "field_source": source if ids else None,
        "works_on": _work(draft, by_id, not alone.isdisjoint(draft.leaders[:1]), what["program"]),
        "line": None,  # when every lab has its id (``_short_lines``)
        "leaders": draft.leaders,
        "members": draft.members,
        "recent": recent,
        "checked_facts": {"recent": draft.checked} if recent else {},
        "undergrads": None if past else _undergrads(draft, [by_id[p] for p in draft.leaders]),
        "how_to_join": None if past else cast(Quoted | None, _quoted(row.get("how_to_join"))),
        "art_software": _art_software(row),
        "sources": draft.sources,
        "checked": draft.checked,
    }


def _strings(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _add_old_names(rows: Iterable[Row], previous: Iterable[Lab]) -> None:
    """The name a lab had in the last build still finds it: a saved record written under that name
    would otherwise stand beside the renamed lab as a second one."""
    rows = list(rows)
    known = {
        name_words(n)
        for r in rows
        if isinstance(r, dict)
        for n in _strings([r.get("name"), *_strings(r.get("aka"))])
    }
    named = {
        page_key(lab["url"]): lab["name"]
        for lab in previous
        if lab["url"]
        and name_words(lab["name"]) not in known  # the name is another's, or still its own
    }
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("aka"), list):
            old = named.get(page_key(row.get("url")))
            if old and old not in (row.get("name"), *row["aka"]):
                row["aka"].append(old)
                row["was"] = old  # atlr's name for it, not one it goes by


def _keep_ids(
    drafts: Mapping[str, _Draft],
    labs: list[Lab],
    previous: Iterable[Lab],
    ids: Mapping[str, str],
) -> None:
    """A lab that was renamed, merged, or has a new leader, keeps its old id in ``former_ids``: found
    again by any name it goes by, else by its site, when that names one lab now."""
    now = {lab["id"]: lab for lab in labs}
    old = [lab for lab in previous if lab["id"] not in now]
    for lab in previous:
        if lab["id"] in now:
            now[lab["id"]]["former_ids"] += lab["former_ids"]
    for was in old:
        leaders = {ids.get(p, p) for p in was["leaders"]}
        words = name_words(was["name"])
        site = site_key(was["url"])
        same_site = [n for n in labs if site and site in drafts[n["id"]].urls]
        same_name = [
            n for n in labs if n["org"] == was["org"] and words and words in drafts[n["id"]].names
        ]
        led = [n for n in same_name if leaders & set(n["leaders"])]
        for hits in (led, same_name, same_site):
            if len(hits) == 1:
                hits[0]["former_ids"] += [was["id"], *was["former_ids"]]
                break
    for lab in labs:
        lab["former_ids"] = [i for i in dict.fromkeys(lab["former_ids"]) if i not in now]


# ---- people -------------------------------------------------------------------------------------


def _short_lines(path: Path, labs: Iterable[Lab], warnings: list[str]) -> None:
    """What each lab works on, short enough for a list: ``{"lines": {lab id: text}}`` in a file of its
    own beside the directory, so any build shows it without a new import. A lab whose id changed is
    found by an old one. The file is optional and never stops a build: a file or a text that cannot
    be used is left out with a warning, and the list shows ``works_on``."""
    try:
        lines = json.loads(path.read_text(encoding="utf-8"))["lines"]
        texts = {i: " ".join(t.split()) for i, t in lines.items() if isinstance(t, str)}
    except FileNotFoundError:
        return
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        warnings.append(f"{path.name}: left out, cannot be read: {type(exc).__name__}: {exc}")
        return
    fit = {i: t for i, t in texts.items() if t and len(t) <= MAX_LINE}
    if bad := [i for i in lines if i not in fit]:
        warnings.append(
            f"{path.name}: {len(bad)} left out, not a text of 1 to {MAX_LINE} characters:"
            f" {', '.join(bad[:3])}{', …' if len(bad) > 3 else ''}"
        )
    for lab in labs:
        lab["line"] = next((fit[i] for i in (lab["id"], *lab["former_ids"]) if i in fit), None)


def _view(item: Opportunity, row: Row | None) -> dict[str, Any]:
    """``item`` as ``fields.place`` reads it."""
    found, profile, extras = item.contacts, item.profile, item.extras
    title = profile.title.text if profile is not None and profile.title is not None else None
    return {
        "departments": item.departments,
        "origin": item.origin,
        "in_directory": item.in_directory,
        "faculty_check": item.faculty_check,
        "contact_url": item.contact_url,
        "contact_email": item.contact_email,
        "source_urls": item.source_urls,
        "contacts": {"page_url": found.page_url, "title": found.title, "email": found.email}
        if found
        else None,
        "profile": {"title": {"text": title}, "email": profile.email} if profile else None,
        "extras": {"title": extras.title} if extras else None,
        "directory": row,
    }


def _facts(item: Opportunity, row: Row | None, fields: FieldList) -> PersonFacts:
    stands = place(_view(item, row), fields)
    row = row or {}
    return {
        "field_main": stands.field_main,
        "field_others": list(stands.field_others),
        "field_source": stands.field_source,
        "org": stands.org,
        "joint": list(stands.joint),
        "post_confirmed": stands.post_confirmed,
        "post_page": stands.post_page,
        "labs": [],
        "works_on": own_line(item) or plain_line(row.get("works_on"))[0],
        "recent": [],
        "checked_facts": {},
        "art_software": _art_software(row),
        "ai_use": None,
        "leave": cast(Leave | None, row.get("leave")),
    }


_STATUS = {
    "emeritus": ("emeritus", "emeritus: retired from active appointment"),
    "visiting": ("visiting", "visiting: temporary appointment"),
    "left": ("moved", "probably moved on: their unit says they left"),
}


def _stated(item: Opportunity, row: Row | None, facts: PersonFacts) -> Opportunity:
    """D045: nobody without a confirmed post passes for current faculty, and somebody whose title was
    read on their unit's list does. Their unit also says who retired, visits or left."""
    said = _STATUS.get(str((row or {}).get("status")))
    current = item.faculty_status in (None, "core", "partner", "unverified")
    if said is not None and current:
        return replace(item, faculty_status=said[0], faculty_note=said[1])
    if item.faculty_status == "core" and not facts["post_confirmed"]:
        note = f"unverified: no post found, only named on {facts['post_page'] or 'a listing'}"
        return replace(item, faculty_status="unverified", faculty_note=note)
    if item.faculty_status == "unverified" and row is not None and row.get("post"):
        return replace(item, faculty_status="core", faculty_note=None)
    return item


def _entries(rows: Sequence[Row], people: People) -> dict[str, Row]:
    """The directory's entry of each person: the best supported one when several fit."""
    out: dict[str, Row] = {}
    claims: dict[str, list[Row]] = {}
    for row in rows:
        name = parse_name(row["name"])
        found = people.find(
            name, pages=row["pages"], units=row["units"], ids=row["ids"], aka=row.get("aka", ())
        )
        if len(found) == 1:
            claims.setdefault(found[0], []).append(row)
    for person, some in claims.items():
        sure = [r for r in some if person in people.supported(r)] or some
        if len(sure) == 1:
            out[person] = sure[0]
    return out


# ---- the whole ----------------------------------------------------------------------------------


def _tie(labs: Iterable[Lab], facts: Mapping[str, PersonFacts]) -> None:
    """Both sides of a tie agree. A person's own labs come first, then where they work, then the ones
    they only belong to."""
    order = ("leader", "staff", "member", "affiliate", "alumni")
    for lab in labs:
        for person in lab["leaders"]:
            facts[person]["labs"].append(PersonLab(id=lab["id"], role="leader"))
        for member in lab["members"]:
            if member["id"] is not None:
                facts[member["id"]]["labs"].append(PersonLab(id=lab["id"], role=member["role"]))
    for theirs in facts.values():
        theirs["labs"].sort(key=lambda tie: order.index(tie["role"]))


def research(
    path: Path,
    items: Iterable[Opportunity],
    labs: Labs,
    fields: FieldList,
    *,
    previous: Iterable[Lab] = (),
    warnings: list[str],
) -> tuple[list[Opportunity], Directory]:
    """The people as the page lists them, and the directory laid over them. Out of the list go the
    records that are labs (``lab_records.settle``), and out of a person's links a page that is
    nobody's lab. Raises DirectoryError when the file cannot be used."""
    raw = _read(path)
    given, before = list(items), list(previous)
    _add_old_names(raw["labs"], before)
    listed, records = settle(given, raw["labs"], raw["people"], _led_together(given, labs))
    shared = shared_pages(listed)
    listed = [_without_shared(i, shared) if i.type is OppType.LAB else i for i in listed]
    people = People(listed, once_named(raw["people"]))
    entries = _entries(raw["people"], people)
    persons = [i for i in listed if i.type is OppType.LAB]
    facts = {i.id: _facts(i, entries.get(i.id), fields) for i in persons}
    stated = {i.id: _stated(i, entries.get(i.id), facts[i.id]) for i in persons}
    names = {i.id: i.title for i in persons}
    rows = [
        r for r in raw["labs"] if not isinstance(r, dict) or page_key(r.get("url")) not in shared
    ]
    drafts = _Labs(_from_rows(rows, people, names, warnings), raw.get("left_out") or ())
    _verified(drafts, labs, people, names, facts, fields)
    _add_collected(drafts, stated.values(), facts, fields)
    _records(drafts, records, fields)
    built: dict[str, Lab] = {}
    kept: dict[str, _Draft] = {}
    orgs = {fields.home, *fields.partners, *fields.org_names, *(d.org for d in drafts.all)}
    ones = _one_each(drafts.all, names)
    alone = _led_alone(ones)
    for draft in ones:
        draft.urls |= {k for k in [site_key(draft.url)] if k}
        draft.names.add(name_words(draft.name))
        lab = _built(draft, stated, facts, fields, alone, orgs)
        twin = built.get(lab["id"])
        if twin is not None:
            raise DirectoryError(
                f"two labs have one id: {twin['name']!r} ({twin['url']}) and {lab['name']!r}"
                f" ({lab['url']}), {lab['org']}; say in directory-fixes.toml which one stays"
            )
        built[lab["id"]] = lab
        kept[lab["id"]] = draft
    done = list(built.values())
    _tell_apart(done)
    _name_others(done, kept, orgs)
    _keep_ids(kept, done, before, people.ids)
    _short_lines(path.with_name(LINES_NAME), done, warnings)
    _tie(done, facts)
    art = {p: _art(r["art"]) for p, r in entries.items() if r.get("art")}
    coverage = cast(LabCoverage | None, raw.get("coverage"))
    return [stated.get(i.id, i) for i in listed], Directory(tuple(done), facts, coverage, art)


def _art(about: Row) -> Row:
    """An art professor's page, its quotation about students without the reader's notes (D030)."""
    said = about.get("works_with_students")
    if not isinstance(said, dict) or not isinstance(said.get("quote"), str):
        return about
    quote = without_notes(said["quote"]) or said["quote"]
    return {**about, "works_with_students": {**said, "quote": quote}}


def filler_left(found: Directory) -> int:
    """How many lines still open with a filler, because the rest would not stand alone (D027)."""
    lines = [x["works_on"] for x in (*found.labs, *found.people.values())]
    return sum(1 for line in lines if line and starts_with_filler(line))


def load_previous(path: Path) -> list[Lab]:
    """The labs of the last build; none when there was none or the file is not usable."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))["labs"]
        return [cast(Lab, {**lab, "former_ids": list(lab["former_ids"])}) for lab in raw]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def load_directory(
    path: Path,
    items: Iterable[Opportunity],
    labs: Labs,
    fields: FieldList,
    *,
    previous: Iterable[Lab] = (),
    warnings: list[str],
) -> Directory:
    """The directory laid over ``items``. A verified row of ``labs`` (``labs.toml``) wins;
    ``previous`` gives the ids of the last build, so a renamed lab keeps its old id in
    ``former_ids``. No file: the labs already known. A bad row is left out with a warning."""
    return research(path, items, labs, fields, previous=previous, warnings=warnings)[1]
