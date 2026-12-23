"""Each page keeps its own search (DESIGN 67): a word typed on Research is not in Opportunities' box
and hides nothing there. Synthetic world, headless Chromium."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import launch, open_url, press, ready, write_v6

pytestmark = pytest.mark.browser

ROWS = "tr[data-nav]"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("own-search"))


@pytest.fixture
def page(browser: Any, site: Path) -> Iterator[Any]:
    got = open_url(browser, f"{site.as_uri()}#people")
    ready(got.page)
    yield got.page
    assert got.errors == []
    got.context.close()


def go(page: Any, tab: str) -> None:
    page.evaluate("tab => { location.hash = '#' + tab; }", tab)
    page.wait_for_function("tab => document.body.dataset.tab === tab", arg=tab)


def box(page: Any) -> str:
    return str(page.locator("#search").input_value())


def rows(page: Any, tab: str) -> list[str]:
    found: list[str] = page.locator(f"#panel-{tab} {ROWS}").evaluate_all(
        "rows => rows.map(r => r.dataset.key)"
    )
    return found


def test_a_search_stays_on_its_page(page: Any) -> None:
    everyone = rows(page, "people")
    go(page, "deadlines")
    programs = rows(page, "deadlines")
    go(page, "people")
    page.fill("#search", "zebra")
    assert rows(page, "people") != everyone
    page.wait_for_timeout(300)  # whatever is drawn ahead in idle moments
    go(page, "deadlines")
    assert box(page) == "" and rows(page, "deadlines") == programs
    assert "matches" not in page.locator("#panel-deadlines").inner_text()
    page.fill("#search", "grant")
    some = rows(page, "deadlines")
    assert some != programs
    go(page, "people")
    assert box(page) == "zebra" and rows(page, "people") != everyone
    page.wait_for_timeout(300)
    go(page, "deadlines")
    assert box(page) == "grant" and rows(page, "deadlines") == some
    page.fill("#search", "")
    go(page, "people")
    page.fill("#search", "")
    assert rows(page, "people") == everyone


def test_the_tabs_of_one_page_share_its_search(page: Any) -> None:
    page.fill("#search", "zebra")
    go(page, "starred")
    assert box(page) == "zebra"
    go(page, "todo")  # a page with no box has no search
    assert box(page) == ""
    go(page, "starred")
    assert box(page) == "zebra"


def test_undo_finds_each_search_on_its_page(page: Any) -> None:
    page.fill("#search", "zebra")
    go(page, "deadlines")
    page.fill("#search", "grant")
    press(page, "Escape")
    assert box(page) == ""
    press(page, "Escape", "ControlOrMeta+z")
    assert page.evaluate("document.body.dataset.tab") == "deadlines" and box(page) == "grant"
    go(page, "people")
    assert box(page) == "zebra"
    go(page, "deadlines")
    press(page, "ControlOrMeta+z")  # back to before "grant" was typed
    assert box(page) == ""
    press(page, "ControlOrMeta+z")  # and to before "zebra", on its own page
    assert page.evaluate("document.body.dataset.tab") == "people" and box(page) == ""


def test_a_jump_clears_only_the_search_where_it_lands(page: Any) -> None:
    page.fill("#search", "zebra")
    go(page, "deadlines")
    first = page.locator(f"#panel-deadlines {ROWS}").first.inner_text().split("\n")[0]
    page.fill("#search", "zebra")
    go(page, "people")
    title = page.evaluate(
        "window.ATELIER_DATA.items.find(i => i.type !== 'lab' && i.deadline > '2027').title"
    )
    assert first
    press(page, "ControlOrMeta+k")
    page.fill("#jump-input", title)
    press(page, "Enter")
    page.wait_for_function("document.body.dataset.tab === 'deadlines'")
    assert box(page) == "" and title in page.locator("#panel-deadlines").inner_text()
    go(page, "people")
    assert box(page) == "zebra"
    press(page, "ControlOrMeta+z")  # the jump taken back: each page has its search again
    assert box(page) == "zebra"
    go(page, "deadlines")
    assert box(page) == "zebra"
