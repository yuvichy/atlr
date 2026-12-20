"""The UChicago events-calendar talks collector (LiveWhale JSON at events.uchicago.edu).
``uchicago_events.json`` is invented data in the feed's JSON shape (nine records; invented
series, people, rooms and dates) that exercises the speaker rules."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.collectors.talks import (
    API,
    MAX_PAGES,
    SOURCE,
    WINDOW_DAYS,
    Event,
    collect_talks,
    is_talk,
    merge_talks,
    page_url,
    parse_page,
    people_names,
    prune_talks,
    speakers_of,
    talk_items,
)
from atelier.models import DeadlineKind, Opportunity, OppType, SourceFailure, Status, make_id
from atelier.models import make_opportunity as mk

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "uchicago_events.json"
TODAY = date(2026, 12, 20)


def fixture() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def person(name: str, *, title: str | None = None) -> Opportunity:
    slug = name.lower().replace(" ", "-")
    return mk(
        type=OppType.LAB,
        title=title or name,
        today=TODAY,
        contact_name=name if title is None else None,
        contact_url=f"https://people.example.edu/{slug}",
    )


PEOPLE = [
    person("Senna Halvorick"),
    person("Thessaly Tolland Kemperly"),
    person("Idris Marrowfeld"),
    person("Corwen Lastovic"),
    person("Pell Quorran"),  # hosts the sample sensing colloquium: not a speaker
    person("Anouk Tessaline"),  # hosts the sample ocean seminar
    person("Rafe Okonmere"),  # a same-named visitor "(Example)": not this person
    person("Hollis Brandquist"),  # a same-named visitor ", Example University"
    person("Mirela Duskwater"),  # a visitor from elsewhere (named in the description)
]


def names(people: list[Opportunity] = PEOPLE) -> dict[str, str]:
    return people_names(people)


def ev(title: str, text: str = "", **kw: object) -> Event:
    args: dict[str, object] = {
        "record_id": 1,
        "title": title,
        "url": "https://events.uchicago.edu/event/1",
        "day": date(2027, 1, 7),
        "when": "11:00am",
        "venue": None,
        "group": None,
        "text": text,
    }
    args.update(kw)
    return Event(**args)  # type: ignore[arg-type]


# ---- the feed -------------------------------------------------------------------------------


def test_page_url_asks_for_the_window_and_fields() -> None:
    url = page_url(TODAY, 3)
    assert url.startswith(f"{API}/start_date/2026-12-20/end_date/2027-04-19/")
    assert WINDOW_DAYS == 120
    assert "response_fields/location,summary,description,group_title" in url
    assert url.endswith("?page=3")


def test_parse_page_reads_events_and_page_count() -> None:
    events, pages = parse_page(fixture())
    assert pages == 1 and len(events) == 9
    talk = next(e for e in events if e.record_id == 970509)
    assert talk.title == "Sample Methods Tea: Senna Halvorick (UChicago)"
    assert talk.day == date(2027, 1, 28) and talk.when == "3:30pm - 4:30pm"
    assert talk.venue == "Sample Hall, Room 205"
    assert talk.group == "Example Center for Sample Methods"
    assert talk.url.startswith("https://events.uchicago.edu/event/970509")
    assert "talk series on sample methods" in talk.text
    wip = next(e for e in events if e.record_id == 970517)
    assert "&amp;" not in wip.title and " & " in wip.title  # entities decoded


def test_parse_page_skips_unusable_records() -> None:
    good = {"id": 1, "title": "T", "url": "https://e.example/1", "date_iso": "2027-01-02T10:00"}
    records = [
        good,
        {**good, "id": 2, "is_canceled": 1},
        {**good, "id": 3, "url": "javascript:alert(1)"},
        {**good, "id": 4, "title": "  "},
        {**good, "id": 5, "date_iso": None},
        {**good, "id": 6, "is_all_day": 1, "location": 7, "summary": ["x"]},
        "not a record",
    ]
    events, pages = parse_page(json.dumps({"meta": {"total_pages": 2}, "data": records}))
    assert [e.record_id for e in events] == [1, 6] and pages == 2
    assert events[1].when == "all day" and events[1].venue is None and events[1].text == ""


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"data": {}}',
        '{"meta": {}, "data": []}',
        '{"meta": [], "data": []}',
        '{"meta": {"total_pages": "2"}, "data": []}',
        '{"meta": {"total_pages": 1}, "data": {}}',
    ],
)
def test_parse_page_rejects_unexpected_shapes(text: str) -> None:
    with pytest.raises(SourceFailure, match=SOURCE):
        parse_page(text)


# ---- speakers -------------------------------------------------------------------------------


def test_people_names_skip_one_word_shared_and_lab_names() -> None:
    people = [
        person("Azra Example"),
        person("Cher"),
        person("Bo Twin"),
        replace(person("Bo Twin"), id="twin2"),
        person("", title="Wenxi Lab"),
        person("Prof. Dee Titled, PhD"),
    ]
    assert people_names(people) == {
        "azra example": "Azra Example",
        "dee titled": "Prof. Dee Titled, PhD",
    }


def test_title_speakers_from_the_live_feed() -> None:
    events, _ = parse_page(fixture())
    found = {e.record_id: speakers_of(e, names()) for e in events}
    assert found[970509] == ("Senna Halvorick",)
    assert found[970540] == found[970541] == ("Thessaly Tolland Kemperly",)
    assert found[970522] == ("Idris Marrowfeld",)  # research hour: name, PhD, professor
    assert found[970531] == ("Corwen Lastovic",)  # "Professor Corwen Lastovic will be"
    assert found[970514] == ()  # visitor; host Pell Quorran is not the speaker
    assert found[970556] == ()  # "Hollis Brandquist, Example University"; host Anouk Tessaline
    assert found[970563] == ()  # "Rafe Okonmere (Example)"
    assert found[970517] == ()  # "(Idris Marrowfeld Lab)": a student from the lab speaks


@pytest.mark.parametrize(
    ("title", "text", "expected"),
    [
        ("Seminar: Azra Example", "", ("Azra Example",)),
        ("Seminar: Azra Example, PhD", "", ("Azra Example",)),
        ("Seminar: Azra Example (University of Chicago)", "", ("Azra Example",)),
        ("Seminar: Azra Example (TTIC)", "", ("Azra Example",)),
        ("Seminar: Azra Example ()", "", ("Azra Example",)),
        ("Seminar: Azra Example (PhD)", "", ("Azra Example",)),
        ("Seminar: Azra Example, Professor of Widgets", "", ("Azra Example",)),
        ("Seminar: Azra Example, UChicago", "", ("Azra Example",)),
        ("Seminar: Azra Example (MIT)", "", ()),
        ("Seminar: Azra Example, Stanford University", "", ()),
        ("Seminar: Azra Example, MBL", "", ()),
        ("Seminar: Azra Example Lab presents", "", ()),
        ("Seminar hosted by Azra Example", "", ()),
        ("Seminar (host: Azra Example)", "", ()),
        ("Talk", "Speaker: Azra Example. Abstract.", ("Azra Example",)),
        ("Talk", "A talk by Azra Example on widgets", ("Azra Example",)),
        ("Talk", "Azra Example is an associate professor of widgets", ("Azra Example",)),
        ("Talk", "Hosted by Azra Example", ()),
        ("Talk", "Co-hosted with Azra Example", ()),
        ("Talk", "Azra Example and colleagues will attend", ()),  # no speaker cue
        ("Talk", "Faculty host: Azra Example. Speaker: Bo Other", ()),
        ("Talk", "Faculty host Bo Other. Speaker Azra Example, Stanford University", ()),
        ("Talk", "Organizers: Bo Other and Azra Example", ()),
        ("Talk", "Host Bo Other, speaker Azra Example", ("Azra Example",)),
        ("Talk", "Join us. Azra Example", ()),  # cue too far away
        ("Azra Example and Azra Example", "", ("Azra Example",)),
    ],
)
def test_speaker_rules(title: str, text: str, expected: tuple[str, ...]) -> None:
    assert speakers_of(ev(title, text), names([person("Azra Example")])) == expected


def test_several_speakers_in_title_order_and_accents() -> None:
    people = [person("Jorén Núñez"), person("Azra Example")]
    got = speakers_of(ev("Panel: Azra Example & Joren Nunez (UChicago)"), people_names(people))
    assert got == ("Azra Example", "Jorén Núñez")


# ---- items ----------------------------------------------------------------------------------


def test_talk_items_from_the_live_feed() -> None:
    events, _ = parse_page(fixture())
    items = talk_items(events, PEOPLE, TODAY)
    by_title = {i.title: i for i in items}
    assert len(items) == 4  # Thessaly Tolland Kemperly's talk is listed by two groups: one item
    talk = by_title["Sample Methods Tea: Senna Halvorick (UChicago)"]
    assert talk.type is OppType.EVENT and talk.speakers == ("Senna Halvorick",)
    assert talk.id == make_id("uchicago event 970509", date=date(2027, 1, 28))
    assert talk.deadline == date(2027, 1, 28) and talk.deadline_kind is DeadlineKind.REAL
    assert talk.sources == (SOURCE,) and is_talk(talk)
    assert talk.source_urls == (talk.source_urls[0],) and "970509" in talk.source_urls[0]
    assert talk.organisation == "Example Center for Sample Methods"
    assert talk.verified == "2026-12-20"
    assert talk.description is not None
    assert talk.description.startswith("3:30pm - 4:30pm · Sample Hall, Room 205")
    kemperly = next(i for i in items if i.speakers == ("Thessaly Tolland Kemperly",))
    assert kemperly.id == make_id("uchicago event 970540", date=date(2027, 3, 4))


def test_talk_items_drop_past_and_shorten_long_text() -> None:
    long = " ".join(["word"] * 200)
    events = [
        ev("Seminar: Azra Example", long, day=date(2027, 1, 7)),
        ev("Seminar: Azra Example again", day=date(2026, 12, 19), record_id=2),
    ]
    items = talk_items(events, [person("Azra Example")], TODAY)
    assert len(items) == 1
    assert items[0].description is not None and items[0].description.endswith("…")
    assert len(items[0].description) < 340
    assert items[0].description.startswith("11:00am · word")


def test_collect_talks_reads_every_page() -> None:
    record = {"id": 9, "title": "Seminar: Azra Example", "url": "https://e.example/9"}
    pages = {
        1: {"meta": {"total_pages": 2}, "data": [{**record, "date_iso": "2027-01-04T10:00"}]},
        2: {"meta": {"total_pages": 2}, "data": [{**record, "date_iso": "2027-01-11T10:00"}]},
    }
    asked: list[tuple[str, str]] = []

    def fetch(name: str, url: str) -> str:
        asked.append((name, url))
        return json.dumps(pages[int(url.rsplit("=", 1)[1])])

    items, coverage = collect_talks(fetch, [person("Azra Example"), person("Bo Other")], TODAY)
    assert [u for _, u in asked] == [page_url(TODAY, 1), page_url(TODAY, 2)]
    assert {n for n, _ in asked} == {SOURCE}
    assert [i.deadline for i in items] == [date(2027, 1, 4), date(2027, 1, 11)]
    assert coverage.unit == SOURCE and coverage.status == "ok" and coverage.people == 1
    assert "2 talks by 1 swept person" in coverage.note and "2 calendar events" in coverage.note


def test_collect_talks_caps_pages_and_reports_empty() -> None:
    asked: list[str] = []

    def fetch(_name: str, url: str) -> str:
        asked.append(url)
        return json.dumps({"meta": {"total_pages": 500}, "data": []})

    items, coverage = collect_talks(fetch, [], TODAY)
    assert len(asked) == MAX_PAGES and items == []
    assert coverage.status == "empty" and coverage.people == 0


def test_collect_talks_failure_propagates() -> None:
    def fetch(_name: str, _url: str) -> str:
        raise SourceFailure("down")

    with pytest.raises(SourceFailure):
        collect_talks(fetch, [], TODAY)


# ---- keeping the state tidy -----------------------------------------------------------------


def talk(day: date, *, rid: int = 1, stale: bool = False) -> Opportunity:
    item = talk_items(
        [ev("Seminar: Azra Example", day=day, record_id=rid)], [person("Azra Example")], TODAY
    )[0]
    return replace(item, stale=stale)


def test_prune_talks_drops_past_and_vanished_talks_only() -> None:
    keep = talk(date(2027, 1, 7))
    past = replace(talk(date(2027, 1, 8), rid=2), deadline=date(2026, 12, 19))
    gone = talk(date(2027, 1, 9), rid=3, stale=True)
    other = replace(
        mk(type=OppType.EVENT, title="Fair", today=TODAY, deadline=date(2026, 1, 1)), stale=True
    )
    assert prune_talks([keep, past, gone, other], TODAY) == [keep, other]


def test_merge_talks_replaces_previous_talks_and_keeps_tracking() -> None:
    seen_before = replace(talk(date(2027, 1, 7)), first_seen=date(2026, 12, 1), new=False)
    vanished = talk(date(2027, 1, 9), rid=3)
    other = mk(type=OppType.EVENT, title="Fair", today=TODAY)
    again = replace(talk(date(2027, 1, 7)), title="Seminar: Azra Example (updated)")
    fresh = talk(date(2027, 1, 14), rid=4)
    out = merge_talks([other, seen_before, vanished], [again, fresh], dismissed={fresh.id})
    assert [i.id for i in out] == [other.id, again.id, fresh.id]
    assert out[1].title.endswith("(updated)") and out[1].first_seen == date(2026, 12, 1)
    assert out[1].new is False and out[2].new is True
    assert out[2].status is Status.DISMISSED


def test_one_bad_date_or_private_link_skips_only_that_record() -> None:
    good = {"id": 1, "title": "T", "url": "https://e.example/1", "date_iso": "2027-01-02T10:00"}
    records = [
        good,
        {**good, "id": 2, "date_iso": "2027-13-45T10:00"},
        {**good, "id": 3, "date_iso": "garbage that is long"},
        {**good, "id": 4, "url": "http://192.168.1.1/x"},
    ]
    events, _ = parse_page(json.dumps({"meta": {"total_pages": 1}, "data": records}))
    assert [e.record_id for e in events] == [1]
