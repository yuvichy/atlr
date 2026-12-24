"""What the app announces (``atelier.reminders``): what is the user's own, with its date, and the
one summary of what else is closing."""

import http.client
import json
import plistlib
import threading
import urllib.request
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from atelier import reminders
from atelier.reminders import closing, login_gone, own, things
from atelier.server import AtelierServer, TrackingStore, make_server

NOW = datetime(2027, 1, 4, 18, 0, tzinfo=UTC)


def program(id_: str = "p", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": id_,
        "title": f"Program {id_}",
        "type": "funding",
        "status": "active",
        "deadline": "2027-01-10",
        "deadline_kind": "real",
        "worth": {"show": True, "rule": {"show": True, "tool": False}},
    }
    return {**base, **fields}


def state(marks: Mapping[str, Any], **more: Any) -> dict[str, Any]:
    return {"version": 2, "items": dict(marks), "manual": [], **more}


def said(
    items: list[dict[str, Any]], marks: Mapping[str, Any], now: datetime = NOW, **more: Any
) -> list[tuple[str, str, str]]:
    found = own(things(items, state(marks, **more), now), now)
    return [(r["id"], r["day"], r["section"]) for r in found]


def also(items: list[dict[str, Any]], marks: Mapping[str, Any], now: datetime = NOW) -> list[str]:
    return [r["id"] for r in closing(things(items, state(marks), now), now)]


# ---- a notice of its own ------------------------------------------------------------------------


def test_only_what_is_yours_has_a_notice_of_its_own() -> None:
    items = [
        program("star"),
        program("chosen", application=True, stage="not started"),
        program("begun"),
        program("pick", rec_level="red"),
        # as the data are: the day its page was checked, or that nobody did; never a recommendation
        program("checked", verified="2026-12-21"),
        program("unchecked", verified="unverified"),
        program("talk", type="event"),
        program("prof", type="lab"),
        program("none", deadline=None, deadline_kind="none"),
        program("rolling", deadline_kind="placeholder"),
        program("junk", deadline="2027-13-40"),
        {"title": "no id"},
    ]
    marks = {
        "star": {"star": True},
        "begun": {"app": "planning"},
        "rolling": {"star": True},
        "junk": {"star": True},
    }
    assert said(items, {**marks, "none": {"star": True}}) == [
        ("begun", "2027-01-10", "Applications"),
        ("chosen", "2027-01-10", "Applications"),
        ("star", "2027-01-10", "To do"),
    ]


@pytest.mark.parametrize(
    ("deadline", "yours", "day", "section"),
    [
        (None, "2027-01-08", "2027-01-08", "To do"),
        ("2027-01-31", "2027-01-08", "2027-01-08", "To do · your own date"),  # a refresh found it
        ("2027-01-31", "2027-01-02", "2027-01-31", "To do"),  # yours is over: the program's stands
        (
            "2027-01-02",
            "2027-01-08",
            "2027-01-08",
            "To do · your own date",
        ),  # and the other way round
        ("2027-01-07", "2027-01-08", "2027-01-07", "To do"),
        ("2027-01-08", "2027-01-08", "2027-01-08", "To do"),
    ],
)
def test_the_earlier_of_the_programs_date_and_yours_that_is_ahead(
    deadline: str | None, yours: str, day: str, section: str
) -> None:
    """A date the user set was dropped when a refresh found another."""
    items = [program(deadline=deadline, status="past" if deadline == "2027-01-02" else "active")]
    assert said(items, {"p": {"star": True, "due": yours}}) == [("p", day, section)]


