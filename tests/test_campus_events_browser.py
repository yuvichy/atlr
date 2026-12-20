"""Campus and club events on the page: Opportunities lists the ones in the next 14 days without
a topic filter (all of them while talks are shown), and To do's "Next 7 days" strip has one
muted "events" line. Headless Chromium, a file:// site, the clock pinned to 2026-12-17."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import CLOCK
from v6_helpers import Loaded, launch, open_url, ready, v6_items, v6_state, write

from atelier.models import DeadlineKind, Opportunity, OppType, make_opportunity

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
DAY = CLOCK.date()


def campus(title: str, days: int) -> Opportunity:
    item = make_opportunity(
        type=OppType.EVENT,
        title=title,
        today=DAY,
        source_urls=("https://events.uchicago.edu/event/" + title.lower().replace(" ", "-"),),
        deadline=DAY + timedelta(days=days),
        deadline_kind=DeadlineKind.REAL,
        sources=("UChicago campus events",),
    )
    return replace(item, category="campus_event", opp_type="info_session", description="4:00pm")


SOON = "Fellowships 101 for Undergraduates"
TOMORROW = "Robotics club open house"
LATER = "Spring research fair"
EVENTS = [campus(SOON, 3), campus(TOMORROW, 1), campus(LATER, 30)]
MANY = [campus(f"Coffee hour {n}", 2) for n in range(7)]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def make_opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(query: str, state: dict[str, Any] | None = None) -> Loaded:
        loaded = open_url(
            browser, (site / "index.html").as_uri() + query, state=state or v6_state()
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write(tmp_path_factory.mktemp("campus") / "site", v6_items() + EVENTS).parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    yield from make_opener(browser, site)


def opportunity_titles(page: Any) -> list[str]:
    out: list[str] = page.evaluate(
        "[...document.querySelectorAll('#panel-deadlines tbody tr[data-nav]')]"
        ".map((r) => r.textContent)"
    )
    return out


def test_opportunities_lists_the_next_two_weeks_of_events(opener: Opener) -> None:
    page = opener("#deadlines").page
    rows = " ".join(opportunity_titles(page))
    assert SOON in rows and TOMORROW in rows
    assert LATER not in rows  # a month away: only while talks are shown
    assert "attend talk" in rows  # the kind column: an info session is a talk you attend
    page.keyboard.press("t")
    page.wait_for_function(
        f"[...document.querySelectorAll('#panel-deadlines tbody tr')].some((r) => r.textContent.includes({LATER!r}))"
    )


def test_a_greyed_event_leaves_the_list(opener: Opener) -> None:
    state = v6_state()
    gone = next(i for i in EVENTS if i.title == SOON)
    state["items"][gone.id] = {"nfm": True}
    page = opener("#deadlines", state).page
    assert SOON not in " ".join(opportunity_titles(page))


def test_the_strip_has_an_events_line_soonest_first(opener: Opener) -> None:
    page = opener("#todo").page
    line = page.locator("#panel-todo .td-week .wk-events")
    assert line.count() == 1
    text = " ".join(line.inner_text().split())
    assert text.startswith("Events this week")  # P12: the strip's one line names itself
    assert text.index(TOMORROW) < text.index(SOON)
    assert "1d" in text and "3d" in text and LATER not in text  # P12's one countdown
    # the to-do list itself does not grow: events are not to-dos
    assert TOMORROW not in page.inner_text("#panel-todo tbody")


@pytest.fixture(scope="module")
def busy_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write(tmp_path_factory.mktemp("busy") / "site", v6_items() + MANY).parent


def test_a_busy_week_shows_six_and_counts_the_rest(browser: Any, busy_site: Path) -> None:
    for go in make_opener(browser, busy_site):
        page = go("#todo").page
        text = " ".join(page.locator("#panel-todo .td-week .wk-events").inner_text().split())
        assert text.count("Coffee hour") == 6 and text.endswith("and 1 more")
        assert "2d" in text


def test_no_events_means_no_line(browser: Any, tmp_path: Path) -> None:
    site = write(tmp_path / "site", v6_items() + [campus("Today talk", 0)]).parent
    for go in make_opener(browser, site):
        page = go("#todo").page
        assert "today" in page.inner_text("#panel-todo .td-week .wk-events")
    empty = write(tmp_path / "empty" / "site", v6_items()).parent
    for go in make_opener(browser, empty):
        assert go("#todo").page.locator("#panel-todo .td-week .wk-events").count() == 0
