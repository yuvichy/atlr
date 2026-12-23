"""Your own order of the labs and headings on Research (DESIGN.md 66), by keys and by mouse.

⌥⇧↑ ⌥⇧↓ move the row the cursor is on by one place, with ⌘ (or as ⌥⇧Home, ⌥⇧End) to the end of its
group; the mouse drags it. Only what was moved is saved. The scheme itself is tested without the page
in tests/test_order_scheme.py. Headless Chromium, real key presses and mouse moves, invented labs.
"""

import json
import threading
from collections.abc import Callable, Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F
from test_research_page_browser import at, group_by, stand
from test_server_browser import _only_loopback, wait_for
from v6_helpers import Loaded, launch, msg, open_url, press, ready, stored

from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

L, P = F.LABS, F.PEOPLE
Opener = Callable[..., Any]
UP, DOWN = "Alt+Shift+ArrowUp", "Alt+Shift+ArrowDown"
TOP, END = "Alt+Shift+Home", "Alt+Shift+End"
WIDTHS = [1280, 1440, 1920]


def world(more: int = 0) -> dict[str, Any]:
    """The invented world, with ``more`` further labs of one field, all of one fit."""
    data = F.payload()
    like = next(x for x in data["labs"] if x["field_main"] == "neuro")
    for n in range(more):
        lab = deepcopy(like)
        name = f"Echo Lab {n:03d}"
        lab |= {"id": f"lab:echo{n:03d}", "name": name, "short": name, "former_ids": []}
        lab |= {"leaders": [], "members": [], "field_others": []}
        data["labs"].append(lab)
    return data


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("order") / "site").as_uri()


@pytest.fixture(scope="module")
def long(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("long") / "site", world(120)).as_uri()


@pytest.fixture
def opened(browser: Any, site: str) -> Iterator[Opener]:
    held: list[Loaded] = []

    def go(url: str = "#research", base: str = site, **kw: Any) -> Any:
        o = open_url(browser, base + url, **kw)
        ready(o.page)
        held.append(o)
        return o.page

    yield go
    for o in held:
        assert o.errors == []
        o.context.close()


LISTED = """(head) => { const out = []; let on = false;
  for (const r of document.querySelectorAll('.panel:not([hidden]) tbody tr')) {
    if (r.classList.contains('grp')) on = (r.dataset.key || 'starred') === head;
    else if (on && r.classList.contains('labrow')) out.push(r.dataset.key.replace('star:', ''));
  } return out; }"""


def group(page: Any, head: str = "g:field:neuro") -> list[str]:
    out: list[str] = page.evaluate(LISTED, head)
    return out


def heads(page: Any) -> list[str]:
    out: list[str] = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) tr.grp[data-key]')]"
        ".map((r) => r.dataset.key)"
    )
    return out


def order(page: Any) -> Any:
    return (stored(page) or {}).get("order")


def in_view(page: Any, key: str) -> bool:
    out: bool = page.evaluate(
        """(key) => { const r = document.querySelector(`.panel:not([hidden]) tr[data-key="${key}"]`)
             .getBoundingClientRect();
           const v = document.querySelector('#views').getBoundingClientRect();
           const head = document.querySelector('.panel:not([hidden]) thead').offsetHeight;
           return r.top >= v.top + head - 1 && r.bottom <= v.bottom + 1; }""",
        key,
    )
    return out


def focused(page: Any) -> str:
    out: str = page.evaluate("document.activeElement.closest('tr')?.dataset.key || ''")
    return out


def sort_word(page: Any) -> str:
    out: str = page.inner_text("#sort")
    return out


NEURO = [L[k] for k in (f"neuro_{n}" for n in (1, 3, 2, 4, 5, 6))]


# ---- by keys ------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_the_keys_move_a_lab_by_one_place_and_the_cursor_goes_with_it(
    opened: Opener, width: int
) -> None:
    page = opened(width=width)
    a, b, c, *rest = NEURO
    assert group(page) == NEURO
    stand(page, a)
    press(page, DOWN)
    assert group(page) == [b, a, c, *rest] and at(page) == focused(page) == a
    press(page, DOWN, DOWN)
    assert group(page)[3] == a and at(page) == a and in_view(page, a)
    press(page, UP)
    assert group(page)[2] == a
    assert list(order(page)) == ["field:neuro"] and list(order(page)["field:neuro"]) == [a]
    page.reload()
    ready(page)
    assert group(page)[2] == a and sort_word(page).startswith("sort: fit, your order")


def test_a_lab_does_not_leave_its_group(opened: Opener) -> None:
    page = opened()
    stand(page, NEURO[0])
    press(page, UP, UP)
    assert group(page) == NEURO and order(page) is None  # nothing to undo either
    stand(page, NEURO[-1])
    press(page, DOWN)
    assert group(page) == NEURO and order(page) is None


def test_to_the_top_and_the_bottom(opened: Opener) -> None:
    page = opened()
    *_, e, f = NEURO
    stand(page, e)
    press(page, TOP)
    assert group(page)[0] == e and at(page) == e
    press(page, END)
    assert group(page)[-1] == e
    stand(page, f)
    press(page, "Meta+Alt+Shift+ArrowUp")
    assert group(page)[0] == f
    press(page, "Meta+Alt+Shift+ArrowDown")
    assert group(page)[-1] == f and at(page) == f


