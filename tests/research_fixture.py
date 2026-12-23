"""The invented world every part of Research is built against (DESIGN 53): 60 people and 25 labs,
one of each case the page must get right. Every name, lab and address is made up (example.edu).

``payload()`` is what ``atelier.site`` will write once the directory is in; ``problems`` of
``atelier.research_contract`` holds for it. ``write_research(out)`` writes a site with it,
``state()`` the saved marks that go with it. ``PEOPLE`` and ``LABS`` map the short handles used here
to ids, so a test says ``LABS["two_leaders"]`` instead of a name.

``uv run python tests/research_fixture.py OUT_DIR`` writes the site to look at.
"""

import json
import sys
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

from site_demo import NOW, demo_programs, person

from atelier.fields import load_fields
from atelier.lab_kind import lab_kind
from atelier.models import Opportunity
from atelier.research_contract import SCHEMA, lab_id
from atelier.site import build_payload, data_js, write_site

READ = "2026-12-15"  # the day the invented pages were read
UC, TTIC, ARGONNE, FERMILAB, MBL = "UChicago", "TTIC", "Argonne", "Fermilab", "MBL"


@dataclass(frozen=True)
class P:
    """One person. ``fit`` None: not rated. ``field`` None: not known yet."""

    name: str
    dept: str
    field: str | None
    fit: int | None = 3
    also: tuple[str, ...] = ()
    org: str = UC
    joint: tuple[str, ...] = ()
    works_on: str | None = None
    status: str = "core"
    post_page: str | None = None  # set: seen on this page only, no post confirmed
    art: str | None = None
    active: bool = True
    leave: bool = False  # on leave for the academic year


@dataclass(frozen=True)
class L:
    """One lab. ``members``: (person handle or a plain name, role)."""

    name: str
    field: str
    leaders: tuple[str, ...] = ()
    also: tuple[str, ...] = ()
    short: str | None = None
    org: str = UC
    joint: tuple[str, ...] = ()
    units: tuple[str, ...] = ()
    works_on: str | None = "How invented systems behave when nobody is looking."
    line: str | None = None  # the short line a list shows
    members: tuple[tuple[str, str], ...] = ()
    undergrads: str | None = None  # a code; "–" read and silent; None nobody looked
    join: str | None = None
    recent: tuple[tuple[str, str], ...] = ()
    art: str | None = None
    site: bool = True
    former: tuple[str, ...] = ()
    other: tuple[str, ...] = ()  # the other names it goes by


CS, STATS, PHYSICS = "Computer Science", "Statistics", "Physics"
CHEM, PME, GEO = "Chemistry", "Molecular Engineering", "Geophysical Sciences"
MGB, NEURO, MED = "Molecular Genetics", "Neurobiology", "Medicine"
ECON, SOC, ART, FILM, HIST = "Economics", "Sociology", "Visual Arts", "Cinema Studies", "History"
FELLOWS = "https://fellows.example.edu/projects/long-now"