def test_every_date_that_is_coming_is_there_for_the_days_the_app_is_closed() -> None:
    """The user's own, the program's and its later rounds, soonest first: the app gives macOS the
    notices of 30 days, also for what comes after the next date."""
    rounds = [
        {"day": "2027-01-02", "word": "first", "at": None},
        {"day": "2027-01-10", "word": "second", "at": "2027-01-10T17:00:00-06:00"},
        {"day": "2027-01-14", "word": "third", "at": None},
        {"day": "2027-02-14", "word": "fourth", "at": None},
    ]
    items = [program(deadline="2027-01-02", rounds=rounds)]
    (row,) = own(things(items, state({"p": {"star": True, "due": "2027-01-05"}}), NOW), NOW)
    own_date = "To do · your own date"
    assert row["dates"] == [
        {"day": "2027-01-05", "at": None, "section": own_date},
        {"day": "2027-01-10", "at": "2027-01-10T17:00:00-06:00", "section": "To do"},
        {"day": "2027-01-14", "at": None, "section": "To do"},
        {"day": "2027-02-14", "at": None, "section": "To do"},
    ]
    assert (row["day"], row["section"]) == ("2027-01-05", own_date)
    # two on one day are one
    (row,) = own(things(items, state({"p": {"star": True, "due": "2027-01-14"}}), NOW), NOW)
    assert [d["day"] for d in row["dates"]] == ["2027-01-10", "2027-01-14", "2027-02-14"]


def test_what_was_over_a_few_days_ago_is_there_when_it_is_asked_for() -> None:
    """The app says "was due yesterday" when the Mac was off on the day."""
    items = [program(deadline="2027-01-03"), program("old", deadline="2026-12-20")]
    marks = {"p": {"star": True}, "old": {"star": True}}
    found = things(items, state(marks), NOW)
    assert own(found, NOW) == []
    (row,) = own(found, NOW, back=timedelta(days=7))
    assert (row["id"], [d["day"] for d in row["dates"]]) == ("p", ["2027-01-03"])
    assert (
        own(
            things(items, state({"p": {"done": True, "star": True}}), NOW),
            NOW,
            back=timedelta(days=7),
        )
        == []
    )


def test_what_the_user_added_says_so() -> None:
    manual = [{"id": "manual:a", "title": "Camp", "kind": "other", "url": ""}]
    st = state({"manual:a": {"due": "2027-01-08"}, "p": {"star": True}}, manual=manual)
    assert {r["id"]: r["added"] for r in own(things([program()], st, NOW), NOW)} == {
        "manual:a": True,
        "p": False,
    }


def test_both_dates_over_is_nothing_to_announce() -> None:
    items = [program(deadline="2027-01-02")]
    assert said(items, {"p": {"star": True, "due": "2027-01-03"}}) == []


def test_your_date_outlives_the_program() -> None:
    """The program left the list: its name is what the last refresh knew of it."""
    marks = {
        "gone": {"due": "2027-01-08"},
        "lost": {"due": "2027-01-09"},
        "off": {"due": "2027-01-09", "nfm": True},
        "kit:k": {"due": "2027-01-09"},
        "manual:deleted": {"due": "2027-01-09"},
        "star": {"star": True},
    }
    names = {"gone": {"name": "Old prize", "kind": "program"}, "off": {"name": "Off"}, "star": {}}
    found = own(things([program()], state(marks), NOW, names=names), NOW)
    assert [(r["title"], r["day"], r["open"]) for r in found] == [
        ("Old prize", "2027-01-08", "status"),
        ("A program that is no longer listed", "2027-01-09", "status"),
    ]


def test_an_entry_you_added_is_announced_on_its_date() -> None:
    manual = [
        {"id": "manual:a", "title": "Camp", "kind": "other", "url": "https://camp.example.edu"},
        {"id": "manual:b", "title": "No date", "kind": "other", "url": ""},
        {"id": "manual:k", "title": "Kim", "kind": "person", "url": ""},
    ]
    due = {"star": True, "due": "2027-01-08"}
    marks = {"manual:a": due, "manual:b": {"star": True}, "manual:k": due}
    assert said([], marks, manual=manual) == [("manual:a", "2027-01-08", "To do")]


def test_a_date_you_set_needs_no_star() -> None:
    """The page saves an entry of a program without one: it was neither announced nor in the calendar."""
    due = {"due": "2027-01-08"}
    entry = [{"id": "manual:a", "title": "Fellowship", "kind": "position", "url": ""}]
    items = [program("none", deadline=None, deadline_kind="none"), program("dated")]
    assert said(items, {"manual:a": due, "none": due, "dated": due}, manual=entry) == [
        ("dated", "2027-01-08", "To do · your own date"),
        ("manual:a", "2027-01-08", "To do"),
        ("none", "2027-01-08", "To do"),
    ]
    assert also(items, {"dated": due}) == []