def test_every_move_is_undone_and_redone(opened: Opener) -> None:
    page = opened()
    stand(page, NEURO[0])
    press(page, DOWN, DOWN)
    two = group(page)
    press(page, "Meta+z")
    assert group(page).index(NEURO[0]) == 1 and at(page) == NEURO[0]
    press(page, "Meta+z")
    assert group(page) == NEURO and order(page) == {}
    assert sort_word(page).startswith("sort: fit ↑")
    press(page, "Shift+Meta+z", "Shift+Meta+z")
    assert group(page) == two
    page.reload()  # and what is undone is undone on disk too
    ready(page)
    assert group(page) == two


def test_a_held_key_runs_on_and_is_one_move_to_undo(opened: Opener, long: str) -> None:
    page = opened(base=long)
    was = group(page)
    first = was[0]
    stand(page, first)
    page.evaluate(
        "document.querySelectorAll('.panel:not([hidden]) tbody tr').forEach((r) => (r.kept = 1))"
    )
    page.keyboard.down("Alt")
    page.keyboard.down("Shift")
    for _ in range(40):
        page.keyboard.down("ArrowDown")  # the first is a press, the others are repeats
    page.keyboard.up("ArrowDown")
    assert group(page).index(first) == 40 and at(page) == focused(page) == first
    assert in_view(page, first)
    # no row was drawn anew for it: they only changed places
    assert page.evaluate(
        "[...document.querySelectorAll('.panel:not([hidden]) tbody tr')].every((r) => r.kept)"
    )
    page.keyboard.down("ArrowDown")
    page.keyboard.up("Shift")
    page.keyboard.up("Alt")
    press(page, "Meta+z")
    assert group(page).index(first) == 40
    press(page, "Meta+z")
    assert group(page) == was


def test_a_heading_moves_with_all_of_its_group(opened: Opener) -> None:
    page = opened()
    was = heads(page)
    neuro, there = "g:field:neuro", heads(page).index("g:field:neuro")
    page.evaluate("""() => { const r = document.querySelector('tr[data-key="g:field:neuro"]');
        r.scrollIntoView({block: 'center'}); }""")
    stand(page, NEURO[0])
    press(page, "ArrowUp")
    assert at(page) == neuro
    press(page, UP)
    assert heads(page).index(neuro) == there - 1 and group(page) == NEURO
    assert at(page) == focused(page) == neuro and in_view(page, neuro)
    press(page, TOP)
    assert heads(page)[0] == neuro
    assert list(order(page)) == ["groups:field"]
    page.reload()
    ready(page)
    assert heads(page)[0] == neuro and group(page) == NEURO
    page.click("tr[data-key='g:field:neuro'] .grp-name")
    press(page, END)  # last of the fields, still above the partners
    assert heads(page).index("g:field:TTIC") == heads(page).index(neuro) + 1
    press(page, "Meta+z")
    assert [h for h in heads(page) if h != neuro] == [h for h in was if h != neuro]


UNDER = """() => { const out = {}; let on = null;
  for (const r of document.querySelectorAll('.panel:not([hidden]) tbody tr')) {
    if (r.classList.contains('grp')) out[on = r.dataset.key || 'starred'] = 0;
    else if (on) out[on] += 1;
  } return out; }"""


def test_a_heading_opened_and_moved_at_once_takes_every_row_along(
    opened: Opener, tmp_path: Path
) -> None:
    """The end of a long group is still on its way to the page when the next key moves its heading:
    those rows used to land under the heading it changed places with."""
    data = F.payload()
    like = next(i for i in data["items"] if i["id"] == P["nolab"])
    data["items"] += [
        {**like, "id": f"p{n:04d}", "title": f"Invented Person {n}", "field_main": "cs",
         "contact_url": f"https://p{n}.example.edu/", "contact_email": f"p{n}@example.edu"}
        for n in range(900)
    ]  # fmt: skip
    page = opened(base=F.write_research(tmp_path / "site", data).as_uri())
    press(page, "g", "g")  # labs and people
    cs = "g:field:cs"
    page.click(".panel:not([hidden]) tr.prow:not(.starred-copy) td.relevance")
    press(page, "Alt+ArrowDown")  # to the next heading
    before, there = page.evaluate(UNDER), heads(page).index(cs)
    assert at(page) == cs and before[cs] < 100
    now = page.evaluate(
        f"""() => {{ const key = (k, o) => document.activeElement.dispatchEvent(
             new KeyboardEvent('keydown', {{key: k, bubbles: true, cancelable: true, ...o}}));
           key('ArrowRight'); key('ArrowUp', {{altKey: true, shiftKey: true}});
           return ({UNDER})(); }}"""
    )
    assert heads(page).index(cs) == there - 1 and at(page) == cs
    assert now[cs] > 900 and {**now, cs: 0} == {**before, cs: 0}
    assert page.evaluate(UNDER) == now


