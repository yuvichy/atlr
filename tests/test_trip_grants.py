"""Grants for a trip that is not paid (``atelier.trip_grants``, DESIGN 70): the file, which grant
could pay for which event, until when, and in which words. Invented grants and events."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from atelier.trip_grants import (
    Me,
    Offer,
    Trip,
    TripGrants,
    event_kind,
    fee_usd,
    for_page,
    has_a_part,
    load_trip_grants,
    offers,
    phrase,
)

TODAY = date(2033, 12, 1)
EXAMPLE = Path(__file__).parents[1] / "grants.example.toml"

GRANT = """
[[grant]]
id = "kite"
name = "Kite Fund"
url = "https://kites.example.edu/fund"
amount = 275
pays = ["conference", "workshop"]
maybe = ["course", "volunteer"]
must = "accepted"
last_day = 2034-05-19
days_before = 10
conditions = "The guild decides."
asks = ["a plan", "a map"]
"""
EVENTS = """
[events]
academic = ["Kite Physics"]
professional = ["Makers Forum"]
"""

TRIP = Trip(
    kind="conference",
    names=("Makers Forum 2034", "Kite Guild"),
    place="home",
    subjects=("physics",),
    starts=date(2034, 6, 29),
    year=2,
    class_of=2036,
)

Load = Callable[[str], TripGrants]


@pytest.fixture
def load(tmp_path: Path) -> Load:
    def read(text: str) -> TripGrants:
        path = tmp_path / "grants.toml"
        path.write_text(text, encoding="utf-8")
        return load_trip_grants(path)

    return read


# -- the file -------------------------------------------------------------------------------------


def test_the_example_is_read_whole(tmp_path: Path) -> None:
    found = load_trip_grants(EXAMPLE)
    assert found.problems == () and [g.id for g in found.grants] == ["north-college-events"]
    assert found.me == Me()
    assert load_trip_grants(tmp_path / "none.toml") == TripGrants()


@pytest.mark.parametrize(
    ("old", "new", "told"),
    [
        ('name = "Kite Fund"', 'name = ""', "name must be text"),
        ('url = "https://kites', 'url = "kites', "url must be an https address"),
        ('id = "kite"', 'id = "Kite Fund"', "id must be lower-case words with hyphens"),
        ("amount = 275", 'amount = "a lot"', "amount must be a whole number of dollars"),
        ("amount = 275", "amount = { moon = 5 }", "amount has unknown names: moon"),
        ("amount = 275", "amount = { home = 0 }", "amount.home must be a whole number of dollars"),
        ("amount = 275", 'covers = "hotel"', "covers must be one of trip, flight"),
        ('["conference", "workshop"]', '["party"]', "pays knows no 'party'"),
        ('["conference", "workshop"]', '"conference"', "pays must be a list of text"),
        ('pays = ["conference", "workshop"]\nmaybe = ["course", "volunteer"]', "", "pays nothing"),
        ('must = "accepted"', 'must = "win"', "must must be one of attend, accepted, present"),
        ("2034-05-19", '"in May"', "last_day must be a date (YYYY-MM-DD)"),
        ("2034-05-19", "2034-05-19T10:00:00", "last_day must be a date (YYYY-MM-DD)"),
        ("days_before = 10", "days_before = -1", "days_before must be a whole number"),
        ("days_before = 10", "days_before = 10\nyears = [1.5]", "years must be a list of whole"),
        ("days_before = 10", "days_before = 10\nonce = 1", "once must be true or false"),
        ("days_before = 10", 'days_before = 10\nsource = "a page"', "source must be an https"),
        ("days_before = 10", "days_before = 10\ndoubt = 3", "doubt must be text"),
        ("days_before = 10", "days_before = 10\nlast_dya = 3", "has unknown names: last_dya"),
        ('conditions = "The guild decides."', "", "conditions must be text"),
    ],
)
def test_a_wrong_value_leaves_out_its_grant_and_is_named(
    load: Load, old: str, new: str, told: str
) -> None:
    other = GRANT.replace('"kite"', '"other"')
    assert old in GRANT
    found = load(GRANT.replace(old, new) + other)
    assert [g.id for g in found.grants] == ["other"]
    assert len(found.problems) == 1 and told in found.problems[0].reason
    named = "grants.toml, grant 1" if old.startswith("id") else "grants.toml, kite"
    assert found.problems[0].id == named


@pytest.mark.parametrize(
    ("text", "told"),
    [
        ('[me]\naid = "rich"', "grants.toml, me: aid must be one of yes, no, unknown"),
        ("[me]\nroles = 3", "grants.toml, me: roles must be a list of text"),
        ('[me]\nused = ["kit"]', "grants.toml, me: used names no grant: kit"),
        ("me = 3", "grants.toml, me: must be a table"),
        (
            '[me]\nused = ["kite"]\n' + GRANT,
            "grants.toml, me: used counts only for a grant with once = true, not for: kite",
        ),
        ("[events]\nacademics = []", "grants.toml, events: has unknown names: academics"),
        ("[grants]\n", "grants.toml: has unknown names: grants"),
        ("grant = 3", "grants.toml: grant must be [[grant]] tables"),
        ("grant = [3]", "grants.toml, grant 1: must be a table"),
        ("[me", "grants.toml: not TOML"),
        (GRANT + GRANT, "grants.toml, kite: the first grant with this id is used"),
    ],
)
def test_every_other_wrong_value_is_named_too(load: Load, text: str, told: str) -> None:
    found = load(text)
    assert any(p.line().startswith(told) for p in found.problems), found.problems


def test_a_file_that_is_no_text_is_a_problem_not_a_crash(tmp_path: Path) -> None:
    path = tmp_path / "grants.toml"
    path.write_bytes(b"\xff\xfe")
    assert load_trip_grants(path).problems[0].id == "grants.toml"
    assert load_trip_grants(tmp_path).problems  # a folder in its place


# -- what kind of event it is ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("form", "title", "kind"),
    [
        ("conference", "Makers Forum", "conference"),
        ("conference", "Conference on Kite Physics 2034", "academic_conference"),
        ("conference", "Kite Physics 2034 Student Volunteers", "academic_conference"),
        ("organizer", "Kite Physics crew", "academic_conference"),
        ("research_contest", "Student Contest at Kite Physics", "academic_conference"),
        ("conference", "Sail Summit Student Volunteers", "volunteer"),
        ("organizer", "Makers Forum crew", "volunteer"),
        ("conference", "Kite Physics aid and volunteering", "academic_conference"),
        ("course", "Kite Building Workshop", "workshop"),
        ("course", "Kite Summer School", "course"),
        ("hackathon", "Workshop Hack", "hackathon"),
    ],
)
def test_the_kind_of_event_a_grant_would_call_it(
    load: Load, form: str, title: str, kind: str
) -> None:
    assert event_kind(form, title, ("Kite Guild",), load(EVENTS)) == kind


@pytest.mark.parametrize(
    ("form", "title", "part"),
    [
        ("conference", "Conference on Kite Physics 2034", False),
        ("other", "Kite Physics 2034: student abstracts", False),
        ("conference", "Kite Physics 2034 Student Volunteers", True),
        ("organizer", "Kite Physics crew", True),
        ("research_contest", "Student Contest at Kite Physics", True),
        ("hackathon", "Kite Physics Hack", True),
    ],
)
def test_who_only_attends_and_who_has_a_part_in_it(form: str, title: str, part: bool) -> None:
    assert has_a_part(form, title) is part


# -- which grant ----------------------------------------------------------------------------------


def one(found: TripGrants, **trip: Any) -> Offer | None:
    return next(iter(offers(found, replace(TRIP, **trip), TODAY)), None)


def test_a_grant_that_names_this_kind_of_event_pays(load: Load) -> None:
    got = one(load(EVENTS + GRANT))
    assert got is not None and got.counts and got.sure and got.amount == 275
    assert got.by == date(2034, 5, 19)


def test_what_its_page_does_not_name_is_a_maybe(load: Load) -> None:
    got = one(load(EVENTS + GRANT), kind="course")
    assert got is not None and got.counts and not got.sure
    assert got.doubts == ("its page does not name courses",)
    assert one(load(EVENTS + GRANT), kind="other") is None


def test_a_short_name_in_capitals_is_not_an_ordinary_word(load: Load) -> None:
    found = load('[events]\nacademic = ["MUD", "Kite Physics"]')
    assert event_kind("conference", "ACM MUD 2034", (), found) == "academic_conference"
    assert event_kind("conference", "Forum", ("ACM MUD",), found) == "academic_conference"
    assert event_kind("course", "A course on mud in Mud City", (), found) == "course"
    assert event_kind("course", "kite physics", (), found) == "academic_conference"


def test_a_shift_or_contest_at_a_research_conference_is_a_question_for_the_office(
    load: Load,
) -> None:
    found = load(EVENTS + GRANT + 'maybe_places = ["abroad"]')
    got = one(found, kind="academic_conference", place="abroad", has_a_part=True)
    assert got is not None and got.counts and not got.sure and not got.brings_back
    assert got.doubts == (
        "it does not pay for research conferences, and this is one: ask the grant office",
        "its page does not say if abroad counts",
    )
    pays = GRANT.replace('["conference",', '["conference", "academic_conference",')
    got = one(load(EVENTS + pays), kind="academic_conference")
    assert got is not None and got.sure and got.brings_back
    # a grant that pays no conferences at all has nothing to do with one
    courses = GRANT.replace('["conference", "workshop"]', '["workshop"]')
    there: dict[str, Any] = {"kind": "academic_conference", "has_a_part": True}
    assert one(load(EVENTS + courses), **there) is None


def test_who_only_attends_a_research_conference_is_named_no_grant_that_rules_it_out(
    load: Load,
) -> None:
    assert one(load(EVENTS + GRANT), kind="academic_conference") is None
    # money for research conferences is named: for a talk only beside another one
    talk = GRANT.replace('"accepted"', '"present"').replace(
        '"conference",', '"academic_conference",'
    )
    there = replace(TRIP, kind="academic_conference")
    found = offers(load(EVENTS + talk), there, TODAY)
    assert [o.counts for o in found] == [False] and for_page(found, there, TODAY) is None


def test_a_doubt_in_your_own_words(load: Load) -> None:
    got = one(load(EVENTS + GRANT + 'doubt = "it names no sum for crews"'))
    assert got is not None and got.brings_back
    assert got.doubts == ("it names no sum for crews",)
    assert "a grant may pay" in phrase(got, TODAY)


def test_a_grant_for_one_event_only(load: Load) -> None:
    own = (
        GRANT.replace('"kite"', '"own"')
        .replace("275", "130")
        .replace('["conference", "workshop"]', '["academic_conference"]')
    )
    found = load(EVENTS + GRANT + own + 'events = ["Kite Physics"]')
    crew = ("Kite Physics 2034 volunteers",)
    there = replace(TRIP, kind="academic_conference", names=crew, has_a_part=True)
    assert [(o.grant.id, o.brings_back) for o in offers(found, there, TODAY)] == [
        ("own", True),
        ("kite", False),
    ]
    assert [o.grant.id for o in offers(found, TRIP, TODAY)] == ["kite"]
    page = for_page(offers(found, there, TODAY), there, TODAY)
    assert page is not None  # beside the other one, too, it says that it is a question
    assert page["also"][0]["words"] == (
        "up to $275, by May 19; not for research conferences: ask its office"
    )


def test_a_conference_nobody_has_told_apart_is_a_maybe(load: Load) -> None:
    unknown = {"names": ("Sail Summit",)}
    got = one(load(EVENTS + GRANT), **unknown)
    assert got is not None
    assert got.doubts == ("it does not pay for research conferences, and this may be one",)
    both = GRANT.replace('["conference",', '["conference", "academic_conference",')
    got = one(load(EVENTS + both), **unknown)
    assert got is not None and got.sure


def test_a_workshop_by_its_title_is_a_maybe_until_you_have_told_it_apart(load: Load) -> None:
    """A title says "workshop" for a research meeting too."""
    found = load(EVENTS + GRANT)
    got = one(found, kind="workshop", names=("Workshop on Logic",))
    assert got is not None and got.brings_back
    assert got.doubts == ("it pays workshops that teach a skill, and this may be another kind",)
    listed = one(found, kind="workshop")  # the Makers Forum is on your list
    assert listed is not None and listed.sure
    both = GRANT.replace('["conference",', '["conference", "academic_conference",')
    got = one(load(EVENTS + both), kind="workshop", names=("Workshop on Logic",))
    assert got is not None and got.sure


def test_places(load: Load) -> None:
    unsaid = load(EVENTS + GRANT + 'maybe_places = ["abroad"]')
    abroad = one(unsaid, place="abroad")
    assert abroad is not None and abroad.doubts == ("its page does not say if abroad counts",)
    home, nowhere = one(unsaid, place="home"), one(unsaid, place=None)
    assert home is not None and home.sure
    assert nowhere is not None and nowhere.doubts == ("where the event is, is not known",)
    only = load(EVENTS + GRANT + 'places = ["abroad"]')
    assert one(only, place="home") is None and one(only, place="abroad") is not None


def test_the_sum_by_place(load: Load) -> None:
    by_place = GRANT.replace("amount = 275", "amount = { home = 130, abroad = 640 }")
    found = load(EVENTS + by_place)
    sums = {p: o and o.amount for p in ("home", "abroad", None) if (o := one(found, place=p))}
    assert sums == {"home": 130, "abroad": 640, None: 130}  # not known: the smaller one
    near = one(found, place="near")
    assert near is not None and near.amount is None


@pytest.mark.parametrize(
    ("line", "fits", "not_"),
    [
        ('subjects = ["physics"]', {}, {"subjects": ("law",)}),
        ("own_school = true", {"own_school": True}, {}),
        ("own_school = false", {}, {"own_school": True}),
        ("fee = false", {"charges": False}, {"charges": True}),
        ("years = [2]", {}, {"year": 1}),
        ("class_of = [2036]", {}, {"class_of": 2035}),
    ],
)
def test_who_and_what_it_is_for(
    load: Load, line: str, fits: dict[str, Any], not_: dict[str, Any]
) -> None:
    found = load(EVENTS + GRANT + line)
    assert one(found, **fits) is not None
    assert one(found, **not_) is None


def test_a_round_is_for_events_of_its_own_months(load: Load) -> None:
    early = "starts_from = 2034-06-10\nstarts_to = 2034-07-20\n"
    found = load(EVENTS + GRANT + early)
    got = one(found, starts=date(2034, 6, 29))
    assert got is not None and got.sure
    assert one(found, starts=date(2034, 6, 2)) is None
    assert one(found, starts=date(2034, 7, 21)) is None
    got = one(found, starts=None)
    assert got is not None and got.doubts == (
        "this round is for events of some months, and when it starts is not known",
    )


def test_need_based_aid_yes_no_and_not_known(load: Load) -> None:
    aid = EVENTS + GRANT + "aid = true"
    got = {a: one(load(f'[me]\naid = "{a}"\n' + aid)) for a in ("yes", "no", "unknown")}
    assert got["no"] is None
    assert (yes := got["yes"]) is not None and yes.sure
    assert (open_ := got["unknown"]) is not None and open_.counts and not open_.sure
    assert "if you get need-based aid" in phrase(open_, TODAY)


def test_one_that_can_be_had_once_and_was(load: Load) -> None:
    used = '[me]\nused = ["kite"]\n' + EVENTS + GRANT
    assert one(load(used + "once = true")) is None
    twice = load(used)  # it can be had again, and the file says that the line does nothing
    assert one(twice) is not None and len(twice.problems) == 1
    assert load(used + "once = true").problems == ()


def test_a_talk_or_a_role_you_do_not_have_is_named_but_does_not_count(load: Load) -> None:
    talk = GRANT.replace('"accepted"', '"present"')
    got = one(load(EVENTS + talk))
    assert got is not None and not got.counts and got.need == "if you present research there"
    got = one(load('[me]\npresents_at = ["Makers Forum"]\n' + EVENTS + talk))
    assert got is not None and got.counts
    role = GRANT + 'role = "sail with a kite crew"'
    got = one(load(EVENTS + role))
    assert got is not None and not got.counts and got.need == "if you sail with a kite crew"
    got = one(load('[me]\nroles = ["sail with a kite crew"]\n' + EVENTS + role))
    assert got is not None and got.counts


def test_the_best_one_comes_first(load: Load) -> None:
    def named(id_: str, *changes: tuple[str, str]) -> str:
        text = GRANT.replace('id = "kite"', f'id = "{id_}"')
        for old, new in changes:
            text = text.replace(old, new)
        return text

    found = load(
        EVENTS
        + named("talk", ('"accepted"', '"present"'), ("275", "3000"))
        + named("unsure", ("275", "2000"))
        + 'maybe_places = ["home"]'
        + named("small", ("275", "100"))
        + named("unsaid", ("amount = 275", ""))
        + named("big", ("275", "900"))
    )
    got = [o.grant.id for o in offers(found, TRIP, TODAY)]
    assert got == ["big", "small", "unsaid", "unsure", "talk"]


# -- until when -----------------------------------------------------------------------------------


def test_the_day_to_apply_by(load: Load) -> None:
    found = load(EVENTS + GRANT)

    def by(starts: date | None) -> tuple[date | None, str] | None:
        got = one(found, starts=starts)
        return (got.by, got.by_why) if got else None

    assert by(date(2034, 6, 29)) == (date(2034, 5, 19), "the grant's last day")
    assert by(date(2034, 3, 28)) == (date(2034, 3, 18), "10 days before it starts on Mar 28")
    assert by(date(2033, 12, 9)) is None  # too late
    assert by(date(2033, 11, 1)) is None  # over
    assert one(load(EVENTS + GRANT.replace("2034-05-19", "2033-11-30"))) is None  # the round is


def test_with_no_day_known_the_words_stand_in_its_place(load: Load) -> None:
    got = one(load(EVENTS + GRANT), starts=None)
    assert got is not None and got.by is None
    assert (got.by_why, got.until) == ("10 days before it starts", "the grant itself closes May 19")
    said = "(apply 10 days before it starts; the grant itself closes May 19)"
    assert phrase(got, TODAY).endswith(said)
    assert one(load(EVENTS + GRANT.replace("2034-05", "2033-10")), starts=None) is None
    open_ = GRANT.replace("last_day = 2034-05-19\n", "")
    got = one(load(EVENTS + open_), starts=None)
    assert got is not None and (got.by, got.by_why) == (None, "10 days before it starts")
    assert phrase(got, TODAY).endswith("(apply 10 days before it starts)")
    got = one(load(EVENTS + open_.replace("= 10", "= 14")), starts=None)
    assert got is not None and got.by_why == "2 weeks before it starts"
    got = one(load(EVENTS + open_.replace("days_before = 10\n", "")), starts=None)
    assert got is not None and (got.by, got.by_why) == (None, "no date given")
    assert phrase(got, TODAY) == "a grant pays up to $275 of the trip"
    # its last day may come after the event, whose start nobody knows
    got = one(load(EVENTS + GRANT.replace("days_before = 10\n", "")), starts=None)
    assert got is not None and got.by is None
    assert (got.by_why, got.until) == ("before it starts", "the grant itself closes May 19")
    assert phrase(got, TODAY).endswith("(apply before it starts; the grant itself closes May 19)")


def test_a_contest_is_over_by_its_own_last_day(load: Load) -> None:
    """Nobody says when it starts, but it cannot start after its last day: that is when it is too
    late, not on the grant's own last day."""
    found = load(EVENTS + GRANT.replace('"volunteer"]', '"volunteer", "hackathon"]'))
    jam: dict[str, Any] = {"kind": "hackathon", "starts": None}
    got = one(found, **jam, closes=date(2034, 2, 11))
    assert got is not None and got.by is None
    assert got.until == "Feb 1 or earlier, as it ends Feb 11"
    assert phrase(got, TODAY).endswith("(apply 10 days before it starts, Feb 1 or earlier)")
    assert one(found, **jam, closes=date(2033, 12, 8)) is None  # too late already
    late = one(found, **jam, closes=date(2034, 9, 1))
    assert late is not None and late.until == "the grant itself closes May 19"
    # the last day to apply to a course says nothing about when it starts
    course = one(found, kind="course", starts=None, closes=date(2033, 12, 20))
    assert course is not None and course.until == "the grant itself closes May 19"
    open_ = load(EVENTS + GRANT.replace("last_day = 2034-05-19\n", ""))
    found_open = one(open_, starts=None)
    assert found_open is not None and found_open.until == ""


