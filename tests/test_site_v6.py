"""The v6 design's own checks:
layout geometry at every size, the column drop order, keyboard navigation, x stars, sorting,
pinning, lenses, the details panel, what colour may mean, link attributes and the talks toggle.

Headless Chromium with its sandbox on; every outside URL is answered locally; the clock is
pinned to ``CLOCK`` (Dec 17, 2026). The dataset is the demo plus 30 more people and a handful
of deadlines chosen for the colour rules (``v6_helpers.v6_items``).
"""

import itertools
import re
import warnings
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    FIRST_YEARS,
    GREEN,
    INK,
    OFF_TALK,
    READY,
    RED,
    SOON_TALK,
    URGENT,
    URGENT_APPLIED,
    URGENT_INELIGIBLE,
    URGENT_UNCONFIRMED,
    Loaded,
    cols,
    detail,
    details,
    go_col,
    go_to,
    launch,
    names,
    open_url,
    press,
    programs_shown,
    ready,
    row,
    rows,
    sel,
    stored,
    stored_items,
    stores_lost,
    undo,
    v6_items,
    v6_state,
    with_one_liner,
    write,
    write_v6,
)

pytestmark = pytest.mark.browser
# v8c: the old 1440 layout plus the page sidebar (224px since P7), for tests that need its columns
WIDE = 1440 + 224

Opener = Callable[..., Loaded]

GEOMETRY_JS = r"""
() => {
  const bad = [];
  const R = (n) => n.getBoundingClientRect();
  const inter = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 &&
                          Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
  const vh = innerHeight;
  const panel = document.querySelector('.panel:not([hidden])');
  const table = panel.querySelector('table.grid');
  const views = document.getElementById('views');
  const name = (n) => (n.className || n.tagName) + ' "' + (n.textContent || '').slice(0, 30) + '"';
  if (views.scrollWidth > views.clientWidth + 1)
    bad.push('views scrolls horizontally: ' + views.scrollWidth + '>' + views.clientWidth);
  const rows = [table.tHead.rows[0]].concat(Array.from(table.tBodies[0].rows).filter(r => {
    const b = R(r); return b.bottom > 0 && b.top < vh; }));
  const heights = new Set();
  let checked = 0, ellipsized = 0;
  for (const tr of rows) {
    const cells = Array.from(tr.cells);
    for (let i = 0; i < cells.length; i++) {
      const c = cells[i]; checked++;
      for (let j = i + 1; j < cells.length; j++)
        if (inter(R(c), R(cells[j]))) bad.push('cells overlap: ' + name(c) + ' / ' + name(cells[j]));
      const cs = getComputedStyle(c);
      if (c.scrollWidth > c.clientWidth + 1) {
        if (cs.textOverflow !== 'ellipsis' || cs.overflowX !== 'hidden')
          bad.push('overflow without ellipsis: ' + name(c) + ' ' + c.scrollWidth + '>' + c.clientWidth);
        else ellipsized++;
      }
      if (c.scrollHeight > c.clientHeight + 1 && !tr.classList.contains('empty'))
        bad.push('vertical clip: ' + name(c));
      const cb = R(c);
      for (const k of c.querySelectorAll('a, .slot')) {
        const kb = R(k);
        if (kb.width && (kb.left < cb.left - 0.5 || kb.right > cb.right + 0.5))
          bad.push('child outside cell: ' + name(k) + ' in ' + name(c));
      }
    }
    // DESIGN 51: a group's name has 8px more above it; the rows you stand on share one height
    if (tr.parentNode.tagName === 'TBODY' && !tr.classList.contains('empty') && !tr.classList.contains('grp'))
      heights.add(Math.round(R(tr).height * 10) / 10);
  }
  if (heights.size > 1) bad.push('row heights differ: ' + Array.from(heights).join(','));
  const ths = Array.from(table.tHead.rows[0].cells);
  const first = Array.from(table.tBodies[0].rows).find(r => r.cells.length === ths.length);
  if (first) ths.forEach((th, i) => {
    const a = R(th), b = R(first.cells[i]);
    if (Math.abs(a.left - b.left) > 0.5 || Math.abs(a.right - b.right) > 0.5)
      bad.push('header misaligned: ' + th.textContent);
  });
  for (const sel of ['#toolbar', '#lens-strip', '#pages']) {
    const box = document.querySelector(sel); if (!box || !box.getClientRects().length) continue;
    const kids = Array.from(box.querySelectorAll(':scope > *, .tabs > *, .bar-right > *'))
      .filter(k => k.getClientRects().length && !k.classList.contains('tabs')
                   && !k.classList.contains('bar-right') && !k.classList.contains('sr-only'));
    for (let i = 0; i < kids.length; i++) {
      const kb = R(kids[i]);
      if (kb.right > innerWidth + 0.5) bad.push('off-screen: ' + name(kids[i]));
      for (let j = i + 1; j < kids.length; j++)
        if (kids[j].getClientRects().length && inter(kb, R(kids[j])))
          bad.push('chrome overlap: ' + name(kids[i]) + ' / ' + name(kids[j]));
      const cs = getComputedStyle(kids[i]);
      if (kids[i].scrollWidth > kids[i].clientWidth + 1 && kids[i].tagName !== 'INPUT'
          && cs.textOverflow !== 'ellipsis') bad.push('chrome text clipped: ' + name(kids[i]));
    }
  }
  const d = document.getElementById('detail');
  if (d.getClientRects().length && inter(R(d), R(views))) bad.push('panel overlaps table');
  if (d.getClientRects().length) for (const n of d.querySelectorAll('.d-body *')) {
    const b = R(n);
    if (b.width && b.right > R(d).right + 0.5) { bad.push('panel content overflows: ' + name(n)); break; }
  }
  return { bad, checked, ellipsized, heights: Array.from(heights),
           cols: ths.map(t => t.dataset.col).join(','), rows: rows.length - 1 };
}
"""

