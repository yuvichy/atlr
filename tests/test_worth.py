"""Worth your time (``atelier.worth``): the rules one by one, on invented programs, for an invented
second-year student who likes tides, kites and safe robots."""

import tomllib
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from atelier.fit import load_fit
from atelier.program_facts import SUBJECTS, clean_record
from atelier.worth import (
    Verdict,
    WantedForm,
    WorthConfig,
    WorthInput,
    annotate,
    class_year,
    parse_worth,
    verdict,
)

TODAY = date(2031, 12, 22)
PAGE = "https://program.example.org/"
INTERESTS = ("Tides", "Robot safety")
RULES = parse_worth(
    tomllib.loads("""
on = true
wanted = ["Lantern Summit"]
[me]
level = "undergraduate"
class_of = 2034
countries = ["US"]
schools = ["North College"]
groups = ["first_generation"]
not_in_groups = ["veteran"]
[places]
home = ["US"]
cool = ["Alaska", "Honolulu"]
near = ["Springfield", "Dayton, Ohio"]
[organizers]
known = ["Kite Guild"]
not_known = ["Prize Mill"]
[numbers]
essay_prize = 500
big_event = 300
hard_to_get_in = 10
[subjects]
hidden = ["law"]
technical = ["computing", "physics"]
counts_as_part = ["Robot safety"]
[forms]
interest_only = ["talk", "exhibition"]
hide_full_time = "abroad"
[[forms.wanted]]
form = "organizer"
abroad = true
why = "helping to run a conference abroad"
[[forms.wanted]]
form = "ambassador"
subject = "space"
why = "campus ambassador for a rocket company"
""")
)

#: A program with no strong reason, all of it known.
PLAIN: dict[str, dict[str, Any]] = {
    "organizer": {"name": "Mill Town College", "type": "university", "standing": "established"},
    "who": {
        "levels": ["undergraduate"],
        "years": None,
        "countries": [],
        "schools": [],
        "groups": [],
    },
    "size": {"admitted": 10},
    "prize": {"usd": 0},
    "place": {"online": False, "city": "Dayton", "region": "Ohio", "country": "US"},
    "trip": {"travel": "not_stated", "housing": "full"},
    "pay": {"value": "paid"},
    "time": {"value": "summer", "every_year": True},
    "form": {"value": "program"},
    "topic": {"words": "river mud", "subjects": ["environment"], "interests": []},
    "technical": {"value": "strong", "what": "field work"},
    "unusual": {"value": False},
}


def facts(**changes: dict[str, Any] | None) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for name, fact in PLAIN.items():
        change = changes.get(name, {})
        raw[name] = None if change is None else {**fact, **change, "source": PAGE}
    return clean_record(raw)


def judge(
    record: dict[str, Any] | None = None,
    rules: WorthConfig = RULES,
    item: dict[str, Any] | None = None,
    **kw: Any,
) -> Verdict:
    program = {
        "id": "p",
        "title": "Mud School",
        "organisation": "Mill Town College",
        **(item or {}),
    }
    record = facts() if record is None else record
    return verdict(program, record, rules, today=TODAY, interests=INTERESTS, **kw)


ABROAD = {"city": "Lima", "region": None, "country": "PE"}
PAID = {"travel": "full", "housing": "full"}


# -- who has the last word ------------------------------------------------------------------------


def test_the_defaults_hide_nothing() -> None:
    assert WorthConfig() == parse_worth({})
    phd = facts(who={"levels": ["phd"]})
    assert judge(phd, WorthConfig()).show and judge(facts(), WorthConfig()).show


def test_the_example_file_hides_nothing_and_names_every_rule() -> None:
    example = Path(__file__).parents[1] / "fit.example.toml"
    assert load_fit(example).worth == WorthConfig()
    names = {"on", "wanted", "hide_if_only_well_known", "me", "places", "organizers"}
    names |= {"numbers", "subjects", "forms"}
    assert set(tomllib.loads(example.read_text())["worth"]) == names


def test_your_own_word_wins_then_what_you_started() -> None:
    phd = facts(who={"levels": ["phd"]})
    assert judge(phd, turned="show") == Verdict(True, "you said so", by="you")
    good = facts(trip=PAID, place=ABROAD)
    assert judge(good, turned="hide").show is False
    assert judge(good, turned="hide", started=True).show is False
    assert judge(phd, started=True).show and judge(phd, started=True).by == "started"
    assert not judge(phd, turned="maybe").show


def test_a_program_you_named_is_shown_with_what_stands_in_the_way() -> None:
    seniors = facts(who={"years": [4]})
    got = judge(seniors, item={"title": "Lantern Summit 2032"})
    assert got.show and got.why == "you asked for this one"
    assert got.back == "seniors only; back in 2033–34"
    assert judge(item={"title": "Lantern Summit"}).back is None


def test_a_program_nobody_judged_stays_shown() -> None:
    got = verdict({"id": "p"}, None, RULES, today=TODAY)
    assert got.show and got.why == "not judged yet" and got.unknown == ("everything",)


# -- not possible for you -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("levels", "why"),
    [
        (["phd", "postdoc"], "PhD level only"),
        (["postdoc", "masters"], "master's level only"),
        (["high_school"], "high school only"),
        (["graduated", "professional"], "needs a finished degree"),
    ],
)
def test_another_level_is_hidden_with_its_name(levels: list[str], why: str) -> None:
    got = judge(facts(who={"levels": levels}, place=ABROAD, trip=PAID))
    assert not got.show and got.why == why and got.back is None


