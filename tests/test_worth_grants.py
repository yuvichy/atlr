"""A grant could pay the trip (DESIGN 70): what comes back by it, in which words, and that nothing
else changes. The rules, the student and the programs of ``test_worth``; invented grants."""

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import make_env, setup_root, site_data
from test_worth import ABROAD, INTERESTS, RULES, TODAY, facts

from atelier.pipeline import Paths, run_full, run_light
from atelier.program_facts import make_entry
from atelier.trip_grants import NO_GRANTS, Me, TripGrant, TripGrants
from atelier.worth import Verdict, WorthInput, annotate, verdict

FUND = TripGrant(
    id="kite-fund",
    name="Kite Fund",
    url="https://kites.example.edu/fund",
    conditions="The guild decides.",
    amount={"near": 275, "home": 275, "abroad": 275},
    pays=("conference",),
    maybe=("course", "volunteer", "contest", "hackathon"),
    must="accepted",
    last_day=date(2032, 5, 19),
    days_before=10,
)
FUNDS = TripGrants((FUND,), professional=("Mud Forum",), academic=("Mud Science",))
TIDES: dict[str, Any] = {
    "words": "tides",
    "subjects": ["physics"],
    "interests": [{"name": "Tides", "how": "main"}],
}
UNPAID: dict[str, dict[str, Any]] = {
    "place": ABROAD,
    "trip": {"travel": "no", "housing": "no"},
    "pay": {"value": "unpaid", "words": None},
    "form": {"value": "conference"},
    "technical": {"value": "none"},
}
FORUM = {"id": "p", "title": "Mud Forum 2032", "organisation": "Mill Town College"}
SUMMER = {**FORUM, "starts": "2032-06-29"}


def judge(
    item: dict[str, Any] | None = None,
    grants: TripGrants = FUNDS,
    topic: dict[str, Any] | None = None,
    rules: Any = RULES,
    **changes: Any,
) -> Verdict:
    record = facts(**{**UNPAID, "topic": topic or TIDES, **changes})
    return verdict(item or SUMMER, record, rules, today=TODAY, interests=INTERESTS, grants=grants)


def test_a_program_of_yours_comes_back_when_a_grant_could_pay() -> None:
    got = judge()
    assert got.show and got.reasons == ("about Tides",)
    assert got.why == "about Tides; a grant pays up to $275 of the trip (apply by May 19)"
    assert got.grant is not None and got.grant["rest"] == "you pay the rest of the trip"
    course = judge(form={"value": "course"}, pay={"value": "fee", "words": "$715 with lunch"})
    assert course.why == "about Tides; a grant may pay up to $275 of the trip (apply by May 19)"
    assert course.grant is not None and "at least $440 of the fee" in course.grant["rest"]


def test_without_a_grant_that_fits_it_stays_hidden_as_it_was() -> None:
    hidden = Verdict(False, "in Lima, trip not paid", group="far away, and you would pay the trip")
    assert judge(grants=TripGrants()) == hidden
    assert judge(form={"value": "job"}) == hidden  # it pays no jobs
    assert judge({**FORUM, "title": "Mud Science 2032"}) == hidden  # a research conference
    crew = {**FORUM, "title": "Mud Science 2032 volunteers"}
    assert judge(crew, form={"value": "organizer"}).why == hidden.why
    late = replace(FUND, last_day=TODAY - timedelta(days=1))
    assert judge(grants=replace(FUNDS, grants=(late,))) == hidden
    talk = replace(FUND, must="present")
    assert judge(grants=replace(FUNDS, grants=(talk,))) == hidden  # you present nothing there


