"""The survey of every department folded into one file (``atelier.directory_import``). Every name,
lab and address is invented; the last test runs the command."""

import json
from pathlib import Path
from typing import Any

import pytest

from atelier.directory_import import (
    FIXES,
    Row,
    collect,
    lab_org,
    name_words,
    page_key,
    read_fixes,
    role_of,
    undergrads_code,
)
from atelier.fields import load_fields

F = load_fields()
DAY = "2026-12-20"


def lab(name: str, *leaders: str, **more: Any) -> Row:
    slug = "".join(c for c in name.lower() if c.isalnum())
    return {
        "lab_name": name,
        "lab_url": f"https://{slug}.example.org/",
        "leaders": list(leaders),
        "unit": "Department of Computer Science",
        "org": "UChicago",
        "fields": ["AI and machine learning"],
        "works_on": "How tides behave.",
        "evidence_url": "https://cs.uchicago.edu/labs",
    } | more


def person(name: str, **more: Any) -> Row:
    slug = name.lower().replace(" ", "-")
    return {
        "name": name,
        "title": "Professor",
        "unit": "Department of Computer Science",
        "all_units": ["Department of Computer Science"],
        "org": "UChicago",
        "profile_url": f"https://cs.uchicago.edu/people/{slug}",
        "fields": ["AI and machine learning"],
        "evidence_url": "https://cs.uchicago.edu/people",
        "status": "active",
    } | more


def run(
    tmp_path: Path,
    *parts: dict[str, Any],
    art: list[Row] | None = None,
    fixes: dict[str, Any] | None = None,
) -> tuple[Row, Any]:
    paths = []
    for n, part in enumerate(parts):
        path = tmp_path / f"part{n}.json"
        path.write_text(json.dumps({"generated": DAY, "labs": [], "people": []} | part))
        paths.append(path)
    pictures = tmp_path / "profiles-0.json"
    pictures.write_text(json.dumps(art or []))
    return collect(paths, [pictures], F, fixes or {})


# ---- one lab, one row -------------------------------------------------------------------------


def test_D179_rows_of_one_lab_in_two_parts_are_one_lab(tmp_path: Path) -> None:
    out, report = run(
        tmp_path,
        {"labs": [lab("Lantern Language Lab (LLL)", "Wren Halloway", how_to_join="Write to us.")]},
        {
            "labs": [
                lab(
                    "The Lantern Language Laboratory",
                    "Wren T. Halloway",
                    lab_url="http://www.lanternlanguagelablll.example.org",
                    unit="Data Science Institute; Tide Centre affiliate",
                    works_on=None,
                    kind="lab",
                )
            ]
        },
    )
    (one,) = out["labs"]
    assert one["name"] == "Lantern Language Lab (LLL)" and one["kind"] == "lab"
    assert one["aka"] == ["The Lantern Language Laboratory"]
    assert one["units"] == ["Computer Science", "Data Science Institute"]
    assert [p["name"] for p in one["leaders"]] == ["Wren Halloway"]
    assert one["how_to_join"]["quote"] == "Write to us."
    assert one["parts"] == ["part0", "part1"] and "part" not in one
    assert report.summary(1, 0)[0] == "2 lab rows and 0 people read: 1 labs, 0 people"


def test_two_labs_of_one_name_stay_two(tmp_path: Path) -> None:
    out, _ = run(
        tmp_path,
        {"labs": [lab("Tarwyk Lab", "Corwin Tarwyk", lab_url=None)]},
        {"labs": [lab("Tarwyk Lab", "Delphine Tarwyk")]},
    )
    assert len(out["labs"]) == 2


@pytest.mark.parametrize(
    ("a", "b", "count"),
    [
        # both named for the one person who leads them
        (
            lab("Tarwyk Lab", "Corwin Tarwyk"),
            lab("Corwin Tarwyk Laboratory", "Corwin Tarwyk"),
            1,
        ),
        # one site and one leader, two names
        (
            lab("Tide Memory Lab (Tarwyk Lab)", "Corwin Tarwyk", lab_url="https://m.example.org"),
            lab("Tarwyk Lab", "Corwin Tarwyk", lab_url="https://m.example.org/"),
            1,
        ),
        # one leader is not one lab
        (lab("Tarwyk Lab", "Corwin Tarwyk"), lab("Tide Center", "Corwin Tarwyk"), 2),
        # a center whose page still names its last director
        (
            lab("Center for Tide Pool Finance", "Ilse Varnhagen", lab_url=None),
            lab("Center for Tide Pool Finance", "Tobiah Quist"),
            1,
        ),
        # the part that says another organization looked
        (
            lab("Open Tide Group", "Marisol Tenley", org="independent, led by UChicago faculty"),
            lab("Open Tide Group", "Marisol Tenley"),
            1,
        ),
        (lab("Tide Lab", org="Argonne National Laboratory", lab_url=None), lab("Tide Lab"), 2),
        # two leaders each, one shared: neither lab is named for one person
        (
            lab("Tide Lab", "Corwin Tarwyk", "Anwen Quill"),
            lab("Shore Lab", "Corwin Tarwyk", "Bo Reed"),
            2,
        ),
    ],
)
def test_what_makes_two_rows_one_lab(tmp_path: Path, a: Row, b: Row, count: int) -> None:
    out, _ = run(tmp_path, {"labs": [a]}, {"labs": [b]})
    assert len(out["labs"]) == count
    if a["org"].startswith("independent"):
        assert out["labs"][0]["org"] == "Independent"