@pytest.mark.parametrize(
    ("who", "every_year", "why", "back"),
    [
        ({"class_of": [2033]}, True, "Class of 2033 only", "back next year"),
        ({"class_of": [2031, 2032]}, True, "Class of 2031 and 2032 only", "back in 2033–34"),
        ({"class_of": [2035]}, True, "Class of 2035 only", None),
        ({"years": [4]}, True, "seniors only", "back in 2033–34"),
        ({"years": [3]}, False, "juniors only", None),
        (
            {"years": [3, 4]},
            None,
            "juniors and seniors only",
            "open to your class next year, if it comes back",
        ),
    ],
)
def test_another_class_year_says_when_it_is_yours(
    who: dict[str, Any], every_year: bool | None, why: str, back: str | None
) -> None:
    record = facts(who=who, time={"every_year": every_year}, place=ABROAD, trip=PAID)
    got = judge(record)
    assert (got.show, got.why, got.back) == (False, why, back)


def test_your_own_class_year_is_open() -> None:
    abroad = {"place": ABROAD, "trip": PAID}
    assert judge(facts(who={"class_of": [2033, 2034], "years": [3]}, **abroad)).show
    assert judge(facts(who={"years": [1, 2]}, **abroad)).show
    assert judge(facts(who={"years": [4]}, **abroad), replace(RULES, class_of=None)).show
    past = judge(facts(who={"years": [1]}, **abroad), replace(RULES, class_of=2032))
    assert past.why == "first-years only" and past.back is None


def test_the_class_year_turns_in_july() -> None:
    assert class_year(2034, date(2032, 6, 30)) == 2 and class_year(2034, date(2032, 7, 1)) == 3


@pytest.mark.parametrize(
    ("item", "years", "show", "back"),
    [
        ({"deadline": "2032-06-30", "deadline_kind": "real"}, [3], False, "back next year"),
        ({"deadline": "2032-07-01", "deadline_kind": "real"}, [3], True, None),
        ({"deadline": "2032-11-01", "deadline_kind": "real"}, [4], False, "back in 2033–34"),
        ({"deadline": "2032-11-01", "deadline_kind": "real"}, [2], False, None),
        ({"deadline": "2030-11-01", "deadline_kind": "real"}, [2], True, None),  # long past
        ({"deadline": "2032-11-01", "deadline_kind": "placeholder"}, [3], False, "back next year"),
        ({"deadline": "some day", "deadline_kind": "real"}, [3], False, "back next year"),
        # no day yet: the cycle in the title closes in the school year before
        ({"title": "Mud School, summer 2033"}, [3], True, None),
        ({"title": "Mud School, summer 2032"}, [3], False, "back next year"),
        ({"title": "Mud School 2032-2033"}, [3], False, "back next year"),
        ({"title": "Mud School (class of 2034)"}, [3], False, "back next year"),
    ],
)
def test_the_class_year_is_yours_on_the_day_the_program_closes(
    item: dict[str, Any], years: list[int], show: bool, back: str | None
) -> None:
    got = judge(facts(who={"years": years}, place=ABROAD, trip=PAID), item=item)
    assert (got.show, got.back) == (show, back)


def test_a_group_you_are_not_known_to_be_in_is_hidden_and_asked_about() -> None:
    abroad = {"place": ABROAD, "trip": PAID}
    got = judge(facts(who={"groups": ["women", "veteran"]}, **abroad))
    assert not got.show and got.why == "for women" and got.ask == ("women",)
    said = judge(facts(who={"groups": ["veteran"]}, **abroad))
    assert not said.show and said.ask == ()
    assert judge(facts(who={"groups": ["women", "first_generation"]}, **abroad)).show
    other = judge(facts(who={"groups": ["other"], "words": "lighthouse keepers"}, **abroad))
    assert other.why == "for lighthouse keepers" and other.ask == ("other",)
    assert got.unknown == other.unknown == ("whether you are in this group",)
    assert said.unknown == ()


def test_a_group_is_only_asked_about_when_your_answer_could_bring_the_program_back() -> None:
    got = judge(facts(who={"groups": ["women"]}))
    assert not got.show and got.why == "for women" and got.ask == ()


def test_other_countries_and_schools() -> None:
    abroad = {"place": ABROAD, "trip": PAID}
    peru = facts(who={"countries": ["PE"], "words": "students in Peru"}, **abroad)
    assert judge(peru).why == "only for students in Peru"
    assert judge(facts(who={"countries": ["PE", "CL"]}, **abroad)).why == "only for PE and CL"
    assert judge(facts(who={"countries": ["PE", "US"]}, **abroad)).show
    east = facts(who={"schools": ["East College"]}, **abroad)
    assert judge(east).why == "only for East College"
    assert judge(facts(who={"schools": ["North College"]}, **abroad)).show
    unsaid = replace(RULES, countries=(), schools=())
    assert judge(peru, unsaid).show and judge(east, unsaid).show


def test_full_time_work_abroad() -> None:
    kite = {"name": "Kite Guild"}
    away = facts(time={"value": "full_time"}, place=ABROAD, organizer=kite)
    assert judge(away).why == "full-time in Lima"
    here = facts(time={"value": "full_time"}, organizer=kite)
    assert judge(here).show
    assert judge(here, replace(RULES, hide_full_time="anywhere")).why == "full-time in Dayton"
    assert judge(away, replace(RULES, hide_full_time="never")).show


