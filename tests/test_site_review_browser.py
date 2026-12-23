"""What the review of the whole site on 2026-12-22 found, each with its ledger id (DESIGN 63): the open
panel follows the list, a key keeps its place, undo goes back to where you were, a deadline keeps its
red words beside the panel, and links can be told apart. Invented people, labs and programs only."""

import json
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

import pytest
import research_fixture as F
from v6_helpers import RED, Loaded, launch, msg, open_url, press, ready

from atelier.server import TrackingStore, make_server

pytestmark = pytest.mark.browser

L, P = F.LABS, F.PEOPLE
CUT = (
    "Whatever lies close to these: invented fields that meet in t"  # a name an older seed cut at 60
)
WHOLE = "Whatever lies close to these: invented fields that meet in the middle"
SOON, HOURS, MAYBE = (
    "Quantum hackathon",
    "Commons Undergraduate Research Scholars",
    "Data science clinic",
)

WHERE = """() => { const a = document.activeElement, d = document.querySelector('#detail');
  const r = document.querySelector('.panel:not([hidden]) tr.sel');
  const s = r && r.querySelector('.stop[tabindex="0"]');
  return {open: !d.hidden, inside: d.contains(a), row: r && r.dataset.key, col: s && s.dataset.key,
    onCell: a === s, act: a.dataset.act || '', words: (a.innerText || '').trim(),
    title: d.hidden ? '' : (d.querySelector('.d-title') || {}).innerText || ''}; }"""


def world() -> dict[str, Any]:
    data = F.payload()
    by = {i["id"]: i for i in data["items"]}
    by[P["solo"]].update(
        contact_email="wren@example.edu",
        contact_url="https://dept.uchicago.edu/people/wren",
        source_urls=[
            "https://dept.uchicago.edu/people/wren/",  # the page above, once more
            "https://one.uchicago.edu/people/wren-halloway",
            "https://two.uchicago.edu/people/wren-halloway",
            "https://two.uchicago.edu/group/halloway",
            "https://openalex.org/A100",
            "https://openalex.org/A200",
        ],
    )
    # one person whom two lists hold, both leading the lab
    by[P["duo_b"]].update(title=by[P["duo_a"]]["title"], contact_email="ilse@example.edu")
    by[P["duo_a"]]["contact_email"] = "ilse@example.edu"
    lab = next(x for x in data["labs"] if x["id"] == L["one_leader"])
    lab["sources"] = [
        lab["url"],
        "https://one.uchicago.edu/labs",
        "https://two.uchicago.edu/labs",
        "https://two.uchicago.edu/centers",
    ]
    programs = {i["title"]: i for i in data["items"] if i["type"] != "lab"}
    pays = {"funded": True, "perks": [{"kind": "travel", "value": "full", "quote": "We pay."}]}
    programs[SOON].update(deadline="2026-12-17", type="funding", assessment=dict(pays))
    programs[HOURS].update(
        deadline="2026-12-17",
        assessment={**pays, "deadline_at": "2026-12-17T18:00:00-06:00"},
    )
    return data


def program(title: str) -> str:
    return next(str(i["id"]) for i in F.payload()["items"] if i["title"].startswith(title))


def state() -> dict[str, Any]:
    st = F.state()
    for title in (SOON, MAYBE):
        st["items"][program(title)] = {"star": True, "app": "planning", "dates": {}}
    return st


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("review") / "site", world()).as_uri()


Go = Callable[..., Any]


@pytest.fixture
def opened(browser: Any, site: str) -> Iterator[Go]:
    held: list[Loaded] = []

    def go(hash_: str = "", **kw: Any) -> Any:
        kw = {"state": state(), "timezone_id": "America/Chicago", **kw}
        o = open_url(browser, site + hash_, **kw)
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


def on_a_record(page: Any) -> dict[str, Any]:
    for _ in range(12):
        at = where(page)
        key = at["row"] or "g:"
        if not key.startswith(("fold:", "g:")) and at["col"] in ("name", "program", "title"):
            return at
        press(page, "ArrowDown")
    raise AssertionError(where(page))


