"""The v7 round on the static site (file://): Esc closes every dialog wherever focus is, plain
"topic filter" wording instead of "lens", no native hover tooltips in the lists, numbered tabs
and the one highlight system (see docs/DESIGN.md).

Headless Chromium with its sandbox on, outside URLs answered locally, the clock pinned to
``CLOCK``; the dataset is ``v6_helpers.v6_items``. Server-backed parts (Status, the inbox
upload, the verified deadlines) are in ``test_status_browser.py``.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    INK3,
    Loaded,
    cols,
    details,
    go_col,
    go_to,
    launch,
    msg,
    names,
    open_by,
    open_url,
    press,
    ready,
    sel,
    stored_items,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("v7") / "site").parent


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


# ---- Esc closes dialogs ---------------------------------------------------------------------


def test_esc_cancels_the_entry_dialog_after_a_click_on_its_heading(opener: Opener) -> None:
    page = opener().page
    open_by(page, "⋯ + add entry")
    page.fill("#entry-title", "Not kept")
    page.click("#entry-heading")
    press(page, "Escape")
    assert page.locator("#entry").is_hidden()
    assert page.locator("td.program:text-is('Not kept')").count() == 0


def test_esc_closes_the_sort_menu_after_focus_left_it(opener: Opener) -> None:
    page = opener().page
    page.click("#sort")
    assert page.locator("#menu").is_visible()
    page.evaluate("document.activeElement.blur()")
    press(page, "Escape")
    assert page.locator("#menu").is_hidden()


@pytest.mark.parametrize(
    ("opener_sel", "dialog", "first"),
    [("⋯ + add entry", "#entry", "entry-title")],  # the topic dialog is gone (design system)
)
def test_a_dialog_without_focus_returns_focus_then_esc_cancels(
    opener: Opener, opener_sel: str, dialog: str, first: str
) -> None:
    page = opener().page
    open_by(page, opener_sel)
    page.evaluate("document.activeElement.blur()")  # the window lost and regained focus
    press(page, "x")
    assert page.evaluate("document.activeElement.id") == first
    assert page.locator(dialog).is_visible()
    page.evaluate("document.activeElement.blur()")
    press(page, "Escape")
    assert page.locator(dialog).is_hidden()


# ---- "topic filter", never "lens" ------------------------------------------------------------


def test_no_visible_text_says_lens(opener: Opener) -> None:
    # the topic (lens) dialog and focus chips are gone; the word must not come back anywhere
    page = opener().page
    seen = page.inner_text("body")
    press(page, "?")
    seen += page.inner_text("#help")
    press(page, "Escape")
    seen += page.inner_text("#keys")
    seen += page.evaluate(
        "Array.from(document.querySelectorAll('[aria-label]')).map(n => n.ariaLabel).join(' ')"
    )
    assert "lens" not in seen.lower()


# ---- no native hover tooltips on the data ----------------------------------------------------


@pytest.mark.parametrize("view", ["people", "deadlines", "starred", "new", "coverage"])
def test_lists_and_the_panel_carry_no_hover_tooltips(opener: Opener, view: str) -> None:
    page = opener(f"?view={view}").page
    details(page)
    # the exceptions: the undergrads column's short codes (open/has/had/no), the links marks and the
    # short department names keep a title (the full word), because the cell alone does not say it
    # on the header and the cells, because the word itself does not explain the code
    titled = page.evaluate(
        "Array.from(document.querySelectorAll('#views [title], #detail [title]'))"
        ".filter(n => !n.closest('.status-ctl, .d-note, .h-ug, td.ug, .h-links, td.dept'))"
        ".map(n => n.outerHTML.slice(0, 80))"
    )
    assert titled == []


def test_cells_that_need_words_keep_an_aria_label(opener: Opener) -> None:
    page = opener(width=1920).page  # the notes column only fits on a wide window
    labels = page.evaluate(
        "Array.from(document.querySelectorAll('#panel-people td.notes'))"
        ".map(n => n.getAttribute('aria-label'))"
    )
    assert labels and all(lbl and (lbl == "No note" or lbl.startswith("Note: ")) for lbl in labels)
    assert page.locator("#panel-people td.star[aria-label]").count() > 0


# ---- explanations: the one-liner or a quiet dash, never filler ---------------------------------


def test_explanations_are_the_checked_one_liner_or_a_dash(browser: Any, tmp_path: Path) -> None:
    from dataclasses import replace

    from v6_helpers import row, v6_items, write

    items = []
    for i in v6_items():
        if i.title == "Azra Lindqvist" and i.profile is not None:
            i = replace(
                i,
                profile=replace(i.profile, one_liner="Diamond quantum sensors", one_liner_key="k"),
            )
        elif i.title == "Rainier Ortega" and i.profile is not None:
            i = replace(i, profile=replace(i.profile, one_liner="Stale line", one_liner_key=None))
        elif i.title == "Nadia Haddad" and i.profile is not None:
            i = replace(i, profile=replace(i.profile, one_liner="", one_liner_key="k"))
        items.append(i)
    loaded = open_url(browser, write(tmp_path / "s", items).as_uri())
    page = loaded.page
    ready(page)

    def cell(name: str) -> str:
        text: str = row(page, name).locator("td.research").inner_text()
        return text

    assert cell("Azra Lindqvist") == "Diamond quantum sensors"
    assert cell("Rainier Ortega") == "—"
    assert cell("Nadia Haddad") == "—"
    texts = page.locator("#panel-people td.research").all_inner_texts()
    assert not [t for t in texts if t.startswith(("Works on", "Studies"))]
    assert loaded.errors == []
    loaded.context.close()


# ---- stars: x toggles one, a plain mono "x" shows it ------------------------------------------


SAVE_SETTLE_MS = 400


def _star_cell(page: Any, key: str) -> Any:
    return page.locator(f'#panel-people tr[data-key="{key}"] td.star')


def test_x_stars_and_unstars_the_row_with_a_plain_x(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Azra Lindqvist")
    key = sel(page)["key"]
    press(page, "x")
    assert stored_items(page)[key]["star"] is True
    assert _star_cell(page, key).text_content() == "x"
    assert _star_cell(page, key).get_attribute("aria-label") == "Starred"
    # the screen-reader line is written 30 ms after the box is cleared: poll, don't sleep
    page.wait_for_function(
        "() => (document.getElementById('sr-say').textContent || '').includes('Starred Azra Lindqvist')",
        timeout=5000,
    )
    assert "nfm" not in stored_items(page)[key]
    page.wait_for_timeout(SAVE_SETTLE_MS)  # the debounced save (300 ms) goes out first
    page.wait_for_load_state("networkidle")  # and reaches the server before the reload
    page.reload()
    ready(page)
    assert _star_cell(page, key).text_content() == "x"
    go_to(page, "Azra Lindqvist")
    press(page, "x")
    assert stored_items(page)[key].get("star") is not True
    assert _star_cell(page, key).text_content() == ""
    assert _star_cell(page, key).get_attribute("aria-label") == "Not starred"


def test_d_sets_a_row_aside_now_that_x_stars(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Madoc Okafor")
    key = sel(page)["key"]
    press(page, "d")
    assert stored_items(page)[key]["nfm"] is True
    # v18: "not doing" folds the row into the Not doing section at the foot
    assert "Madoc Okafor" not in names(page)
    assert msg(page) == "Not doing · moved to Not doing at the bottom"


def test_an_unstarred_cell_is_empty_with_a_faint_x_only_on_the_cursor_row(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Dyfan Reyes-Hart")
    shown = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-people td.star:not(.on)'))
          .map(td => [td.closest('tr').classList.contains('sel'), td.textContent,
                      getComputedStyle(td, '::after').content])"""
    )
    assert shown and all(text == "" for _, text, _ in shown)
    assert {after for here, _, after in shown if here} == {'"x"'}
    assert {after for here, _, after in shown if not here} <= {"none", "normal"}
    assert page.locator("#panel-people th.h-star").inner_text() == "x"