@pytest.mark.parametrize(
    "mark",
    [{"done": True}, {"nfm": True}, {"app": "applied"}, {"app": "interview"}, {"app": "decision"}],
)
def test_nothing_that_is_finished_is_announced(mark: dict[str, Any]) -> None:
    assert said([program(application=True)], {"p": {"star": True, **mark}}) == []


def test_the_datas_own_stage_and_dismissal_count() -> None:
    assert said([program(application=True, stage="submitted")], {}) == []
    assert said([program(application=True, stage="submitted")], {"p": {"app": "planning"}}) != []
    assert said([program(status="dismissed")], {"p": {"star": True}}) == []


def test_the_soonest_first_with_the_moment_it_closes_and_what_it_opens() -> None:
    at = {"deadline_at": "2027-01-09T23:59:00-12:00"}
    items = [program("b"), program("a"), program("x y", deadline="2027-01-09", assessment=at)]
    marks = {i["id"]: {"star": True} for i in items}
    first, *rest = own(things(items, state(marks), NOW), NOW)
    assert (first["id"], first["day"], first["at"]) == ("x y", "2027-01-09", at["deadline_at"])
    assert first["open"] == "item=x%20y" and first["title"] == "Program x y"
    assert [r["id"] for r in rest] == ["a", "b"] and rest[0]["at"] is None


def test_a_time_read_for_another_date_says_nothing() -> None:
    items = [program(assessment={"deadline_at": "2027-01-05T08:00:00+00:00"})]
    (found,) = own(things(items, state({"p": {"star": True}}), NOW), NOW)
    assert found["at"] is None


def test_what_is_over_is_not_announced_and_the_moment_decides() -> None:
    aoe = {"assessment": {"deadline_at": "2027-01-10T23:59:00-12:00"}}
    late = datetime(2027, 1, 11, 6, 0, tzinfo=UTC)  # after midnight here, still open
    marks = {"p": {"star": True}}
    assert said([program(**aoe)], marks, late) != []
    # a refresh in those hours calls it past by the day alone
    assert said([program(status="past", **aoe)], marks, late) != []
    assert said([program(**aoe)], marks, datetime(2027, 1, 11, 12, 0, tzinfo=UTC)) == []
    assert said([program(deadline="2027-01-03")], marks) == []


def test_a_closed_round_gives_way_to_the_next() -> None:
    rounds = [
        {"day": "2027-01-02", "word": "first", "at": None},
        {"day": "2027-01-21", "word": "second", "at": "2027-01-21T23:59:00-12:00"},
    ]
    items = [program(deadline="2027-01-02", status="past", rounds=rounds)]
    assert said(items, {"p": {"star": True}}) == [("p", "2027-01-21", "To do")]
    last = [program(deadline="2027-01-02", rounds=rounds[:1])]
    assert said(last, {"p": {"star": True}}) == []  # that was the last one


def test_what_was_announced_under_another_id_is_known() -> None:
    """The app never says a step twice: an old id, a copy's id, and the program a copy that is
    listed on its own again was folded into."""
    items = [program("p", former_ids=["old"], merged_ids=["copy"]), program("back")]
    marks = {"p": {"star": True, "moved_from": ["back"]}}
    was = {r["id"]: r["was"] for r in own(things(items, state(marks), NOW), NOW)}
    assert was == {"p": ["old", "copy"], "back": ["p", "old", "copy"]}


# ---- a grant that could pay the trip to one of yours ----------------------------------------------


def granted(id_: str = "a", grant: Any = None, **fields: Any) -> dict[str, Any]:
    fund = {"name": "Kite Fund", "url": "https://kites.example.edu/", "amount": "up to $275"}
    worth = {**program()["worth"], "grant": {**fund, "by": "2027-01-09", **(grant or {})}}
    none = {"deadline": None, "deadline_kind": "none"}
    return program(id_, **{**none, "title": "KelpHack 2027", "worth": worth, **fields})


