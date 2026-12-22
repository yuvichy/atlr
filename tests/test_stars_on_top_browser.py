"""Stars on top, Opportunities is programs only (DESIGN.md 33, design plan P1).

The Starred section does not sit in the middle of the page, between two other groups.

- Opportunities and Funded list programs only: no professor rows ("email …"), and the groups are
  exactly Starred · Closing this week · Next few weeks · Later · Not announced · Passed.
- "Starred" is always the first group while anything is starred. Open stars come first, soonest
  first, then the undated ones A-Z. Passed stars fold into one line, the group's last row
  ("▸ 3 starred have passed · Enter lists them").
- Turned round on 2026-12-22 (ledger D038, DESIGN.md 57): Starred is a section of its own above the
  complete table, which holds the starred rows too, in the place their date gives them. This file
  said before that a star stands nowhere but in Starred.
- p on Opportunities and Funded shows the Starred section alone, and everything again (it said
  "Starred always sits on top here." and changed nothing).
- The starred people keep their home in People › Email list.

Headless Chromium on a served site with fake data; the clock is pinned to Thu 17 Dec 2026, noon
in Chicago (``CLOCK``)."""

import time
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, person, program
from v6_helpers import Loaded, launch, msg, open_url, patch_items, press, ready, sel, write

from atelier.models import DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)
GROUP_ORDER = [
    "Starred",
    "Closing this week",
    "Next few weeks",
    "Later",
    "Not announced",
    "Next year",
    "Passed",
]

OPEN_SOON = "Starred fake program closing in 3 days"
OPEN_LATER = "Starred fake program closing in 20 days"
UNDATED_Z = "Zeta starred undated fake fellowship"
UNDATED_A = "Alpha starred undated fake fellowship"
PAST_REAL = "Starred fake course that closed last week"
PAST_CLOSED = "Starred fake travel grant the board marks closed"
PAST_ROLLING = "Starred rolling fake fellowship whose guessed date went by"
WEEK = "Unstarred fake program closing in 5 days"
WEEKS = "Unstarred fake program closing in 30 days"
LATER = "Unstarred fake program closing in 90 days"
NODATE = "Unstarred undated fake program"
NODATE_2 = "Another unstarred undated fake program"
PASSED = "Unstarred fake program that closed"
FUNDED_PAST = "Starred funded fake conference that closed"
FUNDED_OPEN = "Unstarred funded fake conference"
STAR_PERSON = "Ada Fakeperson"
EMAILED_PERSON = "Ben Fakeperson"
LEVEL_PERSON = "Cy Fakeperson"
STARS = [OPEN_SOON, OPEN_LATER, UNDATED_Z, UNDATED_A, PAST_REAL, PAST_CLOSED, PAST_ROLLING]
PASSED_STARS = [PAST_REAL, PAST_CLOSED, PAST_ROLLING, FUNDED_PAST]


def _day(n: int) -> date:
    return TODAY + timedelta(days=n)


def items() -> list[Opportunity]:
    real = DeadlineKind.REAL

    def dated(title: str, kind: OppType, n: int) -> Opportunity:
        return program(title, kind, deadline=_day(n), deadline_kind=real)

    return [
        dated(OPEN_SOON, OppType.POSITION, 3),
        dated(OPEN_LATER, OppType.POSITION, 20),
        program(UNDATED_Z, OppType.FUNDING),
        program(UNDATED_A, OppType.FUNDING),
        dated(PAST_REAL, OppType.POSITION, -5),
        program(PAST_CLOSED, OppType.FUNDING),
        program(
            PAST_ROLLING, OppType.FUNDING, deadline=_day(-2), deadline_kind=DeadlineKind.UNCONFIRMED
        ),
        dated(WEEK, OppType.POSITION, 5),
        dated(WEEKS, OppType.POSITION, 30),
        dated(LATER, OppType.POSITION, 90),
        program(NODATE, OppType.POSITION),
        program(NODATE_2, OppType.POSITION),
        dated(PASSED, OppType.POSITION, -3),
        dated(FUNDED_PAST, OppType.EVENT, -4),
        dated(FUNDED_OPEN, OppType.EVENT, 40),
        person(STAR_PERSON, "physics", 0.9),
        person(EMAILED_PERSON, "physics", 0.8),
        person(LEVEL_PERSON, "physics", 0.7),
    ]