def test_a_research_conference_comes_back_only_by_money_of_its_own() -> None:
    science = {**SUMMER, "title": "Mud Science 2032 volunteers"}
    assert not judge(science).show
    own = replace(FUND, id="own", name="Mud Science Aid", events=("Mud Science",), maybe=())
    own = replace(own, pays=("academic_conference",), amount={"abroad": 640})
    got = judge(science, grants=replace(FUNDS, grants=(FUND, own)))
    assert got.show and got.grant is not None and got.grant["name"] == "Mud Science Aid"
    assert [a["name"] for a in got.grant["also"]] == ["Kite Fund"]
    # one that is shown for a reason of its own names the grant with its doubt
    named = judge({**science, "title": "Lantern Summit volunteers, a Mud Science meeting"})
    assert named.grant is not None and "ask the grant office" in named.grant["doubts"][0]


def test_who_only_attends_a_research_conference_is_named_no_grant() -> None:
    silent = {"trip": {"travel": "not_stated", "housing": "no"}}
    got = judge({**SUMMER, "title": "Mud Science 2032"}, **silent)
    assert got.show and got.why == "about Tides" and got.grant is None
    assert got.note == "no page says who pays the trip"
    contest = {**SUMMER, "title": "Student Contest at Mud Science 2032"}
    assert judge(contest, form={"value": "research_contest"}, **silent).grant is not None


def test_outside_your_interests_nothing_changes() -> None:
    mud = {"words": "mud", "subjects": ["environment"], "interests": []}
    touched = {**TIDES, "interests": [{"name": "Tides", "how": "mention"}]}
    for topic in (mud, touched):
        assert judge(topic=topic) == judge(topic=topic, grants=TripGrants())
        assert not judge(topic=topic).show
    famous = {"name": "Kite Guild", "standing": "famous"}
    assert judge(topic=mud, organizer=famous).why == "in Lima, trip not paid"


def test_a_hidden_subject_needs_an_interest_that_counts_there() -> None:
    law = {"words": "law", "subjects": ["law"], "interests": [{"name": "Tides", "how": "main"}]}
    assert not judge(topic=law).show
    robots = {**law, "interests": [{"name": "Robot safety", "how": "part"}]}
    assert judge(topic=robots).why.startswith("about Robot safety; a grant pays")


def test_what_else_stands_in_the_way_still_does() -> None:
    assert judge(who={"levels": ["phd"]}).why == "PhD level only"
    assert judge(who={"levels": ["undergraduate"], "years": [4]}).why == "seniors only"
    small = {"name": "Mud Club", "standing": "little_known"}
    contest = judge(form={"value": "hackathon"}, organizer=small, size={"attending": 40})
    assert (contest.show, contest.why, contest.grant) == (False, "small hackathon", None)


def test_a_page_that_says_nothing_about_the_trip_counts_like_one_that_says_no() -> None:
    silent = {"trip": {"travel": "not_stated", "housing": "no"}}
    before, got = judge(grants=TripGrants(), **silent), judge(**silent)
    assert before.show and got.show and got.reasons == before.reasons
    assert got.why == "about Tides; a grant pays up to $275 of the trip (apply by May 19)"
    assert got.grant is not None and got.note is None
    assert got.grant["rest"] == "no page says who pays the rest of the trip"
    mud = {"words": "mud", "subjects": ["environment"], "interests": []}
    assert judge(topic=mud, **silent) == judge(topic=mud, grants=TripGrants(), **silent)


def test_where_nobody_read_who_pays_the_trip_no_grant_is_named() -> None:
    """It may well be paid: "a fully-funded week", and the reading left the trip empty."""
    unread: dict[str, Any] = {"trip": {"travel": None, "housing": "no"}}
    assert judge(**unread) == judge(grants=TripGrants(), **unread)
    assert judge(**unread).show and judge(trip=None).grant is None
    # a contest that is listed for its place says "size not said", and its grant with it
    assert jam(grants=FUNDS, trip=None).grant is not None


