from collections.abc import Callable
from dataclasses import replace
from datetime import date

import pytest
from linear_timing import assert_linear, repeat_to

from atelier.models import DeadlineKind, Opportunity, OppType, Status, make_id
from atelier.verify import verify_deadline

TODAY = date(2026, 12, 16)
D = date(2027, 1, 15)


def opp(**kw: object) -> Opportunity:
    base = Opportunity(
        id=make_id("Lab A"),
        type=OppType.LAB,
        title="Lab A",
        source_urls=("https://a.example",),
        deadline=D,
        deadline_kind=DeadlineKind.REAL,
        evidence_quote="Applications due January 15",
        fields=(),
        restrictions=(),
        paid=None,
        score=1.0,
        maybe=False,
        status=Status.ACTIVE,
        first_seen=TODAY,
        last_checked=TODAY,
        needs_login=False,
        new=False,
        contact_name=None,
        contact_url=None,
        contact_email=None,
        recent_works=(),
        why_match="",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


PAGE = "Welcome.\nApplications due January 15 for all students."


def test_quote_present_keeps_real() -> None:
    item = opp()
    out = verify_deadline(item, PAGE)
    assert out.deadline_kind is DeadlineKind.REAL
    assert out == item


def test_quote_absent_marks_unconfirmed() -> None:
    item = opp()
    out = verify_deadline(item, "Nothing relevant here.")
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED
    assert out.deadline == D
    assert out.evidence_quote == item.evidence_quote
    assert out.source_urls == item.source_urls
    assert item.deadline_kind is DeadlineKind.REAL


def test_quote_without_matching_date_marks_unconfirmed() -> None:
    item = opp(evidence_quote="Applications due soon")
    out = verify_deadline(item, "Applications due soon, see below.")
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED
    assert out.deadline == D


def test_whitespace_differences_ignored() -> None:
    item = opp(evidence_quote="Applications  due\tJanuary\n15")
    page = "Applications due January   15 for all"
    assert verify_deadline(item, page).deadline_kind is DeadlineKind.REAL


def test_case_insensitive() -> None:
    item = opp(evidence_quote="APPLICATIONS DUE JANUARY 15")
    assert verify_deadline(item, PAGE).deadline_kind is DeadlineKind.REAL


@pytest.mark.parametrize(
    "quote",
    [
        "Due January 15",
        "Due Jan. 15",
        "Due Jan 15th",
        "Due 15th January",
        "Due 15th of January",
        "Due 15 Jan",
        "Due 1/15",
        "Due 01/15/2027",
        "Due 15/1",
        "Due 1-15",
        "Due 2027-01-15",
        "Due January 15, 2027",
    ],
)
def test_date_forms_accepted(quote: str) -> None:
    item = opp(evidence_quote=quote)
    assert verify_deadline(item, f"x {quote} y").deadline_kind is DeadlineKind.REAL


@pytest.mark.parametrize(
    "quote",
    [
        "Applications open Jan 5",
        "Due Jan. 20",
        "Due the 15th",
        "Due in January",
        "Room 15 has 15 seats",
        "Due January 150",
        "Due 2/15",
        "Due 15 February",
    ],
)
def test_partial_or_wrong_date_unconfirmed(quote: str) -> None:
    item = opp(evidence_quote=quote)
    out = verify_deadline(item, f"x {quote} y")
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED
    assert out.deadline == D


@pytest.mark.parametrize(
    "quote",
    [
        "Due January 15, 2026",
        "Due 15 Jan 2026",
        "Due 2026-01-15",
        "Due 1/15/2026",
        "Fall 2027 entry, due January 15, 2026",
    ],
)
def test_wrong_year_unconfirmed(quote: str) -> None:
    out = verify_deadline(opp(evidence_quote=quote), quote)
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED


def test_may_verb_does_not_match_may_deadline() -> None:
    item = opp(deadline=date(2027, 5, 20), evidence_quote="You may apply anytime")
    out = verify_deadline(item, "You may apply anytime")
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED


def test_may_deadline_with_day_matches() -> None:
    item = opp(deadline=date(2027, 5, 20), evidence_quote="Due May 20")
    assert verify_deadline(item, "Due May 20").deadline_kind is DeadlineKind.REAL


def test_september_variants() -> None:
    for q in ("Due Sept. 3", "Due Sep 3", "Due September 3"):
        item = opp(deadline=date(2027, 9, 3), evidence_quote=q)
        assert verify_deadline(item, q).deadline_kind is DeadlineKind.REAL


def test_day_number_not_matched_inside_larger_number() -> None:
    item = opp(evidence_quote="Room 2150 opens early")
    out = verify_deadline(item, "Room 2150 opens early")
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED


def test_month_not_matched_inside_word() -> None:
    item = opp(deadline=date(2027, 3, 20), evidence_quote="Marching band meets")
    out = verify_deadline(item, "Marching band meets")
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED


def test_real_with_empty_quote_becomes_unconfirmed() -> None:
    for q in (None, "", "   "):
        out = verify_deadline(opp(evidence_quote=q), PAGE)
        assert out.deadline_kind is DeadlineKind.UNCONFIRMED
        assert out.deadline == D


def test_real_with_no_deadline_becomes_unconfirmed() -> None:
    out = verify_deadline(opp(deadline=None), PAGE)
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED
    assert out.deadline is None


@pytest.mark.parametrize(
    "kind", [DeadlineKind.UNCONFIRMED, DeadlineKind.PLACEHOLDER, DeadlineKind.NONE]
)
def test_non_real_returned_unchanged(kind: DeadlineKind) -> None:
    item = opp(deadline_kind=kind, evidence_quote="not on page")
    assert verify_deadline(item, PAGE) is item


@pytest.mark.parametrize(
    ("deadline", "quote"),
    [
        (D, "Fall 2026 applicants: due January 15, 2027"),
        (D, "2026-2027 academic year; due January 15"),
        (D, "2027 cycle ... due January 15"),
        (date(2026, 12, 15), "December 15, 2026 for spring 2027"),
        (D, "Jan 15 at 2015 UTC"),
        (D, "Due 15 Jan 2027 for Fall 2028"),
    ],
)
def test_unrelated_years_ignored(deadline: date, quote: str) -> None:
    item = opp(deadline=deadline, evidence_quote=quote)
    assert verify_deadline(item, quote).deadline_kind is DeadlineKind.REAL


def test_iso_date_not_misread_as_day_month() -> None:
    quote = "Due 2026-15-01"  # not a date for 2027-01-15
    out = verify_deadline(opp(evidence_quote=quote), quote)
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED


def test_iso_other_month_day_inside_not_matched() -> None:
    # "2027-02-15" contains "-15" but month is February
    quote = "Due 2027-02-15"
    out = verify_deadline(opp(evidence_quote=quote), quote)
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED


@pytest.mark.parametrize("chunk", ["1", "1/", "jan ", "15 ", "january 1", " ", "2027-01-"])
def test_hostile_quote_and_page_verify_in_linear_time(chunk: str) -> None:
    def make(size: int) -> Callable[[], object]:
        text = repeat_to(chunk, size)
        item = opp(evidence_quote=text)  # built outside the timing: a fixed cost hides growth
        return lambda: (verify_deadline(item, text), verify_deadline(item, PAGE))

    assert_linear(make, 200_000)