def test_an_open_lab_moves_with_its_people(opened: Opener) -> None:
    page = opened()
    lab, other = L["one_leader"], L["two_leaders"]
    page.click(f"#panel-people tr[data-key='{lab}'] td.name")
    page.click(f"#panel-people tr[data-key='{other}'] td.name")
    keys = """() => [...document.querySelectorAll('#panel-people tbody tr[data-key]')]
      .map((r) => r.dataset.key)"""
    was = page.evaluate(keys)
    mine = [k for k in was if k == lab or k.startswith(f"in:{lab}")]
    theirs = [k for k in was if k == other or k.startswith(f"in:{other}")]
    assert len(mine) > 3 and len(theirs) > 2
    stand(page, lab)
    press(page, DOWN)
    now = page.evaluate(keys)
    n = now.index(other)
    assert now[n : n + len(mine) + len(theirs)] == theirs + mine
    press(page, UP)
    assert page.evaluate(keys) == was
    press(page, "ArrowDown", DOWN)  # on somebody in the lab: they have no place of their own
    assert page.evaluate(keys) == was and "can be moved" in msg(page)


def test_a_lab_has_one_place_in_starred_and_one_in_its_field(opened: Opener) -> None:
    page = opened()
    for lab in NEURO[:3]:
        stand(page, lab)
        press(page, "x")
    a, b, c = group(page, "starred")
    page.click(f"tr[data-key='star:{a}'] td.relevance")
    press(page, DOWN)
    assert group(page, "starred") == [b, a, c] and group(page) == NEURO
    assert at(page) == f"star:{a}"
    press(page, DOWN)
    last = page.evaluate("document.querySelector('tr.starred-last').dataset.key")
    assert last == f"star:{a}"  # the rule under the section stays under it
    stand(page, a)
    press(page, DOWN)
    assert group(page, "starred") == [b, c, a] and group(page)[:3] == [NEURO[1], a, NEURO[2]]
    assert set(order(page)) == {"starred", "field:neuro"}
    press(page, "}")  # the Starred tab is the same list, and by field the same fields
    assert [k for k in page.evaluate(LISTED_ALL) if k in (a, b, c)] == [b, c, a]
    group_by(page, "field")
    assert group(page) == [NEURO[1], a, NEURO[2]]


LISTED_ALL = """() => [...document.querySelectorAll('.panel:not([hidden]) tr.labrow')]
  .map((r) => r.dataset.key)"""


@pytest.mark.parametrize("by", ["none", "org", "dept"])
def test_each_listing_has_an_order_of_its_own(opened: Opener, by: str) -> None:
    page = opened()
    stand(page, NEURO[0])
    press(page, DOWN)
    field = group(page)
    group_by(page, by)
    assert sort_word(page).startswith("sort: fit ↑")
    was = page.evaluate(LISTED_ALL)
    lab = L["neuro_1"]
    stand(page, lab)
    press(page, DOWN)
    now = page.evaluate(LISTED_ALL)
    assert now.index(lab) == was.index(lab) + 1 and sorted(now) == sorted(was)
    assert sort_word(page).startswith("sort: fit, your order")
    group_by(page, "field")
    assert group(page) == field


def test_a_department_can_be_moved_too(opened: Opener) -> None:
    page = opened()
    group_by(page, "dept")
    first, second, *_ = heads(page)
    page.click(f"tr[data-key='{first}'] .grp-name")  # a click folds it, and it can still go
    press(page, DOWN)
    assert heads(page)[:2] == [second, first]
    assert list(order(page)) == ["groups:dept"]


def test_another_sort_shows_itself_and_fit_brings_your_order_back(opened: Opener) -> None:
    page = opened()
    stand(page, NEURO[0])
    press(page, DOWN)
    mine = group(page)
    page.click("#sort")
    page.click("#menu [data-value='name']")
    named = group(page)
    assert named not in (mine, NEURO) and sort_word(page).startswith("sort: name")
    stand(page, named[0])
    press(page, DOWN)
    assert group(page) == named and "while the sort is fit" in msg(page)
    page.click("#sort")
    assert not page.locator("#menu [data-value='forget-order']").count()
    page.click("#menu [data-value='relevance']")
    assert group(page) == mine and sort_word(page).startswith("sort: fit, your order")


def test_forget_my_order_is_for_this_list_and_can_be_undone(opened: Opener) -> None:
    page = opened()
    group_by(page, "org")
    stand(page, L["neuro_1"])
    press(page, DOWN)
    group_by(page, "field")
    page.click("#sort")
    assert not page.locator("#menu [data-value='forget-order']").count()  # nothing moved here
    press(page, "Escape")
    page.click("tr[data-key='g:field:ai'] .grp-name")
    press(page, DOWN)
    stand(page, NEURO[0])
    press(page, DOWN)
    fields, labs = heads(page), group(page)
    page.click("#sort")
    page.click("#menu [data-value='forget-order']")
    assert group(page) == NEURO and heads(page)[0] == "g:field:ai"
    assert sort_word(page).startswith("sort: fit ↑") and list(order(page)) == ["org:UChicago"]
    press(page, "Meta+z")
    assert group(page) == labs and heads(page) == fields