def test_what_is_paid_or_near_is_shown_as_before() -> None:
    for travel in ("part", "full"):
        same: dict[str, Any] = {"trip": {"travel": travel, "housing": "no"}}
        assert judge(**same) == judge(grants=TripGrants(), **same)
    paid: dict[str, Any] = {"form": {"value": "course"}, "pay": {"value": "paid"}}
    assert judge(**paid) == judge(grants=TripGrants(), **paid)
    near: dict[str, Any] = {"place": {"city": "Dayton", "region": "Ohio", "country": "US"}}
    assert judge(**near) == judge(grants=TripGrants(), **near)


def test_the_day_it_starts_decides_until_when() -> None:
    assert judge({**FORUM, "starts": "2032-02-20"}).why.endswith("(apply by Feb 10)")
    unknown = "(apply 10 days before it starts; the grant itself closes May 19)"
    assert judge(FORUM).why.endswith(unknown)
    assert not judge({**FORUM, "starts": "2031-12-31"}).show  # too late for this grant
    # its own last day to apply is not the day it happens
    closes = {"deadline": "2032-06-03", "deadline_kind": "real", "date_role": "closes"}
    assert "may pay" in judge({**SUMMER, **closes}).why
    on = {"deadline": "2032-06-03", "deadline_kind": "real", "date_role": "happens"}
    assert "grant pays" in judge({**SUMMER, **on}).why


@pytest.mark.parametrize("status", ["closed", "next_year"])
def test_one_you_cannot_enter_now_is_named_no_grant(status: str) -> None:
    """The date of this round is nothing to pay a trip for, and the next one's is not known."""
    over = {**SUMMER, "open_status": status}
    assert not judge(over).show and judge({**SUMMER, "open_status": "upcoming"}).show
    silent = {"trip": {"travel": "not_stated", "housing": "no"}}
    assert judge(over, **silent) == judge(over, grants=TripGrants(), **silent)
    assert judge(over, **silent).show
    contest = verdict(
        {**over, "title": "Mud Jam"}, facts(**{**UNPAID, **JAM}), AWAY, today=TODAY, grants=FUNDS
    )
    assert contest.why == "hackathon in Lima, size not said" and contest.grant is None


def test_one_you_asked_for_by_name_says_the_grant_in_place_of_the_obstacle() -> None:
    named = {**SUMMER, "title": "Lantern Summit"}
    before = judge(named, grants=TripGrants())
    assert before.back == "in Lima, trip not paid" and before.grant is None
    got = judge(named, grants=replace(FUNDS, professional=("Lantern Summit",)))
    assert got.why.startswith("you asked for this one; a grant pays up to $275") and not got.back


def test_a_group_you_are_asked_about_counts_the_grant() -> None:
    """A question is worth asking when a yes, and a grant, would bring the program back."""
    who = {"levels": ["undergraduate"], "groups": ["women"]}
    assert judge(who=who).ask == ("women",)
    assert judge(who=who, grants=TripGrants()).ask == ()


@pytest.mark.parametrize(("country", "place"), [("PE", "abroad"), ("US", "home"), (None, None)])
def test_the_place_as_a_grant_asks_for_it(country: str | None, place: str | None) -> None:
    sums = {"home": 130, "abroad": 640}
    there = {"city": "Tulsa", "region": None, "country": country}
    item = {**SUMMER, "reach": {"mode": "flight"}}
    got = judge(item, grants=replace(FUNDS, grants=(replace(FUND, amount=sums),)), place=there)
    assert got.grant is not None
    assert got.grant["amount"] == {"abroad": "up to $640", "home": "up to $130"}.get(
        place or "home"
    )


def test_your_class_and_your_school() -> None:
    own = replace(FUND, own_school=True, years=(2,))
    grants = replace(FUNDS, grants=(own,))
    assert not judge(grants=grants).show
    school = {"name": "North College", "standing": "established"}
    assert judge(grants=grants, organizer=school).show  # Class of 2034 is in its second year
    first = replace(FUNDS, grants=(replace(own, years=(1,)),))
    assert not judge(grants=first, organizer=school).show
    nobody = replace(RULES, class_of=None)
    assert judge(grants=first, organizer=school, rules=nobody).show  # not known: no no