SIZES = [(1024, 720), (1280, 800), (1440, 900), (1920, 1080)]
SCENES = [
    ("people", ""),
    ("deadlines", "?view=deadlines"),
    ("starred", "?view=starred"),
    ("new", "?view=new"),
    ("coverage", "?view=coverage"),
]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("v6") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    """Open the v6 site (seeded with ``v6_state`` unless ``state`` says otherwise); at the end
    every page opened must have run without a console error or a dialog."""
    opened: list[Loaded] = []

    def go(query: str = "", *, index: Path | None = None, **kw: Any) -> Loaded:
        kw.setdefault("state", v6_state())
        loaded = open_url(browser, (index or site / "index.html").as_uri() + query, **kw)
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        assert loaded.dialogs == []
        loaded.context.close()


# ---- geometry ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("width", "height"), SIZES)
def test_geometry_holds_in_every_view_with_and_without_the_panel(
    opener: Opener, width: int, height: int
) -> None:
    """No overlap between sibling cells or chrome, overflow only as an ellipsis, one row
    height, headers aligned with their columns, nothing off screen, the panel beside the table."""
    loaded = opener(width=width, height=height)
    page = loaded.page
    for name, query in SCENES:
        for with_panel in (False, True):
            page.goto(page.url.split("#")[0].split("?")[0] + query)
            ready(page)
            press(page, "ArrowDown")
            if with_panel:
                details(page)
            page.wait_for_timeout(120)
            g = page.evaluate(GEOMETRY_JS)
            where = f"{width}x{height} {name}{' +panel' if with_panel else ''}"
            assert g["bad"] == [], f"{where}: {g['bad'][:4]}"
            assert all(31 <= h <= 34 for h in g["heights"]), f"{where}: rows {g['heights']}"


# ---- columns ----------------------------------------------------------------------------------

# The drop order (fitColumns): the highest pri goes first. star and name always stay; the
# undergrads code (ug) and email status outlast department and research; with the detail panel
# open the table has less room, so research goes before department at 1024.
# v8c: the page sidebar takes 184px from 1180px up (56px below); 224px since P7 (DESIGN.md 39),
# which costs the department at 1440 with the panel open (19px short; the panel names it).
# Design system: the lens (smart filter) is gone, so only the plain list is checked; the
# relevance, matches and links columns are gone from People (signal and ug replaced them).
# Combined QA (DESIGN 50): before the links (or a column under priority 2) leave, the wide
# columns narrowed towards their floor. Re-QA: that narrowed the names (107 of 379 cut at
# 1280); now only the explanation gives room (for the status, dept and links), so 1024 drops
# its links and 1440 with the panel its dept again (the panel names both)
# DESIGN 51: "signal" needs 1500px of table (the panel says it below that); at 1440 with the
# panel open the department and lab stay, before the email status (the panel's strip shows it)
EXPECTED_COLS = {
    (1024, "", False): "star,name,ug,dept,research,status",
    (1024, "", True): "star,name,ug,dept,status",
    (1280, "", False): "star,name,ug,dept,research,status,links",
    (1280, "", True): "star,name,ug,research,status",
    (1440, "", False): "star,name,ug,dept,research,status,links,notes",
    (1440, "", True): "star,name,ug,dept,research,status",
    (1920, "", False): "star,name,ug,dept,research,signal,status,links,notes",
    (1920, "", True): "star,name,ug,dept,research,status,links,notes",
}