def test_a_lab_moved_past_a_person_keeps_its_place_among_the_labs(opened: Opener) -> None:
    page = opened()
    group_by(page, "none")
    press(page, "g", "g")  # labs and people in one list
    every = """() => [...document.querySelectorAll('#panel-people tr.prow')]
      .map((r) => r.dataset.key)"""
    was, labs = page.evaluate(every), page.evaluate(LISTED_ALL)
    n = next(i for i, k in enumerate(was) if k in labs and was[i + 1] not in labs and i)
    lab, person, end = was[n], was[n + 1], was[n + 3]
    stand(page, lab)
    press(page, DOWN)
    assert page.evaluate(every)[n : n + 2] == [person, lab] and at(page) == lab
    assert page.evaluate(LISTED_ALL) == labs
    press(page, DOWN, DOWN)
    assert page.evaluate(every)[n + 3] == lab and page.evaluate(every)[n + 2] == end
    mixed = page.evaluate(LISTED_ALL)
    press(page, "g")  # labs alone, where the people it stands after are not listed
    assert page.evaluate(LISTED_ALL) == mixed


def test_a_moved_row_is_where_a_fresh_drawing_puts_it(opened: Opener) -> None:
    """The rows change places without being drawn again: the table is the same as one drawn anew."""
    page = opened(state=F.state())
    page.click(f"#panel-people tr[data-key='{L['one_leader']}'] td.name")
    page.click("tr[data-key='g:field:eng'] .grp-name")
    press(page, "Enter", UP, UP)
    stand(page, L["one_leader"])
    press(page, DOWN)
    page.click("tr[data-key='g:field:ai'] .grp-name")
    press(page, "Enter", END)
    table = """() => [...document.querySelectorAll('#panel-people tbody tr')]
      .map((r) => (r.dataset.key || '') + '|' + r.textContent + '|'
        + [...r.classList].filter((c) => c !== 'sel').join(' '))"""
    moved = page.evaluate(table)
    page.click("#sort")
    page.click("#menu [data-value='name']")
    press(page, "Meta+z")
    assert page.evaluate(table) == moved


def test_a_filter_hides_labs_and_changes_no_ones_place(opened: Opener) -> None:
    page = opened()
    a, b, hidden, d, e, f = NEURO
    press(page, "/")
    page.keyboard.type("invented systems behave")
    press(page, "Enter")
    assert group(page) == [a, b, d, e, f]
    stand(page, b)
    press(page, DOWN)
    assert group(page) == [a, d, b, e, f]
    press(page, UP)  # right before the one it passed, and so after the one that is hidden
    assert group(page) == [a, b, d, e, f]
    stand(page, a)
    press(page, "Meta+Alt+Shift+ArrowDown")
    assert group(page) == [b, d, e, f, a]
    stand(page, f)
    press(page, "Escape")
    assert group(page) == [hidden, b, d, e, f, a]
    assert set(order(page)["field:neuro"]) == {a, b}


def test_the_lists_that_fold_open_when_a_lab_goes_under_the_fold(opened: Opener, long: str) -> None:
    page = opened(base=long)
    press(page, "g", "g")  # everything: five labs of each group, then "… more labs"
    fifth = group(page)[4]
    assert len(group(page)) == 5
    stand(page, fifth)
    press(page, DOWN)
    assert group(page)[5] == fifth and at(page) == fifth and in_view(page, fifth)


def test_the_keys_do_nothing_in_a_text_box(opened: Opener) -> None:
    page = opened()
    stand(page, NEURO[0])
    press(page, "/")
    page.keyboard.type("lab")
    was = group(page)
    press(page, UP, DOWN, TOP, END)
    assert group(page) == was and order(page) is None
    assert page.evaluate("document.activeElement.id") == "search"


# ---- by mouse -----------------------------------------------------------------------------------


def middle(page: Any, key: str, cell: str = "td.relevance") -> tuple[float, float]:
    box = page.locator(f".panel:not([hidden]) tr[data-key='{key}'] {cell}").bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def hold(page: Any, key: str, cell: str = "td.relevance") -> tuple[float, float]:
    x, y = middle(page, key, cell)
    page.mouse.move(x, y)
    page.mouse.down()
    return x, y


STANDS = """() => new Promise((done) => { const v = document.querySelector('#views');
  const y = v.scrollTop; setTimeout(() => done(v.scrollTop === y), 60); })"""
LINE = """() => { const l = document.querySelector('.land');
  if (!l || l.hidden) return null; const b = l.getBoundingClientRect();
  return { top: b.top, height: b.height, width: b.width }; }"""


@pytest.mark.parametrize("width", WIDTHS)
def test_a_lab_is_dragged_to_another_place(opened: Opener, width: int) -> None:
    page = opened(width=width)
    a, b, c, d, *rest = NEURO
    page.locator(f"tr[data-key='{c}']").scroll_into_view_if_needed()
    stand(page, L["one_leader"])
    page.locator(f"tr[data-key='{c}']").scroll_into_view_if_needed()
    x, y = hold(page, a)
    page.mouse.move(x, y + 4)
    assert page.evaluate(LINE) is None and not page.locator(".on-the-move").count()
    to = middle(page, c)[1] + 6
    page.mouse.move(x, to, steps=6)
    line = page.evaluate(LINE)
    below = page.locator(f"tr[data-key='{c}']").bounding_box()
    assert line["height"] == 2 and abs(line["top"] + 1 - (below["y"] + below["height"])) <= 1
    assert line["width"] == page.locator("#panel-people table").bounding_box()["width"]
    look = page.evaluate(
        """(key) => { const r = document.querySelector(`tr[data-key="${key}"]`);
             const s = getComputedStyle(r), t = getComputedStyle(r.cells[1]);
             return [s.boxShadow, t.boxShadow, t.backgroundColor, s.opacity]; }""",
        a,
    )
    assert look == ["none", "none", "rgb(248, 247, 244)", "1"]  # the cursor row's tint, no more
    assert group(page) == NEURO  # nothing has moved yet
    page.mouse.up()
    assert group(page) == [b, c, a, d, *rest]
    assert at(page) == focused(page) == a and page.evaluate(LINE) is None
    assert not page.evaluate("document.querySelector('.panel:not([hidden]) tr[style]')")
    press(page, "Meta+z")
    assert group(page) == NEURO and at(page) == a and in_view(page, a)


