"""Labs as records of their own, laid over the saved people (``atelier.directory``,
``atelier.lab_records``; ledger D001, D002, D008, D012, D043, D045, D179). Everybody is invented."""

import json
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.directory import (
    Directory,
    DirectoryError,
    filler_left,
    load_directory,
    load_previous,
    research,
    shared_pages,
)
from atelier.directory_import import Row
from atelier.enrich.labs_file import LabRow, Labs
from atelier.fields import load_fields
from atelier.lab_records import is_lab_record, named_in
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_NAMED_ON_PAGE,
    LAB_VERIFIED,
    Contacts,
    LabCrawl,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    make_opportunity,
)
from atelier.people_dedupe import fold_known
from atelier.research_contract import lab_id, problems
from atelier.site import build_payload

F = load_fields()
TODAY = date(2026, 12, 20)
DAY = TODAY.isoformat()
CS = "Computer Science"


def who(name: str, dept: str = CS, **over: Any) -> Opportunity:
    slug = "".join(c for c in name.lower() if c.isalnum())
    page = f"https://{(dept or 'www').split()[0].lower()}.uchicago.edu/people/{slug}"
    base = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        id=slug,
        contact_name=name,
        contact_url=page,
        source_urls=(page,),
        origin="directory",
    )
    units = (dept,) if dept else ()
    base = replace(base, departments=units, sources=units, in_directory=True, faculty_status="core")
    return replace(base, **over)


def record(title: str, *, url: str | None = None, **over: Any) -> Opportunity:
    """A saved "person" that is a lab, as a model read it off a listing."""
    listing = "https://pathology.uchicago.edu/research"
    base = make_opportunity(
        type=OppType.LAB,
        title=title,
        today=TODAY,
        id=title[:9],
        source_urls=(listing,),
        origin="ai",
    )
    base = replace(base, sources=("Pathology",), faculty_status="core")
    return replace(base, contacts=Contacts(lab_url=url) if url else None, **over)


def lab(name: str, *leaders: str, **over: Any) -> Row:
    slug = "".join(c for c in name.lower() if c.isalnum())
    row: Row = {
        "name": name,
        "org": "UChicago",
        "url": f"https://{slug}.example.org/",
        "kind": None,
        "units": [CS],
        "fields": ["ai"],
        "field_source": "directory",
        "works_on": "How tides behave.",
        "leaders": [{"name": n, "role": "leader"} for n in leaders],
        "members": [],
        "recent": [],
        "undergrads": None,
        "how_to_join": None,
        "art_software": None,
        "sources": ["https://cs.uchicago.edu/labs"],
        "checked": DAY,
        "aka": [],
        "parts": ["a"],
    }
    return row | over


def entry(name: str, *units: str, **over: Any) -> Row:
    row: Row = {
        "name": name,
        "org": "UChicago",
        "joint": [],
        "post": True,
        "elsewhere": False,
        "status": "active",
        "units": list(units) or [CS],
        "fields": ["cs"],
        "field_source": "directory",
        "works_on": "Tides.",
        "art_software": None,
        "page": "https://cs.uchicago.edu/p",
        "pages": [],
        "ids": [],
    }
    return row | over


Out = tuple[list[Opportunity], Directory]


def run(
    tmp_path: Path,
    items: list[Opportunity],
    labs: list[Row] | None = None,
    people: list[Row] | None = None,
    hand: Labs | None = None,
    previous: Any = (),
    warnings: list[str] | None = None,
) -> Out:
    path = tmp_path / "directory.json"
    raw = {"schema": 1, "coverage": None, "labs": labs or [], "people": people or []}
    path.write_text(json.dumps(raw))
    found = research(
        path, items, hand or {}, F, previous=previous, warnings=[] if warnings is None else warnings
    )
    held(found)
    return found


def held(found: Out) -> dict[str, Any]:
    """Whatever goes in, the payload holds the frozen contract."""
    payload = build_payload(
        found[0],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=datetime(2026, 12, 20),
        directory=found[1],
    )
    assert problems(payload) == []
    return payload


def named(found: Out) -> dict[str, Any]:
    return {x["name"]: x for x in found[1].labs}


# ---- D001, D002, D179: a lab and its professor are never two people ----------------------------


def test_D001_a_record_that_is_a_lab_folds_into_the_professor_who_leads_it(tmp_path: Path) -> None:
    solo = who("Wren Halloway")
    twin = record(
        "Lantern Language (LAN) Lab",
        url="https://lantern.example.org/",
        former_ids=("older",),
        faculty_status="unverified",
        last_checked=date(2027, 1, 1),
    )
    found = run(
        tmp_path,
        [solo, twin],
        [lab("Lantern Language (LAN) Lab", "Wren Halloway", url="https://lantern.example.org")],
    )
    (person,) = found[0]
    assert (person.id, person.title, person.faculty_status) == (solo.id, "Wren Halloway", "core")
    assert person.departments == (CS,) and person.sources == (CS,)
    # stars, notes, statuses and old ids follow the ids
    assert person.merged_ids == (twin.id, "older")
    (one,) = found[1].labs
    assert one["leaders"] == [solo.id] and one["short"] == "LAN Lab"
    assert found[1].people[solo.id]["labs"] == [{"id": one["id"], "role": "leader"}]


@pytest.mark.parametrize(
    ("title", "reads"),
    [
        ("Azra Quill lab (Laboratory for Tides)", "Azra Quill"),
        ("Azra Quill, Molecular Tides", "Azra Quill"),
        ("Quill Lab (Azra Quill, PhD) \u2013 Tides", "Azra Quill"),
        ("Azra Quill research program", "Azra Quill"),
        ("Quill Theory Group \u2013 Azra Quill", "Azra Quill"),
        ("Tide Biology Research", None),
        ("Quill Laboratory", None),
        ("Lantern Language Lab", None),  # looks like a name, and is none
        ("Azra Quill Laboratory", None),  # or is one: somebody else must know her
    ],
)
def test_a_lab_record_names_its_leader(title: str, reads: str | None) -> None:
    got = named_in(title)
    assert (got[0].display if got and got[1] else None) == reads
    assert is_lab_record(record(title))


def test_people_and_programs_are_no_lab_records() -> None:
    assert not is_lab_record(who("Azra Quill"))
    assert not is_lab_record(replace(record("Tide Lab"), contact_name="Azra Quill"))
    assert not is_lab_record(replace(record("Fen AI"), origin="openalex"))
    assert not is_lab_record(replace(record("Tide Lab"), type=OppType.EVENT))
    assert not is_lab_record(record("Azra Quill"))


def test_D001_a_lab_record_whose_leader_is_not_listed_becomes_that_person(tmp_path: Path) -> None:
    alone = record("Azra Quill lab", url="https://quill.example.org/")
    second = replace(record("Quill Lab (Azra Quill)"), id="second")
    out, found = run(tmp_path, [alone, second])
    (person,) = out
    assert (person.id, person.title, person.contact_name) == (alone.id, "Azra Quill", "Azra Quill")
    assert person.merged_ids == ("second",)
    (one,) = found.labs
    assert one["name"] == "Azra Quill lab" and one["leaders"] == [alone.id]


