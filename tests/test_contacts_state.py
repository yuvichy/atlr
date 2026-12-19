"""Contacts and research-activity fields on items (models + state round trip)."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_SEARCH,
    LAB_VERIFIED,
    Contacts,
    OppType,
    make_opportunity,
)
from atelier.state import contacts_from_json, load_state, save_state

TODAY = date(2026, 12, 19)


def test_defaults_are_unknown() -> None:
    item = make_opportunity(type=OppType.LAB, title="Ada Lovelace", today=TODAY)
    assert item.contacts is None
    assert item.research_active is None
    assert item.research_evidence == ()
    empty = Contacts()
    assert empty.email is None and empty.lab_url is None and empty.lab_status is None
    assert empty.page_read is False


def test_lab_status_labels() -> None:
    assert LAB_FROM_SEARCH == "unverified (found by search)"
    assert LAB_FROM_PAGE == "on profile page"


def test_round_trip(tmp_path: Path) -> None:
    base = make_opportunity(type=OppType.LAB, title="Ada Lovelace", today=TODAY)
    full = replace(
        base,
        contacts=Contacts(
            email="brumalt@uchicago.edu",
            email_url="https://dept.uchicago.edu/azra",
            lab_url="https://azra-lab.uchicago.edu",
            lab_status=LAB_FROM_PAGE,
            page_url="https://dept.uchicago.edu/azra",
            title="Professor of Mathematics",
            lab_name="Azra Lab",
            lab_name_status=LAB_VERIFIED,
            page_read=True,
            research_text=True,
            checked=TODAY,
        ),
        research_active=True,
        research_evidence=("3 works since 2023 (OpenAlex)",),
    )
    off = replace(base, id="other", research_active=False)
    path = tmp_path / "state.json"
    save_state(path, [full, off, base])
    assert load_state(path, today=TODAY, warnings=[]) == [full, off, base]


def test_old_files_load_with_defaults(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 1, "items": [{"type": "lab", "title": "T"}]}))
    (got,) = load_state(path, today=TODAY, warnings=[])
    assert got.contacts is None and got.research_active is None and got.research_evidence == ()


def test_contacts_from_json_partial_and_null() -> None:
    assert contacts_from_json(None) is None
    got = contacts_from_json({"email": "a@b.edu", "checked": None})
    assert got == Contacts(email="a@b.edu")


@pytest.mark.parametrize(
    "raw",
    [
        [],
        {"email": 3},
        {"page_read": "yes"},
        {"research_text": 1},
        {"checked": "not a date"},
        {"undergrads": "maybe"},
        {"undergrad_quote": 5},
        {"research_email": 5},
    ],
)
def test_contacts_from_json_rejects_bad_values(raw: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        contacts_from_json(raw)


@pytest.mark.parametrize(
    "field,value",
    [("research_active", "yes"), ("research_evidence", "x"), ("contacts", {"email": 1})],
)
def test_bad_research_fields_back_up_state(tmp_path: Path, field: str, value: object) -> None:
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps({"version": 1, "items": [{"type": "lab", "title": "T", field: value}]})
    )
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


def test_contacts_from_json_drops_non_web_links() -> None:
    got = contacts_from_json(
        {"lab_url": "javascript:alert(1)", "page_url": "file:///etc/passwd", "email_url": "x"}
    )
    assert got == Contacts()
    ok = contacts_from_json({"lab_url": "https://lab.example"})
    assert ok == Contacts(lab_url="https://lab.example")


def test_researched_undergrad_stance_round_trips() -> None:
    raw = {
        "lab_url": "https://lab.example",
        "undergrads": "welcomes",
        "undergrad_quote": "Q.",
        "research_lab_url": "https://other.example",
        "research_email": "a@lab.example",
    }
    assert contacts_from_json(raw) == Contacts(
        lab_url="https://lab.example",
        undergrads="welcomes",
        undergrad_quote="Q.",
        research_lab_url="https://other.example",
        research_email="a@lab.example",
    )
    assert contacts_from_json({"research_lab_url": "javascript:x"}) == Contacts()