def test_a_drag_up_and_to_the_top(opened: Opener) -> None:
    page = opened()
    a, b, c, d, *rest = NEURO
    page.locator(f"tr[data-key='{d}']").scroll_into_view_if_needed()
    x, _ = hold(page, d)
    page.mouse.move(x, middle(page, b)[1] - 5, steps=5)
    page.mouse.up()
    assert group(page) == [a, d, b, c, *rest]
    x, _ = hold(page, c)
    page.mouse.move(x, middle(page, a)[1] - 10, steps=5)
    page.mouse.up()
    assert group(page) == [c, a, d, b, *rest]


def test_the_list_stays_where_you_scroll_right_after_opening_the_details(opened: Opener) -> None:
    """A second layout a tenth of a second later took the list back to the row under the cursor."""
    page = opened()
    stand(page, L["one_leader"])
    there = page.evaluate(
        """(key) => { document.querySelector(`tr[data-key='${key}'] td.research`).click();
          const v = document.querySelector('#views'); v.scrollTop = 400; return v.scrollTop; }""",
        L["one_leader"],
    )
    page.wait_for_timeout(400)
    assert page.is_visible("#detail") and there == 400
    assert page.evaluate("document.querySelector('#views').scrollTop") == there


def test_esc_and_a_drop_outside_change_nothing(opened: Opener) -> None:
    page = opened()
    stand(page, L["one_leader"])
    page.click(f"tr[data-key='{L['one_leader']}'] td.research")  # the details are open
    page.locator(f"tr[data-key='{NEURO[3]}']").scroll_into_view_if_needed()
    was = page.evaluate(
        "[document.querySelector('#views').scrollTop, document.activeElement.className]"
    )
    x, _ = hold(page, NEURO[0], "td.name")
    page.mouse.move(x, middle(page, NEURO[2])[1] + 5, steps=4)
    page.wait_for_selector(".land", state="visible")  # before that, Esc is for the details
    press(page, "Escape")
    assert page.evaluate(LINE) is None and page.is_visible("#detail")
    page.mouse.move(x, middle(page, NEURO[3])[1], steps=2)
    page.mouse.up()
    assert group(page) == NEURO and at(page) == L["one_leader"]
    assert not page.locator(".lab-child").count()  # the release was no click on the name
    # another group, the toolbar, the sidebar
    bio = middle(page, "g:field:bio", ".grp-name")
    for spot in (bio, (600, 60), (60, 400)):
        hold(page, NEURO[1])
        page.mouse.move(*spot, steps=6)
        assert page.evaluate(LINE) is None
        page.mouse.up()
        assert group(page) == NEURO and at(page) == L["one_leader"]
    assert order(page) is None
    now = page.evaluate(
        "[document.querySelector('#views').scrollTop, document.activeElement.className]"
    )
    assert now == was


def test_a_click_still_is_a_click(opened: Opener) -> None:
    page = opened()
    lab = L["one_leader"]
    x, y = hold(page, lab, "td.name")
    page.mouse.move(x + 3, y + 2)  # a hand is never quite still
    page.mouse.up()
    assert page.locator(".lab-child").count() and at(page) == lab
    # a link is not dragged out of its row, and a drop on one does not follow it
    link = page.locator(f"tr[data-key='{NEURO[1]}'] td.links a").first
    link.scroll_into_view_if_needed()
    box = link.bounding_box()
    page.mouse.move(box["x"] + 4, box["y"] + 6)
    page.mouse.down()
    page.mouse.move(box["x"] + 4, middle(page, NEURO[0])[1] - 6, steps=4)
    page.mouse.up()
    assert group(page)[0] == NEURO[1] and len(page.context.pages) == 1
    page.locator(f"tr[data-key='{lab}']").scroll_into_view_if_needed()
    hold(page, lab, "td.research")
    page.mouse.up()
    assert page.is_visible("#detail")