def test_D001_a_lab_nobody_is_known_to_lead_keeps_the_records_id(tmp_path: Path) -> None:
    pair = lab("Tide Pair Lab", "Wren Halloway", "Ilse Varnhagen")
    records = [
        record("Tide Pair Lab"),
        record("Dune Group", url="https://dune.example.org/", merged_ids=("m",)),
        record("Shore Group (Northwestern University)"),
        replace(record("Loose Lab"), source_urls=()),
    ]
    out, found = run(tmp_path, [who("Wren Halloway"), who("Ilse Varnhagen"), *records], [pair])
    assert [i.title for i in out] == ["Wren Halloway", "Ilse Varnhagen"]
    by = {x["name"]: x for x in found.labs}
    assert set(by) == {"Tide Pair Lab", "Dune Group"}
    assert by["Tide Pair Lab"]["former_ids"] == ["Tide Pair"]
    assert (
        by["Dune Group"]["former_ids"] == ["Dune Grou", "m"] and by["Dune Group"]["leaders"] == []
    )


def test_a_record_with_somebodys_lab_link_is_their_lab(tmp_path: Path) -> None:
    site = "https://tides.example.org/"
    solo = who("Wren Halloway", contacts=Contacts(lab_url=site, lab_status=LAB_FROM_PAGE))
    profile = replace(record("Machine Tide Group"), profile=profile_with(site))
    out, _ = run(tmp_path, [solo, profile])
    assert [i.merged_ids for i in out] == [("Machine T",)]


def test_a_common_name_in_a_lab_record_never_makes_a_second_person(tmp_path: Path) -> None:
    """The first version read "Juniper Chen lab", found the name too common to be sure, and listed him
    twice."""
    people = [who("Juniper Chen"), who("Juniper Chen", "Statistics", id="other")]
    out, found = run(tmp_path, [*people, record("Juniper Chen lab")])
    assert [i.id for i in out] == ["juniperchen", "other"]
    assert [x["leaders"] for x in found.labs] == [[]]
    # the directory, which lists everybody, has one Juniper Chen: it is him
    out, _ = run(
        tmp_path, [who("Juniper Chen"), record("Juniper Chen lab")], people=[entry("Juniper Chen")]
    )
    assert [(i.id, i.merged_ids) for i in out] == [("juniperchen", ("Juniper C",))]


# ---- D043: nobody twice ------------------------------------------------------------------------


def test_D043_two_rows_the_directory_knows_as_one_person_are_one(tmp_path: Path) -> None:
    a, b = who("Juniper Chen"), who("Juniper Chen", "Statistics", id="b")
    out, _ = run(tmp_path, [a, b], people=[entry("Juniper Chen", CS, "Department of Statistics")])
    (one,) = out
    assert one.departments == (CS, "Statistics") and one.merged_ids == ("b",)


def test_D043_a_grant_under_a_common_name_is_left_apart(tmp_path: Path) -> None:
    grant = who("Juniper Chen", "Pediatrics", id="g", in_directory=False)
    out, _ = run(tmp_path, [who("Juniper Chen"), grant], people=[entry("Juniper Chen")])
    assert len(out) == 2
    # an uncommon one with a single entry is the same professor
    paper = who("Ilse Varnhagen", "", id="p", in_directory=False)
    out, _ = run(tmp_path, [who("Ilse Varnhagen"), paper], people=[entry("Ilse Varnhagen")])
    assert len(out) == 1


def test_D043_two_who_lead_one_verified_lab_under_one_name_are_one(tmp_path: Path) -> None:
    a, b = who("Ilse Varnhagen"), who("Ilse Varnhagen", "Physics", id="b")
    hand = {i: (row("Tide Lab"),) for i in (a.id, "b")}
    out, found = run(tmp_path, [a, b, who("Bo Rennick")], hand=hand | {"borennick": ()})
    assert [i.title for i in out] == ["Ilse Varnhagen", "Bo Rennick"]
    assert [x["leaders"] for x in found.labs] == [[a.id]]


def test_fold_known_keeps_two_people_apart_and_the_directory_row_first() -> None:
    a = who("Azra Quill", contact_email="azra@uchicago.edu")
    b = who("Azra Quill", "Law", id="b", contact_email="quill@uchicago.edu")
    assert fold_known([a, b], [[a.id, "b"], [a.id, "gone"]]) == [a, b]
    c = who("Azra R. Quill", id="c")
    d = who("Azra S. Quill", "Law", id="d")
    assert fold_known([c, d], [["c", "d"]]) == [c, d]
    paper = who("Azra Quill", "", id="p", in_directory=False)
    assert [i.id for i in fold_known([paper, a], [["p", a.id]])] == [a.id]


def test_the_better_evidenced_one_liner_and_lab_name_survive_a_fold() -> None:
    site = "https://quill.example.org/"
    line = {"one_liner": "Studies tides.", "one_liner_key": "k", "one_liner_model": "m"}
    full = replace(profile_with(site), summary="A long account of the work on tides.")
    a = who("Azra Quill", profile=full, contacts=Contacts(lab_url=site))
    b = who("Azra Quill", "Law", id="b", contacts=Contacts(lab_url=site[:-1], lab_name="Quill Lab"))
    b = replace(b, profile=replace(profile_with(site), **line))
    (one,) = fold_known([a, b], [[a.id, "b"]])
    assert one.contacts is not None and one.contacts.lab_name == "Quill Lab"
    assert one.profile is not None and one.profile.summary == full.summary
    assert (one.profile.one_liner, one.profile.one_liner_model) == ("Studies tides.", "m")
    # nobody has a checked line: nothing is made up; the fuller record's own line stays
    (one,) = fold_known([a, replace(b, profile=profile_with(site))], [[a.id, "b"]])
    assert one.profile is not None and one.profile.one_liner is None
    mine = replace(a, profile=replace(full, one_liner="Maps tides.", one_liner_key="k2"))
    (one,) = fold_known([mine, b], [[a.id, "b"]])
    assert one.profile is not None and one.profile.one_liner == "Maps tides."


def test_a_dismissed_lab_record_never_hides_the_professor(tmp_path: Path) -> None:
    gone = replace(record("Azra Quill lab"), status=Status.DISMISSED)
    out, _ = run(tmp_path, [who("Azra Quill"), gone])
    assert [i.status for i in out] == [Status.ACTIVE]


# ---- where labs come from ----------------------------------------------------------------------


def row(
    name: str,
    url: str | None = None,
    role: str = "leader",
    evidence: str = "https://cs.uchicago.edu/t",
) -> LabRow:
    return LabRow(name, url, role, evidence, date(2026, 12, 22))


def test_a_verified_row_wins_over_the_directory(tmp_path: Path) -> None:
    ann, bo, cy = who("Anwen Quill"), who("Bo Rennick"), who("Cy Dunn", former_ids=("cyold",))
    rows = [
        lab(
            "The Tide Laboratory",
            "Bo Rennick",
            members=[{"name": "Anwen Quill", "role": "member", "pages": []}],
        )
    ]
    hand: Labs = {
        ann.id: (row("Tide Lab", "https://tides.example.org/"),),
        bo.id: (row("Tide Lab", role="staff"),),
        "cyold": (row("Tide Lab", role="affiliate"),),
        "nobody": (row("Tide Lab"),),
    }
    _, found = run(tmp_path, [ann, bo, cy], rows, hand=hand)
    (one,) = found.labs
    assert (one["name"], one["url"]) == ("Tide Lab", "https://tides.example.org/")
    assert one["leaders"] == [ann.id] and one["checked"] == "2026-12-22"
    assert [(m["id"], m["role"]) for m in one["members"]] == [
        (bo.id, "staff"),
        (cy.id, "affiliate"),
    ]
    assert one["sources"][-1] == "https://cs.uchicago.edu/t"