@pytest.mark.parametrize("view", ["people", "deadlines", "starred"])
def test_no_star_glyphs_remain(opener: Opener, view: str) -> None:
    page = opener(f"?view={view}").page
    details(page)
    seen = (
        page.inner_text("body")
        + page.inner_text("#help-box")
        + (page.locator("#keys").text_content() or "")
    )
    assert "★" not in seen and "☆" not in seen
    assert "⇧↑ star" not in seen


def test_help_and_footer_name_x_and_d(opener: Opener) -> None:
    page = opener().page
    keys = page.locator("#keys").text_content() or ""
    assert "x star" in keys and "d not doing" in keys
    help_text = page.inner_text("#help-box")
    assert "x" in help_text and "d" in help_text
    assert "star or unstar the current row" in help_text
    assert "not doing" in help_text


# ---- one highlight system ---------------------------------------------------------------------

CURSOR_ROW = "rgb(248, 247, 244)"  # --cursor-row: the table cursor row, a whisper (v9)
HERE = "rgb(245, 243, 238)"  # --here: where you are (row, chip, menu option, stage, rail, landing)


def _style(page: Any, selector: str, prop: str) -> str:
    value: str = page.locator(selector).first.evaluate(
        f"e => getComputedStyle(e).getPropertyValue('{prop}')"
    )
    return value


FOCUS = "rgb(216, 213, 205)"  # --focus: the focused cell, filled edge to edge (v7c; v18 QA shade)
MARK = "rgb(102, 102, 102) 0px -2px 0px 0px inset"  # v18: ink-3 along the cell's foot, not a bar


@pytest.mark.parametrize("col", ["dept", "status", "page", "email"])
def test_the_focused_cell_fills_its_box_square_with_an_inset_ring(opener: Opener, col: str) -> None:
    page = opener(width=1920, height=1080).page  # the links column only fits on a wide window
    go_to(page, "Azra Lindqvist")
    go_col(page, col)
    focused = '#panel-people tr.sel .stop[tabindex="0"]'
    assert _style(page, focused, "background-color") == FOCUS
    assert _style(page, focused, "box-shadow") == MARK  # v18: the 2px foot rule
    assert _style(page, focused, "border-radius") == "0px"
    # v6 gave a link a 2px ring (the fill alone was 1.2:1); v18's foot rule now marks every
    # cursor, so P3 (DESIGN.md 35) drops the ring: a link is the same fill and rule as a cell
    assert _style(page, focused, "outline-style") == "none"
    assert _style(page, "#panel-people tr.sel > td:first-child", "background-color") == CURSOR_ROW
    if col in ("page", "email"):  # a link fills the slot it occupies, top to bottom
        box = page.locator(focused).evaluate(
            "a => [a.getBoundingClientRect().height, a.closest('td').getBoundingClientRect().height,"
            " a.getBoundingClientRect().width]"
        )
        assert box[0] >= box[1] - 1.5
        # DESIGN 51: a mark (⌂ ↗ @) is named by its header and has no underline; a word keeps one
        assert _style(page, focused, "text-decoration-line") == "none"
        assert box[1] >= 24 and box[2] >= 24  # and its target is no smaller than 24px