def test_the_list_runs_on_near_its_edges(opened: Opener, long: str) -> None:
    page = opened(base=long)
    first = group(page)[0]
    page.locator(f"tr[data-key='{first}']").scroll_into_view_if_needed()
    was = page.evaluate("document.querySelector('#views').scrollTop")
    x, _ = hold(page, first)
    edge = page.locator("#views").bounding_box()
    page.mouse.move(x, edge["y"] + edge["height"] - 8, steps=5)
    page.wait_for_function(
        "(was) => document.querySelector('#views').scrollTop > was + 1500", arg=was
    )
    page.mouse.move(x, edge["y"] + edge["height"] / 2, steps=3)
    there = page.evaluate("document.querySelector('#views').scrollTop")
    page.wait_for_timeout(120)
    assert page.evaluate("document.querySelector('#views').scrollTop") == there  # it stands again
    assert page.evaluate(LINE) is not None
    row = page.locator(f"tr[data-key='{first}']").bounding_box()
    assert abs(row["y"] + row["height"] / 2 - (edge["y"] + edge["height"] / 2)) < 3
    page.mouse.up()
    assert group(page).index(first) > 20 and at(page) == first and in_view(page, first)
    # and back up, by the wheel
    x, y = hold(page, first)
    page.mouse.move(x, y - 10, steps=2)
    page.mouse.wheel(0, -500)
    page.wait_for_function(
        "(there) => document.querySelector('#views').scrollTop < there", arg=there
    )
    page.mouse.move(x, y - 20)
    press(page, "Escape")
    page.mouse.up()
    assert in_view(page, first)


@pytest.mark.parametrize("width", WIDTHS)
def test_a_heading_is_dragged_among_the_headings(opened: Opener, width: int) -> None:
    page = opened(width=width)
    was = heads(page)
    neuro, cs = "g:field:neuro", "g:field:cs"
    page.locator(f"tr[data-key='{neuro}']").scroll_into_view_if_needed()
    x, y = hold(page, neuro, ".grp-name")
    page.mouse.move(x, y - 7, steps=2)
    assert not page.locator("#panel-people tr.labrow:visible").count()  # the groups are closed
    row = page.locator(f"tr[data-key='{neuro}']").bounding_box()
    assert abs(row["y"] + row["height"] / 2 - (y - 7)) < 8  # and it is still under the pointer
    page.mouse.move(x, middle(page, cs, "td.full")[1], steps=5)
    page.wait_for_function(STANDS)  # near the header the list runs on; then aim again
    page.mouse.move(x, middle(page, cs, "td.full")[1] - 4, steps=2)
    assert page.evaluate(LINE)["height"] == 2
    drop = page.locator(f"tr[data-key='{neuro}']").bounding_box()["y"]
    page.mouse.up()
    want = [h for h in was if h != neuro]
    want.insert(want.index(cs), neuro)
    assert heads(page) == want and group(page) == NEURO
    assert at(page) == focused(page) == neuro and in_view(page, neuro)
    now = page.locator(f"tr[data-key='{neuro}']").bounding_box()["y"]
    assert abs(now - drop) < 3 or page.evaluate("document.querySelector('#views').scrollTop") == 0
    # let go of by Esc, everything is open again where it was
    top = page.evaluate("document.querySelector('#views').scrollTop")
    x, y = hold(page, neuro, ".grp-name")
    page.mouse.move(x, y + 90, steps=3)
    press(page, "Escape")
    page.mouse.up()
    assert heads(page) == want and group(page) == NEURO
    assert page.evaluate("document.querySelector('#views').scrollTop") == top
    assert page.get_attribute(f"tr[data-key='{neuro}']", "aria-expanded") == "true"


def test_a_heading_far_down_a_long_list_stays_under_the_pointer(opened: Opener, long: str) -> None:
    page = opened(base=long)
    top = "document.querySelector('#views').scrollTop"
    was = heads(page)
    med, neuro = "g:field:med", "g:field:neuro"  # above it stand the 126 labs of the other
    page.evaluate("""() => document.querySelector('tr[data-key="g:field:med"]')
      .scrollIntoView({ block: 'center' })""")
    there = page.evaluate(top)
    assert there > 3000
    x, y = hold(page, med, "td.full")
    page.mouse.move(x, y + 12, steps=3)
    row = page.locator(f"tr[data-key='{med}']").bounding_box()
    assert abs(row["y"] + row["height"] / 2 - (y + 12)) < 3
    for near in (neuro, "g:field:soc", "g:field:bio"):  # its neighbours are there to be passed
        box = page.locator(f"tr[data-key='{near}']").bounding_box()
        assert 100 < box["y"] < 860
    press(page, "Escape")
    page.mouse.up()
    assert abs(page.evaluate(top) - there) <= 1 and heads(page) == was
    x, y = hold(page, med, "td.full")
    page.mouse.move(x, y - 10, steps=2)
    page.mouse.move(x, middle(page, neuro, "td.full")[1] - 4, steps=4)
    page.mouse.up()
    assert heads(page).index(med) == heads(page).index(neuro) - 1
    assert at(page) == med and in_view(page, med)


def test_an_open_lab_is_dragged_with_its_people(opened: Opener) -> None:
    page = opened()
    lab, other = L["one_leader"], L["two_leaders"]
    page.click(f"#panel-people tr[data-key='{lab}'] td.name")
    n = page.locator("#panel-people .lab-child").count()
    x, y = hold(page, lab, "td.name")
    page.mouse.move(x, y + 12, steps=2)
    assert page.locator(".on-the-move").count() == n + 1
    page.mouse.move(x, middle(page, other)[1] + 8, steps=5)
    page.mouse.up()
    assert group(page, "g:field:ai") == [other, lab]
    after = page.evaluate(
        """(key) => { const out = []; let r = document.querySelector(`tr[data-key="${key}"]`);
             while ((r = r.nextElementSibling) && r.classList.contains('lab-child')) out.push(r);
             return out.length; }""",
        lab,
    )
    assert after == n