def test_D012_a_verified_lab_stands_where_its_name_or_page_says(tmp_path: Path) -> None:
    names = ["Anwen Quill", "Bo Rennick", "Cy Dunn", "Di Marsh", "Ed Fenn", "Fi Gray"]
    people = [who(n) for n in names]
    a, b, c, d, e, f = (p.id for p in people)
    hand: Labs = {
        a: (row("Tide Group, Materials Division, Argonne"),),
        b: (row("Shore Lab, Harvard"),),
        c: (row("Dune Lab (University of Tidewater)"),),
        d: (row("Reef Lab", "https://reef.tidewater.edu/"),),
        e: (row("Moor Lab", "https://moor.fnal.gov/"),),
        f: (row("Fen Lab", evidence="https://ttic.edu/fen"),),
    }
    _, found = run(tmp_path, people, hand=hand)
    assert {(x["name"], x["org"]) for x in found.labs} == {
        ("Tide Group, Materials Division", "Argonne"),
        ("Moor Lab", "Fermilab"),
        ("Fen Lab", "TTIC"),
    }


def test_a_verified_name_never_takes_another_labs_site(tmp_path: Path) -> None:
    """A lab elsewhere had the name of a center here, and the center's row turned into it."""
    hand: Labs = {"anwenquill": (row("Tide Center", "https://tide.tidewater.edu/"),)}
    _, found = run(
        tmp_path,
        [who("Anwen Quill"), who("Bo Rennick")],
        [lab("Tide Center", "Bo Rennick")],
        hand=hand,
    )
    assert [(x["url"], x["leaders"]) for x in found.labs] == [
        ("https://tidecenter.example.org/", ["borennick"])
    ]


def crawl(url: str, check: str = "verified", signal: str = "none found", **over: Any) -> LabCrawl:
    return LabCrawl(url, TODAY, "ok", signal, lab_check=check, pages=2, **over)


def own(url: str, name: str | None = None, status: str = LAB_FROM_PAGE, **over: Any) -> Contacts:
    return Contacts(
        lab_url=url, lab_status=status, lab_name=name, page_url="https://cs.uchicago.edu/p", **over
    )


def test_labs_already_read_are_listed_without_the_file(tmp_path: Path) -> None:
    site = "https://tides.uchicago.edu/"
    people = [
        who("Anwen Quill", contacts=own(site, "Tide Lab | University of Chicago"), lab_crawl=crawl(site)),
        who("Bo Rennick", contacts=own(site), lab_crawl=crawl(site, "pi_lab")),
        who("Cy Dunn", contacts=own("https://cy.example.org/", "Cy Dunn")),  # a page title, no lab
        who("Di Marsh", contacts=own("https://di.example.org/", "Marsh Lab is actively recruiting")),
        who("Ed Fenn", contacts=own("https://ed.example.org/", "Fenn Lab", LAB_NAMED_ON_PAGE)),
        who("Fi Gray", lab_crawl=crawl("https://fi.example.org/", "mismatch", lab_name="Gray Lab")),
        who("Gus Hale", "TTIC", contacts=own("https://gus.example.org/", "Hale Group")),
        who("Hal Iver", contacts=own("https://cs.uchicago.edu/people/hal", "Iver Lab")),
        who("Ida Jute", contacts=own("https://jute.tidewater.edu/", "Jute Lab")),
        who("Kit Lane", contacts=own("https://kit.example.org/", "Lane Lab"), faculty_status="trainee"),
        who("Lou Fosk", contacts=own("https://lou.example.org/", "Reef Lab, Harvard", LAB_VERIFIED,
                                     lab_name_status=LAB_VERIFIED)),
        make_opportunity(type=OppType.EVENT, title="A talk", today=TODAY),
    ]  # fmt: skip
    found = load_directory(tmp_path / "none.json", people, {}, F, warnings=[])
    held((people, found))
    assert found.coverage is None
    assert {(x["name"], x["org"], tuple(x["leaders"])) for x in found.labs} == {
        ("Tide Lab", "UChicago", ("anwenquill",)),
        ("Hale Group", "TTIC", ("gushale",)),
    }
    tide = next(x for x in found.labs if x["name"] == "Tide Lab")
    assert [(m["id"], m["role"]) for m in tide["members"]] == [("borennick", "member")]
    assert (tide["field_main"], tide["field_source"], tide["units"]) == ("cs", "department", [CS])


def test_a_collected_name_two_labs_have_is_nobodys(tmp_path: Path) -> None:
    rows = [lab("Tarwyk Lab", "Corwin Tarwyk"), lab("Tarwyk Lab", "Delphine Tarwyk", url=None)]
    guest = who("Bo Rennick", contacts=own("https://m.example.org/", "Tarwyk Lab"))
    _, found = run(tmp_path, [who("Corwin Tarwyk"), who("Delphine Tarwyk"), guest], rows)
    assert found.people["borennick"]["labs"] == [] and len(found.labs) == 2


def test_D008_a_page_many_people_link_is_nobodys_lab(tmp_path: Path) -> None:
    home = "https://humanities.uchicago.edu"
    names = ("Anwen Quill", "Bo Rennick", "Cy Dunn", "Di Marsh")
    shared = [
        who(
            n,
            "Classics",
            contacts=own(home),
            profile=profile_with(home),
            lab_crawl=crawl(home, "unverified"),
        )
        for n in names
    ]
    assert shared_pages(shared) == {"humanities.uchicago.edu"}
    assert (
        shared_pages([*shared[:3], make_opportunity(type=OppType.EVENT, title="x", today=TODAY)])
        == frozenset()
    )
    out, found = run(tmp_path, shared, [lab("Clio Lab", url=home), lab("Tide Lab")])
    for person in out:
        assert person.contacts is not None and person.contacts.lab_url is None
        assert (
            person.profile is not None
            and person.profile.lab_url is None
            and person.lab_crawl is None
        )
    assert [x["name"] for x in found.labs] == ["Tide Lab"]
    # a lab's own site is shared by its members too, but somebody is known to lead it
    led = [replace(shared[0], lab_crawl=crawl(home)), *shared[1:]]
    assert shared_pages(led) == frozenset()
    hand = own(home, "Tide Lab", LAB_VERIFIED, lab_name_status=LAB_VERIFIED)
    assert shared_pages([replace(shared[0], contacts=hand), *shared[1:]]) == frozenset()


def profile_with(url: str) -> LabProfile:
    return LabProfile(url, None, None, None, (), None, None, "not_mentioned", None, None, TODAY)


# ---- what a lab says ---------------------------------------------------------------------------