def test_a_site_several_labs_share_joins_none_of_them(tmp_path: Path) -> None:
    page = "https://pathology.uchicago.edu/labs"
    out, _ = run(
        tmp_path,
        {
            "labs": [
                lab("Tide Lab", "Junia Straker", lab_url=page),
                lab("Shore Lab", "Junia Straker", lab_url=page),
            ]
        },
        {"labs": [lab("Dune Lab", "Junia Straker", lab_url=page)]},
    )
    assert len(out["labs"]) == 3


def test_what_is_no_lab_is_left_out_and_counted(tmp_path: Path) -> None:
    out, report = run(
        tmp_path,
        {
            "labs": [
                lab("Tide Society", kind="student group"),
                lab("Robot Makers", undergrads="Student organization."),
                lab("Sea Radio"),
                lab("Old Lab", status="closed"),
                lab("Far Lab", org="Tidewater University"),
                lab("Nowhere Lab", lab_url=None, evidence_url=None),
                lab("Quiet Lab"),
                {"lab_name": None},
            ]
        },
    )
    assert [x["name"] for x in out["labs"]] == ["Quiet Lab"]
    assert dict(report.left_out) == {
        "student group": 2,
        "exhibition, gallery or performance": 1,
        "ended or closed": 1,
        "at another university": 1,
        "no page": 1,
    }
    assert "left out, student group: 2" in report.summary(1, 0)


@pytest.mark.parametrize(
    ("text", "url", "org"),
    [
        ("UChicago and partners", None, "UChicago"),
        ("TTIC", None, "TTIC"),
        ("TIDES (multi-university)", None, "Several universities"),
        ("Reef (outside non-profit)", None, "Independent"),
        ("Tide Hall (independent)", None, "Tide Hall"),
        ("Harvard", None, None),
        (None, "https://x.fnal.gov/", "Fermilab"),
        (None, "https://x.example.org/", None),
    ],
)
def test_D012_a_lab_takes_its_organization_from_its_own_page(
    text: str | None, url: str | None, org: str | None
) -> None:
    assert lab_org(text, url, F) == org


# ---- roles, leaders, members ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "role"),
    [
        ("co-lead", "leader"),
        ("Faculty Director", "leader"),
        ("lab head", "leader"),
        ("executive director", "staff"),
        ("associate director of research", "staff"),
        ("beamline scientist", "staff"),
        ("former postdoc", "alumni"),
        ("Affiliated scholar", "affiliate"),
        ("graduate student", "member"),
        (None, "member"),
    ],
)
def test_a_surveys_words_become_a_role(words: str | None, role: str) -> None:
    assert role_of(words) == role


def test_leaders_lose_the_notes_behind_their_names(tmp_path: Path) -> None:
    out, _ = run(
        tmp_path,
        {
            "labs": [
                lab(
                    "A Center",
                    "Anwen (Annie) Quill (faculty director)",
                    "Bo Reed (executive director)",
                    "",
                ),
                lab("B Center", "Cy Dunn (executive director)"),
            ]
        },
    )
    a, b = out["labs"]
    assert a["leaders"] == [
        {"name": "Anwen (Annie) Quill", "role": "leader"},
        {"name": "Bo Reed", "role": "staff"},
    ]
    assert b["leaders"] == [{"name": "Cy Dunn", "role": "leader"}]  # nobody else is named


def test_people_stand_in_the_labs_they_name(tmp_path: Path) -> None:
    ours = {"lab_name": "Tide Lab", "lab_url": "https://tidelab.example.org"}
    out, _ = run(
        tmp_path,
        {
            "labs": [
                lab("Tide Lab", "Anwen Quill"),
                lab("Shore Lab"),
                lab("Shore Lab", org="TTIC"),
            ],
            "people": [
                person("Anwen Quill", **ours, role_in_lab="leads"),
                person("Bo Reed", **ours, role_in_lab="postdoc"),
                person("Cy Dunn", other_labs=["Tide Lab", 3], lab_name="Nowhere Lab"),
                person("Di Marsh", all_labs=[{"lab": "Shore Lab", "role": "leads"}]),
                person("Ed Fenn", also_leads=["Dune Lab"]),
            ],
        },
        {"labs": [lab("Dune Lab")]},
    )
    by = {x["name"]: x for x in out["labs"]}
    assert [(m["name"], m["role"]) for m in by["Tide Lab"]["members"]] == [
        ("Bo Reed", "member"),
        ("Cy Dunn", "member"),
    ]
    assert by["Shore Lab"]["members"] == []  # two labs could be meant: none is said
    (ed,) = by["Dune Lab"]["leaders"]
    # with what finds his record again: pages, ids, units and other names
    assert (ed["name"], ed["role"], ed["pages"]) == (
        "Ed Fenn",
        "leader",
        ["cs.uchicago.edu/people/ed-fenn"],
    )
    assert "labs" not in out["people"][0] and "_name" not in out["people"][0]


