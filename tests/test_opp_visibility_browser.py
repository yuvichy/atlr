"""Nothing hides on Opportunities (DESIGN.md 30-31): events you apply to (hackathons, conferences,
schools) are programs, every dated open program sits in its date group whatever its relevance,
the Funded tab keeps the catalogue's travel tag, a past or closed program (not a rolling one) is
never "Next few weeks", open stars are pinned and passed ones fold under Starred (DESIGN.md 33),
and the sidebar lists one row per program.

Headless Chromium on a file:// site with fake data; the clock is pinned to Thu 17 Dec 2026,
noon in Chicago (``CLOCK``)."""

import time
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F
from site_demo import TODAY, person, program
from v6_helpers import (
    Loaded,
    launch,
    open_url,
    patch_items,
    press,
    ready,
    write,
    write_v6,
)

from atelier.models import DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)

HACK = "Fake Hacks 2027"
SCHOOL = "Quantum summer school on fake qubits"
TALK = "Seminar: a fake speaker on fake topics"
CAMPUS = "Fake fellowships tea and soup"
PLAIN = "Fake summer research program"
PICKED = "Picked research award"
UNDATED = "Undated fake fellowship"
CLOSED = "Closed fake internship"
PAST_STATUS = "Past-status fake program"
STAR_OPEN = "Starred open program"
STAR_PAST = "Starred passed program"
NOT_DOING = "Not doing fake program"
GENERIC = "Volunteer"
GENERIC_ORG = "Fake Org Germany"
DUE_A = "BlueFake Impact: Fake Safety course"
DUE_B = "BlueFake Fake Safety course"
DUE_ORG = "BlueFake Impact"
TWIN_A = "Chapter Leader"
TWIN_B = "Chapter Leader (second listing)"
TODAY_A = "Fake program closing today A"
TODAY_B = "Fake program closing today B"
# Funded reads the catalogue's travel tag, as on dev (DESIGN.md 31 reverted)
F_TAGGED = "Travel-tagged fake conference"
F_UNTAGGED = "Untagged fake conference that mentions travel grants"
# a starred program the data marks as rolling, whose aggregator date (unconfirmed) has gone by
STAR_ROLLING = "Starred rolling fake fellowship"
SHARED_URL = "https://college.example.edu/fake-research-opportunities"
SHARED_A = "Fake developmental biology fellowship"
SHARED_B = "Fake fenwick neuro internship"
SAME_T = "Fake research award"
UNC = "Unconfirmed fake program"
# closed per the board, but its only date is unconfirmed: an unconfirmed date never closes it
CLOSED_UNC = "Closed-board fake internship with an unconfirmed date"


def _day(n: int) -> date:
    return TODAY + timedelta(days=n)


def items() -> list[Opportunity]:
    real = DeadlineKind.REAL

    def dated(title: str, kind: OppType, n: int) -> Opportunity:
        return program(title, kind, deadline=_day(n), deadline_kind=real)

    out = [
        dated(HACK, OppType.EVENT, 3),
        dated(TODAY_A, OppType.POSITION, 0),
        dated(TODAY_B, OppType.POSITION, 0),
        dated(SCHOOL, OppType.EVENT, 19),
        dated(TALK, OppType.EVENT, 2),
        dated(CAMPUS, OppType.EVENT, 20),
        dated(PLAIN, OppType.POSITION, 16),
        dated(PICKED, OppType.FUNDING, 5),
        program(UNDATED, OppType.POSITION),
        dated(CLOSED, OppType.POSITION, 24),
        dated(PAST_STATUS, OppType.POSITION, 30),
        dated(STAR_OPEN, OppType.POSITION, 17),
        dated(STAR_PAST, OppType.POSITION, -7),
        dated(NOT_DOING, OppType.POSITION, 2),
        dated(GENERIC, OppType.POSITION, 50),
        dated(DUE_A, OppType.POSITION, 4),
        dated(DUE_B, OppType.POSITION, 4),
        dated(TWIN_A, OppType.POSITION, 5),
        dated(TWIN_B, OppType.POSITION, 5),
        dated(F_TAGGED, OppType.EVENT, 60),
        dated(F_UNTAGGED, OppType.EVENT, 61),
        program(
            STAR_ROLLING, OppType.FUNDING, deadline=_day(-1), deadline_kind=DeadlineKind.UNCONFIRMED
        ),
        dated(SHARED_A, OppType.FUNDING, 6),
        dated(SHARED_B, OppType.POSITION, 6),
        program(SAME_T + " one", OppType.FUNDING, deadline=_day(6), deadline_kind=real),
        program(SAME_T + " two", OppType.FUNDING, deadline=_day(6), deadline_kind=real),
        program(UNC, OppType.POSITION, deadline=_day(6), deadline_kind=DeadlineKind.UNCONFIRMED),
        program(
            CLOSED_UNC, OppType.POSITION, deadline=_day(26), deadline_kind=DeadlineKind.UNCONFIRMED
        ),
        person("Azra Fakeperson", "physics", 0.9),
        person("Zach Fakeperson", "physics", 0.8),
        person("Cy Fakeperson", "physics", 0.7),
    ]
    return out


