"""Exact deadline instants read from the program's own words (atelier.deadline_time)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from atelier.deadline_time import (
    DATE_ONLY,
    DeadlineTime,
    _opening_time,
    instant_from_iso,
    read_deadline_time,
    text_deadline_time,
    time_in_sentence,
)

JAN10 = date(2027, 1, 10)
ET = ZoneInfo("America/New_York")


def at(sentence: str, day: date = JAN10) -> str | None:
    return read_deadline_time(day, sentence).at


def test_aoe_is_utc_minus_twelve_and_lands_next_morning_in_eastern() -> None:
    found = read_deadline_time(JAN10, "Applications are due January 10, 2027, 11:59 PM AoE.")
    assert found.at == "2027-01-10T23:59:00-12:00"
    assert found.text == "Applications are due January 10, 2027, 11:59 PM AoE."
    local = datetime.fromisoformat(found.at).astimezone(ET)
    assert (local.day, local.hour, local.minute) == (11, 6, 59)
    assert "AoE" in found.note


def test_anywhere_on_earth_spelled_out() -> None:
    assert at("Deadline: January 10 at 23:59 (Anywhere on Earth)") == "2027-01-10T23:59:00-12:00"


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("Due January 10 at 5 pm ET.", "2027-01-10T17:00:00-05:00"),
        ("Due January 10 at 5:00 p.m. Eastern Time.", "2027-01-10T17:00:00-05:00"),
        ("Due January 10 at 11:59 PM CT.", "2027-01-10T23:59:00-06:00"),
        ("Due January 10 by 11:59pm Central Time", "2027-01-10T23:59:00-06:00"),
        ("Due January 10 at 9 AM MT.", "2027-01-10T09:00:00-07:00"),
        ("Due January 10, 11:59 PM PST.", "2027-01-10T23:59:00-08:00"),
        ("Due January 10 at 23:59 UTC.", "2027-01-10T23:59:00+00:00"),
        ("Due January 10 at 23:59 GMT.", "2027-01-10T23:59:00+00:00"),
        ("Due January 10 at 12:00 UTC+1.", "2027-01-10T12:00:00+01:00"),
        ("Due January 10 at 12:00 UTC\u22125.", "2027-01-10T12:00:00-05:00"),
        ("Due January 10 at 18:00 UTC-03:30.", "2027-01-10T18:00:00-03:30"),
        ("Due January 10 at 17:00 BST.", "2027-01-10T17:00:00+01:00"),  # the earlier reading
        ("Due January 10 at 17:00 CET.", "2027-01-10T17:00:00+01:00"),
        ("Due January 10 at 11:59:59 PM ET.", "2027-01-10T23:59:59-05:00"),
    ],
)
def test_us_and_utc_zones(sentence: str, expected: str) -> None:
    assert at(sentence) == expected


def test_noon_and_twelve_pm_are_midday() -> None:
    assert at("Due January 10 at noon ET.") == "2027-01-10T12:00:00-05:00"
    assert at("Due January 10 at 12 PM ET.") == "2027-01-10T12:00:00-05:00"
    assert at("Due January 10 at 12:00 noon ET.") == "2027-01-10T12:00:00-05:00"


def test_midnight_is_read_as_the_start_of_the_day_and_says_so() -> None:
    # "midnight" may mean either end of the date; the earlier is safe, the later misses it
    found = read_deadline_time(JAN10, "Applications close at midnight PT on January 10.")
    assert found.at == "2027-01-10T00:00:00-08:00"
    assert "midnight" in found.note and "earlier" in found.note


def test_twelve_am_is_the_start_of_the_day() -> None:
    found = read_deadline_time(JAN10, "Due January 10 at 12:00 AM ET.")
    assert found.at == "2027-01-10T00:00:00-05:00"
    assert "start" in found.note


def test_end_of_day_with_a_zone_assumes_eleven_fifty_nine() -> None:
    found = read_deadline_time(JAN10, "Submit by end of day ET on January 10.")
    assert found.at == "2027-01-10T23:59:00-05:00"
    assert "end of day" in found.note


def test_end_of_day_without_a_zone_keeps_the_date_only() -> None:
    found = read_deadline_time(JAN10, "Submit by end of day on January 10.")
    assert found.at is None
    assert "no time zone" in found.note


def test_time_without_a_zone_keeps_the_date_only_and_says_so() -> None:
    found = read_deadline_time(JAN10, "Applications are due January 10 at 5 pm.")
    assert found.at is None
    assert "5:00 PM" in found.note and "no time zone" in found.note
    assert found.text == "Applications are due January 10 at 5 pm."


def test_no_time_at_all_is_date_only() -> None:
    found = read_deadline_time(JAN10, "Applications are due January 10, 2027.")
    assert found == DeadlineTime(None, None, DATE_ONLY)


def test_dst_boundaries_use_the_offset_on_that_date() -> None:
    # US DST 2027: starts Sunday 14 March, ends Sunday 7 November
    assert at("Due at 5 pm ET.", date(2027, 3, 13)) == "2027-03-13T17:00:00-05:00"
    assert at("Due at 5 pm ET.", date(2027, 3, 14)) == "2027-03-14T17:00:00-04:00"
    assert at("Due at 5 pm ET.", date(2027, 11, 6)) == "2027-11-06T17:00:00-04:00"
    assert at("Due at 5 pm ET.", date(2027, 11, 7)) == "2027-11-07T17:00:00-05:00"
    assert at("Due at 11:59 PM PT.", date(2027, 7, 1)) == "2027-07-01T23:59:00-07:00"


def test_a_label_that_disagrees_with_daylight_time_takes_the_earlier_instant() -> None:
    found = read_deadline_time(date(2027, 7, 1), "Due July 1 at 5 pm EST.")
    assert found.at == "2027-07-01T17:00:00-04:00"
    assert "EST" in found.note and "local" in found.note
    # a label that disagrees with the date: the earlier of the two readings
    found = read_deadline_time(date(2027, 1, 5), "Due Jan 5 at 5 pm Eastern Daylight Time.")
    assert found.at == "2027-01-05T17:00:00-04:00"
    assert "earlier" in found.note
    assert at("Due January 10 at 5 pm EDT.") == "2027-01-10T17:00:00-04:00"


def test_several_times_in_one_sentence_are_ambiguous() -> None:
    found = read_deadline_time(JAN10, "Opens 9 am ET January 1 and closes 5 pm ET January 10.")
    assert found.at is None
    assert "several" in found.note


def test_two_zones_in_one_sentence_are_ambiguous() -> None:
    found = read_deadline_time(JAN10, "Due January 10 at 5 pm ET / 2 pm PT.")
    assert found.at is None
    found = read_deadline_time(JAN10, "Due January 10 at 23:59 UTC (or AoE).")
    assert found.at is None and "zones" in found.note


def test_the_time_may_come_from_another_deadline_sentence_on_the_page() -> None:
    sentences = [
        "Application deadline: January 10, 2027.",
        "All applications must be submitted by 11:59 PM AoE.",
        "The info session starts at 10 am ET.",
    ]
    found = read_deadline_time(JAN10, sentences[0], sentences)
    assert found.at == "2027-01-10T23:59:00-12:00"
    assert found.text == sentences[1]


def test_conflicting_times_elsewhere_on_the_page_are_not_used() -> None:
    sentences = [
        "Deadline: January 10, 2027.",
        "Applications are due by 5 pm ET.",
        "Late submissions close at 11:59 PM PT.",
    ]
    found = read_deadline_time(JAN10, sentences[0], sentences)
    assert found.at is None and "several" in found.note


def test_a_zone_for_all_times_elsewhere_completes_a_bare_time() -> None:
    sentences = ["Applications are due January 10 at 5 pm.", "All times are Eastern Time."]
    found = read_deadline_time(JAN10, sentences[0], sentences)
    assert found.at == "2027-01-10T17:00:00-05:00"
    assert found.text == sentences[0]
    assert "All times are Eastern Time." in found.note


def test_extra_quotes_are_tried_before_the_page() -> None:
    found = read_deadline_time(
        JAN10, "Deadline: January 10.", (), also=("Submit by 11:59 PM AoE.",)
    )
    assert found.at == "2027-01-10T23:59:00-12:00"


def test_time_in_sentence_ignores_dates_and_versions() -> None:
    assert time_in_sentence("Version 2.1 released 2027-01-10.") is None
    assert time_in_sentence("Due 1/10/2027.") is None
    assert time_in_sentence("At 25:61 nothing happens.") is None


def test_lowercase_et_is_not_a_zone() -> None:
    found = read_deadline_time(JAN10, "Due at 5 pm et cetera.")
    assert found.at is None


def test_instant_from_iso_accepts_only_aware_instants_on_the_stated_day() -> None:
    assert instant_from_iso("2027-01-10T23:59:00-12:00", JAN10) is not None
    assert instant_from_iso("2027-01-10T23:59:00", JAN10) is None  # naive
    assert instant_from_iso("2027-01-11T06:59:00-05:00", JAN10) is None  # wall date differs
    assert instant_from_iso("garbage", JAN10) is None
    assert instant_from_iso(None, JAN10) is None
    assert instant_from_iso("2027-01-10T23:59:00-12:00", None) is not None


@pytest.mark.parametrize("sentence", ["Due January 10 at 5 pm UTC+24.", "Due at 5 pm GMT-99."])
def test_an_impossible_utc_offset_is_no_zone(sentence: str) -> None:
    found = read_deadline_time(JAN10, sentence)
    assert found.at is None and "no time zone" in found.note


def test_a_time_sentence_about_another_date_is_not_used() -> None:
    sentences = [
        "Application deadline: January 10, 2027.",
        "Recommendation letters are due January 20 by 11:59 PM PT.",
    ]
    assert read_deadline_time(JAN10, sentences[0], sentences).at is None
    also = ("Recommendation letters are due January 20 by 11:59 PM PT.",)
    assert read_deadline_time(JAN10, sentences[0], (), also=also).at is None
    same = ("Applications are due Jan. 10th by 11:59 PM PT.",)
    assert read_deadline_time(JAN10, sentences[0], (), also=same).at is not None
    for other in (
        "Letters due 2027-01-20 at 5 pm ET.",
        "Letters due 1/20 at 5 pm ET.",
        "Letters due 20 January at 5 pm ET.",
    ):
        assert read_deadline_time(JAN10, sentences[0], [sentences[0], other]).at is None


@pytest.mark.parametrize(
    "sentence",
    [
        "Our office closes at 5 PM ET.",
        "We are located in Hartford, CT; submit by 5 pm.",
        "1:1 mentoring follows at 10:30 ET.",
    ],
)
def test_sentences_that_are_not_about_the_deadline_time(sentence: str) -> None:
    quote = "Application deadline: January 10, 2027."
    assert read_deadline_time(JAN10, quote, [quote, sentence]).at is None
    assert read_deadline_time(JAN10, quote, (), also=(sentence,)).at is None


def test_closing_counts_next_to_applications() -> None:
    quote = "Application deadline: January 10, 2027."
    other = "Applications close at 5 PM ET."
    assert read_deadline_time(JAN10, quote, [quote, other]).at == "2027-01-10T17:00:00-05:00"


def test_a_city_and_state_is_not_a_zone() -> None:
    found = read_deadline_time(JAN10, "Due January 10 at 5 pm at our office in Hartford, CT.")
    assert found.at is None and "no time zone" in found.note
    assert at("Due January 10 at 5 pm, CT.") == "2027-01-10T17:00:00-06:00"


def test_the_clock_must_be_near_its_zone() -> None:
    far = "Due January 10 at 5 pm; questions to the program office, which keeps ET hours."
    assert read_deadline_time(JAN10, far).at is None


@pytest.mark.parametrize(
    "sentence",
    [
        "Round A: Open Call for Sketches (closes Jan 10, AoE)",
        "Deadline: January 10 (Anywhere on Earth).",
    ],
)
def test_aoe_with_no_time_of_day_is_the_end_of_that_day_anywhere_on_earth(sentence: str) -> None:
    found = read_deadline_time(JAN10, sentence)
    assert found.at == "2027-01-10T23:59:00-12:00"
    assert found.text == sentence
    assert "11:59 PM AoE" in found.note


def test_a_page_wide_aoe_rule_gives_a_bare_date_its_end_of_day() -> None:
    sentences = ["Application deadline: January 10, 2027.", "All deadlines are anywhere on Earth."]
    found = read_deadline_time(JAN10, sentences[0], sentences)
    assert found.at == "2027-01-10T23:59:00-12:00"
    assert found.text == sentences[1]
    # an AoE named outside an all-times rule, or beside another zone, gives nothing
    assert at("Deadline: January 10.") is None
    found = read_deadline_time(JAN10, sentences[0], [sentences[0], "The AoE workshop is fun."])
    assert found.at is None and found.note == DATE_ONLY
    page = [sentences[0], "All deadlines are anywhere on Earth.", "All times are Eastern Time."]
    assert read_deadline_time(JAN10, sentences[0], page).at is None
    assert at("Due January 10 (AoE, or ET for US applicants).") is None


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        ("Applications to the AOE program are due January 10, 2027.", ()),
        ("Applications open January 3 (AoE) and are due January 10.", ()),
        ("Letters are due January 3 AoE; applications are due January 10.", ()),
        ("Deadline is AoE. Applications are due January 10.", ()),
        ("Submit by AoE.", ()),
        (
            "Applications are due January 10.",
            ("Application deadline: January 10.", "Workshop papers: all deadlines are AoE."),
        ),
        (
            "Applications are due January 10.",
            ("Application deadline: January 10.", "Times shown are AoE."),
        ),
    ],
)
def test_a_bare_aoe_about_another_date_or_thing_gives_no_instant(
    quote: str, page: tuple[str, ...]
) -> None:
    found = read_deadline_time(JAN10, quote, list(page))
    assert found.at is None


def test_a_bare_aoe_quote_beside_another_zone_on_the_page_is_ambiguous() -> None:
    quote = "Applications are due January 10 (AoE)."
    found = read_deadline_time(JAN10, quote, [quote, "Submit by 5 PM ET."])
    assert found.at is None and found.note == "several time zones stated; date only"
    # the page's own clock time in AoE agrees with it and is more precise
    found = read_deadline_time(JAN10, quote, [quote, "Submit by 11 PM AoE."])
    assert found.at == "2027-01-10T23:00:00-12:00"
    # a time the page states for another date does not count against it
    found = read_deadline_time(JAN10, quote, [quote, "Letters are due January 20 at 5 PM ET."])
    assert found.at == "2027-01-10T23:59:00-12:00"


def test_a_page_wide_aoe_rule_must_be_about_all_deadlines() -> None:
    bare = "Application deadline: January 10, 2027."
    for rule in ("All application deadlines are AoE.", "All deadlines are (AoE)."):
        assert read_deadline_time(JAN10, bare, [bare, rule]).at == "2027-01-10T23:59:00-12:00"
    two = [bare, "All deadlines are AoE.", "All deadlines are anywhere on Earth."]
    assert read_deadline_time(JAN10, bare, two).at is None


# ---- curated text: an item's own deadline evidence -------------------------------------------

JAN6 = date(2027, 1, 6)


@pytest.mark.parametrize(
    ("texts", "day", "want"),
    [
        (
            [
                "Deadline evidence (read 2026-12-20): Online forms are due by January 6, 2027 at 5:00 pm ET."
            ],
            JAN6,
            "2027-01-06T17:00:00-05:00",
        ),
        (
            [None, "Apply by Sunday, December 27 @ 11:59 pm PT (early round)."],
            date(2026, 12, 27),
            "2026-12-27T23:59:00-08:00",
        ),
        (
            [
                (
                    "Deadline evidence (read 2026-12-21): 'Final round closes 27th Feb 2027 "
                    "(11:59 pm PT).' One form covers every event."
                )
            ],
            date(2027, 2, 27),
            "2027-02-27T23:59:00-08:00",
        ),
        (
            [
                (
                    "'Submit by Thursday, February 18, 2027, at 11:59 pm Pacific Time'; the "
                    "adviser approves by 3 Mar 2027. Other round: 4 Jan 2027, 11:59 pm PT."
                )
            ],
            date(2027, 2, 18),
            "2027-02-18T23:59:00-08:00",
        ),
        (["Applications close January 10, AoE."], JAN10, "2027-01-10T23:59:00-12:00"),
        (["2027 cycle: due Jan 10, '27 at 5 PM ET."], JAN10, "2027-01-10T17:00:00-05:00"),
        (["Due 1/10/27 at 5 PM ET."], JAN10, "2027-01-10T17:00:00-05:00"),
        (["Closes 2027-01-10 at 17:00 UTC."], JAN10, "2027-01-10T17:00:00+00:00"),
        (
            ["Apply by Jan. 6, 2027 at 5 PM ET. Interviews in March."],
            JAN6,
            "2027-01-06T17:00:00-05:00",
        ),
    ],
)
def test_text_deadline_time_reads_the_items_own_deadline_evidence(
    texts: list[str | None], day: date, want: str
) -> None:
    found = text_deadline_time(day, texts)
    assert found is not None and found.at == want
    assert found.text and any(found.text in t for t in texts if t)


@pytest.mark.parametrize(
    ("texts", "day"),
    [
        # nothing about the deadline's own date, or no time at all
        (["Recurring (typically 3 months)."], JAN10),
        (["The application deadline: January 10, 2027."], JAN10),
        (["Early round closes Jan 5 at 5 PM ET."], JAN10),
        # a time stated for another date in the same sentence
        (["Early deadline Jan 5 at 5 PM ET, final deadline Jan 10."], JAN10),
        # last year's date
        (["Applications were due January 10, 2026 at 5:00 PM ET."], JAN10),
        (["Closed 2026-01-10 at 17:00 UTC."], JAN10),
        (["Application deadline: January 10th, '26 (AoE)."], JAN10),
        (["2026 cycle: due January 10 at 5 PM ET."], JAN10),
        (["Last year the deadline was January 10 at 5 PM ET."], JAN10),
        # a hub's words: a listing or job board, never the program's own
        (
            [
                (
                    "Not given on the official page; the date comes from the example.org/training "
                    "listing: Apply by: 10 Jan 2027, 11:59 PM GMT."
                )
            ],
            JAN10,
        ),
        (["Closes January 10 at 5 PM ET (80,000 Hours job board)."], JAN10),
        (["An aggregator lists 'Jan 10, 2027 11:59 pm ET'."], JAN10),
        # the AOE acronym (area of effect), and a bare AoE far from the date
        (["Due January 10. AOE grants are separate."], JAN10),
        (["Due January 10; times are AoE."], JAN10),
    ],
)
def test_text_deadline_time_gives_no_instant(texts: list[str | None], day: date) -> None:
    found = text_deadline_time(day, texts)
    assert found is None or found.at is None


def test_text_deadline_time_keeps_the_date_when_a_time_has_no_zone_or_two_disagree() -> None:
    found = text_deadline_time(JAN10, ["The deadline to apply is at 11:59 PM, January 10, 2027."])
    assert found is not None and found.at is None and "no time zone" in found.note
    two = text_deadline_time(
        JAN10, ["Due January 10 at 5 PM ET.", "Deadline: Jan 10, 2027, at 11:59 PM AoE."]
    )
    assert two is not None and two.at is None and "several" in two.note
    same = text_deadline_time(JAN10, ["Due January 10 at 5 PM ET.", "Due Jan 10, 5:00 PM ET."])
    assert same is not None and same.at == "2027-01-10T17:00:00-05:00"
    assert text_deadline_time(JAN10, []) is None


@pytest.mark.parametrize(
    "texts",
    [
        ["Info session January 6 at 3 PM ET; applications due January 6."],
        ["Applications open January 6 at 9am ET."],
        ["Apply by January 6 at 7:00 AM (Handshake)."],
        ["Closes January 6 at 5 PM ET per Extern."],
        ["Closes January 6 at 5 PM ET per the EA board."],
    ],
)
def test_text_deadline_time_skips_openings_and_more_hubs(texts: list[str | None]) -> None:
    found = text_deadline_time(JAN6, texts)
    assert found is None or found.at is None


def test_text_deadline_time_times_an_opening_sentence_that_names_the_deadline() -> None:
    found = text_deadline_time(JAN6, ["Applications open now; due January 6 at 5 PM ET."])
    assert found is not None and found.at == "2027-01-06T17:00:00-05:00"


def test_text_deadline_time_reads_a_long_text_quickly() -> None:
    import time

    start = time.monotonic()
    text_deadline_time(JAN6, ["January 6 at 5 PM ET, " * 1500])
    assert time.monotonic() - start < 1


@pytest.mark.parametrize(
    ("sentence", "expected", "note"),
    [
        # BST in January: as written (UTC+1) is an hour earlier than London's own time
        ("Due January 10 at 11:59 PM BST.", "2027-01-10T23:59:00+01:00", "BST as written"),
        ("Due July 10 at 11:59 PM BST.", "2027-07-10T23:59:00+01:00", None),
        ("Due July 10 at 17:00 CET.", "2027-07-10T17:00:00+02:00", "local Paris time"),
        ("Due January 10 at 17:00 CEST.", "2027-01-10T17:00:00+02:00", "CEST as written"),
    ],
)
def test_london_and_paris_labels_read_as_the_earlier_of_two(
    sentence: str, expected: str, note: str | None
) -> None:
    day = date(2027, 7, 10) if "July" in sentence else JAN10
    found = read_deadline_time(day, sentence)
    assert found.at == expected
    if note:
        assert note in found.note
        assert "London" in found.note or "Paris" in found.note


@pytest.mark.parametrize(
    ("day", "sentence", "expected"),
    [
        # "open until" and "open through" state the close, the commonest form there is
        (
            date(2027, 1, 6),
            "The boat list is open until 10:45 PM BST on 6 January.",
            "2027-01-06T22:45:00+01:00",
        ),
        (
            date(2027, 1, 31),
            "The harbor is open until 11:59 pm PST on January 31.",
            "2027-01-31T23:59:00-08:00",
        ),
        (
            date(2027, 1, 31),
            "Applications open through January 31 at 5 PM ET.",
            "2027-01-31T17:00:00-05:00",
        ),
        (
            date(2027, 1, 31),
            "The application portal is open until January 31 at 11:59 PM ET.",
            "2027-01-31T23:59:00-05:00",
        ),
        (
            date(2027, 1, 31),
            "Applications will be accepted until 5 PM ET on January 31.",
            "2027-01-31T17:00:00-05:00",
        ),
        (
            JAN6,
            "Applications open December 1 and close January 6 at 5 PM ET.",
            "2027-01-06T17:00:00-05:00",
        ),
        (
            JAN6,
            "The program starts in June; applications are due January 6 at 5 PM ET.",
            "2027-01-06T17:00:00-05:00",
        ),
    ],
)
def test_text_deadline_time_times_open_until_and_closing_clauses(
    day: date, sentence: str, expected: str
) -> None:
    found = text_deadline_time(day, [sentence])
    assert found is not None and found.at == expected


@pytest.mark.parametrize(
    "sentence",
    [
        "Info session January 6 at 3 PM ET, applications due January 6.",
        "Webinar on January 6 at 3 PM ET before the deadline January 6.",
        "The deadline for applications, which open at 9 AM ET, is January 6.",
        "Applications open January 6 at 9am ET and are due January 6.",
        "Applications open January 6 (AoE).",
    ],
)
def test_text_deadline_time_never_takes_an_opening_or_sessions_time(sentence: str) -> None:
    found = text_deadline_time(JAN6, [sentence])
    assert found is None or found.at is None
    assert read_deadline_time(JAN6, sentence).at is None


def test_an_opening_sentence_with_many_times_is_read_quickly() -> None:
    import time

    start = time.monotonic()
    text_deadline_time(JAN6, ["Opens January 6, due at 5 PM ET, " * 120])
    # the opening check alone, on a page-long sentence (no cap there)
    _opening_time("Applications open; due January 6 at 5 PM ET and " * 2000)
    assert time.monotonic() - start < 1


@pytest.mark.parametrize(
    ("day", "sentence", "expected"),
    [
        # a date range after "open" closes on its second date
        (
            date(2027, 1, 4),
            "Applications open from 1 November to 4 January at 5 PM GMT.",
            "2027-01-04T17:00:00+00:00",
        ),
        (
            date(2027, 1, 4),
            "Applications open 1 November \u2013 4 January, 11:59 PM GMT.",
            "2027-01-04T23:59:00+00:00",
        ),
        (JAN6, "Applications open Nov 1 to Jan 6 at 11:59 PM ET.", "2027-01-06T23:59:00-05:00"),
        (JAN6, "Open Nov 1\u2013Jan 6 at 11:59 pm AoE.", "2027-01-06T23:59:00-12:00"),
        (JAN6, "Applications open Nov 1 through Jan 6 at 5 PM ET.", "2027-01-06T17:00:00-05:00"),
        (
            JAN6,
            "Applications must be received by January 6 at 5 PM ET; the event is in June.",
            "2027-01-06T17:00:00-05:00",
        ),
        (JAN6, "Submit by January 6 at 5 PM ET; the program starts June 1.", None),
    ],
)
def test_a_date_range_after_open_closes_on_its_second_date(
    day: date, sentence: str, expected: str | None
) -> None:
    if expected is not None:
        assert read_deadline_time(day, sentence).at == expected
        found = text_deadline_time(day, [sentence])
        assert found is not None and found.at == expected
    else:  # ";" clauses are read alone in the item's text: the close still times it
        found = text_deadline_time(day, [sentence])
        assert found is not None and found.at == "2027-01-06T17:00:00-05:00"


@pytest.mark.parametrize(
    "sentence",
    [
        "Join our info session through Zoom on January 6 at 3 PM ET; applications are due January 6.",
        "Info session via Zoom through the portal January 6 at 3 PM ET, applications due January 6.",
        "The info session runs until 4 PM ET on January 6; applications due January 6.",
        "Webinar for those who submitted drafts: January 6 at 3 PM ET. Applications due January 6.",
        "Info session for students who have submitted, January 6 at 3 PM ET, deadline January 6.",
        "Applications accepted starting January 6 at 9 AM ET.",
        "Starting January 6 at 9 AM ET, applications will be accepted.",
        "The event runs Jan 2 to Jan 6 at 9 AM ET; applications are due January 6.",
    ],
)
def test_a_sessions_time_is_never_the_deadline(sentence: str) -> None:
    found = text_deadline_time(JAN6, [sentence])
    assert found is None or found.at is None, found
    assert read_deadline_time(JAN6, sentence).at is None


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        # "starting" of a program, cohort or session is no opening of the application
        ("The deadline for the program starting June 1 is January 6 at 5 PM ET.", "17:00:00-05"),
        ("Deadline for the cohort starting in June: January 6, 11:59 PM ET.", "23:59:00-05"),
        (
            "Final deadline (for programs starting summer 2027): January 6, 11:59 PM ET.",
            "23:59:00-05",
        ),
        ("Priority deadline for students starting in fall: January 6 at 5 PM ET.", "17:00:00-05"),
        ("Deadline to apply for the session starting June 1: January 6 at 5 PM ET.", "17:00:00-05"),
        (
            "Placeholder Winter: 6 Jan 2027, 11:59 pm PT (programs starting 1 Mar-30 Nov 2027).",
            "23:59:00-08",
        ),
        # other ways to say the close, after an opening
        ("Applications open Dec 1, ending Jan 6 at 5 PM ET.", "17:00:00-05"),
        ("Applications open Dec 1 and end Jan 6 at 5 PM ET.", "17:00:00-05"),
        ("Application window opens Dec 1 and shuts Jan 6 at 5 PM ET.", "17:00:00-05"),
        ("Applications open between December 1 and January 6 at 5 PM ET.", "17:00:00-05"),
        ("The portal opens December 1 and stays open until 11:59 PM ET January 6.", "23:59:00-05"),
        (
            "Applications open December 1 and are accepted until 5 PM ET on January 6.",
            "17:00:00-05",
        ),
        (
            "Applications will be accepted starting December 1 until 5 PM ET on January 6.",
            "17:00:00-05",
        ),
        ("Applications open Dec 1; last day to apply is Jan 6 at 5 PM ET.", "17:00:00-05"),
        # a time after the last of two dates is that date's, not the opening's
        (
            "Applications open December 1, with a final cutoff of January 6 at 5 PM ET.",
            "17:00:00-05",
        ),
    ],
)
def test_a_close_after_a_start_or_an_opening_keeps_its_time(sentence: str, expected: str) -> None:
    want = "2027-01-06T" + expected + ":00"
    assert read_deadline_time(JAN6, sentence).at == want
    found = text_deadline_time(JAN6, [sentence])
    assert found is not None and found.at == want


@pytest.mark.parametrize(
    "sentence",
    [
        "Info sessions run through January 6 at 3 PM ET; applications due January 6.",
        "Info sessions every Tuesday until January 6 at 12 PM ET; the deadline is January 6.",
        "The webinar series continues through January 6, 3 PM ET; applications are due January 6.",
        "Event registration is open until January 6 at noon ET; applications due January 6.",
        "Open to all students: workshop January 3 \u2013 January 6 at 3 PM ET; applications due January 6.",
        "Office hours open December 15 to January 6 at 2 PM ET daily; applications due January 6.",
        "Applications open January 6 at 9 AM ET.",
        "Applications open December 1, 2026 and the info session is January 6 at 3 PM ET.",
        "Info sessions starting January 6 at 3 PM ET; applications due January 6.",
        "The program starts at 9 AM ET on January 6; applications due January 6.",
        (
            "Open to undergraduates; the program runs December 1 \u2013 January 6, with a"
            " closing ceremony January 6 at 3 PM ET."
        ),
    ],
)
def test_a_sessions_until_or_range_is_no_close(sentence: str) -> None:
    found = text_deadline_time(JAN6, [sentence])
    assert found is None or found.at is None, found
    assert read_deadline_time(JAN6, sentence).at is None
