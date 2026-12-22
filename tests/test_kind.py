"""P15: one kind word (apply, attend, compete) and a noun, the same on every page."""

from typing import Any

import pytest

from atelier.kind import NOUNS, date_role, kind_of, kind_text, subtype_noun


def item(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"id": "a", "type": "position", "opp_type": None, "sources": []}
    base.update(kw)
    return base


def test_reach_kind_beats_opp_type() -> None:
    got = kind_of(item(opp_type="internship"), "attend", "conference")
    assert got == {"verb": "attend", "noun": "conference"}


def test_reach_subtype_without_a_noun_keeps_the_fallback_noun() -> None:
    assert kind_of(item(opp_type="fellowship"), "apply", "something new") == {
        "verb": "apply",
        "noun": "fellowship",
    }


def test_reach_with_no_subtype_keeps_the_fallback_noun() -> None:
    assert kind_of(item(opp_type="course"), "apply", None) == {"verb": "apply", "noun": "course"}


def test_repeat_rule_competition_gives_compete_alone() -> None:
    assert kind_of(item(opp_type="internship"), "compete", "trading competition") == {
        "verb": "compete",
        "noun": None,
    }
    assert kind_text(kind_of(item(opp_type="competition"))) == "compete"


def test_an_unknown_reach_verb_is_ignored() -> None:
    assert kind_of(item(opp_type="grant"), "browse", "x") == {"verb": "apply", "noun": "grant"}


@pytest.mark.parametrize(
    ("opp_type", "kind", "verb", "noun"),
    [
        ("hackathon", "event", "compete", "hackathon"),
        ("competition", "position", "compete", None),
        ("bootcamp", "position", "apply", "bootcamp"),
        ("course", "position", "apply", "course"),
        ("first_year_program", "position", "apply", "program"),
        ("internship", "position", "apply", "internship"),
        ("research_program", "position", "apply", "research"),
        ("scholarship", "funding", "apply", "scholarship"),
        ("fellowship", "position", "apply", "fellowship"),
        ("conference_travel", "funding", "apply", "travel grant"),
        ("grant", "funding", "apply", "grant"),
        ("credits_tools", "funding", "apply", "credits"),
        ("study_abroad", "event", "apply", "program"),
        ("seminar", "event", "attend", "talk"),
        ("workshop", "event", "attend", "workshop"),
        ("conference", "event", "attend", "conference"),
        ("info_session", "event", "attend", "talk"),
        ("panel", "event", "attend", "talk"),
        ("research_fair", "event", "attend", None),
        ("talk", "event", "attend", "talk"),
        ("lecture", "event", "attend", "talk"),
        ("talk", "position", "apply", "program"),
        ("other", "position", "apply", "role"),
        ("other", "funding", "apply", "grant"),
        ("other", "event", "apply", None),
        (None, "position", "apply", "role"),
        ("something_new", "position", "apply", "program"),
    ],
)
def test_fallback_map(opp_type: str | None, kind: str, verb: str, noun: str | None) -> None:
    assert kind_of(item(opp_type=opp_type, type=kind)) == {"verb": verb, "noun": noun}


def test_calendar_events_are_attend() -> None:
    campus = item(type="event", opp_type="other", category="campus_event")
    assert kind_of(campus) == {"verb": "attend", "noun": None}
    cal = item(type="event", opp_type=None, sources=["UChicago events calendar"])
    assert kind_of(cal) == {"verb": "attend", "noun": None}
    spoken = item(type="event", opp_type="other", speakers=["A. Person"])
    assert kind_of(spoken)["verb"] == "attend"  # type: ignore[index]


def test_people_have_no_kind() -> None:
    assert kind_of(item(type="lab")) is None
    assert kind_text(None) == ""


def test_every_row_with_an_opp_type_gets_a_verb() -> None:
    for opp in ["hackathon", "other", "seminar", "x"]:
        for kind in ["position", "funding", "event"]:
            got = kind_of(item(opp_type=opp, type=kind))
            assert got is not None and got["verb"] in ("apply", "attend", "compete")


@pytest.mark.parametrize(
    ("subtype", "noun"),
    [
        ("research program (REU)", "REU"),
        ("REU (summer research program)", "REU"),
        ("travel award", "travel grant"),
        ("insight program", "insight day"),
        ("hackathon", "hackathon"),
        ("case competition", None),
        ("research fellowship", "fellowship"),
        ("summer research internship", "internship"),
        ("scholarship", "scholarship"),
        ("bootcamp", "bootcamp"),
        ("residency", "residency"),
        ("summer school", "school"),
        ("course", "course"),
        ("summit", "conference"),
        ("retreat", "workshop"),
        ("seminar", "talk"),
        ("research grant", "grant"),
        ("research program", "research"),
        ("student ambassador", "role"),
        ("accelerator", "program"),
        ("unheard of", None),
    ],
)
def test_subtype_nouns(subtype: str, noun: str | None) -> None:
    assert subtype_noun(subtype) == noun