FIELDS: dict[str, dict[str, Any]] = {
    HACK: {"opp_type": "hackathon", "category": "competition", "origin": "parser"},
    SCHOOL: {"opp_type": "course", "category": None, "origin": "catalogue"},
    TALK: {
        "opp_type": "other",
        "speakers": ["A Speaker"],
        "sources": ["UChicago events calendar"],
    },
    CAMPUS: {"opp_type": "fellowship", "category": "campus_event"},
    PICKED: {"rec_level": "red", "rec_why": "closes soon"},
    CLOSED: {"open_status": "closed"},
    CLOSED_UNC: {"open_status": "closed"},
    PAST_STATUS: {"status": "past"},
    GENERIC: {"organisation": GENERIC_ORG},
    DUE_A: {"organisation": None},
    DUE_B: {"organisation": DUE_ORG, "application": True, "stage": "not_started"},
    TWIN_A: {"organisation": "Org One"},
    TWIN_B: {"title": TWIN_A, "organisation": "Org Two"},
    F_TAGGED: {"category": "travel", "opp_type": "conference_travel"},
    F_UNTAGGED: {"description": "Annual meeting. Travel grants cover airfare and lodging."},
    STAR_ROLLING: {"open_status": "rolling"},
    SHARED_A: {"source_urls": [SHARED_URL]},
    SHARED_B: {"source_urls": [SHARED_URL]},
    SAME_T + " one": {"title": SAME_T, "organisation": "Org Three", "source_urls": [SHARED_URL]},
    SAME_T + " two": {"title": SAME_T, "organisation": "Org Four", "source_urls": [SHARED_URL]},
}


def _patch(rows: list[dict[str, Any]]) -> None:
    by = {r["title"]: r for r in rows}
    for title, change in FIELDS.items():
        by[title].update(change)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("oppvis") / "site"
    write(out, items())
    patch_items(out, _patch)
    return out


@pytest.fixture(scope="module")
def v6_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("oppvis6") / "site").parent


def ids() -> dict[str, str]:
    out: dict[str, str] = {}
    for i in items():
        out.setdefault(i.title, i.id)
    return out


def state() -> dict[str, Any]:
    i = ids()
    star = {"star": True, "star_at": "2026-12-16T10:00:00Z"}
    return {
        "version": 2,
        "items": {
            i[STAR_OPEN]: dict(star),
            i[STAR_PAST]: dict(star),
            i[DUE_A]: dict(star),
            i[NOT_DOING]: {"nfm": True},
        },
    }


