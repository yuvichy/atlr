"""The page chrome (DESIGN.md v8c): a slim sidebar lists the pages, the top bar holds only
search, sort and the page's toggles, messages sit on a quiet bottom line that fades, export /
import / add entry live in a "⋯" menu, and ⌘K opens a jump box.

The old top bar was cramped, and jumping between pages was slow.

Headless Chromium with its sandbox on; outside URLs answered locally; the clock pinned to
``CLOCK``; the dataset is ``v6_helpers.v6_items`` seeded with ``v6_state``.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    INK3,
    Loaded,
    details,
    launch,
    msg,
    open_url,
    press,
    ready,
    sel,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
HERE = "rgb(245, 243, 238)"
PAGES = ["Research", "To do", "Opportunities", "Status", "You", "Settings"]  # v17: six places
KEYS = ["1", "2", "3", "4", "5", ","]  # in visual order; Settings is ","
VISIBLE = "#pages .tab:not([hidden])"


def keys_of(page: Any) -> list[str]:
    keys: list[str] = page.eval_on_selector_all(
        "#pages .tab:not([hidden])", "bs => bs.map(b => b.getAttribute('aria-keyshortcuts'))"
    )
    return keys


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("chrome") / "site").parent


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
        assert loaded.dialogs == []
        loaded.context.close()


def tab(page: Any) -> str:
    value: str = page.evaluate("document.body.dataset.tab")
    return value


def box(page: Any, selector: str) -> dict[str, float]:
    value: dict[str, float] = page.locator(selector).evaluate(
        "e => { const r = e.getBoundingClientRect();"
        " return {x: r.left, y: r.top, w: r.width, h: r.height, r: r.right, b: r.bottom}; }"
    )
    return value


# ---- the sidebar ------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_sidebar_lists_the_pages_top_to_bottom(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    side = box(page, "#pages")
    assert side["x"] == 0 and 140 <= side["w"] <= 224  # P7 (DESIGN.md 39): 224px
    tabs = page.locator(VISIBLE)
    ys = [box(page, f"{VISIBLE} >> nth={i}")["y"] for i in range(tabs.count())]
    assert ys == sorted(ys) and len(set(ys)) == len(PAGES)
    labels = page.locator(f"{VISIBLE} .tab-name").all_inner_texts()
    assert labels == PAGES
    assert keys_of(page) == KEYS


def test_the_current_page_is_marked_like_the_status_rail(opener: Opener) -> None:
    page = opener().page
    press(page, "3")
    on = page.locator("#tab-deadlines")
    assert on.get_attribute("aria-selected") == "true"
    assert on.evaluate("e => getComputedStyle(e).backgroundColor") == HERE
    # one tint, no bar down the edge (the design system has no left bar anywhere)
    assert on.evaluate("e => getComputedStyle(e).boxShadow") == "none"
    off = page.locator("#tab-people")
    assert off.evaluate("e => getComputedStyle(e).boxShadow") == "none"
    assert off.evaluate("e => getComputedStyle(e).backgroundColor") != HERE


def test_counts_are_quiet_and_coverage_is_off_the_sidebar_but_reachable(opener: Opener) -> None:
    page = opener().page
    count = page.locator("#count-people")
    assert count.evaluate("e => getComputedStyle(e).color") == INK3
    # Coverage (with its issue count) is no longer a sidebar page: ⌘K reaches it
    assert page.locator("#tab-coverage").is_hidden()
    press(page, "Meta+k")
    page.keyboard.type("coverage")
    press(page, "Enter")
    assert tab(page) == "coverage"


def test_cmd_arrows_step_through_the_pages(opener: Opener) -> None:
    page = opener().page
    assert tab(page) == "people"
    press(page, "Meta+ArrowDown")
    assert tab(page) == "todo"
    press(page, "Meta+ArrowDown", "Meta+ArrowDown", "Meta+ArrowDown", "Meta+ArrowDown")
    press(page, "Meta+ArrowDown", "Meta+ArrowDown")
    assert tab(page) == "settings"  # the last page stays put
    press(page, "Meta+ArrowUp")
    assert tab(page) == "you"
    press(page, "1", "}", "Meta+ArrowDown")  # from a tab of People: the page after People
    assert tab(page) == "todo"
    press(page, "1", "Meta+ArrowUp")
    assert tab(page) == "people"  # the first page stays put


def test_j_and_k_in_the_sidebar_step_pages_and_keep_focus_there(opener: Opener) -> None:
    page = opener().page
    page.focus("#tab-people")
    press(page, "j", "j", "j")
    assert tab(page) == "status"
    assert page.evaluate("document.activeElement.id") == "tab-status"
    press(page, "ArrowDown")
    assert tab(page) == "you"
    press(page, "k", "k", "k", "k", "k")
    assert tab(page) == "people"
    press(page, "Escape")
    assert sel(page)["focus"]  # back in the table


@pytest.mark.parametrize("width", [1280, 1920])
def test_a_two_digit_issue_count_fits_the_sidebar_uncut(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    page.evaluate("document.querySelector('#tab-coverage .tab-n').textContent = '12 issues'")
    cut = page.evaluate(
        """() => Array.from(document.querySelectorAll('#pages .tab, #pages .tab-name'))
          .filter(e => e.scrollWidth > e.clientWidth).map(e => e.textContent)"""
    )
    assert cut == []


def test_esc_from_the_table_lands_on_the_current_page_so_a_digit_switches_pages(
    opener: Opener,
) -> None:
    page = opener().page
    press(page, "Escape")
    assert page.evaluate("document.activeElement.id") == "tab-people"
    press(page, "3")
    assert tab(page) == "deadlines"
    assert page.locator("#search").input_value() == ""  # never typed into search
    assert sel(page)["focus"]  # P9 (DESIGN 41): the digit lands in the page, at its cursor


def test_left_from_the_first_toolbar_control_reaches_the_sidebar(opener: Opener) -> None:
    page = opener().page
    press(page, "Escape", "ArrowRight")
    assert page.evaluate("document.activeElement.id") == "search"
    press(page, "ArrowLeft")
    assert page.evaluate("document.activeElement.id") == "tab-people"
    press(page, "ArrowRight")
    assert page.evaluate("document.activeElement.id") == "search"


def test_status_keeps_its_own_section_rail_beside_the_sidebar(opener: Opener) -> None:
    page = opener().page
    press(page, "5")
    assert page.locator("#pages").is_visible()
    side = box(page, "#pages")
    views = box(page, "#views")
    assert views["x"] >= side["r"] - 0.5


# ---- the top bar ------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("view", ["people", "deadlines"])
def test_the_top_bar_holds_only_search_sort_and_toggles(
    opener: Opener, width: int, view: str
) -> None:
    page = opener(f"#{view}", width=width).page
    bar = page.locator("#toolbar")
    visible = bar.evaluate(
        """b => Array.from(b.querySelectorAll('button, input, label'))
          .filter(e => e.getClientRects().length).map(e => e.id).filter(Boolean)"""
    )
    # the People/Starred toolbar adds the "AI involvement" and "field" dropdowns (design system)
    # and People its "labs first" toggle (g)
    allowed = {"search-wrap", "search", "sort", "ai-role", "field", "pin", "labs", "talks", "more"}
    assert set(visible) <= allowed, visible
    assert {"search", "sort"} <= set(visible)
    assert page.locator(".top .brand").count() == 0
    assert bar.evaluate("b => b.offsetHeight") <= 44
    assert bar.evaluate("b => b.scrollWidth <= b.clientWidth")
    # no colour key in the header: it sits with the To do sections
    assert page.locator(".top .legend:visible").count() == 0


def test_opportunities_has_no_colour_key_or_captions(opener: Opener) -> None:
    page = opener("#deadlines").page
    assert page.locator("#panel-deadlines .sec-key, #panel-deadlines tr.sec-cap").count() == 0
    assert page.locator("#panel-deadlines tr.grp .grp-name").count() >= 1


def test_the_more_menu_holds_export_import_and_add_entry(opener: Opener) -> None:
    page = opener().page
    assert page.locator("#export").is_hidden() and page.locator("#add-entry").is_hidden()
    press(page, "Escape")  # the sidebar
    page.focus("#more")
    press(page, "Enter")
    opts = page.locator("#menu .opt").all_inner_texts()
    got = [o.strip() for o in opts]
    assert got[:2] == ["export", "import…"] and got[-1] == "+ add entry"  # add entry is last
    assert len(opts) == 6  # appearance (follow macOS / light / dark) sits between them
    press(page, "End", "Enter")
    assert page.locator("#entry").is_visible()
    assert page.evaluate("document.activeElement.id") == "entry-title"
    press(page, "Escape")
    assert page.locator("#entry").is_hidden()


# ---- the bottom line --------------------------------------------------------------------------


def test_messages_sit_on_a_quiet_bottom_line_and_fade(opener: Opener) -> None:
    page = opener(height=900).page
    press(page, "Shift+ArrowDown", "Escape")
    assert msg(page) == "Choice cleared."
    m = box(page, "#msg")
    assert m["y"] > 900 - 48
    assert page.locator("#msg").evaluate("e => getComputedStyle(e).color") in (
        INK3,
        "rgb(74, 74, 74)",
    )
    page.wait_for_timeout(4400)
    assert msg(page) == ""


def test_every_plain_message_fades(opener: Opener) -> None:
    page = opener().page
    press(page, "d")  # not for me: an ordinary message
    assert msg(page)
    page.wait_for_timeout(4400)
    assert msg(page) == ""


# ---- ⌘K jump box ------------------------------------------------------------------------------


def jump(page: Any, text: str) -> list[str]:
    press(page, "Meta+k")
    assert page.locator("#jump").is_visible()
    assert page.evaluate("document.activeElement.id") == "jump-input"
    page.keyboard.type(text)
    opts: list[str] = page.locator("#jump-list .jump-opt .jump-name").all_inner_texts()
    return opts


def test_cmd_k_jumps_to_a_page(opener: Opener) -> None:
    page = opener().page
    opts = jump(page, "todo")
    assert opts[0] == "To do"
    press(page, "Enter")
    assert page.locator("#jump").is_hidden()
    assert tab(page) == "todo"
    assert page.evaluate("document.activeElement.closest('#panel-todo') !== null")


def test_cmd_k_matches_fuzzily_and_jumps_to_a_person(opener: Opener) -> None:
    page = opener("#deadlines").page
    opts = jump(page, "okafr")
    assert opts[0] == "Madoc Okafor"
    press(page, "Enter")
    assert tab(page) == "people"
    assert sel(page)["name"] == "Madoc Okafor" and sel(page)["focus"]


def test_cmd_k_jumps_to_a_program_even_under_the_fold(opener: Opener) -> None:
    page = opener().page
    opts = jump(page, "cs award")
    assert opts[0] == "CS undergraduate research award"
    press(page, "Enter")
    assert tab(page) == "deadlines"
    assert sel(page)["name"] == "CS undergraduate research award"


def test_arrows_move_through_the_matches(opener: Opener) -> None:
    page = opener().page
    jump(page, "research")
    first = page.locator("#jump-list [aria-selected=true]").inner_text()
    press(page, "ArrowDown")
    second = page.locator("#jump-list [aria-selected=true]").inner_text()
    assert first != second
    active = page.evaluate(
        "document.getElementById('jump-input').getAttribute('aria-activedescendant')"
    )
    assert active and page.locator(f"#{active}").get_attribute("aria-selected") == "true"


def test_esc_closes_the_jump_box_and_returns_focus(opener: Opener) -> None:
    page = opener().page
    jump(page, "zzzz")
    assert "No match" in page.locator("#jump").inner_text()
    press(page, "Escape")
    assert page.locator("#jump").is_hidden()
    assert sel(page)["focus"]
    # v9: no tooltips anywhere, nothing on hover; u shows the ug key
    assert page.locator("body [title]").count() == 0


def test_the_jump_box_and_the_new_chrome_are_in_help_and_footer(opener: Opener) -> None:
    page = opener(width=1920).page
    # the footer names the modifier for the platform: ⌘ on a Mac, Ctrl elsewhere (app.js MOD)
    mod = page.evaluate(
        "/Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '') ? '⌘' : 'Ctrl'"
    )
    assert f"{mod}K jump" in page.locator("#keys").inner_text()
    help_text = page.locator("#help").inner_text()
    assert "⌘K" in help_text and "⌘↑ ⌘↓" in help_text  # static help text, Mac wording


# ---- edges --------------------------------------------------------------------------------------


def test_cmd_arrows_leave_the_search_box_alone(opener: Opener) -> None:
    page = opener().page
    press(page, "/")
    page.keyboard.type("ok")
    press(page, "Meta+ArrowDown")
    assert tab(page) == "people"
    assert page.evaluate("document.activeElement.id") == "search"


def test_an_error_stays_on_the_bottom_line(opener: Opener) -> None:
    page = opener().page
    page.evaluate(
        "() => { const i = document.getElementById('import-file');"
        " const dt = new DataTransfer();"
        " dt.items.add(new File(['not json'], 'bad.json', {type: 'application/json'}));"
        " i.files = dt.files; i.dispatchEvent(new Event('change')); }"
    )
    page.wait_for_function("document.getElementById('msg').textContent !== ''")
    assert "error" in (page.locator("#msg").get_attribute("class") or "")
    page.wait_for_timeout(4400)
    assert msg(page).startswith("Import failed")


def test_the_jump_loosens_a_search_that_hides_the_row(opener: Opener) -> None:
    page = opener().page
    press(page, "/")
    page.keyboard.type("Petrov")
    press(page, "Enter")
    opts = jump(page, "okafr")
    assert opts[0] == "Madoc Okafor"
    press(page, "Enter")
    assert page.locator("#search").input_value() == ""
    assert sel(page)["name"] == "Madoc Okafor" and sel(page)["focus"]


def test_export_from_the_more_menu_by_keyboard(opener: Opener) -> None:
    page = opener().page
    page.focus("#more")
    with page.expect_download() as info:
        press(page, "Enter", "Enter")  # open ⋯, pick "export" (the first item)
    assert info.value.suggested_filename.endswith(".json")


def test_below_1180_the_sidebar_folds_to_its_number_keys(opener: Opener) -> None:
    page = opener(width=1024).page
    side = box(page, "#pages")
    assert side["w"] <= 64
    assert page.locator("#pages .tab-name").first.is_hidden()
    assert keys_of(page) == KEYS


# ---- visual QA fixes (Dec 19) -----------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1920])
def test_the_jump_box_sits_near_the_top(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    jump(page, "")
    assert box(page, ".jump-box")["y"] == pytest.approx(900 * 0.14, abs=2)


@pytest.mark.parametrize("width", [1024, 1280, 1440])
def test_the_search_placeholder_is_never_cut(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    fits = page.locator("#search").evaluate("e => e.scrollWidth <= e.clientWidth")
    assert fits
    # the input is 26ch (the longest placeholder fits whole); the old 270px included the example
    assert box(page, "#search")["w"] >= 200


@pytest.mark.parametrize("width", [1024, 1440])
def test_the_sidebar_foot_rule_meets_the_key_line_rule(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    assert box(page, ".side-foot")["y"] == box(page, ".keys")["y"]


def test_at_1920_the_to_do_panel_is_capped_so_item_names_keep_room(opener: Opener) -> None:
    page = opener("?view=deadlines", width=1920).page
    details(page)
    assert box(page, ".detail")["w"] <= 440
    assert box(page, "#views")["w"] >= 1920 - 224 - 440
    program = box(page, "#panel-deadlines th[data-col=program]")["w"]
    assert program >= 300, program


def test_a_focused_page_draws_no_underline(opener: Opener) -> None:
    page = opener().page
    press(page, "5")
    page.locator("#panel-status").focus()
    assert page.locator("#panel-status").evaluate("e => getComputedStyle(e).boxShadow") == "none"


def test_the_status_rail_fills_the_page_height(opener: Opener) -> None:
    rule = [
        line
        for line in (Path(__file__).parent.parent / "site" / "style.css").read_text().splitlines()
        if "calc(100vh -" in line and "height" in line
    ]
    assert rule and all("106px" in line for line in rule), rule


def test_the_jump_input_and_rows_reach_the_box_edges(opener: Opener) -> None:
    page = opener(width=1440).page
    jump(page, "")
    outer, inner = box(page, ".jump-box"), box(page, "#jump-input")
    assert inner["x"] - outer["x"] <= 1.5 and outer["r"] - inner["r"] <= 1.5


def test_the_sidebar_foot_rule_is_the_key_line_colour(opener: Opener) -> None:
    page = opener().page
    colour = "e => getComputedStyle(e).borderTopColor"
    assert page.locator(".side-foot").evaluate(colour) == page.locator(".keys").evaluate(colour)


def test_at_1920_people_names_and_departments_get_more_room(opener: Opener) -> None:
    page = opener(width=1920).page
    # DESIGN 51: 200px (23 characters) with the rest to the explanation, which was cut; it was 220
    assert box(page, "#panel-people th[data-col=name]")["w"] >= 199
    assert box(page, "#panel-people th[data-col=dept]")["w"] >= 259


# P2 (DESIGN.md 34): the sheet is one list grouped by page, so it scrolls inside the window
# instead of fitting three balanced columns; tests/test_pages_and_keys_browser.py has the rest.
@pytest.mark.parametrize(("width", "height"), [(1280, 900), (1440, 900), (1920, 900)])
def test_the_help_sheet_stays_inside_a_900px_tall_window(
    opener: Opener, width: int, height: int
) -> None:
    page = opener(width=width, height=height).page
    press(page, "?")
    wide = page.evaluate(
        "(() => { const b = document.getElementById('help-box'); return [b.scrollWidth, b.clientWidth]; })()"
    )
    assert wide[0] <= wide[1], wide  # no hidden column to the right
    b = box(page, "#help-box")
    assert b["y"] >= 0 and b["b"] <= height, b  # top and bottom on screen; the list scrolls


def test_the_help_example_is_a_name_the_data_really_has() -> None:
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "site" / "index.html").read_text()
    assert "okfr" not in html and "Okafor" not in html
    assert "“opprt” finds Opportunities" in html