def test_a_paid_trip_abroad_counts_during_the_school_year_too_with_a_note() -> None:
    year = {"time": {"value": "full_time"}, "place": ABROAD}
    got = judge(facts(trip=PAID, **year))
    assert got.show and got.why == "paid trip to Lima"
    assert got.note == "full-time during the school year"
    assert not judge(facts(trip={"travel": "full", "housing": "part"}, **year)).show
    assert not judge(facts(trip=PAID, form={"value": "job"}, **year)).show
    everywhere = replace(RULES, hide_full_time="anywhere")
    assert judge(facts(trip=PAID, **year), everywhere).show


def test_full_time_work_on_an_interest_you_named_at_a_known_organizer() -> None:
    robots = replace(RULES, hide_full_time_jobs=True, full_time_for=("Robot safety",))
    job: dict[str, Any] = {
        "form": {"value": "job"},
        "time": {"value": "full_time"},
        "topic": {"interests": [{"name": "Robot safety", "how": "main"}]},
        "organizer": {"standing": "well_known"},
    }
    got = judge(facts(**job), robots)
    assert got.show and got.why == "about Robot safety"
    assert got.note == "full-time during the school year"
    assert judge(facts(**{**job, "who": {"levels": None}, "place": ABROAD}), robots).show
    assert judge(facts(**{**job, "who": {"levels": ["graduated"]}}), robots).why == (
        "needs a finished degree"
    )
    small = {**job, "organizer": {"standing": "established"}}
    named = {**job, "topic": {"interests": [{"name": "Robot safety", "how": "mention"}]}}
    tides = {**job, "topic": {"interests": [{"name": "Tides", "how": "main"}]}}
    part = {**job, "topic": {"interests": [{"name": "Robot safety", "how": "part"}]}}
    assert judge(facts(**part), robots).show  # one that counts as a part of any field
    for other in (small, named, tides):
        assert judge(facts(**other), robots).why == "a full-time job"
    assert judge(facts(**job), replace(robots, full_time_for=())).why == "a full-time job"


def test_a_full_time_job_can_be_hidden_wherever_it_is() -> None:
    known = {"time": {"value": "full_time"}, "organizer": {"name": "Kite Guild"}}
    job = facts(form={"value": "job"}, **known)
    jobs = replace(RULES, hide_full_time_jobs=True)
    assert judge(job).show
    assert judge(job, jobs).why == "a full-time job"
    assert judge(facts(**known), jobs).show  # a fellowship or program stays
    assert judge(facts(form={"value": "job"}, organizer={"name": "Kite Guild"}), jobs).show


def test_weekly_meetings_abroad_beside_your_classes() -> None:
    weekly = {"time": {"value": "part_time"}, "organizer": {"name": "Kite Guild"}}
    away = facts(place=ABROAD, trip=None, **weekly)
    assert judge(away).why == "every week in Lima, beside your classes"
    assert judge(facts(**weekly)).show  # near you
    assert judge(facts(place=ABROAD, trip=PAID, **weekly)).show  # they bring you there
    assert judge(facts(place=ABROAD, form={"value": "organizer"}, **weekly)).show  # done remotely


def test_far_away_with_the_trip_not_paid() -> None:
    kite = {"name": "Kite Guild"}
    ticket = facts(
        form={"value": "conference"}, place=ABROAD, organizer=kite, trip={"travel": "no"}
    )
    assert judge(ticket).why == "in Lima, trip not paid"
    camp = {"trip": {"travel": "no"}, "place": ABROAD, "organizer": kite}
    assert judge(facts(pay={"value": "fee"}, **camp)).why == "in Lima, trip not paid"
    assert judge(facts(**camp)).show  # it pays you
    assert judge(facts(pay=None, **camp)).show  # not known to be unpaid
    assert judge(facts(form={"value": "conference"}, organizer=kite)).show  # near you
    paid = facts(form={"value": "conference"}, place=ABROAD, organizer=kite, trip=PAID)
    assert judge(paid).note is None
    flight = {"kind": {"verb": "attend"}, "reach": {"mode": "flight", "travel": "no"}}
    record = facts(form={"value": "other"}, place=None, trip=None, organizer=kite)
    assert judge(record, item=flight).why == "far away, trip not paid"


def test_a_trip_nobody_says_is_paid_is_noted_and_hides_nothing() -> None:
    """ "Not stated" is no "no": the reason shown must be one that a page gives."""
    event = {"form": {"value": "conference"}, "place": ABROAD, "organizer": {"name": "Kite Guild"}}
    for trip in ({"travel": "not_stated"}, None):
        got = judge(facts(**event, trip=trip))
        assert got.show and got.note == "no page says who pays the trip"
        assert got.unknown == ("who pays the trip",)
    read = {"reach": {"mode": "abroad", "travel": "unknown", "read": "read"}}
    assert judge(facts(**event, trip=None), item=read).show
    near = {**event, "place": {}}
    assert judge(facts(**near)).note is None


# -- one strong reason ----------------------------------------------------------------------------


def test_with_all_known_and_no_reason_it_is_hidden() -> None:
    got = judge()
    assert (got.show, got.why) == (False, "not about your interests, ordinary organizer")
    small = judge(facts(organizer={"standing": "little_known"}))
    assert small.why == "not about your interests, little-known organizer"


