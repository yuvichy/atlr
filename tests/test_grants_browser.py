"""A grant for a trip that is not paid, on the page (DESIGN 70): the words on a row, the part in the
details, the to-do once you starred the program or started on it, and the calendar.

Headless Chromium on the built site; invented programs, grants and rules, real verdicts
(``atelier.worth``). The clock is pinned to Thu 17 Dec 2026, noon in Chicago.
"""

import json
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, program
from test_worth_browser import ABOUT_TIDES, UI_KEY, V2_KEY, judged
from v6_helpers import (
    CLOCK,
    answer_locally,
    launch,
    patch_items,
    press,
    sel,
    serve_site,
    site_url,
    write,
)

from atelier.models import DeadlineKind, Opportunity, OppType
from atelier.trip_grants import TripGrant, TripGrants
from atelier.worth import WorthInput, parse_worth

pytestmark = pytest.mark.browser

FERRY = "Ferry Town Forum"  # abroad, in June; its page names no trip
GULL = "Gull Island Workshop"  # in this country, soon
HERON = "Heron Marsh Residency"  # nobody says when it starts
SKUA = "Skua Harbor Forum"  # no last day to sign up; it starts in June
KNOT = "Knot Bay Residency"  # neither
STINT = "Stint Island Prize"  # no date, and no trip: behind "no date announced"
PLOVER = "Plover Coast Course"  # its grant comes with it
CLAIMED = "Turnstone Program"  # a pick: with one on top, what has no date folds
MUD = "Mud Flats Meeting"  # about none of your interests
LONG = "Cormorant and Shearwater Observation, Counting and Drawing Residency on the North Shore"
QUAY = "Dunlin Quay Talks"  # it starts in May, and its grant's page gives no date
JAM = "Otter Night Jam"  # a hackathon abroad whose size nobody gives
FUND, STIPEND, OPEN = "Harbor Fund", "Coast Stipend", "Quay Fund"

GRANTS = TripGrants(
    (
        TripGrant(
            id="harbor",
            name=FUND,
            url="https://money.example.edu/harbor",
            conditions="The harbor master decides.",
            amount={"home": 275, "abroad": 275},
            pays=("conference", "workshop"),
            maybe=("program", "hackathon"),
            maybe_places=("abroad",),
            must="accepted",
            last_day=date(2027, 5, 19),
            days_before=10,
            source="https://money.example.edu/rules",
            asks=("a plan", "a map"),
        ),
        TripGrant(
            id="talks",
            name="Talk Fund",
            url="https://money.example.edu/talks",
            conditions="For a talk.",
            amount={"abroad": 640},
            pays=("conference",),
            must="present",
        ),
        TripGrant(
            id="coast",
            name=STIPEND,
            url="https://money.example.edu/coast",
            conditions="For courses by the sea.",
            amount={"abroad": 380},
            exact=True,
            covers="flight",
            pays=("course",),
            automatic=True,
        ),
        TripGrant(
            id="quay",
            name=OPEN,
            url="https://money.example.edu/quay",
            conditions="A letter is enough.",
            amount={"abroad": 95},
            pays=("info_session",),
        ),
    ),
    professional=(FERRY, GULL),
)
RULES = parse_worth(
    tomllib.loads(
        'on = true\n[me]\nlevel = "undergraduate"\n[places]\nhome = ["US"]\ncool = ["Duluth"]\n'
        'contests = ["PE"]\n'
    )
)