def _wait_tint(page: Any, selector: str, prop: str, value: str) -> None:
    """Wait until the first match of ``selector`` has the computed ``prop``. Re-renders replace
    these elements, so a one-shot read can land on a node that is about to be thrown away."""
    page.wait_for_function(
        "([sel, prop, want]) => { const e = document.querySelector(sel);"
        " return !!e && getComputedStyle(e).getPropertyValue(prop) === want; }",
        arg=[selector, prop, value],
        timeout=5000,
    )


def test_every_you_are_here_state_shares_one_tint(opener: Opener) -> None:
    page = opener().page
    details(page)
    # DESIGN 51: the stage you are at reads as the tab you are on (a 2px ink line, no box and no
    # tint), so the only fill in the panel is the cursor
    line = "rgb(43, 43, 43) 0px -2px 0px 0px inset"
    _wait_tint(page, "#detail .act.stage.on", "box-shadow", line)
    _wait_tint(page, "#detail .act.stage.on", "background-color", "rgba(0, 0, 0, 0)")
    _wait_tint(page, ".subtab.active", "box-shadow", line)
    page.click("#sort")
    page.locator("#menu .opt").first.focus()
    # the menu's cursor option is filled like a focused cell, with no bar down its edge (v18:
    # the same 2px rule along its foot)
    _wait_tint(page, "#menu .opt:focus", "background-color", FOCUS)
    _wait_tint(page, "#menu .opt:focus", "box-shadow", MARK)


# ---- choosing several rows: ⇧↑↓, ⇧-click, ⌘-click; Esc clears ---------------------------------


def _picked(page: Any) -> list[str]:
    result: list[str] = page.evaluate(
        "Array.from(document.querySelectorAll('#panel-people tr.picked td.name'))"
        ".map(td => td.textContent)"
    )
    return result