def test_a_list_drawn_anew_under_a_drag_ends_it(opened: Opener) -> None:
    page = opened(state=F.state())
    page.locator(f"tr[data-key='{NEURO[4]}']").scroll_into_view_if_needed()
    x, _ = hold(page, NEURO[0], "td.name")
    page.mouse.move(x, middle(page, NEURO[2])[1] + 5, steps=4)
    assert page.evaluate(LINE) is not None
    other = page.context.new_page()  # another window stars a lab meanwhile
    other.goto(page.url)
    ready(other)
    stand(other, NEURO[3])
    press(other, "x")
    page.wait_for_selector(f"tr[data-key='star:{NEURO[3]}']")
    page.mouse.move(x, middle(page, NEURO[3])[1], steps=2)
    assert page.evaluate(LINE) is None and not page.locator(".on-the-move").count()
    page.mouse.up()
    assert group(page) == NEURO and not page.locator(".lab-child").count()
    page.locator(f"tr[data-key='{NEURO[4]}']").scroll_into_view_if_needed()
    x, _ = hold(page, NEURO[0])  # and the next one goes as usual
    page.mouse.move(x, middle(page, NEURO[1])[1] + 5, steps=4)
    page.mouse.up()
    assert group(page)[:2] == [NEURO[1], NEURO[0]]


def test_in_another_sort_a_drag_says_why_nothing_moves(opened: Opener) -> None:
    page = opened()
    page.click("#sort")
    page.click("#menu [data-value='name']")
    was = group(page)
    page.locator(f"tr[data-key='{was[3]}']").scroll_into_view_if_needed()
    x, y = hold(page, was[0], "td.name")
    page.mouse.move(x, y + 60, steps=4)
    assert "while the sort is fit" in msg(page) and page.evaluate(LINE) is None
    page.mouse.up()
    assert group(page) == was and not page.locator(".lab-child").count()


# ---- what the page says -------------------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
def test_the_footer_names_the_keys_only_where_they_work(opened: Opener, width: int) -> None:
    page = opened(width=width)
    stand(page, NEURO[0])
    assert "⌥⇧↑↓ move" in page.inner_text("#keys") or "Alt+Shift+↑↓ move" in page.inner_text(
        "#keys"
    )
    page.click("tr[data-key='g:field:neuro'] .grp-name")
    press(page, "Enter")
    assert "↑↓ move" in page.inner_text("#keys")
    press(page, "g")  # people
    press(page, "ArrowDown")
    assert "↑↓ move" not in page.inner_text("#keys")
    press(page, "g", "g")
    stand(page, NEURO[0])
    page.click("#sort")
    page.click("#menu [data-value='name']")
    assert "↑↓ move" not in page.inner_text("#keys")


def test_the_help_sheet_has_one_line_for_it(opened: Opener) -> None:
    page = opened()
    press(page, "?")
    lines = page.locator("#help dl > div", has_text="Your own order")
    assert lines.count() == 1 and "⌥⇧↑ ⌥⇧↓" in lines.inner_text()


# ---- after a refresh ----------------------------------------------------------------------------


def test_the_order_survives_a_refresh(opened: Opener, tmp_path: Path) -> None:
    """New, gone, rated anew and with a new id: the labs around the moved ones come and go."""
    page = opened()
    a, b, c, d, e, f = NEURO
    stand(page, e)
    press(page, TOP, DOWN)  # a e b c d f
    stand(page, f)
    press(page, UP, UP, UP)  # a e f b c d
    assert group(page) == [a, e, f, b, c, d]
    data = world()
    labs = {x["id"]: x for x in data["labs"]}
    fits = {i["id"]: i for i in data["items"]}
    new = deepcopy(labs[b]) | {
        "id": "lab:new",
        "name": "Newly Found Lab",
        "short": "Newly Found Lab",
    }
    data["labs"].append(new)  # as good as b
    labs[a]["field_main"] = "phys"  # what e stood after has left the field
    labs[e] |= {"id": "lab:renamed", "former_ids": [e]}
    fits[labs[d]["leaders"][0]]["fit_tier"], fits[labs[c]["leaders"][0]]["fit_tier"] = (5, 1)
    for item in data["items"]:
        for tie in item.get("labs") or []:
            tie["id"] = "lab:renamed" if tie["id"] == e else tie["id"]
    newer = F.write_research(tmp_path / "site", data).as_uri()
    page = opened(base=newer, state=stored(page))
    now = group(page)
    assert now[:2] == ["lab:renamed", f]  # still first, and still one after the other
    assert sorted(now[2:]) == sorted([b, c, d, "lab:new"])
    assert set(order(page)["field:neuro"]) == {"lab:renamed", f}


# ---- where it is saved --------------------------------------------------------------------------


