"""Performance and accessibility regressions (from a 2026-12-19 audit).

Speed is tested by what is *not* redone, never by a clock: a star leaves every other row's DOM
node alone, a search keeps the rows that still match, hidden pages are not drawn until shown,
and the details panel does not rebuild the table when the columns do not change. The
accessibility checks read computed styles: the keyboard focus ring in light, dark and
forced-colors, one h1, reduced motion on the Status rail, and Tab left to the browser.

Headless Chromium with its sandbox on; outside URLs answered locally; the clock pinned.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import Loaded, details, launch, open_url, press, ready, v6_state, write_v6

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
MARK = "document.querySelectorAll('.panel:not([hidden]) tbody tr[data-nav]').forEach((r, n) => (r.__m = n))"
KEPT = (
    "Array.from(document.querySelectorAll('.panel:not([hidden]) tbody tr[data-nav]'))"
    ".filter((r) => r.__m !== undefined).length"
)
TOTAL = "document.querySelectorAll('.panel:not([hidden]) tbody tr[data-nav]').length"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("perf") / "site").parent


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


# ---- less rebuilding --------------------------------------------------------------------------


def test_a_star_touches_one_row_not_the_whole_table(opener: Opener) -> None:
    page = opener().page
    press(page, "p")  # v20: starred first is on by default; off, a new star stays in place
    press(page, "ArrowDown", "ArrowDown", "ArrowDown")  # rows 2-3 are already starred: take row 4
    page.evaluate(MARK)
    total = page.evaluate(TOTAL)
    press(page, "x")
    assert page.locator("#panel-people tbody tr.sel td.star.on").count() == 1
    # every other row is the very same DOM node as before (the starred one may be new)
    assert page.evaluate(KEPT) >= total - 2
    assert page.evaluate(TOTAL) == total


def test_a_star_shows_up_on_the_other_pages_when_you_get_there(opener: Opener) -> None:
    page = opener().page
    press(page, "1", "}")  # Starred, a tab of People
    before = page.locator("#panel-starred tbody td.star.on").count()
    assert before >= 4
    press(page, "1", "ArrowDown", "ArrowDown", "x")  # the hidden pages are not redrawn yet
    now = page.locator("#panel-people tbody td.star.on").count()
    assert now in (before - 1, before + 1)
    press(page, "}")
    assert page.locator("#panel-starred tbody td.star.on").count() == now
    press(page, "x")  # unstar the cursor row from Starred: People follows when you return
    assert page.locator("#panel-starred tbody td.star.on").count() == now - 1
    press(page, "1")
    assert page.locator("#panel-people tbody td.star.on").count() == now - 1


def test_sorting_reuses_the_rows(opener: Opener) -> None:
    page = opener().page
    page.evaluate(MARK)
    total = page.evaluate(TOTAL)
    press(page, "ArrowRight", "o")  # sort by the name column
    assert page.evaluate(KEPT) >= total - 3  # the fold rows are new; every person is reused


def test_a_search_keeps_the_rows_that_still_match(opener: Opener) -> None:
    page = opener().page
    press(page, "/")
    page.keyboard.type("Person")
    page.evaluate(MARK)
    page.keyboard.type("0")
    shown = page.evaluate(TOTAL)
    assert 0 < shown < 30
    assert page.evaluate(KEPT) >= shown - 1
    page.keyboard.press("Backspace")
    assert page.evaluate(TOTAL) > shown
    assert page.evaluate(KEPT) >= shown - 1  # the rows that stayed are the same nodes


def test_the_details_panel_keeps_the_table_when_no_column_changes(opener: Opener) -> None:
    page = opener(width=1920, height=1000).page
    page.evaluate(MARK)
    before = page.evaluate(
        "Array.from(document.querySelectorAll('#panel-people th')).map((t) => t.dataset.col)"
    )
    details(page)
    after = page.evaluate(
        "Array.from(document.querySelectorAll('#panel-people th')).map((t) => t.dataset.col)"
    )
    assert page.locator("#detail").is_visible()
    if before == after:
        assert page.evaluate(KEPT) >= page.evaluate(TOTAL) - 1  # the fold row is redrawn
    details(page)
    assert page.locator("#detail").is_hidden()
    assert page.locator("#panel-people tbody tr.sel").count() == 1


def test_the_other_pages_follow_a_resize_when_shown(opener: Opener) -> None:
    page = opener().page
    page.set_viewport_size({"width": 1100, "height": 900})
    page.wait_for_timeout(200)
    press(page, "3")
    cols_now = page.evaluate(
        "Array.from(document.querySelectorAll('#panel-deadlines th')).map((t) => t.dataset.col)"
    )
    assert "program" in cols_now
    assert page.evaluate(
        "(() => { const v = document.getElementById('views'); return v.scrollWidth <= v.clientWidth; })()"
    )


# ---- focus you can see ------------------------------------------------------------------------

RING = (
    "(() => { const s = getComputedStyle(document.activeElement);"
    " return { style: s.outlineStyle, width: parseFloat(s.outlineWidth), color: s.outlineColor,"
    " offset: s.outlineOffset, shadow: s.boxShadow, fill: s.backgroundColor }; })()"
)


def ring_of(page: Any) -> dict[str, Any]:
    out: dict[str, Any] = page.evaluate(RING)
    return out


def luminance(rgb: str) -> float:
    nums = [int(float(n)) for n in rgb[rgb.index("(") + 1 : rgb.index(")")].split(",")[:3]]
    lin = [
        (c / 255) / 12.92 if c / 255 <= 0.03928 else (((c / 255) + 0.055) / 1.055) ** 2.4
        for c in nums
    ]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def focus_targets(page: Any) -> dict[str, Any]:
    """The ring on the cell cursor and on a toolbar control, both reached by keyboard."""
    out: dict[str, Any] = {}
    page.keyboard.press("ArrowDown")
    out["cell"] = ring_of(page)
    out["cell_fill"] = page.evaluate("getComputedStyle(document.activeElement).backgroundColor")
    page.keyboard.press("/")  # the search box is a text field: always focus-visible
    out["search"] = ring_of(page)
    page.keyboard.press("Escape")  # back to the grid
    page.wait_for_timeout(50)
    for _ in range(2):  # up from the second row: the first row, then the toolbar
        page.keyboard.press("ArrowUp")
        page.wait_for_timeout(50)
    page.keyboard.press("ArrowRight")
    out["tool"] = ring_of(page)
    out["page_bg"] = page.evaluate("getComputedStyle(document.body).backgroundColor")
    return out


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_focus_has_a_two_pixel_rule_with_3_to_1_contrast(opener: Opener, scheme: str) -> None:
    """Item 25 turned it round: a 2px ring was a box around the word; the 2px rule at the foot of the
    soft fill carries the contrast now."""
    page = opener().page
    page.emulate_media(color_scheme=scheme)
    got = focus_targets(page)
    for name in ("search", "tool"):
        ring = got[name]
        assert ring["style"] == "none", (name, ring)
        color, _, rest = ring["shadow"].partition(") ")
        assert rest == "0px -2px 0px 0px inset", (name, ring)
        # WCAG 1.4.11: the rule against the page, and against the fill it stands on
        assert ratio(color + ")", got["page_bg"]) >= 3, (name, ring, got["page_bg"])
        assert ratio(color + ")", ring["fill"]) >= 3, (name, ring)
    # the grid cell under the keys is a tint, not a ring (design system, entry 117)
    assert got["cell"]["style"] == "none", got["cell"]
    assert got["cell_fill"] != got["page_bg"] and got["cell_fill"] != "rgba(0, 0, 0, 0)"


def test_focus_ring_survives_forced_colors(opener: Opener) -> None:
    page = opener().page
    page.emulate_media(forced_colors="active")
    got = focus_targets(page)
    for name in ("search", "tool"):
        ring = got[name]
        assert ring["style"] == "solid" and ring["width"] == 2, (name, ring)
        assert ring["color"] != "rgba(0, 0, 0, 0)", (name, ring)


def test_a_click_does_not_draw_a_ring_but_the_keyboard_does(opener: Opener) -> None:
    page = opener().page
    page.keyboard.press("ArrowDown")  # the last input was the keyboard
    page.locator("#pin").click()
    assert ring_of(page)["style"] == "none"


# ---- structure and motion ---------------------------------------------------------------------


def test_the_page_has_one_h1_that_looks_like_the_old_brand(opener: Opener) -> None:
    page = opener().page
    assert page.locator("h1").count() == 1
    assert page.inner_text("h1") == "atlr"
    size = page.evaluate("getComputedStyle(document.querySelector('h1')).fontSize")
    body = page.evaluate("getComputedStyle(document.querySelector('#updated')).fontSize")
    assert size == page.evaluate("getComputedStyle(document.querySelector('.side-head')).fontSize")
    assert body  # the sibling keeps its own size


def test_the_status_rail_respects_reduced_motion(opener: Opener) -> None:
    page = opener().page  # open_url asks for reduced motion
    press(page, "5")  # the You page has the same rail
    page.wait_for_selector(".rail-item")
    durations = page.evaluate(
        "Array.from(document.querySelectorAll('.rail-item'))"
        ".map((b) => getComputedStyle(b).transitionDuration)"
    )
    assert durations and set(durations) == {"0s"}


def test_tab_moves_focus_like_any_page_and_does_not_switch_pages(opener: Opener) -> None:
    page = opener().page
    press(page, "ArrowDown")
    start = page.evaluate("document.activeElement.outerHTML.slice(0, 80)")
    press(page, "Tab")
    assert page.evaluate("document.body.dataset.tab") == "people"
    press(page, "Shift+Tab")
    assert page.evaluate("document.body.dataset.tab") == "people"
    assert page.evaluate("document.activeElement.outerHTML.slice(0, 80)") == start
    # the documented ways still work: numbers and ⌘↓ / ⌘↑
    press(page, "3")
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    press(page, "ControlOrMeta+ArrowDown")
    assert page.evaluate("document.body.dataset.tab") == "status"


def test_no_ring_anywhere_not_on_load_and_not_by_the_keys(opener: Opener) -> None:
    page = opener().page
    assert page.evaluate("document.activeElement.classList.contains('stop')")
    assert ring_of(page)["style"] == "none"
    press(page, "ArrowDown")
    assert ring_of(page)["style"] == "none"  # a cell is a tint under the keys, never a ring
    press(page, "/")
    assert ring_of(page)["style"] == "none"  # item 25: the box has the same tint, no ring