def test_really_about_an_interest_and_not_a_mention() -> None:
    def about(name: str, how: str) -> Verdict:
        return judge(facts(topic={"interests": [{"name": name, "how": how}]}))

    assert about("Tides", "main").why == "about Tides"
    assert about("Tides", "part").why == "only touches Tides, ordinary organizer"
    assert about("Robot safety", "part").show and not about("Robot safety", "mention").show
    assert not about("Chess", "main").show  # no longer an interest


def test_a_subject_that_is_an_interest_as_a_whole() -> None:
    mud = replace(RULES, interest_subjects=("environment",))
    assert judge(facts(), mud).why == "about earth, climate and environment"
    talk = facts(form={"value": "talk"})
    assert judge(talk, mud).show and not judge(talk).show
    second = facts(topic={"subjects": ["biology", "environment"]})
    assert not judge(second, mud).show  # only what it is mainly about


def test_the_existing_rating_answers_while_the_topic_is_unknown() -> None:
    fit = {"rating": {"score": 3, "why": "tides"}}
    assert judge(facts(topic=None), item=fit).why == "a strong fit by its rating"
    assert not judge(item=fit).show


def test_a_paid_trip_to_a_cool_place_on_any_topic() -> None:
    assert judge(facts(place=ABROAD, trip=PAID)).why == "paid trip to Lima"
    alaska = {"city": "Nome", "region": "Alaska"}
    assert judge(facts(place=alaska, trip=PAID)).show
    assert not judge(facts(trip=PAID)).show  # near
    plain = {"city": "Tulsa", "region": "Oklahoma"}
    assert not judge(facts(place=plain, trip=PAID)).show
    assert not judge(facts(place=ABROAD, trip={"travel": "part"})).show
    assert not judge(facts(place=ABROAD, trip={"travel": "full", "housing": "no"})).show


def test_a_stay_with_a_stipend_and_a_place_to_sleep_counts_when_no_page_names_the_way_there() -> (
    None
):
    camp: dict[str, Any] = {"place": ABROAD, "trip": {"travel": "not_stated", "housing": "part"}}
    got = judge(facts(**camp))
    assert got.show and got.why == "paid stay in Lima"
    assert got.note == "no page says who pays the trip" and got.unknown == ("who pays the trip",)
    for trip in (
        {"travel": "no", "housing": "full"},
        {"travel": "part", "housing": "full"},  # paid in part: only when it is rare
        {"travel": "not_stated", "housing": "not_stated"},
    ):
        assert not judge(facts(place=ABROAD, trip=trip)).show
    assert not judge(facts(**camp, pay={"value": "unpaid"})).show
    assert not judge(facts(trip=camp["trip"])).show  # near you


def test_a_program_that_no_longer_runs() -> None:
    gone = facts(time={"ended": True}, organizer={"name": "Kite Guild"})
    assert judge(gone).why == "no longer runs" and not judge(gone).show
    assert judge(facts(time={"ended": False}, organizer={"name": "Kite Guild"})).show


def test_a_trip_to_more_than_one_country_is_abroad() -> None:
    many = {"city": None, "region": "field stations abroad", "country": None}
    assert judge(facts(place=many, trip=PAID)).why == "paid trip to field stations abroad"
    ohio = judge(facts(place={**many, "region": "Ohio"}, trip=PAID))
    assert ohio.unknown == ("where it is",)


def test_a_trip_paid_in_part_counts_only_when_it_is_rare() -> None:
    law = {"subjects": ["law"]}
    part = {"place": ABROAD, "trip": {"travel": "part"}, "topic": law}
    rare = facts(unusual={"value": True}, pay={"value": "fee"}, **part)
    assert judge(rare).why == "a rare trip to Lima, partly paid"
    assert not judge(facts(**part)).show


def test_the_getting_there_facts_answer_where_the_record_does_not() -> None:
    reach = {"mode": "abroad", "place": "Kyoto", "travel": "full", "housing": "full"}
    record = facts(place=None, trip=None)
    assert judge(record, item={"reach": reach}).why == "paid trip to Kyoto"
    honolulu = {**reach, "mode": "flight", "place": "Honolulu"}
    assert judge(record, item={"reach": honolulu}).show
    springfield = {**reach, "mode": "flight", "place": "Springfield"}
    assert not judge(record, item={"reach": springfield}).show
    remote = {"mode": "remote", "travel": "unknown", "read": "blocked"}
    assert not judge(record, item={"reach": remote}).show
    unsaid = {**reach, "travel": "unknown", "read": "read"}
    assert judge(record, item={"reach": unsaid}).unknown == ("who pays the trip",)
    online = {**facts(), "place": {"online": False, "source": PAGE}}
    assert not judge(online).show and judge({**online, "trip": record["trip"]}).show
    dash = {**reach, "mode": "–"}
    assert judge(record, item={"reach": dash}).unknown == ("where it is",)


def test_a_judged_place_wins_over_the_guess_that_campus_programs_are_at_home() -> None:
    """A course on a university's own site was taken to be on campus, so a term in Athens that you
    pay for counted as near, and was shown for its well-known organizer."""
    campus = {"mode": "Chicago", "place": "Chicago", "campus": True, "pay": None}
    athens = {"online": False, "city": "Athens", "country": "GR"}
    record = {
        "form": {"value": "course"},
        "organizer": {"name": "Study Abroad", "standing": "famous"},
        "pay": {"value": "fee"},
        "trip": {"travel": "no", "housing": "no"},
        "place": athens,
    }
    found = judge(record, item={"reach": campus})
    assert not found.show and found.why == "in Athens, trip not paid"
    here = {**record, "place": {"online": False, "city": "Chicago", "country": "US"}}
    assert judge(here, item={"reach": campus}).show
    elsewhere = {**record, "place": {"online": False, "city": "Springfield", "country": "US"}}
    assert "trip not paid" not in judge(elsewhere, item={"reach": campus}).why  # how far: unknown