def test_people_the_page_names_have_ids_when_atlr_knows_them(tmp_path: Path) -> None:
    rows = [
        lab(
            "Tide Lab",
            "Anwen Quill",
            "Nora Unknown",
            "Anwen Quill",
            leaders=[
                {"name": "Anwen Quill", "role": "leader"},
                {"name": "Nora Unknown", "role": "leader"},
                {"name": "Bo Rennick", "role": "staff"},
            ],
            members=[
                {"name": "Anwen Quill", "role": "member", "pages": []},
                {
                    "name": "Cy Dunn",
                    "role": "affiliate",
                    "pages": ["cs.uchicago.edu/people/cydunn"],
                },
                {"name": "A Student", "role": "member", "pages": []},
                {"name": "A Student", "role": "member", "pages": []},
            ],
        ),
        lab("Shore Lab", "Cy Dunn"),
    ]
    _, found = run(tmp_path, [who("Anwen Quill"), who("Bo Rennick"), who("Cy Dunn")], rows)
    tide, shore = found.labs
    assert tide["leaders"] == ["anwenquill"]
    assert [(m["id"], m["name"], m["role"]) for m in tide["members"]] == [
        (None, "Nora Unknown", "leader"),
        ("borennick", "Bo Rennick", "staff"),
        ("cydunn", "Cy Dunn", "affiliate"),
        (None, "A Student", "member"),
    ]
    # the lab somebody leads comes before the ones they only belong to
    assert [t["id"] for t in found.people["cydunn"]["labs"]] == [shore["id"], tide["id"]]


def test_a_labs_own_facts_and_the_two_ways_of_not_knowing(tmp_path: Path) -> None:
    ug = {
        "code": "open",
        "quote": "We welcome undergraduates.",
        "url": "https://t.example.org/",
        "checked": DAY,
    }
    recent = [
        {"date": d, "what": "A paper", "url": "https://t.example.org/"}
        for d in ("2026-11-04", "2020-01-01")
    ]
    signals = {
        "Bo Rennick": ("has undergrads", "Bo Fenn, undergraduate"),
        "Cy Dunn": ("none found", None),
        "Di Marsh": ("unread", None),
    }
    people = [who("Anwen Quill")]
    rows = [
        lab(
            "Tide Lab",
            "Anwen Quill",
            undergrads=ug,
            recent=recent,
            kind="Studio",
            joint=["TTIC", "UChicago"],
        )
    ]
    for name, (signal, quote) in signals.items():
        mine = lab(f"{name.split()[1]} Lab", name)
        rows.append(mine)
        people.append(who(name, lab_crawl=crawl(mine["url"], signal=signal, evidence=quote)))
    people.append(who("Ed Fenn", lab_crawl=crawl("https://elsewhere.example.org/")))
    rows.append(lab("Fenn Lab", "Ed Fenn"))
    by = named(run(tmp_path, people, rows))
    assert by["Tide Lab"]["undergrads"] == ug | {"own": True} and by["Tide Lab"]["joint"] == [
        "TTIC"
    ]
    assert [e["date"] for e in by["Tide Lab"]["recent"]] == ["2026-11-04"]  # two years at most
    assert by["Tide Lab"]["checked_facts"] == {"recent": DAY}
    assert by["Rennick Lab"]["undergrads"]["code"] == "has"
    assert by["Rennick Lab"]["undergrads"]["url"] == by["Rennick Lab"]["url"]
    assert by["Dunn Lab"]["undergrads"] == {"code": "–", "quote": None, "url": None, "checked": DAY}
    assert by["Marsh Lab"]["undergrads"] is None and by["Fenn Lab"]["undergrads"] is None


def test_a_labs_field_is_its_own_then_its_units_then_its_leaders(tmp_path: Path) -> None:
    people = [who("Anwen Quill"), who("Tobiah Quist", "Athletics")]
    rows = [
        lab("A Lab", "Anwen Quill", fields=["art", "ai"], field_source="hand"),
        lab("B Lab", "Anwen Quill", fields=[], units=["Chemistry"]),
        lab("C Lab", "Tobiah Quist", "Anwen Quill", fields=[], units=[]),
        lab("D Lab", fields=[], units=[]),
    ]
    by = named(run(tmp_path, people, rows, [entry("Anwen Quill", fields=["econ", "law"])]))
    got = {n: (x["field_main"], x["field_others"], x["field_source"]) for n, x in by.items()}
    assert got == {
        "A Lab": ("art", ["ai"], "hand"),
        "B Lab": ("chem", [], "department"),
        "C Lab": ("econ", ["law"], "directory"),
        "D Lab": (None, [], None),
    }
    assert by["C Lab"]["units"] == ["Athletics", CS]


def test_a_bare_name_is_a_lab_only_as_a_professors_work_in_a_field_with_labs(
    tmp_path: Path,
) -> None:
    """Addendum 10 of 2026-12-22: "labs" means labs. Neither the name nor a reader says what these are."""
    people = [who("Anwen Quill")]
    rows = [
        lab("Tidework", "Anwen Quill"),
        lab("Tideplay", "Anwen Quill", fields=["film"]),  # a project, in a field that has no labs
        lab("Tidehouse", "Anwen Quill", org="TTIC"),  # at a partner
        lab("Tidefall"),  # nobody leads it
        lab("Tidebook", "Anwen Quill", kind="journal"),
        lab("Tidelight Impact Lab", kind="center"),  # it calls itself one
    ]
    by = named(run(tmp_path, people, rows))
    assert {n for n, x in by.items() if not x["program"]} == {"Tidework", "Tidelight Impact Lab"}
    assert by["Tidebook"]["kind"] == "journal" and by["Tidework"]["kind"] is None


# ---- ids ---------------------------------------------------------------------------------------


def test_two_labs_with_one_id_stop_the_load(tmp_path: Path) -> None:
    """Turned round on 2026-12-22: one of the two without an address is the same lab (below); two
    addresses contradict each other."""
    rows = [
        lab("Tide Lab", "Anwen Quill"),
        lab("Tide Lab", "Anwen Quill", url="https://b.example.org/"),
    ]
    with pytest.raises(DirectoryError, match="two labs have one id: 'Tide Lab'"):
        run(tmp_path, [who("Anwen Quill")], rows)


def test_a_renamed_lab_or_a_new_leader_keeps_the_old_id(tmp_path: Path) -> None:
    people = [who("Anwen Quill"), who("Bo Rennick")]
    before = [
        lab("Tide Lab", "Anwen Quill"),
        lab("Shore Lab", "Anwen Quill", url=None),
        lab("Dune Lab", "Anwen Quill"),
        lab("Gone Lab", "Anwen Quill"),
        lab("Reef Lab", "Anwen Quill", url=None),
    ]
    old = run(tmp_path, people, before)[1].labs
    old[0]["former_ids"].append("lab:older")
    old[2]["former_ids"].append("lab:dune")
    after = [
        lab("Tides Lab", "Anwen Quill", url="https://tidelab.example.org/"),  # found by its site
        lab("Shore Lab", "Bo Rennick", url=None),  # by its name
        lab("Dune Lab", "Anwen Quill"),  # the same
        lab("Reef Lab", "Anwen Quill", "Bo Rennick", org="TTIC"),  # another place: another lab
    ]
    by = named(run(tmp_path, people, after, previous=old))
    assert by["Tides Lab"]["former_ids"] == [old[0]["id"], "lab:older"]
    assert by["Shore Lab"]["former_ids"] == [old[1]["id"]]
    assert by["Dune Lab"]["former_ids"] == ["lab:dune"]
    assert by["Reef Lab"]["former_ids"] == []
    assert by["Dune Lab"]["id"] == lab_id("UChicago", "Dune Lab", "anwenquill")


