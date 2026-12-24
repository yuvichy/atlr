"""The day a program starts (DESIGN 70): stated in the catalogue, else read from what its record
says in so many words, else unknown. Never worked out. Invented programs."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from site_demo import NOW, program

from atelier.catalogue import catalogue_items, load_catalogue, refresh_entry
from atelier.models import DeadlineKind, OppType
from atelier.normalize import _merge_pair
from atelier.program_dates import program_start, stated_start
from atelier.site import build_payload
from atelier.state import load_state, save_state

TODAY = date(2041, 11, 20)

ENTRY = """
[[opportunity]]
id = "kite-forum"
ref = "1"
name = "Kite Forum"
organisation = "Kite Guild"
category = "travel"
kind = "event"
url = "https://kites.example.org/forum"
description = "Three days about kites."
eligibility = "anybody"
first_year = "yes"
status = "open"
track = "stable"
verified = 2026-12-01
cadence = "every spring"
"""


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("Place: the old pier (September 12-19, 2042).", date(2042, 9, 12)),
        ("Regatta on 7-16 October 2042 by the lake", date(2042, 10, 7)),
        ("twenty tides (March 29 - April 17, 2042)", date(2042, 3, 29)),
        ("3–8 November 2042", date(2042, 11, 3)),
        ("Saturday March 29 to Thursday April 17, 2042", date(2042, 3, 29)),
        ("27 Dec 2041 - 5 Jan 2042", date(2041, 12, 27)),
        ("Dec 27 - Jan 5, 2042", date(2041, 12, 27)),  # the one year is the end's
        ("27 December to 5 January 2042", date(2041, 12, 27)),
        # several in one text: the first, and a range without its year has the next one's
        ("2-5 Oct and 14-17 Oct 2042", date(2042, 10, 2)),
        ("October 21-27, 2042 or October 5-11, 2042", date(2042, 10, 5)),
        # one day only behind a word that says it is the day it takes place
        ("When: November 13, 2042.", date(2042, 11, 13)),
        ("When: from October 9, 2042.", date(2042, 10, 9)),
        ("The kites go up on Tuesday 23 September 2042.", date(2042, 9, 23)),
        ("It starts November 6, 2042", date(2042, 11, 6)),
    ],
)
def test_the_first_day_a_text_states_in_full(text: str, day: date) -> None:
    assert stated_start(text, TODAY) == day


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "one long summer, 2042",
        "early March - late April 2042",  # no day
        "September 12-19",  # no year anywhere: which one would be a guess
        "November 6, 2042",  # a day alone says nothing about what happens on it
        "held September 4-9, 2040",  # last time
        "Applications: February 3 - March 12, 2042",
        "Registration is open on November 25, 2042",
        "a month, flexible within March 5 - August 22, 2042",
        "the old pier (October 4-8, 2042, not yet confirmed)",
        "The old pier. Expected: October 4-8, 2042",
        "a season (typical; e.g. at the mill Sep 9 - Nov 26, 2042)",
        "a kite course (anticipated October 2 - November 9, 2042)",
        "February 30 - March 2, 2042",  # no such day
        "When: February 30, 2042",
        "31-33 May 2042",
    ],
)
def test_what_is_not_stated_stays_unknown(text: str | None) -> None:
    assert stated_start(text, TODAY) is None


def test_a_text_about_the_length_may_name_the_day_alone() -> None:
    assert stated_start("an afternoon (Oct 23, 2042)", TODAY, bare=True) == date(2042, 10, 23)
    text = "sketches due 8 Jan 2042; long flight 23-26 Mar 2042"
    assert stated_start(text, TODAY, bare=True) == date(2042, 3, 23)


def test_an_end_is_no_start() -> None:
    assert stated_start("through 21 March 2042 (the last ferry)", TODAY, bare=True) is None


def test_a_window_much_longer_than_the_stay_is_no_start() -> None:
    window = "March 5 - August 22, 2042"
    assert stated_start(window, TODAY, days=42) is None
    assert stated_start(window, TODAY, days=120) == date(2042, 3, 5)
    assert stated_start("4 days (boats September 8 + kites September 9-12, 2042)", TODAY, days=4)


def item(**kw: Any) -> dict[str, Any]:
    return {"deadline": None, "deadline_kind": "none", "date_role": None, **kw}


def test_where_the_day_is_looked_for_in_order() -> None:
    dated = {"deadline": "2042-02-27", "deadline_kind": "real"}
    says = {"description": "At the mill, April 9-13, 2042."}
    long = {"reach": {"duration": "5 days (April 10-14, 2042)", "days": 5}}
    assert program_start(item(starts="2042-04-08", **says), TODAY) == date(2042, 4, 8)
    assert program_start(item(date_role="happens", **dated, **says), TODAY) == date(2042, 2, 27)
    assert program_start(item(**long, **says), TODAY) == date(2042, 4, 10)
    assert program_start(item(**says, reach={"duration": "5 days"}), TODAY) == date(2042, 4, 9)
    assert program_start(item(), TODAY) is None


@pytest.mark.parametrize(
    ("quote", "day"),
    [
        ("MLH lists the event on APR 11 - 18 2042", date(2042, 4, 11)),
        ("MLH lists the event on MAR 19 2042", date(2042, 3, 19)),
        ("Submission period: Apr 29 - May 02, 2042", date(2042, 4, 29)),
        ("Submission period: Nov 17 - 23, 2041", date(2041, 11, 17)),  # it runs now
        ("Submission period: Oct 06, 2041 - Feb 12, 2042", None),  # weeks: not the days it is held
        ("Apply by Feb 12, 2042", None),
    ],
)
def test_the_days_a_list_of_hackathons_gives(quote: str, day: date | None) -> None:
    listed = item(deadline="2042-03-19", deadline_kind="real", evidence_quote=quote)
    assert program_start(listed, TODAY) == day


def test_the_words_a_catalogue_date_rests_on_say_what_happens_on_it() -> None:
    """ "Event date evidence" gives the days; they count when they begin on the entry's own date."""

    def day(words: str, deadline: str = "2042-10-16") -> date | None:
        told = f"Event date evidence (read 2041-11-19): {words}"
        return program_start(item(cadence=told, deadline=deadline, deadline_kind="real"), TODAY)

    assert day("'October 16 - 19, 2042', 'Bring a kite'.") == date(2042, 10, 16)
    assert day("OCTOBER 16 - 19, 2042 ALL NIGHT") == date(2042, 10, 16)
    assert day("October 16, 2042 - October 19, 2042, the mill. 'Come'") == date(2042, 10, 16)
    assert day("'Closes Oct 16, 2042, at noon'") is None  # the last day of something else
    assert day("'October 21 - 24, 2042'") is None  # not the entry's own date
    assert day("'October 16 - 19, 2042'", deadline="2042-09-11") is None
    other = item(cadence="Deadline evidence: October 16 - 19, 2042", deadline="2042-10-16")
    assert program_start({**other, "deadline_kind": "real"}, TODAY) is None


