"""One row per repeating event (``atelier.series``). Invented events."""

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from atelier.models import Opportunity, OppType, Status, make_opportunity
from atelier.series import dates_ahead, fold_series, series_id, series_name

TODAY = date(2026, 12, 22)


def event(title: str, day: date | None, n: int, **kw: Any) -> Opportunity:
    item = make_opportunity(
        type=OppType.EVENT,
        title=title,
        today=TODAY,
        source_urls=(f"https://events.example.edu/{n}",),
    )
    kw.setdefault("organisation", "Harbor Gallery")
    return replace(item, id=f"{n:016d}", deadline=day, **kw)


def test_an_exhibition_is_one_thing_to_rate_and_each_day_knows_its_dates() -> None:
    days = [date(2026, 12, 24), date(2026, 12, 23), date(2026, 12, 26)]
    shows = [event("Paper Boats", d, n) for n, d in enumerate(days, 1)]
    shows[0] = replace(shows[0], former_ids=("old",))
    other = event("A Talk on Tides", date(2026, 12, 25), 9)
    items = [shows[0], other, *shows[1:]]
    out, dates = fold_series(items, TODAY), dates_ahead(items, TODAY)
    assert [i.title for i in out] == ["Paper Boats", "A Talk on Tides"]
    row = out[0]
    assert row.id == shows[2].id and row.deadline == date(2026, 12, 23)
    assert set(row.merged_ids) == {shows[0].id, shows[1].id} and row.former_ids == ("old",)
    assert [d["date"] for d in dates[row.id]] == ["2026-12-23", "2026-12-24", "2026-12-26"]
    assert dates[row.id][0]["url"] == "https://events.example.edu/2"
    assert set(dates) == {i.id for i in shows}
    assert dates[shows[0].id] == dates[row.id]


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Grant Hour, January 14, 2027", "Grant Hour – 26 January 2027", True),
        ("Knots 101 (Session 1)", "Knots 101 (Session 2)", True),
        ("Knots, Part 1", "Knots, Part 2", False),
        ("Tuesday Tea", "Thursday Tea", True),
    ],
)
def test_a_name_is_compared_without_its_own_date(a: str, b: str, same: bool) -> None:
    assert (series_name(a) == series_name(b)) is same
    day = date(2027, 1, 14)
    assert (series_id(event(a, day, 1)) == series_id(event(b, None, 2))) is same


def test_contests_programs_and_bare_dates_belong_to_no_event() -> None:
    day = date(2027, 1, 14)
    assert series_id(event("Kite Hack", day, 1, opp_type="hackathon")) is None
    assert series_id(event("2027", day, 1)) is None
    assert series_id(replace(event("Kites", day, 1), type=OppType.FUNDING)) is None


def test_what_is_no_series_stays_as_it_is() -> None:
    day, later = date(2026, 12, 24), date(2026, 12, 30)
    items = [
        event("Paper Boats", day, 1),
        event("Paper Boats", day, 2),  # the same day twice is no second date
        event("Kite Hack", day, 3, opp_type="hackathon"),
        event("Kite Hack", later, 4, opp_type="hackathon"),
        event("Old Show", date(2026, 12, 1), 5),
        event("Old Show", later, 6),
        event("Tea", None, 7),
        event("Tea", later, 8),
        event("Sing", day, 9, organisation="East Choir"),
        event("Sing", later, 10, organisation="West Choir"),
        event("Gone", day, 11, status=Status.DISMISSED),
        event("Gone", later, 12),
        event("2027", day, 13),
        event("2027", later, 14),
    ]
    assert fold_series(items, TODAY) == items and dates_ahead(items, TODAY) == {}