@pytest.mark.parametrize("width", [1024, 1280, 1440, 1920])
def test_columns_drop_in_the_designed_order(opener: Opener, width: int) -> None:
    page = opener(width=width, height=800).page
    seen = {}
    for query in ("",):
        page.goto(page.url.split("#")[0].split("?")[0] + query)
        ready(page)
        for with_panel in (False, True):
            if with_panel:
                details(page)
                page.wait_for_timeout(150)
            seen[(width, query, with_panel)] = ",".join(cols(page))
            if with_panel:
                details(page)
                page.wait_for_timeout(150)
    assert seen == {k: v for k, v in EXPECTED_COLS.items() if k[0] == width}


def test_column_sets_only_shrink_as_the_window_narrows() -> None:
    """Without the panel, and with it at 1280px and up (below 1200px the panel's own rule
    swaps the explanation for the department, which frees room for more)."""
    for query in ("",):
        for with_panel, widths in ((False, (1920, 1440, 1280, 1024)), (True, (1920, 1440, 1280))):
            sets = [set(EXPECTED_COLS[(w, query, with_panel)].split(",")) for w in widths]
            for wide, narrow in itertools.pairwise(sets):
                assert narrow <= wide, (query, with_panel)
            assert all({"star", "name", "research"} <= s for s in sets)
    for query in ("",):
        narrow = set(EXPECTED_COLS[(1024, query, True)].split(","))
        assert "research" not in narrow and "dept" in narrow
    assert "notes" in EXPECTED_COLS[(1920, "", False)]


def test_the_sorted_column_is_never_dropped(opener: Opener) -> None:
    page = opener(width=1024, height=720).page
    page.locator("#sort").click()
    page.locator('.opt[data-value="dept"]').click()
    details(page)
    page.wait_for_timeout(120)
    assert page.locator("#panel-people th.h-dept.sorted").count() == 1


def test_columns_empty_for_every_row_are_dropped(opener: Opener) -> None:
    page = opener(state={"version": 2, "items": {}, "manual": []}).page
    assert "notes" not in cols(page)
    press(page, "3")
    assert not {"status", "starred", "notes"} & set(cols(page))


@pytest.mark.parametrize("width", [1150, 1024])
def test_narrow_window_with_the_panel_drops_the_explanation_not_the_department(
    opener: Opener, width: int
) -> None:
    page = opener("?lens=quantum", width=width, height=760).page
    details(page)
    page.wait_for_timeout(150)
    assert "research" not in cols(page)
    assert "dept" in cols(page)
    details(page)
    page.wait_for_timeout(150)
    assert "research" in cols(page)


# ---- keyboard ---------------------------------------------------------------------------------


def test_arrows_move_the_cursor_and_focus_follows(opener: Opener) -> None:
    page = opener().page
    a = sel(page)
    press(page, "ArrowDown")
    b = sel(page)
    press(page, "ArrowUp")
    c = sel(page)
    assert b["index"] == a["index"] + 1 and c["index"] == a["index"] and b["focus"]
    press(page, "ArrowRight")
    d = sel(page)
    press(page, "ArrowLeft")
    assert d["col"] != a["col"] and sel(page)["col"] == a["col"]


def test_right_walks_every_non_empty_cell_and_each_link_separately(opener: Opener) -> None:
    # the links column only fits on a wide window (1700px+ wide); below that the panel has them
    page = opener(width=1920, height=1080).page
    go_to(page, "Madoc Okafor")
    walked = []
    for _ in range(12):
        press(page, "ArrowRight")
        walked.append(sel(page)["col"])
    want = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-people tr.sel .stop'))
          .filter(s => !(s.dataset.action === 'panel' && !s.textContent.trim()))
          .map(s => s.dataset.key).filter(k => k !== 'star' && k !== 'name')"""
    )
    assert set(want) <= set(walked)
    assert {"lab", "page", "email"} <= set(walked)
    blank = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-people tr.sel .stop'))
          .filter(s => s.dataset.action === 'panel' && !s.textContent.trim())
          .map(s => s.dataset.key)"""
    )
    assert not set(blank) & set(walked)


def test_up_on_the_first_row_stays_and_esc_goes_to_the_toolbar_and_back(opener: Opener) -> None:
    page = opener().page
    press(page, "Home", "ArrowUp")  # design system: ↑ on the first row reaches the band's controls
    assert not sel(page)["focus"]
    assert page.evaluate("() => !!document.activeElement.closest('#lens-strip, .top')")
    press(page, "Escape")  # and Esc comes back to the first row
    s = sel(page)
    assert s["index"] == 0 and s["focus"]
    press(page, "Escape")  # then the current page in the sidebar
    assert page.evaluate("() => !!document.activeElement.closest('#pages')")
    press(page, "Escape")
    assert sel(page)["focus"]


def test_page_keys_home_and_end(opener: Opener) -> None:
    page = opener().page
    press(page, "PageDown")
    assert sel(page)["index"] == 10
    press(page, "PageUp")
    assert sel(page)["index"] == 0
    press(page, "End")
    assert sel(page)["index"] == rows(page).count() - 1
    press(page, "Home")
    assert sel(page)["index"] == 0


