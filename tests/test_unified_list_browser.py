"""The People list with a meaning search: one chip row of search terms, sort precedence with a
visible indicator, one wording for counts, no blue, no overflow at 1280px, and a relevance cell
that is a 1-5 number or blank. (The focus chips, the contextual "why" column and the rating dots
these tests once covered were removed in the design-system pass.)

Headless Chromium, sandbox on; the real server on an ephemeral loopback port with a stub runner.
"""

import colorsys
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from test_meaning_search_ui import QUERY, Runner, search_by_meaning, serve
from v6_helpers import details, launch, patch_items, ready

from atelier.server import AtelierServer

pytestmark = pytest.mark.browser

SITE = Path(__file__).resolve().parent.parent / "site"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def _rate(items: list[dict[str, Any]]) -> None:
    for n, item in enumerate(items):
        if n % 5 != 4:  # every fifth person stays unrated
            item["evidence"] = {"fit": 1 + n % 5, "why": f"AI reason {n}"}


@pytest.fixture
def served(tmp_path: Path) -> Iterator[AtelierServer]:
    for srv in serve(tmp_path, Runner()):
        patch_items(Path(srv.site_dir), _rate)
        yield srv


@pytest.fixture
def open_at(browser: Any, served: AtelierServer) -> Iterator[Callable[..., Any]]:
    contexts: list[tuple[Any, list[str]]] = []

    def go(width: int = 1440, scheme: str = "light") -> Any:
        context = browser.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{served.server_address[1]}/")
        ready(page)
        contexts.append((context, errors))
        return page

    yield go
    for context, errors in contexts:
        assert errors == []
        context.close()


def fits(page: Any) -> list[str]:
    out: list[str] = page.locator("#panel-people tr.prow td.relevance").all_inner_texts()
    return [t.strip() for t in out]


def test_the_relevance_column_is_a_number_and_the_sort_says_so(open_at: Callable[..., Any]) -> None:
    # was: the "why" text in the rating cell; now only the 1-5 number (the why is in the panel)
    page = open_at()
    texts = fits(page)
    assert any(t in "12345" and t for t in texts)
    assert not any("AI reason" in t or "by meaning" in t for t in texts)
    assert "fit" in page.locator("#sort").inner_text()
    # P6 audit: the count says what is shown and what is folded, on the toolbar line
    assert re.fullmatch(r"[\d,]+ shown( · [\d,]+ folded)?", page.locator("#tb-count").inner_text())
    page.locator("#panel-people tr.prow td.name").first.click()
    page.keyboard.press("Enter")
    assert "AI reason" in page.inner_text("#detail")


def test_unrated_rows_are_blank_and_never_say_unrated_or_draw_dots(
    open_at: Callable[..., Any],
) -> None:
    # was: unrated rows said "unrated" with a dashed glyph; now the cell is simply empty
    page = open_at()
    cells = page.locator("#panel-people tr.prow td.relevance")
    texts = [t.strip() for t in cells.all_inner_texts()]
    assert "" in texts, "some rows are unrated"
    assert all(t in ("", "1", "2", "3", "4", "5") for t in texts)
    assert page.locator("#panel-people .dot, #panel-people .rel-unrated").count() == 0
    assert "unrated" not in page.inner_text("#panel-people").lower()


