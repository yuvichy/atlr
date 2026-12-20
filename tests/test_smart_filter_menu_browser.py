"""Smart filters are reachable from People and Starred: ``e`` opens a menu (New, Edit: <name>,
Clear), and the ``?`` sheet lists it. There is no chip row. Headless Chromium, a file:// site."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import Loaded, launch, open_url, press, ready, stored, v6_state, write_v6

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("sfmenu") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(query: str = "") -> Loaded:
        loaded = open_url(
            browser, (site / "index.html").as_uri() + query, state=v6_state(), width=1440
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


@pytest.mark.parametrize("tab", ["people", "starred"])
def test_e_opens_the_new_smart_filter_editor_from_the_page(opener: Opener, tab: str) -> None:
    page = opener(f"#{tab}").page
    assert page.locator("#lens-strip .chip[data-lens]").count() == 0  # no chip row
    press(page, "e")
    options = page.locator("#menu .opt").all_inner_texts()
    assert options[0].startswith("New smart filter")
    assert any(o.startswith("Edit: ") for o in options)
    press(page, "Enter")  # the first option is New
    assert page.locator("#lens-dialog").is_visible()
    assert page.inner_text("#lens-heading") == "New smart filter"
    page.fill("#lens-interest", "robot learning")
    press(page, "Enter")  # asks (offline: the page's own fallback terms)
    page.keyboard.press("Escape")
    assert not page.locator("#lens-dialog").is_visible()


def test_e_edits_an_existing_smart_filter_and_saving_floats_it(opener: Opener) -> None:
    page = opener("#people").page
    press(page, "e", "ArrowDown")
    first = page.locator("#menu .opt:focus").inner_text()
    assert first.startswith("Edit: ")
    press(page, "Enter")
    assert page.inner_text("#lens-heading") == "Edit smart filter"
    page.click("#lens-form button[type=submit]")
    assert not page.locator("#lens-dialog").is_visible()
    # the smart filter is on now: e offers to clear it, and 0 clears it
    press(page, "e")
    assert "Clear the smart filter" in page.inner_text("#menu")
    press(page, "End", "Enter")  # the last option clears it
    press(page, "e")
    assert "Clear the smart filter" not in page.inner_text("#menu")
    assert stored(page).get("lenses")


def test_the_keys_sheet_lists_it_and_other_pages_ignore_e(opener: Opener) -> None:
    page = opener("#people").page
    press(page, "?")
    sheet = page.inner_text("#help")
    assert "smart filter" in sheet.lower() and "Research, Starred" in sheet
    press(page, "Escape")
    page.evaluate("location.hash = '#deadlines'")
    ready(page)
    press(page, "e")
    assert not page.locator("#menu").is_visible()