def at_act(page: Any, act: str) -> None:
    """Down to this action of the panel, by the arrows."""
    for _ in range(40):
        if where(page)["act"] == act:
            return
        press(page, "ArrowDown")
    raise AssertionError(where(page))


# ---- the open panel follows the list -----------------------------------------------------------


@pytest.mark.parametrize(
    "hash_", ["#research", "#starred", "#email", "#deadlines", "#funded", "#applications"]
)
def test_D080_left_goes_back_to_the_row_and_the_panel_follows(opened: Go, hash_: str) -> None:
    page = opened(hash_)
    was = on_a_record(page)
    press(page, "Enter", "ArrowDown")
    for _ in range(8):  # from wherever ↓ landed to the leftmost item of its line, then out
        press(page, "ArrowLeft")
        if not where(page)["inside"]:
            break
    back = where(page)
    assert (
        back["open"] and back["onCell"] and (back["row"], back["col"]) == (was["row"], was["col"])
    )
    press(page, "ArrowDown")
    if where(page)["row"] == was["row"]:
        press(page, "ArrowUp")
    now = where(page)
    assert now["open"] and now["onCell"] and now["row"] != was["row"]
    if not now["row"].startswith(("fold:", "g:")):
        assert now["title"] != back["title"]  # it shows the row you are on
    press(page, *["ArrowRight"] * 25)
    assert where(page)["open"] and where(page)["onCell"]  # → never enters it
    press(page, "Escape")
    assert not where(page)["open"] and where(page)["onCell"]


@pytest.mark.parametrize(
    ("hash_", "keys"),
    [("#research", "xsnr"), ("#starred", "snr"), ("#email", "snr"), ("#deadlines", "xsnr")],
)
def test_D080_a_key_pressed_in_the_panel_keeps_your_place_there(
    opened: Go, hash_: str, keys: str
) -> None:
    page = opened(hash_)
    if hash_ == "#research":  # a lab with one leader
        page.click(f"#panel-people tr[data-key='{L['one_leader']}'] td.research")
    else:
        on_a_record(page)
    press(page, "Enter")
    at_act(page, "star")
    record = where(page)["row"].removeprefix("star:")  # its copy may go with the star
    for key in keys:
        press(page, key)
        if key == "n":
            page.keyboard.type("Ask in spring.")
        if key == "r":
            press(page, "4")
        if key in "nr":
            assert not where(page)["inside"]  # you are in the box
            press(page, "Enter")
        now = where(page)
        assert now["inside"] and now["act"] == "star", (key, now)
        assert now["row"].removeprefix("star:") == record, (key, now)
    press(page, "ArrowDown")
    assert where(page)["inside"] and where(page)["row"].removeprefix("star:") == record


def test_D080_x_on_a_starred_copy_stays_on_its_record(opened: Go) -> None:
    """The copy leaves the Starred section; the panel and you stay with the person."""
    page = opened("#research")
    page.click("#panel-people tr[data-key^='star:'] td.relevance")
    press(page, "Enter")
    at_act(page, "star")
    title = where(page)["title"]
    press(page, "x")
    now = where(page)
    if now["inside"]:
        assert now["title"] == title and now["act"] == "star"
    else:  # nobody lists the person alone while only labs are shown
        assert now["title"] != title


def test_D080_d_leaves_the_panel_when_the_row_leaves_the_list(opened: Go) -> None:
    page = opened("#deadlines")
    was = on_a_record(page)
    press(page, "Enter", "ArrowDown", "d")
    now = where(page)
    assert now["open"] and now["onCell"] and now["row"] != was["row"]


