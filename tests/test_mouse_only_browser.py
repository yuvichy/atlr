"""Everything can be done with the pointer alone (DESIGN.md 65, item 27): words that name a key press
it, a lab opens and folds by a click on its name, and no click leaves the cursor somewhere else than
what was clicked. No key is pressed in this file but to put text in a box. Invented people throughout.
"""

from collections.abc import Iterator
from typing import Any

import pytest
import research_fixture as F
from test_research_page_browser import at, rows, saved
from v6_helpers import Loaded, launch, msg, open_url

pytestmark = pytest.mark.browser

L, P = F.LABS, F.PEOPLE
LAB = L["one_leader"]
PAGES = ["research", "starred", "email", "deadlines", "funded", "applications", "todo", "new"]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("mouse") / "site").as_uri()


@pytest.fixture
def opened(browser: Any, site: str) -> Iterator[Any]:
    held: list[Loaded] = []

    def go(url: str = "#research", state: Any = None, **kw: Any) -> Any:
        o = open_url(browser, site + url, state=state, **kw)
        o.page.wait_for_selector(".panel:not([hidden]) > *")
        held.append(o)
        return o.page

    yield go
    for o in held:
        assert o.errors == []
        o.context.close()


def foot(page: Any, words: str) -> Any:
    return page.locator("#keys .press", has_text=words).first


def kids(page: Any) -> list[str]:
    return [r["key"] for r in rows(page) if r["child"]]


CURSOR = """() => { const s = document.querySelector('.panel:not([hidden]) tr.sel .stop[tabindex="0"]');
  return s && [s.closest('tr').dataset.key, s.dataset.key]; }"""


def test_item27_a_lab_opens_and_folds_by_its_name_and_reads_by_its_words(opened: Any) -> None:
    page = opened()
    row = f"#panel-people tr[data-key='{LAB}']"
    page.click(f"{row} td.name")
    assert kids(page) and not page.is_visible("#detail")
    assert page.evaluate(CURSOR) == [LAB, "name"]
    page.click(f"{row} td.name")
    assert kids(page) == []
    page.click(f"{row} td.relevance")  # the other cells only take the cursor
    assert kids(page) == [] and page.evaluate(CURSOR) == [LAB, "relevance"]
    page.click(f"{row} td.research")
    assert page.is_visible("#detail") and page.evaluate(CURSOR) == [LAB, "research"]


@pytest.mark.parametrize("tab", PAGES)
def test_item27_esc_closes_is_a_target_that_closes(opened: Any, tab: str) -> None:
    page = opened(f"#{tab}", state=F.state())
    cells = ".panel:not([hidden]) tr[data-nav] :is(td.research, td.program, td.title, td.name)"
    if not page.locator(cells).count():  # nothing is listed there in this world
        assert tab in ("todo", "applications")
        return
    page.locator(cells).last.click()
    if not page.is_visible("#detail"):  # a line, or a row that opens a page of its own
        return
    was = page.evaluate(CURSOR)
    # read in one step and until it holds: the details may be drawn anew while the page settles
    page.wait_for_function(
        """() => { const n = document.querySelector('#detail .d-close'); if (!n) return false;
          return n.getBoundingClientRect().height >= 24 && getComputedStyle(n).cursor === 'pointer'
            && getComputedStyle(n.querySelector('.act-w')).textDecorationLine === 'underline'; }"""
    )
    close = page.locator("#detail .d-close")
    close.click()
    if tab == "todo":  # what a to-do opened goes back to it (DESIGN 69)
        was = [f"follow:{was[0]}", "title"]
    assert not page.is_visible("#detail") and page.evaluate(CURSOR) == was


