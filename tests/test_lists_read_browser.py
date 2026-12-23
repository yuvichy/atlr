"""The lists read without opening anything (DESIGN.md 65), on the invented world of Research: what
Enter does on each cell of a lab (item 21), one font in every table (item 22), the words on up to two
lines (item 23), and one list by fit a key away (item 24).
"""

from collections.abc import Iterator
from typing import Any

import pytest
import research_fixture as F
from test_research_page_browser import at, look, rows, stand
from v6_helpers import Loaded, launch, open_url, press, ready, v6_state, write_v6

pytestmark = pytest.mark.browser

L, P = F.LABS, F.PEOPLE
LAB = L["one_leader"]
CELL = "document.activeElement.dataset.key"
IN_PANEL = "Boolean(document.activeElement.closest('#detail'))"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("lists") / "site").as_uri()


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> str:
    return write_v6(tmp_path_factory.mktemp("demo") / "site").as_uri()


@pytest.fixture
def opened(browser: Any, site: str) -> Iterator[Any]:
    held: list[Loaded] = []

    def go(url: str = "", state: Any = None, base: str = site, **kw: Any) -> Any:
        o = open_url(browser, base + url, state=state, **kw)
        ready(o.page)
        held.append(o)
        return o.page

    yield go
    for o in held:
        assert o.errors == []
        o.context.close()


def kids(page: Any, panel: str = "#panel-people") -> list[str]:
    return [r["key"] for r in rows(page, panel) if r["child"]]


def cell(page: Any, key: str) -> None:
    """Move along the row to a cell, by the arrow keys."""
    for _ in range(12):
        if page.evaluate(CELL) == key:
            return
        press(page, "ArrowRight")
    raise AssertionError(f"no way to {key} by →")


def first_cell(page: Any, key: str = "star") -> None:
    for _ in range(12):
        if page.evaluate(CELL) == key:
            return
        press(page, "ArrowLeft")


def hint(page: Any) -> str:
    found = [t for t in page.locator("#keys > *").all_inner_texts() if "⏎" in t]
    return " ".join(found[0].replace("·", " ").split()) if found else ""


# ---- item 21: Enter by cell, the arrows only move -----------------------------------------------


@pytest.mark.parametrize("tab", ["people", "starred"])
def test_item21_the_arrows_never_open_or_fold_a_lab(opened: Any, tab: str) -> None:
    starred = {"version": 2, "items": {LAB: {"star": True}}, "manual": []}
    page = opened({"people": "#research", "starred": "#starred"}[tab], state=starred)
    host = f"#panel-{tab}"
    lab = next(r["key"] for r in rows(page, host) if r["lab"] and r["id"] == LAB)
    stand(page, lab)
    first_cell(page)
    seen = [page.evaluate(CELL)]
    for _ in range(9):
        press(page, "ArrowRight")
        seen.append(page.evaluate(CELL))
    assert seen[:3] == ["star", "name", "relevance"] and "research" in seen, seen
    assert kids(page, host) == [] and not page.is_visible("#detail")
    first_cell(page, "name")
    press(page, "Enter")
    assert (inside := kids(page, host))
    for key in ("ArrowRight", "ArrowLeft", "ArrowLeft"):
        press(page, key)
        assert kids(page, host) == inside and at(page) == lab
    assert page.evaluate(CELL) == "star"


def test_item21_enter_on_a_lab_opens_it_down_and_only_its_words_open_the_details(
    opened: Any,
) -> None:
    page = opened()
    for key in ("name", "relevance", "ug", "dept"):
        stand(page, LAB)
        first_cell(page)
        cell(page, key)
        assert hint(page) == "⏎ show people"
        press(page, "Enter")
        assert kids(page)[0] == f"in:{LAB}:{P['solo']}", key
        assert at(page) == LAB and page.evaluate(CELL) == key and not page.is_visible("#detail")
        assert hint(page) == "⏎ hide people"
        press(page, "Enter")
        assert kids(page) == [] and at(page) == LAB and page.evaluate(CELL) == key
    cell(page, "research")
    assert hint(page) == "⏎ details"
    press(page, "Enter")
    assert page.evaluate(IN_PANEL) and kids(page) == []
    press(page, "Escape")
    assert at(page) == LAB and page.evaluate(CELL) == "research"