# ---- the red words beside the panel ------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("hash_", ["#deadlines", "#funded"])
def test_D174_the_countdown_and_its_red_stay_with_the_panel_open(
    opened: Go, hash_: str, width: int
) -> None:
    page = opened(hash_, width=width)
    said = """() => Object.fromEntries([...document.querySelectorAll('#panel-deadlines tr.drow')].map((r) => {
      const red = r.querySelector('.urgent'), d = r.querySelector('td.date'), l = r.querySelector('td.left');
      const text = l ? l : d.querySelector('.date-left');
      return [r.dataset.key, {red: red ? getComputedStyle(red).color : '', left: text ? text.innerText : '',
        cut: d.scrollWidth > d.clientWidth, w: d.querySelector('.unc') ? '~' : ''}]; }))"""
    before = page.evaluate(said)
    on_a_record(page)
    press(page, "Enter")
    after = page.evaluate(said)
    for title, words in ((SOON, "today"), (HOURS, "6 hours left")):
        row = after[program(title)]
        assert row["left"] == words and row["red"] == RED, (title, row)
    for key, row in after.items():
        if key in before:
            assert (row["left"], row["red"], row["w"]) == tuple(
                before[key][k] for k in ("left", "red", "w")
            )
        assert not row["cut"], key
    names = "(t) => t.filter((x) => x.getBoundingClientRect().width < 240).length"
    assert page.eval_on_selector_all("#panel-deadlines td.program", names) == 0


def test_D074_the_words_beside_the_panel_stay_right(opened: Go) -> None:
    page = opened("#deadlines", width=1280)
    on_a_record(page)
    press(page, "Enter")
    page.clock.set_fixed_time(datetime(2026, 12, 17, 23, 20, tzinfo=UTC))
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    cell = f"#panel-deadlines tr[data-key='{program(HOURS)}'] td.date"
    assert "40 minutes left" in page.inner_text(cell)


# ---- l, whatever the columns -------------------------------------------------------------------

WENT = """window.went = []; document.addEventListener('DOMContentLoaded', () => {
  const real = HTMLAnchorElement.prototype.dispatchEvent;
  HTMLAnchorElement.prototype.dispatchEvent = function (e) {
    if (e.type === 'click') { went.push(this.href); return true; } return real.call(this, e); };
  HTMLAnchorElement.prototype.click = function () { went.push(this.href); }; });"""


@pytest.mark.parametrize("width", [1280, 1920])
@pytest.mark.parametrize(
    "hash_", ["#research", "#starred", "#email", "#deadlines", "#funded", "#applications"]
)
def test_l_opens_the_rows_link_with_the_panel_open(opened: Go, hash_: str, width: int) -> None:
    page = opened(hash_, width=width, init=WENT)
    if hash_ in ("#starred", "#email"):
        row = page.locator(f".panel:not([hidden]) tr[data-key='{P['solo']}'] td.relevance")
        row.first.click()
    elif hash_ == "#research":
        page.click(f"#panel-people tr[data-key='{L['one_leader']}'] td.research")
    else:
        on_a_record(page)
    press(page, "l")
    alone = page.evaluate("went.splice(0)")
    press(page, "Enter", "ArrowDown", "l")
    assert page.evaluate("went") == alone and len(alone) == 1, (alone, msg(page))
    assert where(page)["inside"]


# ---- undo goes back to where the undone action began ---------------------------------------------


def test_D074_D083_undo_from_due_soon_stays_in_due_soon(opened: Go) -> None:
    page = opened("#settings")
    rows = page.locator("#due-list .due-row")
    keys = rows.evaluate_all("(n) => n.map((x) => x.dataset.key)")
    here = "document.activeElement.dataset.key + '|' + Boolean(document.activeElement.closest('#due-list'))"
    for n, key in ((i, k) for i, k in enumerate(keys) if k):
        kind = rows.nth(n).get_attribute("data-kind")
        for act in ("d", "x") if kind == "opp" else ("d",):
            rows.nth(n).focus()
            press(page, act, "Meta+z")
            assert page.evaluate(here) == f"{key}|true", (act, key)
            assert rows.evaluate_all("(n) => n.map((x) => x.dataset.key)") == keys
    press(page, "Shift+Meta+z")  # redo: there too
    assert page.evaluate("Boolean(document.activeElement.closest('#due-list, #pages'))")