def test_an_acceptance_that_comes_after_the_day_to_apply_is_a_doubt(load: Load) -> None:
    doubt = "you need the acceptance first, and its sign-up closes after that day"
    found = load(EVENTS + GRANT)

    def doubts(closes: date, starts: date | None = date(2034, 6, 29)) -> tuple[str, ...]:
        got = one(found, closes=closes, starts=starts)
        assert got is not None
        return got.doubts

    assert doubts(date(2034, 6, 3)) == (doubt,)
    assert doubts(date(2034, 5, 19)) == ()
    # the day to apply comes from the start, before the grant's own last day
    march = date(2034, 3, 17)  # apply by March 7
    assert doubts(date(2034, 3, 11), march) == (doubt,)
    assert doubts(date(2034, 3, 2), march) == ()
    # a "last day" that is the day of the event is no sign-up
    assert doubts(march, march) == () == doubts(date(2034, 3, 18), march)
    assert doubts(date(2034, 6, 3), None) == (doubt,)  # nobody knows when it starts
    got = one(load(EVENTS + GRANT.replace('"accepted"', '"attend"')), closes=date(2034, 6, 3))
    assert got is not None and got.sure


def test_no_date_that_no_page_gives(load: Load) -> None:
    free = GRANT.replace("days_before = 10\n", "")

    def by(text: str, starts: date | None) -> tuple[date | None, str]:
        got = one(load(EVENTS + text), starts=starts)
        assert got is not None
        return got.by, got.by_why

    assert by(free, date(2034, 6, 1)) == (date(2034, 5, 19), "the grant's last day")
    # it closes after the event: nobody says how long before it you have to ask
    for starts in (date(2034, 2, 13), date(2034, 5, 19)):
        assert by(free, starts) == (None, "before it starts")
    open_ = free.replace("last_day = 2034-05-19\n", "")
    for unknown in (date(2034, 2, 13), None):
        assert by(open_, unknown) == (None, "no date given")
    # with a rule of its own the page gives one
    same_day = GRANT.replace("days_before = 10", "days_before = 0")
    assert by(same_day, date(2034, 2, 13)) == (date(2034, 2, 12), "the day before it starts")