def test_the_labs_of_the_last_build_are_read_back(tmp_path: Path) -> None:
    path = tmp_path / "labs.json"
    assert load_previous(path) == []
    path.write_text(json.dumps({"labs": [{"id": "lab:a", "former_ids": ["x"]}]}))
    assert load_previous(path) == [{"id": "lab:a", "former_ids": ["x"]}]
    path.write_text('{"labs": [{"id": 1}]}')
    assert load_previous(path) == []


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("{", "cannot be read"),
        ("[]", "not a directory of schema 1"),
        ('{"schema": 2}', "not a directory of schema 1"),
        ('{"schema": 1, "labs": []}', "needs lists of labs and people"),
    ],
)
def test_a_file_that_cannot_be_used_says_why(tmp_path: Path, text: str, says: str) -> None:
    path = tmp_path / "directory.json"
    path.write_text(text)
    with pytest.raises(DirectoryError, match=says):
        load_directory(path, [], {}, F, warnings=[])


def test_a_bad_row_is_left_out_with_a_warning(tmp_path: Path) -> None:
    warnings: list[str] = []
    bad = lab("Tide Lab", sources=[])
    short = lab("Shore Lab")
    del short["aka"]
    found = run(tmp_path, [who("Anwen Quill")], [bad, short, lab("Dune Lab")], warnings=warnings)
    assert [x["name"] for x in found[1].labs] == ["Dune Lab"]
    assert warnings == [
        "directory.json: lab 'Tide Lab' left out: ValueError: no source",
        "directory.json: lab 'Shore Lab' left out: KeyError: 'aka'",
    ]


# ---- D045: who is offered ----------------------------------------------------------------------


def test_D045_nobody_unverified_passes_for_faculty(tmp_path: Path) -> None:
    listing = "https://surgery.uchicago.edu/research"
    read = who(
        "Anwen Quill", in_directory=False, origin="ai", contact_url=None, source_urls=(listing,)
    )
    read = replace(read, departments=())
    guess = who(
        "Bo Rennick", "", in_directory=False, origin="openalex", faculty_check="affiliation"
    )
    guess = replace(guess, departments=(), faculty_status="unverified")
    cases = {"emeritus": "emeritus", "visiting": "visiting", "left": "moved", "active": "core"}
    more = [who(f"Cy {s.title()}") for s in cases]
    rows = [
        entry(f"Cy {s.title()}", status=s, post=s != "left", elsewhere=s == "left") for s in cases
    ]
    out, found = run(tmp_path, [read, guess, *more], people=rows)
    status = {i.title: i.faculty_status for i in out}
    assert status == {"Anwen Quill": "unverified", "Bo Rennick": "unverified"} | {
        f"Cy {s.title()}": want for s, want in cases.items()
    }
    ann = found.people["anwenquill"]
    assert (ann["post_confirmed"], ann["post_page"]) == (False, listing)
    assert out[0].faculty_note == f"unverified: no post found, only named on {listing}"
    # their title was read on their unit's own list: they are faculty, and the mark goes
    out, _ = run(tmp_path, [read, guess], people=[entry("Anwen Quill"), entry("Bo Rennick")])
    assert [(i.faculty_status, i.faculty_note) for i in out] == [("core", None), ("core", None)]
    # a status somebody already has for a reason stays
    out, _ = run(
        tmp_path, [who("Di Marsh", id="d")], people=[entry("Di Marsh", post=False, org=None)]
    )
    assert out[0].faculty_status == "core"


def test_an_entry_two_people_could_be_is_nobodys(tmp_path: Path) -> None:
    people = [who("Juniper Chen"), who("Juniper Chen", "Law", id="b"), who("Anwen Quill")]
    rows = [entry(n, d) for n in ("Juniper Chen", "Anwen Quill") for d in ("Music", "Dance")]
    _, found = run(tmp_path, people, people=rows)
    assert {f["works_on"] for f in found.people.values()} == {None}
    # one of two entries has their department: that one is theirs
    _, found = run(tmp_path, people, people=[rows[2], entry("Anwen Quill", works_on="Dunes.")])
    assert found.people["anwenquill"]["works_on"] == "Dunes."


# ---- D027: what they work on, without a filler opening -----------------------------------------


def checked(line: str | None, **over: Any) -> LabProfile:
    return replace(
        profile_with("https://q.example.org/"), one_liner=line, one_liner_key="k", **over
    )


def test_D027_a_persons_better_line_stays_and_the_others_lose_their_opening(tmp_path: Path) -> None:
    people = [
        who("Anwen Quill", profile=checked("Clocks that tell the tide")),
        who("Bo Rennick"),
        who("Cy Dunn", profile=checked("A Paper About Tides", stub=True)),
        who("Di Marsh", profile=checked(None)),
        who("Ed Fenn"),
    ]
    said = "Studies how tides behave."
    rows = [entry(p.title, works_on=said) for p in people[:4]]
    rows.append(entry("Ed Fenn", works_on="Works to restore the coast."))
    _, found = run(tmp_path, people, people=rows)
    assert {i: f["works_on"] for i, f in found.people.items()} == {
        "anwenquill": "Clocks that tell the tide",
        "borennick": "How tides behave",
        "cydunn": "How tides behave",
        "dimarsh": "How tides behave",
        "edfenn": "Works to restore the coast.",
    }
    assert filler_left(found) == 1


def test_D027_the_evidence_on_art_and_software_loses_its_opening_too(tmp_path: Path) -> None:
    art = {"kind": "tools for artists", "url": "https://t.example.org/"}
    said = art | {"evidence": "Works on brushes that paint tides."}
    rows = [lab("Tide Lab", "Anwen Quill", art_software=said, works_on=said["evidence"])]
    _, found = run(tmp_path, [who("Anwen Quill")], rows, [entry("Anwen Quill", art_software=said)])
    want = art | {"evidence": "Brushes that paint tides"}
    assert found.labs[0]["art_software"] == want == found.people["anwenquill"]["art_software"]
    assert found.labs[0]["works_on"] == want["evidence"]


def test_D027_a_labs_own_words_stay_unless_all_they_have_is_a_filler(tmp_path: Path) -> None:
    line = "Clocks that tell the tide"
    names = ("Anwen Quill", "Bo Rennick", "Cy Dunn", "Di Marsh")
    people = [who(n, profile=checked(line)) for n in names]
    said = "Studies how tides behave."
    rows = [
        lab("Quill Lab", "Anwen Quill", works_on=said),  # the one lab of its one leader
        lab(
            "Rennick Lab", "Bo Rennick", works_on="Builds sea walls."
        ),  # D004: it says what it does
        lab("Dunn Lab", "Cy Dunn", works_on=said),  # one of two: a line on Cy is not on this lab
        lab("Wave Lab", "Cy Dunn", works_on=None),
        lab("Shore Lab", "Di Marsh", "Nora Unknown", works_on=said),
        lab("Center for Tides", "Di Marsh", works_on=said, kind="center"),
    ]
    by = named(run(tmp_path, people, rows))
    assert {n: x["works_on"] for n, x in by.items()} == {
        "Quill Lab": line,
        "Rennick Lab": "Builds sea walls.",
        "Dunn Lab": "How tides behave",
        "Wave Lab": None,
        "Shore Lab": "How tides behave",
        "Center for Tides": "How tides behave",
    }