def test_a_known_organizer_or_a_hard_place_to_get() -> None:
    assert judge(facts(organizer={"standing": "famous"})).why == "well known: Mill Town College"
    assert judge(facts(organizer={"name": "Kite Guild"})).show
    mill = facts(organizer={"name": "Prize Mill", "standing": "famous"})
    assert not judge(mill).show
    assert judge(facts(size={"percent": 8})).why == "hard to get in: about 8 in 100"
    assert not judge(facts(size={"percent": 30})).show


KNOWN = {"standing": "well_known"}


@pytest.mark.parametrize(
    "changes",
    [
        {"organizer": {"standing": "famous"}},
        {"organizer": {**KNOWN, "name": "North College"}},
        {"organizer": KNOWN, "who": {"schools": ["North College"]}},
        {"organizer": KNOWN, "place": ABROAD, "trip": PAID},
        {"organizer": KNOWN, "place": ABROAD, "trip": None},  # it may be paid
        {"organizer": KNOWN, "size": {"percent": 8}},
        {"organizer": KNOWN, "topic": {"interests": [{"name": "Tides", "how": "main"}]}},
        {"organizer": KNOWN, "topic": {"interests": [{"name": "Tides", "how": "part"}]}},
        {"organizer": KNOWN, "topic": {"subjects": ["physics"]}},  # real technical work
        {"organizer": KNOWN, "topic": {"subjects": ["physics"]}, "form": {"value": "contest"}},
        {"organizer": KNOWN, "topic": None},  # not known to be off your interests
        {"organizer": KNOWN, "form": {"value": "hackathon"}},
        {"organizer": KNOWN, "form": {"value": "research_contest"}},
        {"organizer": KNOWN, "form": {"value": "essay_contest"}},
    ],
)
def test_a_known_name_alone_can_be_too_little(changes: dict[str, Any]) -> None:
    strict = replace(RULES, hide_if_only_well_known=True)
    why = "not about your interests, only a well-known organizer: Mill Town College"
    for form in ("program", "contest"):
        plain = facts(organizer=KNOWN, form={"value": form})
        assert judge(plain).show
        assert (judge(plain, strict).show, judge(plain, strict).why) == (False, why)
    mention = facts(organizer=KNOWN, topic={"interests": [{"name": "Tides", "how": "mention"}]})
    assert not judge(mention, strict).show
    assert judge(facts(**changes), strict).show
    named = judge(facts(organizer=KNOWN), strict, item={"title": "Lantern Summit"})
    assert named.show


def test_at_your_own_school_by_the_name_atlr_holds() -> None:
    strict = replace(RULES, hide_if_only_well_known=True)
    lab = facts(organizer={**KNOWN, "name": "Mud Laboratory"})
    assert judge(lab, strict, item={"organisation": "North College"}).show
    assert judge(lab, strict, item={"title": "Mud Contest (North College)"}).show
    assert not judge(lab, strict).show


def test_a_free_tool_is_no_opportunity_and_has_a_line_of_its_own() -> None:
    tool = facts(form={"value": "free_tool"}, organizer=FAMOUS)
    got = judge(tool)
    assert (got.show, got.tool) == (False, True)
    assert got.why == "a free tool or discount, not an opportunity"
    assert judge(tool, started=True).show and not judge(tool, turned="hide").tool
    phd = facts(form={"value": "free_tool"}, who={"levels": ["phd"]})
    assert judge(phd).why == "PhD level only" and not judge(phd).tool
    assert not judge().tool


def test_real_technical_work_in_a_subject_that_counts() -> None:
    physics = {"subjects": ["physics"]}
    assert judge(facts(topic=physics)).why == "real technical work: field work"
    assert judge(facts(topic=physics, technical={"what": None})).why == "real technical work"
    assert not judge(facts(topic=physics, technical={"value": "some"})).show
    assert judge(rules=replace(RULES, technical_subjects=())).show  # any subject


def test_a_rare_chance() -> None:
    assert judge(facts(unusual={"value": True, "what": "a lighthouse"})).why == (
        "a rare chance: a lighthouse"
    )
    rare = {"value": True}
    assert judge(facts(unusual=rare)).why == "a rare chance"
    fee = {"value": "fee"}
    assert not judge(facts(unusual=rare, pay=fee)).show
    assert judge(facts(unusual=rare, pay=fee, trip={"travel": "part"})).show


def test_paid_research_on_a_rare_subject() -> None:
    mud = replace(RULES, rare_subjects=("environment",))
    assert judge(facts(), mud).why == (
        "a rare subject: paid research on earth, climate and environment"
    )
    assert not judge(facts(pay={"value": "unpaid"}), mud).show
    assert not judge(facts(technical={"value": "none"}), mud).show


def test_kinds_that_are_always_worth_it() -> None:
    team = {"value": "organizer"}
    assert judge(facts(form=team, place=ABROAD)).why == "helping to run a conference abroad"
    assert not judge(facts(form=team)).show
    campus = facts(form={"value": "ambassador"}, topic={"subjects": ["space"]})
    assert judge(campus).why == "campus ambassador for a rocket company"