def test_D083_undo_goes_back_into_the_panel(opened: Go) -> None:
    page = opened("#research")
    page.click(f"#panel-people tr[data-key='{L['one_leader']}'] td.research")
    press(page, "Enter")
    at_act(page, "star")
    press(page, "x", "Meta+z")
    now = where(page)
    assert now["inside"] and now["act"] == "star" and now["row"] == L["one_leader"]
    press(page, "ArrowLeft", "x", "Enter", "Meta+z")  # it began on the row: back to the row
    assert where(page)["onCell"] and where(page)["open"]


def test_D083_a_menu_of_the_panel_gives_its_button_back_after_a_redraw(opened: Go) -> None:
    """A late answer drew the details again while the menu was open: the button is another node now."""
    page = opened("#starred")
    page.click(f"#panel-starred tr[data-key='{P['solo']}'] td.name")
    button = page.locator('#detail [data-act="follow-default"]')
    button.click()
    page.evaluate(
        "() => { const d = document.querySelector('#detail'); d.replaceChildren(...d.cloneNode(true).childNodes); }"
    )
    page.click("#menu .opt[data-value='21']")
    assert where(page)["act"] == "follow-default"
    press(page, "Meta+z")
    assert where(page)["act"] == "follow-default"


# ---- side by side ---------------------------------------------------------------------------------


def test_D072_every_link_of_a_compared_cell_is_reached_by_keys(opened: Go) -> None:
    page = opened("#research", init=WENT)
    page.evaluate(
        """(ids) => { const rows = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')];
             ids.forEach((id, i) => { rows[i].dataset.parent = id; }); }""",
        [L["one_leader"], L["same_name_a"]],
    )
    press(page, "Home", "Shift+ArrowDown", "v")
    fact = "document.querySelector('#compare .cur').closest('tr').dataset.fact"
    for _ in range(12):
        if page.evaluate(fact) == "recent":
            break
        press(page, "ArrowDown")
    links = page.locator("#compare .cur a")
    assert links.count() == 2
    on = "[...document.querySelectorAll('#compare .cur a')].indexOf(document.activeElement)"
    press(page, "Enter")
    assert page.evaluate(on) == 0 and page.evaluate("went") == []
    press(page, "ArrowDown")
    assert page.evaluate(on) == 1
    press(page, "Enter")
    assert page.evaluate("went.length") == 1
    press(page, "ArrowUp", "ArrowLeft")  # before the first: the cell again
    assert page.evaluate("document.activeElement.classList.contains('cur')")
    press(page, "Enter", "Escape")
    assert page.evaluate("document.activeElement.classList.contains('cur')")
    assert page.locator("#compare").count() == 1  # one level up, not out
    press(page, "ArrowDown")
    assert page.evaluate(fact) == "undergrads"
    press(page, "Enter")  # a single link opens at once
    assert page.evaluate("went.length") == 2


# ---- what the cell holds ---------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_a_field_before_a_lead_is_named_in_the_header(opened: Go, width: int) -> None:
    page = opened("#research", width=width)
    head = "#panel-people th.h-dept"
    assert page.inner_text(head) == "field · lead · dept"
    assert page.eval_on_selector(head, "(n) => n.scrollWidth <= n.clientWidth")
    assert page.locator("#panel-people td.dept .field-word").count() > 0
    press(page, "g")
    assert page.inner_text(head) == "field · lab · dept"
    # Starred has no field headings: its rows say the field, and so does the header, until a column
    # of its own has room (item 24)
    page = opened("#starred", width=width)
    column = page.locator("#panel-starred th.h-field").count() == 1
    assert column == (width == 1920)
    assert (page.locator("#panel-starred td.dept .field-word").count() == 0) == column
    said = page.inner_text("#panel-starred th.h-dept")
    assert said in (("lead · dept", "lab · dept") if column else ("field · lead · dept",))