# -- the words ------------------------------------------------------------------------------------


def test_the_words_of_the_reason(load: Load) -> None:
    found = load(EVENTS + GRANT)

    def said(**trip: Any) -> str:
        got = one(found, **trip)
        assert got is not None
        return phrase(got, TODAY)

    assert said() == "a grant pays up to $275 of the trip (apply by May 19)"
    assert said(kind="course") == "a grant may pay up to $275 of the trip (apply by May 19)"


def test_a_sum_that_is_fixed_not_stated_or_comes_by_itself(load: Load) -> None:
    flight = GRANT.replace("amount = 275", 'amount = 380\nexact = true\ncovers = "flight"')
    got = one(load(EVENTS + flight + "automatic = true\naid = true"))
    assert got is not None and got.by is None
    assert phrase(got, TODAY) == "a grant pays $380 of the flight if you get need-based aid"
    got = one(load(EVENTS + GRANT.replace("amount = 275", "")))
    assert got is not None
    assert phrase(got, TODAY) == "a grant pays a part of the trip (apply by May 19)"


def test_a_day_a_year_away_says_its_year(load: Load) -> None:
    got = one(load(EVENTS + GRANT.replace("2034-05-19", "2035-05-19")), starts=None)
    assert got is not None and "May 19, 2035" in phrase(got, TODAY)