def test_a_grant_is_a_thing_of_yours_beside_its_program() -> None:
    item = granted(
        former_ids=["old"], merged_ids=["copy"], deadline="2027-01-12", deadline_kind="real"
    )
    (grant, itself) = own(things([item], state({"a": {"star": True}}), NOW), NOW)
    said_by = {"day": "2027-01-09", "at": None, "section": "apply by Jan 9, up to $275"}
    assert grant == {
        "id": "grant:a",
        "title": "Grant for KelpHack 2027",
        "dates": [said_by],
        **said_by,
        "open": "item=grant:a",
        "was": ["grant:old", "grant:copy"],
        "added": False,
    }
    assert itself["id"] == "a" and itself["dates"][0]["day"] == "2027-01-12"
    (row,) = own(things([granted(grant={"amount": None})], state({"a": {"star": True}}), NOW), NOW)
    assert row["section"] == "apply by Jan 9"


@pytest.mark.parametrize(
    ("item", "marks", "announced"),
    [
        ({}, {"a": {"star": True}}, True),
        ({}, {"old": {"star": True}}, True),
        ({}, {"a": {"due": "2027-01-06"}}, True),
        ({"application": True}, {}, True),
        ({}, {"a": {"app": "planning"}}, True),
        # most grants ask for the acceptance: being done with the program does not end it
        ({}, {"a": {"app": "applied"}}, True),
        ({}, {"a": {"app": "decision"}}, True),
        ({}, {"a": {"star": True, "done": True}}, True),
        # nobody chose it, or you are not doing it
        ({}, {}, False),
        ({"rec_level": "red"}, {}, False),
        ({}, {"a": {"star": True, "nfm": True}}, False),
        ({"status": "dismissed"}, {"a": {"star": True}}, False),
        # its own marks, under any id the program had
        ({}, {"a": {"star": True}, "grant:a": {"done": True}}, False),
        ({}, {"a": {"star": True}, "grant:old": {"nfm": True}}, False),
        ({}, {"a": {"star": True}, "grant:copy": {"nfm": True}}, False),
        ({}, {"a": {"star": True}, "grant:a": {"done": False}}, True),
        # no real day, or nothing to apply for
        ({"grant": {"by": None, "by_why": "10 days before it starts"}}, {"a": {"star": True}}, False),
        ({"grant": {"by": "soon"}}, {"a": {"star": True}}, False),
        ({"grant": {"automatic": True}}, {"a": {"star": True}}, False),
        ({"grant": {"by": "2026-12-20"}}, {"a": {"star": True}}, False),
        ({"worth": {"grant": "x"}}, {"a": {"star": True}}, False),
        ({"worth": None}, {"a": {"star": True}}, False),
    ],
)  # fmt: skip
def test_which_grants_are_announced(
    item: dict[str, Any], marks: dict[str, Any], announced: bool
) -> None:
    one = granted(former_ids=["old"], merged_ids=["copy"], **item)
    got = [i for i, _, _ in said([one], marks) if i.startswith("grant:")]
    assert got == (["grant:a"] if announced else [])


def test_a_grant_of_a_kit_and_its_marks() -> None:
    kit = {"slug": "kelp", "name": "kelp.md", "title": "Kelp", "deadline": "2027-01-08"}
    item = granted(kit="kelp.md")
    for marks, announced in (
        ({}, True),
        ({"kit:kelp": {"done": True}}, True),
        ({"kit:kelp": {"nfm": True}}, False),
    ):
        found = own(things([item], state(marks), NOW, kits=[kit]), NOW)
        assert ("grant:a" in {r["id"] for r in found}) is announced


def test_a_grant_is_never_in_the_summary() -> None:
    marks: dict[str, Any] = {}
    item = granted(deadline="2027-01-08", deadline_kind="real")
    assert also([item], marks) == ["a"]
    marks["a"] = {"star": True}
    assert also([item], marks) == []


def test_a_grant_mark_whose_program_is_gone_is_no_program() -> None:
    assert said([], {"grant:gone": {"done": True, "due": "2027-01-08"}}) == []


# ---- applications and their kits ----------------------------------------------------------------