def test_number_keys_and_cmd_down_switch_views_and_skip_hidden_tabs(opener: Opener) -> None:
    page = opener().page
    press(page, "3")
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    press(page, "4")
    assert page.evaluate("document.body.dataset.tab") == "status"
    press(page, "1")
    seen = []
    for _ in range(6):  # Tab is left to the browser; ⌘↓ steps through the pages
        press(page, "ControlOrMeta+ArrowDown")
        seen.append(page.evaluate("document.body.dataset.tab"))
    # New and Coverage are off the sidebar (⌘K reaches them), so ⌘↓ skips them
    # v17: Starred, Email list, Applications and Done are tabs, not sidebar pages
    assert seen == ["todo", "deadlines", "status", "you", "settings", "settings"]


def test_new_tab_is_hidden_on_a_first_run(browser: Any, tmp_path: Path, opener: Opener) -> None:
    from dataclasses import replace

    index = write(tmp_path / "first", [replace(i, new=True) for i in v6_items()])
    page = opener(index=index).page
    assert page.evaluate("() => document.getElementById('tab-new').hidden")
    seen = []
    for _ in range(4):
        press(page, "ControlOrMeta+ArrowDown")
        seen.append(page.evaluate("document.body.dataset.tab"))
    assert "new" not in seen


# ---- stars ------------------------------------------------------------------------------------