def test_D030_a_readers_line_is_not_marked_as_the_pages_words(tmp_path: Path) -> None:
    said = {"code": "open", "url": "https://t.example.org/", "checked": DAY}
    listed = "Listed in the 2025 research database (reported by the researchers): paid yes."
    rows = [
        lab("Tide Lab", undergrads=said | {"quote": listed}),
        lab(
            "Shore Lab",
            undergrads=said | {"quote": "Write to us. (Anwen Quill)"},
            how_to_join={"quote": "Join us.", "url": "https://t.example.org/", "checked": DAY},
        ),
    ]
    by = named(run(tmp_path, [who("Anwen Quill")], rows))
    under = {n: x["undergrads"] for n, x in by.items()}
    assert (under["Tide Lab"]["quote"], under["Tide Lab"]["own"]) == (
        "Listed in the 2025 research database: paid yes.",
        False,
    )
    assert (under["Shore Lab"]["quote"], under["Shore Lab"]["own"]) == ("Write to us.", True)
    assert by["Shore Lab"]["how_to_join"]["own"] is True and by["Tide Lab"]["how_to_join"] is None
    # what a crawl put together from a roster is a summary, not the page's words
    mine = lab("Rennick Lab", "Bo Rennick")
    names = 'Listed under "Undergraduates": Bo Fenn'
    reed = who("Bo Rennick", lab_crawl=crawl(mine["url"], signal="has undergrads", evidence=names))
    assert named(run(tmp_path, [reed], [mine]))["Rennick Lab"]["undergrads"]["own"] is False


def test_a_hand_knows_whose_words_they_are_and_that_a_page_is_silent(tmp_path: Path) -> None:
    said = {"url": "https://t.example.org/", "checked": DAY}
    ask = "Undergraduates should email Anwen Quill (Room 2)"  # nothing here speaks as "we"
    silent = {"code": "–", "quote": None, "url": None, "checked": DAY}
    rows = [
        lab("Tide Lab", undergrads=said | {"code": "open", "quote": ask, "own": True}),
        lab("Shore Lab", how_to_join=said | {"quote": "We are in the list.", "own": False}),
        lab("Rennick Lab", "Bo Rennick", undergrads=silent),
    ]
    crawled = crawl(rows[2]["url"], signal="welcomes", evidence="We welcome Cy Dunn.")
    by = named(run(tmp_path, [who("Bo Rennick", lab_crawl=crawled)], rows))
    assert by["Tide Lab"]["undergrads"] == said | {"code": "open", "quote": ask, "own": True}
    assert by["Shore Lab"]["how_to_join"]["own"] is False
    assert by["Rennick Lab"]["undergrads"] == silent  # not what the crawl took for a welcome


def test_D030_an_artists_quotation_loses_the_readers_note(tmp_path: Path) -> None:
    noted = {"quote": "Office hours on Friday (the same page says she is away)", "note": "x"}
    rows = [
        entry("Anwen Quill", art={"works_with_students": noted}),
        entry("Bo Rennick", art={"works_with_students": "Yes"}),
    ]
    _, found = run(tmp_path, [who("Anwen Quill"), who("Bo Rennick")], people=rows)
    assert found.art["anwenquill"]["works_with_students"] == {
        "quote": "Office hours on Friday",
        "note": "x",
    }
    assert found.art["borennick"] == {"works_with_students": "Yes"}


# ---- the payload -------------------------------------------------------------------------------


def test_the_payload_carries_the_facts_and_says_who_judged(tmp_path: Path) -> None:
    works = {"works": [{"title": "Tide Machine", "link": "https://m.example.org/"}]}
    art = {"kind": "tools for artists", "evidence": "brushes", "url": "https://m.example.org/"}
    people = [who("Anwen Quill"), who("Bo Rennick"), who("Cy Dunn")]
    found = run(
        tmp_path,
        people,
        [lab("Tide Lab", "Anwen Quill")],
        [entry("Anwen Quill", art=works, art_software=art)],
    )
    judged = {
        "fit": 4,
        "why": "w",
        "signals": {},
        "fields": [],
        "ai_evidence": "trains models",
        "model": "m-1",
    }
    payload = build_payload(
        found[0],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=datetime(2026, 12, 20),
        evidence={
            "anwenquill": judged | {"ai_role": "builds_ai"},
            "borennick": judged | {"ai_role": "something new"},
            "cydunn": judged | {"ai_role": "uncertain"},
        },
        directory=found[1],
    )
    by = {i["title"]: i for i in payload["items"]}
    assert by["Anwen Quill"]["ai_use"] == {
        "role": "builds",
        "evidence": "trains models",
        "judged_by": "m-1",
    }
    assert by["Bo Rennick"]["ai_use"] is None and by["Cy Dunn"]["ai_use"] is None
    assert by["Anwen Quill"]["art_profile"] == works and "art_profile" not in by["Bo Rennick"]
    assert by["Anwen Quill"]["art_software"] == art
    assert payload["home"] == "UChicago" and payload["field_aliases"]["Other"] == []
    # data built without a directory keeps today's People table
    old = build_payload(
        found[0], coverage=[], failed=[], needs_check=[], warnings=[], now=datetime(2026, 12, 20)
    )
    assert "labs" not in old and "research_schema" not in old


def test_D043_a_fold_never_lowers_a_professors_fit() -> None:
    from atelier.site import _evidence_weight, best_copy

    def rated(fit: int, day: str, why: str) -> dict[str, Any]:
        return {
            "fit": fit,
            "why": why,
            "signals": {"a": {"evidence": "x"}},
            "rated": f"{day}T10:00",
        }

    item = {"id": "own", "merged_ids": ["lab"]}
    # the same day and the same evidence: a longer sentence is no better evidence
    table = {
        "own": rated(5, "2026-12-21", "short"),
        "lab": rated(4, "2026-12-21", "a longer sentence"),
    }
    assert (best_copy(item, table, _evidence_weight) or {})["fit"] == 5
    # an earlier reading does not beat today's, whatever it said
    table = {
        "own": rated(3, "2026-12-21", "short"),
        "lab": rated(5, "2026-12-19", "a longer sentence"),
    }
    assert (best_copy(item, table, _evidence_weight) or {})["fit"] == 3


# ---- each lab once, and what it is ---------------------------------------------------------------


def leader(name: str, **more: Any) -> Row:
    return {"name": name, "role": "leader"} | more


def test_D005_D179_a_lab_two_sources_name_differently_is_one(tmp_path: Path) -> None:
    ann, bo, cy = who("Anwen Quill"), who("Bo Rennick"), who("Cy Dunn")
    site = "https://voices.uchicago.edu/tidelab/"
    rows = [
        lab("Tide Sensing Lab", "Anwen Quill", url=site, works_on=None),
        lab("Quill research (tides)", "Anwen Quill", url=None, members=[leader("Anwen Quill")]),
        lab("Rennick Group", "Bo Rennick", url=None),
        lab("Rennick Shore Lab", "Bo Rennick"),
        lab("Rennick Dune Lab", "Bo Rennick"),
        lab("Coastal Optics Lab", url=None, members=[leader("Nora Unknown", role="member")]),
        lab(
            "Coastal Optics Lab",
            "Cy Dunn",
            members=[leader("Bo Rennick", role="staff"), leader("Ed Unknown", role="member")],
        ),
        lab("Dunn Studio", "Cy Dunn", url=None),
    ]
    before = run(tmp_path, [ann, bo, cy], [rows[1]])[1].labs
    hand: Labs = {
        ann.id: (row("Tidal Sensing Lab", "https://tidelab.uchicago.edu/"),),
    }
    _, found = run(tmp_path, [ann, bo, cy], rows, hand=hand, previous=before)
    by = named((_, found))
    # one site under two addresses, the name verified by hand; "Quill research" says only whose lab it is
    tide = by["Tidal Sensing Lab"]
    assert tide["leaders"] == [ann.id] and tide["works_on"] == "How tides behave."
    assert before[0]["id"] in tide["former_ids"]
    # "Rennick Group" could be either of his labs: it is neither
    assert {n for n in by if "Rennick" in n} == {
        "Rennick Group",
        "Rennick Shore Lab",
        "Rennick Dune Lab",
    }
    # one row names no leader, and nothing contradicts it; an artist's studio stands beside a lab
    optics = by["Coastal Optics Lab"]
    assert [m["name"] for m in optics["members"]] == ["Nora Unknown", "Bo Rennick", "Ed Unknown"]
    assert optics["leaders"] == [cy.id] and "Dunn Studio" in by