def kit(slug: str, due: str | None = None, **fields: Any) -> dict[str, Any]:
    """A kit as ``apply_kits.list_kits`` gives it; ``due``: its own exact "Due:" line."""
    day = slug[:10] if slug[:4].isdigit() else None
    base = {"slug": slug, "name": f"{slug}.md", "title": f"Kit {slug}", "deadline": day}
    end = f"{day}T23:59:00-06:00" if day else None
    return {**base, "due": due or end, "due_exact": due is not None, "form_url": None, **fields}


def with_kits(
    items: list[dict[str, Any]], kits: list[dict[str, Any]], marks: Mapping[str, Any]
) -> list[tuple[str, str, str | None]]:
    found = own(things(items, state(marks), NOW, kits=kits), NOW)
    return [(r["id"], r["day"], r["at"]) for r in found]


@pytest.mark.parametrize(
    ("deadline", "stated", "slug", "due", "want"),
    [
        # the program has no date: the kit's
        (None, None, "2027-01-12-k", "2027-01-12T20:00:00-06:00", ("2027-01-12", "2027-01-12T20:00:00-06:00")),
        (None, None, "2027-01-12-k", None, ("2027-01-12", None)),
        # the hour stands only in the kit
        ("2027-01-10", None, "2027-01-10-k", "2027-01-10T08:00:00-06:00", ("2027-01-10", "2027-01-10T08:00:00-06:00")),
        # they disagree by a day: the earlier one, whichever says it
        ("2027-01-10", None, "2027-01-09-k", "2027-01-09T21:00:00-06:00", ("2027-01-09", "2027-01-09T21:00:00-06:00")),
        ("2027-01-10", None, "2027-01-11-k", "2027-01-11T21:00:00-06:00", ("2027-01-10", None)),
        ("2027-01-10", None, "2027-01-11-k", None, ("2027-01-10", None)),
        ("2027-01-10", "2027-01-10T12:00:00-06:00", "2027-01-10-k", "2027-01-10T23:00:00-06:00", ("2027-01-10", "2027-01-10T12:00:00-06:00")),
        # a kit for another round says nothing about this one
        ("2027-01-31", None, "2027-01-08-k", "2027-01-08T23:59:00+00:00", ("2027-01-31", None)),
    ],
)  # fmt: skip
def test_the_kits_date_and_hour_count_as_on_the_page(
    deadline: str | None,
    stated: str | None,
    slug: str,
    due: str | None,
    want: tuple[str, str | None],
) -> None:
    kind = "real" if deadline else "none"
    read = {"deadline_at": stated}
    item = program(deadline=deadline, deadline_kind=kind, assessment=read, kit=f"{slug}.md")
    assert with_kits([item], [kit(slug, due)], {}) == [("p", *want)]


def test_a_kit_makes_it_an_application_and_its_tick_means_it_went_in() -> None:
    item, one = program(kit="k.md"), [kit("k")]
    assert with_kits([item], one, {}) != []
    assert with_kits([item], [], {}) == []  # the file is gone, and nothing else makes it yours
    assert with_kits([item], one, {"kit:k": {"done": True}}) == []
    assert with_kits([item], one, {"kit:k": {"nfm": True}}) == []
    assert with_kits([item], one, {"p": {"app": "applied"}}) == []


def test_a_kit_of_no_program_is_announced_by_itself() -> None:
    marks: dict[str, Any] = {}
    kits = [kit("2027-01-12-tern-writing-camp"), kit("undated"), kit("2027-01-02-over-one")]
    (found,) = own(things([], state(marks), NOW, kits=kits), NOW)
    assert (found["id"], found["title"]) == (
        "kit:2027-01-12-tern-writing-camp",
        "Kit 2027-01-12-tern-writing-camp",
    )
    assert (found["section"], found["open"]) == ("Applications", "applications")
    marks["kit:2027-01-12-tern-writing-camp"] = {"done": True}
    assert own(things([], state(marks), NOW, kits=kits), NOW) == []


