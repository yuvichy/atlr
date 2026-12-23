"""A program with several rounds shows the next one still open (``rounds`` of a catalogue entry,
``normalize.next_round``). Every name is invented."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import items_by_title, make_env, setup_root

from atelier.assess import assess
from atelier.catalogue import SOURCE_NAME, Catalogue, catalogue_items, load_catalogue
from atelier.confirm import apply_reading
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    PageReading,
    Round,
    Status,
    make_opportunity,
)
from atelier.normalize import apply_status, merge_duplicates, next_round, refresh_deadline
from atelier.pipeline import Paths, run_full, run_light
from atelier.state import load_state, save_state

ENTRY = """
[[opportunity]]
id = "invented-course"
ref = "1.1"
name = "Invented Kite Course"
organisation = "Invented Club"
category = "ai_safety"
kind = "position"
url = "https://course.example.org/"
description = "A course"
eligibility = "Open"
first_year = "yes"
status = "open"
track = "listing"
verified = 2026-12-18
deadline_kind = "real"
"""
THREE = """rounds = [
  [2027-02-09, "third"],
  [2027-01-04, "first"],
  [2027-01-21T23:59:00-12:00, "second"],
]
"""
JAN4, JAN21, FEB9 = date(2027, 1, 4), date(2027, 1, 21), date(2027, 2, 9)
AOE = "2027-01-21T23:59:00-12:00"


def load(tmp_path: Path, extra: str) -> Catalogue:
    path = tmp_path / "opportunities.toml"
    path.write_text(ENTRY + extra, encoding="utf-8")
    return load_catalogue(path)


def item(tmp_path: Path, today: date, extra: str = THREE) -> Opportunity:
    (found,) = catalogue_items(load(tmp_path, extra), today)
    return found


def test_the_next_open_round_is_the_deadline(tmp_path: Path) -> None:
    first = item(tmp_path, date(2026, 12, 23))
    assert [(r.day, r.word) for r in first.rounds] == [
        (JAN4, "first"),
        (JAN21, "second"),
        (FEB9, "third"),
    ]
    assert first.deadline == JAN4 and first.deadline_kind is DeadlineKind.REAL
    assert item(tmp_path, JAN4).deadline == JAN4  # open through its day
    assert item(tmp_path, date(2027, 1, 5)).deadline == JAN21
    # 11:59 PM anywhere on Earth is the next day here
    assert item(tmp_path, date(2027, 1, 22)).deadline == JAN21
    assert item(tmp_path, date(2027, 1, 23)).deadline == FEB9
    assert item(tmp_path, date(2027, 3, 1)).deadline == FEB9  # the last one stands, passed


def test_an_entry_without_rounds_is_as_before(tmp_path: Path) -> None:
    old = item(tmp_path, date(2027, 1, 5), "deadline = 2027-01-04\n")
    assert old.deadline == JAN4 and old.rounds == ()
    (past,) = apply_status([old], date(2027, 1, 5))
    assert past.status is Status.PAST and past.deadline == JAN4


def test_a_deadline_that_is_no_round_is_one_more(tmp_path: Path) -> None:
    extra = 'deadline = 2027-01-04\nrounds = [[2027-02-09, "last"]]\n'
    assert item(tmp_path, date(2026, 12, 23), extra).rounds == (Round(JAN4), Round(FEB9, "last"))
    same = 'deadline = 2027-02-09\nrounds = [[2027-02-09, "last"]]\n'
    assert item(tmp_path, date(2026, 12, 23), same).rounds == (Round(FEB9, "last"),)


@pytest.mark.parametrize(
    ("rounds", "message"),
    [
        ('"soon"', "rounds must be a list"),
        ("[2027-01-04]", "a date and a word"),
        ("[[2027-01-04]]", "a date and a word"),
        ('[[2027-01-04, ""]]', "a date and a word"),
        ("[[2027-01-04, 1]]", "a date and a word"),
        ('[["Jan 4", "first"]]', "must close on a date"),
        ('[[2027-01-04T17:00:00, "first"]]', "needs its zone"),
    ],
)
def test_a_wrong_round_is_named(tmp_path: Path, rounds: str, message: str) -> None:
    cat = load(tmp_path, f"rounds = {rounds}\n")
    (found,) = cat.problems
    assert cat.entries == () and found.id == "invented-course" and message in found.reason


def test_a_wrong_deadline_beside_rounds_is_named(tmp_path: Path) -> None:
    extra = 'deadline = 2027-01-04T09:00:00\nrounds = [[2027-02-09, "last"]]\n'
    (found,) = load(tmp_path, extra).problems
    assert "deadline must be a date" in found.reason


# ---- saved, merged with other sources, read again --------------------------------------------


def test_a_saved_program_moves_on_by_itself(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item(tmp_path, date(2026, 12, 23))])
    (saved,) = load_state(path, today=date(2027, 1, 5), warnings=[])
    assert saved.deadline == JAN4 and saved.rounds[1] == Round(JAN21, "second", AOE)
    (out,) = apply_status([saved], date(2027, 1, 5))
    assert (out.deadline, out.status) == (JAN21, Status.ACTIVE)
    (out,) = apply_status([out], date(2027, 1, 22))  # still open anywhere on Earth
    assert (out.deadline, out.status) == (JAN21, Status.ACTIVE)
    (out,) = apply_status([out], date(2027, 2, 10))
    assert (out.deadline, out.status) == (FEB9, Status.PAST)


def test_a_date_that_is_no_round_stands(tmp_path: Path) -> None:
    other = replace(item(tmp_path, JAN4), deadline=date(2027, 1, 6))
    assert next_round(other, date(2027, 1, 10)) == other


@pytest.mark.parametrize(
    "broken", [[3], [{"day": "soon"}], [{"day": "2027-01-04", "at": "x"}], "x"]
)
def test_a_damaged_round_is_a_damaged_state(tmp_path: Path, broken: Any) -> None:
    import json

    path = tmp_path / "state.json"
    save_state(path, [item(tmp_path, JAN4)])
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["items"][0]["rounds"] = broken
    path.write_text(json.dumps(raw), encoding="utf-8")
    warnings: list[str] = []
    assert load_state(path, today=JAN4, warnings=warnings) == [] and warnings


def listing(day: date) -> Opportunity:
    return make_opportunity(
        type=OppType.POSITION,
        title="Invented Kite Course",
        today=day,
        source_urls=("https://course.example.org/",),
        deadline=day,
        deadline_kind=DeadlineKind.REAL,
        sources=("An invented board",),
    )


def test_another_source_naming_a_round_is_no_disagreement(tmp_path: Path) -> None:
    today = date(2027, 1, 5)
    ours = item(tmp_path, today)
    for copies in ([ours, listing(JAN4)], [listing(JAN4), ours], [ours, listing(FEB9)]):
        (out,) = merge_duplicates(copies, today=today)
        assert (out.deadline, out.deadline_kind) == (JAN21, DeadlineKind.REAL)
        assert out.deadline_claims == () and SOURCE_NAME in out.sources
    (out,) = merge_duplicates([ours, listing(date(2027, 1, 20))], today=today)
    assert len(out.deadline_claims) == 2  # a date nobody listed is still said


def test_a_light_refresh_keeps_the_new_rounds(tmp_path: Path) -> None:
    old = item(tmp_path, JAN4, "deadline = 2027-01-04\n")
    out = refresh_deadline(old, item(tmp_path, date(2027, 1, 5)), date(2027, 1, 5))
    assert out.deadline == JAN21 and len(out.rounds) == 3


# ---- what the program's own page said -----------------------------------------------------------


def reading(day: date) -> PageReading:
    return PageReading(
        url="https://course.example.org/",
        checked=date(2027, 1, 2),
        deadline=day,
        deadline_quote="Apply by the day",
        deadline_by="code",
    )


def test_a_page_read_for_one_round_does_not_hold_the_next_back(tmp_path: Path) -> None:
    today = date(2027, 1, 5)
    ours = item(tmp_path, today)
    for day in (JAN4, FEB9):
        out = apply_reading(ours, reading(day), today)
        assert (out.deadline, out.status) == (JAN21, Status.ACTIVE)
    # every round is over: what the page says now is all there is
    (over,) = apply_status([item(tmp_path, date(2027, 3, 1))], date(2027, 3, 1))
    out = apply_reading(over, reading(date(2027, 4, 1)), date(2027, 3, 1))
    assert (out.deadline, out.status) == (date(2027, 4, 1), Status.ACTIVE)


def test_the_time_of_a_round_is_the_deadline_s_time(tmp_path: Path) -> None:
    assert assess(item(tmp_path, date(2027, 1, 5)), None).deadline_at == AOE
    assert assess(item(tmp_path, JAN4), None).deadline_at is None


@pytest.mark.parametrize("run", [run_full, run_light])
def test_a_run_shows_the_next_round(tmp_path: Path, run: Callable[[Paths, Any], Path]) -> None:
    paths = setup_root(tmp_path / "root")
    paths.opportunities.write_text(ENTRY + THREE, encoding="utf-8")
    run_full(paths, make_env(today=JAN4))
    assert items_by_title(paths)["Invented Kite Course"]["deadline"] == "2027-01-04"
    run(paths, make_env(today=JAN4 + timedelta(days=1)))
    shown = items_by_title(paths)["Invented Kite Course"]
    assert (shown["deadline"], shown["status"]) == ("2027-01-21", "active")
    assert shown["assessment"]["deadline_at"] == AOE
    assert shown["rounds"][0] == {"day": "2027-01-04", "word": "first", "at": None}