@pytest.mark.parametrize(
    ("words", "usd"),
    [
        ("$1,315 in 2033, lunch included", 1315),
        ("boat $610 + sail $85 + $40", 735),
        ("$610 boat and $85 sail", None),  # one of two prices, or both? not said
        ("EUR 1,730", None),
        ("CA$ 90", None),
        ("$90 or EUR 80", None),
        ("free", None),
        (None, None),
    ],
)
def test_a_fee_in_dollars_is_read_only_when_it_is_plain(words: str | None, usd: int | None) -> None:
    assert fee_usd(words) == usd


def test_what_is_left_to_you(load: Load) -> None:
    found = load(EVENTS + GRANT)

    def rest(config: TripGrants = found, **trip: Any) -> str:
        there = replace(TRIP, **trip)
        page = for_page(offers(config, there, TODAY), there, TODAY)
        assert page is not None
        return str(page["rest"])

    assert rest() == "you pay the rest of the trip"
    assert rest(charges=False) == "you pay the rest of the trip"
    assert rest(charges=True, fee="$1,315 with lunch") == (
        "you pay the rest: at least $1,040 of the fee ($1,315 with lunch), and the trip"
    )
    assert rest(charges=True, fee="$90") == "you pay the rest of the trip"
    assert rest(charges=True, fee="EUR 90") == "you pay the rest: the fee (EUR 90) and the trip"
    assert rest(charges=True) == "you pay the rest: the fee and the trip"
    flight = load(EVENTS + GRANT.replace("amount = 275", 'amount = 275\ncovers = "flight"'))
    assert rest(flight, charges=True, fee="$715") == (
        "you pay the fee ($715) and what the flight costs above $275"
    )
    assert rest(flight) == "you pay the rest of the trip"