@pytest.mark.parametrize(
    ("slug", "title", "fields", "found"),
    [
        ("2027-01-12-tern-writing-camp", "Tern: Writing Camp 2027", {}, True),
        ("2027-01-12-qlab-fellows", "Q Lab research fellows", {}, True),  # two words written as one
        ("2027-01-12-ternwriting-camp", "Camp", {"source_urls": ["https://ternwriting.example.edu/c"]}, True),
        ("2027-01-12-summer-research", "Summer research at Tern", {}, False),  # names no one program
        ("2027-01-12-tern", "Tern camp", {}, False),
        # all but one word, and due on the kit's own day or on the site of its form
        ("2027-01-12-tern-writing-intensive", "Tern writing days", {"deadline": "2027-01-12"}, True),
        ("2027-01-12-tern-writing-intensive", "Tern writing days", {"apply_url": "https://form.example.edu/a"}, True),
        ("2027-01-12-tern-writing-intensive", "Tern writing days", {}, False),
    ],
)  # fmt: skip
def test_a_kit_that_names_no_program_is_known_by_its_slug(
    slug: str, title: str, fields: dict[str, Any], found: bool
) -> None:
    """Else a submitted program came back under its kit's name."""
    item = program(title=title, **fields)
    kits = [kit(slug, form_url="https://form.example.edu/x")]
    marks = {"p": {"app": "applied"}}
    assert (with_kits([item], kits, marks) == []) is found


def test_of_two_programs_that_fit_the_slug_the_one_on_its_day_or_its_site() -> None:
    a = program("a", title="Tern Summer Writing Camp, London", deadline="2027-01-12")
    b = program("b", title="Tern Summer Writing Camp, New York", deadline="2027-01-31")
    kits = [kit("2027-01-12-tern-writing-camp")]
    assert [r[0] for r in with_kits([a, b], kits, {})] == ["a"]
    on_site = {**b, "source_urls": ["https://camp.tern.example.edu/x"]}
    far = [kit("2027-02-20-tern-writing-camp")]
    assert [r[0] for r in with_kits([a, on_site], far, {})] == ["b"]
    assert [r[0] for r in with_kits([a, b], far, {})] == ["kit:2027-02-20-tern-writing-camp"]
    # one that its data name is taken already
    named = {**a, "kit": "other.md"}
    assert [r[0] for r in with_kits([named, b], [*kits, kit("other")], {})] == ["a", "b"]


# ---- the one summary ----------------------------------------------------------------------------


def test_the_summary_is_what_closes_this_week_and_is_not_yours() -> None:
    hidden = {"show": False, "rule": {"show": False, "tool": False}}
    items = [
        program("a"),
        program("later", deadline="2027-01-12"),
        program("starred"),
        program("sent"),
        program("off"),
        program("done"),
        program("past", deadline="2027-01-03"),
        program("cli", status="dismissed"),
        program("under", worth=hidden),
        program("tool", worth={"show": False, "rule": {"show": False, "tool": True}}),
        program("closed", open_status="closed"),
        program("happens", type="event", date_role="happens"),
        program("seminar", type="event", opp_type="seminar"),
        program("named", type="event", title="A lecture on terns"),
        program("found", type="event", opp_type="other", origin="ai"),
        program("prof", type="lab"),
        program("open", deadline="2027-01-05", open_status="closed", deadline_kind="unconfirmed"),
        program("rolling", deadline="2027-01-06", open_status="rolling"),
    ]
    marks = {
        "starred": {"star": True},
        "sent": {"app": "applied"},
        "off": {"nfm": True},
        "done": {"done": True},
    }
    assert also(items, marks) == ["open", "rolling", "a"]


def test_your_word_on_worth_wins_over_the_rules_in_the_summary() -> None:
    hidden = {"show": False, "rule": {"show": False, "tool": False}}
    items = [program("a"), program("b", worth=hidden), program("c", worth=hidden), program("d")]
    marks = {
        "a": {"worth": "hide", "worth_at": "2027-01-01T10:00:00.000Z"},
        "b": {"worth": "show", "worth_at": "2027-01-01T10:00:00.000Z"},
        "c": {"mine_fit": 5},  # rated high: the page lists it
    }
    assert also(items, marks) == ["b", "c", "d"]


def test_before_anything_was_judged_only_the_picks_are_in_the_summary() -> None:
    items = [program("a", worth=None), program("b", worth=None, rec_level="yellow")]
    assert also([*items, program("c", worth=None, rec_level="none")], {}) == ["b"]