# ---- only what a page says --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("quote", "code"),
    [
        ("We welcome undergraduate students curious about tides.", "open"),
        ("Undergraduates should email Anwen with a transcript.", "open"),
        ("On the 2025 undergraduate research list: volunteers.", "open"),
        ("We are not recruiting undergraduates this year.", "no"),
        ("There are no openings for undergraduates.", "no"),
        ("06/2026: Bo Reed joins as an undergraduate.", "had"),
        ("Former undergraduate members: Bo Reed.", "had"),
        ("Our lab regularly works with undergraduate students.", "has"),
        ("I teach undergraduate courses.", None),
        ("Undergraduates.", None),
        ("We love tides.", None),
    ],
)
def test_a_code_comes_from_the_words(quote: str, code: str | None) -> None:
    assert undergrads_code(quote) == code


def test_quotes_keep_their_page_and_a_readers_note_is_no_quote(tmp_path: Path) -> None:
    out, _ = run(
        tmp_path,
        {
            "labs": [
                lab(
                    "Tide Lab",
                    undergrads="We welcome undergraduates (https://tide.example.org/join)",
                    how_to_join="Email the leader.",
                ),
                lab(
                    "Shore Lab",
                    undergrads="Undergraduates.",
                    how_to_join="https://s.example.org/join",
                ),
            ]
        },
    )
    shore, tide = sorted(out["labs"], key=lambda x: str(x["name"]))
    assert tide["undergrads"] == {
        "code": "open",
        "quote": "We welcome undergraduates",
        "url": "https://tide.example.org/join",
        "checked": DAY,
    }
    assert tide["how_to_join"] is None
    assert shore["undergrads"] is None and shore["how_to_join"] is None


def test_only_whole_days_that_have_come_are_dated(tmp_path: Path) -> None:
    said = (
        "2026-11-04: leader's NIH award R01 (https://grants.example.org/1); 2026-10-02: a paper."
        " Sep 5, 2026: a talk; 2026: no day; 2026-13-40: no such day; 2027-01-02: not yet; 2026-09-01: ."
    )
    out, _ = run(tmp_path, {"labs": [lab("Tide Lab", recent=said)]})
    home = "https://tidelab.example.org/"
    assert out["labs"][0]["recent"] == [
        {"date": "2026-11-04", "what": "NIH award R01", "url": "https://grants.example.org/1"},
        {"date": "2026-10-02", "what": "A paper", "url": home},
        {"date": "2026-09-05", "what": "A talk; 2026: no day", "url": home},
    ]


def test_art_and_software_needs_a_known_kind_and_words(tmp_path: Path) -> None:
    given = {
        "kind": "tools for artists",
        "evidence": "Makes brushes",
        "evidence_url": "https://b.example.org/",
    }
    out, _ = run(
        tmp_path,
        {
            "labs": [
                lab("A Lab", art_software=given),
                lab("B Lab", art_software_kind="studio or media art"),
            ],
            "people": [person("Anwen Quill", art_software=given | {"kind": "painting"})],
        },
    )
    a, b = out["labs"]
    assert a["art_software"] == {
        "kind": "tools for artists",
        "evidence": "Makes brushes",
        "url": "https://b.example.org/",
    }
    assert b["art_software"]["evidence"] == "How tides behave."
    assert out["people"][0]["art_software"] is None


# ---- people -----------------------------------------------------------------------------------


def test_D043_one_person_in_two_parts_is_one_entry(tmp_path: Path) -> None:
    out, _ = run(
        tmp_path,
        {"people": [person("Anwen Quill", title=None, org="Tide Hospital / UChicago")]},
        {
            "people": [
                person(
                    "Anwen B. Quill", unit="Statistics", all_units=["Statistics", "TTIC (courtesy)"]
                )
            ]
        },
        {"people": [person(""), person("Bo Reed", org=None, status="left")]},
    )
    ann, bo = out["people"]  # by name
    assert ann["post"] and ann["org"] == "UChicago" and not ann["elsewhere"]
    assert set(ann["units"]) == {"Computer Science", "Statistics", "TTIC (courtesy)"}
    assert not bo["post"] and bo["elsewhere"]


def test_D043_two_professors_of_a_common_name_stay_two(tmp_path: Path) -> None:
    """A row that mixes two professors' departments must not join them."""
    a = person("Jorah Cheung", unit="Policy", all_units=["Policy"], profile_url=None)
    b = person("Jorah T. Cheung", unit="Theology", all_units=["Theology"], profile_url=None)
    mixed = person(
        "Jorah Cheung", unit="Policy", all_units=["Policy", "Theology"], profile_url=None
    )
    out, _ = run(tmp_path, {"people": [a]}, {"people": [b]}, {"people": [mixed]})
    assert len(out["people"]) == 2
    # one page is one person, however the name is written
    page = "https://policy.uchicago.edu/quill"
    rows = [person(n, profile_url=page, unit="Law") for n in ("Zach Quill", "Zachary Quill")]
    out, _ = run(tmp_path, {"people": rows[:1]}, {"people": rows[1:]})
    assert len(out["people"]) == 1
    kris = [person(n, profile_url=None) for n in ("Kris Quill", "Kristopher Quill")]
    out, _ = run(tmp_path, {"people": kris[:1]}, {"people": kris[1:]})
    assert len(out["people"]) == 2  # other names are cut to Kris too
    # nor may two middle names through a third row, whatever pages they share
    page = "https://policy.uchicago.edu/quill"
    rows = [person(n, profile_url=page) for n in ("Azra R. Quill", "Azra S. Quill", "Azra Quill")]
    out, _ = run(tmp_path, *({"people": [r]} for r in rows))
    assert len(out["people"]) == 3