_PEOPLE: dict[str, P] = {
    # leaders at UChicago
    "solo": P("Wren Halloway", CS, "ai", 5, ("soc",), works_on="How people argue with machines."),
    "duo_a": P("Ilse Varnhagen", CS, "ai", 4),
    "duo_b": P("Tobiah Quist", STATS, "math", 3, ("ai",)),
    "both": P("Marisol Tenley", CS, "cs", 5, ("eng",)),  # leads two labs
    "co": P("Anselm Dray", PME, "eng", 4),
    "joint": P("Perpetua Lunn", CS, "ai", 5, joint=(TTIC,)),  # leads a lab at the partner
    "tarwyk_a": P("Corwin Tarwyk", MED, "med", 2),
    "tarwyk_b": P("Delphine Tarwyk", MED, "med", 4),
    "artist": P("Oriel Fenwick", ART, "art", 4, ("cs",), art="makes art with software", leave=True),
    "emeritus": P("Lazar Ondine", PHYSICS, "phys", 3, status="emeritus"),
    "renamed": P("Beatrice Holloran", MGB, "bio", 3),
    "long": P("Cassius Wetherby-Okonjo", SOC, "soc", 3, ("econ",)),
    "n1": P("Junia Straker", NEURO, "neuro", 5, ("ai",)),
    "n2": P("Emrys Vale", NEURO, "neuro", 4),
    "n3": P("Solveig Tarn", NEURO, "neuro", 4),
    "n4": P("Hollis Brandt-Ilk", NEURO, "neuro", 3),
    "n5": P("Rosalind Achterberg", NEURO, "neuro", 2),
    "n6": P("Matteo Finch-Adeyemi", NEURO, "neuro", 1),
    "chem": P("Yusra Kestrel", CHEM, "chem", 3, ("eng",)),
    "quantum": P("Gideon Sable", PME, "eng", 5, ("phys",)),
    "econ": P("Odalys Merriweather", ECON, "econ", 3, leave=True),
    "film": P("Thaddeus Crane", FILM, "film", 2, ("art",), art="studio or media art"),
    # leaders at the partners
    "ttic": P("Ingrid Solheim", TTIC, "ai", 4, org=TTIC, status="partner"),
    "argonne": P("Rufus Calloway", ARGONNE, "cs", 4, ("phys",), ARGONNE, status="partner"),
    "fermi": P("Nadezhda Pell", FERMILAB, "phys", 3, org=FERMILAB, status="partner"),
    "mbl": P("Cyprian Lowe", MBL, "bio", 2, ("neuro",), org=MBL, status="partner"),
    # in a lab, leading none
    "member": P("Tamsin Orrell", CS, "ai", 4),
    "affiliate": P("Bertram Oakes", STATS, "math", 4, ("ai",)),
    "staff": P("Linnea Farrow", PME, "eng", 2, status="non_tenure_line"),
    "alum": P("Percival Stroud", CHEM, "chem", 2),
    # no lab
    "nolab": P("Clementine Ashdown", CS, "ai", 5),
    "nolab_artist": P("Isolde Merrin", ART, "art", 3, art="tools for artists"),
    "listed": P("Fabian Thorne", "", "hist", None, post_page=FELLOWS),
    "listed_2": P("Greta Lindqvist-Shaw", "", "hist", None, post_page=FELLOWS),
    "retired": P("Auberon Bellweather", HIST, "hist", 2, status="emeritus"),
    "joint_only": P("Kestutis Varga", "", "phys", 3, joint=(ARGONNE,)),  # on a joint list only
    "argonne_alone": P("Winifred Osei", ARGONNE, "chem", 3, org=ARGONNE, status="partner"),
    "ttic_alone": P("Leopold Ansgarth", TTIC, "ai", 5, org=TTIC, status="partner"),
    "nofield": P("Hester Quillfeather", "Physical Education", None, None),
    "silent": P("Ambrose Tull", MED, "med", None, active=False),
    "thin": P("Philippa Dunmore", "Divinity", "phil", None),
}
# and nineteen more with no lab, so that groups fold and every sort has ties
_MORE = (
    ("Marguerite Sloane", CS, "ai", 5), ("Osric Bellamy", CS, "ai", 4),
    ("Zipporah Kane", STATS, "ai", 4), ("Lucian Abernathy", CS, "ai", 3),
    ("Verity Osgood", CS, "ai", 3), ("Caspian Rowe", STATS, "ai", 2),
    ("Henrietta Blenk", CS, "cs", 4), ("Alaric Poole", CS, "cs", 2),
    ("Seraphina Gault", STATS, "math", 4), ("Barnaby Ellsworth", STATS, "math", 1),
    ("Theodora Winslow-Adu", PHYSICS, "phys", 4), ("Ignatius Fell", GEO, "earth", 3),
    ("Rowena Castellane", GEO, "earth", 2), ("Octavian Reeve", MED, "med", 3),
    ("Persis Langtry", ECON, "econ", 4), ("Evander Fosk", SOC, "soc", 2),
    ("Lavinia Trask", HIST, "hist", 1), ("Cornelius Adair", HIST, "hist", 3),
    ("Sunniva Garrick", MGB, "bio", 2),
)  # fmt: skip
_PEOPLE.update({f"more{n:02d}": P(*row) for n, row in enumerate(_MORE)})

