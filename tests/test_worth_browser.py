"""Opportunities, "show: worth it" (DESIGN.md 64): the choice in the toolbar, the line under the
list, the words and the button in the details, Settings, a repeating event, and that nothing
changes for somebody who never picks it.

Headless Chromium on the built site. The programs, their facts and the rules are invented; the
verdicts are the real ones (``atelier.worth``). The clock is pinned to Thu 17 Dec 2026, noon in
Chicago.
"""

import json
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, person, program
from test_redesign_browser import CONTRAST, HANGING
from v6_helpers import CLOCK, answer_locally, launch, msg, press, sel, serve_site, site_url, write

from atelier.models import DeadlineKind, Opportunity, OppType
from atelier.program_facts import clean_record
from atelier.series import series_id
from atelier.worth import WorthInput, parse_worth

pytestmark = pytest.mark.browser

V2_KEY = "atelier.status.v2"
UI_KEY = "atelier.ui.v1"
TERN = "Tern Harbor Hack"  # by a known organizer, with a prize
ESSAY = "Quill Essay Contest"  # a prize worth it
FERRY = "Ferry Town Conference"  # about an interest, far away, nobody says who pays the trip
TIDES = "Tides Research Weeks"  # about an interest
WREN = "Wren Night Build"  # small, online
OTTER = "Otter Code Jam"  # small, online; starred in ``marks``
MARSH = "Marsh Doctoral Prize"  # another level
THISTLE = "Thistle Summer School"  # another class year, back next year
PEBBLE = "Pebble Design Pack"  # a free tool
DRIFT = "Drift Sketching Evening"  # repeats on five days
LECTURE = "Lecture on Slate Roofs"  # a talk on nothing of yours: never in the list by itself
NOTES = "Bramble Open Call"  # no date, no strong reason

RULES = """
[me]
level = "undergraduate"
class_of = 2030
[places]
home = ["US"]
near = ["Springfield"]
[organizers]
known = ["Tern Guild"]
[numbers]
essay_prize = 500
big_event = 300
"""


def judged(form: str, **facts: Any) -> dict[str, Any]:
    """The facts of a program nobody has a strong reason for, with ``facts`` changed."""
    raw: dict[str, Any] = {
        "organizer": {"name": "Mill Club", "type": "student_club", "standing": "established"},
        "who": {"levels": ["undergraduate"], "years": None, "groups": []},
        "size": {"attending": 40},
        "place": {"online": True, "city": None, "region": None, "country": None},
        "trip": {"travel": "not_needed", "housing": "not_needed"},
        "pay": {"value": "unpaid"},
        "time": {"value": "short", "every_year": True},
        "form": {"value": form},
        "topic": {"words": "river mud", "subjects": ["environment"], "interests": []},
        "technical": {"value": "none"},
        "unusual": {"value": False},
    }
    raw.update(facts)
    return {"facts": clean_record({k: {**v, "source": "record"} for k, v in raw.items()})}


ABOUT_TIDES = {"words": "tides", "subjects": ["physics"], "interests": [{"name": "Tides", "how": "main"}]}  # fmt: skip
KNOWN = {"name": "Tern Guild", "type": "company", "standing": "established"}
FACTS = {
    TERN: judged("hackathon", organizer=KNOWN, prize={"usd": 5000, "words": "$5,000 first prize"}),
    ESSAY: judged("essay_contest", prize={"usd": 1000, "words": None}),
    FERRY: judged(
        "conference",
        topic=ABOUT_TIDES,
        place={"online": False, "city": "Lima", "country": "PE"},
        trip={"travel": "not_stated", "housing": "not_stated"},
    ),
    TIDES: judged("program", topic=ABOUT_TIDES),
    WREN: judged("hackathon", organizer={"name": "Wren Club", "standing": "little_known"}),
    OTTER: judged("hackathon", organizer={"name": "Otter Club", "standing": "little_known"}),
    MARSH: judged("grant", who={"levels": ["phd"]}),
    THISTLE: judged("program", who={"levels": ["undergraduate"], "years": [2, 3]}),
    PEBBLE: judged("free_tool"),
    DRIFT: judged("exhibition", topic=ABOUT_TIDES),
    LECTURE: judged("talk"),
    NOTES: judged("grant"),
}