def test_an_art_professor_gets_what_they_make(tmp_path: Path) -> None:
    works = [{"title": "Tide Machine", "link": "https://m.example.org/tide"}]
    page = "https://art.example.edu/oriel"
    out, report = run(
        tmp_path,
        {
            "people": [
                person("Oriel Fenwick", profile_url=page),
                person("Oriel Fenwick", unit="Law"),
                person("Isolde Merrin", works_on="Prints."),
            ]
        },
        art=[
            {
                "name": "Oriel Fenwick",
                "profile_url": page,
                "what_they_do": "Builds drawing machines.",
                "works": works,
            },
            {
                "name": "Oriel Fenwick",
                "profile_url": page,
                "works": [],
                "now": {"what": "a show"},
                "checked": "2026-12-21",
            },
            {"name": "Isolde Merrin", "medium": ["print"], "checked_on": "2026-12-19"},
            {"name": "Nobody Known"},
        ],
    )
    by = {(p["name"], p["works_on"]): p for p in out["people"]}
    oriel = by["Oriel Fenwick", "Builds drawing machines."]
    assert oriel["art"]["works"] == works and oriel["art"]["now"] == {"what": "a show"}
    assert "art" not in by["Oriel Fenwick", None]
    assert by["Isolde Merrin", "Prints."]["art"] == {"medium": ["print"], "checked": "2026-12-19"}
    assert report.notes == ["Nobody Known: art profile without one row in the survey"]


def test_a_line_of_the_art_roster_only_says_who_is_on_leave(tmp_path: Path) -> None:
    out, report = run(
        tmp_path,
        {"people": [person("Oriel Fenwick", works_on="Prints."), person("Isolde Merrin")]},
        art=[
            {"name": "Oriel Fenwick", "group": "faculty", "status": "on leave 2026-27"},
            {"name": "Isolde Merrin", "group": "faculty", "status": "current"},
        ],
    )
    by = {p["name"]: p for p in out["people"]}
    assert by["Oriel Fenwick"]["leave"] and not by["Isolde Merrin"]["leave"]
    assert not any(p.get("art") for p in by.values())  # a roster line says nothing of their work
    assert report.notes == []


# ---- coverage, corrections, files -------------------------------------------------------------


def test_coverage_counts_each_list_once_at_its_best(tmp_path: Path) -> None:
    def source(url: str | None, state: str, why: str | None = None) -> Row:
        return {"url": url, "unit": "Tides", "state": state, "why": why}

    one, two, three = (f"https://{n}.example.org/people" for n in ("a", "b", "c"))
    out, _ = run(
        tmp_path,
        {
            "sources": [
                source(one, "blocked"),
                source(two, "partial", "page 1 only"),
                source(None, "complete"),
            ]
        },
        {"sources": [source(one, "complete"), source(three, "blocked")]},
    )
    assert out["coverage"] == {
        "read": 1,
        "unread": [
            {"name": "Tides", "url": two, "why": "read in part: page 1 only"},
            {"name": "Tides", "url": three, "why": "no reason given"},
        ],
        "checked": DAY,
    }


SAID = {"quote": "Write to us.", "url": "https://t.example.org/", "checked": "2026-12-22"}


def test_corrections_by_hand_win(tmp_path: Path) -> None:
    out, _ = run(
        tmp_path,
        {"labs": [lab("Tide Lab", "Bo Reed"), lab("Old Lab")], "people": [person("Anwen Quill")]},
        fixes={
            "lab": [
                {"name": "Tide Lab", "org": "UChicago", "field": "earth", "others": ["ai"],
                 "leaders": ["Anwen Quill"], "rename": "Tides Lab", "url": "https://t.example.org/"},
                {"name": "Old Lab", "drop": True},
            ],
            "person": [{"name": "Anwen Quill", "field": "art"}],
        },
    )  # fmt: skip
    (tide,) = out["labs"]
    assert (tide["name"], tide["url"]) == ("Tides Lab", "https://t.example.org/")
    assert (tide["fields"], tide["field_source"]) == (["earth", "ai"], "hand")
    assert [(p["name"], p["role"]) for p in tide["leaders"]] == [("Anwen Quill", "leader")]
    assert tide["aka"] == ["Tide Lab"]  # a mark saved under the old name is found again
    assert out["people"][0]["fields"] == ["art"]