def test_the_page_gets_the_grant_also_for_what_you_starred() -> None:
    items = [
        {**SUMMER, "id": "a", "type": "event"},
        {**SUMMER, "id": "b", "type": "event"},
        {**SUMMER, "id": "c", "type": "event"},
    ]
    record = {"facts": facts(**UNPAID, topic=TIDES)}
    off = {"facts": facts(**UNPAID)}
    marks = {"b": {"star": True}, "c": {"star": True}}
    given = WorthInput(RULES, INTERESTS, {"a": record, "b": record, "c": off}, marks, FUNDS)
    annotate(items, given, TODAY)
    worth: list[Any] = [i["worth"] for i in items]
    assert worth[0]["grant"]["row"] == "trip grant" and worth[0]["show"]
    assert (worth[1]["by"], worth[1]["grant"]) == ("started", worth[0]["grant"])
    assert worth[2]["grant"] is None  # yours, but about nothing you named


@pytest.mark.parametrize("status", ["closed", "next_year"])
def test_what_you_sent_keeps_its_grant_when_it_closes(status: str) -> None:
    """Most grants begin with the acceptance: a page that closes after you applied must not take the
    grant's last day away with it."""
    kit = {"slug": "mud", "name": "mud.md", "title": "Mud", "deadline": None}
    over = {**SUMMER, "type": "event", "open_status": status}
    ways: list[tuple[dict[str, Any], dict[str, Any], bool]] = [
        ({}, {"p": {"app": "applied"}}, True),
        ({"former_ids": ["old"]}, {"old": {"app": "waitlisted"}}, True),
        ({"stage": "submitted", "application": True}, {}, True),
        ({"kit": "mud.md"}, {"kit:mud": {"done": True}}, True),
        ({"kit": "mud.md"}, {}, False),  # not sent, and now it is too late
        ({}, {"p": {"star": True}}, False),
        ({}, {"p": {"app": "planning"}}, False),
        # nobody knows when it starts: it may well be the next round's
        ({"starts": None}, {"p": {"app": "applied"}}, False),
    ]
    for changes, marks, kept in ways:
        item: dict[str, Any] = {**over, **changes}
        record = {"facts": facts(**UNPAID, topic=TIDES)}
        given = WorthInput(RULES, INTERESTS, {"p": record}, marks, FUNDS, kits=(kit,))
        annotate([item], given, TODAY)
        assert (item["worth"]["grant"] is not None) is kept, (changes, marks)


# -- a contest whose size nobody gives -------------------------------------------------------------

AWAY = replace(RULES, contest_places=("PE", "Honolulu", "Europe"))
JAM: dict[str, Any] = {
    "form": {"value": "hackathon"},
    "topic": {"words": "mud", "subjects": ["computing"], "interests": []},
    "organizer": {"name": "Mud Club", "standing": "little_known"},
    "size": None,
    "trip": None,
    "pay": None,
}


def jam(rules: Any = AWAY, grants: TripGrants = NO_GRANTS, **changes: Any) -> Verdict:
    record = {k: v for k, v in {**JAM, **changes}.items() if k != "topic"}
    item = {**SUMMER, "title": "Mud Jam"}
    return judge(item, grants, {**JAM, **changes}["topic"], rules, **record)


def test_a_contest_of_unknown_size_is_shown_in_the_places_you_would_travel_to() -> None:
    got = jam()
    assert got.show and got.why == "hackathon in Lima, size not said"
    assert got.note == "no page says who pays the trip" and got.unknown == ("how many attend",)
    assert jam(form={"value": "contest"}).why == "contest in Lima, size not said"
    honolulu = {"city": "Honolulu", "region": "Hawaii", "country": "US"}
    assert jam(place=honolulu).why == "hackathon in Honolulu, size not said"
    assert jam(trip={"travel": "part", "housing": "no"}).note is None
    for city, country in (("Córdoba", "ES"), ("Leeds", "GB"), ("Tirana", "AL")):  # "Europe"
        assert jam(place={"city": city, "country": country}).show