def test_every_noun_is_short() -> None:
    assert all(len(n) <= 12 for n in NOUNS)
    for subtype in ["travel grant", "insight", "scholarship", "fellowship", "REU"]:
        got = subtype_noun(subtype)
        assert got is None or got in NOUNS


def test_kind_text() -> None:
    assert kind_text({"verb": "apply", "noun": "fellowship"}) == "apply · fellowship"
    assert kind_text({"verb": "attend", "noun": None}) == "attend"


class TestDateRole:
    def test_no_date_or_a_person_is_empty(self) -> None:
        assert date_role(item(deadline=None)) is None
        assert date_role(item(type="lab", deadline="2027-01-01")) is None

    def test_a_placeholder_is_empty(self) -> None:
        assert date_role(item(deadline="2027-01-01", deadline_kind="placeholder")) is None

    def test_calendar_rows_happen(self) -> None:
        row = item(type="event", deadline="2027-03-19", category="campus_event")
        assert date_role(row) == "happens"

    def test_a_catalogue_event_with_apply_text_closes(self) -> None:
        row = item(
            type="event",
            origin="catalogue",
            deadline="2027-03-19",
            assessment={"deadline_text": "Apply by March 19"},
        )
        assert date_role(row) == "closes"

    def test_a_catalogue_event_with_only_its_dates_happens(self) -> None:
        row = item(
            type="event",
            origin="catalogue",
            deadline="2027-03-19",
            evidence_quote="March 19-21, 2027 in Springfield",
        )
        assert date_role(row) == "happens"

    def test_a_catalogue_event_with_no_evidence_is_empty(self) -> None:
        row = item(type="event", origin="catalogue", deadline="2027-03-19", evidence_quote=" ")
        assert date_role(row) is None

    def test_anything_else_closes(self) -> None:
        assert date_role(item(deadline="2027-03-19")) == "closes"
        assert date_role(item(type="event", origin="devpost", deadline="2027-03-19")) == "closes"

    def test_a_catalogue_event_on_its_readings_dates_happens(self) -> None:
        event = item(type="event", origin="catalogue", deadline="2027-01-19")
        reading = {"kind": "compete", "duration": "3 days (January 19-21, 2027)"}
        assert date_role(event, reading) == "happens"
        assert date_role(item(**{**event, "deadline": "2027-01-21T23:59"}), reading) == "happens"

    def test_a_catalogue_event_before_its_readings_dates_closes(self) -> None:
        event = item(type="event", origin="catalogue", deadline="2027-01-06")
        reading = {"kind": "attend", "duration": "3 days (January 19-21, 2027)"}
        assert date_role(event, reading) == "closes"

    def test_a_catalogue_event_after_its_readings_dates_is_empty(self) -> None:
        event = item(type="event", origin="catalogue", deadline="2027-02-01")
        assert date_role(event, {"kind": "attend", "duration": "Jan 25-27, 2027"}) is None

    def test_a_catalogue_event_the_reading_says_you_apply_to_closes(self) -> None:
        event = item(type="event", origin="catalogue", deadline="2027-03-01")
        assert date_role(event, {"kind": "apply", "duration": "10 weeks"}) == "closes"

    def test_a_catalogue_event_whose_reading_has_no_dates_is_empty(self) -> None:
        event = item(type="event", origin="catalogue", deadline="2027-03-01")
        assert date_role(event, {"kind": "attend", "duration": "2 days"}) is None
        assert date_role(event, {"kind": "attend", "duration": None}) is None
        assert date_role(event, None) is None

    def test_the_items_own_text_still_wins_over_the_reading(self) -> None:
        event = item(
            type="event",
            origin="catalogue",
            deadline="2027-01-25",
            evidence_quote="Register by January 25",
        )
        assert date_role(event, {"kind": "attend", "duration": "Jan 25-27, 2027"}) == "closes"

    def test_a_broken_date_is_left_undecided(self) -> None:
        event = item(type="event", origin="catalogue", deadline="2027-13-45")
        assert date_role(event, {"kind": "attend", "duration": "Jan 25-27, 2027"}) is None


def test_D103_days_of_seminars_are_a_seminar_you_apply_to() -> None:
    """A week you apply for read "apply talk"; a talk you walk into still reads "attend talk"."""
    course = item(opp_type="course", type="position")
    assert kind_of(course, "apply", "week-long seminar") == {"verb": "apply", "noun": "seminar"}
    assert kind_of(course, "attend", "public lecture") == {"verb": "attend", "noun": "talk"}


def test_D103_an_application_read_as_other_keeps_its_own_noun() -> None:
    course = item(opp_type="course", type="position")
    assert kind_of(course, "apply", "other") == {"verb": "apply", "noun": "course"}
    # the verb already says it: "compete" for a contest
    assert kind_of(course, "compete", "essay contest") == {"verb": "compete", "noun": None}
