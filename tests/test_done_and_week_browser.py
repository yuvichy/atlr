"""The Done section of To do (finished applications, to-dos and replied people, newest first;
v18 folded the Done tab into To do) and the "Next 7 days" strip on To do. Headless Chromium, a file:// site, the clock pinned to 2026-12-17."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    URGENT,
    URGENT_APPLIED,
    Loaded,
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


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("done") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(query: str = "", state: dict[str, Any] | None = None, width: int = 1440) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + query,
            state=state or v6_state(),
            width=width,
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def ids() -> dict[str, str]:
    return {i.title: i.id for i in v6_items()}


DONE_ROWS = "#panel-todo tr.grp-done ~ tr[data-nav]:not(.fold-row)"


def rows(page: Any) -> list[list[str]]:
    """The Done section's rows as [what, status, finished] (the ✓ column dropped)."""
    out: list[list[str]] = page.eval_on_selector_all(
        DONE_ROWS,
        """rs => rs.map(r => ['program', 'step', 'left'].map(
             c => (r.querySelector('td.' + c) || {textContent: ''}).textContent.trim()))""",
    )
    return out


def unfold(page: Any) -> None:
    if page.locator("#panel-todo tr.fold-row").count():
        page.locator("#panel-todo tr.fold-row td").click()


def test_done_is_the_last_section_of_the_to_do_page(opener: Opener) -> None:
    # v18: To do and Done are one page, two sections
    state = v6_state()
    state["items"][ids()[URGENT]] = {"star": True, "done": True, "done_at": iso_days_ago(1)}
    page = opener("", state).page
    tabs = page.locator("#subtabs .subtab:not([hidden]) .subtab-name")
    press(page, "2")
    assert tabs.all_inner_texts() == ["To do", "Applications"]
    heads = page.locator("#panel-todo tr.grp .grp-name").all_inner_texts()
    assert heads[-1] == "Done"
    assert page.locator("#panel-todo tr.grp-done").count() == 1
    assert URGENT in [r[0] for r in rows(page)]
    # the ticked to-do sits only in the Done section, not twice
    assert page.locator("#panel-todo tr[data-nav]", has_text=URGENT).count() == 1
    # #done (old links, the Mac menu) lands on To do with the cursor on the newest finished row
    done = opener("#done", state).page
    assert done.locator("#panel-todo").is_visible()
    assert done.evaluate("location.hash") == "#todo"
    first = done.locator(DONE_ROWS).first
    assert first.get_attribute("aria-selected") == "true"
    assert done.locator("#tab-todo").get_attribute("aria-selected") == "true"
    # h hides the section with the ticked to-dos (the old hide-done switch)
    press(done, "h")
    assert done.locator("#panel-todo tr.grp-done").count() == 0
    press(done, "h")
    assert done.locator("#panel-todo tr.grp-done").count() == 1


def test_the_done_header_names_its_own_columns(opener: Opener) -> None:
    """v18 QA: the table's header says "next step" and "left"; under Done those columns hold the
    status word and the day it finished, so the Done row names them, in line with the cells."""
    state = v6_state()
    state["items"][ids()[URGENT]] = {"star": True, "done": True, "done_at": iso_days_ago(1)}
    page = opener("#todo", state).page
    head = page.locator("#panel-todo tr.grp-done")
    cells = head.locator("td")
    assert cells.count() == 4
    assert head.locator(".grp-col").all_inner_texts() == ["status", "", "finished"]
    row = page.locator(DONE_ROWS).first
    for label, value in (("td.grp-col.step", "td.step"), ("td.grp-col.left", "td.left")):
        lb = head.locator(label).bounding_box()
        vb = row.locator(value).bounding_box()
        assert lb and vb and abs(lb["x"] - vb["x"]) < 1 and abs(lb["width"] - vb["width"]) < 1
    assert page.evaluate(
        "getComputedStyle(document.querySelector('#panel-todo td.grp-col.left')).textAlign"
    ) == page.evaluate(
        "getComputedStyle(document.querySelector('#panel-todo tr.done-row td.left')).textAlign"
    )


def test_x_on_a_ticked_to_do_in_done_unticks_it(opener: Opener) -> None:
    state = v6_state()
    state["items"][ids()[URGENT]] = {"star": True, "done": True, "done_at": iso_days_ago(1)}
    page = opener("#done", state).page
    assert URGENT in [r[0] for r in rows(page)]
    for _ in range(5):  # the cursor down the Done section to the ticked to-do
        if page.evaluate("document.activeElement.closest('tr').textContent").find(URGENT) >= 0:
            break
        press(page, "j")
    press(page, "x")
    assert URGENT not in [r[0] for r in rows(page)]
    assert page.locator("#panel-todo tr[data-nav]", has_text=URGENT).count() == 1