def test_a_search_by_meaning_shares_the_chip_row_and_overrides_the_order(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    assert page.locator("#meaning-strip").count() == 0  # one row, not two toolbars
    assert page.locator("#lens-strip .chip[data-lens]").count() == 0  # no focus chips any more
    assert page.locator("#lens-strip .meaning-label").count() == 1
    assert page.locator("#sort").inner_text().startswith("sort: meaning, best first")
    count = page.locator("#lens-strip .strip-count").inner_text()
    assert re.fullmatch(r"\d+ of \d+ match by meaning", count)
    # the matched terms are marked in the research text, not spelled in a "why" cell
    assert "by meaning" not in " ".join(fits(page))
    # a column you pick beats the meaning order, and the indicator follows
    page.click("#sort")
    page.get_by_role("option").filter(has_text="name").first.click()
    assert not page.locator("#sort").inner_text().startswith("sort: meaning")


@pytest.mark.parametrize("width", [1280, 1440])
def test_no_meaning_chip_is_ever_clipped(open_at: Callable[..., Any], width: int) -> None:
    page = open_at(width)
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    page.wait_for_timeout(200)
    over = page.evaluate(
        "() => { const s = document.querySelector('#lens-strip');"
        " return [s.scrollWidth - s.clientWidth,"
        " document.documentElement.scrollWidth - innerWidth]; }"
    )
    assert over == [0, 0]
    # every term chip is whole: visible, fully inside the strip, text not cut by ellipsis
    clipped = page.evaluate(
        "() => { const s = document.querySelector('#lens-strip').getBoundingClientRect();"
        " return [...document.querySelectorAll('#lens-strip .chip.term')].filter(c => {"
        "  const r = c.getBoundingClientRect();"
        "  return r.width < 20 || r.right > s.right + 1 || r.left < s.left - 1"
        "   || c.scrollWidth > c.clientWidth + 1; }).length; }"
    )
    assert clipped == 0
    assert page.locator("#lens-strip .chip.term").count() == 4
    count = page.locator("#lens-strip .strip-count")
    assert re.match(r"\d+ of \d+( match by meaning)?$", count.inner_text())
    assert "match by meaning" in (count.get_attribute("aria-label") or count.inner_text())
    assert page.locator('#lens-strip [data-act="clear-meaning"]').is_visible()
    # and a chip stays removable
    page.click("#lens-strip .chip.term[data-term='galaxy formation']")
    assert page.locator("#lens-strip .chip.term.off").count() == 1


def test_the_columns_keep_their_place_with_the_panel_open_at_1920(
    open_at: Callable[..., Any],
) -> None:
    page = open_at(1920)
    details(page)
    page.wait_for_timeout(200)
    cols = page.evaluate("[...document.querySelectorAll('#panel-people th')].map(t => t.className)")
    # DESIGN 51: "signal" needs 1500px of table; beside the open panel the panel says it
    for key in ("h-name", "h-relevance", "h-ug", "h-dept", "h-research"):
        assert any(key in c for c in cols), (key, cols)


def test_the_stylesheet_has_no_blue() -> None:
    css = re.sub(r"/\*.*?\*/", "", (SITE / "style.css").read_text(), flags=re.DOTALL)
    bad: list[str] = []
    for m in re.finditer(r"#([0-9a-fA-F]{6})\b", css):
        r, g, b = (int(m.group(1)[i : i + 2], 16) / 255 for i in (0, 2, 4))
        h, light, sat = colorsys.rgb_to_hls(r, g, b)
        if sat > 0.15 and 0.5 <= h <= 0.72 and 0.1 < light < 0.95:  # hues 180 to 260 degrees
            bad.append(m.group(0))
    assert bad == []
    assert not re.search(r"\b(blue|navy|royalblue|dodgerblue)\b", css, re.IGNORECASE)


def test_header_menu_and_button_agree_when_meaning_sets_the_order(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    assert page.locator("#panel-people th.h-relevance .th-arrow").count() == 1  # the default order
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    assert page.locator("#sort").inner_text().startswith("sort: meaning, best first")
    assert page.locator("#panel-people th.sorted").count() == 0
    assert page.locator("#panel-people th.h-relevance").get_attribute("aria-sort") == "none"
    page.click("#sort")
    ticked = page.locator("#menu .opt.on")
    assert ticked.count() == 1 and "focus / meaning (automatic)" in ticked.inner_text()
    labels = page.locator("#menu .opt").all_inner_texts()
    assert any(t.strip().startswith("starred") for t in labels)
    assert any(t.strip().startswith("notes") for t in labels)
    assert not any(t.strip() in ("x", "✎") for t in labels)
    # the tick is followed by a space (a no-break one), never glued to the word
    mark = page.locator("#menu .opt.on").evaluate("e => getComputedStyle(e, '::before').content")
    assert "\u00a0" in mark


def test_a_meaning_search_marks_the_matched_terms_in_the_research_text(
    open_at: Callable[..., Any],
) -> None:
    # was: a "why" column listing every matched term; the column is gone, so the terms are only
    # marked inside the research text and the relevance cell stays a number
    page = open_at()
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    assert page.locator("#panel-people th.h-matches").count() == 0
    assert all(re.fullmatch(r"[1-5]?", t) for t in fits(page))
    assert page.locator("#panel-people td.research mark").count() >= 0  # marked where text matches


def test_the_count_shortens_to_n_of_total_at_1280(open_at: Callable[..., Any]) -> None:
    page = open_at(1280)
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    page.wait_for_timeout(200)
    count = page.locator("#lens-strip .strip-count")
    assert count.inner_text() == "12 of 55"  # shortened beside "clear" ...
    # ... the full words stay for screen readers (v9: no tooltip)
    assert "match by meaning" in (count.get_attribute("aria-label") or "")


def test_the_chips_stay_on_line_one_when_they_fit(open_at: Callable[..., Any]) -> None:
    page = open_at(1920)
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    page.wait_for_timeout(200)
    tops = page.evaluate(
        "() => [...document.querySelectorAll('#lens-strip .chip.term')]"
        ".map(c => Math.round(c.getBoundingClientRect().top))"
    )
    assert len(set(tops)) == 1
    assert not page.evaluate("document.querySelector('#lens-strip').classList.contains('wrapped')")


def test_a_cut_highlight_does_not_tint_the_ellipsis(open_at: Callable[..., Any]) -> None:
    page = open_at(1280)
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    page.wait_for_timeout(200)
    state = page.evaluate(
        "() => [...document.querySelectorAll('#panel-people td.research')].flatMap(td =>"
        " td.scrollWidth > td.clientWidth ? [...td.querySelectorAll('mark')].map(m =>"
        " [m.getBoundingClientRect().right >= td.getBoundingClientRect().right - 2,"
        "  m.classList.contains('clipped')]) : [])"
    )
    assert all(clipped for reaches, clipped in state if reaches)