TRAVEL = {"category": "travel", "opp_type": "conference_travel"}
FIELDS: dict[str, dict[str, Any]] = {
    PAST_CLOSED: {"open_status": "closed"},
    PAST_ROLLING: {"open_status": "rolling", "status": "past"},
    FUNDED_PAST: TRAVEL,
    FUNDED_OPEN: TRAVEL,
}


def _patch(rows: list[dict[str, Any]]) -> None:
    by = {r["title"]: r for r in rows}
    for title, change in FIELDS.items():
        by[title].update(change)


def ids() -> dict[str, str]:
    return {i.title: i.id for i in items()}


STAR = {"star": True, "star_at": "2026-12-16T10:00:00Z"}


def state(*titles: str) -> dict[str, Any]:
    i = ids()
    out: dict[str, Any] = {t: dict(STAR) for t in (titles or STARS)}
    out[STAR_PERSON] = dict(STAR)
    out[EMAILED_PERSON] = {
        **STAR,
        "level": "emailed",
        "dates": {"emailed": "2026-12-10T15:00:00Z"},
    }
    out[LEVEL_PERSON] = {"level": "interested"}
    return {"version": 2, "items": {i[t]: v for t, v in out.items()}}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("starstop") / "site"
    write(out, items())
    patch_items(out, _patch)
    return out


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(
        hash_: str = "#deadlines", st: dict[str, Any] | None = None, width: int = 1440
    ) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            state=st if st is not None else state(),
            init=NOTICES,
            width=width,
            height={1280: 800, 1440: 900, 1920: 1080}.get(width, 900),
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def until(page: Any, expr: str, timeout: float = 5.0) -> None:
    """Poll ``expr`` from Python (the page's CSP forbids the eval behind wait_for_function)."""
    end = time.monotonic() + timeout
    while not page.evaluate(f"() => Boolean({expr})"):
        assert time.monotonic() < end, f"timed out waiting for {expr}"
        page.wait_for_timeout(50)


# Every row of the visible panel in order: ["grp", name] for a header, ["fold", text, action]
# for a fold line, ["row", title, key] for a program or person.
LAYOUT = """() => [...document.querySelectorAll('.panel:not([hidden]) tbody tr')].map((r) => {
  if (r.classList.contains('grp')) return ['grp', r.querySelector('.grp-name').textContent,
    r.querySelector('.grp-n') ? r.querySelector('.grp-n').textContent : null];
  if (r.classList.contains('fold-row')) { const s = r.querySelector('.stop');
    return ['fold', r.textContent, s ? s.dataset.action : '']; }
  if (r.dataset.nav === undefined) return ['other', r.textContent, ''];
  const t = r.querySelector('td.program, td.title, td.name');
  return ['row', t ? (t.firstChild ? t.firstChild.textContent : t.textContent).trim() : '',
    r.dataset.key]; })"""


def layout(page: Any) -> list[list[Any]]:
    out: list[list[Any]] = page.evaluate(LAYOUT)
    return out


def groups(page: Any) -> dict[str, list[str]]:
    """Group name -> its rows (titles), fold lines left out."""
    res: dict[str, list[str]] = {}
    cur: list[str] | None = None
    for kind, text, _ in layout(page):
        if kind == "grp":
            cur = res.setdefault(text, [])
        elif kind == "row" and cur is not None:
            cur.append(text)
    return res


def group_of(page: Any) -> dict[str, list[str]]:
    """Row title -> the group headers it sits under: its place in the table and, for a star, the
    Starred section, whose rows are copies with the key "star:<id>"."""
    out: dict[str, list[str]] = {}
    name = ""
    for kind, text, key in layout(page):
        if kind == "grp":
            name = text
        elif kind == "row":
            assert key.startswith("star:") == (name == "Starred"), (text, name, key)
            out.setdefault(text, []).append(name)
    return out


def star_fold(page: Any) -> Any:
    return page.locator(".panel:not([hidden]) tr.fold-row:has(.stop[data-action='fold-star'])")


FOLDS = "#panel-deadlines td[data-action=fold-dl]"  # the undated, next year's, the passed


def set_folds(page: Any, want: bool) -> None:
    """List or fold the undated and the passed programs (each a fold of its own, D130)."""
    now = str(not want).lower()
    while page.locator(f"{FOLDS}[aria-expanded={now}]").count():
        page.locator(f"{FOLDS}[aria-expanded={now}]").first.click()


def open_everything(page: Any) -> None:
    set_folds(page, True)