@pytest.fixture
def server(tmp_path: Path) -> Iterator[AtelierServer]:
    F.write_research(tmp_path / "site")
    store = TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")
    srv = make_server(tmp_path / "site", store, port=0)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def on_disk(srv: AtelierServer) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(srv.store.path.read_text()) if srv.store.path.exists() else {}
    return out


@pytest.fixture
def window(browser: Any, server: AtelierServer) -> Iterator[Callable[..., Any]]:
    held: list[Any] = []

    def go(context: Any = None, host: str = "127.0.0.1") -> Any:
        if context is None:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.route("**/*", _only_loopback)
            held.append(context)
        page = context.new_page()
        page.goto(f"http://{host}:{server.server_address[1]}/#research")
        ready(page)
        return page

    yield go
    for context in held:
        context.close()


def show_again(page: Any) -> None:
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def test_it_is_saved_with_the_marks_and_read_back(
    window: Callable[..., Any], server: AtelierServer
) -> None:
    page = window()
    stand(page, NEURO[0])
    press(page, "x", DOWN)
    wait_for(page, lambda: "order" in on_disk(server))
    saved = on_disk(server)
    assert list(saved["order"]["field:neuro"]) == [NEURO[0]] and saved["items"][NEURO[0]]["star"]
    fresh = window()  # another browser, which has nothing of its own
    fresh.wait_for_function("document.querySelector('#sort').textContent.includes('your order')")
    assert group(fresh)[1] == NEURO[0]


def test_two_windows_keep_the_moves_and_marks_of_both(
    window: Callable[..., Any], server: AtelierServer
) -> None:
    one, two = window(), window(host="localhost")
    a, b, c, d, e, f = NEURO
    stand(one, a)
    press(one, DOWN)
    wait_for(one, lambda: "order" in on_disk(server))
    stand(two, f)
    press(two, UP, "x")
    stand(two, L["one_leader"])
    press(two, DOWN)
    wait_for(two, lambda: len(on_disk(server).get("order", {})) == 2)
    saved = on_disk(server)
    assert set(saved["order"]["field:neuro"]) == {a, f} and saved["items"][f]["star"]
    show_again(one)
    for page in (one, two):
        wait_for(page, lambda page=page: group(page) == [b, a, c, d, f, e])


def test_an_older_window_never_erases_it(window: Callable[..., Any], server: AtelierServer) -> None:
    """It reads the state, knows no ``order``, and saves what it knows: to the server, and to the
    browser's store, where another tab of the page hears of it."""
    page = window()
    stand(page, NEURO[0])
    press(page, DOWN)
    wait_for(page, lambda: "order" in on_disk(server))
    mine = on_disk(server)["order"]
    older = page.context.new_page()
    older.goto(page.url.replace("#research", "style.css"))
    older.evaluate(
        """async ([lab]) => {
          const got = await fetch('/api/state');
          const state = await got.json();
          delete state.order;
          state.items[lab] = { star: true, star_at: '2026-12-23T09:00:00Z' };
          const text = JSON.stringify(state);
          localStorage.setItem('atelier.status.v2', text);
          const put = await fetch('/api/state', { method: 'PUT', body: text,
            headers: { 'Content-Type': 'application/json', 'If-Match': got.headers.get('ETag') } });
          if (!put.ok) throw new Error(put.status);
        }""",
        [NEURO[4]],
    )
    assert on_disk(server)["order"] == mine and on_disk(server)["items"][NEURO[4]]["star"]
    wait_for(page, lambda: NEURO[4] in group(page, "starred"))
    assert group(page)[1] == NEURO[0]
    stand(page, NEURO[5])
    press(page, "x")
    wait_for(page, lambda: NEURO[5] in on_disk(server)["items"])
    assert on_disk(server)["order"] == mine
    page.reload()
    ready(page)
    assert group(page)[1] == NEURO[0]


def test_an_undone_first_move_is_undone_on_disk(
    window: Callable[..., Any], server: AtelierServer
) -> None:
    page = window()
    stand(page, NEURO[0])
    press(page, DOWN)
    wait_for(page, lambda: on_disk(server).get("order"))
    press(page, "Meta+z")
    wait_for(page, lambda: on_disk(server)["order"] == {})
    page.reload()
    ready(page)
    page.wait_for_timeout(200)
    assert group(page) == NEURO and on_disk(server)["order"] == {}


def test_the_exported_file_leaves_it_out_and_an_import_keeps_it(
    opened: Opener, tmp_path: Path
) -> None:
    page = opened(state=F.state())
    stand(page, NEURO[0])
    press(page, DOWN)
    mine = group(page)
    with page.expect_download() as got:
        page.evaluate("document.querySelector('#export').click()")
    path = tmp_path / "marks.json"
    got.value.save_as(path)
    assert "order" not in json.loads(path.read_text())
    page.set_input_files("#import-file", path)
    page.click("#menu [data-value='replace']")
    assert group(page) == mine and order(page)["field:neuro"]


def test_a_damaged_order_in_the_browser_hides_no_star(opened: Opener) -> None:
    kept = {"version": 2, "items": {F.LABS["one_leader"]: {"star": True}}, "manual": []}
    page = opened(state={**kept, "order": [{"after": "nobody"}]})
    row = f".panel:not([hidden]) tr[data-key='star:{F.LABS['one_leader']}']"
    assert page.locator(row).count() == 1
