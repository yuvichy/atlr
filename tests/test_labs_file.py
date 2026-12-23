"""The hand-verified labs file (``atelier.enrich.labs_file``, ``private-data/labs.toml``).

Every person, lab and host here is invented (``*.example.edu`` / ``*.example.org``)."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.enrich import labs_file as lf
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_RESEARCH,
    LAB_FROM_SEARCH,
    LAB_NAMED_ON_PAGE,
    LAB_VERIFIED,
    Contacts,
    OppType,
    make_opportunity,
)
from atelier.pipeline import Paths

TODAY = date(2026, 12, 22)
LAB = "https://lantern.example.org/"
ANN = make_opportunity(
    type=OppType.LAB,
    title="Anwen Quill",
    today=TODAY,
    id="ann1",
    contact_name="Anwen Quill",
    contact_url="https://dept.example.edu/people/ann-quill",
)
BEN = replace(
    ANN, id="ben1", title="Bram Marsh", contact_name="Bram Marsh", former_ids=("benold", "both")
)
CLEO = replace(
    ANN, id="cleo1", title="Cleo Finch", contact_name="Cleo Finch", merged_ids=("cleo2", "both")
)
ITEMS = [ANN, BEN, CLEO]


def row(**over: str | None) -> str:
    """One ``[[person]]`` block; a value is raw TOML, None leaves the key out."""
    fields: dict[str, str | None] = {
        "id": '"ann1"',
        "name": '"Anwen Quill"',
        "lab_name": '"Lantern Lab"',
        "lab_url": f'"{LAB}"',
        "role": '"leader"',
        "evidence_url": '"https://lantern.example.org/team/"',
        "checked": "2026-12-22",
        **over,
    }
    return "[[person]]\n" + "".join(f"{k} = {v}\n" for k, v in fields.items() if v is not None)


def load(tmp_path: Path, *rows: str) -> tuple[lf.Labs | None, list[str]]:
    path = tmp_path / "labs.toml"
    path.write_text("\n".join(rows), encoding="utf-8")
    warnings: list[str] = []
    return lf.load_labs(path, ITEMS, warnings=warnings), warnings


def test_paths_keep_the_labs_with_the_private_data(tmp_path: Path) -> None:
    assert Paths.under(tmp_path).labs == tmp_path / "private-data" / "labs.toml"


def test_a_valid_row(tmp_path: Path) -> None:
    labs, warnings = load(tmp_path, row())
    want = lf.LabRow("Lantern Lab", LAB, "leader", "https://lantern.example.org/team/", TODAY)
    assert (labs, warnings) == ({"ann1": (want,)}, [])


def test_a_row_without_a_link_keeps_the_name(tmp_path: Path) -> None:
    labs, warnings = load(
        tmp_path, row(lab_url=None), row(id='"ben1"', name='"Bram Marsh"', lab_url='""')
    )
    assert labs is not None and warnings == []
    assert [labs[k][0].lab_url for k in ("ann1", "ben1")] == [None, None]


def test_old_and_merged_ids_name_the_current_person(tmp_path: Path) -> None:
    labs, warnings = load(
        tmp_path, row(id='"benold"', name='"Bram Marsh"'), row(id='"cleo2"', name='"Cleo Finch"')
    )
    assert labs is not None and set(labs) == {"ben1", "cleo1"} and warnings == []


def test_one_person_can_have_several_rows_in_file_order(tmp_path: Path) -> None:
    labs, _ = load(tmp_path, row(role='"member"'), row(lab_name='"Quill Group"'))
    assert labs is not None
    assert [(r.lab_name, r.role) for r in labs["ann1"]] == [
        ("Lantern Lab", "member"),
        ("Quill Group", "leader"),
    ]


def test_a_member_page_is_trimmed_and_http_upgraded(tmp_path: Path) -> None:
    labs, warnings = load(tmp_path, row(lab_url='"http://lantern-lab.example.edu/people/ann.html"'))
    assert labs is not None and warnings == []
    assert labs["ann1"][0].lab_url == "https://lantern-lab.example.edu/"


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        (row(id='"nobody"'), "unknown person id"),
        (row(id="7"), "unknown person id"),
        (row(id='["ann1"]'), "unknown person id"),
        (row(id=None), "unknown person id"),
        (row(id='"both"'), "old id names more than one person"),
        (row(name=None), "name missing"),
        (row(name='"Anwen Other"'), "name does not match id"),
        (row(lab_name=None), "lab_name missing"),
        (row(lab_name='"' + "x" * 121 + '"'), "lab_name is over 120 characters"),
        (row(role=None), "unknown role None"),
        (row(role='"boss"'), "unknown role 'boss'"),
        (row(role='["leader"]'), "unknown role ['leader']"),
        (row(lab_url="7"), "lab_url is not text"),
        (row(lab_url='"https://127.0.0.1/"'), "not a public https link"),
        (row(lab_url='"https://dept.example.edu/people/x/"'), "a directory or department"),
        (row(evidence_url=None), "evidence_url missing or not a public link"),
        (row(evidence_url='"https://localhost/x"'), "evidence_url missing or not a public link"),
        (row(checked=None), "checked is not a day"),
        (row(checked='"2026-12-22"'), "checked is not a day"),
        (row(checked="2026-12-22T10:00:00"), "checked is not a day"),
        ("person = [7]", "not a [[person]] table"),
    ],
)
def test_a_bad_row_is_left_out_with_its_reason(tmp_path: Path, bad: str, why: str) -> None:
    labs, warnings = load(tmp_path, bad)
    assert labs == {}
    assert len(warnings) == 1 and warnings[0].startswith("labs.toml: ") and why in warnings[0]


def test_a_bad_row_does_not_stop_the_others(tmp_path: Path) -> None:
    labs, warnings = load(tmp_path, row(id='"nobody"'), row())
    assert labs is not None and set(labs) == {"ann1"} and len(warnings) == 1


def test_a_missing_file_is_empty(tmp_path: Path) -> None:
    warnings: list[str] = []
    assert lf.load_labs(tmp_path / "labs.toml", ITEMS, warnings=warnings) == {}
    assert warnings == []


def test_a_file_without_rows_is_empty(tmp_path: Path) -> None:
    assert load(tmp_path, "# nobody yet\n") == ({}, [])


@pytest.mark.parametrize("text", ["not toml", 'person = "x"'])
def test_a_broken_file_warns_and_is_left_in_place(tmp_path: Path, text: str) -> None:
    labs, warnings = load(tmp_path, text)
    assert labs is None
    assert len(warnings) == 1 and warnings[0].startswith("labs.toml: not used")
    assert (tmp_path / "labs.toml").read_text() == text


def test_an_unreadable_file_warns(tmp_path: Path) -> None:
    warnings: list[str] = []
    assert lf.load_labs(tmp_path, ITEMS, warnings=warnings) is None
    assert len(warnings) == 1


# ---- laying the rows over the people ---------------------------------------------------------

LEAD = lf.LabRow("Lantern Lab", LAB, "leader", "https://lantern.example.org/team/", TODAY)
FOUND = Contacts(
    email="ann.quill@example.edu",
    lab_url="https://dept.example.edu/directory/ann",
    lab_status=LAB_FROM_PAGE,
    page_read=True,
    undergrads="welcomes",
    undergrad_quote="Undergraduates welcome.",
    research_lab_url="https://other.example.org/",
    research_email="ann@example.edu",
)


@pytest.mark.parametrize(
    "status", [LAB_FROM_PAGE, LAB_FROM_SEARCH, LAB_NAMED_ON_PAGE, LAB_FROM_RESEARCH]
)
def test_a_leader_row_beats_every_collected_link_and_keeps_the_rest(status: str) -> None:
    ann = replace(ANN, contacts=replace(FOUND, lab_status=status))
    [got, ben] = lf.apply_labs([ann, BEN], {"ann1": (LEAD,)})
    assert got.contacts == replace(
        FOUND,
        lab_url=LAB,
        lab_status=LAB_VERIFIED,
        lab_name="Lantern Lab",
        lab_name_status=LAB_VERIFIED,
    )
    assert ben is BEN


def test_a_leader_without_contacts_gets_them() -> None:
    [got] = lf.apply_labs([ANN], {"ann1": (LEAD,)})
    assert got.contacts is not None and got.contacts.lab_url == LAB


def test_a_leader_row_without_a_link_names_the_lab_and_keeps_the_collected_link() -> None:
    ann = replace(ANN, contacts=FOUND)
    [got] = lf.apply_labs([ann], {"ann1": (replace(LEAD, lab_url=None),)})
    assert got.contacts == replace(FOUND, lab_name="Lantern Lab", lab_name_status=LAB_VERIFIED)


@pytest.mark.parametrize("role", [r for r in lf.ROLES if r != lf.LEADER])
def test_other_roles_leave_the_contacts_alone(role: str) -> None:
    ann = replace(ANN, contacts=FOUND)
    assert lf.apply_labs([ann], {"ann1": (replace(LEAD, role=role),)}) == [ann]


def test_of_several_labs_led_the_first_with_a_link_is_theirs() -> None:
    bare = replace(LEAD, lab_name="Quill Center", lab_url=None)
    member = replace(LEAD, lab_name="Big Center", role="member")
    second = replace(LEAD, lab_name="Second Lab", lab_url="https://second.example.org/")
    [got] = lf.apply_labs([ANN], {"ann1": (member, bare, LEAD, second)})
    assert got.contacts is not None and got.contacts.lab_name == "Lantern Lab"


def test_clearing_takes_back_only_what_was_verified_by_hand() -> None:
    ann = replace(ANN, contacts=FOUND)
    [linked] = lf.apply_labs([ann], {"ann1": (LEAD,)})
    [named] = lf.apply_labs([ann], {"ann1": (replace(LEAD, lab_url=None),)})
    page_named = replace(ANN, contacts=replace(FOUND, lab_name="Old Lab"))
    assert lf.clear_labs([linked, named, page_named, BEN]) == [
        replace(ann, contacts=replace(FOUND, lab_url=None, lab_status=None)),
        ann,
        page_named,
        BEN,
    ]


def test_rebuilt_contacts_get_back_only_the_labs_verified_by_hand() -> None:
    ann, ben = replace(ANN, contacts=FOUND), replace(BEN, contacts=FOUND)
    [linked] = lf.apply_labs([ann], {"ann1": (LEAD,)})
    [named] = lf.apply_labs([ann], {"ann1": (replace(LEAD, lab_url=None),)})
    assert lf.keep_labs([ann, ben], [linked, ben]) == [linked, ben]
    assert lf.keep_labs([ann], [named]) == [named]
    assert lf.keep_labs([ann], []) == [ann]
    # contacts that could not be read again, and a person whose id has changed since
    [bare] = lf.keep_labs([ANN], [linked])
    assert bare.contacts is not None and bare.contacts.lab_url == LAB
    moved = replace(ann, id="ann2", former_ids=("ann1",))
    [got] = lf.keep_labs([moved], [linked])
    assert got.id == "ann2" and got.contacts == linked.contacts
    # someone no longer listed is left out
    assert lf.keep_labs([ben], [linked]) == [ben]