def items() -> list[Opportunity]:
    def on(title: str, n: int, kind: OppType = OppType.EVENT, **kw: Any) -> Opportunity:
        day = TODAY + timedelta(days=n)
        return program(title, kind, deadline=day, deadline_kind=DeadlineKind.REAL, **kw)

    return [
        on(TERN, 3),
        on(WREN, 4),
        on(OTTER, 5),
        on(PEBBLE, 6),
        on(ESSAY, 20, OppType.FUNDING),
        on(MARSH, 21, OppType.FUNDING),
        on(THISTLE, 30, OppType.POSITION),
        on(FERRY, 40),
        on(TIDES, 50, OppType.POSITION),
        on(LECTURE, 9),
        *(
            replace(
                on(DRIFT, 8 + n),
                organisation="Drift House",
                opp_type="workshop",
                id=f"{n:016x}",
                source_urls=(f"https://drift.example.org/{n}",),
            )
            for n in range(5)
        ),
        program(NOTES, OppType.FUNDING),
        person("Ida Fernsby", "physics", 0.9),
    ]


def ids() -> dict[str, str]:
    return {i.title: i.id for i in items()}


def marks() -> dict[str, Any]:
    star = {"star": True, "star_at": "2026-12-10T10:00:00Z"}
    return {"version": 2, "items": {ids()[OTTER]: star}, "manual": []}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def sites(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """The same programs three times: the rules on, the rules off, and nothing judged at all."""
    root = tmp_path_factory.mktemp("worth")
    rules = parse_worth(tomllib.loads(RULES))
    facts = {ids()[title]: entry for title, entry in FACTS.items()}
    out = {}
    for name in ("on", "off", "none"):
        given = WorthInput(replace(rules, on=name == "on"), ("Tides",), facts)
        out[name] = write(root / name, items(), worth=None if name == "none" else given)
    return out


Opener = Callable[..., Any]


@pytest.fixture
def opener(browser: Any, sites: dict[str, Path]) -> Iterator[Opener]:
    opened: list[tuple[Any, list[str]]] = []

    def go(
        site: str = "on",
        *,
        hash_: str = "#deadlines",
        width: int = 1440,
        height: int = 900,
        scheme: str = "light",
        state: dict[str, Any] | None = None,
        prefs: dict[str, Any] | None = None,
    ) -> Any:
        context = browser.new_context(
            viewport={"width": width, "height": height},
            reduced_motion="reduce",
            color_scheme=scheme,
            timezone_id="America/Chicago",
        )
        context.route("**/*", answer_locally)
        serve_site(context, sites[site].parent)
        for key, value in (
            (V2_KEY, json.dumps(state if state is not None else marks())),
            (UI_KEY, json.dumps(prefs or {})),
            ("atelier.notice.x-stars.v1", "seen"),
            ("atelier.notice.keys.v2", "seen"),
        ):
            context.add_init_script(
                f"localStorage.getItem({key!r}) || localStorage.setItem({key!r}, {json.dumps(value)})"
            )
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.clock.set_fixed_time(CLOCK)
        page.goto(site_url(context, sites[site].as_uri()) + hash_)
        page.wait_for_selector(".panel:not([hidden]) tr[data-nav]")
        opened.append((context, errors))
        return page

    yield go
    for context, errors in opened:
        assert errors == []
        context.close()


def titles(page: Any) -> list[str]:
    """What stands in the complete table and its folds, in order (the Starred copies left out)."""
    out: list[str] = page.eval_on_selector_all(
        "#panel-deadlines tr[data-nav]:not(.starred-copy):not(.fold-row) td.program",
        "tds => tds.map((t) => (t.querySelector('.pt') || t).textContent)",
    )
    return out


def lines(page: Any) -> list[str]:
    """The fold lines, without what Enter does."""
    out: list[str] = page.eval_on_selector_all(
        "#panel-deadlines tr.fold-row .fold-label", "ns => ns.map((n) => n.textContent)"
    )
    return out


def words(page: Any, title: str) -> str:
    """The small words on a row after its title that are really on screen."""
    said: str = page.evaluate(
        """(t) => {
          for (const td of document.querySelectorAll('#panel-deadlines tr:not(.starred-copy) td.program')) {
            const pt = td.querySelector('.pt');
            if (!pt || pt.textContent !== t) continue;
            const box = td.getBoundingClientRect();
            return [...td.querySelectorAll('.pp, .pl, .ps')]
              .filter((n) => n.getBoundingClientRect().bottom <= box.bottom + 1)
              .map((n) => n.textContent.replace(/^ · /, '')).join(' · ');
          }
          return ''; }""",
        title,
    )
    return said


def stand_on(page: Any, title: str) -> None:
    page.evaluate(
        """(id) => document.querySelector(`#panel-deadlines tr[data-key="${id}"] .stop[data-key="notes"],
             #panel-deadlines tr[data-key="${id}"] td.program`).click()""",
        ids()[title],
    )
    press(page, "Escape")
    assert sel(page)["key"] == ids()[title]


def choose(page: Any, name: str) -> None:
    page.click("#worth")
    page.locator("#menu .opt", has_text=name).click()


def part(page: Any) -> list[str]:
    """The lines of the details' "worth it" part."""
    out: list[str] = page.eval_on_selector_all(
        "#detail .d-worth > p", "ps => ps.map((p) => p.textContent)"
    )
    return out


def saved(page: Any, title: str) -> dict[str, Any]:
    state = json.loads(page.evaluate(f"localStorage.getItem({V2_KEY!r})"))
    record: dict[str, Any] = state["items"].get(ids()[title], {})
    return record


LINE = "4 not worth it by your rules"
TOOLS = "1 free tool or discount"
KEPT = [TERN, OTTER, DRIFT, ESSAY, FERRY, TIDES]

# -- 1: the choice ---------------------------------------------------------------------------------


def test_the_list_opens_as_the_rules_say_and_the_choice_is_kept(opener: Opener) -> None:
    page = opener("on")
    assert page.locator("#worth").inner_text() == "show: worth it ▾"
    page = opener("off")
    assert page.locator("#worth").inner_text() == "show: everything ▾"
    page.click("#worth")
    assert page.locator("#menu .opt").all_inner_texts() == ["everything 15", "worth it 6"]
    press(page, "ArrowDown", "Enter")
    assert page.locator("#worth").inner_text() == "show: worth it ▾"
    assert page.evaluate("document.activeElement.id") == "worth"
    assert sorted(titles(page)) == sorted(KEPT)
    page.reload()
    page.wait_for_selector(".panel:not([hidden]) tr[data-nav]")
    assert page.locator("#worth").inner_text() == "show: worth it ▾"


def test_undo_takes_the_choice_back(opener: Opener) -> None:
    page = opener("off")
    before = titles(page)
    choose(page, "worth it")
    assert titles(page) != before
    press(page, "ControlOrMeta+z")
    assert titles(page) == before and page.locator("#worth").inner_text() == "show: everything ▾"
    press(page, "ControlOrMeta+Shift+z")
    assert page.locator("#worth").inner_text() == "show: worth it ▾"


def test_the_header_says_what_the_list_leaves_out(opener: Opener) -> None:
    page = opener("on")
    assert "4 under the line" in page.locator("#lens-strip").inner_text()
    choose(page, "everything")
    assert "under the line" not in page.locator("#lens-strip").inner_text()


def test_the_list_and_what_is_offered_first_agree(opener: Opener) -> None:
    """Neither the band nor the sidebar names what the list has put under its line."""
    page = opener("on")
    due = page.locator("#due-list").inner_text()
    assert WREN not in due and TERN in due
    assert WREN not in page.locator("#lens-strip").inner_text()
    choose(page, "everything")
    assert WREN in page.locator("#due-list").inner_text()


# -- 2: the line -----------------------------------------------------------------------------------


def test_one_line_holds_the_rest_and_opens_in_place_by_reason(opener: Opener) -> None:
    page = opener("on")
    assert sorted(titles(page)) == sorted(KEPT)  # what you starred stays
    assert lines(page) == [LINE, TOOLS]
    press(page, "End", "ArrowUp", "Enter")
    assert sel(page)["key"] == "fold:worth:under" and sel(page)["focus"]
    groups = [
        "1 for another class year",
        "1 for another level of study or work",
        "1 hackathons and contests that are small or by an ordinary organizer",
        "1 not about your interests, ordinary organizer",
    ]
    assert lines(page) == [LINE, *groups, TOOLS]
    press(page, "ArrowDown", "Enter")
    assert THISTLE in titles(page) and MARSH not in titles(page)
    assert words(page, THISTLE) == "sophomores and juniors only · back next year"
    press(page, "ControlOrMeta+z")
    assert THISTLE not in titles(page)
    press(page, "ArrowUp", "Enter")
    assert lines(page) == [LINE, TOOLS]
    press(page, "End", "Enter")
    assert PEBBLE in titles(page)


def test_a_search_finds_what_is_under_the_line_and_says_why(opener: Opener) -> None:
    page = opener("on")
    press(page, "/")
    page.keyboard.type("wren night")
    page.wait_for_function("() => /1 match/.test(document.querySelector('#lens-strip').innerText)")
    assert titles(page) == [WREN]
    assert lines(page) == [
        "1 not worth it by your rules",
        "1 hackathons and contests that are small or by an ordinary organizer",
    ]
    assert words(page, WREN) == "small online hackathon"
    press(page, "ArrowDown", "Home", "Enter")  # it can be folded again under this search
    assert titles(page) == []


def test_what_a_line_opened_is_in_view_and_the_line_stays_on_screen(opener: Opener) -> None:
    page = opener("on", height=420)
    press(page, "End", "ArrowUp", "Enter")
    seen = page.evaluate(
        """() => {
          const head = document.querySelector('#panel-deadlines th').getBoundingClientRect().bottom;
          const foot = document.querySelector('#views').getBoundingClientRect().bottom;
          return ['fold:worth:under', 'fold:worth:group:for another class year'].map((k) => {
            const r = document.querySelector(`tr[data-key="${k}"]`).getBoundingClientRect();
            return r.top >= head - 1 && r.bottom <= foot + 1; }); }"""
    )
    assert seen == [True, True]


def test_jump_finds_it_too_and_goes_there(opener: Opener) -> None:
    page = opener("on")
    press(page, "ControlOrMeta+k")
    page.keyboard.type("thistle")
    first = page.locator("#jump-list .jump-opt").first
    assert first.inner_text().split("\n")[-1] == "under the line: sophomores and juniors only"
    press(page, "Enter")
    assert sel(page)["key"] == ids()[THISTLE] and sel(page)["focus"]
    assert page.locator("#worth").inner_text() == "show: worth it ▾"  # nothing was cleared for it
    press(page, "ControlOrMeta+k")
    page.keyboard.type("slate roofs")
    press(page, "Enter")  # a talk the list leaves out is there for the jump, and for a search
    assert (
        sel(page)["key"] == ids()[LECTURE] and page.locator("#talks").inner_text() == "[ ] talks 0"
    )
    page = opener("off")
    press(page, "ControlOrMeta+k")
    page.keyboard.type("thistle")
    first = page.locator("#jump-list .jump-opt").first
    assert first.inner_text().split("\n")[-1] == "program"  # there is no line


# -- 3: the details, w and Settings ---------------------------------------------------------------


def test_the_details_say_why_in_one_line(opener: Opener) -> None:
    page = opener("off")
    want = {
        TERN: ["Worth it: Tern Guild is well known", "w hide this"],
        FERRY: ["Worth it: about Tides", "no page says who pays the trip", "w hide this"],
        THISTLE: [
            "Not worth it by your rules: sophomores and juniors only, back next year",
            "w show this",
        ],
        OTTER: ["Worth it: you starred it", "by your rules: small online hackathon", "w hide this"],
    }
    for title, said in want.items():
        stand_on(page, title)
        press(page, "Enter")
        assert part(page) == said
        press(page, "Escape")


def test_with_everything_listed_the_details_speak_of_no_line(opener: Opener) -> None:
    page = opener("off")
    stand_on(page, MARSH)
    press(page, "Enter")
    assert part(page)[0] == "Not worth it by your rules: PhD level only"
    page.click('#detail .act[data-act="worth"]')
    assert part(page)[0].startswith("Worth it: ")
    stand_on(page, TERN)
    press(page, "w", "Enter")
    assert part(page)[0] == "Not worth it: you said so"


def test_the_button_turns_the_verdict_and_keeps_the_cursor(opener: Opener) -> None:
    page = opener("on")
    stand_on(page, TERN)
    press(page, "Enter")
    page.locator("#detail [data-act=worth]").focus()
    press(page, "Enter")
    assert part(page)[0] == "Under the line: you said so"
    assert part(page)[1] == "by your rules: Tern Guild is well known"
    assert page.evaluate("document.activeElement.dataset.act") == "worth"
    assert saved(page, TERN)["worth"] == "hide" and saved(page, TERN)["worth_at"]
    assert TERN in titles(page)  # it stays while you are on it
    press(page, "ControlOrMeta+z")
    assert part(page)[0] == "Worth it: Tern Guild is well known"
    assert page.evaluate("document.activeElement.dataset.act") == "worth"
    press(page, "Enter", "Escape", "ArrowDown")
    assert TERN not in titles(page) and lines(page)[0] == "5 not worth it by your rules"
    assert sel(page)["focus"]


def test_w_turns_it_from_the_list_and_again_takes_it_back(opener: Opener) -> None:
    page = opener("on")
    stand_on(page, ESSAY)
    press(page, "w")
    assert ESSAY not in titles(page) and "under the line" in msg(page)
    assert sel(page)["focus"] and sel(page)["key"] == ids()[FERRY]  # the next row
    press(page, "ControlOrMeta+z")
    assert ESSAY in titles(page) and saved(page, ESSAY).get("worth") is None
    page = opener("off")
    stand_on(page, WREN)
    press(page, "w")
    assert saved(page, WREN)["worth"] == "show" and sel(page)["key"] == ids()[WREN]
    press(page, "w")
    assert "worth" not in saved(page, WREN)  # the rules said hidden all along
    assert saved(page, WREN)["worth_at"]  # and the later word wins a merge
    press(page, "1", "w")
    assert "Opportunities only" in msg(page)


def test_settings_lists_what_you_turned_and_takes_it_back(opener: Opener) -> None:
    turned = {"worth": "show", "worth_at": "2026-12-12T10:00:00Z"}
    state = {**marks(), "items": {**marks()["items"], ids()[MARSH]: turned}}
    page = opener("on", state=state)
    assert MARSH in titles(page)
    press(page, ",")
    row = page.locator(f'tr[data-key="worth-turn:{ids()[MARSH]}"]')
    assert row.locator("td").all_inner_texts() == [
        MARSH,
        "shown by you",
        "by your rules: under the line, PhD level only",
    ]
    row.locator("td.value").click()
    assert row.count() == 0 and "worth" not in saved(page, MARSH)
    assert page.locator(".grp-name", has_text="Worth it").count() == 0
    press(page, "ControlOrMeta+z")
    assert row.count() == 1
    row.locator("td.value").focus()
    press(page, "d")
    assert row.count() == 0 and "worth" not in saved(page, MARSH)


def test_your_word_survives_an_import_and_the_later_one_wins(opener: Opener) -> None:
    """A copy of a program that was folded into it brings its word along (``merged_ids``)."""
    page = opener("on", state={"version": 2, "items": {"0" * 16: {"worth": "hide", "worth_at": "2026-12-11T10:00:00Z"}, f"{4:016x}": {"worth": "show", "worth_at": "2026-12-12T10:00:00Z"}}, "manual": []})  # fmt: skip
    assert DRIFT in titles(page)
    record = json.loads(page.evaluate(f"localStorage.getItem({V2_KEY!r})"))["items"]
    assert record[f"{4:016x}"]["worth"] == "show"


# -- 4, 5: one row per event, and the small words ---------------------------------------------------


DAYS = [f"{n:016x}" for n in range(5)]  # the dates of the event that repeats
AT = "2026-12-12T10:00:00Z"


def event_id() -> str:
    found = series_id(next(i for i in items() if i.title == DRIFT))
    assert found
    return found


def with_marks(**records: dict[str, Any]) -> dict[str, Any]:
    """Saved marks by the day of the event ("d2"), or by an id that no program has any more."""
    named = {DAYS[int(k[1])] if k[0] == "d" else k: v for k, v in records.items()}
    return {"version": 2, "items": named, "manual": []}


def event_rows(page: Any) -> list[str]:
    """The event's rows, a Starred copy left out: "<day> <where>", where is the group it stands in."""
    out: list[str] = page.evaluate(
        """(days) => {
          let at = '';
          const out = [];
          for (const tr of document.querySelectorAll('#panel-deadlines tbody tr')) {
            if (tr.matches('.fold-row')) at = tr.querySelector('.fold-label').textContent;
            else if (!tr.dataset.key) at = 'list';
            const n = days.indexOf(tr.dataset.key || '');
            if (n >= 0 && !tr.matches('.starred-copy')) out.push(n + ' ' + at.replace(/[ (]*\\d+[)]? ?/, ''));
          }
          return out; }""",
        DAYS,
    )
    return out


def go_to(page: Any, day: int) -> None:
    page.evaluate(
        "(k) => document.querySelector(`#panel-deadlines tr[data-key='${k}'] td.program`).click()",
        DAYS[day],
    )
    press(page, "Escape")
    assert sel(page)["key"] == DAYS[day]


def records(page: Any) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(page.evaluate(f"localStorage.getItem({V2_KEY!r})"))["items"]
    return found


def test_with_everything_listed_each_date_is_a_row_of_its_own(opener: Opener) -> None:
    star = {"star": True, "star_at": AT}
    page = opener("off", state=with_marks(d1={"nfm": True, "nfm_at": AT}, d3=star))
    assert [r.split()[0] for r in event_rows(page)] == ["0", "2", "3", "4"]
    assert "dates" not in words(page, DRIFT) and "Not doing (1)" in lines(page)
    go_to(page, 2)
    press(page, "d")
    assert [r.split()[0] for r in event_rows(page)] == ["0", "3", "4"]  # that date, no other
    assert records(page)[DAYS[2]]["series"] == event_id()
    go_to(page, 0)
    press(page, "Enter")
    assert "dates" not in page.locator("#detail").inner_text()


@pytest.mark.parametrize(
    "mark", [{"star": True, "star_at": AT}, {"app": "applied"}, {"note": "ask Ida"}]
)
def test_what_you_started_on_one_date_is_the_events_row(
    opener: Opener, mark: dict[str, Any]
) -> None:
    page = opener("on", state=with_marks(d2=mark))
    assert [r.split()[0] for r in event_rows(page)] == ["2"]
    assert titles(page).count(DRIFT) == 1 and "5 dates" in words(page, DRIFT)
    assert {k: records(page)[DAYS[2]][k] for k in mark} == mark


def test_a_date_you_are_not_doing_takes_the_event_with_it(opener: Opener) -> None:
    page = opener("on", state=with_marks(d2={"nfm": True, "nfm_at": AT}))
    assert event_rows(page) == [] and "Not doing (1)" in lines(page)
    choose(page, "everything")
    assert [r.split()[0] for r in event_rows(page)] == ["0", "1", "3", "4"]


def test_a_later_date_does_not_bring_back_an_event_you_are_not_doing(opener: Opener) -> None:
    gone = {"nfm": True, "nfm_at": AT, "series": event_id()}  # that date has passed
    page = opener("on", state=with_marks(e0=gone))
    assert event_rows(page) == [] and "Not doing (1)" in lines(page)
    press(page, "End", "Enter")
    assert event_rows(page) == ["0 Not doing"]
    go_to(page, 0)
    press(page, "d")  # and it comes back when you say so
    assert event_rows(page) == ["0 list"] and "nfm" not in records(page)["e0"]


def test_not_doing_on_the_row_is_said_of_every_date(opener: Opener) -> None:
    page = opener("on", state=with_marks())
    go_to(page, 0)
    press(page, "d")
    assert event_rows(page) == []
    assert all(records(page)[d]["nfm"] and records(page)[d]["series"] == event_id() for d in DAYS)
    press(page, "End", "Enter")
    go_to(page, 0)
    press(page, "Enter")
    button = page.locator('#detail .act[data-act="not-doing"]')
    assert button.get_attribute("aria-pressed") == "true"
    button.click()
    assert event_rows(page) == ["0 list"] and not any("nfm" in records(page)[d] for d in DAYS)


def test_a_date_you_keep_stands_beside_the_one_you_do_not(opener: Opener) -> None:
    star, no = {"star": True, "star_at": AT}, {"nfm": True, "nfm_at": AT}
    page = opener("on", state=with_marks(d1=star, d2=no, d3=star))
    assert [r.split()[0] for r in event_rows(page)] == ["1", "3"]
    go_to(page, 3)
    press(page, "d")  # this one only: the other star is a choice of its own
    assert [r.split()[0] for r in event_rows(page)] == ["1"] and "Not doing (2)" in lines(page)
    assert "nfm" not in records(page)[DAYS[1]]


def test_your_verdict_is_on_the_event_and_outlives_its_date(opener: Opener) -> None:
    said = {"worth": "hide", "worth_at": AT, "series": event_id()}
    earlier = {"worth": "show", "worth_at": "2026-12-11T10:00:00Z"}
    page = opener("on", state=with_marks(e0=said, d3=earlier), hash_="#settings")
    row = page.locator("#panel-settings tr", has_text=DRIFT)
    assert row.count() == 1 and "hidden by you" in row.inner_text()
    page = opener("on", state=with_marks(e0=said, d3=earlier))
    assert DRIFT not in titles(page) and "6 not worth it by your rules" in lines(page)
    page.fill("#search", "Drift Sketching")
    page.wait_for_timeout(300)
    assert event_rows(page) == ["0 hidden by you"]


def test_jump_to_a_date_lands_on_the_events_row(opener: Opener) -> None:
    page = opener("on")
    press(page, "Meta+k")
    page.keyboard.type("Drift Sketching")
    page.wait_for_timeout(200)
    page.locator("#jump .opt, #jump [role=option]", has_text=DRIFT).nth(3).click()
    assert sel(page)["key"] == DAYS[0]


def test_a_repeating_event_is_one_row_and_the_details_list_its_dates(opener: Opener) -> None:
    page = opener("on")
    assert titles(page).count(DRIFT) == 1
    assert words(page, DRIFT).startswith("5 dates")
    go_to(page, 0)
    press(page, "Enter")
    section = page.locator("#detail .d-sec", has=page.locator("h3", has_text="5 dates"))
    links = section.locator("a")
    assert links.all_inner_texts() == ["Dec 25", "Dec 26", "Dec 27", "Dec 28", "Dec 29"]
    assert links.nth(1).get_attribute("href") == "https://drift.example.org/1"
    assert page.locator("#detail .d-links a").count() == 1  # the next date's page, said once


def test_the_row_says_a_contests_prize_and_what_is_not_known(opener: Opener) -> None:
    page = opener("on", width=1920)
    assert words(page, TERN) == "$5,000 first prize"
    assert words(page, ESSAY) == "$1,000 prize"
    assert "who pays" not in words(page, ESSAY)
    choose(page, "everything")
    assert "prize" not in words(page, TERN)


# -- 6: nothing else changes ----------------------------------------------------------------------


def test_with_the_rules_off_only_the_choice_and_the_line_in_the_details_are_new(
    opener: Opener,
) -> None:
    def text(page: Any) -> str:
        page.wait_for_timeout(150)
        said: str = page.evaluate("document.body.innerText")
        return said

    plain, off = opener("none"), opener("off")
    assert plain.locator("#worth").is_hidden()
    assert plain.locator("#help-worth").get_attribute("hidden") is not None
    assert off.locator("#help-worth").get_attribute("hidden") is None
    assert text(off).replace("show: everything ▾\n", "") == text(plain)
    for page in (plain, off):
        press(page, "End", "Home", "Enter")
    with_line = text(off).replace("show: everything ▾\n", "")
    said = off.locator("#detail .d-worth").inner_text()
    assert said and with_line.replace(said + "\n\n", "").split() == text(plain).split()
    press(plain, "Escape", "w")
    assert "w does nothing" in msg(plain) or "only" in msg(plain)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_nothing_is_clipped_or_faint(opener: Opener, width: int, scheme: str) -> None:
    page = opener("on", width=width, scheme=scheme)
    press(page, "End", "ArrowUp", "Enter", "ArrowDown", "Enter", "ArrowDown", "Enter")
    page.wait_for_timeout(150)
    assert page.evaluate(CONTRAST) == [], (width, scheme)
    cut = page.evaluate(
        """() => [...document.querySelectorAll('.toolbar, .strip, .d-worth p, .fold-label')]
          .filter((n) => n.getClientRects().length && n.scrollWidth > n.clientWidth + 1)
          .map((n) => n.className + ': ' + n.textContent)"""
    )
    assert cut == [], width
    assert page.evaluate(HANGING) == []