def test_shift_arrows_choose_a_range_and_shift_up_no_longer_stars(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Aisha Ravensby")
    key = sel(page)["key"]
    press(page, "Shift+ArrowDown", "Shift+ArrowDown")
    assert _picked(page) == ["Aisha Ravensby", "Merewyn Bell", "Priya Venkataraman"]
    assert sel(page)["name"] == "Priya Venkataraman" and sel(page)["focus"]
    press(page, "Shift+ArrowUp")
    assert _picked(page) == ["Aisha Ravensby", "Merewyn Bell"]
    press(page, "Shift+ArrowUp", "Shift+ArrowUp")
    assert _picked(page)[-1] == "Aisha Ravensby" and len(_picked(page)) == 2
    assert stored_items(page).get(key, {}).get("star") is not True
    assert "2 chosen" in msg(page)
    first = "#panel-people tr.picked > td:first-child"
    # the cursor row inside the range keeps the chosen tint; its focused cell marks it (v9)
    assert _style(page, first, "background-color") == HERE
    # no bar on any row (design system): the cursor is the tint, chosen rows the quieter tint
    assert _style(page, first, "box-shadow") == "none"
    press(page, "Shift+ArrowDown", "Shift+ArrowDown")
    others = "#panel-people tr.picked:not(.sel) > td:first-child"
    assert _style(page, others, "box-shadow") == "none"
    assert _style(page, others, "background-color") == HERE
    assert page.locator("#panel-people tr.picked").first.get_attribute("aria-selected") == "true"


def test_plain_arrows_and_esc_clear_the_choice(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Aisha Ravensby")
    press(page, "Shift+ArrowDown")
    press(page, "ArrowDown")
    assert _picked(page) == []
    press(page, "Shift+ArrowDown", "Escape")
    assert _picked(page) == []
    assert sel(page)["focus"]  # Esc cleared the choice; it did not go up to the toolbar
    assert page.evaluate("document.activeElement.closest('.top')") is None


def test_shift_click_takes_a_range_and_cmd_click_toggles_one(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Aisha Ravensby")
    page.locator("#panel-people td.name", has_text="Marisol Suzuki").click(modifiers=["Shift"])
    assert _picked(page) == [
        "Aisha Ravensby",
        "Merewyn Bell",
        "Priya Venkataraman",
        "Marisol Suzuki",
    ]
    page.locator("#panel-people td.name", has_text="Saffi Marchetti").click(
        modifiers=["ControlOrMeta"]
    )
    assert _picked(page)[-1] == "Saffi Marchetti" and len(_picked(page)) == 5
    page.locator("#panel-people td.name", has_text="Merewyn Bell").click(
        modifiers=["ControlOrMeta"]
    )
    assert "Merewyn Bell" not in _picked(page) and len(_picked(page)) == 4
    page.locator("#panel-people td.name", has_text="Lena Fischbach").click()
    assert _picked(page) == []


def test_the_choice_survives_a_re_render(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Aisha Ravensby")
    press(page, "Shift+ArrowDown")
    page.click("#panel-people th.h-dept")
    assert sorted(_picked(page)) == ["Aisha Ravensby", "Merewyn Bell"]


# ---- ⌘C copies what you are on -----------------------------------------------------------------


def _copied(page: Any) -> str:
    page.wait_for_timeout(50)
    text: str = page.evaluate("window.__copied[window.__copied.length - 1] || ''")
    return text


def _href(page: Any, name: str, key: str) -> str:
    value: str = page.evaluate(
        "([n, k]) => { const r = Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))"
        ".find(r => r.querySelector('td.name').textContent === n);"
        " const a = r.querySelector('.stop[data-key=\"' + k + '\"]');"
        " return a ? a.href || a.dataset.address : ''; }",
        [name, key],
    )
    return value


def test_cmd_c_on_chosen_rows_copies_a_clean_list(opener: Opener) -> None:
    page = opener(width=1920, height=1080).page  # _href reads the links column
    press(page, "p")  # by relevance: Azra, then Madoc (v20: starred first is on by default)
    go_to(page, "Azra Lindqvist")
    press(page, "Shift+ArrowDown", "Shift+ArrowDown")
    press(page, "ControlOrMeta+c")
    lines = _copied(page).split("\n")
    assert len(lines) == 3
    azra = lines[0].split(" — ")
    assert azra[0] == "Azra Lindqvist" and azra[1] == "Pritzker School of Molecular Engineering"
    assert azra[2] == _href(page, "Azra Lindqvist", "email")
    maya = lines[1].split(" — ")
    assert maya[0] == "Madoc Okafor" and maya[1] == "Computer Science"
    assert maya[2] == _href(page, "Madoc Okafor", "email")
    assert maya[3] == _href(page, "Madoc Okafor", "page")
    # the third by relevance (the People audit: the undergrad signal no longer orders fit ties)
    assert lines[2].split(" — ")[0] == "Nadia Haddad"
    assert msg(page) == "Copied 3 rows."


@pytest.mark.parametrize("col", ["email", "page"])
def test_cmd_c_on_a_link_copies_the_address(opener: Opener, col: str) -> None:
    page = opener(width=1920, height=1080).page
    go_to(page, "Madoc Okafor")
    go_col(page, col)
    press(page, "ControlOrMeta+c")
    want = _href(page, "Madoc Okafor", col)
    assert _copied(page) == want
    assert msg(page) == ("Copied the address." if col == "email" else "Copied the link.")


def test_cmd_c_on_a_row_copies_the_name(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Madoc Okafor")
    go_col(page, "dept")
    press(page, "ControlOrMeta+c")
    assert _copied(page) == "Madoc Okafor"
    assert msg(page) == "Copied the name."


def test_the_edit_menus_copy_reaches_the_same_handler(opener: Opener) -> None:
    # In the Mac app, Edit > Copy (⌘C) sends copy: to the web view: a copy event, not a keydown.
    page = opener().page
    go_to(page, "Aisha Ravensby")
    press(page, "Shift+ArrowDown")
    data = page.evaluate(
        """() => { const dt = new DataTransfer();
          const e = new ClipboardEvent('copy', {clipboardData: dt, bubbles: true, cancelable: true});
          document.activeElement.dispatchEvent(e);
          return [dt.getData('text/plain'), e.defaultPrevented]; }"""
    )
    assert data[1] is True
    assert [ln.split(" — ")[0] for ln in data[0].split("\n")] == ["Aisha Ravensby", "Merewyn Bell"]
    assert msg(page) == "Copied 2 rows."


def test_the_site_is_called_atlr(opener: Opener) -> None:
    page = opener().page
    assert page.title() == "atlr"
    assert page.inner_text(".brand") == "atlr"


@pytest.mark.parametrize("view", ["people", "deadlines", "starred"])
@pytest.mark.parametrize("width", [1280, 1440])
def test_the_toolbar_stays_on_one_row_from_1280(opener: Opener, view: str, width: int) -> None:
    page = opener(f"?view={view}&lens=quantum", width=width).page
    if view == "deadlines":
        press(page, "t")
    page.evaluate("document.getElementById('count-status').textContent = '12 to check'")  # served
    assert page.evaluate("document.getElementById('toolbar').offsetHeight") <= 40


@pytest.mark.parametrize("width", [1280, 1440])
def test_the_footer_leads_with_the_way_to_every_key(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    keys = page.locator("#keys").text_content() or ""
    assert keys.startswith("? all keys · 1–5 pages · ")


# ---- unverified people (the faculty check's OpenAlex-only verdicts) ---------------------------


def test_openalex_only_people_carry_a_quiet_unverified_tag(browser: Any, tmp_path: Path) -> None:
    from v6_helpers import patch_items, row, v6_items, write

    out = write(tmp_path / "s", v6_items()).parent

    def mark(items: list[dict[str, Any]]) -> None:
        for i in items:
            if i["title"] == "Azra Lindqvist":
                i["faculty_check"] = "affiliation"
            elif i["title"] == "Madoc Okafor":
                i["faculty_check"] = "tracked"
            elif i["title"] == "Rainier Ortega":
                i["faculty_check"] = "listed"  # on an official people page: not unverified

    patch_items(out, mark)
    loaded = open_url(browser, (out / "index.html").as_uri(), state=v6_state())
    page = loaded.page
    ready(page)
    page.locator('#panel-people tr[data-key="fold:outside"] td').click()  # their own group
    # Drawn in the department cell (CSS ::before from data-mark), so the name is never cut.
    tagged = page.evaluate(
        "Array.from(document.querySelectorAll('#panel-people td.dept[data-mark]'))"
        ".map(t => [t.closest('tr').querySelector('td.name').textContent,"
        " getComputedStyle(t, '::before').content, getComputedStyle(t, '::before').color])"
    )
    assert sorted(tagged) == [
        ["Azra Lindqvist", '"unverified · "', INK3],
        ["Madoc Okafor", '"unverified · "', INK3],
    ]
    assert row(page, "Dyfan Reyes-Hart").count() == 1  # no field at all: no tag
    go_to(page, "Azra Lindqvist")
    details(page)
    assert "unverified (not in a UChicago faculty directory)" in page.inner_text("#detail")
    assert loaded.errors == []
    loaded.context.close()


def test_reporter_only_people_are_labelled_by_their_source(browser: Any, tmp_path: Path) -> None:
    from v6_helpers import patch_items, v6_items, write

    out = write(tmp_path / "s", v6_items()).parent

    def mark(items: list[dict[str, Any]]) -> None:
        for i in items:
            if i["title"] == "Azra Lindqvist":
                i["in_directory"] = False
                i["sources"] = ["NIH RePORTER"]
            elif i["title"] == "Madoc Okafor":
                i["in_directory"] = False
                i["sources"] = ["NIH RePORTER", "OpenAlex: neuroscience"]
            elif i["title"] == "Rainier Ortega":
                i["in_directory"] = False
                i["sources"] = ["OpenAlex: neuroscience"]

    patch_items(out, mark)
    loaded = open_url(browser, (out / "index.html").as_uri(), state=v6_state())
    page = loaded.page
    ready(page)
    texts = {}
    for name in ("Azra Lindqvist", "Madoc Okafor", "Rainier Ortega"):
        go_to(page, name)
        details(page)
        texts[name] = page.inner_text("#detail")
    grants = "found via NIH RePORTER (NIH-funded PI"
    assert (
        grants in texts["Azra Lindqvist"]
        and "found via publications" not in texts["Azra Lindqvist"]
    )
    assert grants in texts["Madoc Okafor"] and "found via publications" in texts["Madoc Okafor"]
    assert (
        grants not in texts["Rainier Ortega"]
        and "found via publications" in texts["Rainier Ortega"]
    )
    assert loaded.errors == []
    loaded.context.close()


# ---- review round: keys, messages, drafts ------------------------------------------------------


def test_number_keys_work_from_the_toolbar(opener: Opener) -> None:
    page = opener().page
    press(page, "Escape", "ArrowRight", "ArrowRight")  # sidebar, search, then sort
    assert page.evaluate("document.activeElement.id") == "sort"
    press(page, "4")
    assert page.evaluate("document.body.dataset.tab") == "status"
    press(page, "3")
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    page.click("#search")
    page.keyboard.type("4")
    assert page.locator("#search").input_value() == "4"  # typing in search stays typing
    assert page.evaluate("document.body.dataset.tab") == "deadlines"


def test_brief_messages_clear_on_their_own_and_on_a_page_change(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Aisha Ravensby")
    press(page, "Shift+ArrowDown", "Escape")
    assert msg(page) == "Choice cleared."
    page.wait_for_timeout(4300)
    assert msg(page) == ""
    press(page, "Shift+ArrowDown")
    assert "chosen" in msg(page)
    press(page, "3")
    assert msg(page) == ""


def test_cmd_c_on_an_address_never_copies_a_mail_link(opener: Opener) -> None:
    """DESIGN 62: there is no mail link left to fall back to (one with a bad escape was copied whole);
    a saved entry with such a link is in test_site_browser."""
    page = opener(width=1920, height=1080).page
    go_to(page, "Madoc Okafor")
    go_col(page, "email")
    assert page.locator("#panel-people a[href^='mailto:']").count() == 0
    press(page, "ControlOrMeta+c")
    assert _copied(page) == _href(page, "Madoc Okafor", "email")
    assert "mailto" not in _copied(page) and "@" in _copied(page)
    assert page.evaluate("window.__errors || []") == []


def test_the_key_change_is_explained_once_to_someone_with_saved_state(opener: Opener) -> None:
    page = opener().page  # v6_state: stars and statuses already saved
    # v17's page keys are told in the same breath (DESIGN.md 17)
    assert msg(page).startswith("Keys changed: x stars now; not doing moved to d; 4 Status")
    assert page.evaluate("() => localStorage.getItem('atelier.notice.x-stars.v1')") == "seen"
    assert page.evaluate("() => localStorage.getItem('atelier.notice.keys.v2')") == "seen"
    page.reload()
    ready(page)
    page.wait_for_timeout(300)  # let any load-time notice render before reading it
    assert "Keys changed" not in msg(page)


def test_a_first_visit_hears_nothing_about_old_keys(opener: Opener) -> None:
    page = opener(state=None).page
    assert "Keys changed" not in msg(page)


@pytest.mark.parametrize(
    ("opener_sel", "field", "dialog"),
    [("⋯ + add entry", "#entry-title", "#entry")],  # the topic dialog is gone
)
def test_esc_keeps_a_draft_that_comes_back(
    opener: Opener, opener_sel: str, field: str, dialog: str
) -> None:
    page = opener().page
    open_by(page, opener_sel)
    page.fill(field, "Half typed")
    press(page, "Escape")
    assert page.locator(dialog).is_hidden()
    assert "draft" in msg(page).lower()
    open_by(page, opener_sel)
    assert page.locator(field).input_value() == "Half typed"
    page.fill(field, "")
    press(page, "Escape")
    open_by(page, opener_sel)
    assert page.locator(field).input_value() == ""


# ---- review round: what you see ------------------------------------------------------------------


@pytest.mark.parametrize("view", ["people", "deadlines", "starred", "new", "coverage", "status"])
def test_nothing_on_the_page_has_a_native_tooltip(browser: Any, site: Path, view: str) -> None:
    loaded = open_url(browser, (site / "index.html").as_uri() + f"?view={view}", state=v6_state())
    page = loaded.page
    page.wait_for_timeout(200)
    if view != "status":
        ready(page)
        details(page)
    # the undergrads column keeps its title (its short codes need the key); nothing else may
    titled = page.evaluate(
        "Array.from(document.querySelectorAll('[title]')).filter(n => !n.matches('.h-ug, td.ug, .h-links, td.dept'))"
        ".map(n => n.outerHTML.slice(0, 90))"
    )
    assert titled == []
    loaded.context.close()


RULE_UNDER = "rgb(102, 102, 102) 0px -2px 0px 0px inset"  # item 25: the foot rule of a table's cell


@pytest.mark.parametrize("target", ["#search", "#sort", "#ai-role", "#field", "#pin", "#more"])
def test_toolbar_focus_is_a_tint_with_an_underline_and_no_ring(opener: Opener, target: str) -> None:
    page = opener().page
    press(page, "Escape")
    page.focus(target)
    sel_ = target + ":focus"
    assert page.locator(sel_).count() == 1
    assert _style(page, sel_, "outline-style") == "none"
    assert _style(page, sel_, "background-color") == "rgb(216, 213, 205)"
    assert _style(page, sel_, "border-radius") == "0px"
    assert _style(page, sel_, "box-shadow") == RULE_UNDER


@pytest.mark.parametrize("width", [1280, 1440])
def test_the_toolbar_holds_real_counts_on_one_row(opener: Opener, width: int) -> None:
    page = opener("?view=deadlines", width=width).page
    press(page, "t")
    page.evaluate(
        """() => { const set = (id, t) => document.getElementById(id).textContent = t;
          set('count-people', '1234'); set('count-deadlines', '93'); set('count-starred', '27');
          set('count-status', '2 to check'); set('count-new', '118');
          const t = document.getElementById('talks');
          t.textContent = t.textContent.replace(/\\d+$/, '10'); }"""
    )
    assert page.evaluate("document.getElementById('toolbar').offsetHeight") <= 40
    # v8c: the pages moved to the sidebar, so the whole words fit at every width
    # (v20 / the People audit: starred first is on by default for people, and saved)
    assert page.inner_text("#pin") == "[x] starred first"


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_deadlines_key_is_one_quiet_line_and_never_cut(opener: Opener, width: int) -> None:
    page = opener("?view=deadlines", width=width).page
    # design system: no colour key, no highlight words; one "~" note in the band (v9)
    assert page.locator("#panel-deadlines .sec-key").count() == 0
    strip = page.locator("#lens-strip").inner_text()
    assert "~ date not confirmed" in strip
    for words in ("closing soon", "worth a look", "? unconfirmed"):
        assert words not in strip
    cut = page.evaluate(
        """() => Array.from(document.querySelectorAll('#lens-strip .dim'))
          .filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.textContent)"""
    )
    assert cut == []


def test_the_panel_keeps_the_department(opener: Opener) -> None:
    # at 1440 the undergrads code and status now outrank the department column; at 1024, where
    # research goes first, the department stays
    page = opener(width=1024).page
    details(page)
    assert "dept" in cols(page)


# ---- not current UChicago faculty: their own group at the bottom, whatever the sort ------------


def _faculty_site(tmp_path: Path) -> Path:
    from v6_helpers import patch_items, v6_items, write

    out = write(tmp_path / "s", v6_items()).parent
    status = {
        "Azra Lindqvist": "emeritus",
        "Aisha Ravensby": "elsewhere",
        "Kwame Asante": "core",
        "Edric Sorensen": "visiting",
    }

    def mark(items: list[dict[str, Any]]) -> None:
        for i in items:
            if i["title"] in status:
                i["faculty_status"] = status[i["title"]]
            if i["title"] == "Aisha Ravensby":
                i["faculty_note"] = "primary appointment elsewhere: Example State University"
            if i["title"] == "Madoc Okafor":
                i["faculty_check"] = "affiliation"  # no faculty_status: the check alone counts

    patch_items(out, mark)
    return out


OUTSIDE = ["Aisha Ravensby", "Azra Lindqvist", "Edric Sorensen", "Madoc Okafor"]


def _names_after_fold(page: Any) -> tuple[list[str], list[str]]:
    value: tuple[list[str], list[str]] = page.evaluate(
        """() => { const rows = Array.from(document.querySelectorAll(
            '.panel:not([hidden]) tbody tr'));
          const i = rows.findIndex(r => r.dataset.key === 'fold:outside'
            || r.classList.contains('out-cap'));
          const name = r => (r.querySelector('td.name') || {}).textContent;
          return [rows.slice(0, i < 0 ? rows.length : i).map(name).filter(Boolean),
                  i < 0 ? [] : rows.slice(i + 1).map(name).filter(Boolean)]; }"""
    )
    return value


def test_people_who_are_not_current_faculty_fold_to_the_bottom(
    browser: Any, tmp_path: Path
) -> None:
    out = _faculty_site(tmp_path)
    loaded = open_url(browser, (out / "index.html").as_uri(), state=v6_state())
    page = loaded.page
    ready(page)
    fold = page.locator('#panel-people tr[data-key="fold:outside"]')
    assert fold.inner_text().startswith("▸ not current UChicago faculty (4)")
    # the list is rebuilt after load; wait until the fold row is the last row, then check it
    page.wait_for_function(
        "() => { const r = document.querySelector('#panel-people tr[data-key=\"fold:outside\"]');"
        " return !!r && r === r.parentNode.lastElementChild; }",
        timeout=5000,
    )
    assert fold.evaluate("r => r === r.parentNode.lastElementChild")
    above, below = _names_after_fold(page)
    assert not set(OUTSIDE) & set(above) and below == []
    assert "Kwame Asante" in above
    go_to(page, "Lena Fischbach")
    press(page, "End")
    press(page, "Enter")  # opens the group
    for sort in ("name", "name", "dept", "status"):
        page.click(f"#panel-people th.h-{sort}")
        above, below = _names_after_fold(page)
        assert sorted(below) == OUTSIDE, sort
        assert not set(OUTSIDE) & set(above), sort
    assert loaded.errors == []
    loaded.context.close()


def test_a_starred_outsider_stays_in_the_group_but_shows_in_starred(
    browser: Any, tmp_path: Path
) -> None:
    out = _faculty_site(tmp_path)
    loaded = open_url(browser, (out / "index.html").as_uri(), state=v6_state())
    page = loaded.page
    ready(page)
    page.locator('#panel-people tr[data-key="fold:outside"] td').click()
    page.locator("#panel-people td.name", has_text="Aisha Ravensby").click()
    press(page, "x")
    above, below = _names_after_fold(page)
    # starred-first does not lift it
    assert "Aisha Ravensby" in below and "Aisha Ravensby" not in above
    press(page, "}")  # Starred, a tab of People
    above, below = _names_after_fold(page)
    assert "Aisha Ravensby" in below  # shown in Starred, under its own caption
    assert (
        page.locator("#panel-starred tr.out-cap")
        .inner_text()
        .startswith("Not current UChicago faculty")  # DESIGN 51: a group heading like the others
    )
    press(page, "1")
    page.locator("#panel-people td.name", has_text="Aisha Ravensby").click()
    details(page)
    assert "primary appointment elsewhere: Example State University" in page.inner_text("#detail")
    marks = page.evaluate(
        "Object.fromEntries(Array.from(document.querySelectorAll('#panel-people td.dept[data-mark]'))"
        ".map(t => [t.closest('tr').querySelector('td.name').textContent, t.dataset.mark]))"
    )
    assert marks == {
        "Azra Lindqvist": "emeritus",
        "Aisha Ravensby": "appointment elsewhere",
        "Edric Sorensen": "visiting",
        "Madoc Okafor": "unverified",
    }
    loaded.context.close()


def test_without_the_fields_there_is_no_group(opener: Opener) -> None:
    page = opener().page
    assert page.locator('tr[data-key="fold:outside"], tr.out-cap').count() == 0


# ---- quiet stars: the x is the feedback ------------------------------------------------------------


def test_D082_a_star_is_silent_and_told_to_screen_readers(opener: Opener) -> None:
    """D082, turned round: P9 (DESIGN 41) had put a line back ("Starred · pinned to the top",
    "Unstarred"). The x in the row is the answer; a screen reader still hears the name."""
    page = opener().page
    go_to(page, "Aisha Ravensby")
    press(page, "x")
    page.wait_for_function(
        "() => (document.getElementById('sr-say').textContent || '').includes('Starred Aisha Ravensby')",
        timeout=5000,
    )
    assert msg(page) == ""
    assert "Starred Aisha Ravensby" in (page.locator("#sr-say").text_content() or "")
    assert page.locator("#sr-say").get_attribute("aria-live") == "polite"
    box = page.locator("#sr-say").evaluate("n => n.getBoundingClientRect().width")
    assert box <= 1
    go_to(page, "Aisha Ravensby")  # the starred row moved to the top; the cursor did not
    press(page, "x")
    page.wait_for_function(
        "() => (document.getElementById('sr-say').textContent || '').includes('Unstarred Aisha Ravensby')",
        timeout=5000,
    )
    assert msg(page) == ""
    assert "Unstarred Aisha Ravensby" in (page.locator("#sr-say").text_content() or "")


def test_no_message_carries_an_again_or_undo_hint(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Aisha Ravensby")
    press(page, "d")
    seen = msg(page) + (page.locator("#sr-say").text_content() or "")
    assert "again" not in seen and "undoes" not in seen


def test_no_copy_mentions_an_arrow_star_key() -> None:
    site_dir = Path(__file__).resolve().parent.parent / "site"
    for name in ("app.js", "index.html"):
        text = (site_dir / name).read_text(encoding="utf-8")
        # v8c: ⌘↑ ⌘↓ step through the pages now, so only the old star wording is stale
        for stale in ("⌘↑ star", "⇧↑ star", "⇧↑ again", "Command-Up"):
            assert stale not in text, (name, stale)


# ---- visual QA round 2 ----------------------------------------------------------------------------


def test_the_selected_tab_is_tinted_not_bold_or_barred_and_chips_are_square(opener: Opener) -> None:
    page = opener().page
    # design system: the selected page is only tinted (no bold, no bar down its left edge)
    assert _style(page, "#tab-people", "font-weight") == "400"
    assert _style(page, "#tab-people", "background-color") == HERE
    assert _style(page, "#tab-people", "box-shadow") == "none"
    assert _style(page, "#tab-deadlines", "box-shadow") == "none"
    assert _style(page, "#tab-deadlines", "background-color") != HERE
    radii = page.evaluate(  # the focus chips are gone: the toolbar controls are the square ones
        "Array.from(document.querySelectorAll('#toolbar .tb'))"
        ".map(c => getComputedStyle(c).borderRadius)"
    )
    assert radii and set(radii) == {"0px"}


@pytest.mark.parametrize("view", ["people", "deadlines"])
@pytest.mark.parametrize("width", [1024, 1280, 1440])
def test_the_footer_drops_whole_hints_never_cuts_one(opener: Opener, view: str, width: int) -> None:
    page = opener(f"?view={view}", width=width).page
    keys = page.evaluate(
        """() => { const k = document.getElementById('keys');
          return [k.scrollWidth, k.clientWidth, k.textContent]; }"""
    )
    assert keys[0] <= keys[1] + 1
    assert keys[2].startswith("? all keys · 1–5 pages")
    assert "…" not in keys[2]
    assert not keys[2].endswith(" · ")


@pytest.mark.xfail(
    strict=True,
    reason="site bug: the band's 'next:' line is no longer shortened in the name; a long title "
    "pushes the date past the CSS ellipsis (scrollWidth 1299 > clientWidth 252), so the date is cut",
)
def test_the_next_line_shortens_the_name_never_the_date(browser: Any, tmp_path: Path) -> None:
    from v6_helpers import patch_items, v6_items, write

    out = write(tmp_path / "s", v6_items()).parent
    long = "Applied already award, " + "with a very long official program title " * 3

    def rename(items: list[dict[str, Any]]) -> None:
        for i in items:
            if i["title"] == "Applied already award":
                i["title"] = long

    patch_items(out, rename)
    loaded = open_url(browser, (out / "index.html").as_uri() + "?view=deadlines", width=1280)
    page = loaded.page
    ready(page)
    lead = page.locator("#lens-strip .lead")
    text = lead.inner_text()
    assert text.endswith("· Dec 21 · 4 days"), text
    assert "…" in text
    assert lead.evaluate("n => n.scrollWidth <= n.clientWidth + 1")
    loaded.context.close()


def test_the_status_word_sits_in_the_department_and_the_name_is_whole(
    browser: Any, tmp_path: Path
) -> None:
    out = _faculty_site(tmp_path)
    loaded = open_url(browser, (out / "index.html").as_uri(), state=v6_state(), width=1440)
    page = loaded.page
    ready(page)
    page.locator('#panel-people tr[data-key="fold:outside"] td').click()
    assert page.locator("#panel-people td.name[data-mark]").count() == 0
    dept = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-people td.dept[data-mark]'))
          .map(t => [t.closest('tr').querySelector('td.name').textContent, t.dataset.mark,
                     getComputedStyle(t, '::before').content])"""
    )
    assert ["Azra Lindqvist", "emeritus", '"emeritus · "'] in dept
    names_cut = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-people td.name'))
          .filter(t => t.scrollWidth > t.clientWidth + 1).map(t => t.textContent)"""
    )
    assert names_cut == []
    loaded.context.close()


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_panel_keeps_the_star_and_a_readable_item_column(opener: Opener, width: int) -> None:
    """v8 (QA, v12): with the panel open "kind" is gone and "who can apply" is narrow; the item
    column keeps its room and the table never scrolls sideways. (No flag column any more.)"""
    page = opener("?view=deadlines", width=width).page
    details(page)
    shown = cols(page)
    for key in ("star", "date", "program"):
        assert key in shown, shown
    assert "flag" not in shown and "kind" not in shown, (
        shown
    )  # v12: the panel says the kind; the name wins
    program = page.locator("#panel-deadlines th[data-col=program]").evaluate(
        "t => t.getBoundingClientRect().width"
    )
    assert program >= 400, program  # v12: 400px for the name
    assert page.evaluate(
        "(() => { const v = document.getElementById('views');"
        " return v.scrollWidth <= v.clientWidth; })()"
    )
