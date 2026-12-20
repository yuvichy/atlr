"""Fixes from the independent visual QA of the site (1280, 1440 and 1920 wide): the People
toolbar fits, no header or cell is cut until it means nothing, Opportunities gives the item the
space, Settings has no empty band, and the small things (counts, tooltips, link marks, the keys
sheet, the cursor tint). Headless Chromium, sandbox on, a file:// site."""

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    FIRST_YEARS,
    details,
    launch,
    open_url,
    patch_items,
    press,
    ready,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

WIDTHS = [1280, 1440, 1920]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The v6 site with a thousand more people (the sidebar count passes 1,000) and every
    program but one stripped of its eligibility words (so "who can apply" is nearly empty)."""
    out = tmp_path_factory.mktemp("qa") / "site"
    write_v6(out)

    def change(items: list[dict[str, Any]]) -> None:
        people = [i for i in items if i["type"] == "lab"]
        for n in range(1000):
            clone = json.loads(json.dumps(people[n % len(people)]))
            clone["id"] = f"clone{n:012d}"
            clone["title"] = f"Clone Person {n:04d}"
            items.append(clone)
        for i in items:
            if i["type"] not in ("lab", "event") and i["title"] != FIRST_YEARS:
                i["restrictions"] = []

    patch_items(out, change)
    return out


@pytest.fixture
def open_at(browser: Any, site: Path) -> Iterator[Callable[..., Any]]:
    loaded: list[Any] = []

    def go(hash_: str = "", width: int = 1440, state: Any = "v6") -> Any:
        ld = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            width=width,
            state=v6_state() if state == "v6" else state,
        )
        loaded.append(ld)
        ready(ld.page)
        return ld.page

    yield go
    for ld in loaded:
        assert [e for e in ld.errors if "ERR_" not in e] == []
        ld.context.close()


def _headers(page: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = page.evaluate(
        """() => [...document.querySelectorAll('.panel:not([hidden]) thead th')].map(
            (t) => ({text: t.textContent.trim(), cut: t.scrollWidth > t.clientWidth + 1}))"""
    )
    return out


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("tab", ["people", "deadlines", "starred", "email"])
def test_the_toolbar_fits_and_the_more_button_stays_on_screen(
    open_at: Callable[..., Any], width: int, tab: str
) -> None:
    page = open_at("#" + tab, width)
    if tab == "people":  # the longest labels the bar can carry
        page.click("#ai-role")
        page.locator('#menu .opt[data-value="uses"]').click()
    bar = page.evaluate(
        """() => { const b = document.getElementById('toolbar'); const m = document.getElementById('more');
          return {scroll: b.scrollWidth, client: b.clientWidth, right: m.getBoundingClientRect().right,
                  win: window.innerWidth}; }"""
    )
    assert bar["scroll"] <= bar["client"] + 1, bar
    assert 0 < bar["right"] <= bar["win"], bar


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("tab", ["people", "starred", "email"])
def test_no_header_is_cut_and_the_fit_header_is_short(
    open_at: Callable[..., Any], width: int, tab: str
) -> None:
    page = open_at("#" + tab, width)
    heads = _headers(page)
    assert [h["text"] for h in heads if h["cut"]] == []
    texts = " ".join(h["text"] for h in heads)
    assert "relevance" not in texts and "department / lab" not in texts


def test_departments_are_short_codes_with_the_full_name_in_the_details(
    open_at: Callable[..., Any],
) -> None:
    """v9: no tooltip; the details panel's first line has the full department names."""
    page = open_at("#people", 1280)
    page.click("#ai-role")
    page.locator('#menu .opt[data-value="any"]').click()
    cells: list[str] = page.evaluate(
        """() => [...document.querySelectorAll('#panel-people td.dept')]
            .map((c) => c.firstChild ? c.firstChild.textContent : '')"""
    )
    assert "CS" in cells
    # DESIGN 51: whole units only, then a count: no cell of several units ends in "…"
    cut = page.evaluate(
        """() => [...document.querySelectorAll('#panel-people td.dept')]
            .filter((c) => c.scrollWidth > c.clientWidth && c.textContent.includes(','))
            .map((c) => c.textContent)"""
    )
    assert cut == []
    assert page.locator("#panel-people td.dept[title]").count() == 0
    page.locator("#panel-people td.dept", has_text=re.compile(r"^CS$")).first.click()
    details(page)
    assert "Computer Science" in page.locator("#detail .d-sub").inner_text()