@pytest.mark.parametrize(
    ("fix", "says"),
    [
        ({"name": "No Lab"}, "0 rows for the lab 'No Lab'"),
        ({"name": "Tide Lab", "field": "alchemy"}, "unknown field for the lab 'Tide Lab'"),
        ({"name": "Tide Lab", "status": "asleep"}, "unknown status for the lab 'Tide Lab'"),
        ({"name": "Tide Lab", "merge": ["Tide Lab"]}, "the lab 'Tide Lab' is merged with itself"),
        ({"name": "Tide Lab", "merge": ["Dune Lab"]}, "0 rows for the lab 'Dune Lab'"),
        (
            {"name": "Tide Lab", "undergrads": {**SAID, "code": "welcomes"}},
            "undergrads of 'Tide Lab' has no code open, has, had, no or blank",
        ),
        (
            {"name": "Tide Lab", "undergrads": {**SAID, "code": "open", "url": "tide"}},
            "undergrads of 'Tide Lab' needs a quote and the url of its page",
        ),
        (
            {"name": "Tide Lab", "how_to_join": {**SAID, "quote": " "}},
            "how_to_join of 'Tide Lab' needs a quote and the url of its page",
        ),
        (
            {"name": "Tide Lab", "how_to_join": {**SAID, "checked": "today"}},
            "how_to_join of 'Tide Lab' needs checked, the day it was read",
        ),
        (
            {"name": "Tide Lab", "undergrads": {"code": "blank"}},
            "undergrads of 'Tide Lab' needs checked, the day it was read",
        ),
    ],
)
def test_a_correction_that_fits_nothing_stops_the_import(
    tmp_path: Path, fix: Row, says: str
) -> None:
    with pytest.raises(ValueError, match=says):
        run(tmp_path, {"labs": [lab("Tide Lab")]}, fixes={"lab": [fix]})


def test_files_that_are_no_part_and_backups(tmp_path: Path) -> None:
    good = tmp_path / "a.json"
    good.write_text(json.dumps({"labs": [lab("Tide Lab")]}))  # no day: the file's own
    copy = tmp_path / "a.author-backup.json"
    copy.write_text("not read at all")
    out, report = collect([copy, good], [], F, {})
    assert report.labs_read == 1 and len(out["labs"][0]["checked"]) == 10
    bad = tmp_path / "b.json"
    bad.write_text("[]")
    with pytest.raises(ValueError, match=r"b\.json: no part of a survey"):
        collect([bad], [], F, {})


def test_the_fixes_file(tmp_path: Path) -> None:
    path = tmp_path / FIXES
    assert read_fixes(path) == {}
    path.write_text('[[lab]]\nname = "Tide Lab"\ndrop = true\n')
    assert read_fixes(path) == {"lab": [{"name": "Tide Lab", "drop": True}]}
    path.write_text("[[lab")
    with pytest.raises(ValueError, match=FIXES):
        read_fixes(path)


def test_keys() -> None:
    assert page_key("https://www.Tide.example.org/") == page_key("http://tide.example.org")
    assert page_key("https://[bad]/x") is None and page_key(None) is None
    assert name_words("The Lantern Language Laboratory (LLL)") == ("lantern", "language")


# ---- the finished survey ------------------------------------------------------------------------


def whole(labs: list[Row], people: list[Row]) -> dict[str, Any]:
    """The survey with its parts joined, in the words it uses."""
    return {"built": DAY, "labs": labs, "people": people}


def joined_lab(name: str, *leaders: Row, **more: Any) -> Row:
    given = lab(name)
    return {
        "name": name,
        "other_names": [],
        "kind": "lab",
        "url": given["lab_url"],
        "other_urls": [],
        "leaders": list(leaders),
        "home_unit": "Computer Science",
        "units": [
            "Computer Science",
            "home department: Statistics",
            "Medicine (section not stated)",
        ],
        "org": "UChicago",
        "status": "active",
        "fields": ["AI and machine learning"],
        "works_on": "How tides behave.",
        "recent": None,
        "undergrads": None,
        "art_software": None,
        "evidence_urls": ["https://cs.uchicago.edu/labs", "https://cs.uchicago.edu/more"],
    } | more


def joined_person(ref: str, name: str, **more: Any) -> Row:
    return {
        "id": ref,
        "name": name,
        "other_names": [],
        "title": "Professor",
        "home_unit": "Computer Science",
        "units": ["Computer Science"],
        "org": "UChicago",
        "joint_with": [],
        "status": "active",
        "labs": [],
        "homepage": None,
        "profile_urls": [
            f"https://cs.uchicago.edu/people/{ref}",
            "https://dsi.uchicago.edu/" + ref,
        ],
        "fields": ["AI and machine learning"],
        "works_on": "Tides.",
        "art_software": None,
        "undergrads": None,
        "atlr": {"present": "yes", "ids": [f"id-{ref}"]},
        "evidence_urls": ["https://cs.uchicago.edu/people"],
    } | more