def test_x_stars_in_place(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Azra Lindqvist")
    key = sel(page)["key"]
    after = page.evaluate(
        "(k) => { const rs = [...document.querySelectorAll('#panel-people tr[data-nav]')];"
        " const i = rs.findIndex((r) => r.dataset.key === k); return rs[i + 1].dataset.key; }",
        key,
    )
    press(page, "x")
    record = stored_items(page)[key]
    assert record["star"] is True
    assert re.match(r"^2026-12-17T18:00:00(\.000)?Z$", record["star_at"])
    assert page.locator(f'#panel-people tr[data-key="{key}"] td.star').text_content() == "x"
    # starred first is on: the row moves to the top and the cursor goes to the row that followed
    # it (P9, DESIGN 41), so a second x stars the next row down
    assert sel(page)["key"] == after
    # the screen-reader line is written 30 ms after the box is cleared; poll for it instead of a
    # fixed sleep, which raced under machine load
    page.wait_for_function(
        "() => (document.getElementById('sr-say').textContent || '').includes('Starred Azra Lindqvist')",
        timeout=5000,
    )
    page.reload()
    ready(page)
    assert page.locator(f'#panel-people tr[data-key="{key}"] td.star').text_content() == "x"
    first = page.locator("#panel-people tbody tr[data-nav]").first
    assert first.locator("td.star").text_content() == "x"


@pytest.mark.parametrize("dropped", [False, True])
def test_a_star_survives_reloads_under_file_origin(opener: Opener, dropped: bool) -> None:
    """Real users open index.html from disk, so the page's own store must survive a reload at a
    file:// URL too (the other tests run at ``SITE_ORIGIN``; see ``v6_helpers``). Three reloads,
    each checked in the saved store and on screen: the page reads its tracking back and writes
    nothing over it. ``dropped`` empties the store from outside the page before each reload, as
    Chromium on CI does now and then, so that fault is met on every run and not by chance."""
    loaded = opener(file_origin=True)
    page = loaded.page
    assert page.url.startswith("file://")
    go_to(page, "Azra Lindqvist")
    key = sel(page)["key"]
    press(page, "x")
    saved = stored(page)
    assert saved["items"][key]["star"] is True
    browser_side = loaded.context.new_cdp_session(page)
    for _ in range(3):
        if dropped:
            store = {"securityOrigin": "file://", "isLocalStorage": True}
            browser_side.send("DOMStorage.clear", {"storageId": store})
        page.reload()
        ready(page)
        assert stored(page) == saved
        assert page.locator(f'#panel-people tr[data-key="{key}"] td.star').text_content() == "x"
    lost = stores_lost(page)
    if dropped:
        assert lost == 3  # every drop reached the page, and was made good
    elif lost:
        warnings.warn(f"Chromium dropped the file:// store {lost} times", stacklevel=1)


def test_x_again_unstars_and_undo_brings_the_star_back(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Madoc Okafor")
    key = sel(page)["key"]
    press(page, "x")
    assert not stored_items(page).get(key, {}).get("star")
    undo(page)
    assert stored_items(page)[key]["star"] is True


def test_star_is_visible_and_the_empty_one_shows_nothing(opener: Opener) -> None:
    page = opener().page
    stars = page.evaluate(
        """() => { const rows = Array.from(document.querySelectorAll('#panel-people tbody tr[data-nav]'))
            .filter(r => !r.classList.contains('sel') && r.querySelector('td.star'));
          const cells = rows.map(r => r.querySelector('td.star'));
          return { off: cells.filter(t => !t.classList.contains('on')).map(t => t.textContent),
                   on: cells.filter(t => t.classList.contains('on'))
                     .map(t => getComputedStyle(t).color) }; }"""
    )
    assert set(stars["off"]) == {""}
    assert set(stars["on"]) == {INK}


def test_starred_view_lists_the_starred_people(opener: Opener) -> None:
    page = opener("?view=starred").page
    assert sorted(names(page)) == [
        "Edric Sorensen",
        "Ivan Petrov",
        "Madoc Okafor",
        "Rainier Ortega",
    ]


# ---- sort and pin -----------------------------------------------------------------------------


def test_o_sorts_by_the_cursor_column_and_again_reverses(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Azra Lindqvist")
    go_col(page, "dept")
    press(page, "o")
    assert "dept / lab ↑" in page.inner_text("#sort")
    assert page.get_attribute("#panel-people th.h-dept", "aria-sort") == "ascending"
    press(page, "o")
    assert "dept / lab ↓" in page.inner_text("#sort")
    assert page.get_attribute("#panel-people th.h-dept", "aria-sort") == "descending"
    page.click("#panel-people th.h-name")
    assert "name ↑" in page.inner_text("#sort")
    undo(page)
    assert "dept / lab ↓" in page.inner_text("#sort")


def test_sort_menu_lists_the_columns_and_goes_back_to_the_default(opener: Opener) -> None:
    page = opener().page
    page.locator("#sort").click()
    values = page.locator("#menu .opt").evaluate_all("os => os.map(o => o.dataset.value)")
    assert values[0] == "" and {"name", "dept", "research", "status", "links"} <= set(values)
    page.locator('#menu .opt[data-value="research"]').click()
    assert "what they work on ↑" in page.inner_text("#sort")
    page.locator("#sort").click()
    page.locator('#menu .opt[data-value=""]').click()
    assert page.inner_text("#sort").startswith("sort: fit ↑")
    assert "(default)" not in page.inner_text("#sort")


def test_starred_rows_come_first_with_a_rule_and_p_turns_that_off(opener: Opener) -> None:
    # v20 / the People audit: "starred first" is on by default for people (and saved); p turns
    # it off, leaving the order by relevance, and on again.
    page = opener().page
    assert "[x] starred first" in page.inner_text("#pin")
    pe = page.evaluate(
        """() => { const rows = Array.from(document.querySelectorAll('#panel-people tbody tr[data-nav]'));
          const i = rows.findIndex(r => r.classList.contains('pin-end'));
          return [rows.filter(r => r.classList.contains('pin-end')).length, i,
                  rows.slice(0, i + 1).every(r => r.querySelector('td.star.on')),
                  !rows[i + 1].querySelector('td.star.on')]; }"""
    )
    assert pe == [1, 3, True, True]
    assert set(names(page)[:4]) == {
        "Edric Sorensen",
        "Ivan Petrov",
        "Madoc Okafor",
        "Rainier Ortega",
    }
    press(page, "p")
    assert "[ ] starred first" in page.inner_text("#pin")
    assert page.locator("#panel-people tr.pin-end").count() == 0
    # the People audit: equal fits order by the tiebreak, the undergrad signal last
    assert names(page)[:3] == ["Azra Lindqvist", "Madoc Okafor", "Nadia Haddad"]
    press(page, "p")
    assert "[x] starred first" in page.inner_text("#pin")
    assert page.locator("#panel-people tr.pin-end").count() == 1


def test_not_for_me_greys_the_row_and_moves_it_to_the_bottom(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Azra Lindqvist")
    key = sel(page)["key"]
    press(page, "d")
    # v18: the row folds into "Not doing (1)" at the foot; Enter there lists it, greyed
    rows = page.locator("#panel-people tbody tr[data-nav]")
    assert rows.last.get_attribute("data-key") == "fold:notdoing"
    assert key not in rows.evaluate_all("rs => rs.map(r => r.dataset.key)")
    press(page, "End", "Enter")
    last = page.locator("#panel-people tbody tr[data-nav]").last
    assert last.get_attribute("data-key") == key
    assert "is-grey" in (last.get_attribute("class") or "")
    assert stored_items(page)[key]["nfm"] is True
    press(page, "ControlOrMeta+z")
    assert not stored_items(page).get(key, {}).get("nfm")


# ---- lenses -----------------------------------------------------------------------------------


def test_panel_hits_are_ink_and_say_what_was_not_hit(opener: Opener) -> None:
    page = opener("?lens=quantum").page
    go_to(page, "Azra Lindqvist")
    details(page)
    hits = page.locator("#detail .d-list.hits li")
    assert hits.count() >= 1
    # read in one go: the panel is drawn again when the server's answers (or their absence) arrive
    inks = page.evaluate(
        """() => [...document.querySelectorAll('#detail .d-list.hits li')].map((l) =>
             getComputedStyle(l).color)"""
    )
    assert set(inks) == {INK}
    assert "Not hit:" in detail(page)


# ---- the panel --------------------------------------------------------------------------------


def test_the_panel_follows_the_cursor(opener: Opener) -> None:
    """It opened with Space and closed with i until DESIGN 60 (ledger D080): test_panel_keys_browser.py."""
    page = opener().page
    w0 = page.evaluate("() => document.getElementById('views').clientWidth")
    details(page)
    page.wait_for_timeout(100)
    assert page.is_visible("#detail")
    assert page.evaluate("() => document.getElementById('views').clientWidth") < w0
    press(page, "ArrowDown")
    title = page.locator("#detail .d-title").inner_text()
    assert page.locator("#panel-people tr.sel td.name").inner_text() in title
    details(page)
    assert not page.is_visible("#detail")


def test_panel_status_control_sets_the_status_and_there_is_no_dismiss(opener: Opener) -> None:
    page = opener(width=WIDE).page
    go_to(page, "Azra Lindqvist")
    key = sel(page)["key"]
    details(page)
    buttons = page.locator('#detail [data-act="set-status"]')
    assert buttons.all_text_contents() == ["drafted", "sent", "replied", "meeting", "none"]
    text = detail(page)
    assert "atelier dismiss" not in text and "Remove for good" not in text
    assert "d not doing" in text
    page.click('#detail [data-act="set-status"][data-value="emailed"]')
    assert stored_items(page)[key]["level"] == "emailed"
    assert (
        page.locator(f'#panel-people tr[data-key="{key}"] td.status')
        .inner_text()
        .startswith("sent")
    )


def test_s_advances_the_status(opener: Opener) -> None:
    page = opener().page
    go_to(page, "Azra Lindqvist")
    key = sel(page)["key"]
    press(page, "s")
    assert stored_items(page)[key]["level"] == "interested"
    press(page, "s")
    assert stored_items(page)[key]["level"] == "emailed"


def test_help_sheet_opens_and_closes(opener: Opener) -> None:
    page = opener().page
    press(page, "?")
    assert page.is_visible("#help")
    text = page.inner_text("#help")
    assert "star or unstar" in text and "best effort" in text and "⌘⏎" in text
    press(page, "Escape")
    assert page.is_hidden("#help")
    assert sel(page)["focus"]


# ---- what colour means ------------------------------------------------------------------------


def _starred_urgent_state() -> dict[str, Any]:
    state = v6_state()
    ids = {i.title: i.id for i in v6_items()}
    for title in (URGENT, URGENT_INELIGIBLE, URGENT_UNCONFIRMED):
        state["items"][ids[title]] = {"star": True}
    return state


def test_closing_soon_is_a_group_not_red_words_or_a_flag_column(opener: Opener) -> None:
    """Design system: "Closing this week" is a group header; no flag pills, no red words, no "?"
    after the days left. An item you cannot apply to is grey; an unconfirmed date is dotted."""
    page = opener("?view=deadlines", state=_starred_urgent_state(), width=WIDE).page
    assert page.locator("#panel-deadlines td.flag, #panel-deadlines th.h-flag").count() == 0
    assert page.locator("#panel-deadlines .flag-red, #panel-deadlines .sec-key").count() == 0
    in_group = page.evaluate(
        """() => { let cur = ''; const out = [];
          for (const r of document.querySelectorAll('#panel-deadlines tbody tr')) {
            if (r.classList.contains('grp')) { cur = r.querySelector('.grp-name').textContent; continue; }
            if (r.dataset.nav !== undefined && (cur === 'Closing this week' || cur === 'Starred'))
              { const td = r.querySelector('td.program');  // P4: a stage follows in .pcell
                out.push((td.querySelector('.pt') || td).firstChild.textContent); } }
          return out; }"""
    )
    assert set(in_group) == {URGENT_APPLIED, URGENT_UNCONFIRMED, URGENT_INELIGIBLE, URGENT}
    assert row(page, URGENT).locator("td.left").inner_text() == "4d"
    assert row(page, URGENT_UNCONFIRMED).locator("td.left").inner_text() == "4d"  # no "?"
    inel = row(page, URGENT_INELIGIBLE)
    assert "is-grey" in (inel.get_attribute("class") or "")
    assert "is-grey" not in (row(page, URGENT).get_attribute("class") or "")
    # (the sidebar's Due soon is red for a follow-up due now or a deadline within a day, v17)
    reds = page.evaluate(
        """(red) => Array.from(document.querySelectorAll('body *')).filter(n => n.getClientRects().length
          && !n.closest('#lens-strip, #due') && getComputedStyle(n).color === red && Array.from(n.childNodes).some(c => c.nodeType === 3
          && c.textContent.trim())).map(n => n.textContent.trim())""",
        RED,
    )
    assert reds == []


def test_the_page_clock_cannot_be_moved_from_the_address(opener: Opener) -> None:
    """There is no ?today= override: deadlines count from the viewer's real day."""
    page = opener("?view=deadlines&today=2026-12-20").page
    assert row(page, URGENT).locator("td.left").inner_text() == "4d"


def test_green_only_for_access_news(opener: Opener) -> None:
    page = opener(width=WIDE).page
    go_to(page, "Madoc Okafor")
    details(page)
    for view in (("1",), ("3",), ("1", "}")):  # People, Opportunities, Starred
        press(page, *view)
        greens = page.evaluate(
            """(green) => Array.from(document.querySelectorAll('body *')).filter(n => n.getClientRects().length
              && getComputedStyle(n).color === green && Array.from(n.childNodes).some(c => c.nodeType === 3
              && c.textContent.trim())).map(n => n.textContent.trim().slice(0, 40))""",
            GREEN,
        )
        assert greens, view
        # the undergrads code for a welcoming lab is the short word "open"
        assert all(re.match(r"^(✓ (welcomes|replied|1st-years)|open$)", g) for g in greens), greens


def test_first_year_eligibility_is_a_green_tag_and_who_is_wide(opener: Opener) -> None:
    # turned round (ledger D103): below 1920 the kind, the length and the trip keep their columns, and
    # who can apply follows the title; where there is room for its column it is a wide one
    page = opener("?view=deadlines").page
    assert page.locator("#panel-deadlines td.who").count() == 0
    said = page.locator("#panel-deadlines td.program", has_text="First-year friendly").inner_text()
    assert "1st-years eligible" in said
    page = opener("?view=deadlines", width=1920).page
    tags = page.locator("#panel-deadlines td.who .good").all_text_contents()
    assert "✓ 1st-years eligible" in tags
    # a program that lists no limits renders blank (the header explains it), never a bare "open"
    # that reads as a promise
    who = page.locator("#panel-deadlines td.who").all_text_contents()
    assert "" in who
    assert "no limits found" not in who
    assert "open" not in who
    width = page.evaluate(
        "() => document.querySelector('#panel-deadlines th.h-who').getBoundingClientRect().width"
    )
    assert width >= 300


# ---- links ------------------------------------------------------------------------------------


def test_every_row_link_opens_safely_in_a_new_tab(opener: Opener) -> None:
    page = opener(width=1920, height=1080).page
    anchors = page.evaluate(
        """() => Array.from(document.querySelectorAll('.panel tbody a')).map(a =>
          [a.target, a.rel, new URL(a.href).protocol])"""
    )
    assert len(anchors) > 80  # the addresses are no links any more (DESIGN 62)
    bad = [
        a
        for a in anchors
        if a[0] != "_blank"
        or "noopener" not in a[1]
        or "noreferrer" not in a[1]
        or a[2] not in ("http:", "https:")
    ]
    assert bad == []
    keys = page.inner_text("#keys")
    assert "or" in keys and "-click: background tab" in keys


def test_l_and_enter_open_the_link_with_the_background_modifier(opener: Opener) -> None:
    loaded = opener(width=1920, height=1080)
    page = loaded.page
    page.evaluate(
        """() => { window.__clicks = []; document.addEventListener('click', (e) => {
          const a = e.target.closest && e.target.closest('a');
          if (a) { e.preventDefault(); window.__clicks.push({href: a.href, meta: e.metaKey, ctrl: e.ctrlKey}); }
        }, true); }"""
    )
    go_to(page, "Madoc Okafor")
    press(page, "l")
    clicks = page.evaluate("() => window.__clicks")
    assert clicks[-1]["href"] == "https://okaforlab.example.edu/"
    assert clicks[-1]["meta"] or clicks[-1]["ctrl"]
    go_col(page, "page")
    press(page, "Enter")
    clicks = page.evaluate("() => window.__clicks")
    assert len(clicks) == 2 and clicks[-1]["href"].endswith("/people/madoc-okafor")
    assert page.evaluate("() => document.activeElement.tagName") == "A"
    assert page.url.split("#")[0].endswith("index.html")


def test_trusted_cmd_enter_on_a_focused_link_opens_a_new_tab(opener: Opener) -> None:
    loaded = opener(width=1920, height=1080)
    page = loaded.page
    go_to(page, "Madoc Okafor")
    go_col(page, "lab")
    with loaded.context.expect_page() as popup:
        press(page, "ControlOrMeta+Enter")
    popup.value.close()
    assert page.url.split("#")[0].endswith("index.html")


# ---- talks ------------------------------------------------------------------------------------


NEURO_SEMINAR = "Neuroscience seminar: dendritic computation"


def test_talks_are_off_by_default_and_t_lists_only_lens_talks(opener: Opener) -> None:
    page = opener("?view=deadlines").page
    before = programs_shown(page)
    assert SOON_TALK not in before and OFF_TALK not in before
    # the talks that match a default lens: SOON_TALK (Quantum) and the demo's neuroscience
    # seminar (Life sciences); OFF_TALK matches none
    assert page.inner_text("#talks") == "[ ] talks 2"
    press(page, "t")
    after = programs_shown(page)
    assert sorted(t for t in after if t not in before) == sorted([SOON_TALK, NEURO_SEMINAR])
    assert page.inner_text("#talks") == "[x] talks 2"
    talk = row(page, SOON_TALK)
    assert talk.locator("td.left").inner_text() == "4d"  # a talk is never red
    press(page, "t")
    assert SOON_TALK not in programs_shown(page)


def test_y_narrows_to_rows_that_say_first_years_can_apply(opener: Opener) -> None:
    page = opener("?view=deadlines").page
    before = programs_shown(page)
    assert FIRST_YEARS in before and URGENT in before
    assert "1st-years only" not in page.inner_text("#lens-strip")
    press(page, "y")
    after = programs_shown(page)
    assert FIRST_YEARS in after
    assert URGENT not in after  # "2nd–4th years": not open to a first-year
    assert "1st-years only" in page.inner_text("#lens-strip")
    press(page, "y")
    assert programs_shown(page) == before


def test_your_star_opens_starred_narrowed_to_those_people(opener: Opener) -> None:
    page = opener("?view=deadlines", width=WIDE).page
    # P4 (DESIGN.md 36): "your x" is a sparse column; narrowed to the program it comes back
    page.fill("#search", "Commons Undergraduate")
    page.wait_for_selector("#panel-deadlines th[data-col=starred]")
    commons = row(page, "Commons Undergraduate Research Scholars")
    assert commons.locator("td.starred").inner_text() == "x 1"
    commons.locator("td.starred").click()
    assert page.evaluate("document.body.dataset.tab") == "starred"
    assert names(page) == ["Madoc Okafor"]
    assert "esc clears" in page.inner_text("#lens-strip")
    press(page, "Escape")
    assert len(names(page)) == 4


# ---- type and copy ----------------------------------------------------------------------------


def test_the_explanation_column_is_mono_like_everything_else(opener: Opener) -> None:
    page = opener("?lens=quantum", width=WIDE).page
    research, name, status = page.evaluate(
        """() => ['td.research', 'td.name', 'td.status'].map(s =>
          getComputedStyle(document.querySelector('#panel-people ' + s)).fontFamily)"""
    )
    assert research == name  # item 22 turned it round: it was the reading font
    assert "monospace" in name and "monospace" in status


def test_explanations_never_repeat_the_name_or_open_with_a_lab_prefix(opener: Opener) -> None:
    page = opener().page
    pairs = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-people tbody tr[data-nav]'))
          .filter(r => r.querySelector('td.research'))
          .map(r => [r.querySelector('td.name').textContent, r.querySelector('td.research').textContent])"""
    )
    written = [(n, t) for n, t in pairs if t]
    assert len(written) > 30
    for who, text in written:
        assert not re.search(r"\b" + re.escape(who.split()[-1]) + r"\b", text, re.IGNORECASE), (
            who,
            text,
        )
        assert not re.match(
            r"^The\s+\S+(\s+\S+)?\s+(lab|group|laboratory)\b", text, re.IGNORECASE
        ), text
    lengths = sorted(len(t) for _, t in written)
    assert lengths[len(lengths) // 2] <= 90


def test_the_profiles_one_liner_is_the_explanation(
    browser: Any, tmp_path: Path, opener: Opener
) -> None:
    line = "Quantum sensors from diamond defects, for biology"
    index = write(tmp_path / "ol", with_one_liner(v6_items(), "Azra Lindqvist", line))
    page = opener(index=index).page
    assert row(page, "Azra Lindqvist").locator("td.research").inner_text() == line


def test_index_html_has_no_inline_script_or_style(site: Path) -> None:
    html = (site / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and "style=" not in html
    assert "script-src 'self'" in html


def test_a_session_through_every_view_logs_no_errors(opener: Opener) -> None:
    page = opener().page
    for k in ("ArrowDown", "i", "ArrowRight", "]", "2", "t", "ArrowDown", "3", "4", "5"):
        press(page, k)
    press(page, "1", "/")
    page.keyboard.type("quantum")
    press(page, "Enter")
    assert len(names(page)) >= 3
    assert page.locator(READY).count() > 0