def test_item21_down_from_an_opened_lab_goes_to_its_first_person(opened: Any) -> None:
    page = opened()
    stand(page, LAB)
    first_cell(page, "name")
    press(page, "Enter", "ArrowDown")
    assert at(page) == f"in:{LAB}:{P['solo']}"
    # a person has nothing to open down: Enter on the name or the words opens their details
    for key in ("name", "research"):
        first_cell(page, "name")
        cell(page, key)
        assert hint(page) == "⏎ details"
        press(page, "Enter")
        assert page.evaluate(IN_PANEL)
        assert "Wren Halloway" in page.inner_text("#detail .d-title")
        press(page, "Escape")
    assert len(kids(page)) > 1


def test_item21_the_open_panel_follows_and_enter_on_a_name_stays_in_the_list(opened: Any) -> None:
    page = opened()
    stand(page, LAB)
    cell(page, "research")
    press(page, "Enter", "ArrowLeft")
    title = page.inner_text("#detail .d-title")
    first_cell(page, "name")
    press(page, "Enter")
    assert kids(page) and not page.evaluate(IN_PANEL)
    assert page.inner_text("#detail .d-title") == title
    press(page, "ArrowDown")
    assert "Wren Halloway" in page.inner_text("#detail .d-title")


def test_item21_esc_folds_the_lab_the_cursor_is_in(opened: Any) -> None:
    page = opened()
    stand(page, LAB)
    first_cell(page, "name")
    press(page, "Enter", "ArrowDown", "ArrowDown")
    assert at(page).startswith(f"in:{LAB}:")
    press(page, "Escape")
    assert kids(page) == [] and at(page) == LAB and page.evaluate(CELL) == "name"
    press(page, "Escape")  # nothing left to fold: up to the sidebar, as before
    assert page.evaluate("Boolean(document.activeElement.closest('#pages'))")


def test_item21_esc_clears_a_search_before_it_folds_what_the_search_opened(opened: Any) -> None:
    page = opened()
    press(page, "/")
    page.keyboard.type("Tamsin Orrell")
    press(page, "Enter")
    page.wait_for_function("document.querySelector('#panel-people tr.lab-child')")
    press(page, "Escape")
    assert page.input_value("#search") == ""


def test_item21_the_mouse_opens_by_the_arrow_and_reads_by_the_name(opened: Any) -> None:
    page = opened()
    mark = page.locator(f"#panel-people tr[data-key='{LAB}'] .tw")
    mark.click()
    assert kids(page) and not page.is_visible("#detail")
    mark.click()
    assert kids(page) == [] and not page.is_visible("#detail")
    box = mark.bounding_box()
    assert box["width"] >= 23 and box["height"] >= 30  # a target, not only the glyph


def test_item21_the_help_names_the_new_keys(opened: Any) -> None:
    page = opened()
    assert "→ open a lab" not in page.inner_text("#keys")
    press(page, "?")
    text = " ".join(page.inner_text("#help .help-grp[data-page=people]").split())
    assert "⏎ on its name shows or hides them" in text and "⏎ on its words" in text
    assert "→ ← a lab opens" not in text


# ---- item 22: one font in every table -----------------------------------------------------------

FACES = """() => { const bad = new Set(), n = {};
  for (const td of document.querySelectorAll('.panel:not([hidden]) table :is(td, th), #compare table :is(td, th)'))
    for (const x of [td, ...td.querySelectorAll('*'), 'before', 'after']) {
      const s = typeof x === 'string' ? getComputedStyle(td, '::' + x) : getComputedStyle(x);
      if (typeof x === 'string' && s.content === 'none') continue;
      n[s.fontSize] = 1;
      if (!s.fontFamily.includes('monospace')) bad.add((x.className || x.tagName || x) + ' in ' + td.className);
      if (parseFloat(s.fontSize) > 13 || parseFloat(s.fontSize) % 1) bad.add(s.fontSize + ' in ' + td.className);
    }
  return {cells: document.querySelectorAll('.panel:not([hidden]) td').length, bad: [...bad]}; }"""


@pytest.mark.parametrize(
    "tab",
    [
        "people",
        "starred",
        "email",
        "deadlines",
        "funded",
        "todo",
        "applications",
        "new",
        "coverage",
        "settings",
    ],
)
def test_item22_every_table_is_in_the_one_font(opened: Any, demo: str, tab: str) -> None:
    page = opened(f"#{tab}", state=v6_state(), base=demo)
    got = page.evaluate(FACES)
    assert got["bad"] == [], got


