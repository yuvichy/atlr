"""v18 (DESIGN.md 19-21): starred opportunities pinned on top, To do and Done on one page, and
one "not doing" mark (d) for every kind of row. Headless Chromium, a file:// site, the clock
pinned to Thu 17 Dec 2026, noon in Chicago."""

import json
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    URGENT,
    Loaded,
    details,
    ids_of,
    iso_days_ago,
    launch,
    open_url,
    press,
    ready,
    v6_items,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
PLANNED = "Second-year research fellowship"
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("v18") / "site").parent


def due_state() -> dict[str, Any]:
    """v6_state (Rainier Ortega emailed 9 days ago: a follow-up due) plus a starred program due
    in 4 days and an application in progress due the same day."""
    state = v6_state()
    i = ids_of(v6_items())
    state["items"][i[URGENT]] = {"star": True, "star_at": iso_days_ago(1)}
    state["items"][i[PLANNED]] = {"app": "planning", "dates": {"planning": iso_days_ago(2)}}
    return state


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(
        hash_: str = "",
        state: dict[str, Any] | None = None,
        width: int = 1440,
        height: int = 900,
        init: str | None = NOTICES,
        **kw: Any,
    ) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            state=due_state() if state is None else state,
            width=width,
            height=height,
            init=init,
            **kw,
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


def stored_items(page: Any) -> Any:
    return json.loads(page.evaluate("localStorage.getItem('atelier.status.v2') || 'null'"))["items"]


def groups(page: Any, panel: str) -> list[tuple[str, list[str]]]:
    out = page.evaluate(
        """p => { const res = []; let cur = null;
             for (const r of document.querySelectorAll(`#panel-${p} tbody tr`)) {
               if (r.classList.contains('grp')) { cur = [r.querySelector('.grp-name').textContent, []];
                 res.push(cur); continue; }
               if (cur && r.dataset.nav !== undefined) {
                 const t = r.querySelector('td.program, td.title, td.name');
                 cur[1].push(t ? (t.firstChild ? t.firstChild.textContent : t.textContent).trim() : ''); } }
             return res; }""",
        panel,
    )
    return [(n, rows) for n, rows in out]


def cursor_title(page: Any) -> str:
    title: str = page.evaluate(
        """() => { const r = document.querySelector('.panel:not([hidden]) tr.sel');
             const t = r && r.querySelector('td.program, td.title, td.name');
             return t ? (t.firstChild ? t.firstChild.textContent : t.textContent).trim() : ''; }"""
    )
    return title


def go_to_program(page: Any, title: str) -> None:
    for _ in range(80):
        if cursor_title(page).startswith(title):
            return
        press(page, "ArrowDown")
    raise AssertionError(f"{title} not reachable")


# ---- starred opportunities are pinned on top --------------------------------------------------


def test_D116_a_starred_opportunity_shows_on_top_and_stays_in_its_place(opener: Opener) -> None:
    page = opener("#deadlines", state=v6_state()).page
    i = ids_of(v6_items())
    assert groups(page, "deadlines")[0][0] == "Closing this week"
    assert page.locator("#pin").is_hidden()  # Opportunities pins starred rows itself
    go_to_program(page, PLANNED)
    press(page, "x")
    assert stored_items(page)[i[PLANNED]]["star"] is True
    first = groups(page, "deadlines")[0]
    assert first[0] == "Starred" and [r[: len(PLANNED)] for r in first[1]] == [PLANNED]
    # turned round (ledger D082, D038): no line says so, its row stays and so does the cursor
    assert page.inner_text("#msg") == ""
    assert cursor_title(page).startswith(PLANNED)
    assert any(r.startswith(PLANNED) for r in dict(groups(page, "deadlines"))["Closing this week"])
    page.locator(f"#panel-deadlines tr[data-key='{i[PLANNED]}'] td.program").click()
    press(page, "x")
    assert groups(page, "deadlines")[0][0] == "Closing this week"
    assert any(r.startswith(PLANNED) for r in dict(groups(page, "deadlines"))["Closing this week"])
    assert page.inner_text("#msg") == ""
    press(page, "ControlOrMeta+z")  # undo: starred again
    assert groups(page, "deadlines")[0][0] == "Starred"


def test_starred_opportunities_are_sorted_by_deadline(opener: Opener) -> None:
    state = v6_state()
    dated = sorted(
        (
            x
            for x in v6_items()
            if x.type != "lab" and x.deadline and str(x.deadline) >= "2026-12-18"
        ),
        key=lambda x: str(x.deadline),
    )
    later, sooner = dated[-1], dated[0]
    for x in (later, sooner):
        state["items"][x.id] = {"star": True, "star_at": iso_days_ago(1)}
    page = opener("#deadlines", state=state).page
    name, rows = groups(page, "deadlines")[0]
    at = [next(n for n, r in enumerate(rows) if r.startswith(x.title)) for x in (sooner, later)]
    assert name == "Starred" and at[0] < at[1]


