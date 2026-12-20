"""Campus and student-club events (``collectors.campus_events``).

Fixtures in ``fixtures/campus_events/``, all invented data in the shape of each feed:

* ``uchicago_calendar.json``: 14 records in the events.uchicago.edu JSON shape (with event types
  and audience; descriptions cut to 300 characters);
* ``engage_events.rss``: five items in the Campus Labs Engage RSS shape (example hosts and
  record ids);
* ``luma_club.ics`` and ``luma_club_two.ics``: two calendars in the Luma iCal shape, with
  invented clubs and events.
"""

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from atelier.collectors import talks
from atelier.collectors.campus_events import (
    BLUEPRINT_RSS,
    BLUEPRINT_SOURCE,
    CALENDAR_SOURCE,
    CATEGORY,
    CLUB_PREFIX,
    Calendar,
    EventRules,
    Listing,
    Tally,
    TypeRule,
    collect_events,
    event_items,
    from_calendar,
    interest_terms,
    is_campus_event,
    judge,
    load_rules,
    merge_events,
    parse_engage_rss,
    parse_ical,
    prune_events,
    rules_file,
)
from atelier.models import DeadlineKind, OppType, SourceFailure, Status
from atelier.models import make_opportunity as mk

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "campus_events"
TODAY = date(2026, 12, 20)
EXAMPLE = load_rules(ROOT / "events.example.toml")
TERMS = interest_terms(["machine learning", "ai", "neuroscience", "mathematics", "data science"])
CLUB = Calendar(
    "Example Robotics Club",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-EXAMPLE0000001",
    "https://luma.com/example-robotics-club",
    keep_all=True,
)


def calendar_events() -> list[talks.Event]:
    return talks.parse_page((FIX / "uchicago_calendar.json").read_text(encoding="utf-8"))[0]


def listing(title: str, **kw: object) -> Listing:
    args: dict[str, object] = {
        "key": title,
        "source": "test",
        "title": title,
        "url": "https://example.org/e/" + title.replace(" ", "-"),
        "day": date(2027, 1, 7),
        "when": "4:00pm",
    }
    args.update(kw)
    return Listing(**args)  # type: ignore[arg-type]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "events.toml"
    path.write_text(text, encoding="utf-8")
    return path


# ---- configuration ---------------------------------------------------------------------------


def test_the_shipped_example_loads() -> None:
    assert EXAMPLE.window_days == 60 and EXAMPLE.body_min_hits == 2 and EXAMPLE.blueprint
    assert EXAMPLE.interests == ()  # personal interests come from fit.toml and profile.toml
    assert "exhibitions" in EXAMPLE.drop_types and "court theatre" in EXAMPLE.drop_groups
    assert ("lectures-seminars", "seminar") in EXAMPLE.type_labels
    assert {t.slug for t in EXAMPLE.types if t.always} >= {"hackathon", "fellowship"}
    assert next(c.name for c in EXAMPLE.calendars) == CLUB.name
    assert EXAMPLE.calendars[0].keep_all and EXAMPLE.calendars[0].source.startswith(CLUB_PREFIX)