def test_item22_research_and_side_by_side_are_too(opened: Any) -> None:
    page = opened(state=F.state())
    look(page, "everything")
    assert page.evaluate(FACES)["bad"] == []
    stand(page, L["neuro_1"])
    press(page, "Shift+ArrowDown", "v")
    page.wait_for_selector("#compare table")
    assert page.evaluate(FACES)["bad"] == []


def test_item22_what_you_open_to_read_keeps_its_own_font(opened: Any, demo: str) -> None:
    page = opened()
    stand(page, LAB)
    cell(page, "research")
    press(page, "Enter")
    face = "(s) => getComputedStyle(document.querySelector(s)).fontFamily.split(',')[0]"
    assert page.evaluate(face, "#detail :is(.quote, .d-prose, .d-p.why, .d-list li)") == "Charter"


# ---- item 23: the words can be read -------------------------------------------------------------

LONG = (
    "Builds invented machines that listen to rivers, and reads what they wrote down about the "
    "weather of small towns"
)  # 109 characters: longer than 9 in 10 of what a real lab says
LONGER = LONG + ", then draws it again by hand for anyone who missed it the first time around"
SHORT = "Paper boats, measured."
OPENED = [
    ("#research", "one_leader", 1440),
    ("#research", "one_leader", 1920),
    ("#starred", "one_leader", 1920),
    ("#email", "solo", 1440),
    ("#email", "solo", 1920),
]


@pytest.fixture(scope="module")
def wordy(tmp_path_factory: pytest.TempPathFactory) -> str:
    data = F.payload()
    labs = {x["id"]: x for x in data["labs"]}
    labs[LAB]["works_on"] = LONG
    labs[L["neuro_1"]]["works_on"] = LONGER
    labs[L["neuro_3"]]["works_on"] = SHORT
    for x in data["items"]:
        if x["id"] == P["solo"]:
            x["works_on"] = LONG
    return F.write_research(tmp_path_factory.mktemp("wordy") / "site", data).as_uri()


READ = """(key) => { const row = document.querySelector(`.panel:not([hidden]) tr[data-key$='${key}']`);
  const box = row.querySelector('td.research .w2'), line = (n) => {
    const walk = document.createTreeWalker(n, NodeFilter.SHOW_TEXT); let t = walk.nextNode();
    while (t.parentNode.matches('.tw') || !t.data.trim()) t = walk.nextNode();
    const r = document.createRange(); r.selectNodeContents(t);
    return Math.round(r.getClientRects()[0].top - row.getBoundingClientRect().top); };
  return {whole: box.scrollHeight <= box.clientHeight, lines: Math.round(box.clientHeight / 17),
    row: Math.round(row.getBoundingClientRect().height), text: box.textContent,
    tops: ['name', 'relevance', 'research'].map((k) => line(row.querySelector('td.' + k)))}; }"""


@pytest.mark.parametrize(("hash_", "who", "width"), OPENED)
def test_item23_a_long_line_is_whole_on_two_lines(
    opened: Any, wordy: str, hash_: str, who: str, width: int
) -> None:
    key = {**P, **L}[who]
    st = {"version": 2, "items": {key: {"star": True, "level": "emailed"}}, "manual": []}
    page = opened(hash_, base=wordy, state=st, width=width)
    got = page.evaluate(READ, key)
    assert got["text"] == LONG and got["whole"] and got["lines"] == 2, got


def test_item23_more_than_two_lines_end_after_the_second(opened: Any, wordy: str) -> None:
    page = opened("#research", base=wordy)
    look(page, "labs")
    got = page.evaluate(READ, L["neuro_1"])
    assert got["lines"] == 2 and not got["whole"], got


@pytest.mark.parametrize("density", ["compact", "normal", "roomy"])
def test_item23_rows_of_one_line_and_of_two_stand_together(
    opened: Any, wordy: str, density: str
) -> None:
    page = opened("#research", base=wordy)
    high = {"compact": 28, "normal": 32, "roomy": 38}[density]
    page.evaluate("(h) => document.documentElement.style.setProperty('--row-h', h + 'px')", high)
    look(page, "labs")
    one, two = (page.evaluate(READ, key) for key in (L["neuro_3"], LAB))
    assert (one["row"], two["row"]) == (high, high + 17), (one, two)
    assert len(set(one["tops"] + two["tops"])) == 1, (one, two)  # one first line, in every cell