@pytest.mark.parametrize(
    ("gone", "unknown"),
    [
        ({"topic": None}, ("what it is about",)),
        ({"organizer": None}, ("who runs it",)),
        ({"topic": {"subjects": ["physics"]}, "technical": None}, ("the work",)),
        ({"place": ABROAD, "trip": None}, ("who pays the trip",)),
        ({"place": None, "trip": PAID}, ("where it is",)),
    ],
)
def test_an_unknown_fact_never_counts_as_a_no(
    gone: dict[str, Any], unknown: tuple[str, ...]
) -> None:
    got = judge(facts(**gone))
    assert got.show and got.unknown == unknown and got.why == f"not known yet: {unknown[0]}"


def test_an_unknown_fact_that_could_change_nothing_does_not_keep_it() -> None:
    online = {"online": True}
    assert not judge(facts(place=online, trip=None, size=None, technical=None)).show


@pytest.mark.parametrize("form", ["job", "internship"])
def test_a_posting_that_names_no_paid_trip_is_judged_on_the_rest(form: str) -> None:
    posting = {"form": {"value": form}, "place": ABROAD, "trip": None}
    assert judge(facts(**posting)).why == "not about your interests, ordinary organizer"
    assert judge(facts(**posting, organizer=None)).unknown == ("who runs it",)
    assert judge(facts(**{**posting, "trip": PAID})).why == "paid trip to Lima"


# -- contests, essays, talks, hidden subjects -----------------------------------------------------

HACK = {"value": "hackathon"}
SMALL = {"name": "Some Person", "type": "person", "standing": "little_known"}
FAMOUS = {"name": "Big Lab", "type": "lab", "standing": "famous"}
ONLINE = {"online": True}
TIDES = {"interests": [{"name": "Tides", "how": "main"}]}


@pytest.mark.parametrize(
    ("changes", "show", "why"),
    [
        ({"organizer": SMALL, "place": ONLINE}, False, "small online hackathon"),
        ({"organizer": SMALL, "topic": TIDES}, False, "small hackathon"),
        ({"place": ONLINE}, False, "small online hackathon"),
        (
            {"place": ONLINE, "size": {"admitted": 900}},
            False,
            "online hackathon by an ordinary organizer",
        ),
        ({"size": None}, False, "hackathon by an ordinary organizer, size not known"),
        ({"size": {"attending": 1200}}, True, "a big one: about 1,200 people"),
        ({"size": {"attending": 300}, "place": None}, True, "a big one: about 300 people"),
        ({"organizer": FAMOUS}, True, "well known: Big Lab"),
        ({"organizer": FAMOUS, "place": ONLINE}, True, "well known: Big Lab"),
        (
            {"organizer": {**FAMOUS, "type": "student_club"}, "place": ONLINE},
            False,
            "small online hackathon",
        ),
        ({"organizer": SMALL, "place": ABROAD, "trip": PAID}, True, "paid trip to Lima"),
        ({"organizer": None}, True, "hackathon, who runs it is not known yet"),
    ],
)
def test_hackathons(changes: dict[str, Any], show: bool, why: str) -> None:
    got = judge(facts(form=HACK, **changes), item={"title": "Global Famous Challenge"})
    assert (got.show, got.why) == (show, why)


def test_a_contest_at_your_own_school_is_a_campus_event() -> None:
    ours = {"name": "Mud Hacks, North College", "type": "student_club"}
    assert judge(facts(form=HACK, organizer=ours)).why == "run at your own school"
    assert judge(facts(form=HACK, organizer=ours, place=None)).show
    assert not judge(facts(form=HACK, organizer=ours, place=ONLINE)).show


def test_a_contest_whose_size_nobody_knows_says_so() -> None:
    """The one place where an unknown fact does not keep a program: a contest needs a reason."""
    got = judge(facts(form=HACK, size=None))
    assert not got.show and got.unknown == ("how many attend",)
    assert judge(facts(form=HACK, size=None, place=ONLINE)).unknown == ()


def test_a_research_style_contest_by_a_real_organizer() -> None:
    research = {"value": "research_contest"}
    assert judge(facts(form=research, place=ONLINE)).why == "a research-style contest"
    assert judge(facts(form=research, organizer=SMALL)).why == "small contest"


def test_the_kind_answers_while_the_form_is_unknown() -> None:
    record = facts(form=None, organizer=SMALL)
    noun = {"kind": {"verb": "compete", "noun": "hackathon"}}
    assert judge(record, item=noun).why == "small hackathon"
    assert judge(record, item={"kind": {"verb": "compete"}}).why == "small contest"


@pytest.mark.parametrize(
    ("changes", "show", "why"),
    [
        ({"prize": {"usd": 4000}}, True, "$4,000 prize"),
        ({"prize": {"usd": 50}}, False, "essay contest, $50 prize"),
        ({}, False, "essay contest, no prize"),
        ({"organizer": FAMOUS}, True, "well known: Big Lab"),
        ({"prize": None}, True, "essay contest, the prize is not known yet"),
        ({"organizer": None}, True, "essay contest, who runs it is not known yet"),
    ],
)
def test_essay_contests(changes: dict[str, Any], show: bool, why: str) -> None:
    got = judge(facts(form={"value": "essay_contest"}, **changes))
    assert (got.show, got.why) == (show, why)


def test_talks_only_on_your_interests() -> None:
    talk = {"value": "talk"}
    got = judge(facts(form=talk, organizer=FAMOUS))
    assert (got.show, got.why) == (False, "talk, not on your interests: river mud")
    assert judge(facts(form=talk, topic={"words": None})).why == "talk, not on your interests"
    assert judge(facts(form=talk, topic=TIDES)).show
    assert judge(facts(form=talk, topic=None)).unknown == ("what it is about",)