def test_D005_the_finished_survey_is_read_and_its_parts_only_say_what_was_covered(
    tmp_path: Path,
) -> None:
    """Its rows say "name" and "url" where a part says "lab_name" and "lab_url": read as a part it gave
    no lab at all, and the directory was replaced with less."""
    said = "We welcome undergraduates."
    art = [
        {"kind": "tools for artists", "evidence": None},
        {"kind": "tools for artists", "evidence": "Brushes."},
    ]
    data = whole(
        [
            joined_lab(
                "Lantern Lab",
                {"id": "p1", "name": "Ivo Brask", "role": None},
                {"id": "p2", "name": "Bo Reed", "role": "executive director"},
                other_names=["Lantern Light Lab"],
                undergrads=said,
                recent={"date": "2026-11-04", "what": "A paper", "source": "https://t.example.org/1"},
                art_software=art,
            ),
            joined_lab("Dune Lab", recent={"date": "2026-11", "what": "x", "source": "lab website"}),
            joined_lab("Far Lab", org="not stated"),
            joined_lab("Reef Lab", org="Tidewater University, edited by UChicago faculty"),
        ],
        [
            joined_person("p1", "Ivo Brask", other_names=["Ivo T. Brask"], joint_with=["TTIC"]),
            joined_person("p2", "Bo Reed", org="visiting fellow", atlr={"present": "name only", "ids": ["x"]}),
            joined_person("p3", "Ivo Brask", home_unit="Law", units=["Law"], status="left", org="Fermilab"),
        ],
    )  # fmt: skip
    part = {
        "generated": DAY,
        "labs": [lab("Old Lab"), lab("Lantern Lab", undergrads=said, undergrads_url="https://l.example.org/join")],
        "people": [person("Nobody Else")],
        "sources": [{"url": "https://cs.uchicago.edu/people", "unit": "CS", "state": "complete"}],
    }  # fmt: skip
    for name, raw in {"directory": data, "cs": part, "gaps": {"labs_missing": []}}.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(raw))
    out, report = collect(sorted(tmp_path.glob("*.json")), [], F, {})
    by = {x["name"]: x for x in out["labs"]}
    assert set(by) == {"Lantern Lab", "Dune Lab"}
    lantern = by["Lantern Lab"]
    assert lantern["aka"] == ["Lantern Light Lab"] and lantern["checked"] == DAY
    assert lantern["units"] == ["Computer Science", "Statistics", "Medicine"]
    assert lantern["undergrads"]["url"] == "https://l.example.org/join"
    assert (
        lantern["recent"][0]["url"] == "https://t.example.org/1" and by["Dune Lab"]["recent"] == []
    )
    assert lantern["art_software"]["evidence"] == "Brushes."
    assert "https://cs.uchicago.edu/more" in lantern["sources"]
    wei, bo = lantern["leaders"]  # the entry it points at, not the other Ivo Brask
    assert (wei["ids"], wei["aka"], wei["units"]) == (
        ["id-p1"],
        ["Ivo T. Brask"],
        ["Computer Science"],
    )
    assert (bo["role"], bo["ids"]) == ("staff", [])  # found by name only is not found
    people = {(p["name"], *p["units"]): p for p in out["people"]}
    assert people["Ivo Brask", "Computer Science"]["joint"] == ["TTIC"]
    left = people["Ivo Brask", "Law"]
    assert (left["org"], left["joint"], left["post"]) == ("Fermilab", ["Fermilab"], False)
    assert not people["Bo Reed", "Computer Science"]["elsewhere"]
    assert out["coverage"]["read"] == 1
    assert "gaps.json: not read, it is no part of the survey" in report.notes
    assert {x["name"]: x["why"] for x in out["left_out"]} == {
        "Far Lab": "nobody says where",
        "Reef Lab": "at another university",
    }


def test_rows_nobody_understands_stop_the_import(tmp_path: Path) -> None:
    strange = {"labs": [{"title": "Tide Lab"}, {"title": "Dune Lab"}], "people": []}
    with pytest.raises(ValueError, match="only 0 of 2 labs have a name.*nothing was changed"):
        run(tmp_path, strange)
    finished = whole([joined_lab("Tide Lab")], [])
    with pytest.raises(ValueError, match="two finished surveys"):
        run(tmp_path, finished, finished)


# ---- one lab, also inside one part ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b", "count"),
    [
        # one site and the same leader in one part: one lab under two names
        (("Tide Memory Lab", "https://m.example.org", ["Corwin Tarwyk"]),
         ("Shore Lab", "https://m.example.org/", ["Corwin Tarwyk"]), 1),
        # a second leader: two labs of one building can share a site
        (("Tide Memory Lab", "https://m.example.org", ["Corwin Tarwyk"]),
         ("Shore Lab", "https://m.example.org/", ["Corwin Tarwyk", "Anwen Quill"]), 2),
        (("Tide Memory Lab", "https://m.example.org", ["Corwin Tarwyk"]),
         ("Tide Center", "https://m.example.org/", ["Corwin Tarwyk"]), 2),
        # both named for him, one with a word more, and no address against it
        (("Tarwyk Research Group", None, ["Corwin Tarwyk"]),
         ("Tarwyk Sonar Research Group", "https://m.example.org/", ["Corwin Tarwyk"]), 1),
        (("Tarwyk Research Group", "https://a.example.org", ["Corwin Tarwyk"]),
         ("Tarwyk Sonar Research Group", "https://m.example.org/", ["Corwin Tarwyk"]), 2),
        (("Tarwyk Tide Lab", None, ["Corwin Tarwyk"]),
         ("Tarwyk Dune Lab", None, ["Corwin Tarwyk"]), 2),
        # one site under two addresses
        (("Tarwyk Lab", "https://voices.uchicago.edu/tarwyklab/", ["Corwin Tarwyk"]),
         ("Shore Lab", "https://tarwyklab.uchicago.edu/", ["Corwin Tarwyk"]), 1),
        # a lab and a center of one name are two while nothing else joins them
        (("Tidal Lab", None, ["Corwin Tarwyk"]), ("Center for Tidal Research", None, []), 2),
        (("Tide Group, Materials Division", None, ["Corwin Tarwyk"]),
         ("Tide Group", None, ["Corwin Tarwyk"]), 1),
    ],
)  # fmt: skip
def test_D005_D179_a_lab_stands_once(tmp_path: Path, a: Any, b: Any, count: int) -> None:
    rows = [lab(n, *led, lab_url=url) for n, url, led in (a, b)]
    out, _ = run(tmp_path, {"labs": rows})
    assert len(out["labs"]) == count
    if count == 1:
        assert len({out["labs"][0]["name"], *out["labs"][0]["aka"]}) == 2