_LABS: dict[str, L] = {
    "one_leader": L(
        "Lantern Language Lab (LLL)", "ai", ("solo",), ("soc",), "Lantern Language Lab",
        members=(("member", "member"), ("Nils Example", "member"), ("alum", "alumni")),
        undergrads="open", join="Write to us with the paper of ours you liked least.",
        recent=(("2026-11-04", "A paper on arguing"), ("2026-06-01", "A new grant")),
    ),
    "two_leaders": L("Harbor Vision Group", "ai", ("duo_a", "duo_b"), ("math",),
                     undergrads="has", members=(("affiliate", "affiliate"),)),
    "no_leader": L("Quiet Systems Laboratory", "cs", short="Quiet Systems Lab", undergrads="–"),
    "leader_unlisted": L("Northlight Data Group", "cs", members=(("Dorrit Example", "leader"),)),
    "first_of_two": L("Copper Robotics Lab", "cs", ("both",), ("eng",), undergrads="had"),
    "second_of_two": L("Tidewater Autonomy Center", "eng", ("co", "both"), undergrads="open"),
    "same_name_a": L("Tarwyk Lab", "med", ("tarwyk_a",), undergrads="no"),
    "same_name_b": L("Tarwyk Lab", "med", ("tarwyk_b",)),
    "at_ttic": L("Perceptual Tides Group", "ai", ("joint",), org=TTIC, undergrads="open"),
    "ttic": L("Solheim Learning Lab", "ai", ("ttic",), org=TTIC),
    "argonne": L("Prairie Computing Team", "cs", ("argonne",), ("phys",), org=ARGONNE),
    "fermi": L("Faint Signals Collaboration", "phys", ("fermi",), org=FERMILAB),
    "mbl": L("Salt Marsh Lab", "bio", ("mbl",), org=MBL, undergrads="has"),
    "studio": L("Paper Machines Studio", "art", ("artist",), ("cs",), undergrads="open",
                works_on="Printing machines that draw what they hear.",
                art="makes art with software"),
    "of_emeritus": L("Slow Neutron Lab", "phys", ("emeritus",)),
    "renamed": L("Hedgerow Genomics Lab", "bio", ("renamed",), former=("Hedge Genetics Lab",)),
    "long_name": L("Interdisciplinary Laboratory for Neighborhoods, Markets and Mutual Aid", "soc",
                   ("long",), ("econ",), "Interdisciplinary Lab for Neighborhoods, Markets and Mutual Aid"),
    "neuro_1": L("Tidepool Circuits Lab", "neuro", ("n1",), ("ai",), undergrads="open"),
    "neuro_2": L("Vale Memory Lab", "neuro", ("n2",), undergrads="has", works_on=None),
    "neuro_3": L("Tarn Sleep Lab", "neuro", ("n3",), undergrads="–",
                 other=("Dormouse Laboratory", "Night, Rest & Memory Group")),
    "neuro_4": L("Brandt-Ilk Lab", "neuro", ("n4",), site=False),
    "neuro_5": L("Achterberg Lab", "neuro", ("n5",)),
    "neuro_6": L("Finch-Adeyemi Lab", "neuro", ("n6",)),
    "chem": L("Kestrel Catalysis Lab", "chem", ("chem",), ("eng",)),
    "quantum": L("Sable Quantum Devices Group", "eng", ("quantum",), ("phys",), undergrads="open",
                 members=(("staff", "staff"),)),
}  # fmt: skip


@cache
def _items() -> dict[str, Opportunity]:
    out = {}
    for handle, p in _PEOPLE.items():
        item = person(
            p.name,
            (p.dept or "none").split()[0].lower(),
            0.2 + (p.fit or 0) / 10,
            departments=(p.dept,) if p.dept else (),
            works=(f"An invented paper by {p.name}",) if p.works_on else (),
        )
        out[handle] = replace(item, faculty_status=p.status, research_active=p.active)
    return out


PEOPLE = {handle: item.id for handle, item in _items().items()}
LABS = {
    handle: lab_id(v.org, v.name, PEOPLE[v.leaders[0]] if v.leaders else None)
    for handle, v in _LABS.items()
}


def _art(kind: str | None, who: str) -> dict[str, str] | None:
    if kind is None:
        return None
    return {"kind": kind, "evidence": f"{who} writes software for it", "url": _page(who)}


def _page(name: str) -> str:
    return "https://" + "".join(c for c in name.lower() if c.isalnum()) + ".example.edu/"


def _what(name: str) -> tuple[str | None, bool]:
    kind, lab = lab_kind(name)
    return kind, lab is False