def test_D129_applications_marks_an_unconfirmed_date(opened: Go) -> None:
    page = opened("#applications")
    cell = f"#panel-applications tr[data-key='{program(MAYBE)}'] td.due"
    assert page.locator(f"{cell} .unc").inner_text() == "Mar 1"
    sure = f"#panel-applications tr[data-key='{program(SOON)}'] td.due"
    assert page.locator(f"{sure} .unc").count() == 0
    assert "~ date not confirmed" in page.inner_text("#lens-strip")


# ---- links that can be told apart -------------------------------------------------------------------


@pytest.mark.parametrize("who", ["lab", "person"])
def test_D179_no_line_of_the_panel_is_printed_twice(opened: Go, who: str) -> None:
    page = opened("#research" if who == "lab" else "#starred")
    if who == "lab":
        page.click(f"#panel-people tr[data-key='{L['one_leader']}'] td.research")
    else:
        page.click(f"#panel-starred tr[data-key='{P['solo']}'] td.name")
    lines = page.locator("#detail .d-links .d-line").all_inner_texts()
    assert len(lines) == len(set(lines)), lines
    hrefs = page.eval_on_selector_all(
        "#detail .d-links a", "(n) => n.map((a) => a.href.replace(/\\/$/, ''))"
    )
    assert len(hrefs) == len(set(hrefs)), hrefs
    pages = [x for x in lines if x.startswith("Source page")]
    assert len(pages) == 3 and all("(" in x for x in pages), pages
    assert sum(x.startswith("OpenAlex page") for x in lines) == 2
    if who == "lab":
        foot = page.locator("#detail .d-note", has_text="Entry checked")
        assert foot.inner_text() == (
            "Entry checked Dec 15, 2026: one.uchicago.edu, two.uchicago.edu/labs, "
            "two.uchicago.edu/centers."
        )


def test_D043_one_person_on_two_lists_leads_a_lab_once(opened: Go) -> None:
    page = opened("#research")
    row = page.locator(f"#panel-people tr[data-key='{L['two_leaders']}']")
    assert "+1" not in row.locator("td.dept").inner_text()
    row.locator("td.research").click()  # item 27: its name opens it down
    assert page.inner_text("#detail .d-lead") == "Led by Ilse Varnhagen"
    assert page.inner_text("#detail").count("ilse@example.edu") == 1


# ---- Settings ----------------------------------------------------------------------------------------


def test_settings_shows_an_interest_area_whole_as_you_does(
    browser: Any, site: str, tmp_path: Path
) -> None:
    long_ = ("Machines that dream of rivers, and the banks they keep. " * 5)[:200]
    areas = [
        {"name": "Invented rivers", "description": long_, "weight": 1.0},
        {"name": CUT, "description": "", "weight": 1.0},
    ]
    local = tmp_path / "local"
    local.mkdir()
    file = local / "interest-areas.json"
    file.write_text(json.dumps({"version": 1, "areas": areas, "not_interested": []}))
    root = Path(url2pathname(urlsplit(site).path)).parent
    srv = make_server(
        root,
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
        weights_path=file,
    )
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = context.new_page()
        said = [{**areas[0], "said": "Invented rivers"}, {**areas[1], "said": WHOLE}]
        me = {"token": "t", "areas": {"areas": said, "not_interested": []}}
        page.route("**/api/me", lambda route: route.fulfill(json=me))
        page.goto(url + "#settings")
        cell = page.locator("#panel-settings tr[data-key^='area:'] td.program")
        page.wait_for_selector("#panel-settings tr[data-key^='area:']")
        page.wait_for_function("(w) => document.body.innerText.includes(w)", arg=WHOLE)
        assert cell.all_inner_texts() == ["Invented rivers", WHOLE]
        assert cell.last.evaluate("(n) => n.scrollWidth <= n.clientWidth")
        # what the file itself cuts at its limit says that it goes on, and is whole once your own
        # words are here (D183)
        about = page.locator("#panel-settings tr[data-key^='area:'] td.dim").first
        assert about.inner_text() == long_.rstrip() + "…"
        me["areas"]["areas"][0]["about"] = long_ + "and where they end"
        page.reload()
        page.wait_for_function("() => document.body.innerText.includes('and where they end')")
        assert about.inner_text() == long_ + "and where they end"
        assert about.evaluate("(n) => n.scrollWidth <= n.clientWidth")
        assert json.loads(file.read_text())["areas"][1]["name"] == CUT  # the stored name stays
    finally:
        context.close()
        srv.shutdown()
        srv.server_close()