def test_a_starred_opportunity_whose_date_passed_leaves_the_starred_group(opener: Opener) -> None:
    """v18 QA: the passed stars (the oldest dates) sat on top of the page, above what is still
    open. v20: only an open star is pinned; a passed one is in Passed."""
    state = v6_state()
    by = {x.title: x for x in v6_items()}
    passed, open_ = by[PLANNED], by["Summer Undergraduate Research in Quantum"]  # Dec 21, Jan 20
    for x in (passed, open_):
        state["items"][x.id] = {"star": True, "star_at": iso_days_ago(1)}
    clock = datetime(2026, 12, 25, 18, 0, tzinfo=UTC)
    page = opener("#deadlines", state=state, clock=clock).page
    name, rows = groups(page, "deadlines")[0]
    assert name == "Starred"
    assert any(r.startswith(open_.title) for r in rows)
    assert not any(r.startswith(passed.title) for r in rows)


def test_the_to_do_band_names_missed_rows(opener: Opener) -> None:
    """v18 QA: "nothing left to do" above a Missed group read as a contradiction."""
    state = v6_state()
    state["items"][ids_of(v6_items())[PLANNED]] = {"star": True, "star_at": iso_days_ago(1)}
    clock = datetime(2026, 12, 25, 18, 0, tzinfo=UTC)
    page = opener("#todo", state=state, clock=clock).page
    lead = page.inner_text("#lens-strip .lead")
    assert lead.endswith(" missed") and "nothing left to do" not in lead


# ---- one "not doing" mark (d) for every kind of row ------------------------------------------
#
# Any row can be marked as one you are not doing.

ND_FOLD = "tr.nd-fold td"


def nd_fold(page: Any, panel: str) -> Any:
    return page.locator(f"#panel-{panel} {ND_FOLD}")


def keys_in(page: Any, panel: str) -> list[str]:
    out: list[str] = page.eval_on_selector_all(
        f"#panel-{panel} tbody tr[data-nav]", "rs => rs.map(r => r.dataset.key)"
    )
    return out


def test_d_on_an_opportunity_folds_it_into_not_doing_and_undoes(opener: Opener) -> None:
    state = v6_state()
    i = ids_of(v6_items())
    page = opener("#deadlines", state=state).page
    assert nd_fold(page, "deadlines").count() == 0
    go_to_program(page, PLANNED)
    press(page, "d")
    assert stored_items(page)[i[PLANNED]]["nfm"] is True  # the stored field stays nfm
    assert page.inner_text("#msg") == "Not doing · moved to Not doing at the bottom"
    fold = nd_fold(page, "deadlines")
    assert fold.inner_text().startswith("▸ Not doing (1)")
    assert fold.get_attribute("aria-expanded") == "false"
    assert i[PLANNED] not in keys_in(page, "deadlines")  # folded away
    assert not cursor_title(page).startswith(PLANNED)  # the cursor keeps its place
    # the fold is the last row of the page; Enter lists it, ← folds it, → lists it again
    press(page, "End")
    assert page.evaluate("document.querySelector('#panel-deadlines tr.sel').dataset.key") == (
        "fold:notdoing"
    )
    press(page, "Enter")
    assert i[PLANNED] in keys_in(page, "deadlines")
    assert keys_in(page, "deadlines")[-1] == i[PLANNED]
    assert nd_fold(page, "deadlines").get_attribute("aria-expanded") == "true"
    press(page, "ArrowLeft")
    assert i[PLANNED] not in keys_in(page, "deadlines")
    press(page, "ArrowRight")
    assert i[PLANNED] in keys_in(page, "deadlines")
    press(page, "ControlOrMeta+z")  # back where it was
    assert nd_fold(page, "deadlines").count() == 0
    assert stored_items(page).get(i[PLANNED], {}).get("nfm", False) is False


def test_not_doing_wins_over_a_star(opener: Opener) -> None:
    state = v6_state()
    i = ids_of(v6_items())
    state["items"][i[URGENT]] = {"star": True, "nfm": True, "nfm_at": iso_days_ago(1)}
    page = opener("#deadlines", state=state).page
    assert "Starred" not in [g[0] for g in groups(page, "deadlines")]
    assert nd_fold(page, "deadlines").inner_text().startswith("▸ Not doing (1)")
    # and on To do it is finished as skipped, out of the open list and of Due soon
    todo = opener("#todo", state=state).page
    done = dict(groups(todo, "todo"))["Done"]
    assert URGENT in done
    row = todo.locator("#panel-todo tr.done-row", has_text=URGENT)
    assert row.locator("td.step").inner_text() == "skipped"
    assert "is-skipped" in (row.get_attribute("class") or "")
    assert URGENT not in todo.inner_text("#due-list")


