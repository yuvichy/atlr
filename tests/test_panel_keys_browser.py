"""Opening and closing the details (ledger D080, D072; DESIGN.md 60). The user, 2026-12-22: only Enter
opens them and puts the cursor inside, Esc closes them and gives the cell back, → never opens or
enters them; ← from the leftmost item goes back to the row and leaves them open. One rule for every page that has a panel; invented people and programs throughout."""

from collections.abc import Iterator
from typing import Any

import pytest
import research_fixture as F
from v6_helpers import Loaded, launch, msg, open_url, press, ready

pytestmark = pytest.mark.browser

WHERE = """() => { const a = document.activeElement, d = document.querySelector('#detail');
  const r = document.querySelector('.panel:not([hidden]) tr.sel');
  const s = r && r.querySelector('.stop[tabindex="0"]');
  return {open: !d.hidden, inside: d.contains(a), first: d.contains(a) &&
      a === d.querySelector('a[href], button:not([disabled]), select, input, textarea, summary'),
    row: r && r.dataset.key, col: s && s.dataset.key, onCell: a === s, words: a.innerText || ''}; }"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    data = F.payload()
    solo = next(i for i in data["items"] if i["id"] == F.PEOPLE["solo"])
    solo["contact_email"] = "wren@example.edu"
    solo["contact_url"] = "https://dept.example.edu/people/wren"
    return F.write_research(tmp_path_factory.mktemp("panel-keys") / "site", data).as_uri()


def state() -> dict[str, Any]:
    """Something on every page: starred people, and starred programs you work on."""
    st = F.state()
    programs = [i for i in F.payload()["items"] if i["type"] != "lab"][:3]
    for p in programs:
        st["items"][p["id"]] = {"star": True, "app": "planning", "dates": {}}
    return st


@pytest.fixture
def opened(browser: Any, site: str) -> Iterator[Any]:
    held: list[Loaded] = []

    def go(hash_: str = "", **kw: Any) -> Any:
        o = open_url(browser, site + hash_, state=state(), **kw)
        ready(o.page)
        held.append(o)
        return o.page

    yield go
    for o in held:
        assert o.errors == []
        o.context.close()


def where(page: Any) -> dict[str, Any]:
    out: dict[str, Any] = page.evaluate(WHERE)
    return out


PAGES = ["#research", "#starred", "#email", "#deadlines", "#funded", "#applications"]


def on_a_record(page: Any) -> dict[str, Any]:
    """Down to a row whose name cell opens details."""
    for _ in range(12):
        at = where(page)
        if (
            at["row"]
            and not at["row"].startswith(("fold:", "g:"))
            and at["col"] in ("name", "program", "title")
        ):
            return at
        press(page, "ArrowDown")
    raise AssertionError(where(page))


@pytest.mark.parametrize("hash_", PAGES)
def test_enter_opens_and_enters_and_esc_gives_the_cell_back(opened: Any, hash_: str) -> None:
    page = opened(hash_)
    was = on_a_record(page)
    assert not was["open"] and was["onCell"]
    press(page, "Enter")
    now = where(page)
    assert now["open"] and now["inside"] and now["first"], now
    assert now["row"] == was["row"]
    assert "esc closes" in page.inner_text("#detail .d-bar").lower()
    press(page, "Escape")
    back = where(page)
    assert not back["open"] and back["onCell"]
    assert (back["row"], back["col"]) == (was["row"], was["col"])


@pytest.mark.parametrize("hash_", PAGES)
def test_right_stops_at_the_last_cell(opened: Any, hash_: str) -> None:
    """→ → → never opens the panel, and never enters it when it is open."""
    page = opened(hash_)
    was = on_a_record(page)
    press(page, *["ArrowRight"] * 25)
    end = where(page)
    assert not end["open"] and end["onCell"] and end["row"] == was["row"]
    press(page, "ArrowRight")
    assert where(page) == end
    # open beside the list, as after a click on a name
    cell = "program" if was["col"] == "title" else was["col"]
    page.click(f".panel:not([hidden]) tr[data-key='{was['row']}'] td.{cell}")
    beside = where(page)
    assert beside["open"] and beside["onCell"]
    press(page, *["ArrowRight"] * 25)
    last = where(page)
    assert last["open"] and last["onCell"] and not last["inside"]
    press(page, "Escape")
    assert not where(page)["open"]


def test_the_arrows_move_inside_the_panel(opened: Any) -> None:
    page = opened("#research")
    lab = F.LABS["one_leader"]
    page.click(f"#panel-people tr[data-key='{lab}'] td.research")
    press(page, "Enter")
    assert where(page)["inside"]
    tops = """() => { const a = document.activeElement.getBoundingClientRect();
      return [Math.round(a.top), Math.round(a.left), document.activeElement.innerText]; }"""
    star = page.locator('#detail .act[data-act="star"]')
    for _ in range(12):  # ↓ goes line by line
        if page.evaluate("document.activeElement.dataset.act || ''") == "star":
            break
        before = page.evaluate(tops)
        press(page, "ArrowDown")
        assert page.evaluate(tops)[0] > before[0]
    # asked in one step: the panel may be drawn again meanwhile, and the cursor is on the new star then
    assert page.evaluate("document.activeElement.matches('#detail .act[data-act=\"star\"]')")
    here = page.evaluate(tops)
    press(page, "ArrowRight")
    beside = page.evaluate(tops)
    assert beside[0] == here[0] and beside[1] > here[1]  # the next word of the same line
    press(page, "ArrowLeft")
    assert page.evaluate(tops) == here
    # D080, the open details follow the list: ← from the leftmost item goes back
    # to the row's cell and leaves the panel open; Enter goes in again. (It was: ← stays inside.)
    press(page, "ArrowLeft")
    out = where(page)
    assert out["open"] and out["onCell"] and out["row"] == lab
    press(page, "Enter")
    assert where(page)["first"]
    star.focus()
    said = star.inner_text()
    press(page, "Enter")  # uses it
    assert page.locator('#detail .act[data-act="star"]').inner_text() != said
    assert where(page)["inside"]


def test_i_and_space_do_not_open_or_close_it(opened: Any) -> None:
    page = opened("#research")
    on_a_record(page)
    for key in ("i", "Space"):
        press(page, key)
        assert not where(page)["open"], key
    press(page, "i")
    assert "Enter" in msg(page)  # says what does
    press(page, "Enter", "Escape", "?")
    sheet = page.inner_text("#help-box")
    assert "Space · i" not in sheet and "i closes" not in sheet


def test_a_link_and_a_copy_cell_keep_their_own_enter(opened: Any) -> None:
    page = opened("#deadlines", width=1920, height=1080)
    page.evaluate(
        "() => { window.went = []; document.addEventListener('click', (e) => {"
        " const a = e.target.closest('a[href]'); if (a) { e.preventDefault(); went.push(a.href); } }, true); }"
    )
    row = page.locator("#panel-deadlines tr.prow, #panel-deadlines tr[data-nav]").filter(
        has=page.locator("td.links a")
    )
    row.first.locator("td.links a").focus()
    key = row.first.get_attribute("data-key")
    page.click(f"#panel-deadlines tr[data-key='{key}'] td.left")
    for _ in range(10):
        if where(page)["col"] == "page":
            break
        press(page, "ArrowRight")
    press(page, "Enter")
    assert page.evaluate("went.length") == 1 and not where(page)["open"]
    press(page, "ArrowRight")
    assert where(page)["col"] == "docs"
    press(page, "Enter")
    assert not where(page)["open"]


def test_enter_on_a_labs_name_opens_the_lab_and_not_the_panel(opened: Any) -> None:
    """D001 and item 21, which turned the keys round: it was → that opened and ← that folded."""
    page = opened("#research")
    lab = F.LABS["one_leader"]
    page.click(f"#panel-people tr[data-key='{lab}'] td.relevance")
    press(page, "ArrowLeft", "ArrowRight", "ArrowLeft")
    row = page.locator(f"#panel-people tr[data-key='{lab}']")
    assert row.get_attribute("aria-expanded") == "false"
    press(page, "Enter")
    assert row.get_attribute("aria-expanded") == "true" and not where(page)["open"]
    press(page, "Enter")
    assert row.get_attribute("aria-expanded") == "false"
