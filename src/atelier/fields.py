"""The fields Research groups by, and where a person belongs (``fields.toml``, DESIGN 53).

The list is data: ids, names and order come from the file. ``load_fields`` is part of the frozen
contract; ``place`` gives one person their main field, organization and joint posts.
"""

import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

FILE = Path(__file__).resolve().parents[2] / "fields.toml"
MAX_OTHERS = 2


@dataclass(frozen=True)
class Field:
    id: str
    name: str
    short: str
    said: str


@dataclass(frozen=True)
class FieldList:
    """``home`` is the organization whose people come first; ``old`` maps the rater's 13 field
    names to the ids they stood for. ``departments`` gives a field by a word of a department's name,
    ``guest_lists`` are pages that also list people of other universities, ``org_names`` and ``hosts``
    say how pages write the organizations and which web addresses are theirs. ``lab_fields``: where a
    professor's named work is a lab even when its name does not say so."""

    home: str
    partners: tuple[str, ...]
    fields: tuple[Field, ...]
    old: Mapping[str, tuple[str, ...]]
    departments: tuple[tuple[str, str], ...] = ()
    guest_lists: tuple[str, ...] = ()
    org_names: Mapping[str, str] = field(default_factory=dict)
    hosts: Mapping[str, str] = field(default_factory=dict)
    lab_fields: tuple[str, ...] = ()

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(f.id for f in self.fields)

    def org_of(self, text: str | None) -> str | None:
        """The home or partner organization ``text`` names, or None. A partner wins over the home
        ("NORC at the University of Chicago")."""
        said = (text or "").casefold()
        names = {**{p: p for p in self.partners}, self.home: self.home, **self.org_names}
        found = [org for name, org in names.items() if name.casefold() in said]
        return next((o for o in found if o != self.home), found[0] if found else None)

    def org_of_url(self, url: str | None) -> str | None:
        """The organization a web address belongs to, or None (another's, or nobody's)."""
        host = (urlsplit(url or "").hostname or "").casefold()
        return next((o for h, o in self.hosts.items() if host == h or host.endswith("." + h)), None)

    def of_departments(self, departments: Iterable[str]) -> str | None:
        """The field of the first department ``departments`` has a line for."""
        for department in departments:
            for word, to in self.departments:
                if re.search(rf"\b{re.escape(word)}", department, re.IGNORECASE):
                    return to
        return None


@dataclass(frozen=True)
class Placement:
    """Where one person stands: what ``research_contract.PERSON_KEYS`` calls by the same names."""

    field_main: str | None
    field_others: tuple[str, ...]
    field_source: str | None
    org: str
    joint: tuple[str, ...]
    post_confirmed: bool
    post_page: str | None


def load_fields(path: Path = FILE) -> FieldList:
    """The list in ``path``. Raises ValueError with a sentence when it cannot be used."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    try:
        fields = tuple(Field(**row) for row in raw["field"])
        home, partners = str(raw["home"]), tuple(raw.get("partners", ()))
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{path.name}: needs home and [[field]] tables: {exc}") from exc
    ids = [f.id for f in fields]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path.name}: a field id is used twice")
    old = {name: tuple(to) for name, to in raw.get("old", {}).items()}
    departments = tuple((str(word), str(to)) for word, to in raw.get("departments", ()))
    lab_fields = tuple(raw.get("lab_fields", ()))
    named = {i for to in old.values() for i in to} | {to for _, to in departments} | set(lab_fields)
    unknown = sorted(named - set(ids))
    if unknown:
        raise ValueError(
            f"{path.name}: [old], departments or lab_fields names unknown fields: "
            + ", ".join(unknown)
        )
    return FieldList(
        home,
        partners,
        fields,
        old,
        departments,
        tuple(raw.get("guest_lists", ())),
        dict(raw.get("org_names", {})),
        dict(raw.get("hosts", {})),
        lab_fields,
    )


# Rosters of people who belong elsewhere: being on one is no post there.
_AFFILIATES = re.compile(
    r"\baffiliat|\bassociates?\b|\bvisiting\b|\bmembers?\b|\bjoint\b", re.IGNORECASE
)


def _texts(person: Mapping[str, Any], key: str) -> list[str]:
    return [t for t in person.get(key) or () if isinstance(t, str) and t]


def _titles(person: Mapping[str, Any]) -> list[str]:
    """Titles printed on their own pages: one kept without a page may be a namesake's."""
    found = person.get("contacts") or {}
    profile = (person.get("profile") or {}).get("title") or {}
    extras = (person.get("extras") or {}).get("title")
    return [
        t for t in (found.get("page_url") and found.get("title"), profile.get("text"), extras) if t
    ]