def test_a_facility_or_workshop_is_listed_when_somebody_leads_it(tmp_path: Path) -> None:
    rows = [
        lab("Tide Media Workshop", "Anwen Quill", kind="workshop"),
        lab("Tide Theory Workshop", kind="workshop"),
        lab("Tide Core", kind="facility"),
        lab("TIDE-9 (Radio Tide Watch)"),  # "radio" inside a name is no broadcast
        lab("Fenn Studio", "Ed Fenn", unit="independent practice of a painter"),
    ]
    out, report = run(tmp_path, {"labs": rows})
    assert {x["name"]: x["org"] for x in out["labs"]} == {
        "Tide Media Workshop": "UChicago",
        "TIDE-9 (Radio Tide Watch)": "UChicago",
        "Fenn Studio": "Independent",
    }
    assert dict(report.left_out) == {"graduate workshop": 1, "core or shared facility": 1}


def test_who_leads_a_part_of_a_lab_does_not_lead_it(tmp_path: Path) -> None:
    ours = {"lab_name": "Tide Lab", "lab_url": "https://tidelab.example.org"}
    people = [
        person("Bo Reed", **ours, role_in_lab="Dune Program Student Lead"),
        person("Cy Dunn", **ours, role_in_lab="co-lead"),
    ]
    out, _ = run(tmp_path, {"labs": [lab("Tide Lab", "Anwen Quill")], "people": people})
    members = {m["name"]: m["role"] for m in out["labs"][0]["members"]}
    assert members == {"Bo Reed": "staff", "Cy Dunn": "leader"}


# ---- by hand --------------------------------------------------------------------------------------


def test_a_hand_can_merge_name_the_kind_and_say_the_leader_left(tmp_path: Path) -> None:
    site = "https://tide.example.org/"
    out, _ = run(
        tmp_path,
        {
            "labs": [
                lab("Tide Lab", "Anwen Quill", lab_url=site, works_on=None),
                lab("Shore Lab", "Bo Reed"),
                lab("Tarwyk Lab", "Corwin Tarwyk", status="leader has left"),
                lab("Tarwyk Lab", "Delphine Tarwyk", lab_url="https://d.example.org/"),
                lab("Tide Society", kind="student group"),
                lab("Repo Team", org="not stated"),
            ],
            "people": [
                person("Bo Reed", lab_name="Tide Lab", lab_url=site),
                person("Anwen Quill", atlr_ids=["a1"]),
                person("Annie Quill"),
            ],
        },
        fixes={
            "lab": [
                {"name": "Tide Lab", "merge": [{"name": "Shore Lab", "leader": "Bo Reed"}], "aka": ["TL"]},
                {"name": "Tarwyk Lab", "leader": "Corwin Tarwyk", "status": "active"},
                {"name": "Tarwyk Lab", "site": "https://d.example.org", "status": "inactive"},
                {"name": "Tide Society", "kind": "museum"},
                {"name": "Repo Team", "to_org": "Argonne National Laboratory"},
            ],
            "person": [{"name": "Anwen Quill", "merge": ["Annie Quill"], "same": ["a1", "a2"]}],
            "not_ours": [{"name": "Gone Lab"}],
        },
    )  # fmt: skip
    by = {(x["name"], x["leaders"][0]["name"] if x["leaders"] else None): x for x in out["labs"]}
    tide = by["Tide Lab", "Anwen Quill"]
    assert [p["name"] for p in tide["leaders"]] == ["Anwen Quill", "Bo Reed"]
    assert tide["members"] == [] and tide["works_on"] == "How tides behave."
    assert tide["aka"] == ["Shore Lab", "TL"]
    corwin, delphine = by["Tarwyk Lab", "Corwin Tarwyk"], by["Tarwyk Lab", "Delphine Tarwyk"]
    assert (corwin["past"], corwin["status_by_hand"]) == (None, True)
    assert delphine["past"] == "inactive"
    assert (
        by["Tide Society", None]["kind"] == "museum" and by["Repo Team", None]["org"] == "Argonne"
    )
    ann = next(p for p in out["people"] if p["name"] == "Anwen Quill")
    assert (ann["ids"], ann["same"], ann["aka"]) == (["a1", "a2"], ["a1", "a2"], ["Annie Quill"])
    assert "Annie Quill" not in {p["name"] for p in out["people"]}
    assert out["left_out"] == [{"why": "by hand", "name": "Gone Lab"}]


