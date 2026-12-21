"""Whole-list tidying before the site: gatherings typed as events (audit of 2026-12-21)."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from atelier.catalogue import SOURCE_NAME
from atelier.models import DeadlineKind, Opportunity, OppType, Status, make_opportunity
from atelier.normalize import apply_status, is_closed
from atelier.normalize_tidy import (
    FAR_DAYS,
    is_gathering,
    is_junk,
    retype_gatherings,
    tidy,
    unconfirm_distant,
)

TODAY = date(2026, 12, 21)


def mk(title: str, url: str, **kw: object) -> Opportunity:
    item = make_opportunity(
        type=kw.pop("type", OppType.POSITION),  # type: ignore[arg-type]
        title=title,
        today=TODAY,
        source_urls=(url,),
        sources=(str(kw.pop("source", "AISafety.com events")),),
        deadline=TODAY + timedelta(days=9),
        deadline_kind=DeadlineKind.UNCONFIRMED,
    )
    return replace(item, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("title", "url"),
    [
        ("Example Talk on Lab Safety Norms", "https://luma.com/exmpl001"),
        ("Example Intro Evening", "https://lu.ma/exmpl002"),
        ("Example Virtual Retreat", "https://partiful.com/e/EXAMPLE1"),
        ("Intro night", "https://www.eventbrite.com/e/example-900001"),
        ("Intro night", "https://www.meetup.com/example-group/events/900001"),
        ("PauseExample Arcadia First Country Call", "https://example.org/arcadia"),
        ("Meetup: Sailors who build kites (PhD)", "https://kites.example.org/meet"),
        ("Alignment Webinar: Evals", "https://example.org/w"),
        ("Info session: QUILL", "https://example.org/i"),
        ("Monthly community call", "https://example.org/c"),
    ],
)
def test_event_platform_links_and_webinar_or_call_wording_are_gatherings(
    title: str, url: str
) -> None:
    assert is_gathering(mk(title, url))


@pytest.mark.parametrize(
    "title",
    [
        "Call for Proposals: Model Safety Fund",
        "Open Call for Fellows",
        "Research Engineer, Evals",
        "Summer Research Fellowship",
        "Calling all organisers: Wayfinder Fellowship",
        "Kite Evenings All Over: Call For Helpers",
        "Open Call",
    ],
)
def test_jobs_programs_and_calls_for_applications_are_not_gatherings(title: str) -> None:
    assert not is_gathering(mk(title, "https://example.org/job"))


def test_gatherings_typed_as_positions_become_events_others_stay() -> None:
    webinar = mk("Example Outlook Talk", "https://luma.com/exmpl003")
    job = mk("Research Engineer", "https://jobs.example/1")
    event = mk("Example Outlook Talk", "https://luma.com/x", type=OppType.EVENT)
    funding = mk("Community call grants", "https://luma.com/y", type=OppType.FUNDING)
    curated = mk("Retreat call", "https://luma.com/z", source=SOURCE_NAME)
    out = retype_gatherings([webinar, job, event, funding, curated])
    assert out[0] == replace(webinar, type=OppType.EVENT)
    assert out[1:] == [job, event, funding, curated]


def test_tidy_retypes_and_folds() -> None:
    webinar = mk("Example Outlook Talk", "https://luma.com/exmpl003")
    copy = replace(webinar, id="copy", sources=("other",))
    (out,) = tidy([webinar, copy], today=TODAY)
    assert out.type is OppType.EVENT


# ---- junk: list, board and directory pages; test and placeholder hackathons ----------------


@pytest.mark.parametrize(
    "title",
    [
        "List of Internship and Fellowship Programs, Machine Learning / Software Engineering",
        "List of Research Assistant Roles",
        "80,000 Hours job board",
        "Effective Altruism opportunities board",
        "Submit Your Profile to the Impact Careers Talent Directory",
    ],
)
def test_list_board_and_directory_pages_are_junk(title: str) -> None:
    assert is_junk(mk(title, "https://example.org/x"))


def _hack(title: str) -> Opportunity:
    return mk(title, "https://x.devpost.com", type=OppType.EVENT, opp_type="hackathon")


@pytest.mark.parametrize(
    "title", ["hacks test", "Testing hackathon", "test", "My Test Event", "plus", "evensonarisnord"]
)
def test_test_and_placeholder_hackathons_are_junk(title: str) -> None:
    assert is_junk(_hack(title))


@pytest.mark.parametrize(
    "title",
    [
        "unihacks",
        "HackTarn",
        "Mixing Codes 4.0",
        "gamejam",
        "Turing Test Hackathon",
        "Pen Testing Jam",
        "Unit Testing for Science Hackathon 2027",
    ],
)
def test_named_hackathons_are_not_junk(title: str) -> None:
    assert not is_junk(_hack(title))


@pytest.mark.parametrize(
    "title",
    [
        "Listening Lab Research Assistant",
        "Board Fellowship",
        "Directory Services Engineer",
        "Test and Evaluation Fellow",
        "plus",  # one lowercase word is only a placeholder for a hackathon
    ],
)
def test_ordinary_titles_are_not_junk(title: str) -> None:
    assert not is_junk(mk(title, "https://example.org/x"))


def test_tidy_drops_junk_but_never_labs() -> None:
    board = mk("80,000 Hours job board", "https://jobs.example.org/")
    lab = mk("List of Lab Members", "https://x.edu/lab", type=OppType.LAB)
    job = mk("Research Engineer", "https://jobs.example/1")
    assert tidy([board, lab, job], today=TODAY) == [lab, job]


# ---- wrong years: a source's date about a year or more ahead is unconfirmed -------------------


def _dated(days: int, **kw: object) -> Opportunity:
    item = mk("Joined Hacks V10", "https://x.devpost.com", **kw)
    return replace(item, deadline=TODAY + timedelta(days=days), deadline_kind=DeadlineKind.REAL)


def test_a_source_date_about_a_year_or_more_ahead_is_unconfirmed() -> None:
    far = _dated(FAR_DAYS + 1)
    near = _dated(FAR_DAYS)
    curated = _dated(400, source=SOURCE_NAME)
    undated = mk("Rolling", "https://example.org/r", deadline=None, deadline_kind=DeadlineKind.NONE)
    out = unconfirm_distant([far, near, curated, undated], TODAY)
    assert out == [replace(far, deadline_kind=DeadlineKind.UNCONFIRMED), near, curated, undated]


def test_tidy_unconfirms_distant_dates() -> None:
    (out,) = tidy([_dated(500)], today=TODAY)
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED and out.deadline is not None


# ---- explicit closed wording: the item is past ---------------------------------------------


def _undated(text: str, **kw: object) -> Opportunity:
    item = mk("Fellowship", "https://example.org/f", **kw)
    return replace(item, deadline=None, deadline_kind=DeadlineKind.NONE, description=text)


@pytest.mark.parametrize(
    "text",
    [
        "Autumn 2027 applications closed 19 Oct 2026.",
        "Summer 2027 applications closed back in October 2026.",
        "Applications have closed (boat trials Dec 1-3).",
        "No longer accepting applications. Other open roles are listed.",
        "Registration closed on 1 December.",
        "Applications closed on December 4th, 2026; thanks to all who applied.",
        "Applications closed 31 February 2026.",  # no such day: still closed
    ],
)
def test_explicit_closed_wording_makes_an_undated_or_past_dated_item_past(text: str) -> None:
    undated = _undated(text)
    stale = replace(
        mk("Internship", "https://example.org/i", evidence_quote=text),
        deadline=TODAY - timedelta(days=30),
    )
    assert is_closed(undated, TODAY) and is_closed(stale, TODAY)
    out = apply_status([undated, stale], TODAY)
    assert [i.status for i in out] == [Status.PAST, Status.PAST]


@pytest.mark.parametrize(
    "text",
    [
        "Applications close on January 5, 2027.",
        "Applications open in August; the office is closed on Fridays.",
        "Rolling admissions.",
        # a future opening named next to the closed wording: a watchlist item, not a past one
        "The 2027-28 window closed October 22, 2026; the next opens June 30, 2027.",
        "Applications closed for this year; the 2027-28 round opens Apr 12, 2027.",
        "Applications closed. What is left is an interest form for future rounds.",
        "Applications closed; they will reopen in the spring.",
        "Applications closed, the next round is announced in March.",
        # a closing date still ahead is a deadline, whatever the tense
        "Applications closed on 30 December.",
        "Registrations closed January 15, 2027.",
    ],
)
def test_other_wording_is_not_closed(text: str) -> None:
    assert not is_closed(_undated(text), TODAY)


def test_a_catalogue_entry_or_an_upcoming_claim_outranks_closed_wording() -> None:
    text = "Autumn 2027 applications closed 19 Oct 2026."
    curated = _undated(text, source=SOURCE_NAME, open_status="next_year")
    upcoming = mk("Internship", "https://example.org/i", evidence_quote=text)  # due in 9 days
    assert not is_closed(curated, TODAY) and not is_closed(upcoming, TODAY)
    assert [i.status for i in apply_status([curated, upcoming], TODAY)] == [
        Status.ACTIVE,
        Status.ACTIVE,
    ]


def test_a_confirmed_upcoming_date_or_a_dismissal_outranks_closed_wording() -> None:
    text = "Applications closed for 2026; the next cycle is open."
    real = replace(
        mk("Grant", "https://example.org/g", description=text), deadline_kind=DeadlineKind.REAL
    )
    gone = replace(real, id="gone", status=Status.DISMISSED, deadline_kind=DeadlineKind.NONE)
    lab = replace(real, id="lab", type=OppType.LAB, deadline_kind=DeadlineKind.NONE)
    assert [i.status for i in apply_status([real, gone, lab], TODAY)] == [
        Status.ACTIVE,
        Status.DISMISSED,
        Status.ACTIVE,
    ]


def test_a_confirmed_upcoming_event_stated_closed_stays_active() -> None:
    text = "Registration is closed. Join the waitlist."
    event = replace(
        mk("Workshop", "https://example.org/w", type=OppType.EVENT, description=text),
        deadline_kind=DeadlineKind.REAL,
    )
    today_event = replace(event, deadline=TODAY)
    elapsed = replace(event, deadline=TODAY - timedelta(days=1))
    assert not is_closed(event, TODAY) and not is_closed(today_event, TODAY)
    assert is_closed(elapsed, TODAY)
    assert [i.status for i in apply_status([event, elapsed], TODAY)] == [
        Status.ACTIVE,
        Status.PAST,
    ]


def test_an_upcoming_event_with_an_unconfirmed_date_stated_closed_stays_active() -> None:
    text = "Registration is closed. Join the waitlist."
    event = replace(
        mk("Workshop", "https://example.org/w", type=OppType.EVENT, description=text),
        deadline_kind=DeadlineKind.UNCONFIRMED,
        deadline_claims=(),
    )
    placeholder = replace(event, deadline_kind=DeadlineKind.PLACEHOLDER)
    assert not is_closed(event, TODAY) and is_closed(placeholder, TODAY)
    assert apply_status([event], TODAY)[0].status is Status.ACTIVE