def _addresses(person: Mapping[str, Any], fields: FieldList) -> set[str]:
    """The organizations their email addresses belong to."""
    found = person.get("contacts") or {}
    profile = person.get("profile") or {}
    mails = (person.get("contact_email"), found.get("email"), profile.get("email"))
    orgs = {fields.org_of_url("//" + m.rpartition("@")[2]) for m in mails if m and "@" in m}
    return {o for o in orgs if o}


def _posts(person: Mapping[str, Any], fields: FieldList) -> tuple[list[str], list[str]]:
    """``(posts, seen)``: the organizations that say they hold a post there, and the partners that
    are named in any way (a joint list, an affiliate roster)."""
    row = person.get("directory") or {}
    posts = [row["org"]] if row.get("post") and row.get("org") else []
    seen = [*posts, *(row.get("joint") or ())]
    for name in _texts(person, "departments"):
        org = fields.org_of(name) or fields.home
        inner = re.search(r"\(([^)]*)\)$", name)  # "Tide Exchange (Argonne)": their employer
        if org != fields.home:
            seen.append(org)
        if name in fields.guest_lists or _AFFILIATES.search(name) or (inner and org != fields.home):
            continue
        staff = name in fields.partners and not person.get("faculty_check")  # a lab's own staff
        if person.get("in_directory", True) or staff:
            posts.append(org)
    return posts, seen


def place(person: Mapping[str, Any], fields: FieldList) -> Placement:
    """Where ``person`` (one item of the payload) stands. ``person["directory"]`` holds what the
    directory says of them: ``fields`` (ids, the main one first), ``field_source``, ``org``, ``joint``,
    ``post`` (their title there was read) and ``page``; ``person["field_by_hand"]`` the ids of a hand
    correction. Source order for the field: directory, hand, department, else none.

    Somebody with a post at home belongs there, with the partners as ``joint``. **A page that names
    somebody is not a post:** that takes a title or an address of the organization, a faculty roster, or
    a grant held there; otherwise ``post_page`` is the page that named them."""
    row = person.get("directory") or {}
    known = set(fields.ids)
    ids: list[str] = []
    source: str | None = None
    by_department = fields.of_departments(_texts(person, "departments"))
    for given, name in (
        (row.get("fields"), row.get("field_source") or "directory"),
        (person.get("field_by_hand"), "hand"),
        ([by_department], "department"),
    ):
        ids = list(dict.fromkeys(i for i in given or () if i in known))
        if ids:
            source = name
            break
    posts, seen = _posts(person, fields)
    outside = bool(row.get("elsewhere"))
    if not outside:
        posts += sorted(_addresses(person, fields))
        if _titles(person) and not posts and person.get("origin") != "openalex":
            posts.append(next((o for o in seen if o != fields.home), fields.home))
    grant = person.get("origin") == "reporter"
    listed = person.get("faculty_check") == "listed"
    if not posts and not outside and (grant or listed):
        posts.append(fields.home)
    partners = list(dict.fromkeys(o for o in (*posts, *seen) if o != fields.home))
    # known only from a partner's list of joint posts: the other post is at home
    joint_list = any("joint" in d.casefold() for d in _texts(person, "departments"))
    if joint_list and partners:
        posts.append(fields.home)
    at_home = fields.home in posts or not partners
    org = fields.home if at_home else partners[0]
    page = (
        row.get("page")
        or person.get("contact_url")
        or next(iter(_texts(person, "source_urls")), None)
    )
    return Placement(
        field_main=ids[0] if ids else None,
        field_others=tuple(ids[1 : 1 + MAX_OTHERS]),
        field_source=source,
        org=org,
        joint=tuple(o for o in partners if o != org),
        post_confirmed=bool(posts),
        post_page=None if posts else page,
    )