def go_fold(page: Any) -> None:
    press(page, "Home")
    for _ in range(40):
        if (sel(page)["key"] or "") == "fold:starred":
            return
        press(page, "ArrowDown")
    raise AssertionError("the Starred fold is not reachable by keys")


# ---- Starred is the first group; passed stars fold under it ------------------------------------


def test_starred_is_first_and_lists_open_stars_soonest_then_undated_a_to_z(opener: Opener) -> None:
    page = opener().page
    first = layout(page)[0]
    assert first[:2] == ["grp", "Starred"]
    assert groups(page)["Starred"] == [OPEN_SOON, OPEN_LATER, UNDATED_A, UNDATED_Z]
    assert first[2] == "4"  # the header counts what it lists; the fold line names the rest


def test_passed_stars_fold_into_one_line_the_last_row_of_starred(opener: Opener) -> None:
    page = opener().page
    rows = layout(page)
    at = next(i for i, r in enumerate(rows) if r[0] == "fold" and r[2] == "fold-star")
    assert rows[at][1] == "▸ 3 starred have passed · Enter lists them"
    assert rows[at + 1][:2] == ["grp", "Closing this week"]  # the group's last row
    assert all(r[0] != "grp" for r in rows[1:at])  # under the Starred header
    open_everything(page)
    shown = group_of(page)
    for t in (PAST_REAL, PAST_CLOSED, PAST_ROLLING):
        assert shown[t] == ["Passed"]  # D038: in its place in the table, as an unstarred one is
    assert PASSED in groups(page)["Passed"]


def test_enter_lists_the_passed_stars_in_place_and_folds_them_again(opener: Opener) -> None:
    page = opener().page
    go_fold(page)
    press(page, "Enter")
    assert star_fold(page).inner_text() == "▾ 3 starred have passed · Enter folds them"
    assert star_fold(page).locator(".stop").get_attribute("aria-expanded") == "true"
    assert groups(page)["Starred"] == [
        OPEN_SOON,
        OPEN_LATER,
        UNDATED_A,
        UNDATED_Z,
        PAST_REAL,
        PAST_ROLLING,
        PAST_CLOSED,  # passed with no date: last
    ]
    assert sel(page)["key"] == "fold:starred"  # the cursor stays on the fold line
    open_everything(page)
    assert group_of(page)[PAST_REAL] == ["Starred", "Passed"]
    go_fold(page)
    press(page, "Enter")
    assert star_fold(page).inner_text().startswith("▸ 3 starred have passed")
    assert group_of(page)[PAST_REAL] == ["Passed"]


def test_a_click_on_the_fold_line_lists_them_too(opener: Opener) -> None:
    page = opener().page
    star_fold(page).locator("td").click()
    assert PAST_CLOSED in groups(page)["Starred"]


def test_with_no_open_star_the_header_still_shows_with_only_its_fold(opener: Opener) -> None:
    page = opener(st=state(PAST_REAL, PAST_CLOSED)).page
    rows = layout(page)
    assert rows[0] == ["grp", "Starred", None]  # no count: nothing open is listed
    assert rows[1][0] == "fold" and rows[1][1].startswith("▸ 2 starred have passed")
    assert rows[2][:2] == ["grp", "Closing this week"]


def test_starring_an_open_undated_program_puts_it_after_the_dated_stars(opener: Opener) -> None:
    page = opener(st=state(OPEN_SOON, OPEN_LATER)).page
    open_everything(page)
    assert NODATE in groups(page)["Not announced"]
    press(page, "Home")
    for _ in range(60):
        if sel(page)["name"] == NODATE:
            break
        press(page, "ArrowDown")
    assert sel(page)["name"] == NODATE
    press(page, "x")
    assert groups(page)["Starred"] == [OPEN_SOON, OPEN_LATER, NODATE]
    assert group_of(page)[NODATE] == ["Starred", "Not announced"]  # D038: its row stays too
    assert sel(page)["key"] == ids()[NODATE]  # and the cursor stays on it


def test_a_search_lists_a_matching_passed_star_under_starred(opener: Opener) -> None:
    page = opener().page
    page.fill("#search", "board marks closed")
    page.keyboard.press("Enter")
    until(page, f"document.querySelector('#panel-deadlines').textContent.includes({PAST_CLOSED!r})")
    assert group_of(page)[PAST_CLOSED] == ["Starred", "Passed"]