def test_what_the_page_gets(load: Load) -> None:
    text = EVENTS + GRANT + 'source = "https://kites.example.edu/rules"\nonce = true'
    talk = GRANT.replace('"kite"', '"talk"').replace('"accepted"', '"present"')
    unsaid = GRANT.replace('"kite"', '"unsaid"').replace("amount = 275", "")
    there = replace(TRIP, place="abroad", starts=date(2034, 3, 28))
    again = talk.replace('"talk"', '"talk-2"')  # its next round says the same: one line
    found = load(text + talk + again + unsaid + 'maybe_places = ["abroad"]')
    assert for_page(offers(found, there, TODAY), there, TODAY) == {
        "id": "kite",
        "name": "Kite Fund",
        "url": "https://kites.example.edu/fund",
        "source": "https://kites.example.edu/rules",
        "row": "trip grant",
        "amount": "up to $275",
        "covers": "trip",
        "rest": "you pay the rest of the trip",
        "by": "2034-03-18",
        "by_why": "10 days before it starts on Mar 28",
        "until": "",
        "automatic": False,
        "doubts": [],
        "conditions": "You need the acceptance first. The guild decides. You can get it once.",
        "asks": ["a plan", "a map"],
        "also": [
            {"name": "Kite Fund", "url": "https://kites.example.edu/fund", "words": w}
            for w in (
                "maybe, amount not stated, by Mar 18",
                "up to $275 if you present research there, by Mar 18",
            )
        ],
    }
    assert for_page((), there, TODAY) is None
    only_talk = offers(load(EVENTS + talk), there, TODAY)
    assert only_talk and for_page(only_talk, there, TODAY) is None