def test_a_hidden_subject_is_shown_only_for_a_trip_or_an_interest_that_counts_in_any_field() -> (
    None
):
    law = {"subjects": ["law", "physics"]}
    assert judge(facts(topic=law, organizer=FAMOUS)).why == "about law"
    assert not judge(facts(topic={**law, **TIDES})).show
    safety = {"interests": [{"name": "Robot safety", "how": "part"}]}
    assert judge(facts(topic={**law, **safety})).show
    assert judge(facts(topic=law, place=ABROAD, trip=PAID)).why == "paid trip to Lima"
    unread = judge(facts(topic=law, place=ABROAD, trip=None))
    assert unread.show and unread.unknown == ("who pays the trip",)
    posting = {"form": {"value": "internship"}, "place": ABROAD, "trip": None}
    hired = judge(facts(topic=law, **posting))
    assert not hired.show and hired.unknown == ("who pays the trip",)
    assert judge(facts(topic=law, form={"value": "internship"})).unknown == ()


def test_a_hidden_subject_holds_for_contests_and_not_for_essay_prizes() -> None:
    law = {"subjects": ["law"]}
    contest = facts(form={"value": "contest"}, topic=law, organizer=FAMOUS)
    assert judge(contest).why == "about law"
    essay = facts(form={"value": "essay_contest"}, topic=law, prize={"usd": 900})
    assert judge(essay).why == "$900 prize"
    talk = facts(form={"value": "talk"}, topic={**law, "words": "town halls"})
    assert judge(talk).why == "talk, not on your interests: town halls"


def test_a_stipend_the_page_reading_found_counts_as_pay() -> None:
    camp = facts(place=ABROAD, trip={"travel": "no"}, pay=None, organizer=FAMOUS)
    assert judge(camp, item={"assessment": {"perks": [{"kind": "stipend"}]}}).show
    assert judge(camp, item={"paid": True}).show


# -- the site -------------------------------------------------------------------------------------


def test_annotate_marks_every_program_and_counts() -> None:
    items: list[dict[str, Any]] = [
        {"id": "lab", "type": "lab"},
        {"id": "a", "type": "event", "title": "A"},
        {"id": "b", "type": "event", "title": "B", "merged_ids": ["old-b"]},
        {"id": "c", "type": "event", "title": "C", "former_ids": ["old-c"]},
        {"id": "d", "type": "event", "title": "D", "application": True},
        {"id": "e", "type": "event", "title": "E", "status": "past"},
        {"id": "f", "type": "event", "title": "F"},
        {"id": "g", "type": "event", "title": "G"},
    ]
    entry = {"facts": facts()}
    known = {"organizer": {"name": "Kite Guild"}}
    group = {"facts": facts(who={"groups": ["women"]}, **known)}
    odd = {"facts": facts(who={"groups": ["other"], "words": "lighthouse keepers"}, **known)}
    given = WorthInput(
        RULES,
        INTERESTS,
        {"a": entry, "old-b": entry, "c": entry, "d": entry, "e": entry, "f": group, "g": odd},
        {
            "old-c": {"worth": "show", "worth_at": "2031-12-22"},
            "c": {"worth": "", "star": False},
            "a": {"star": False, "note": ""},
            "b": {"star": True},
        },
    )
    got = annotate(items, given, TODAY)
    shown = {i["id"]: i["worth"]["show"] for i in items if "worth" in i}
    assert shown == {
        "a": False,
        "b": True,
        "c": True,
        "d": True,
        "e": False,
        "f": False,
        "g": False,
    }
    c = items[3]["worth"]
    assert c["by"] == "you" and c["rule"]["show"] is False
    assert items[2]["worth"]["by"] == "started" and items[2]["worth_facts"] == entry["facts"]
    assert "worth" not in items[0]
    ask = [{"group": "women", "words": "women", "programs": 1}]
    about = [{"id": "g", "words": "lighthouse keepers"}]
    assert got == {
        "on": True,
        "shown": 3,
        "hidden": 3,
        "tools": 0,
        "unjudged": 0,
        "ask": ask,
        "ask_about": about,
    }


@pytest.mark.parametrize(
    ("mark", "started"),
    [
        ({"mine_fit": 4}, True),
        ({"mine_fit": 3}, False),
        ({"mine": 2}, True),
        ({"mine": 1}, False),
        ({"mine": 3, "mine_fit": 1}, False),  # the newer scale wins
        ({"follow": "2032-02-01"}, True),
        ({"follow": "off"}, False),
        ({"dates": {"interview": "2032-02-01"}}, True),
        ({"dates": {}}, False),
        ({"due": "2032-02-01"}, True),
    ],
)
def test_your_own_rating_dates_and_reminders_keep_a_program(
    mark: dict[str, Any], started: bool
) -> None:
    items = [{"id": "a", "type": "event", "title": "A"}]
    annotate(items, WorthInput(RULES, INTERESTS, {"a": {"facts": facts()}}, {"a": mark}), TODAY)
    worth: Any = items[0]["worth"]
    assert (worth["show"], worth["by"]) == ((True, "started") if started else (False, "rules"))