def test_the_days_of_the_year_before_the_one_in_the_title_are_another_cycle() -> None:
    this_year = {"description": "The 2042 meeting is on September 8-17, 2042 at the pier."}
    assert program_start(item(title="Tide Meeting 2043: awards", **this_year), TODAY) is None
    assert program_start(item(title="Tide Meeting 2042", **this_year), TODAY) == date(2042, 9, 8)
    ours = item(title="Tide Week (for the Class of 2047)", **this_year)
    assert program_start(ours, TODAY) == date(2042, 9, 8)
    assert program_start(item(title="Tide Season 2041-42", **this_year), TODAY) == date(2042, 9, 8)


def test_a_day_that_is_only_a_guess_or_before_the_deadline_is_none() -> None:
    guess = item(date_role="happens", deadline="2042-02-27", deadline_kind="unconfirmed")
    assert program_start(guess, TODAY) is None
    # "it closes on May 8" and "April 9-13": one of the two is about something else
    late = item(date_role="closes", deadline="2042-05-08", deadline_kind="real")
    assert program_start({**late, "description": "April 9-13, 2042"}, TODAY) is None
    assert program_start({**late, "description": "May 12-14, 2042"}, TODAY) == date(2042, 5, 12)


# -- the catalogue's own field, through the pipeline ----------------------------------------------


def entry(tmp_path: Path, line: str = "") -> Any:
    path = tmp_path / "opportunities.toml"
    path.write_text(ENTRY + line, encoding="utf-8")
    return load_catalogue(path)


def test_the_catalogue_states_the_day_and_a_wrong_one_is_named(tmp_path: Path) -> None:
    found = catalogue_items(entry(tmp_path, "starts = 2042-04-09\n"), TODAY)[0]
    assert found.starts == date(2042, 4, 9)
    assert catalogue_items(entry(tmp_path), TODAY)[0].starts is None
    for wrong in ('"spring"', "2042-04-09T10:00:00"):
        bad = entry(tmp_path, f"starts = {wrong}\n")
        assert bad.entries == ()
        assert bad.problems[0].line() == "kite-forum: starts must be a date (YYYY-MM-DD)"


def test_the_day_is_kept_refreshed_and_merged(tmp_path: Path) -> None:
    plain = catalogue_items(entry(tmp_path), TODAY)[0]
    dated = replace(plain, starts=date(2042, 4, 9))
    assert refresh_entry(plain, dated).starts == dated.starts
    assert refresh_entry(dated, plain).starts is None  # taken out of the file again
    assert _merge_pair(plain, dated, TODAY).starts == dated.starts
    save_state(tmp_path / "state.json", [dated])
    assert load_state(tmp_path / "state.json", today=TODAY, warnings=[])[0].starts == dated.starts


def test_the_page_gets_the_day_that_is_known() -> None:
    def made(title: str, description: str, starts: date | None = None) -> Any:
        base = program(title, OppType.EVENT, deadline_kind=DeadlineKind.NONE)
        return replace(base, description=description, starts=starts)

    programs = [
        made("Said", "The pier, September 12-19, 2042"),
        made("Given", "The pier, September 12-19, 2042", date(2042, 9, 10)),
        made("Unknown", "The pier, in summer"),
    ]
    got = build_payload(programs, coverage=[], failed=[], needs_check=[], warnings=[], now=NOW)
    days = {i["title"]: i["starts"] for i in json.loads(json.dumps(got))["items"]}
    assert days == {"Said": "2042-09-12", "Given": "2042-09-10", "Unknown": None}
