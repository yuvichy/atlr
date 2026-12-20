"""Connections per professor (LAB item): similar professors, UChicago collaborators, upcoming
talks and ways to fund a summer with them. Pure and deterministic (output never depends on
input order).

* similar: the top ``MAX_SIMILAR`` other professors by Jaccard similarity over their
  casefolded ``fields`` united with their profile tags, only when the similarity is above 0;
  ties broken by id.
* collaborators: UChicago co-authors on the OpenAlex works already fetched (``coauthors`` from
  ``collect_labs``, read in both directions), mapped to swept faculty through the OpenAlex
  author URLs in their ``source_urls``. An author URL held by two people maps to nobody.
* talks: active EVENT items whose title or evidence quote contains the professor's full
  display name as whole words, exact after normalisation (accents stripped, casefolded,
  punctuation as spaces; the ``normalized_name`` key or the full token sequence). Names of one
  token and names shared by two swept people never match. An event that names its
  ``speakers`` (a talk from ``atelier.collectors.talks``) goes to those people only, by the
  same name key, never to others named in its text (hosts, labs).
* funding routes: active FUNDING and POSITION items whose casefolded fields overlap the
  professor's areas (fields and tags), or that are ``general``; at most ``MAX_ROUTES``, highest
  fit score first, ties by id.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import replace

from atelier.collectors.faculty import normalized_name
from atelier.collectors.openalex import author_urls
from atelier.models import Enrichment, Opportunity, OppType, Status

MAX_SIMILAR = 5
MAX_ROUTES = 5
ROUTE_TYPES = (OppType.FUNDING, OppType.POSITION)


def jaccard(a: AbstractSet[str], b: AbstractSet[str]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _tokens(text: str) -> str:
    """Accents stripped, casefolded, every run of non-word characters one space."""
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", plain).split())


def name_in_text(name_key: str, text: str) -> bool:
    """True when the normalised name occurs in ``text`` as a run of whole words."""
    return bool(name_key) and f" {name_key} " in f" {_tokens(text)} "


def _areas(item: Opportunity) -> frozenset[str]:
    tags = item.profile.tags if item.profile is not None else ()
    return frozenset(t.casefold().strip() for t in (*item.fields, *tags) if t.strip())


def _name(item: Opportunity) -> str:
    return item.contact_name or item.title


def _similar(labs: list[Opportunity]) -> dict[str, tuple[str, ...]]:
    areas = {p.id: _areas(p) for p in labs}
    out: dict[str, tuple[str, ...]] = {}
    for person in labs:
        scored = [
            (score, other.id)
            for other in labs
            if other.id != person.id and (score := jaccard(areas[person.id], areas[other.id])) > 0
        ]
        scored.sort(key=lambda s: (-s[0], s[1]))
        out[person.id] = tuple(i for _, i in scored[:MAX_SIMILAR])
    return out


def _collaborators(
    labs: list[Opportunity], coauthors: Mapping[str, AbstractSet[str]]
) -> dict[str, tuple[str, ...]]:
    owners: dict[str, set[str]] = {}
    for person in labs:
        for url in author_urls(person):
            owners.setdefault(url, set()).add(person.id)
    owner = {url: next(iter(ids)) for url, ids in owners.items() if len(ids) == 1}
    links: dict[str, set[str]] = {}
    for url, others in coauthors.items():
        for other in others:
            a, b = owner.get(url), owner.get(other)
            if a is not None and b is not None and a != b:
                links.setdefault(a, set()).add(b)
                links.setdefault(b, set()).add(a)
    return {p.id: tuple(sorted(links.get(p.id, ()))) for p in labs}


def _talks(labs: list[Opportunity], events: list[Opportunity]) -> dict[str, tuple[str, ...]]:
    count = Counter(normalized_name(_name(p)) for p in labs)
    texts = [
        (e.id, f" {_tokens(f'{e.title} {e.evidence_quote or ""}')} ")
        for e in events
        if not e.speakers
    ]
    spoken = [(e.id, {normalized_name(s) for s in e.speakers}) for e in events if e.speakers]
    out: dict[str, tuple[str, ...]] = {}
    for person in labs:
        key = normalized_name(_name(person))
        names = {n for n in (key, _tokens(_name(person))) if len(n.split()) > 1}
        if count[key] > 1:
            names = set()
        found = {e for e, text in texts for n in names if f" {n} " in text}
        found |= {e for e, keys in spoken if key in keys and names}
        out[person.id] = tuple(sorted(found))
    return out


def _routes(labs: list[Opportunity], programs: list[Opportunity]) -> dict[str, tuple[str, ...]]:
    ordered = sorted(programs, key=lambda p: (-p.score, p.id))
    fields = {p.id: frozenset(f.casefold().strip() for f in p.fields) for p in ordered}
    out: dict[str, tuple[str, ...]] = {}
    for person in labs:
        areas = _areas(person)
        fit = [p.id for p in ordered if p.general or fields[p.id] & areas]
        out[person.id] = tuple(fit[:MAX_ROUTES])
    return out


def apply_connections(
    items: list[Opportunity], *, coauthors: Mapping[str, AbstractSet[str]] | None = None
) -> list[Opportunity]:
    """Set ``extras.similar``, ``collaborators``, ``talks`` and ``funding_routes`` on every LAB
    item (other extras kept). Same order; other items are returned unchanged."""
    labs = [i for i in items if i.type is OppType.LAB]
    active = [i for i in items if i.status is Status.ACTIVE]
    events = [i for i in active if i.type is OppType.EVENT]
    programs = [i for i in active if i.type in ROUTE_TYPES]
    similar = _similar(labs)
    collaborators = _collaborators(labs, coauthors or {})
    talks = _talks(labs, events)
    routes = _routes(labs, programs)
    out: list[Opportunity] = []
    for item in items:
        if item.type is not OppType.LAB:
            out.append(item)
            continue
        extras = replace(
            item.extras or Enrichment(),
            similar=similar[item.id],
            collaborators=collaborators[item.id],
            talks=talks[item.id],
            funding_routes=routes[item.id],
        )
        out.append(replace(item, extras=extras))
    return out


def link_talks(items: list[Opportunity]) -> list[Opportunity]:
    """Set only ``extras.talks`` on every LAB item, from the active EVENT items (status must be
    current): used after carry-over and by the light refresh, where the other connections are
    not recomputed. Same order; other items are returned unchanged."""
    labs = [i for i in items if i.type is OppType.LAB]
    events = [i for i in items if i.type is OppType.EVENT and i.status is Status.ACTIVE]
    talks = _talks(labs, events)
    return [
        replace(i, extras=replace(i.extras or Enrichment(), talks=talks[i.id]))
        if i.type is OppType.LAB
        else i
        for i in items
    ]