def test_d_on_a_person_folds_them_on_people_starred_and_email_list(opener: Opener) -> None:
    i = ids_of(v6_items())
    page = opener("#starred", state=v6_state()).page
    before = page.inner_text("#count-starred")
    key = page.evaluate("document.querySelector('#panel-starred tr.sel').dataset.key")
    press(page, "d")
    assert stored_items(page)[key]["nfm"] is True
    assert key not in keys_in(page, "starred")
    assert nd_fold(page, "starred").inner_text().startswith("▸ Not doing (1)")
    assert int(page.inner_text("#count-starred")) == int(before) - 1  # out of the counts
    for where in ("#people", "#email"):
        other = opener(where, state=json_state(page)).page
        panel = where[1:]
        assert key not in keys_in(other, panel)
        assert nd_fold(other, panel).inner_text().startswith("▸ Not doing (1)")
    # Rainier Ortega's follow-up leaves Due soon once he is not doing
    rainier = opener("#people").page
    assert "Rainier Ortega" in rainier.inner_text("#due-list")
    state = v6_state()
    state["items"][i["Rainier Ortega"]]["nfm"] = True
    gone = opener("#people", state=state).page
    assert "Rainier Ortega" not in gone.inner_text("#due-list")


def json_state(page: Any) -> dict[str, Any]:
    state: dict[str, Any] = json.loads(page.evaluate("localStorage.getItem('atelier.status.v2')"))
    return state


def test_d_on_a_to_do_skips_it_into_done_and_d_there_brings_it_back(opener: Opener) -> None:
    i = ids_of(v6_items())
    page = opener("#todo").page
    assert URGENT in page.inner_text("#due-list")
    for _ in range(10):
        if cursor_title(page) == URGENT:
            break
        press(page, "ArrowDown")
    assert cursor_title(page) == URGENT
    press(page, "d")
    assert stored_items(page)[i[URGENT]]["nfm"] is True
    assert page.inner_text("#msg") == "Not doing · moved to Done, marked skipped"
    row = page.locator("#panel-todo tr.done-row", has_text=URGENT)
    assert row.locator("td.step").inner_text() == "skipped"
    assert URGENT not in page.inner_text("#due-list")
    # d on the skipped row in Done: back to do
    press(page, "Home")
    for _ in range(12):
        if cursor_title(page) == URGENT:
            break
        press(page, "ArrowDown")
    assert "done-row" in page.evaluate("document.querySelector('#panel-todo tr.sel').className")
    press(page, "d")
    assert not stored_items(page)[i[URGENT]].get("nfm")
    assert page.locator("#panel-todo tr.done-row", has_text=URGENT).count() == 0


def test_d_on_an_application_moves_it_to_not_applying(opener: Opener) -> None:
    i = ids_of(v6_items())
    page = opener("#applications").page
    assert PLANNED in page.inner_text("#due-list")
    count = page.inner_text("#count-applications")
    page.locator(f"#panel-applications tr[data-key='{i[PLANNED]}'] td.program").click()
    press(page, "d")
    assert stored_items(page)[i[PLANNED]]["nfm"] is True
    assert "moved to Not applying" in page.inner_text("#msg")
    fold = nd_fold(page, "applications")
    assert fold.inner_text().startswith("▸ Not applying (1)")
    assert i[PLANNED] not in keys_in(page, "applications")
    assert page.inner_text("#count-applications") != count
    assert PLANNED not in page.inner_text("#due-list")
    fold.click()
    assert i[PLANNED] in keys_in(page, "applications")


def test_d_on_a_due_soon_row_marks_the_thing_behind_it(opener: Opener) -> None:
    i = ids_of(v6_items())
    page = opener("#people").page
    page.locator(f"#due-list .due-row[data-key='{i[URGENT]}']").focus()
    press(page, "d")
    assert stored_items(page)[i[URGENT]]["nfm"] is True
    assert page.locator(f"#due-list .due-row[data-key='{i[URGENT]}']").count() == 0
    assert "Not doing" in page.inner_text("#msg")
    # the focus stays in Due soon
    assert page.evaluate("document.activeElement.closest('#due') !== null")
    press(page, "ControlOrMeta+z")
    assert page.locator(f"#due-list .due-row[data-key='{i[URGENT]}']").count() == 1


def test_the_details_panel_has_a_not_doing_button(opener: Opener) -> None:
    i = ids_of(v6_items())
    page = opener("#deadlines", state=v6_state()).page
    go_to_program(page, PLANNED)
    details(page)
    button = page.locator("#detail .act[data-act='not-doing']")
    assert button.inner_text() == "d not doing"
    assert button.get_attribute("aria-pressed") == "false"
    button.click()
    assert stored_items(page)[i[PLANNED]]["nfm"] is True
    # the row stays under the cursor and in the panel: its section lists
    assert page.locator("#detail .act[data-act='not-doing']").get_attribute("aria-pressed") == (
        "true"
    )
    assert i[PLANNED] in keys_in(page, "deadlines")
    assert "not doing since" in page.inner_text("#detail") or "marked" in page.inner_text("#detail")


def test_the_keys_sheet_and_footer_say_d_is_not_doing(opener: Opener) -> None:
    page = opener("#people").page
    assert "d not doing" in page.inner_text("#keys")
    press(page, "?")
    sheet = page.inner_text("#help-box")  # P2: a line for d, and Due soon says d works there
    assert "Not doing\nd\nthe row folds" in sheet and "d marks one not doing" in sheet
    todo = opener("#todo").page
    assert "d not doing" in todo.inner_text("#keys")