@pytest.mark.parametrize("width", [1280, 1440])
def test_a_nearly_empty_column_gives_its_width_to_the_item(
    open_at: Callable[..., Any], width: int
) -> None:
    page = open_at("#deadlines", width)
    heads = [h["text"] for h in _headers(page)]
    assert "who can apply" not in heads and "item" in heads
    first_years = page.locator("#panel-deadlines tr.drow").filter(
        has=page.locator(f'td.program:has-text("{FIRST_YEARS}")')
    )
    # the one row that does say who can apply carries it after its title, readable
    assert "1st-years" in first_years.locator("td.program").inner_text()
    cut = page.evaluate(
        """() => [...document.querySelectorAll('#panel-deadlines td.program .pw')]
            .filter((e) => e.getBoundingClientRect().right > e.closest('td').getBoundingClientRect().right + 1).length"""
    )
    assert cut == 0


def test_settings_has_a_one_line_summary_and_a_labelled_third_column(
    open_at: Callable[..., Any],
) -> None:
    page = open_at("#settings", 1440)
    heads = [h["text"] for h in _headers(page)]
    assert heads == ["setting", "now", "about"]
    strip = page.locator("#lens-strip")
    assert strip.inner_text().strip() != ""
    assert page.locator("#lens-strip .lead").inner_text().startswith("Changes save")


def test_the_sidebar_counts_use_thousands_separators(open_at: Callable[..., Any]) -> None:
    page = open_at("#people", 1440)
    assert re.fullmatch(r"1,\d{3}", page.inner_text("#count-people"))


def test_the_ug_codes_are_explained_by_the_u_key_not_a_tooltip(
    open_at: Callable[..., Any],
) -> None:
    """v9: no header tooltips; u shows the undergrads key and the panel names every link."""
    page = open_at("#people", 1440)
    assert page.get_attribute("th.h-ug", "title") is None
    assert page.get_attribute("th.h-links", "title") is None
    press(page, "u")
    assert "welcomes" in page.locator("#ug-legend").inner_text()


def test_links_are_marks_with_the_words_as_their_names(open_at: Callable[..., Any]) -> None:
    page = open_at("#people", 1440)
    links: list[list[str]] = page.evaluate(
        """() => [...document.querySelectorAll('#panel-people td.links a.cell-link')]
            .map((a) => [a.textContent.replace(/[?!]/g, '').trim(), a.getAttribute('aria-label')])"""
    )
    assert links
    assert {text for text, _ in links} <= {"⌂", "↗", "@"}
    assert {name.split(",")[0] for _, name in links} <= {"lab", "page", "email"}


@pytest.mark.parametrize("tab", ["people", "deadlines", "todo", "email", "starred"])
def test_the_search_example_is_the_placeholder_everywhere_it_searches(
    open_at: Callable[..., Any], tab: str
) -> None:
    page = open_at("#" + tab, 1280)
    if tab == "todo":
        return  # To do has no search box
    assert "e.g. neuro imaging" in page.get_attribute("#search", "placeholder")


@pytest.mark.parametrize("width", [1280, 1920])
def test_the_keys_sheet_does_not_wrap_its_key_column(
    open_at: Callable[..., Any], width: int
) -> None:
    page = open_at("#people", width)
    press(page, "?")
    wrapped = page.evaluate(
        """() => [...document.querySelectorAll('#help dt')].filter((d) => {
            const r = document.createRange(); r.selectNodeContents(d);
            return new Set([...r.getClientRects()].map((q) => Math.round(q.top))).size > 1;
          }).map((d) => d.textContent)"""
    )
    assert wrapped == []


def test_the_focused_cell_is_darker_than_its_whisper_of_a_row(open_at: Callable[..., Any]) -> None:
    page = open_at("#people", 1440)
    page.click("#ai-role")
    page.locator('#menu .opt[data-value="any"]').click()
    # Esc takes focus from the toolbar back to the table: P3 (DESIGN.md 35) fills the cell only
    # while the keys go there; with focus in the toolbar it whispers like its row
    press(page, "Escape", "ArrowDown")
    shades = page.evaluate(
        """() => { const row = document.querySelector('#panel-people tr.sel');
          const cell = row.querySelector('td.stop[tabindex="0"]');
          return [getComputedStyle(row.children[0]).backgroundColor,
                  getComputedStyle(cell).backgroundColor,
                  getComputedStyle(document.body).getPropertyValue('--cursor-row').trim()]; }"""
    )
    assert shades[0] == "rgb(248, 247, 244)" and shades[1] == "rgb(216, 213, 205)"  # v18 QA
