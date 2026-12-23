"""Esc on what a to-do opened goes back to that to-do (DESIGN 69): a follow-up opens the Email list with the
person's details, a program its row on Opportunities. Once the cursor moved on, Esc is Esc again."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    ids_of,
    launch,
    open_url,
    press,
    sel,
    tab,
    v6_items,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser
PROGRAM = "First-year friendly research program"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture
def page(browser: Any, tmp_path: Path) -> Iterator[Any]:
    state = v6_state()
    state["items"][ids_of(v6_items())[PROGRAM]] = {"star": True, "star_at": "2026-12-10T10:00:00Z"}
    loaded = open_url(browser, write_v6(tmp_path / "site").as_uri(), state=state)
    press(loaded.page, "2")
    yield loaded.page
    assert loaded.errors == []
    loaded.context.close()


def open_todo(page: Any, title: str) -> str:
    page.locator("#panel-todo tr[data-nav]", has_text=title).locator("td.program").click()
    key: str = page.locator("#panel-todo tr[data-nav]", has_text=title).get_attribute("data-key")
    return key


def test_a_follow_up(page: Any) -> None:
    key = open_todo(page, "Follow up with")
    assert tab(page) == "email" and page.locator("#detail").is_visible()
    press(page, "Escape")
    assert tab(page) == "todo" and not page.locator("#detail").is_visible()
    assert sel(page)["key"] == key
    open_todo(page, "Follow up with")
    page.locator("#detail .d-close").click()  # the words that name the key do the same
    assert tab(page) == "todo"


def test_a_program(page: Any) -> None:
    key = open_todo(page, PROGRAM)
    assert tab(page) == "deadlines" and not page.locator("#detail").is_visible()
    press(page, "Enter", "Escape")
    assert tab(page) == "todo" and sel(page)["key"] == key
    open_todo(page, PROGRAM)
    press(page, "Escape")
    assert tab(page) == "todo"


def test_once_you_moved_on_esc_stays_on_the_page(page: Any) -> None:
    open_todo(page, PROGRAM)
    press(page, "Home")
    page.wait_for_timeout(50)
    press(page, "Escape")
    assert tab(page) == "deadlines"