@pytest.mark.parametrize(
    "changes",
    [
        {"place": {"city": "Tulsa", "region": "Oklahoma", "country": "US"}},
        {"place": {"city": "Honolulu Heights", "region": "Hawaii", "country": "US"}},  # a suburb
        {"place": {"city": "Nome", "region": "Alaska", "country": "US"}},  # cool is another list
        {"place": {"city": "Quito", "country": "EC"}},  # abroad alone is not enough
        {"place": {"city": "Dayton", "region": "Ohio", "country": "US"}},  # near
        {"place": {"online": True, "city": None, "region": None, "country": None}},
        {"place": None},
        {"size": {"attending": 40}},  # known, and small
        {"topic": {"words": "law", "subjects": ["law"], "interests": []}, "trip": {"travel": "no"}},
    ],
)
def test_everywhere_else_it_stays_as_it_was(changes: dict[str, Any]) -> None:
    assert jam(**changes) == jam(RULES, **changes)
    assert not jam(**changes).show
    assert jam(RULES).why == "small hackathon, size not known"


def test_elsewhere_abroad_its_page_must_welcome_you_and_pay_something() -> None:
    quito = {"city": "Quito", "country": "EC"}
    anybody = {"levels": ["undergraduate"], "countries": [], "words": "students of any country"}
    bed = {"travel": "not_stated", "housing": "part"}
    assert jam(place=quito, who=anybody, trip=bed).why == "hackathon in Quito, size not said"
    assert jam(place=quito, who=anybody, trip={"travel": "part", "housing": None}).show
    assert not jam(place=quito, who=anybody).show  # nothing is paid
    unsaid = {"levels": ["undergraduate"], "countries": None}
    assert not jam(place=quito, who=unsaid, trip=bed).show  # who may come is not said
    # that anybody may enter has to stand on a page, not only in the text atlr holds
    record = facts(**{**UNPAID, **JAM, "place": quito, "trip": bed, "who": anybody})
    record["who"] = {**record["who"], "source": "record"}
    held = verdict({**SUMMER, "title": "Mud Jam"}, record, AWAY, today=TODAY)
    assert not held.show
    tulsa = {"city": "Tulsa", "region": "Oklahoma", "country": "US"}
    assert not jam(place=tulsa, who=anybody, trip=bed).show


@pytest.mark.parametrize(
    "organizer",
    [
        {"name": "Lima High School", "why": "a school"},
        {"name": "Mud Club", "why": "a high school club"},
    ],
)
def test_a_contest_by_a_high_school_is_hidden(organizer: dict[str, str]) -> None:
    school = {**organizer, "standing": "little_known"}
    unsaid = {"levels": None}
    got = jam(organizer=school, who=unsaid, trip={"travel": "full", "housing": "full"})
    assert (got.show, got.why) == (False, "hackathon by a high school")
    assert got.group == "for another level of study or work"
    # the record says that you may enter, or you are at one yourself
    both = {"levels": ["high_school", "undergraduate"]}
    assert jam(organizer=school, who=both).show
    assert jam(replace(AWAY, level="high_school"), organizer=school, who=unsaid).show
    assert jam(replace(AWAY, level=None), organizer=school, who=unsaid).show