def _lab(handle: str, v: L) -> dict[str, Any]:
    url = _page(v.name + (v.leaders[0] if v.leaders else ""))
    said = None
    if v.undergrads is not None:
        quote = None if v.undergrads == "–" else f"Undergraduates at {v.name}: {v.undergrads}."
        said = {"code": v.undergrads, "quote": quote, "url": quote and url, "checked": READ}
        said |= {"own": True} if quote else {}
    units = v.units or tuple(dict.fromkeys(_PEOPLE[p].dept for p in v.leaders))
    return {
        "id": LABS[handle],
        "former_ids": [lab_id(v.org, old, PEOPLE[v.leaders[0]]) for old in v.former],
        "name": v.name,
        "short": v.short or v.name,
        "other_names": list(v.other),
        **dict(zip(("kind", "program"), _what(v.name), strict=True)),
        "url": url if v.site else None,
        "org": v.org,
        "joint": list(v.joint),
        "units": list(units),
        "field_main": v.field,
        "field_others": list(v.also),
        "field_source": "directory",
        "works_on": v.works_on,
        "line": v.line,
        "leaders": [PEOPLE[p] for p in v.leaders],
        "members": [
            {"id": PEOPLE.get(who), "name": _PEOPLE[who].name if who in _PEOPLE else who, "role": r}
            for who, r in v.members
        ],
        "recent": [{"date": d, "what": w, "url": url} for d, w in v.recent],
        "checked_facts": {"recent": READ} if v.recent or v.undergrads else {},
        "undergrads": said,
        "how_to_join": v.join and {"quote": v.join, "url": url, "checked": READ, "own": True},
        "art_software": _art(v.art, v.name),
        "sources": [url if v.site else "https://directory.example.edu/labs"],
        "checked": READ,
    }


def _facts(handle: str, p: P, labs: list[dict[str, Any]]) -> dict[str, Any]:
    me = PEOPLE[handle]
    ties = [{"id": lab["id"], "role": "leader"} for lab in labs if me in lab["leaders"]]
    ties += [
        {"id": lab["id"], "role": m["role"]}
        for lab in labs
        for m in lab["members"]
        if m["id"] == me
    ]
    return {
        "field_main": p.field,
        "field_others": list(p.also),
        "field_source": "directory" if p.field else None,
        "org": p.org,
        "joint": list(p.joint),
        "post_confirmed": p.post_page is None,
        "post_page": p.post_page,
        "labs": ties,
        "works_on": p.works_on,
        "recent": [],
        "checked_facts": {},
        "art_software": _art(p.art, p.name),
        "ai_use": {"role": "builds", "evidence": "trains models", "judged_by": "a model"}
        if p.field == "ai"
        else None,
        "leave": {"text": "on leave 2026-27", "until": "2027-06-30"} if p.leave else None,
        "evidence": p.fit and {"fit": p.fit, "why": f"{p.name}'s invented thread", "signals": {}},
    }


@cache
def _payload() -> dict[str, Any]:
    items = [*_items().values(), *demo_programs()]
    out = build_payload(items, coverage=[], failed=[], needs_check=[], warnings=[], now=NOW)
    fields = load_fields()
    labs = [_lab(handle, v) for handle, v in _LABS.items()]
    by_id = {i["id"]: i for i in out["items"]}
    for handle, p in _PEOPLE.items():
        by_id[PEOPLE[handle]].update(_facts(handle, p, labs))
    out.update(
        research_schema=SCHEMA,
        home=fields.home,
        partners=list(fields.partners),
        fields=[
            {"id": f.id, "name": f.name, "short": f.short, "said": f.said} for f in fields.fields
        ],
        field_aliases={name: list(ids) for name, ids in fields.old.items()},
        labs=labs,
        lab_coverage={
            "read": 41,
            "unread": [
                {
                    "name": "Center for Imaginary Studies",
                    "url": "https://imaginary.example.edu/people",
                    "why": "the page needs a sign-in",
                }
            ],
            "checked": READ,
        },
    )
    return out


def payload() -> dict[str, Any]:
    """A fresh copy, so a test may change it."""
    return deepcopy(_payload())


def write_research(out: Path, data: dict[str, Any] | None = None) -> Path:
    """The site with the invented world in it; returns its index.html."""
    index = write_site(
        [], coverage=[], failed=[], needs_check=[], warnings=[], out_dir=out, now=NOW
    )
    data = data or payload()
    (out / "data.json").write_text(json.dumps(data), encoding="utf-8")
    (out / "data.js").write_text(data_js(data), encoding="utf-8")
    return index


def state() -> dict[str, Any]:
    """Saved marks from before labs were records: four starred people (the leader of a lab, one of
    two leaders, a member, somebody with no lab), one not doing, one emailed, one note."""
    at = "2026-12-10T15:00:00Z"
    star = {"star": True, "star_at": at}
    return {
        "version": 2,
        "items": {
            PEOPLE["solo"]: {**star, "level": "emailed", "dates": {"emailed": at}},
            PEOPLE["duo_b"]: dict(star),
            PEOPLE["member"]: {**star, "note": "An invented note."},
            PEOPLE["nolab"]: dict(star),
            PEOPLE["more07"]: {"nfm": True, "nfm_at": at},
        },
        "manual": [],
    }


if __name__ == "__main__":
    print(write_research(Path(sys.argv[1])))