def test_a_hand_says_how_a_lab_stands_with_undergraduates(tmp_path: Path) -> None:
    """The rule read "We love working with undergraduates" as "has" beside a page that invites them, and a
    welcome to one student years ago as an invitation. What somebody read on the page wins."""
    page = "https://tide.example.org/join"
    asks = {
        "quote": "Undergraduates should email Anwen Quill.",
        "url": page,
        "checked": "2026-12-22",
    }
    listed = {
        "quote": "In the college's 2025 list: paid work.",
        "url": page,
        "checked": "2026-12-21",
    }
    out, _ = run(
        tmp_path,
        {
            "labs": [
                lab("Tide Lab", undergrads="We love working with undergraduates.",
                    how_to_join="Write to us."),
                lab("Dune Lab", undergrads="Welcome to our new undergrad Bo Reed!"),
                lab("Shore Lab", how_to_join="Join us."),
                lab("Moor Lab", undergrads="We invite undergraduates."),
                lab("Fen Lab"),
            ]
        },
        fixes={
            "lab": [
                {"name": "Tide Lab", "undergrads": {"code": "open", **asks}, "how_to_join": asks},
                {"name": "Dune Lab", "undergrads": {"code": "blank", "checked": "2026-12-22"}},
                {"name": "Shore Lab", "undergrads": {"code": "open", "own": False, **listed}},
                {"name": "Moor Lab", "aka": ["ML"]},
                {"name": "Fen Lab", "merge": ["Moor Lab"], "undergrads": {"code": "had", **asks}},
            ]
        },
    )  # fmt: skip
    by = {x["name"]: x for x in out["labs"]}
    assert by["Tide Lab"]["undergrads"] == {"code": "open", "own": True, **asks}
    assert by["Tide Lab"]["how_to_join"] == {"own": True, **asks}
    assert by["Dune Lab"]["undergrads"] == {
        "code": "–", "quote": None, "url": None, "checked": "2026-12-22",
    }  # fmt: skip
    assert by["Shore Lab"]["undergrads"] == {"code": "open", "own": False, **listed}
    assert by["Shore Lab"]["how_to_join"]["quote"] == "Join us."  # not in the fix: as it was
    assert by["Fen Lab"]["undergrads"]["code"] == "had"  # also over the row merged into it


def test_a_hand_takes_two_organizations_apart(tmp_path: Path) -> None:
    """The survey had read the Harbor Exchange and the Harbor Institute as one: the row had the site of
    one, the leaders of both and the news of either."""
    ex, inst = "https://harborexchange.example.org/", "https://harbor.example.edu/"
    row = joined_lab(
        "Harbor Institute",
        {"name": "Anwen Quill"},
        {"name": "Bo Reed"},
        url=ex,
        other_urls=[inst],
        other_names=["Harbor Exchange", "Harbor Exchange (HX)", "Tide Institute"],
        evidence_urls=[inst + "staff", ex + "about"],
        kind="center or institute",
        units=["Computer Science", "Harbor Exchange"],
        recent={"date": "2026-11-02", "what": "Harbor Exchange opens", "source": ex + "n"},
    )
    people = [
        joined_person("p1", "Anwen Quill"),
        joined_person(
            "p2", "Cy Dunn", labs=[{"name": "Harbor Exchange", "url": ex, "role": "leader"}]
        ),
        joined_person("p3", "Di Marsh", labs=[{"name": "Harbor Institute", "role": "member"}]),
    ]
    fix = {
        "name": "Harbor Institute",
        "url": inst,
        "leaders": ["Anwen Quill"],
        "split": [{"name": "Harbor Exchange", "url": ex, "leaders": ["Anwen Quill", "Bo Reed"],
                   "works_on": "Joins harbors."}],
    }  # fmt: skip
    path = tmp_path / "directory.json"
    path.write_text(json.dumps(whole([row], people)))
    out, _ = collect([path], [], F, {"lab": [fix]})
    by = {r["name"]: r for r in out["labs"]}
    a, b = by["Harbor Institute"], by["Harbor Exchange"]
    assert (a["url"], a["aka"], b["url"], b["aka"]) == (
        inst, ["Tide Institute"], ex, ["Harbor Exchange (HX)"],
    )  # fmt: skip
    assert [[p["name"] for p in r["leaders"]] for r in (a, b)] == [
        ["Anwen Quill"],
        ["Anwen Quill", "Bo Reed"],
    ]
    assert b["leaders"][0]["pages"]  # found among the people like any other leader
    assert [[m["name"] for m in r["members"]] for r in (a, b)] == [["Di Marsh"], ["Cy Dunn"]]
    assert b["members"][0]["role"] == "staff"  # she led it once: the hand has the last word
    assert a["units"] == b["units"] == ["Computer Science"]
    assert ([e["what"] for e in b["recent"]], a["recent"]) == (["Harbor Exchange opens"], [])
    assert a["sources"] == [inst + "staff", inst] and b["sources"] == [ex, ex + "about"]
    assert (b["org"], b["kind"], b["fields"], b["works_on"]) == (
        a["org"], a["kind"], a["fields"], "Joins harbors.",
    )  # fmt: skip
    with pytest.raises(ValueError, match="needs a url"):
        collect([path], [], F, {"lab": [fix | {"split": [{"name": "Harbor Exchange"}]}]})
