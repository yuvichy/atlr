"""The frozen shape of what the Research page reads (DESIGN 53): labs as records of their own, and
the new facts on a person. The loader (``directory``), the payload (``site``), the export and the
page are built apart against this file; ``problems`` says where a payload breaks it.

In the payload ``items`` of type "lab" are people (an old name that saved marks depend on); labs
are the separate list ``labs``.

A fact that can be missing is missing in two ways that never mix: ``None`` (or no date in
``checked_facts``) means nobody has looked; a value with a ``checked`` day and no quote means the
pages were read and say nothing.
"""

import hashlib
import re
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any, Literal, TypedDict

from atelier.fields import MAX_OTHERS
from atelier.leave import Leave

SCHEMA = 1
ROLES = ("leader", "staff", "member", "affiliate", "alumni")
UNDERGRAD_CODES = ("open", "has", "had", "no", "–")
FIELD_SOURCES = ("directory", "hand", "department")
ART_KINDS = (
    "makes art with software",
    "tools for artists",
    "studio or media art",
    "studies digital media",
)
CHECKED_FACTS = ("recent", "grants", "awards", "citations")
# The words a name uses for what it is ("Lantern Lab", "FoldLab").
TYPE_WORDS = (
    "Lab",
    "Labs",
    "Group",
    "Center",
    "Centre",
    "Studio",
    "Institute",
    "Initiative",
    "Project",
    "Program",
    "Collective",
    "Collaboration",
    "Consortium",
    "Facility",
    "Observatory",
    "Clinic",
    "Workshop",
    "Team",
)

Role = Literal["leader", "staff", "member", "affiliate", "alumni"]


class Said(TypedDict):
    """A sentence of a page, word for word; ``quote`` None: read on ``checked``, not stated."""

    quote: str | None
    url: str | None
    checked: str


class Quoted(Said, total=False):
    own: bool  # the page's own words, shown as a quotation; False: a reader's line about the page


class Undergrads(Quoted):
    code: Literal["open", "has", "had", "no", "–"]


class Dated(TypedDict):
    date: str
    what: str
    url: str


class ArtSoftware(TypedDict):
    kind: str
    evidence: str
    url: str


class AiUse(TypedDict):
    role: str
    evidence: str | None
    judged_by: str


class Member(TypedDict):
    """``id`` None: named on the lab's page, with no record of their own (a student, or a leader
    atlr has no record of, who then has the role "leader" here)."""

    id: str | None
    name: str
    role: Role


class PersonLab(TypedDict):
    id: str
    role: Role


class Lab(TypedDict):
    id: str
    former_ids: list[str]
    name: str
    short: str
    other_names: list[str]  # what else it goes by, and is found by; never the two above
    kind: str | None  # "journal": what it is, printed beside a name that does not say so
    program: bool  # no lab or research group: listed under "centers and programs"
    url: str | None
    org: str
    joint: list[str]
    units: list[str]
    field_main: str | None
    field_others: list[str]
    field_source: str | None
    works_on: str | None
    line: str | None  # what it works on in at most MAX_LINE characters: what a list shows
    leaders: list[str]
    members: list[Member]
    recent: list[Dated]
    checked_facts: dict[str, str]
    undergrads: Undergrads | None
    how_to_join: Quoted | None
    art_software: ArtSoftware | None
    sources: list[str]
    checked: str


class PersonFacts(TypedDict):
    """Added to each person's item; every key is always there."""

    field_main: str | None
    field_others: list[str]
    field_source: str | None
    org: str
    joint: list[str]
    post_confirmed: bool
    post_page: str | None
    labs: list[PersonLab]
    works_on: str | None
    recent: list[Dated]
    checked_facts: dict[str, str]
    art_software: ArtSoftware | None
    ai_use: AiUse | None
    leave: Leave | None  # "on leave 2026-27", and the last day of it


class LabCoverage(TypedDict):
    """How complete "see labs" is: lists read, and the ones that could not be."""

    read: int
    unread: list[dict[str, str]]
    checked: str


MAX_LINE = 60
LAB_KEYS = frozenset(Lab.__annotations__)
PERSON_KEYS = frozenset(PersonFacts.__annotations__)
PAYLOAD_KEYS = (
    "research_schema",
    "home",
    "partners",
    "fields",
    "field_aliases",
    "labs",
    "lab_coverage",
)

_LAB_ID = re.compile(r"lab:[0-9a-f]{16}")


def lab_id(org: str, name: str, leader: str | None) -> str:
    """A lab's id: its organization, its name (case, spaces and punctuation ignored) and its first
    leader, so two labs of one name stay two. A new name or leader makes a new id; the loader keeps
    the old one in ``former_ids``."""
    plain = " ".join(re.findall(r"\w+", name.casefold()))
    raw = "\x1f".join((org.casefold().strip(), plain, leader or ""))
    return "lab:" + hashlib.sha256(raw.encode()).hexdigest()[:16]