def test_the_jump_box_opens_the_fold_to_reach_a_passed_star(opener: Opener) -> None:
    page = opener().page
    set_folds(page, False)  # its row in the table is folded away, its copy in Starred too
    press(page, "Meta+k")
    page.keyboard.type("course that closed last week")
    press(page, "Enter")
    until(
        page,
        f"document.querySelector(\"#panel-deadlines tr.sel[data-key='star:{ids()[PAST_REAL]}']\")",
    )
    assert group_of(page)[PAST_REAL] == ["Starred"]


# ---- programs only ------------------------------------------------------------------------------


@pytest.mark.parametrize("hash_", ["#deadlines", "#funded"])
def test_opportunities_and_funded_list_programs_only_in_their_groups(
    opener: Opener, hash_: str
) -> None:
    page = opener(hash_).page
    open_everything(page)
    people = {ids()[t] for t in (STAR_PERSON, EMAILED_PERSON, LEVEL_PERSON)}
    rows = layout(page)
    names = [r[1] for r in rows if r[0] == "grp"]
    assert names == [g for g in GROUP_ORDER if g in names]  # the order, and no other group
    for kind, text, key in rows:
        if kind == "row":
            assert not text.startswith("email ") and key not in people
    for gone in ("Emails in progress", "Done"):
        assert gone not in names


def test_every_starred_person_is_still_in_the_email_list(opener: Opener) -> None:
    page = opener("#email").page
    press(page, "End", "Enter")  # Ada has no address: she is under "Can't email yet"
    until(page, "document.querySelector('#panel-email td[aria-expanded=true]')")
    text = page.locator("#panel-email").inner_text()
    assert STAR_PERSON in text and EMAILED_PERSON in text
    ben = page.locator("#panel-email tr[data-nav]", has_text=EMAILED_PERSON)
    assert "Dec 10" in ben.locator("td.status").inner_text()  # when it was sent, and the follow-up


# ---- p says what the page does --------------------------------------------------------------------


@pytest.mark.parametrize("hash_", ["#deadlines", "#funded"])
def test_p_shows_the_starred_alone_and_then_everything(opener: Opener, hash_: str) -> None:
    """Turned round (D038, addendum 2): p said "Starred always sits on top here." """
    page = opener(hash_, st=state(*STARS, FUNDED_PAST)).page
    before = layout(page)
    pin = page.evaluate("() => localStorage.getItem('atelier.ui.v1')")
    press(page, "p")
    assert msg(page) == ""
    assert [r[1] for r in layout(page) if r[0] == "grp"] == ["Starred"]
    assert page.locator("#see .see-word").get_attribute("aria-pressed") == "true"
    press(page, "p")
    assert layout(page) == before
    assert page.evaluate("() => localStorage.getItem('atelier.ui.v1')") == pin  # never saved


# ---- Funded ------------------------------------------------------------------------------------------


def test_funded_says_one_passed_star_in_the_singular(opener: Opener) -> None:
    page = opener("#funded", st=state(*STARS, FUNDED_PAST)).page
    rows = layout(page)
    assert rows[0] == ["grp", "Starred", None]
    assert star_fold(page).inner_text() == "▸ 1 starred has passed · Enter lists them"
    assert FUNDED_OPEN in group_of(page)
    assert group_of(page)[FUNDED_PAST] == ["Passed"]  # D038: Funded lists its passed ones


# ---- Starred is never between two other groups -------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_every_star_is_on_top_and_in_its_own_place_at_any_width_or_filter(
    opener: Opener, width: int
) -> None:
    page = opener(st=state(*STARS, FUNDED_PAST), width=width).page
    stars = {*STARS, FUNDED_PAST}

    def check() -> None:
        open_everything(page)
        if star_fold(page).count() and "▸" in star_fold(page).inner_text():
            star_fold(page).locator("td").click()
        for text, where in group_of(page).items():
            assert (where[0] == "Starred" and len(where) == 2) == (text in stars), (text, where)

    check()
    press(page, "y")  # first-years only
    check()
    press(page, "y")
    press(page, "t")  # talks on
    check()
    page.evaluate("() => { location.hash = '#funded'; }")
    until(page, "!document.querySelector('#panel-deadlines').hidden")
    check()


# ---- QA fixes (2026-12-22): the jump, a search, undo and each tab's own fold -----------------------


def fold_dl_open(page: Any) -> str | None:
    td = page.locator(FOLDS).first
    return td.get_attribute("aria-expanded") if td.count() else None