NOBODY_SAYS = {"attending": None}
LIMA = {"online": False, "city": "Lima", "country": "PE"}
UNPAID: dict[str, Any] = {
    "place": LIMA,
    "trip": {"travel": "no", "housing": "no"},
    "topic": ABOUT_TIDES,
}
DULUTH = {"online": False, "city": "Duluth", "region": "Minnesota", "country": "US"}
FACTS = {
    FERRY: judged("conference", **UNPAID, pay={"value": "fee", "words": "$715 with lunch"}),
    GULL: judged("program", **{**UNPAID, "place": DULUTH}),
    HERON: judged("program", **UNPAID),
    SKUA: judged("conference", **UNPAID),
    KNOT: judged("program", **UNPAID),
    STINT: judged("grant", topic=ABOUT_TIDES),
    CLAIMED: judged("program", topic=ABOUT_TIDES),
    LONG: judged("program", **UNPAID),
    PLOVER: judged("course", **UNPAID),
    QUAY: judged("info_session", **UNPAID),
    JAM: judged("hackathon", place=LIMA, size=NOBODY_SAYS, trip={"travel": "not_stated"}),
    MUD: judged("conference", **{**UNPAID, "topic": {**ABOUT_TIDES, "interests": []}}),
}


def items() -> list[Opportunity]:
    def made(title: str, closes: int, starts: date | None = None, **kw: Any) -> Opportunity:
        day = TODAY + timedelta(days=closes)
        item = program(title, OppType.POSITION, deadline=day, deadline_kind=DeadlineKind.REAL, **kw)
        return replace(item, starts=starts, organisation="Mill Club")

    gull = made(GULL, 3, date(2027, 1, 1))
    return [
        made(FERRY, 40, date(2027, 6, 29)),
        replace(gull, former_ids=("0123456789abcdef",)),
        made(HERON, 60),
        made(PLOVER, 70, date(2027, 7, 1)),
        *(
            replace(made(title, 0, starts), deadline=None, deadline_kind=DeadlineKind.NONE)
            for title, starts in (
                (SKUA, date(2027, 6, 7)),
                (KNOT, None),
                (STINT, None),
                (QUAY, date(2027, 5, 3)),
            )
        ),
        replace(made(CLAIMED, 5), rec_level="red", rec_why="first"),
        made(MUD, 50, date(2027, 6, 29)),
        made(LONG, 90),
        replace(
            made(JAM, 80, date(2027, 3, 8)),
            sources=("MLH hackathons",),
            description="In person · Lima, Peru · MAR 8 - 9",
        ),
    ]


IDS = {i.title: i.id for i in items()}
STAR = {"star": True, "star_at": "2026-12-10T10:00:00Z"}
Opener = Callable[..., Any]