# ---- the small ones --------------------------------------------------------------------------------


def edge(page: Any) -> tuple[float, float]:
    """The bottom of the list's box, and how much of the row it cuts shows (0: none is cut)."""
    out = page.evaluate(
        """() => { const v = document.querySelector('#views').getBoundingClientRect();
          const cut = [...document.querySelectorAll('.panel:not([hidden]) tbody tr')].map((r) =>
            r.getBoundingClientRect()).find((r) => r.top < v.bottom - 1 && r.bottom > v.bottom + 1);
          return [v.bottom, cut ? v.bottom - cut.top : 0]; }"""
    )
    return out[0], out[1]


@pytest.mark.parametrize(("width", "height"), [(1280, 800), (1440, 900), (1920, 1080), (1440, 517)])
def test_the_last_row_is_whole_after_a_jump_to_a_heading(
    opened: Go, width: int, height: int
) -> None:
    page = opened("#research", width=width, height=height)
    for key in ["Alt+ArrowDown"] * 6 + ["Alt+ArrowUp"] * 3 + ["ArrowDown", "x", "Meta+z"]:
        press(page, key)
        page.evaluate(
            "() => new Promise((d) => requestAnimationFrame(() => requestAnimationFrame(d)))"
        )
        assert edge(page)[1] == 0, key


def test_a_lab_opened_on_the_last_row_shows_its_people(opened: Go) -> None:
    page = opened("#research", height=600)
    last = page.evaluate(
        """() => { const v = document.querySelector('#views').getBoundingClientRect();
          return [...document.querySelectorAll('#panel-people tr.labrow')].filter((r) =>
            r.getBoundingClientRect().bottom <= v.bottom + 1).pop().dataset.key; }"""
    )
    page.click(f"#panel-people tr[data-key='{last}'] td.relevance")
    press(page, "ArrowLeft", "Enter")  # item 21: Enter on its name opens it
    seen = page.evaluate(
        """() => { const v = document.querySelector('#views').getBoundingClientRect();
          const inView = (r) => { const b = r.getBoundingClientRect(); return b.bottom <= v.bottom + 1 && b.top >= v.top; };
          const row = document.querySelector('#panel-people tr.sel'), kids = [];
          for (let r = row.nextElementSibling; r && r.matches('.lab-child, .lab-empty'); r = r.nextElementSibling) kids.push(r);
          return [kids.length > 0, inView(row), kids.every(inView)]; }"""
    )
    assert seen == [True, True, True]


def test_D182_esc_leaves_see_starred_on_research_too(opened: Go) -> None:
    page = opened("#research")
    press(page, "g", "p")
    on = "document.querySelector('#see [aria-pressed=true]').innerText"
    assert "starred" in page.evaluate(on)
    press(page, "Escape")
    assert "people" in page.evaluate(on)  # what you were seeing before
    assert page.evaluate("Boolean(document.activeElement.closest('#panel-people'))")


@pytest.mark.parametrize("hash_", ["#research", "#applications"])
def test_the_three_dots_are_a_24px_target_with_the_ring_around_them(opened: Go, hash_: str) -> None:
    page = opened(hash_)
    box = page.locator("#more").bounding_box()
    assert box["width"] >= 24 and box["height"] >= 24
    room = page.evaluate(
        """() => { const n = document.querySelector('#more'), r = document.createRange();
          r.selectNodeContents(n); const a = n.getBoundingClientRect(), b = r.getBoundingClientRect();
          return Math.min(b.left - a.left, a.right - b.right); }"""
    )
    assert room >= 4  # 2px of ring, 2px of air