def test_item27_the_keys_in_the_footer_act_on_the_cursors_row(opened: Any) -> None:
    page = opened()
    page.click(f"#panel-people tr[data-key='{LAB}'] td.relevance")
    foot(page, "x star").click()
    assert saved(page)[LAB]["star"] is True and page.evaluate(CURSOR)[0].endswith(LAB)
    foot(page, "x star").click()
    assert not saved(page).get(LAB, {}).get("star")
    foot(page, "show people").click()
    assert kids(page)
    foot(page, "hide people").click()
    assert kids(page) == []
    foot(page, "b best fit first").click()
    assert page.inner_text("#group") == "list: best fit first ▾" and at(page) == LAB
    foot(page, "b by field").click()
    # from the toolbar too: the key acts on the row the cursor is on
    page.click("#search")
    foot(page, "d not doing").click()
    assert saved(page)[LAB]["nfm"] is True
    foot(page, "? all keys").click()
    assert page.is_visible("#help")
    page.locator("#help-title .press").click()
    assert not page.is_visible("#help")
    foot(page, "K jump").click()
    assert page.is_visible("#jump")
    page.locator("#jump .press").click()
    assert not page.is_visible("#jump")
    # every target of the footer is high enough to hit
    low = page.locator("#keys .press").evaluate_all(
        "(ns) => ns.filter((n) => n.getBoundingClientRect().height < 24).map((n) => n.innerText)"
    )
    assert low == []


def test_item27_what_esc_clears_is_cleared_by_a_click(opened: Any) -> None:
    page = opened()
    page.click(
        f"#panel-people tr[data-key='{LAB}'] td.research"
    )  # Esc would close the details first
    page.click("#field")
    page.locator("#menu .opt", has_text="Neuro").first.click()
    page.mouse.click(1270, 640)
    assert page.inner_text("#field") != "field: any ▾"
    page.locator("#subtabs .press, #lens-strip .press", has_text="esc clears").first.click()
    assert page.inner_text("#field") == "field: any ▾" and page.is_visible("#detail")
    page.fill("#search", "nobody has this name")
    page.locator("#panel-people .press", has_text="clears").first.click()
    assert page.input_value("#search") == ""
    page.click("#see [data-see=starred]")
    page.click("#see [data-see=labs]")
    assert page.get_attribute("#see [aria-pressed=true]", "data-see") == "labs"


def test_item27_menus_and_sheets_close_by_a_click_outside(opened: Any) -> None:
    page = opened()
    for opener, box in (("#sort", "#menu"), ("#help-open", "#help"), ("#jump-open", "#jump")):
        page.click(opener)
        assert page.is_visible(box)
        page.mouse.click(1270, 640)
        assert not page.is_visible(box), box


def test_item27_the_sheet_presses_its_keys(opened: Any) -> None:
    """A key that the footer has no room for is still a click away."""
    page = opened()
    page.click(f"#panel-people tr[data-key='{L['two_leaders']}'] td.relevance")
    page.click("#help-open")
    page.locator("#help .help-grp[data-page=everywhere] dd.k .press", has_text="n").first.click()
    assert not page.is_visible("#help") and page.is_visible("#note-editor")
    page.keyboard.type("Ask after finals.")
    page.mouse.click(1270, 640)  # a click elsewhere saves
    assert saved(page)[L["two_leaders"]]["note"] == "Ask after finals."


def test_item27_the_rating_box_and_side_by_side(opened: Any) -> None:
    page = opened(width=1280)
    page.click("#see [data-see=people]")
    page.locator("#panel-people tr.prow td.relevance").first.click()
    page.click("#help-open")
    page.locator("#help .help-grp[data-page=everywhere] dd.k .press", has_text="r").first.click()
    page.locator(".rate-help .press", has_text="2 loose").click()
    assert "2 of 5" in page.inner_text(".rate-state")
    page.locator(".rate-help .press", has_text="Esc closes").click()
    assert page.locator("#rate-box").count() == 0
    # five rows chosen with the pointer, compared, paged through and closed
    page.click("#see [data-see=labs]")
    cells = page.locator("#panel-people tr.labrow td.relevance")
    for n in range(5):
        cells.nth(n).click(modifiers=["Meta"])
    page.click("#help-open")
    page.locator("#help .help-grp[data-page=people] dd.k .press", has_text="v").first.click()
    bar = page.locator("#compare .cmp-bar")
    assert "1–3 of 5 labs" in bar.inner_text()
    bar.locator("[data-past='1']").click()
    assert "2–4 of 5 labs" in bar.inner_text()
    bar.locator("[data-past='-1']").click()
    assert "1–3 of 5 labs" in bar.inner_text()
    foot(page, "Esc back to the list").click()
    assert page.locator("#compare").count() == 0, msg(page)
