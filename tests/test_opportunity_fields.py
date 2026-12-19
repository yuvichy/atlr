"""The opportunity-catalogue fields on items (category, first_year, verified, open_status, ...):
state round trip, merging, identity preference and placeholders."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.models import ORIGINS, DeadlineKind, Opportunity, OppType, make_id, make_opportunity
from atelier.normalize import apply_placeholders, merge_duplicates
from atelier.state import load_state, save_state

TODAY = date(2026, 12, 19)


def item(title: str = "Program", **kw: object) -> Opportunity:
    args: dict[str, object] = {
        "type": OppType.POSITION,
        "title": title,
        "today": TODAY,
        "source_urls": ("https://p.example/program",),
        "sources": ("src",),
    }
    args.update(kw)
    return make_opportunity(**args)  # type: ignore[arg-type]


CATALOGUED = {
    "category": "ai_safety",
    "organisation": "QUILL",
    "description": "Mentored AI safety research",
    "eligibility": "18+",
    "first_year": "yes",
    "verified": "2026-12-18",
    "open_status": "open",
    "cadence": "two cohorts a year",
    "page_changed": date(2026, 12, 19),
    "rec_level": "red",
    "rec_why": "AI safety",
    "application": True,
    "stage": "not started",
    "kit": "2027-01-24-quill.md",
}


def test_new_fields_default_to_nothing() -> None:
    plain = item()
    assert plain.category is None and plain.first_year is None and plain.verified is None
    assert plain.open_status is None and plain.cadence is None and plain.page_changed is None
    assert plain.rec_level is None and plain.rec_why is None
    assert plain.application is False and plain.stage is None and plain.kit is None


def test_catalogue_is_an_origin() -> None:
    assert "catalogue" in ORIGINS
    assert item(origin="catalogue").origin == "catalogue"


def test_new_fields_round_trip_through_the_state(tmp_path: Path) -> None:
    full = replace(item(), **CATALOGUED)  # type: ignore[arg-type]
    path = tmp_path / "state.json"
    save_state(path, [full])
    assert load_state(path, today=TODAY, warnings=[]) == [full]
    raw = json.loads(path.read_text())["items"][0]
    assert raw["page_changed"] == "2026-12-19" and raw["category"] == "ai_safety"


def test_state_written_before_the_catalogue_loads(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item()])
    raw = json.loads(path.read_text())
    for key in CATALOGUED:
        del raw["items"][0][key]
    path.write_text(json.dumps(raw))
    assert load_state(path, today=TODAY, warnings=[]) == [item()]


@pytest.mark.parametrize("field", ["category", "first_year", "kit", "open_status"])
def test_a_non_text_catalogue_field_is_corrupt(tmp_path: Path, field: str) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item()])
    raw = json.loads(path.read_text())
    raw["items"][0][field] = 3
    path.write_text(json.dumps(raw))
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


def test_a_non_boolean_application_is_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item()])
    raw = json.loads(path.read_text())
    raw["items"][0]["application"] = "yes"
    path.write_text(json.dumps(raw))
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []


def test_merging_keeps_the_catalogue_fields_of_either_copy() -> None:
    catalogue = replace(
        item("QUILL Summer 2027", origin="catalogue", id=make_id("catalogue quill")),
        category="ai_safety",
        first_year="yes",
        verified="2026-12-18",
        open_status="open",
        description="Mentored research",
        organisation="QUILL",
        eligibility="18+",
        cadence="twice a year",
        page_changed=date(2026, 12, 19),
    )
    feed = replace(item("QUILL: Summer 2027", origin="parser"), open_status="next_year")
    for order in ([feed, catalogue], [catalogue, feed]):
        (merged,) = merge_duplicates(order, today=TODAY)
        assert merged.id == catalogue.id  # the catalogue names the merged program
        assert merged.title == "QUILL Summer 2027"
        assert merged.category == "ai_safety" and merged.first_year == "yes"
        assert merged.verified == "2026-12-18" and merged.description == "Mentored research"
        assert merged.organisation == "QUILL" and merged.eligibility == "18+"
        assert merged.cadence == "twice a year" and merged.page_changed == date(2026, 12, 19)
    # the base copy's value wins where both have one
    assert merge_duplicates([feed, catalogue], today=TODAY)[0].open_status == "next_year"
    assert merge_duplicates([catalogue, feed], today=TODAY)[0].open_status == "open"


def test_a_directory_copy_still_names_a_merged_group_before_the_catalogue() -> None:
    catalogue = item("Lab", origin="catalogue", id="c", sources=("Opportunity catalogue",))
    directory = item("Lab", origin="directory", id="d")
    (merged,) = merge_duplicates([catalogue, directory], today=TODAY)
    assert merged.id == "d"


@pytest.mark.parametrize("status", ["next_year", "closed"])
def test_programs_closed_this_cycle_get_no_rolling_placeholder(status: str) -> None:
    watch = replace(item(), open_status=status)
    (out,) = apply_placeholders([watch], TODAY)
    assert out.deadline is None and out.deadline_kind is DeadlineKind.NONE


def test_open_undated_programs_get_no_made_up_date() -> None:
    (out,) = apply_placeholders([replace(item(), open_status="rolling")], TODAY)
    assert out.deadline is None and out.deadline_kind is DeadlineKind.NONE


def test_a_program_that_closed_loses_its_old_placeholder() -> None:
    (rolling,) = apply_placeholders([item()], TODAY)
    (out,) = apply_placeholders([replace(rolling, open_status="next_year")], TODAY)
    assert out.deadline is None and out.deadline_kind is DeadlineKind.NONE


def test_a_dated_program_closed_this_cycle_keeps_its_date() -> None:
    dated = replace(item(deadline=date(2026, 10, 30)), open_status="next_year")
    assert apply_placeholders([dated], TODAY) == [dated]


def test_opp_type_and_apply_url_round_trip_and_merge(tmp_path: Path) -> None:
    typed = replace(item(), opp_type="hackathon", apply_url="https://p.example/apply")
    path = tmp_path / "state.json"
    save_state(path, [typed])
    assert load_state(path, today=TODAY, warnings=[]) == [typed]
    other = item("Program", sources=("other",))
    (merged,) = merge_duplicates([other, typed], today=TODAY)
    assert merged.opp_type == "hackathon" and merged.apply_url == "https://p.example/apply"


def test_apply_source_round_trips_and_follows_its_link(tmp_path: Path) -> None:
    found = replace(item(), apply_url="https://p.example/apply", apply_source="search")
    path = tmp_path / "state.json"
    save_state(path, [found])
    assert load_state(path, today=TODAY, warnings=[]) == [found]
    page = replace(
        item("Program", sources=("other",)), apply_url="https://q.example/a", apply_source="page"
    )
    (merged,) = merge_duplicates([page, found], today=TODAY)
    assert (merged.apply_url, merged.apply_source) == ("https://q.example/a", "page")
    bare = item("Program", sources=("other",))
    (merged,) = merge_duplicates([bare, found], today=TODAY)
    assert (merged.apply_url, merged.apply_source) == ("https://p.example/apply", "search")