def test_an_empty_file_gives_the_defaults(tmp_path: Path) -> None:
    assert load_rules(write(tmp_path, "")) == EventRules()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[campus_events", "events.toml"),
        ("campus_events = 1", "campus_events must be a table"),
        ("[campus_events]\nwindow_days = 0", "window_days"),
        ("[campus_events]\nwindow_days = true", "window_days"),
        ("[campus_events]\nwindow_days = 121", "window_days"),
        ("[campus_events]\nbody_min_hits = 0", "body_min_hits"),
        ("[campus_events]\nbody_min_hits = false", "body_min_hits"),
        ("[campus_events]\ninterests = 'ai'", "interests must be a list"),
        ("[campus_events]\ninterests = [1]", "interests must be a list"),
        ("[campus_events]\ndrop_types = [1]", "drop_types"),
        ("[campus_events]\ntypes = 1", "types must be an array"),
        ("[campus_events]\ntypes = [1]", "types #1 must be a table"),
        ("[[campus_events.types]]\nslug = 'x'", "keywords are required"),
        ("[[campus_events.types]]\nslug = 'Bad Slug'\nkeywords = ['a']", "slug"),
        ("[[campus_events.types]]\nslug = 'x'\nkeywords = ['a']\nalways = 1", "always"),
        ("[campus_events]\ntype_labels = 1", "type_labels must be a table"),
        ("[campus_events.type_labels]\nArts = 'Not a slug'", "type_labels"),
        ("blueprint = 1", "blueprint must be a table"),
        ("[blueprint]\nenabled = 'yes'", "enabled"),
        ("calendar = 1", "calendar must be an array"),
        ("calendar = [1]", "calendar #1 must be a table"),
        ("[[calendar]]\nurl = 'https://a.example/x.ics'", "name is required"),
        ("[[calendar]]\nname = 'A'\nurl = 'http://a.example/x.ics'", "url must be an https"),
        ("[[calendar]]\nname = 'A'\nurl = 'https:///x.ics'", "url must be an https"),
        ("[[calendar]]\nname = 'A'\nurl = 5", "url must be an https"),
        (
            "[[calendar]]\nname = 'A'\nurl = 'https://a.example/x.ics'\npage = 'ftp://a'",
            "page must be an https",
        ),
        (
            (
                "[[calendar]]\nname = 'A'\nurl = 'https://a.example/1.ics'\n"
                "[[calendar]]\nname = 'A'\nurl = 'https://a.example/2.ics'"
            ),
            "share a name",
        ),
    ],
)
def test_a_bad_config_is_refused(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_rules(write(tmp_path, text))


def test_too_many_interests_or_calendars_are_refused(tmp_path: Path) -> None:
    many = ", ".join(f"'t{n}'" for n in range(401))
    with pytest.raises(ValueError, match="at most 400"):
        load_rules(write(tmp_path, f"[campus_events]\ninterests = [{many}]"))
    cals = "".join(
        f"[[calendar]]\nname = 'c{n}'\nurl = 'https://a.example/{n}.ics'\n" for n in range(31)
    )
    with pytest.raises(ValueError, match="at most 30"):
        load_rules(write(tmp_path, cals))


def test_your_copy_wins_over_the_example(tmp_path: Path) -> None:
    local, example = tmp_path / "local.toml", tmp_path / "example.toml"
    assert rules_file(local, example) is None
    example.write_text("", encoding="utf-8")
    assert rules_file(local, example) == example
    local.write_text("", encoding="utf-8")
    assert rules_file(local, example) == local


def test_interest_terms_are_normalised_unique_and_capped() -> None:
    assert interest_terms(["Machine-Learning", ""], ["machine learning", "AI"]) == (
        "machine learning",
        "ai",
    )
    assert len(interest_terms([f"t{n}" for n in range(500)])) == 400


# ---- the events calendar ---------------------------------------------------------------------


def test_the_calendar_feed_brings_event_types_and_audience() -> None:
    fair = next(e for e in calendar_events() if e.title == "Research Abroad Planning Night")
    assert fair.types == ("International", "Open Houses")
    assert fair.audience == ("Undergraduate Student",)
    assert "event_types" in talks.FIELDS


def test_calendar_events_are_filtered_labelled_and_folded() -> None:
    rules = replace(EXAMPLE, window_days=120)
    tally = Tally()
    items = event_items(from_calendar(calendar_events()), rules, TERMS, TODAY, tally=tally)
    got = {i.title: i for i in items}
    assert set(got) == {
        "Research Abroad Planning Night",
        "Scholarship Question Hour",
        "Neuroscience Lunch Talk: Oriel Pashko, PhD",
        "Lattice Puzzles seminar: Tamsin Orlo",
        "Data Science Lunch Talks: Wren Albescu (UChicago)",
        "Postgraduate Award Information Session – February 18, 2027",
    }
    # dropped: the thesis defense (title word), stretch break (Student Wellness), the
    # installation (every category dropped), Court Theatre (host), a lecture naming
    # "fellowship" only in its description, a behavior talk with no interest
    assert tally.read == {CALENDAR_SOURCE: 14} and tally.kept == {CALENDAR_SOURCE: 6}
    fair = got["Research Abroad Planning Night"]
    assert fair.type is OppType.EVENT and fair.category == CATEGORY
    assert fair.opp_type == "study_abroad" and fair.deadline == date(2027, 1, 21)
    assert fair.deadline_kind is DeadlineKind.REAL and fair.sources == (CALENDAR_SOURCE,)
    assert fair.organisation == "Example Office of Away Programs"
    assert fair.verified == TODAY.isoformat()
    assert fair.description is not None
    assert fair.description.startswith("6:00pm - 7:30pm · ")
    assert "always listed: study abroad" in fair.description
    advising = got["Scholarship Question Hour"]
    assert advising.deadline == date(2027, 1, 14) and advising.opp_type == "fellowship"
    assert advising.description is not None and "also on 1 later date" in advising.description
    neuro = got["Neuroscience Lunch Talk: Oriel Pashko, PhD"]
    assert neuro.opp_type == "seminar"
    assert neuro.description is not None and "interests: neuroscience" in neuro.description
    assert got["Lattice Puzzles seminar: Tamsin Orlo"].opp_type == "seminar"  # by its title
    # listed by two groups: one item
    assert sum("Albescu" in t for t in got) == 1
    assert [i.deadline for i in items] == sorted(i.deadline for i in items)  # type: ignore[type-var]


def test_the_window_and_the_past_bound_what_is_listed() -> None:
    items = event_items(from_calendar(calendar_events()), EXAMPLE, TERMS, date(2027, 1, 20))
    days = [i.deadline for i in items]
    assert all(d is not None and date(2027, 1, 20) <= d for d in days)
    later = event_items(from_calendar(calendar_events()), EXAMPLE, TERMS, date(2027, 1, 20))
    advising = next(i for i in later if i.title == "Scholarship Question Hour")
    assert advising.deadline == date(2027, 1, 28)  # the next one once the first is past
    short = event_items(
        from_calendar(calendar_events()), replace(EXAMPLE, window_days=1), TERMS, TODAY
    )
    assert short == []


def test_known_events_are_not_listed_again() -> None:
    fair_url = next(e.url for e in calendar_events() if e.title == "Research Abroad Planning Night")
    talk = mk(
        type=OppType.EVENT,
        title="Neuroscience Lunch Talk: Oriel Pashko, PhD",
        today=TODAY,
        source_urls=("https://events.uchicago.edu/event/other",),
        deadline=date(2027, 2, 9),
    )
    by_url = mk(type=OppType.EVENT, title="x", today=TODAY, source_urls=(fair_url + "/",))
    undated = mk(type=OppType.EVENT, title="Lattice Puzzles seminar: Tamsin Orlo", today=TODAY)
    person = mk(type=OppType.LAB, title="Ada", today=TODAY, source_urls=(fair_url,))
    tally = Tally()
    items = event_items(
        from_calendar(calendar_events()),
        replace(EXAMPLE, window_days=120),
        TERMS,
        TODAY,
        known=[talk, by_url, undated, person],
        tally=tally,
    )
    titles = {i.title for i in items}
    assert "Neuroscience Lunch Talk: Oriel Pashko, PhD" not in titles
    assert "Research Abroad Planning Night" not in titles
    assert "Lattice Puzzles seminar: Tamsin Orlo" in titles  # undated: no day to compare
    assert tally.known == {CALENDAR_SOURCE: 2}


def test_a_catalogue_title_inside_the_listing_title_is_the_same_event() -> None:
    known = mk(
        type=OppType.EVENT,
        title="Unusual Hacks",
        today=TODAY,
        deadline=date(2027, 1, 7),
        source_urls=("https://unusualhacks.example.org/",),
    )
    found = [
        listing("Unusual Hacks 2027 opening ceremony", keep_all=True),
        listing("Hacks", keep_all=True),  # too short to count as the same
        listing("Hackathon night", day=date(2027, 1, 8)),
    ]
    items = event_items(found, EXAMPLE, (), TODAY, known=[known])
    assert [i.title for i in items] == ["Hacks", "Hackathon night"]


# ---- relevance --------------------------------------------------------------------------------


def test_judge_drops_before_anything_else() -> None:
    assert judge(listing("AI hackathon", categories=("Arts",)), EXAMPLE, TERMS).why == (
        "dropped: arts"
    )
    mixed = judge(listing("AI talk", categories=("Arts", "Research")), EXAMPLE, TERMS)
    assert mixed.keep and mixed.slug == "seminar"
    host = judge(listing("AI talk", host="Court Theatre"), EXAMPLE, TERMS)
    assert host.why == "dropped: court theatre"
    word = judge(listing("PhD Thesis Defense: machine learning", keep_all=True), EXAMPLE, TERMS)
    assert not word.keep and word.why == "dropped: thesis defense"


def test_judge_labels_by_title_then_category_then_host_then_description() -> None:
    assert judge(listing("Robotics workshop"), EXAMPLE, TERMS).slug == "workshop"
    assert judge(listing("X", categories=("Career Development",)), EXAMPLE, TERMS).slug == (
        "career"
    )
    assert judge(listing("X", host="Fellowships office"), EXAMPLE, TERMS).slug == "fellowship"
    assert judge(listing("X", text="a short tutorial"), EXAMPLE, TERMS).slug == "workshop"
    assert judge(listing("X"), EXAMPLE, TERMS).slug == "event"


def test_judge_keeps_interests_always_types_and_followed_calendars() -> None:
    title = judge(listing("Machine learning for physics"), EXAMPLE, TERMS)
    assert title.keep and title.why == "interests: machine learning"
    host = judge(listing("Weekly meeting", host="Data Science Club"), EXAMPLE, TERMS)
    assert host.keep and host.why == "interests: data science"
    one = judge(listing("Lunch talk", text="some neuroscience"), EXAMPLE, TERMS)
    assert not one.keep and one.why == "no interest matched"
    two = judge(listing("Lunch talk", text="neuroscience and machine learning"), EXAMPLE, TERMS)
    assert two.keep and two.why == "interests: machine learning, neuroscience"
    always = judge(listing("Spring hackathon"), EXAMPLE, ())
    assert always.keep and always.why == "always listed: hackathon"
    body_only = judge(listing("Lunch", text="a fellowship mention"), EXAMPLE, ())
    assert not body_only.keep  # an always type counts in the title or host only
    club = judge(listing("Social", keep_all=True), EXAMPLE, ())
    assert club.keep and club.why == "a calendar you follow" and club.slug == "social"


def test_a_type_without_always_is_not_kept_on_its_own() -> None:
    rules = EventRules(types=(TypeRule("career", ("career",)),))
    assert not judge(listing("Career night"), rules, ()).keep


# ---- Blueprint (Campus Labs Engage RSS) -------------------------------------------------------


def test_the_engage_feed_parses() -> None:
    got = parse_engage_rss((FIX / "engage_events.rss").read_text(encoding="utf-8"))
    assert len(got) == 5
    first = got[0]
    assert first.title == "Quiet Saturday Gathering"
    assert first.day == date(2026, 12, 26) and first.when == "10:30am"  # 16:30 GMT, Chicago
    assert first.venue == "Example Chapel Annex 12" and first.host is None
    assert first.categories == ("Spirituality",) and first.source == BLUEPRINT_SOURCE
    assert first.text.startswith("Quiet Saturday Gathering is an invented weekly meeting")
    assert got[1].host is not None and got[1].categories == ("Arts",)
    items = event_items(got, EXAMPLE, TERMS, TODAY)
    titles = {i.title for i in items}
    assert "Meet AI Startups Hiring Students" in titles
    assert "From Classroom to Career: Actuarial Info Session with Example Mutual Co." in titles
    assert not titles & {"Quiet Saturday Gathering", "Example Student Choir Rehearsal"}


RSS = '<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>'


def item(
    title: str = "Hack night",
    link: str = "https://blueprint.uchicago.edu/event/1",
    start: str = "Thu, 07 Jan 2027 23:00:00 GMT",
    extra: str = "",
) -> str:
    return (
        f"<item><title>{title}</title><link>{link}</link>"
        f'<start xmlns="events">{start}</start>{extra}</item>'
    )


def test_engage_items_without_what_we_need_are_skipped() -> None:
    items = "".join(
        [
            item(),
            item(title=""),
            item(link="javascript:alert(1)"),
            item(start=""),
            item(start="not a date"),
            item(extra='<status xmlns="events">cancelled</status>'),
            item(title="Naive", start="Thu, 07 Jan 2027 23:00:00 -0000"),
        ]
    )
    got = parse_engage_rss(RSS.format(items=items))
    assert [g.title for g in got] == ["Hack night", "Naive"]
    assert got[0].when == "5:00pm" and got[1].day == date(2027, 1, 7)


@pytest.mark.parametrize(
    "text",
    [
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>',
        "<rss><channel>",
        "<feed/>",
        '<rss version="2.0"/>',
    ],
)
def test_a_feed_that_is_not_safe_rss_is_refused(text: str) -> None:
    with pytest.raises(SourceFailure):
        parse_engage_rss(text)


# ---- iCal ------------------------------------------------------------------------------------


def test_a_luma_calendar_parses() -> None:
    got = parse_ical((FIX / "luma_club.ics").read_text(encoding="utf-8"), CLUB)
    assert [g.title for g in got] == [
        "Soldering Basics Night",
        "Autumn Build Showcase (Fall 26)",
        "Sensors 101: Reading the World",
    ]
    first = got[0]
    assert first.day == date(2026, 11, 10) and first.when == "4:30pm"
    assert first.url == "https://luma.com/exmpl011"  # the link in the description
    assert first.host == CLUB.name and first.keep_all
    assert first.source == CLUB_PREFIX + CLUB.name
    assert first.key == "evt-EXAMPLE0000011@events.lu.ma"
    assert first.venue is not None and first.venue.startswith("Example Engineering Hall")
    assert "Get up-to-date" not in first.text and "https" not in first.text
    assert got[2].day == date(2026, 12, 2)  # midnight GMT is the evening before in Chicago
    club = Calendar("Example Math Circle", "https://api.lu.ma/x")
    two = parse_ical((FIX / "luma_club_two.ics").read_text(encoding="utf-8"), club)
    assert len(two) == 2 and not two[0].keep_all


ICS = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{body}END:VCALENDAR\r\n"


def vevent(*lines: str) -> str:
    return "BEGIN:VEVENT\r\n" + "".join(f"{x}\r\n" for x in lines) + "END:VEVENT\r\n"


def test_ical_details() -> None:
    body = "".join(
        [
            vevent(
                "DTSTART;TZID=America/New_York:20270107T190000",
                "SUMMARY:Reading group\\, week 1",
                " continued",
                "URL:https://club.example.org/e/1",
                "DESCRIPTION:line one\\nline two",
                "LOCATION:Room\\; 2",
            ),
            vevent("DTSTART;VALUE=DATE:20270108", "SUMMARY:All day", "UID:u2"),
            vevent("DTSTART;TZID=Bad/Zone:20270109T100000", "SUMMARY:Bad zone"),
            vevent("DTSTART;TZID=../x:20270109T110000", "SUMMARY:Odd zone"),
            vevent("DTSTART:20270110T100000", "SUMMARY:Floating"),
            vevent("DTSTART:2027-01-10", "SUMMARY:Unreadable date"),
            vevent("SUMMARY:No start"),
            vevent("DTSTART:20270111T100000Z"),
            vevent("DTSTART:20270111T100000Z", "SUMMARY:Gone", "STATUS:CANCELLED"),
            "DTSTART:20270112T100000Z\r\n",  # outside any event
        ]
    )
    cal = Calendar("Club", "https://club.example.org/feed.ics", "https://club.example.org/")
    got = parse_ical(ICS.format(body=body), cal)
    by = {g.title: g for g in got}
    assert list(by) == [
        "Reading group, week 1continued",
        "All day",
        "Bad zone",
        "Odd zone",
        "Floating",
    ]
    first = by["Reading group, week 1continued"]
    assert first.when == "6:00pm" and first.url == "https://club.example.org/e/1"
    assert first.text == "line one line two" and first.venue == "Room; 2"
    assert first.key == "Reading group, week 1continued 2027-01-07"
    assert by["All day"].when == "all day" and by["All day"].key == "u2"
    assert by["All day"].url == "https://club.example.org/"  # the calendar's page
    assert by["Bad zone"].when == "10:00am" and by["Floating"].when == "10:00am"
    bare = Calendar("Bare", "https://club.example.org/feed.ics")
    assert (
        parse_ical(ICS.format(body=vevent("DTSTART:20270110T100000", "SUMMARY:x")), bare)[0].url
        == bare.url
    )


def test_something_that_is_not_a_calendar_is_refused() -> None:
    with pytest.raises(SourceFailure, match="not an iCal"):
        parse_ical("<html></html>", CLUB)
    with pytest.raises(SourceFailure, match="not an iCal"):
        parse_ical("", CLUB)


# ---- one read ---------------------------------------------------------------------------------


def test_collect_events_reads_every_source_and_reports_each() -> None:
    cal_ok = Calendar("Club", "https://club.example.org/ok.ics", keep_all=True)
    cal_bad = Calendar("Broken", "https://club.example.org/bad.ics")
    rules = replace(EXAMPLE, window_days=120, calendars=(cal_ok, cal_bad))
    ics = ICS.format(body=vevent("DTSTART:20270115T230000Z", "SUMMARY:Club social", "UID:s1"))
    rss = RSS.format(items=item(title="AI reading group"))
    asked: list[tuple[str, str]] = []

    def fetch(name: str, url: str) -> str:
        asked.append((name, url))
        if url == cal_bad.url:
            raise SourceFailure("HTTP 500")
        return rss if url == BLUEPRINT_RSS else ics

    read = collect_events(fetch, calendar_events(), rules, TERMS, TODAY)
    assert [u for _, u in asked] == [BLUEPRINT_RSS, cal_ok.url, cal_bad.url]
    assert read.failed == [cal_bad.source]
    assert read.read == frozenset({CALENDAR_SOURCE, BLUEPRINT_SOURCE, cal_ok.source})
    titles = {i.title for i in read.items}
    assert {"AI reading group", "Club social", "Research Abroad Planning Night"} <= titles
    rows = {c.unit: c for c in read.coverage}
    assert rows[CALENDAR_SOURCE].status == "ok"
    assert rows[CALENDAR_SOURCE].note == "6 of 14 events kept (next 120 days)"
    assert rows[BLUEPRINT_SOURCE].note == "1 of 1 events kept (public feed, no sign-in)"
    assert rows[cal_ok.source].url == cal_ok.url


def test_collect_events_without_the_calendar_and_with_known_events() -> None:
    rules = EventRules(blueprint=True)
    rss = RSS.format(items=item(title="AI reading group"))
    known = mk(
        type=OppType.EVENT,
        title="AI reading group",
        today=TODAY,
        source_urls=("https://blueprint.uchicago.edu/event/1",),
    )
    read = collect_events(lambda _n, _u: rss, None, rules, TERMS, TODAY, known=[known])
    assert read.failed == [CALENDAR_SOURCE] and read.items == []
    row = read.coverage[0]
    assert (
        row.status == "empty"
        and row.note == "0 of 1 events kept; 1 already listed (public feed, no sign-in)"
    )


# ---- state ------------------------------------------------------------------------------------


def event(title: str, source: str, day: date, **kw: object) -> object:
    found = event_items([listing(title, source=source, day=day, keep_all=True)], EXAMPLE, (), TODAY)
    return replace(found[0], **kw)


def test_prune_and_merge() -> None:
    a = event("A", "S1", date(2027, 1, 5))
    b = event("B", "S2", date(2027, 1, 6))
    past = event("Past", "S1", date(2027, 1, 5), deadline=date(2026, 12, 1))
    stale = event("Stale", "S1", date(2027, 1, 7), stale=True)
    other = mk(type=OppType.EVENT, title="Talk", today=TODAY, deadline=date(2026, 12, 1))
    assert all(is_campus_event(x) for x in (a, b)) and not is_campus_event(other)  # type: ignore[arg-type]
    kept = prune_events([a, b, past, stale, other], TODAY)  # type: ignore[list-item]
    assert kept == [a, b, other]
    older = replace(a, first_seen=date(2026, 12, 1))  # type: ignore[type-var]
    a2 = event("A", "S1", date(2027, 1, 5))
    c = event("C", "S1", date(2027, 1, 8))
    merged = merge_events(
        [older, b, other],  # type: ignore[list-item]
        [a2, c, b],  # type: ignore[list-item]
        read=frozenset({"S1"}),
        dismissed={c.id},  # type: ignore[attr-defined]
    )
    by = {m.title: m for m in merged}
    assert set(by) == {"A", "B", "C", "Talk"}
    assert by["A"].first_seen == date(2026, 12, 1) and not by["A"].new
    assert by["C"].new and by["C"].status is Status.DISMISSED
    assert by["B"] is b  # S2 was not read: kept as it was, not added twice


def test_the_example_type_list_reads_well_on_the_page() -> None:
    assert all(len(t.slug.replace("_", " ")) <= 13 for t in EXAMPLE.types)
    assert TODAY + timedelta(days=EXAMPLE.window_days) <= TODAY + timedelta(days=talks.WINDOW_DAYS)


# ---- hardening --------------------------------------------------------------------------------


def test_out_of_range_dates_skip_the_event_not_the_feed() -> None:
    items = item() + item(title="Far", start="Fri, 31 Dec 9999 23:00:00 -1200")
    assert [g.title for g in parse_engage_rss(RSS.format(items=items))] == ["Hack night"]
    body = vevent("DTSTART:00010101T000000Z", "SUMMARY:Ancient") + vevent(
        "DTSTART:20270110T100000Z", "SUMMARY:Fine"
    )
    cal = Calendar("Club", "https://club.example.org/feed.ics")
    assert [g.title for g in parse_ical(ICS.format(body=body), cal)] == ["Fine"]


def test_a_calendar_that_raises_unexpectedly_does_not_fail_the_others() -> None:
    cal_ok = Calendar("Club", "https://club.example.org/ok.ics", keep_all=True)
    cal_odd = Calendar("Odd", "https://club.example.org/odd.ics")
    rules = replace(EXAMPLE, window_days=120, calendars=(cal_odd, cal_ok), blueprint=False)
    ics = ICS.format(body=vevent("DTSTART:20270115T230000Z", "SUMMARY:Club social", "UID:s1"))

    def fetch(_name: str, url: str) -> str:
        if url == cal_odd.url:
            raise OverflowError("boom")
        return ics

    read = collect_events(fetch, None, rules, TERMS, TODAY)
    assert read.failed == [CALENDAR_SOURCE, cal_odd.source]
    assert [i.title for i in read.items] == ["Club social"]


def test_ical_unfolding_is_linear_and_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    from atelier.collectors import campus_events as ce

    cal = Calendar("Club", "https://club.example.org/feed.ics")
    folded = "SUMMARY:a\r\n" + " b\r\n" * 150_000
    got = parse_ical(ICS.format(body=vevent("DTSTART:20270110T100000Z", folded.rstrip())), cal)
    assert len(got) == 1 and len(got[0].title) == 1 + 150_000
    monkeypatch.setattr(ce, "MAX_ICAL_EVENTS", 2)
    many = "".join(vevent("DTSTART:20270110T100000Z", f"SUMMARY:e{n}") for n in range(5))
    assert [g.title for g in parse_ical(ICS.format(body=many), cal)] == ["e0", "e1"]
    monkeypatch.setattr(ce, "MAX_ICAL_LINES", 8)
    assert len(parse_ical(ICS.format(body=many), cal)) == 1  # lines past the cap are ignored


def test_event_links_must_be_public_web_pages() -> None:
    cal = Calendar("Club", "https://club.example.org/feed.ics", "https://club.example.org/")
    body = vevent(
        "DTSTART:20270110T100000Z", "SUMMARY:Lan", "URL:http://192.168.1.1/admin"
    ) + vevent(
        "DTSTART:20270110T100000Z",
        "SUMMARY:Desc",
        "DESCRIPTION:see http://127.0.0.1:8080/x",
    )
    got = parse_ical(ICS.format(body=body), cal)
    assert [g.url for g in got] == ["https://club.example.org/"] * 2
    rss = RSS.format(items=item(title="Lan", link="http://192.168.1.1/e") + item())
    assert [g.title for g in parse_engage_rss(rss)] == ["Hack night"]