def _day(value: object) -> bool:
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _common(rec: Mapping[str, Any], fields: set[str]) -> Iterable[str]:
    """What labs and people share: field, organization, dated work, the days facts were read."""
    main, others = rec["field_main"], rec["field_others"]
    if main is not None and main not in fields:
        yield f"unknown field {main}"
    if len(others) > MAX_OTHERS or main in others or not set(others) <= fields:
        yield f"field_others {others} is not up to {MAX_OTHERS} other known fields"
    if rec["field_source"] not in (FIELD_SOURCES if main else (None,)):
        yield "field_source does not go with field_main"
    if not rec["org"] or rec["org"] in rec["joint"]:
        yield "org is empty or repeated in joint"
    days = [r["date"] for r in rec["recent"]]
    if not all(map(_day, days)) or days != sorted(days, reverse=True):
        yield "recent is not dated, newest first"
    looked = rec["checked_facts"]
    if not set(looked) <= set(CHECKED_FACTS) or not all(map(_day, looked.values())):
        yield "checked_facts is not known facts with days"
    if days and "recent" not in looked:
        yield "recent has items but no day it was read"
    art = rec["art_software"]
    if art is not None and art["kind"] not in ART_KINDS:
        yield f"unknown art_software kind {art['kind']}"


def _said(name: str, said: Mapping[str, Any] | None) -> Iterable[str]:
    if said is None:
        return
    if not _day(said["checked"]):
        yield f"{name} has no day it was read"
    if bool(said["quote"]) != bool(said["url"]):
        yield f"{name} needs a quote and its page, or neither"
    if bool(said["quote"]) != isinstance(said.get("own"), bool):
        yield f"{name} does not say whether its words are the page's own"


def _lab(lab: Mapping[str, Any], people: Mapping[str, Mapping[str, Any]]) -> Iterable[str]:
    if not _LAB_ID.fullmatch(lab["id"]):
        yield "id is not lab: and 16 hex digits"
    if len(lab["line"] or "") > MAX_LINE:
        yield f"line is over {MAX_LINE} characters"
    if not lab["short"] or (lab["kind"] is not None and lab["kind"] != lab["kind"].casefold()):
        yield "no short name, or a kind that is not one plain word"
    names = [lab["name"], lab["short"]]
    if len({*names, *lab["other_names"]}) != len(set(names)) + len(lab["other_names"]):
        yield "other_names repeats a name"
    if not _day(lab["checked"]) or not lab["sources"]:
        yield "no source or no day it was read"
    yield from _said("how_to_join", lab["how_to_join"])
    yield from _said("undergrads", lab["undergrads"])
    under = lab["undergrads"]
    if under is not None and (
        under["code"] not in UNDERGRAD_CODES or (under["code"] == "–") == bool(under["quote"])
    ):
        yield "undergrads code does not go with its quote"
    ties = [(p, "leader") for p in lab["leaders"]]
    for m in lab["members"]:
        if m["role"] not in ROLES or (m["role"] == "leader" and m["id"] is not None):
            yield f"{m['name']} has the role {m['role']}"
        if m["id"] is not None:
            ties.append((m["id"], m["role"]))
    if len({p for p, _ in ties}) != len(ties):
        yield "somebody is listed twice"
    for person, role in ties:
        if person not in people:
            yield f"nobody has the id {person}"
        elif {"id": lab["id"], "role": role} not in people[person].get("labs", []):
            yield f"{person} does not name this lab as {role}"


def problems(payload: Mapping[str, Any]) -> list[str]:
    """Every way ``payload`` breaks the contract, one sentence each; empty: it holds."""
    missing = [k for k in PAYLOAD_KEYS if k not in payload]
    if missing:
        return [f"payload: no {', '.join(missing)}"]
    out: list[str] = []
    if payload["research_schema"] != SCHEMA:
        out.append(f"payload: research_schema is not {SCHEMA}")
    fields = {f["id"] for f in payload["fields"]}
    aliased = {i for ids in payload["field_aliases"].values() for i in ids}
    if not aliased <= fields:
        out.append("payload: field_aliases names an unknown field")
    people = {i["id"]: i for i in payload["items"] if i["type"] == "lab"}
    labs = payload["labs"]
    ids = [lab.get("id") for lab in labs]
    if len(set(ids)) != len(ids):
        out.append("payload: two labs share one id")
    if {f for lab in labs for f in lab.get("former_ids", [])} & set(ids):
        out.append("payload: a former id is a lab's id today")
    for lab in labs:
        who = f"lab {lab.get('name')}"
        if set(lab) != LAB_KEYS:
            out.append(f"{who}: keys differ: {sorted(set(lab) ^ LAB_KEYS)}")
            continue
        out += [f"{who}: {p}" for p in (*_common(lab, fields), *_lab(lab, people))]
    ties = {(p, lab["id"]) for lab in labs for p in _people_of(lab)}
    for person in people.values():
        who = f"person {person['title']}"
        lacks = PERSON_KEYS - set(person)
        if lacks:
            out.append(f"{who}: no {', '.join(sorted(lacks))}")
            continue
        out += [f"{who}: {p}" for p in _common(person, fields)]
        if any((person["id"], tie["id"]) not in ties for tie in person["labs"]):
            out.append(f"{who}: names a lab that does not list them")
    return out


def _people_of(lab: Mapping[str, Any]) -> list[str]:
    members = [m["id"] for m in lab.get("members", []) if m["id"] is not None]
    return [*lab.get("leaders", []), *members]