def test_an_event_that_repeats_is_there_once_and_not_after_you_dismissed_a_date() -> None:
    dates = [
        program("s1", type="event", series="e" * 16, deadline="2027-01-06"),
        program("s2", type="event", series="e" * 16, deadline="2027-01-08"),
    ]
    assert also(dates, {}) == ["s1"]
    assert also(dates, {"s0": {"nfm": True, "series": "e" * 16}}) == []
    assert also(dates, {"s1": {"nfm": True}}) == []
    word = {"worth": "hide", "worth_at": "2027-01-01T10:00:00.000Z", "series": "e" * 16}
    assert also(dates, {"s0": word}) == []


def test_the_week_is_the_pages_a_deadline_at_night_belongs_to_the_evening() -> None:
    local = datetime(2027, 1, 4, 12, 0).astimezone()
    night = datetime(2027, 1, 12, 5, 59).astimezone().isoformat()
    items = [program("n", deadline="2027-01-12", assessment={"deadline_at": night})]
    assert also(items, {}, local) == ["n"]
    evening = datetime(2027, 1, 12, 6, 0).astimezone().isoformat()
    items = [program("n", deadline="2027-01-12", assessment={"deadline_at": evening})]
    assert also(items, {}, local) == []


def test_a_name_that_says_nothing_has_its_organisation_in_front() -> None:
    rows = closing(things([program(title="Fellowship", organisation="Tern")], None, NOW), NOW)
    assert [r["title"] for r in rows] == ["Tern: Fellowship"]


# ---- the route the app asks ---------------------------------------------------------------------


@pytest.fixture
def served(tmp_path: Path) -> Iterator[AtelierServer]:
    site = tmp_path / "site"
    site.mkdir()
    items = [
        program("mine", title="Mine"),
        program("other", title="Other"),
        program("prof", type="lab"),
    ]
    (site / "data.json").write_text(json.dumps({"items": items}), encoding="utf-8")
    store = TrackingStore(
        tmp_path / "local" / "tracking.json",
        backups=tmp_path / "local" / "b",
        clock=lambda: NOW.astimezone().replace(tzinfo=None),
    )
    store.write(state({"mine": {"star": True}}))
    srv = make_server(site, store, port=0, clock=lambda: NOW)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def call(
    srv: AtelierServer, method: str = "GET", body: object = None, **headers: str
) -> tuple[int, Any]:
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    sent = {"Content-Type": "application/json", **headers} if body is not None else dict(headers)
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    try:
        conn.request(method, "/api/reminders", raw if body is not None else None, sent)
        reply = conn.getresponse()
        text = reply.read()
    finally:
        conn.close()
    is_json = (reply.getheader("Content-Type") or "").startswith("application/json")
    return reply.status, json.loads(text) if is_json else text


def test_the_app_gets_both_lists_and_the_setting(served: AtelierServer) -> None:
    status, got = call(served)
    assert status == 200
    assert [r["title"] for r in got["own"]] == ["Mine"]
    assert [r["title"] for r in got["closing"]] == ["Other"]
    assert (got["summary"], got["login"]) == ("daily", True)
    assert call(served, Origin="https://evil.example")[0] == 403


def test_the_setting_and_what_macos_allows_are_kept(served: AtelierServer) -> None:
    assert call(served, "PUT", {"summary": "weekly"})[0] == 204
    assert call(served, "PUT", {"permission": "denied"})[0] == 204
    assert call(served)[1]["summary"] == "weekly"
    kept = json.loads((served.store.path.parent / "reminders.json").read_text())
    assert kept == {"summary": "weekly", "permission": "denied", "login": "on"}
    assert call(served, "PUT", {"login": "off"})[0] == 204
    assert call(served)[1]["login"] is False
    port = served.server_address[1]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as reply:
        said = json.loads(reply.read())["reminders"]
    assert (said["summary"], said["permission"]) == ("weekly", "denied")