def test_a_contest_focused_on_a_group_is_for_that_group() -> None:
    def said(description: str, **who: Any) -> Verdict:
        record = facts(**{**UNPAID, **JAM, "who": {"levels": ["undergraduate"], **who}})
        item = {**SUMMER, "title": "Mud Jam", "description": description}
        return verdict(item, record, AWAY, today=TODAY, interests=INTERESTS)

    got = said("In person, Lima (women/non-binary focused). Sign up soon.")
    assert (got.show, got.why, got.ask) == (False, "for women", ("women",))
    assert said("In person, Lima (LGBTQ+-focused).").why == "for LGBTQ students"
    nobody_judged = facts(**{**UNPAID, **JAM, "who": None})
    listed = {**SUMMER, "title": "Mud Jam", "description": "(women focused)"}
    asked = verdict(listed, nobody_judged, AWAY, today=TODAY, interests=INTERESTS)
    assert (asked.why, asked.ask) == ("for women", ("women",))
    assert said("Women in tech run it; focused on mud.").show
    assert said("(women focused)", groups=["veteran"]).why == "for veterans"  # the record decides
    course = facts(form={"value": "course"}, who={"levels": ["undergraduate"], "groups": []})
    named = {**SUMMER, "description": "(women focused)"}
    assert "women" not in verdict(named, course, AWAY, today=TODAY).why


def test_a_grant_may_help_with_the_flight_to_it_whatever_it_is_about() -> None:
    got = jam(grants=FUNDS)
    said = "hackathon in Lima, size not said; a grant may pay up to $275 of the trip"
    assert got.why == f"{said} (apply by May 19)"
    assert got.grant is not None and got.note is None
    assert got.grant["rest"] == "no page says who pays the rest of the trip"
    assert jam(RULES, FUNDS).grant is None
    assert jam(grants=FUNDS, trip={"travel": "full", "housing": "full"}).grant is None
    big = jam(grants=FUNDS, size={"attending": 700})  # of any size: the flight costs the same
    assert big.why.startswith("a big one: about 700 people; a grant may pay") and not big.place
    known = jam(grants=FUNDS, organizer={"name": "Kite Guild", "standing": "famous"})
    assert known.why.startswith("well known: Kite Guild; a grant may pay up to $275")
    # one that is shown for its name in a place you would not travel to by itself, too
    quito = {"city": "Quito", "country": "EC"}
    famous = {"name": "Kite Guild", "standing": "famous"}
    assert jam(grants=FUNDS, organizer=famous, place=quito).grant is not None
    # but where you would pay the trip for certain, a grant alone is no reason to go there
    unpaid = {"trip": {"travel": "no", "housing": "no"}, "pay": {"value": "fee", "words": "$20"}}
    got = jam(grants=FUNDS, organizer=famous, place=quito, **unpaid)
    assert (got.show, got.why) == (False, "in Quito, trip not paid")


def soon(starts: str | None, rules: Any = AWAY, **item: Any) -> Verdict:
    record = facts(**{**UNPAID, **JAM})
    program = {**FORUM, "title": "Mud Jam", "starts": starts, **item}
    return verdict(program, record, rules, today=TODAY, interests=INTERESTS, grants=FUNDS)


def test_one_that_starts_or_closes_too_soon_to_get_there_is_hidden() -> None:
    day = {n: (TODAY + timedelta(days=n)).isoformat() for n in (1, 20, 21)}
    got = soon(day[20])
    assert (got.show, got.why) == (False, "hackathon in Lima, too soon to get there")
    assert got.group == "hackathons and contests too soon to travel to" and got.grant is None
    assert soon(day[21]).show
    assert soon(None).show  # nobody knows when: not known never counts as a no
    # a sign-up that closes tomorrow leaves half a year to get there
    assert soon("2032-06-29", deadline=day[1], deadline_kind="real", date_role="closes").show


def test_the_days_it_takes_are_a_setting_and_only_for_these() -> None:
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    assert soon(tomorrow, replace(AWAY, days_to_get_there=0)).show
    famous = {"name": "Kite Guild", "standing": "famous"}
    record = facts(**{**UNPAID, **JAM, "organizer": famous})
    program = {**FORUM, "title": "Mud Jam", "starts": tomorrow}
    assert verdict(program, record, AWAY, today=TODAY, interests=INTERESTS).show  # by its name


def test_one_only_for_students_of_that_country_or_college_is_hidden() -> None:
    only = {"levels": ["undergraduate"], "countries": ["PE"], "words": "students in Peru"}
    assert jam(grants=FUNDS, who=only).why == "only for students in Peru"
    college = {"levels": ["undergraduate"], "schools": ["Lima College"]}
    assert jam(grants=FUNDS, who=college).why == "only for Lima College"