def test_item23_nothing_moves_when_the_cursor_does(opened: Any, wordy: str) -> None:
    page = opened("#research", base=wordy)
    look(page, "labs")
    tops = """() => [...document.querySelectorAll('#panel-people tbody tr')].map((r) =>
      [r.offsetTop, r.offsetHeight])"""
    was = page.evaluate(tops)
    for key in ("ArrowDown", "ArrowDown", "ArrowRight", "ArrowRight", "ArrowDown"):
        press(page, key)
        assert page.evaluate(tops) == was


@pytest.mark.parametrize("see", ["labs", "people", "everything"])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("panel", [False, True], ids=["list", "panel"])
def test_item23_nothing_is_cut_or_overlaps(
    opened: Any, wordy: str, see: str, width: int, panel: bool
) -> None:
    page = opened("#research", base=wordy, width=width)
    look(page, see)
    if panel:
        page.locator("#panel-people tr.prow td.research").first.click()
        assert page.is_visible("#detail")
    got = page.evaluate(
        """() => { const wide = (n) => n.scrollWidth > n.clientWidth + 1;
          const cells = [...document.querySelectorAll('#panel-people tr.prow > :is(td.name, td.dept, td.fld, td.ug)')];
          const words = document.querySelector('#panel-people td.research').clientWidth;
          return {cut: cells.filter(wide).map((n) => n.className + ': ' + n.innerText), words,
            page: document.documentElement.scrollWidth > innerWidth}; }"""
    )
    assert got["cut"] == [] and not got["page"], got
    least = {1280: 300, 1440: 270 if see == "people" else 400, 1920: 550}[width]
    assert got["words"] >= least, got
    if width == 1440 and not panel and see == "labs":
        assert got["words"] >= 486, got  # 60 characters a line


# ---- item 24: one list, best fit first ----------------------------------------------------------


def foot(page: Any) -> str:
    return " ".join(page.inner_text("#keys").split())


def test_item24_b_flips_between_best_fit_first_and_the_last_grouping(opened: Any) -> None:
    page = opened("#research")
    assert page.inner_text("#group") == "list: by field ▾" and "b best fit first" in foot(page)
    lab = L["neuro_3"]
    stand(page, lab)
    press(page, "b")
    assert page.inner_text("#group") == "list: best fit first ▾" and "b by field" in foot(page)
    assert at(page) == lab and page.evaluate(CELL) == "relevance"
    home = [r for r in rows(page) if r["lab"] and not r["band"] and not r["sub"] and not r["group"]]
    fits = page.evaluate(
        "(ids) => ids.map((i) => Number(document.querySelector("
        "`#panel-people tr[data-key='${i}'] td.relevance`).textContent) || 0)",
        [r["key"] for r in home],
    )
    assert len(fits) > 10 and fits == sorted(fits, reverse=True)
    # labs elsewhere stay in groups of their own, below
    away = [r["group"] for r in rows(page) if r["lab"] and r["band"]]
    assert away and all(away)
    press(page, "b")
    assert page.inner_text("#group") == "list: by field ▾" and at(page) == lab
    press(page, "Meta+z")
    assert page.inner_text("#group") == "list: best fit first ▾" and at(page) == lab


def test_item24_the_menu_the_sheet_and_the_choice_kept(opened: Any) -> None:
    page = opened("#research")
    page.focus("#group")
    press(page, "Enter")
    words = page.locator("#menu .opt").all_inner_texts()
    assert [" ".join(w.replace("✓", "").split()) for w in words] == [
        "by field",
        "best fit first",
        "by organization",
        "by department",
    ]
    page.click("#menu [data-value='group:dept']")
    assert page.inner_text("#group") == "list: by department ▾"
    press(page, "b")  # from the toolbar too, and the focus stays on the word
    assert page.inner_text("#group") == "list: best fit first ▾"
    assert page.evaluate("document.activeElement.id") == "group"
    assert "b by department" in foot(page)  # what b goes back to
    page.reload()
    ready(page)
    assert page.inner_text("#group") == "list: best fit first ▾"
    press(page, "?")
    sheet = " ".join(page.inner_text("#help .help-grp[data-page=people]").split())
    assert "One list, or groups b by field;" in sheet
    press(page, "Escape")
    page.click("#panel-people th.h-name")
    assert page.inner_text("#group") == "list: no groups ▾"  # one list, but not by fit


# ---- item 26: the header stands still from tab to tab -------------------------------------------