@pytest.mark.parametrize(
    ("body", "headers", "status"),
    [
        ({"summary": "hourly"}, {}, 400),
        ({"permission": "maybe"}, {}, 400),
        ({"login": True}, {}, 400),
        ({"other": 1}, {}, 400),
        ({}, {}, 400),
        ([], {}, 400),
        (b"{", {}, 400),
        ({"summary": "off"}, {"Origin": "https://evil.example"}, 403),
        ({"summary": "off"}, {"Content-Type": "text/plain"}, 415),
        ({"summary": "x" * 5000}, {}, 413),
    ],
)
def test_nothing_else_is_kept(
    served: AtelierServer, body: object, headers: dict[str, str], status: int
) -> None:
    assert call(served, "PUT", body, **headers)[0] == status
    assert call(served)[1]["summary"] == "daily"


def test_a_damaged_settings_file_is_the_default(served: AtelierServer) -> None:
    file = served.store.path.parent / "reminders.json"
    for text in ("{", "[]", '{"summary": 5, "permission": "x"}'):
        file.write_text(text)
        assert call(served)[1]["summary"] == "daily"
    file.unlink()
    file.mkdir()  # cannot be written: said, not lost silently
    assert call(served, "PUT", {"summary": "off"})[0] == 500


# ---- damaged files ------------------------------------------------------------------------------


def test_a_damaged_list_of_programs_gives_way_to_the_last_good_one(served: AtelierServer) -> None:
    before = call(served)[1]
    data = served.site_dir / "data.json"
    whole = data.read_text()
    for text in (whole[:60], "[]", '{"items": 5}', '{"items": []}'):
        data.write_text(text)
        status, got = call(served)
        assert (status, got["own"], got["closing"]) == (200, before["own"], before["closing"])
        assert got["notice"].startswith("The list of programs could not be read.")
    port = served.server_address[1]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/calendar.ics") as reply:
        assert b"SUMMARY:Mine deadline" in reply.read()
    data.unlink()  # also when it is gone
    assert call(served)[1]["own"] == before["own"]
    data.write_text(whole)
    assert call(served)[1]["notice"] == ""


def test_with_no_good_list_ever_the_app_is_told_nothing(served: AtelierServer) -> None:
    (served.site_dir / "data.json").write_text("{")
    assert call(served)[0] == 500
    assert "nothing is announced" in served.programs.notice()
    (served.site_dir / "data.json").unlink()
    assert call(served)[1]["own"] == []


def test_damaged_marks_do_not_bring_finished_things_back(served: AtelierServer) -> None:
    marks = {"mine": {"star": True}, "other": {"app": "applied"}}
    served.store.write(state(marks))
    before = call(served)[1]
    assert [r["id"] for r in before["own"]] == ["mine"] and before["closing"] == []
    served.store.path.write_bytes(served.store.path.read_bytes()[:50])
    got = call(served)[1]
    assert (got["own"], got["closing"]) == (before["own"], [])
    assert got["notice"].startswith("Your saved marks could not be read")
    port = served.server_address[1]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as reply:
        assert json.loads(reply.read())["reminders"]["notice"] == got["notice"]


def test_due_ends_with_its_day_or_at_its_moment() -> None:
    due = reminders.Due(date(2027, 1, 4))
    assert not due.over(datetime(2027, 1, 4, 23, 59).astimezone())
    assert due.over(datetime(2027, 1, 5, 0, 0).astimezone())
    assert reminders.Due(date(2027, 1, 4), NOW).over(NOW)


def test_the_login_job_of_an_app_that_is_gone(tmp_path: Path) -> None:
    agents = tmp_path / "Library/LaunchAgents"
    assert login_gone(None) == login_gone(agents) == ""
    agents.mkdir(parents=True)
    job, app = agents / "com.atelier.app.plist", tmp_path / "Applications/atlr.app"

    def said(*args: Any, label: str = "com.atelier.app") -> str:
        job.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": list(args)}))
        return login_gone(agents)

    assert said("/usr/bin/open", "-g", "-a", str(app), "--args") == "~/Applications/atlr.app"
    assert said("/usr/bin/open", "-a", "/gone/atlr.app") == "/gone/atlr.app"
    assert said("/usr/bin/open", "-a", str(app), label="other") == ""  # not ours
    assert said("/usr/bin/open", "-a") == said("/usr/bin/open") == said("-a", 5) == ""
    app.mkdir(parents=True)
    assert said("/usr/bin/open", "-a", str(app)) == ""
    job.write_text("no plist")
    assert login_gone(agents) == ""
