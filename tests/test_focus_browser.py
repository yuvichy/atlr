"""A search never ends in an empty table; the lab name beside a person is the lab page's own, or
nothing; on To do and New a topic chip still floats its matches. (The People focus chips, floats,
"only these" and focus undo were removed with the topic dialog.)

Headless Chromium with its sandbox on, the file:// v6 dataset, every outside URL answered locally.
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    Loaded,
    details,
    launch,
    names,
    open_url,
    patch_items,
    ready,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
LAB_LINK = "https://tryngroup.example.edu/"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = write_v6(tmp_path_factory.mktemp("focus") / "site").parent

    def labs(items: list[dict[str, Any]]) -> None:
        for item in items:
            if item["title"] == "Azra Lindqvist":
                item["lab_name"] = "Tryn Group"
                item["lab_url"] = LAB_LINK
            if item["title"] == "Rainier Ortega":
                item["lab_name"] = "Ortega Lab"
                item["lab_flag"] = "lab page names someone else"

    patch_items(out, labs)
    return out


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(query: str = "", **kw: Any) -> Loaded:
        kw.setdefault("state", v6_state())
        loaded = open_url(browser, (site / "index.html").as_uri() + query, **kw)
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def chip(page: Any, lens: str) -> Any:
    return page.locator(f'#lens-strip .chip[data-lens="{lens}"]')


def focused(page: Any) -> list[str]:
    out: list[str] = page.locator("#panel-people tbody tr.is-focus td.name").all_text_contents()
    return out


def divider(page: Any) -> Any:
    return page.locator("#panel-people tbody tr.focus-divider")


def test_people_has_no_focus_chips_floats_or_only_these(opener: Opener) -> None:
    # replaces the People focus tests: chips, floated matches, the divider, "only these" (m) and
    # undo of a focus were removed with the topic dialog; the toolbar's AI involvement and field
    # menus (test_people_ds_browser.py) narrow instead
    page = opener().page
    assert focused(page) == []
    assert divider(page).count() == 0
    assert page.locator("#lens-strip .chip[data-lens]").count() == 0
    assert page.locator('[data-act="narrow"]').count() == 0
    assert "focus floats matches up" not in page.inner_text("#lens-strip")
    assert page.locator("#ai-role").is_visible() and page.locator("#field").is_visible()


def test_a_search_lists_the_loosely_related_under_its_results(opener: Opener) -> None:
    page = opener().page
    page.fill("#search", "quantum sensing")
    strict = names(page)
    loose = page.locator("#panel-people tr.fold-row")
    assert loose.count() == 1
    assert re.search(r"\+ [\d,]+ more loosely related", loose.inner_text())
    page.locator("#panel-people tr.fold-row td.fold").click()
    grown = names(page)
    assert strict == grown[: len(strict)] and len(grown) > len(strict)
    assert "▾" in loose.inner_text()


def test_a_search_with_no_match_suggests_instead_of_an_empty_table(opener: Opener) -> None:
    page = opener().page
    page.fill("#search", "quantum zzqqxx")
    empty = page.locator("#panel-people tr.empty")
    assert "Nothing matches" in empty.inner_text()
    assert "listed below" in empty.inner_text()
    assert len(names(page)) > 3  # the people who match "quantum" are the suggestion
    page.fill("#search", "zzqqxx")
    assert "everyone is listed below" in page.locator("#panel-people tr.empty").inner_text()
    assert len(names(page)) > 3
    assert "or focus on a topic: Quantum" in page.inner_text("#panel-people")


def test_a_search_inside_a_focus_matches_nothing_and_still_shows_people(opener: Opener) -> None:
    page = opener("?lens=quantum").page
    page.fill("#search", "zzqqxx")
    assert len(names(page)) > 3
    assert page.locator("#panel-people tr.empty").count() == 1


def test_lab_names_show_only_when_known(opener: Opener) -> None:
    # the lab name sits in the "department / lab" column, before the department (lab first)
    page = opener(width=1920, height=1000).page
    assert page.locator("#panel-people th.h-lab").count() == 0  # no separate lab column
    row = page.locator("#panel-people tbody tr[data-nav]").filter(
        has=page.locator('td.name:text-is("Azra Lindqvist")')
    )
    assert row.locator("td.dept .lab-name").inner_text() == "Tryn Group · "
    assert row.locator("td.dept").inner_text().startswith("Tryn Group · ")
    other = page.locator("#panel-people tbody tr[data-nav]").filter(
        has=page.locator('td.name:text-is("Nadia Haddad")')
    )
    assert other.locator("td.dept .lab-name").count() == 0  # unknown: nothing, not a guess
    assert page.locator("#panel-people td.dept .lab-name", has_text="Tryn Group").count() == 1


def test_a_flagged_lab_link_says_unverified(opener: Opener) -> None:
    page = opener(width=1920, height=1000).page
    row = page.locator("#panel-people tbody tr[data-nav]").filter(
        has=page.locator('td.name:text-is("Rainier Ortega")')
    )
    assert "Ortega Lab" in row.locator("td.dept").inner_text()
    # (the cell no longer carries an "unverified" aria-label; the panel is where it is said)
    row.locator("td.name").click()
    details(page)
    detail = page.inner_text("#detail")
    assert "Ortega Lab" in detail and "lab link unverified" in detail


def test_the_lab_link_is_the_one_the_site_chose(opener: Opener) -> None:
    page = opener(width=1920, height=1000).page
    row = page.locator("#panel-people tbody tr[data-nav]").filter(
        has=page.locator('td.name:text-is("Azra Lindqvist")')
    )
    assert row.locator("a.cell-link[aria-label^=lab]").get_attribute("href") == LAB_LINK
    row.locator("td.name").click()
    details(page)
    assert "Tryn Group ↗" in page.inner_text("#detail")


def test_opportunities_has_no_focus_chips(opener: Opener) -> None:
    page = opener("#deadlines").page
    assert page.locator("#lens-strip .chip[data-lens]").count() == 0
    assert "focus" not in page.locator("#lens-strip .strip-label").all_inner_texts()
    # the next-deadline line stays (P6: it names the next item that is yours, "next for you:")
    assert "next for you:" in page.inner_text("#lens-strip")
    page.keyboard.press("]")  # the step keys only work where the chips are
    assert page.locator("#panel-deadlines tbody tr.is-focus").count() == 0


def test_new_floats_too(opener: Opener) -> None:
    page = opener("#new").page
    before = page.locator("#panel-new tbody tr[data-nav]").count()
    chip(page, "quantum").click()
    assert page.locator("#panel-new tbody tr[data-nav]").count() == before
    assert page.locator("#panel-new tbody tr.is-focus").count() >= 1
    assert page.locator("#panel-new tr.focus-divider").count() == 1
    page.fill("#search", "zzqqxx")
    assert "Nothing new matches" in page.inner_text("#panel-new")