def test_the_place_is_named_where_it_is_the_reason() -> None:
    assert jam().place == "Lima"
    famous = {"name": "Kite Guild", "standing": "famous"}
    assert jam(organizer=famous).place is None


def test_one_that_pays_nothing_for_sure_needs_a_grant() -> None:
    unpaid = {"trip": {"travel": "no", "housing": "no"}, "pay": {"value": "fee", "words": "$20"}}
    assert jam(**unpaid).why == "in Lima, trip not paid"
    got = jam(grants=FUNDS, **unpaid)
    assert got.show and got.grant is not None
    assert got.grant["rest"] == "you pay the rest of the trip"


# -- from the file to the page --------------------------------------------------------------------

TOML = """
[me]
aid = "unknown"
[[grant]]
id = "kite-fund"
name = "Kite Fund"
url = "https://kites.example.edu/fund"
pays = ["conference"]
conditions = "The guild decides."
"""


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    found = setup_root(tmp_path / "root")
    found.fit.write_text(
        '[fit.interests]\n"Kites" = ["kite flying"]\n[worth]\non = true\n'
        '[worth.places]\nhome = ["US"]\n'
    )
    run_full(found, make_env(no_ai=True))
    return found


def far_from_home(paths: Paths) -> str:
    """Judge one program as a conference abroad about kites whose trip is not paid."""
    item = next(
        i for i in site_data(paths)["items"] if i["type"] != "lab" and i["status"] == "active"
    )
    topic = {"subjects": ["physics"], "interests": [{"name": "Kites", "how": "main"}]}
    record = facts(**UNPAID, topic={**topic, "words": "kites"})
    entry = make_entry(record, key="k", interests="i", on=date(2026, 12, 1), by="pages")
    paths.me.mkdir(parents=True, exist_ok=True)
    ratings = {"version": 1, "ratings": {}, "facts": {item["id"]: entry}}
    (paths.me / "ratings.json").write_text(json.dumps(ratings))
    return str(item["id"])


def shown(paths: Paths, item_id: str) -> dict[str, Any]:
    found = next(i for i in site_data(paths)["items"] if i["id"] == item_id)
    worth: dict[str, Any] = found["worth"]
    return worth


def test_a_refresh_reads_your_grants(paths: Paths) -> None:
    item_id = far_from_home(paths)
    run_light(paths, make_env(no_ai=True))
    assert not shown(paths, item_id)["show"]
    paths.grants.write_text(TOML)
    run_light(paths, make_env(no_ai=True))
    got = shown(paths, item_id)
    assert got["show"] and got["grant"]["name"] == "Kite Fund"
    assert got["why"] == "about Kites; a grant may pay a part of the trip"


@pytest.mark.parametrize("light", [True, False])
def test_a_wrong_grant_is_loud_and_said_once(paths: Paths, light: bool) -> None:
    item_id = far_from_home(paths)
    paths.grants.write_text(TOML + TOML.split("\n", 3)[3].replace("kite-fund", "bad fund"))
    for _ in range(2):
        env = make_env(no_ai=True)
        (run_light if light else run_full)(paths, env)
        said = "grants.toml, grant 2: id must be lower-case words with hyphens"
        assert [p.line() for p in env.problems] == [said]
        assert [w for w in site_data(paths)["warnings"] if "grants" in w] == [
            f"Your grants: {said}"
        ]
        assert shown(paths, item_id)["show"]  # the other one is used
    paths.grants.write_text(TOML)
    env = make_env(no_ai=True)
    run_light(paths, env)
    assert env.problems == []
    assert not [w for w in site_data(paths)["warnings"] if "grants" in w]


def test_the_default_is_no_grant() -> None:
    assert WorthInput(RULES).grants == TripGrants() and Me().aid == "unknown"