PLACES = """() => Object.fromEntries([...document.querySelectorAll(
    '.subtabs .tb, .see-k, .toolbar .tb')].filter((n) => n.getClientRects().length)
  .map((n) => [n.id || n.dataset.see || n.className, Math.round(n.getBoundingClientRect().left)]))"""


@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize(
    "tabs",
    [("research", "starred", "email"), ("todo", "applications"), ("deadlines", "funded")],
    ids=lambda t: t[0],
)
def test_item26_no_control_moves_from_tab_to_tab(
    opened: Any, tabs: tuple[str, ...], width: int
) -> None:
    page = opened(f"#{tabs[0]}", state=F.state(), width=width)
    was = page.evaluate(PLACES)
    for _ in tabs[1:]:
        press(page, "}")
        now = page.evaluate(PLACES)
        both = was.keys() & now.keys()
        assert {k: now[k] for k in both} == {k: was[k] for k in both}
        tab_row = {k for k in was if k.startswith("subtab-") or k in SEES}
        assert tab_row <= now.keys()  # and nothing leaves the first row


SEES = ("see-k", "labs", "people", "everything", "starred")


def test_item26_the_words_stay_and_one_that_does_not_apply_leads_to_all(opened: Any) -> None:
    page = opened("#email", state=F.state())
    word = "#see [data-see={}]".format
    pressed = "(n) => [n.getAttribute('aria-pressed'), n.classList.contains('is-quiet')]"
    got = {w: page.eval_on_selector(word(w), pressed) for w in SEES[1:]}
    assert got == {
        "labs": ["false", True],
        "people": ["true", False],
        "everything": ["false", True],
        "starred": ["false", True],
    }
    shade = "(n) => getComputedStyle(n).color"
    page.click(word("labs"))
    assert page.evaluate("document.body.dataset.tab") == "people"
    assert page.get_attribute("#see [aria-pressed=true]", "data-see") == "labs"
    assert page.evaluate("document.activeElement.dataset.see") == "labs"  # you stay on the word
    here = page.eval_on_selector(word("everything"), shade)
    press(page, "Meta+z")
    assert page.evaluate("document.body.dataset.tab") == "email"
    assert (
        page.eval_on_selector(word("everything"), shade) != here
    )  # quiet, so it reads as elsewhere
    # by the keys too, from Starred, where only "starred" does not apply
    page = opened("#starred", state=F.state())
    assert page.locator("#see .is-quiet").all_inner_texts() == ["starred"]
    page.focus(word("starred"))
    press(page, "Enter")
    assert page.evaluate("document.body.dataset.tab") == "people"
    assert page.get_attribute("#see [aria-pressed=true]", "data-see") == "starred"
    press(page, "Escape", "p")  # in the table, p goes back to what All listed before
    assert page.get_attribute("#see [aria-pressed=true]", "data-see") == "labs"


# ---- item 28: a short line for the list ---------------------------------------------------------


def test_item28_the_list_shows_the_short_line_and_the_rest_the_whole_one(
    opened: Any, tmp_path_factory: pytest.TempPathFactory
) -> None:
    data = F.payload()
    by = {x["id"]: x for x in data["labs"]}
    by[LAB].update(works_on=LONG, line="Rivers, heard by odd machines")
    by[L["neuro_1"]].update(works_on=None, line="Rooms that remember")
    base = F.write_research(tmp_path_factory.mktemp("short") / "site", data).as_uri()
    page = opened("#research", base=base)

    def words(lab: str) -> str:
        return page.inner_text(f"#panel-people tr[data-key='{lab}'] td.research")

    assert words(LAB) == "Rivers, heard by odd machines"
    assert words(L["neuro_1"]) == "Rooms that remember"
    assert words(L["neuro_3"]) == by[L["neuro_3"]]["works_on"]  # none: the whole line, as before
    # the details and side by side keep the whole one
    page.click(f"#panel-people tr[data-key='{LAB}'] td.research")
    text = page.inner_text("#detail")
    assert LONG in text and "heard by odd machines" not in text
    page.click(f"#panel-people tr[data-key='{LAB}'] td.relevance")
    press(page, "Shift+ArrowDown", "v")
    assert LONG in page.inner_text("#compare")
    press(page, "Escape", "Escape", "Escape")
    # and a search finds a lab by both
    for typed in ("odd machines", "weather of small towns"):
        page.fill("#search", typed)
        assert LAB in [r["id"] for r in rows(page) if r["lab"]], typed