def test_a_lab_of_two_people_of_one_name_stays_two(tmp_path: Path) -> None:
    pair = [who("Ivo Brask"), who("Ivo Brask", "Law", id="b")]
    rows = [
        lab("Cheung Lab", url=None, leaders=[leader("Ivo Brask", ids=["ivobrask"])]),
        lab("Cheung Lab", units=["Law"], leaders=[leader("Ivo Brask", ids=["b"])]),
        lab("Cheung Lab", "Ilse Unknown", url=None, units=["Dance"]),
    ]
    _, found = run(tmp_path, pair, rows)
    assert sorted(x["leaders"] for x in found.labs) == [[], ["b"], ["ivobrask"]]


def test_the_survey_finds_people_by_the_ids_it_read(tmp_path: Path) -> None:
    """Ledger D001, D008: the leader of a common name stood unlinked beside himself as a member."""
    wei, kit = who("Ivo Brask"), who("Kit Lane", "Law")
    grant = who("Ivo Brask", "Medicine", id="g", in_directory=False)
    rows = [
        lab(
            "Cheung Lab",
            units=["Dance"],
            leaders=[leader("Ivo T. Brask", ids=["ivobrask"]), leader("Crispin Lane", ids=["kitlane"])],
            members=[leader("Ivo Brask", role="member"), leader("Nora Unknown", role="member")],
        )
    ]  # fmt: skip
    people = [entry("Ivo Brask", "Music", ids=["ivobrask", "g"])]
    out, found = run(tmp_path, [wei, kit, grant], rows, people)
    assert [(i.id, i.merged_ids) for i in out] == [("ivobrask", ("g",)), ("kitlane", ())]
    (one,) = found.labs
    assert one["leaders"] == ["ivobrask", "kitlane"]
    assert [m["name"] for m in one["members"]] == ["Nora Unknown"]


def test_a_name_another_source_uses_finds_the_person(tmp_path: Path) -> None:
    rows = [lab("Rennick Lab", leaders=[leader("Beauregard Rennick", aka=["Bo Rennick"])])]
    _, found = run(tmp_path, [who("Bo Rennick")], rows)
    assert found.labs[0]["leaders"] == ["borennick"]


def test_D043_two_addresses_somebody_looked_at_are_one_person(tmp_path: Path) -> None:
    a = who("Anwen Quill", contact_email="anwen.quill@uchicago.edu")
    b = who("Anwen Quill", "Law", id="b", contact_email="quill@health.example.org")
    row_ = entry("Anwen Quill", ids=[a.id, "b"])
    assert len(run(tmp_path, [a, b], people=[row_])[0]) == 2
    out, _ = run(tmp_path, [a, b], people=[row_ | {"same": [a.id, "b"]}])
    assert [(i.id, i.merged_ids) for i in out] == [(a.id, ("b",))]


def test_D044_D045_a_lab_whose_leader_left_says_so_and_invites_nobody(tmp_path: Path) -> None:
    ug = {
        "code": "open",
        "quote": "We welcome you.",
        "url": "https://t.example.org/",
        "checked": DAY,
    }
    join = {"quote": "Write to us.", "url": "https://t.example.org/", "checked": DAY}
    both = {"undergrads": ug, "how_to_join": join}
    people = [who("Anwen Quill", faculty_status="moved"), who("Bo Rennick")]
    rows = [
        lab("Quill Lab", "Anwen Quill", **both),
        lab("Shore Lab", "Anwen Quill", "Bo Rennick", **both),
        lab("Dune Lab", leaders=[leader("Nora Unknown", status="left")], **both),
        lab("Reef Lab", "Bo Rennick", past="inactive", **both),
        lab("Moor Lab", "Anwen Quill", past=None, status_by_hand=True, **both),
    ]
    by = named(run(tmp_path, people, rows))
    assert {n: x["kind"] for n, x in by.items() if x["program"]} == {
        "Quill Lab": "leader has left",
        "Dune Lab": "leader has left",
        "Reef Lab": "inactive",
    }
    assert {n for n, x in by.items() if x["undergrads"] or x["how_to_join"]} == {
        "Shore Lab",
        "Moor Lab",
    }


def test_labs_means_labs_and_a_hand_has_the_last_word(tmp_path: Path) -> None:
    rows = [
        lab("Quill-Marsh research (tides)", "Anwen Quill-Marsh", kind="lab"),
        lab("Coastal Clinical Research", "Anwen Quill-Marsh", kind="lab", fields=["med"]),
        lab("Tidework", kind="lab"),  # a lab by a reader only, and nobody leads it
        lab("Tide Dynamics Group", "Anwen Quill-Marsh", kind="project"),
        lab("Tide Theory Group", kind="project"),
        lab("Tide Rooms Lab", kind="facility", kind_by_hand=True),
        lab("TDL", kind="lab", kind_by_hand=True),
        lab("Marine Biological Laboratory", org="MBL"),
    ]
    by = named(run(tmp_path, [who("Anwen Quill-Marsh")], rows))
    assert {n for n, x in by.items() if not x["program"]} == {
        "Quill-Marsh research (tides)",
        "Tide Dynamics Group",
        "TDL",
    }
    assert by["TDL"]["kind"] == "lab" and by["Tide Rooms Lab"]["kind"] is None
    assert by["Tidework"]["kind"] is None  # not "lab" beside what does not stand with them


def test_D012_what_the_survey_left_out_does_not_come_back(tmp_path: Path) -> None:
    names = ("Anwen Quill", "Bo Rennick", "Cy Dunn", "Di Marsh", "Ed Fenn")
    urls = ("https://far.example.org/", "https://sites.google.com/tidewater.edu/shore/home",
            "https://dune.example.org/", None, "https://fenn.example.org/")  # fmt: skip
    labs_ = ("Far Tide Lab", "Shore Lab", "Dune Lab", "Reef Coast Lab", "Fenn Group")
    people = [
        who(n, contacts=own(u or "", lab_) if u else None)
        for n, u, lab_ in zip(names, urls, labs_, strict=True)
    ]
    hand: Labs = {"dimarsh": (row("Reef Coast Lab"),)}
    path = tmp_path / "directory.json"
    out = [
        {"name": "Far Tide Lab", "url": None, "why": "ended or closed"},
        {"site": "https://dune.example.org", "why": "by hand"},
        {"name": "Reef Coast Lab", "url": None, "why": "ended or closed"},
        {"name": "Fenn Group", "url": None, "why": "at another university"},  # another Fenn's
    ]
    raw = {"schema": 1, "coverage": None, "labs": [], "people": [], "left_out": out}
    path.write_text(json.dumps(raw))
    found = research(path, [*people, record("Far Tide Lab", id="r")], hand, F, warnings=[])
    # a row of labs.toml gives way only to a hand, or to another university
    assert {x["name"] for x in found[1].labs} == {"Reef Coast Lab", "Fenn Group"}
    raw["left_out"] = [{"name": "Reef Coast Lab", "why": "by hand"}]
    path.write_text(json.dumps(raw))
    found = research(path, people, hand, F, warnings=[])
    assert "Reef Coast Lab" not in {x["name"] for x in found[1].labs}