def test_doubts_about_what_its_page_leaves_open_are_one_sentence(load: Load) -> None:
    found = load(EVENTS + GRANT + 'maybe_places = ["abroad"]')

    def doubts(config: TripGrants = found, **trip: Any) -> list[str]:
        there = replace(TRIP, place="abroad", **trip)
        page = for_page(offers(config, there, TODAY), there, TODAY)
        assert page is not None
        return list(page["doubts"])

    assert doubts() == ["its page does not say if abroad counts"]
    both = "its page does not name courses and does not say if abroad counts"
    assert doubts(kind="course") == [both]
    own = load(EVENTS + GRANT + 'maybe_places = ["abroad"]\ndoubt = "its page does not say who"')
    assert doubts(own, kind="course") == [f"{both} and does not say who"]
    # only after a sentence with the same subject
    research = {"kind": "academic_conference", "has_a_part": True}
    assert doubts(**research) == [
        "it does not pay for research conferences, and this is one: ask the grant office",
        "its page does not say if abroad counts",
    ]


def test_each_other_grant_says_its_own_last_day(load: Load) -> None:
    def named(*changes: tuple[str, str]) -> str:
        text = GRANT.replace("275", "100")
        for old, new in changes:
            text = text.replace(old, new)
        return text

    rest = (
        named(('"kite"', '"b"'), ("2034-05-19", "2034-06-02"), ("days_before = 10\n", ""))
        + named(('"kite"', '"c"'))
        + named(('"kite"', '"d"'), ("last_day = 2034-05-19\n", ""), ("days_before = 10\n", ""))
    )
    there = replace(TRIP, starts=None)
    page = for_page(offers(load(EVENTS + GRANT + rest), there, TODAY), there, TODAY)
    assert page is not None
    assert [a["words"] for a in page["also"]] == [
        "up to $100, before it starts",
        "up to $100, 10 days before it starts",
        "up to $100, no date given",
    ]


def test_the_few_words_for_a_row(load: Load) -> None:
    def row(text: str, **trip: Any) -> str:
        there = replace(TRIP, **trip)
        page = for_page(offers(load(EVENTS + text), there, TODAY), there, TODAY)
        assert page is not None
        return str(page["row"])

    unsaid = GRANT.replace("amount = 275", "")
    assert row(GRANT) == row(unsaid) == "trip grant"
    assert row(GRANT, kind="course") == "maybe a trip grant"
    assert row(unsaid, kind="course") == "maybe a trip grant"
    assert row(GRANT + "aid = true") == "maybe a trip grant"