def test_the_done_section_folds_after_five(opener: Opener) -> None:
    state = v6_state()
    # every program applied to, every person replied: plenty finished
    for n, item in enumerate(v6_items()):
        day = iso_days_ago(1 + n % 20)
        if item.type == "lab":
            state["items"][item.id] = {"level": "replied", "dates": {"replied": day}}
        else:
            state["items"][item.id] = {"app": "applied", "dates": {"applied": day}}
    page = opener("#todo", state).page
    total = int(page.locator("#panel-todo tr.grp-done .grp-n").inner_text())
    assert total > 5
    assert len(rows(page)) == 5
    fold = page.locator("#panel-todo tr.fold-row")
    assert str(total - 5) in fold.inner_text()
    fold.locator("td").click()
    assert len(rows(page)) == total
    assert page.locator("#panel-todo tr.fold-row td").get_attribute("aria-expanded") == "true"


def test_done_lists_finished_applications_todos_and_replied_people(opener: Opener) -> None:
    state = v6_state()
    by = ids()
    state["items"][by[URGENT]] = {
        "star": True,
        "done": True,
        "done_at": iso_days_ago(1),
    }
    state["items"][by["Madoc Okafor"]].update(
        level="meeting", dates={"meeting": iso_days_ago(5), "emailed": iso_days_ago(9)}
    )
    page = opener("#done", state).page
    unfold(page)
    got = rows(page)
    titles = [r[0] for r in got]
    # the applied program, the done to-do, the replied person and the meeting person
    assert URGENT_APPLIED in titles and URGENT in titles
    assert "Edric Sorensen" in titles and "Madoc Okafor" in titles
    assert "Rainier Ortega" not in titles  # only emailed: not finished
    by_title = {r[0]: r for r in got}
    assert by_title[URGENT_APPLIED][1] == "submitted"
    assert by_title[URGENT][1] == "done" and by_title[URGENT][2] == "Dec 16"  # P12's form
    assert by_title["Edric Sorensen"][1] == "replied"
    assert by_title["Madoc Okafor"][1] == "meeting" and by_title["Madoc Okafor"][2] != ""
    # newest first, all in one Done section
    people = [r[0] for r in got if r[0] in ("Edric Sorensen", "Madoc Okafor")]
    assert people == ["Edric Sorensen", "Madoc Okafor"]
    assert titles.index(URGENT) < titles.index("Madoc Okafor")


def test_a_result_counts_and_the_empty_page_says_so(opener: Opener) -> None:
    state = v6_state()
    by = ids()
    state["items"][by[URGENT_APPLIED]] = {
        "app": "decision",
        "dates": {"applied": iso_days_ago(4), "decision": iso_days_ago(1)},
    }
    page = opener("#done", state).page
    unfold(page)
    row = next(r for r in rows(page) if r[0] == URGENT_APPLIED)
    assert row[1] == "result" and row[2] == "Dec 16"
    empty = opener("#done", {"version": 2, "items": {}, "manual": []}).page
    # nothing finished: no Done header at all (the page says what there is to do instead)
    assert empty.locator("#panel-todo tr.grp-done").count() == 0


def test_done_uses_the_shared_cursor_keys_and_enter_opens_the_thing(opener: Opener) -> None:
    page = opener("#done").page
    first = page.locator(DONE_ROWS).first
    assert first.get_attribute("aria-selected") == "true"
    press(page, "ArrowDown")
    assert page.locator(DONE_ROWS).nth(1).get_attribute("aria-selected") == "true"
    press(page, "s", "d")  # letters that edit elsewhere do nothing here
    press(page, "ArrowUp", "ArrowRight", "Enter")
    page.wait_for_selector(
        ".panel:not([hidden])#panel-deadlines, .panel:not([hidden])#panel-people"
    )
    press(page, "ArrowLeft")


def test_what_is_due_this_week_is_named_once_by_its_group(opener: Opener) -> None:
    """P12 (DESIGN 44): the "Next 7 days" strip repeated the groups below it; it is gone, and
    the 7-day group carries Opportunities' name."""
    state = v6_state()
    state["items"][ids()[URGENT]] = {"star": True, "star_at": iso_days_ago(3)}
    page = opener("#todo", state).page
    assert page.locator("#panel-todo .td-week").count() == 0  # no events this week
    assert " ".join(page.inner_text("#panel-todo").split()).count(URGENT) == 1
    row = page.locator("#panel-todo tr[data-nav]", has_text=URGENT)
    assert row.locator("td.left").inner_text() == "4d"  # the 21st, from the 17th


def test_nothing_due_says_no_strip_and_missed_stays_in_its_group(opener: Opener) -> None:
    empty = opener("#todo", {"version": 2, "items": {}, "manual": []}).page
    assert empty.locator("#panel-todo .td-week").count() == 0
    manual = {
        "version": 2,
        "items": {"manual:late": {"star": True, "due": "2026-12-10"}},
        "manual": [
            {
                "id": "manual:late",
                "title": "Late form",
                "kind": "other",
                "url": "",
                "added": "2026-12-01T00:00:00Z",
            }
        ],
    }
    page = opener("#todo", manual).page
    # v19 QA: the Missed group lists it, and nothing else on the page repeats it
    assert page.locator("#panel-todo .td-week").count() == 0
    assert page.locator("#panel-todo tr[data-nav]", has_text="Late form").count() == 1
    assert "1 missed" in page.inner_text("#lens-strip")