def marks(*starred: str, **more: Any) -> dict[str, Any]:
    records = {IDS[t]: STAR for t in starred} | {k.replace("__", ":"): v for k, v in more.items()}
    return {"version": 2, "items": records, "manual": []}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    facts = {IDS[title]: entry for title, entry in FACTS.items()}
    given = WorthInput(RULES, ("Tides",), facts, grants=GRANTS)
    return write(tmp_path_factory.mktemp("grants"), items(), worth=given)


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[tuple[Any, list[str]]] = []

    def go(
        state: dict[str, Any] | None = None,
        *,
        hash_: str = "#deadlines",
        width: int = 1440,
        prefs: dict[str, Any] | None = None,
        scheme: str = "light",
        at: Path = site,
    ) -> Any:
        context = browser.new_context(
            viewport={"width": width, "height": 900},
            reduced_motion="reduce",
            color_scheme=scheme,
            timezone_id="America/Chicago",
            accept_downloads=True,
        )
        context.route("**/*", answer_locally)
        serve_site(context, at.parent)
        for key, value in (
            (V2_KEY, json.dumps(state or marks())),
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
        page.goto(site_url(context, at.as_uri()) + hash_)
        page.wait_for_selector(".panel:not([hidden]) tr[data-nav], .panel:not([hidden]) .empty")
        opened.append((context, errors))
        return page

    yield go
    for context, errors in opened:
        assert errors == []
        context.close()


def details(page: Any, title: str) -> None:
    page.locator(f'#panel-deadlines tr[data-key="{IDS[title]}"] td.program').first.click()
    page.wait_for_selector("#detail:not([hidden]) .d-worth")


def part(page: Any) -> list[str]:
    said: list[str] = page.eval_on_selector_all(
        "#detail .d-grant > p", "ps => ps.map((p) => p.textContent)"
    )
    return said


def worth(page: Any) -> list[str]:
    said: list[str] = page.eval_on_selector_all(
        "#detail .d-worth > p:not(.d-keys)", "ps => ps.map((p) => p.textContent)"
    )
    return said


def todo(page: Any) -> list[tuple[str, str, str, str, str]]:
    """(group, what, next step, due, left) of every row of To do that is about a grant."""
    rows: list[Any] = page.evaluate(
        """() => {
          let group = ''; const out = [];
          for (const tr of document.querySelectorAll('#panel-todo tbody tr')) {
            if (tr.classList.contains('grp')) { group = tr.querySelector('.grp-name, td').textContent; continue; }
            if (!(tr.dataset.key || '').startsWith('grant:')) continue;
            const t = (c) => tr.querySelector('td.' + c).textContent;
            out.push([group, t('program'), t('step'), t('date'), t('left')]);
          }
          return out; }"""
    )
    return [(r[0].rstrip("0123456789"), r[1], r[2], r[3], r[4]) for r in rows]


# -- the list and the details ----------------------------------------------------------------------


def test_the_details_say_which_grant_how_much_and_until_when(opener: Opener) -> None:
    page = opener()
    details(page, FERRY)
    assert worth(page) == [
        "Worth it: about Tides; a grant may pay up to $275 of the trip (apply by May 19)",
        "you pay the rest: at least $440 of the fee ($715 with lunch), and the trip",
    ]
    assert part(page) == [
        f"{FUND} (money.example.edu) · up to $275",
        "Apply by May 19 · 153d left · the grant's last day",
        "Not certain: its page does not say if abroad counts",
        "You need the acceptance first. The harbor master decides. · the page that says so (money.example.edu)",
        "It asks for: a plan, a map",
        "Or: Talk Fund (money.example.edu) · up to $640 if you present research there, no date given",
    ]
    heads = page.locator("#detail h3").all_inner_texts()
    assert "A grant for the trip" in heads
    links = page.locator("#detail .d-grant a")
    assert links.first.get_attribute("href") == "https://money.example.edu/harbor"


def test_a_day_before_it_starts_no_day_and_nothing_to_apply_for(opener: Opener) -> None:
    page = opener()
    details(page, GULL)
    assert part(page)[1] == ("Apply by Dec 22 · 5d left · 10 days before it starts on Jan 1")
    details(page, HERON)
    assert part(page)[1:3] == [
        "Apply 10 days before it starts · the grant itself closes May 19",
        "Not certain: its page does not name programs like this and does not say if abroad counts",
    ]
    details(page, PLOVER)
    assert part(page) == [
        f"{STIPEND} (money.example.edu) · $380 of the flight",
        "Nothing to apply for: it comes with the program",
        "For courses by the sea.",
    ]
    details(page, QUAY)  # it starts on May 3, and nobody says how long before it you have to ask
    assert part(page) == [
        f"{OPEN} (money.example.edu) · up to $95",
        "Apply before it starts · no date given",
        "A letter is enough.",
    ]


def test_a_row_says_it_in_a_few_words_and_only_while_worth_it_is_on(opener: Opener) -> None:
    page = opener(width=1920)
    row = page.locator(f'#panel-deadlines tr[data-key="{IDS[FERRY]}"] td.program').first
    assert "maybe a trip grant" in row.text_content()
    assert "1 not worth it by your rules" in page.locator("#panel-deadlines").inner_text()  # MUD
    page = opener(width=1920, prefs={"worth": "everything"})
    row = page.locator(f'#panel-deadlines tr[data-key="{IDS[FERRY]}"] td.program').first
    assert "grant" not in row.text_content()


@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("beside", [False, True])
def test_the_grant_stands_straight_after_the_title_in_every_row(
    opener: Opener, width: int, beside: bool
) -> None:
    """Never cut, whatever else the row says: a title and the other quiet words give way first."""
    page = opener(marks(FERRY, LONG), width=width)
    if beside:
        details(page, FERRY)
    rows = page.evaluate(
        """(ids) => ids.map((id) => {
          const td = document.querySelector(`#panel-deadlines tr[data-key="${id}"] td.program`);
          const box = td.getBoundingClientRect();
          const parts = [...td.querySelector('.pcell').children];
          const at = parts.findIndex((n) => /grant/.test(n.textContent));
          return [at, parts[at].textContent, parts[at].getBoundingClientRect().right <= box.right,
            td.querySelector('.pt').clientWidth / 7.8]; })""",
        [IDS[t] for t in (FERRY, GULL, HERON, LONG)],
    )
    said = [
        " · maybe a trip grant",
        " · trip grant",
        " · maybe a trip grant",
        " · maybe a trip grant",
    ]
    assert [r[:3] for r in rows] == [[1, words, True] for words in said]
    assert all(
        r[3] >= min(len(t), 22) for r, t in zip(rows, (FERRY, GULL, HERON, LONG), strict=True)
    )


def test_a_contest_shown_for_its_place_names_it_in_its_row(opener: Opener) -> None:
    page = opener()
    row = page.locator(f'#panel-deadlines tr[data-key="{IDS[JAM]}"] td.program').first
    assert row.locator(".pt").text_content() == JAM
    assert row.locator(".pl").all_text_contents() == [" · maybe a trip grant"]
    cell = page.locator(f'#panel-deadlines tr[data-key="{IDS[JAM]}"] td.reach').first
    assert cell.text_content() == "in Lima"  # in place of a board's "in person"
    details(page, JAM)
    assert worth(page)[0].startswith("Worth it: hackathon in Lima, size not said; a grant may pay")
    # beside the details that column is gone: the city follows the title
    assert row.locator(".pl").all_text_contents() == [" · maybe a trip grant", " · in Lima"]
    page = opener(prefs={"worth": "everything"})
    assert page.locator("#panel-deadlines tr[data-nav]", has_text="in Lima").count() == 0


GROUPED = """() => { let group = ''; const out = {};
  for (const tr of document.querySelectorAll('#panel-deadlines tbody tr')) {
    if (tr.classList.contains('grp')) { group = tr.querySelector('.grp-name, td').textContent.replace(/\\d+$/, ''); continue; }
    if (!tr.dataset.key || tr.classList.contains('starred-copy')) continue;
    const t = (c) => (tr.querySelector('td.' + c) || {textContent: ''}).textContent;
    out[tr.dataset.key] = [group, t('date'), t('left')];
  }
  return out; }"""


@pytest.mark.parametrize("width", [1280, 1920])
def test_a_program_without_a_date_stands_under_its_grants(opener: Opener, width: int) -> None:
    rows = opener(width=width).evaluate(GROUPED)
    assert rows[IDS[SKUA]] == ["Later", "grant May 19", "153d"]
    # nobody knows when it starts: in its own group, but not behind the line that folds it
    assert rows[IDS[KNOT]] == rows[IDS[QUAY]] == ["Not announced", "not announced", ""]
    assert IDS[STINT] not in rows
    everything = opener(width=width, prefs={"worth": "everything"}).evaluate(GROUPED)
    assert IDS[SKUA] not in everything and IDS[KNOT] not in everything


def test_a_grants_day_does_not_open_what_is_for_next_year(opener: Opener, tmp_path: Path) -> None:
    facts = {IDS[title]: entry for title, entry in FACTS.items()}
    given = WorthInput(RULES, ("Tides",), facts, grants=GRANTS)
    at = write(tmp_path / "next", items(), worth=given)

    def closed_to_you(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["title"] in (SKUA, HERON):  # HERON has a date of its own ahead
                row["open_status"] = "next_year"

    patch_items(at.parent, closed_to_you)
    page = opener(at=at)
    rows = page.evaluate(GROUPED)
    assert IDS[SKUA] not in rows and IDS[HERON] in rows
    assert "1 for next year, closed to you now" in page.locator("#panel-deadlines").inner_text()


def test_the_grants_date_is_not_the_programs(opener: Opener) -> None:
    """On To do the program has no date of its own, and is no row of its own."""
    page = opener(marks(SKUA), hash_="#todo")
    keys = page.eval_on_selector_all(
        "#panel-todo tr[data-nav]", "rows => rows.map((r) => r.dataset.key)"
    )
    assert f"grant:{IDS[SKUA]}" in keys and IDS[SKUA] not in keys
    page = opener(marks(SKUA), width=1280)
    details(page, SKUA)
    cell = page.locator(f'#panel-deadlines tr[data-key="{IDS[SKUA]}"] td.date').first
    assert cell.text_content() == "grant May 19 · 153d"  # beside the open details
    assert "none · it stands under its grant's day" in page.locator("#detail").inner_text()
    assert cell.evaluate("n => n.scrollWidth <= n.clientWidth + 1")


def test_a_program_without_a_grant_has_no_part(opener: Opener) -> None:
    page = opener(prefs={"worth": "everything"})
    details(page, MUD)
    assert part(page) == [] and "A grant for the trip" not in page.locator("#detail").inner_text()


# -- To do -----------------------------------------------------------------------------------------


def test_once_starred_the_grant_is_a_to_do_by_its_own_day(opener: Opener) -> None:
    page = opener(marks(FERRY, GULL, HERON, PLOVER, QUAY, MUD), hash_="#todo")
    assert todo(page) == [
        (
            "Closing this week",
            f"{GULL} · grant",
            "apply, up to $275",
            "Dec 22",
            "5d",
        ),
        ("Later", f"{FERRY} · grant", "apply, up to $275", "May 19", "153d"),
        ("No date", f"{QUAY} · grant", "apply, up to $95", "", ""),
        (
            "No date",
            f"{HERON} · grant",
            "apply 10 days before it starts",
            "",
            "",
        ),
    ]


@pytest.mark.parametrize("mark", [{"app": "planning"}, {"app": "applied"}, {**STAR, "done": True}])
def test_an_application_counts_as_a_star_and_a_tick_does_not_end_it(
    opener: Opener, mark: dict[str, Any]
) -> None:
    state = {"version": 2, "items": {IDS[FERRY]: mark}, "manual": []}
    assert len(todo(opener(state, hash_="#todo"))) == 1


def test_what_you_did_not_choose_or_are_not_doing_asks_for_nothing(opener: Opener) -> None:
    assert todo(opener(hash_="#todo")) == []
    off = {**STAR, "nfm": True, "nfm_at": "2026-12-11T10:00:00Z"}
    state = {"version": 2, "items": {IDS[FERRY]: off}, "manual": []}
    assert todo(opener(state, hash_="#todo")) == []


def stand_on(page: Any, key: str) -> None:
    """The cursor on a row of To do, by the arrow keys."""
    press(page, "Home")
    for _ in range(12):
        if sel(page)["key"] == key:
            return
        press(page, "ArrowDown")
    raise AssertionError(f"no row {key}")


def saved(page: Any) -> dict[str, Any]:
    records: dict[str, Any] = json.loads(page.evaluate(f"localStorage.getItem({V2_KEY!r})"))[
        "items"
    ]
    return records


def test_enter_opens_the_program_at_its_grant_and_esc_comes_back(opener: Opener) -> None:
    page = opener(marks(FERRY), hash_="#todo")
    stand_on(page, f"grant:{IDS[FERRY]}")
    press(page, "Enter")
    page.wait_for_selector("#panel-deadlines:not([hidden])")
    assert page.evaluate("document.activeElement.textContent") == FUND
    assert page.locator("#detail .d-grant").is_visible()
    press(page, "Escape")
    assert page.locator("#panel-todo").is_visible()


def test_done_and_not_doing_are_about_the_grant_alone(opener: Opener) -> None:
    page = opener(marks(FERRY, HERON), hash_="#todo")
    stand_on(page, f"grant:{IDS[FERRY]}")
    press(page, "x")
    assert saved(page)[f"grant:{IDS[FERRY]}"]["done"] is True
    assert "done" not in saved(page)[IDS[FERRY]]
    done = page.locator("#panel-todo tr.done-row")
    assert done.first.locator("td.program").text_content() == f"{FERRY} · grant"
    stand_on(page, f"grant:{IDS[HERON]}")
    press(page, "d")
    assert saved(page)[f"grant:{IDS[HERON]}"]["nfm"] is True
    assert "nfm" not in saved(page)[IDS[HERON]]
    assert done.count() == 2
    stand_on(page, f"grant:{IDS[HERON]}")
    press(page, "Enter")
    page.wait_for_selector("#panel-deadlines:not([hidden])")
    assert HERON in page.locator("#detail").inner_text()


def test_its_mark_is_found_again_and_is_no_lost_record(opener: Opener) -> None:
    done = {"done": True, "done_at": "2026-12-12T10:00:00Z"}
    page = opener(marks(GULL, grant__0123456789abcdef=done), hash_="#todo")
    assert page.locator("#panel-todo tr.done-row").count() == 1
    page.evaluate("location.hash = '#status'")
    page.wait_for_selector("#panel-status:not([hidden])")
    assert "lost" not in page.locator("#panel-status").inner_text()


def test_due_soon_names_both_and_leads_to_the_grant(opener: Opener) -> None:
    applying = {"version": 2, "items": {IDS[GULL]: {"app": "planning"}}, "manual": []}
    page = opener(applying)
    names = page.locator("#due-list .due-title").all_inner_texts()
    assert names[:2] == [GULL, f"Grant for {GULL}"]  # the grant does not stand in for the program
    row = page.locator("#due-list .due-row", has_text=f"Grant for {GULL}")
    assert "5d" in row.inner_text()
    row.click()
    assert page.evaluate("document.activeElement.textContent") == FUND


# -- the calendar ----------------------------------------------------------------------------------


def test_every_deadline_for_google_holds_the_grants_too(opener: Opener, tmp_path: Path) -> None:
    page = opener(marks(FERRY, HERON, QUAY), hash_="#todo")
    page.click("#more")
    with page.expect_download() as got:
        page.locator("#menu .opt", has_text="add all deadlines").click()
    path = tmp_path / "all.ics"
    got.value.save_as(path)
    text = path.read_bytes().decode().replace("\r\n ", "")
    assert f"SUMMARY:{FERRY}: apply for {FUND}\r\n" in text
    assert (
        f"{HERON}: apply" not in text and f"{QUAY}: apply" not in text
    )  # no day is known, so there is none to put in a calendar
    assert text.count("DTSTART;VALUE=DATE:20270519") == 1
    assert "It may pay up to $275 of the trip. Not certain: its page does not say if abroad" in text


# -- how it looks ----------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_nothing_is_cut_or_runs_over(opener: Opener, width: int) -> None:
    page = opener(marks(FERRY, HERON), width=width)
    details(page, FERRY)
    over = page.evaluate(
        """() => { const d = document.querySelector('#detail').getBoundingClientRect();
          return [...document.querySelectorAll('.d-grant *')]
            .filter((n) => n.getBoundingClientRect().right > d.right + 0.5).length; }"""
    )
    assert over == 0
    page = opener(marks(FERRY, HERON, LONG), width=width, hash_="#todo")
    cut = page.evaluate(
        """() => [...document.querySelectorAll('#panel-todo tr[data-key^="grant:"] td')]
            .filter((n) => n.scrollWidth > n.clientWidth + 1).map((n) => n.className)"""
    )
    assert cut == []
    # a name too long for the row loses its end, never "· grant", and can still be told apart
    letters, whole = page.evaluate(
        """(key) => { const tr = document.querySelector(`#panel-todo tr[data-key="${key}"]`);
          const td = tr.querySelector('td.program').getBoundingClientRect();
          return [tr.querySelector('.pt').clientWidth / 7.8,
            tr.querySelector('.pl').getBoundingClientRect().right <= td.right]; }""",
        f"grant:{IDS[LONG]}",
    )
    assert letters >= 40 and whole
