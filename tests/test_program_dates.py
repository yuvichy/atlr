"""The program's own dates, read from a reading's duration text (invented texts)."""

from datetime import date

import pytest

from atelier.program_dates import Span, program_span

NEAR = date(2027, 1, 10)


@pytest.mark.parametrize(
    ("text", "start", "end", "first"),
    [
        ("2 weeks (May 3-14, 2027)", date(2027, 5, 3), date(2027, 5, 14), date(2027, 5, 3)),
        ("3 days (January 19-21, 2027)", date(2027, 1, 19), date(2027, 1, 21), date(2027, 1, 19)),
        (
            "10 weeks (4 Jan - 12 Mar 2027)",
            date(2027, 1, 4),
            date(2027, 3, 12),
            date(2027, 1, 4),
        ),
        ("Sep 28, 2026 - Apr 30, 2027 (~7 months)", date(2026, 9, 28), date(2027, 4, 30), None),
        ("36 hours (3-5 March 2027)", date(2027, 3, 3), date(2027, 3, 5), None),
        (
            "about 8 weeks (Early April - Late May 2027)",
            date(2027, 4, 1),
            date(2027, 5, 31),
            date(2027, 4, 5),
        ),
        (
            "6 weeks (mid-April to early June 2027)",
            date(2027, 4, 11),
            date(2027, 6, 10),
            date(2027, 4, 15),
        ),
        (
            "about 1 month (February 2027), a morning a day",
            date(2027, 2, 1),
            date(2027, 2, 28),
            date(2027, 2, 15),
        ),
        ("about 3 months (April to July)", date(2027, 4, 1), date(2027, 7, 31), date(2027, 4, 15)),
        ("5 nights (Tue Jun 15 to Sun Jun 20, 2027)", date(2027, 6, 15), date(2027, 6, 20), None),
        (
            "3 days (Sep 14, 4 PM to Sep 16, 8 AM, 2027)",
            date(2027, 9, 14),
            date(2027, 9, 16),
            None,
        ),
        ("one Monday (Mon 8 Mar 2027)", date(2027, 3, 8), date(2027, 3, 8), None),
        (
            "a long stay (September/October 2027 start to April 14, 2028)",
            date(2027, 9, 1),
            date(2027, 9, 30),
            date(2027, 9, 15),
        ),
        ("2 weeks (16-27 Aug 2027)", date(2027, 8, 16), date(2027, 8, 27), None),
        ("Dec 28 - Jan 3, 2027", date(2026, 12, 28), date(2027, 1, 3), None),
        # only the first range counts, not a later session or summit
        (
            "5 weeks (Jun 2-Jul 7, 2027) or 4 weeks; summit Feb 4-5, 2028",
            date(2027, 6, 2),
            date(2027, 7, 7),
            None,
        ),
        ("Sept 25-27", date(2027, 9, 25), date(2027, 9, 27), None),
        ("Feb 29", date(2027, 2, 28), date(2027, 2, 28), None),
        ("31 Jun 2027", date(2027, 6, 30), date(2027, 6, 30), None),
    ],
)
def test_spans(text: str, start: date, end: date, first: date | None) -> None:
    got = program_span(text, NEAR)
    assert got is not None
    assert (got.start, got.end) == (start, end)
    assert got.first == (first or start)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "10 weeks",
        "about 2 months",
        "dates may vary",
        "May vary by site",
        "36 hours",
        "Market week",
        "32 Jan",
        "0 Mar 2027",
    ],
)
def test_no_dates(text: str | None) -> None:
    assert program_span(text, NEAR) is None


def test_with_no_year_the_first_year_from_two_months_before_near() -> None:
    assert program_span("Jul 19-28", date(2027, 2, 1)) == Span(
        date(2027, 7, 19), date(2027, 7, 28), date(2027, 7, 19)
    )
    got = program_span("Dec 1-3", date(2027, 1, 5))
    assert got is not None and got.start == date(2026, 12, 1)
    # nothing to go by: a leap year, so only the month and day matter
    got = program_span("Feb 29 - Mar 2", None)
    assert got is not None and (got.start.month, got.start.day) == (2, 29)


def test_a_wrapping_range_with_the_years_given() -> None:
    got = program_span("19 Nov 2026 - 24 Mar 2027", NEAR)
    assert got is not None and (got.start, got.end) == (date(2026, 11, 19), date(2027, 3, 24))


def test_a_wrapping_range_with_no_year_ends_in_the_next_year() -> None:
    got = program_span("Dec 28 - Jan 3", date(2026, 12, 1))
    assert got is not None and (got.start, got.end) == (date(2026, 12, 28), date(2027, 1, 3))