def test_D008_no_two_labs_go_by_one_short_name(tmp_path: Path) -> None:
    people = [who("Anwen Quill"), who("Bo Quill"), who("Azra Fenn")]
    rows = [
        lab("Tide House", kind="center", org="Tide House"),
        lab("Tide House: Coastal Care", kind="center"),
        lab("TIDE: Soft Coasts", kind="project"),
        lab("TIDE: Hard Coasts", kind="project"),
        lab("Quill Lab", "Anwen Quill"),
        lab("Quill Lab", "Bo Quill", url=None),
        lab("Harbor Lab (tides)", url=None),
        lab("Harbor Lab (dunes)", units=["Law"]),
        lab("Azra Fenn (Reef Lab)", "Azra Fenn"),
    ]
    _, found = run(tmp_path, people, rows)
    assert sorted(x["short"] for x in found.labs) == [
        "Harbor Lab (dunes)",
        "Harbor Lab (tides)",
        "Quill Lab",  # their own names are the same: the lead beside them tells them apart
        "Quill Lab",
        "Reef Lab",  # not her name
        "TIDE: Hard Coasts",
        "TIDE: Soft Coasts",
        "Tide House",
        "Tide House: Coastal Care",
    ]


def test_a_verified_project_page_does_not_take_the_name_of_the_lab(tmp_path: Path) -> None:
    project = "https://pire.example.org/"
    rows = [
        lab("Quill Group", "Anwen Quill"),
        lab("PIRE Tides", "Anwen Quill", url=project, kind="project"),
    ]
    hand: Labs = {"anwenquill": (row("Quill group (Anwen Quill)", project),)}
    # the last build had given the project the lab's name
    was = run(
        tmp_path,
        [who("Anwen Quill")],
        [lab("Quill group (Anwen Quill)", "Anwen Quill", url=project)],
    )
    _, found = run(tmp_path, [who("Anwen Quill")], rows, hand=hand, previous=was[1].labs)
    assert {(x["name"], x["url"]) for x in found.labs} == {
        ("Quill group (Anwen Quill)", "https://quillgroup.example.org/"),
        ("PIRE Tides", project),
    }


def test_a_lab_carries_the_other_names_it_goes_by(tmp_path: Path) -> None:
    """The survey's other names, those of rows that were one lab, and the one a hand replaced; not a
    page's title, nor the name the last build had, which is atlr's and not the lab's."""
    tide = "https://tide.example.org/"
    people = [
        who("Anwen Quill"),
        who("Bo Rennick"),
        who("Cy Dunn", contacts=own(tide, "Dunn Tide Lab")),
    ]
    rows = [
        lab("Quill Laboratory", "Anwen Quill", aka=["The Quill Lab", "Shore Lab (Anwen Quill)"]),
        lab("Reef Group", "Bo Rennick", aka=["Shore Lab"]),
        lab(
            "Tide Rooms (TR)",
            "Cy Dunn",
            url=tide,
            aka=["Tide Rooms", "Dune Lab (Quill Laboratory)"],
        ),
    ]
    hand: Labs = {"borennick": (row("Rennick Reef Lab", "https://reefgroup.example.org/"),)}
    was = run(tmp_path, people, [lab("Old Quill Name", "Anwen Quill", url=rows[0]["url"])])
    by = named(run(tmp_path, people, rows, hand=hand, previous=was[1].labs))
    assert {n: x["other_names"] for n, x in by.items()} == {
        "Quill Laboratory": ["Shore Lab"],
        "Rennick Reef Lab": ["Shore Lab", "Reef Group"],
        "Tide Rooms (TR)": ["Dune Lab"],  # the lab in brackets is another one
    }


def test_two_rows_that_are_one_lab_keep_both_names(tmp_path: Path) -> None:
    site = "https://quill.example.org/"
    people = [who("Anwen Quill", contacts=own(site, "Quill Lab"))]
    (one,) = run(tmp_path, people, [lab("Quill Tide Lab", "Anwen Quill", url=None)])[1].labs
    assert (one["name"], one["other_names"]) == ("Quill Tide Lab", ["Quill Lab"])


# ---- a short line for the list (DESIGN 65, item 28) ---------------------------------------------


def short(tmp_path: Path, text: str | Row) -> None:
    raw = text if isinstance(text, str) else json.dumps({"checked": DAY, "by": "h", "lines": text})
    (tmp_path / "short-lines.json").write_text(raw)


def test_a_lab_gets_its_short_line_also_under_an_id_it_had(tmp_path: Path) -> None:
    people = [who("Anwen Quill")]
    old = run(tmp_path, people, [lab("Tide Lab", "Anwen Quill")])[1].labs
    assert old[0]["line"] is None  # no file, no line and no warning
    tide, dune = old[0]["id"], lab_id("UChicago", "Dune Lab", "anwenquill")
    short(tmp_path, {tide: "Tides,  as they come", dune: "Dunes that walk"})
    now = [
        lab("Tides Lab", "Anwen Quill", url="https://tidelab.example.org/"),  # renamed
        lab("Dune Lab", "Anwen Quill"),
        lab("Reef Lab", "Anwen Quill"),
    ]
    said: list[str] = []
    by = named(run(tmp_path, people, now, previous=old, warnings=said))
    assert by["Tides Lab"]["id"] != tide and by["Tides Lab"]["line"] == "Tides, as they come"
    assert by["Dune Lab"]["line"] == "Dunes that walk" and by["Reef Lab"]["line"] is None
    assert by["Dune Lab"]["works_on"] == "How tides behave." and said == []


def test_a_short_line_that_cannot_be_used_is_left_out_with_a_warning(tmp_path: Path) -> None:
    people, rows = (
        [who("Anwen Quill")],
        [lab("Dune Lab", "Anwen Quill"), lab("Tide Lab", "Anwen Quill")],
    )
    dune, tide = (lab_id("UChicago", n, "anwenquill") for n in ("Dune Lab", "Tide Lab"))
    said: list[str] = []
    short(tmp_path, {dune: "x" * 61, tide: "x" * 60, "lab:a": 3, "lab:b": " ", "lab:c": None})
    by = named(run(tmp_path, people, rows, warnings=said))
    assert by["Dune Lab"]["line"] is None and by["Tide Lab"]["line"] == "x" * 60
    assert said == [
        f"short-lines.json: 4 left out, not a text of 1 to 60 characters: {dune}, lab:a, lab:b, …"
    ]
    for text in ("{", "[]", "{}", '{"lines": ["x"]}'):
        said.clear()
        short(tmp_path, text)
        assert named(run(tmp_path, people, rows, warnings=said))["Tide Lab"]["line"] is None
        assert len(said) == 1 and said[0].startswith("short-lines.json: left out, cannot be read: ")


def test_a_line_that_is_too_long_breaks_the_contract(tmp_path: Path) -> None:
    data = held(run(tmp_path, [who("Anwen Quill")], [lab("Dune Lab", "Anwen Quill")]))
    data["labs"][0]["line"] = "x" * 61
    assert problems(data) == ["lab Dune Lab: line is over 60 characters"]