@pytest.fixture
def opener(browser: Any, site: Path, v6_site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(
        hash_: str = "#deadlines",
        st: dict[str, Any] | None = None,
        v6: bool = False,
        height: int = 900,
    ) -> Loaded:
        root = v6_site if v6 else site
        loaded = open_url(
            browser,
            (root / "index.html").as_uri() + hash_,
            state=st if st is not None else state(),
            init=NOTICES,
            height=height,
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


GROUPS = """p => { const res = []; let cur = null;
  for (const r of document.querySelectorAll(`#panel-${p} tbody tr`)) {
    if (r.classList.contains('grp')) { cur = [r.querySelector('.grp-name').textContent, []];
      res.push(cur); continue; }
    if (cur && r.dataset.nav !== undefined && !r.classList.contains('fold-row')) {
      const t = r.querySelector('td.program, td.title, td.name');
      const own = t && (t.querySelector('.pt') || t.firstChild || t);
      cur[1].push(own ? own.textContent.trim() : ''); } }
  return res; }"""


def groups(page: Any, panel: str = "deadlines") -> dict[str, list[str]]:
    return {name: rows for name, rows in page.evaluate(GROUPS, panel)}


def shown(page: Any, panel: str = "deadlines") -> list[str]:
    return [t for rows in groups(page, panel).values() for t in rows]


def due_rows(page: Any) -> list[str]:
    rows: list[str] = page.evaluate(
        "() => [...document.querySelectorAll('#due-list .due-row')].map(r => r.textContent)"
    )
    return rows


def open_fold(page: Any) -> None:
    """List what folds: the undated, next year's and the passed, a line each (D119, D130)."""
    shut = "#panel-deadlines tr.fold-row td[data-action=fold-dl][aria-expanded=false]"
    while page.locator(shut).count():
        page.locator(shut).first.click()


def open_star_fold(page: Any) -> None:
    """List the passed stars: they fold under Starred, never into "Passed" (DESIGN.md 33)."""
    page.click("#panel-deadlines tr.fold-row td[data-action=fold-star]")
    until(
        page,
        "document.querySelector('#panel-deadlines td[data-action=fold-star][aria-expanded=true]')",
    )


# ---- events you apply to are programs ---------------------------------------------------------


def test_hackathons_and_schools_are_programs_but_talks_stay_out(opener: Opener) -> None:
    page = opener().page
    g = groups(page)
    assert HACK in g["Closing this week"]
    assert SCHOOL in g["Next few weeks"]
    everything = shown(page)
    assert TALK not in everything
    assert CAMPUS not in everything  # a campus event more than ACT_DAYS away
    press(page, "t")  # talks on: every campus event comes back (a talk only on a lens match)
    until(page, f"document.querySelector('#panel-deadlines').textContent.includes({CAMPUS!r})")


def test_the_sidebar_counts_hackathons_and_the_lead_line_names_yours(opener: Opener) -> None:
    page = opener().page
    due = " | ".join(due_rows(page))
    assert HACK in due
    assert TALK not in due
    lead = page.inner_text("#lens-strip .lead")
    # P6 (DESIGN.md 38): one item, the soonest that is yours (here a star), never the soonest
    # row of the table (a hackathon closing today) and no "then …" tail
    assert lead == f"next for you: {DUE_A} · Dec 21 · 4 days"
    assert HACK not in lead and TODAY_A not in lead and "then" not in lead


# ---- every dated open program is in a date group ----------------------------------------------


def test_every_dated_open_program_is_in_its_date_group_without_a_pick(opener: Opener) -> None:
    page = opener().page
    g = groups(page)
    assert PICKED in g["Closing this week"]
    assert PLAIN in g["Next few weeks"]  # no rec_level, yet not folded away
    assert any(t.endswith(GENERIC) for t in g["Later"])
    assert UNDATED not in shown(page)  # undated ones fold
    # D130, turned round: the undated and the passed shared one line, "everything else"
    folds = page.locator("#panel-deadlines td[data-action=fold-dl]").all_inner_texts()
    assert [f.split(" · ")[0].split(" ", 2)[2] for f in folds] == [
        "with no date announced",
        "passed",
    ]
    open_fold(page)
    assert UNDATED in groups(page)["Not announced"]


# ---- Funded: the catalogue's travel tag, as on dev ---------------------------------------------


def funded_rows(page: Any) -> dict[str, str]:
    out: dict[str, str] = page.evaluate(
        """() => Object.fromEntries([...document.querySelectorAll(
          '.panel:not([hidden]) tr[data-nav]:not(.fold-row)')].map((r) => {
            const t = r.querySelector('td.program');
            return [(t.firstChild ? t.firstChild.textContent : t.textContent).trim(),
              [...r.querySelectorAll('td.perks .perk')].map((c) => c.textContent).join(', ')];
          }))"""
    )
    return out


def test_funded_keeps_the_catalogues_travel_tag(opener: Opener) -> None:
    # The wording heuristic (DESIGN.md 31) kept dropping real programs whose travel is paid;
    # the travel tag stands until a page reading says otherwise.
    page = opener("#funded").page
    rows = funded_rows(page)
    assert rows[F_TAGGED] == "travel"
    assert F_UNTAGGED not in rows
    assert page.locator("#subtab-funded .subtab-n").inner_text() == str(len(rows))


# ---- past, closed and starred -----------------------------------------------------------------


def test_a_past_or_closed_program_is_never_in_an_open_date_group(opener: Opener) -> None:
    page = opener().page
    g = groups(page)
    open_rows = [t for k in ("Closing this week", "Next few weeks", "Later") for t in g.get(k, [])]
    assert CLOSED not in open_rows and PAST_STATUS not in open_rows
    open_fold(page)
    passed = groups(page).get("Passed", [])
    assert CLOSED in passed and PAST_STATUS in passed


def test_a_closed_status_on_an_unconfirmed_date_does_not_pass_it(opener: Opener) -> None:
    page = opener().page
    assert CLOSED_UNC in groups(page)["Next few weeks"]
    open_fold(page)
    assert CLOSED_UNC not in groups(page).get("Passed", [])


def test_an_open_star_is_listed_on_top_and_a_passed_one_folds_under_it(opener: Opener) -> None:
    page = opener().page
    g = groups(page)
    assert STAR_OPEN in g["Starred"]
    assert STAR_PAST not in g["Starred"]
    open_fold(page)
    assert STAR_PAST in groups(page)["Passed"]  # D038, turned round: its place in the table too
    open_star_fold(page)
    assert STAR_PAST in groups(page)["Starred"]


def test_a_rolling_star_with_a_gone_by_unconfirmed_date_stays_under_starred(opener: Opener) -> None:
    # DESIGN.md 33 amends 32: its listed date has gone by, so it folds with the passed stars
    # (the page never opens on a greyed row); D038: the table lists it under "Passed" as well
    st = state()
    st["items"][ids()[STAR_ROLLING]] = {"star": True, "star_at": "2026-12-16T10:00:00Z"}
    page = opener(st=st).page
    open_fold(page)
    assert STAR_ROLLING in groups(page)["Passed"]
    open_star_fold(page)
    assert STAR_ROLLING in groups(page)["Starred"]


def test_d038_people_have_a_starred_section_and_p_shows_it_alone(
    browser: Any, tmp_path: Path
) -> None:
    """Ledger D038, turned round on 2026-12-22: it was "starred first", on by
    default. The complete table keeps the starred rows in their own place."""
    o = open_url(browser, F.write_research(tmp_path / "site").as_uri() + "#people", state=F.state())
    page = o.page
    keys = "[...document.querySelectorAll('#panel-people tr.prow')].map((r) => r.dataset.key)"
    first = page.evaluate(keys)
    assert [k.startswith("star:") for k in first[:5]] == [True] * 4 + [False]
    assert F.PEOPLE["nolab"] in first and "star:" + F.PEOPLE["nolab"] in first
    press(page, "p")
    assert page.evaluate(keys) == first[:4]
    o.context.close()


def test_a_saved_starred_first_off_leaves_opportunities_pinning_open_stars(
    opener: Opener,
) -> None:
    # both rules at once: People's "starred first" is remembered (the People audit), while
    # Opportunities pins its own open stars and folds a passed star under them (DESIGN.md 33)
    page = opener("#people").page
    press(page, "p")
    assert "[ ] starred first" in page.inner_text("#pin")
    page.reload()
    ready(page)
    assert "[ ] starred first" in page.inner_text("#pin")  # the off choice is kept
    page.evaluate("() => { location.hash = '#deadlines'; }")
    until(page, "!document.querySelector('#panel-deadlines').hidden")
    until(page, "document.querySelector('#panel-deadlines tr.grp')")
    g = groups(page)
    assert STAR_OPEN in g["Starred"]
    assert STAR_PAST not in g["Starred"]
    open_star_fold(page)
    assert STAR_PAST in groups(page)["Starred"]


# ---- the sidebar: one row per program ---------------------------------------------------------


def test_due_soon_lists_a_program_once_however_it_is_titled(opener: Opener) -> None:
    page = opener().page
    due = due_rows(page)
    assert sum(1 for r in due if "Fake Safety course" in r) == 1
    # same title, two organizations: two programs, each named with its organization
    twins = [r for r in due if TWIN_A in r]
    assert len(twins) == 2


def test_closing_this_week_drops_not_doing_and_dismissed(opener: Opener) -> None:
    i = ids()
    st = state()
    st["items"][i[HACK]] = {"nfm": True}
    page = opener(st=st).page
    due = " | ".join(due_rows(page))
    assert NOT_DOING not in due and HACK not in due


def test_a_generic_title_is_named_with_its_organization(opener: Opener) -> None:
    page = opener().page
    assert f"{GENERIC_ORG}: {GENERIC}" in groups(page)["Later"]
    assert f"Org One: {TWIN_A}" in " | ".join(due_rows(page))


def test_two_programs_on_one_listing_page_both_show(opener: Opener) -> None:
    due = " | ".join(due_rows(opener(height=1300).page))  # D137: a reason under each takes a line
    assert SHARED_A in due and SHARED_B in due  # closing this week, same page, other words
    assert due.count(SAME_T) == 2  # same title, two organizations


def test_your_own_items_are_never_merged_with_each_other(opener: Opener) -> None:
    i = ids()
    st = state()
    star = {"star": True, "star_at": "2026-12-16T10:00:00Z"}
    for title in (SHARED_A, SHARED_B):
        st["items"][i[title]] = dict(star)
    st["items"][i[SAME_T + " one"]] = dict(star)
    st["items"][i[SAME_T + " two"]] = dict(star)
    due = " | ".join(due_rows(opener(st=st).page))
    assert SHARED_A in due and SHARED_B in due
    assert due.count(SAME_T) == 2


def test_an_unconfirmed_date_in_closing_this_week_says_so(opener: Opener) -> None:
    page = opener(height=1300).page
    row = page.locator("#due-list .due-row", has_text=UNC)
    # P7 (DESIGN.md 39): the tables' hung "~", never a "?"
    when = row.locator(".due-when")
    assert "?" not in when.inner_text()
    assert when.evaluate("e => getComputedStyle(e, '::before').content") == '"~"'
    assert "unconfirmed" in (row.get_attribute("aria-label") or "")