def test_jumping_to_a_passed_star_only_lists_the_passed_stars(opener: Opener) -> None:
    """QA 1: the jump used to clear the filters and open "everything else" (953 -> 2,210 rows)."""
    page = opener().page
    set_folds(page, False)
    before = [r for r in layout(page) if r[0] != "fold"]
    press(page, "Meta+k")
    page.keyboard.type("course that closed last week")
    press(page, "Enter")
    until(
        page,
        f"document.querySelector(\"#panel-deadlines tr.sel[data-key='star:{ids()[PAST_REAL]}']\")",
    )
    assert fold_dl_open(page) == "false"  # the undated and the passed stay folded
    after = [r for r in layout(page) if r[0] != "fold"]
    listed = [r for r in after if r not in before]
    assert {r[1] for r in listed} == {PAST_REAL, PAST_ROLLING, PAST_CLOSED}  # only the fold opened
    assert [r for r in after if r in before] == before  # every other row and group as it was


def test_under_a_search_enter_on_the_fold_line_really_folds_them(opener: Opener) -> None:
    """QA 2: it read "Enter folds them" under a search, and Enter changed nothing."""
    page = opener().page
    page.fill("#search", "board marks closed")
    page.keyboard.press("Enter")
    until(page, f"document.querySelector('#panel-deadlines').textContent.includes({PAST_CLOSED!r})")
    assert star_fold(page).inner_text() == "▾ 1 starred has passed · Enter folds them"
    go_fold(page)
    press(page, "Enter")
    assert star_fold(page).inner_text() == "▸ 1 starred has passed · Enter lists them"
    assert group_of(page)[PAST_CLOSED] == ["Passed"]
    press(page, "Enter")
    assert star_fold(page).inner_text() == "▾ 1 starred has passed · Enter folds them"
    assert group_of(page)[PAST_CLOSED] == ["Starred", "Passed"]
    press(page, "Enter")  # folded under this search ...
    page.fill("#search", "")
    page.keyboard.press("Enter")
    until(page, "!document.querySelector('#search').value")
    assert star_fold(page).inner_text().startswith("▸ 3 starred have passed")
    page.fill("#search", "course that closed")  # ... a new search lists its matches again
    page.keyboard.press("Enter")
    until(page, f"document.querySelector('#panel-deadlines').textContent.includes({PAST_REAL!r})")
    assert star_fold(page).inner_text().startswith("▾ 1 starred has passed")


def test_undo_folds_what_enter_listed(opener: Opener) -> None:
    """QA 3: undo said "Undid: list the passed stars." and the fold stayed open."""
    page = opener().page
    go_fold(page)
    press(page, "Enter")
    assert group_of(page)[PAST_REAL] == ["Starred", "Passed"]
    press(page, "ControlOrMeta+z")
    assert msg(page) == "Undid: list the passed stars."
    assert star_fold(page).inner_text().startswith("▸ 3 starred have passed")
    assert group_of(page)[PAST_REAL] == ["Passed"]
    press(page, "ControlOrMeta+Shift+z")
    assert star_fold(page).inner_text().startswith("▾ 3 starred have passed")


def test_undoing_a_jump_folds_the_passed_stars_again(opener: Opener) -> None:
    page = opener().page
    set_folds(page, False)
    press(page, "Meta+k")
    page.keyboard.type("course that closed last week")
    press(page, "Enter")
    until(
        page,
        f"document.querySelector(\"#panel-deadlines tr.sel[data-key='star:{ids()[PAST_REAL]}']\")",
    )
    press(page, "ControlOrMeta+z")
    assert msg(page) == "Undid: jump."
    assert star_fold(page).inner_text().startswith("▸ 3 starred have passed")


def test_opportunities_and_funded_each_keep_their_own_fold(opener: Opener) -> None:
    """QA 8: one flag opened the fold on both tabs."""
    page = opener(st=state(*STARS, FUNDED_PAST)).page
    go_fold(page)
    press(page, "Enter")
    assert star_fold(page).inner_text().startswith("▾ 4 starred have passed")
    page.evaluate("() => { location.hash = '#funded'; }")
    until(page, "document.querySelector('.panel:not([hidden]) td[data-action=fold-star]')")
    until(page, "!document.querySelector('#panel-deadlines tr.fold-row td[data-action=fold-dl]')")
    assert star_fold(page).inner_text() == "▸ 1 starred has passed · Enter lists them"
    page.evaluate("() => { location.hash = '#deadlines'; }")
    until(page, "document.querySelector('#panel-deadlines td[data-action=fold-dl]')")
    assert star_fold(page).inner_text().startswith("▾ 4 starred have passed")