def test_tools_are_counted_apart_and_a_note_reaches_the_page() -> None:
    tool = {"facts": facts(form={"value": "free_tool"})}
    away = {"facts": facts(time={"value": "full_time"}, place=ABROAD, trip=PAID)}
    items = [{"id": i, "type": "event", "title": i} for i in ("tool", "away")]
    got = annotate(items, WorthInput(RULES, INTERESTS, {"tool": tool, "away": away}), TODAY)
    assert (got["shown"], got["hidden"], got["tools"]) == (1, 0, 1)
    first, second = (i["worth"] for i in items)
    assert first["tool"] is True and second["tool"] is False  # type: ignore[index]
    assert second["note"] == "full-time during the school year"  # type: ignore[index]


def test_every_hidden_program_has_a_group_in_plain_words() -> None:
    """The page counts the hidden ones by group; a row's own reason says more."""
    club = {"name": "Mill Club", "standing": "established"}
    plain = "not about your interests, ordinary organizer"
    level, group = "for another level of study or work", "for a group you have not said you are in"
    contests = "hackathons and contests that are small or by an ordinary organizer"
    law = "about " + SUBJECTS["law"]
    meeting = {"form": {"value": "conference"}, "place": ABROAD}
    wants: list[tuple[str, dict[str, Any]]] = [
        ("no longer running", {"time": {"ended": True}}),
        (level, {"who": {"levels": ["phd"]}}),
        (group, {"who": {"groups": ["women"]}}),
        ("only for other schools or countries", {"who": {"schools": ["South College"]}}),
        ("for another class year", {"who": {"years": [3]}}),
        ("full-time work", {"time": {"value": "full_time"}, "place": ABROAD}),
        (
            "every week abroad, beside your classes",
            {"time": {"value": "part_time"}, "place": ABROAD},
        ),
        ("far away, and you would pay the trip", {**meeting, "trip": {"travel": "no"}}),
        ("essay contests with a small prize or none", {"form": {"value": "essay_contest"}}),
        (contests, {"form": {"value": "hackathon"}, "organizer": club, "place": {"online": True}}),
        ("talks and shows not on your interests", {"form": {"value": "talk"}}),
        (law, {"topic": {"subjects": ["law"]}}),
        (plain, {}),
    ]
    for words, change in wants:
        got = judge(facts(**change))
        assert (got.show, got.group) == (False, words), change
    name = {"organizer": {"standing": "well_known"}, "technical": {"value": "none"}}
    off = replace(RULES, hide_if_only_well_known=True)
    assert judge(facts(**name), off).group == "not about your interests, only a well-known name"
    assert judge(facts(topic=None)).group is None  # shown


def test_switched_off_the_verdicts_are_there_for_the_page_to_offer() -> None:
    items = [{"id": "a", "type": "event", "title": "A"}]
    given = WorthInput(replace(RULES, on=False), INTERESTS, {"a": {"facts": facts()}})
    got = annotate(items, given, TODAY)
    worth: Any = items[0]["worth"]
    assert (got["on"], got["hidden"], worth["show"]) == (False, 1, False)
    plain = "not about your interests, ordinary organizer"
    assert worth["rule"] == {"show": False, "why": plain, "group": plain, "tool": False}


# -- your rules -----------------------------------------------------------------------------------


def test_the_rules_are_read() -> None:
    assert parse_worth({}).days_to_get_there == 21
    assert parse_worth({"numbers": {"days_to_get_there": 0}}).days_to_get_there == 0
    assert RULES.wanted_forms[0] == WantedForm(
        "organizer", "helping to run a conference abroad", None, True
    )
    assert RULES.standings == ("famous", "well_known")
    only = parse_worth({"organizers": {"standings": ["famous"]}})
    assert only.standings == ("famous",)
    more = parse_worth(
        {"hide_if_only_well_known": True, "forms": {"full_time_for": ["Robot safety"]}}
    )
    assert more.hide_if_only_well_known and more.full_time_for == ("Robot safety",)


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        (3, "worth must be a table"),
        ({"place": {}}, "unknown names: place"),
        ({"on": "yes"}, "worth.on"),
        ({"hide_if_only_well_known": 1}, "worth.hide_if_only_well_known must be true or false"),
        ({"me": {"level": "wizard"}}, "worth.me.level"),
        ({"me": {"class_of": -1}}, "worth.me.class_of"),
        ({"me": {"class_of": True}}, "worth.me.class_of"),
        ({"numbers": {"days_to_get_there": "3 weeks"}}, "worth.numbers.days_to_get_there"),
        ({"me": {"groups": ["wizards"]}}, "knows no 'wizards'"),
        ({"places": {"cool": "Lima"}}, "worth.places.cool must be a list"),
        ({"places": {"cool": ["x" * 200]}}, "worth.places.cool is too long"),
        ({"forms": {"hide_full_time": "sometimes"}}, "hide_full_time"),
        ({"forms": {"hide_full_time_jobs": "yes"}}, "hide_full_time_jobs must be true or false"),
        ({"places": {"contests": "Peru"}}, "worth.places.contests must be a list"),
        ({"places": {"contests": ["pe"]}}, "worth.places.contests: write the country 'pe' as 'PE'"),
        ({"subjects": {"rare": ["wizardry"]}}, "knows no 'wizardry'"),
        ({"forms": {"wanted": {}}}, "tables"),
        ({"forms": {"wanted": [{"form": "party", "why": "x"}]}}, "needs a form"),
        ({"forms": {"wanted": [{"form": "talk", "why": " "}]}}, "needs a why"),
    ],
)
def test_a_broken_rule_is_named(raw: object, words: str) -> None:
    with pytest.raises(ValueError, match=words):
        parse_worth(raw)
