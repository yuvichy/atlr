"""A program with several rounds on the page (DESIGN 67): the next one still open is the deadline,
also when a round closes while the page is open; the details list all of them. Invented names."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from site_demo import program
from v6_helpers import launch, open_url, ready, write

from atelier.models import Assessment, DeadlineKind, OppType, Round

pytestmark = pytest.mark.browser

NAME = "Invented Kite Course"
FIRST = datetime.fromisoformat("2027-01-04T12:00:00-06:00")
AOE = "2027-01-21T23:59:00-12:00"
ROUNDS = (
    Round(FIRST.date(), "first"),
    Round(datetime.fromisoformat(AOE).date(), "second", AOE),
    Round(datetime(2027, 2, 9).date(), "third"),
)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Built on January 2, while the first round was open, and read from its own page."""
    course = program(
        NAME, OppType.POSITION, deadline=ROUNDS[0].day, deadline_kind=DeadlineKind.REAL
    )
    read = Assessment(4, "open", "undergraduates", None, "code", "page", "high", False)
    course = replace(
        course,
        rounds=ROUNDS,
        assessment=replace(read, deadline_text="Apply by January 4"),
    )
    plain = program(
        "Invented Grant", OppType.FUNDING, deadline=ROUNDS[2].day, deadline_kind=DeadlineKind.REAL
    )
    return write(tmp_path_factory.mktemp("rounds"), [course, plain])


def details(page: Any) -> str:
    page.locator("#panel-deadlines tr", has_text=NAME).locator("td.item, td.title, .stop").nth(
        1
    ).click()
    page.keyboard.press("Enter")
    page.wait_for_selector("#detail:not([hidden]) .d-facts, #detail:not([hidden]) dl")
    return str(page.locator("#detail").inner_text())


def row(page: Any) -> str:
    return " ".join(page.locator("#panel-deadlines tr", has_text=NAME).first.inner_text().split())


def test_the_next_round_shows_by_itself(browser: Any, site: Path) -> None:
    at = datetime.fromisoformat("2027-01-05T09:00:00-06:00")
    got = open_url(browser, f"{site.as_uri()}#deadlines", clock=at, timezone_id="America/Chicago")
    ready(got.page)
    assert "Jan 22, 5:59 AM" in row(got.page) and "Jan 4" not in row(got.page)
    text = details(got.page)
    assert "11:59 PM anywhere on Earth" in text
    assert "Apply by January 4" not in text  # that sentence was about the round that is over
    lines = got.page.locator("#detail .rounds li")
    assert [" ".join(t.split()) for t in lines.all_inner_texts()] == [
        "Jan 4 · first · 1d ago",
        "Jan 22, 5:59 AM CST · second · 16d left",
        "Feb 9 · third · 35d left",
    ]
    assert got.errors == []
    got.context.close()


def test_a_round_that_closes_while_the_page_is_open(browser: Any, site: Path) -> None:
    got = open_url(
        browser, f"{site.as_uri()}#deadlines", clock=FIRST, timezone_id="America/Chicago"
    )
    ready(got.page)
    assert "Jan 4" in row(got.page) and "today" in row(got.page)
    assert got.page.locator("#panel-deadlines tr", has_text=NAME).locator(".urgent").count()

    def turn(when: str) -> str:
        got.page.clock.set_fixed_time(datetime.fromisoformat(when))
        got.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        return row(got.page)

    assert "Jan 22, 5:59 AM" in turn("2027-01-05T00:01:00-06:00")
    assert "Jan 22" in turn("2027-01-22T05:58:00-06:00")
    assert "Feb 9" in turn("2027-01-22T06:00:00-06:00")
    assert "Invented Grant" in got.page.locator("#panel-deadlines").inner_text()
    got.context.close()


def test_a_program_with_one_date_has_no_list(browser: Any, site: Path) -> None:
    got = open_url(
        browser, f"{site.as_uri()}#deadlines", clock=FIRST, timezone_id="America/Chicago"
    )
    ready(got.page)
    got.page.locator("#panel-deadlines tr", has_text="Invented Grant").locator(".stop").nth(
        1
    ).click()
    got.page.keyboard.press("Enter")
    got.page.wait_for_selector("#detail:not([hidden])")
    assert got.page.locator("#detail .rounds").count() == 0
    got.context.close()
