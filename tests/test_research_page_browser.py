"""The Research page (DESIGN.md 55) in headless Chromium, on the invented world of
``research_fixture``: labs and people together, by field. Tests name the ledger entry they guard.
"""

import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import research_fixture as F
from site_fixtures import CLOCK
from test_jump_labs_browser import jump
from test_redesign_browser import CONTRAST, LAST
from v6_helpers import Loaded, details, launch, open_url, press, ready

pytestmark = pytest.mark.browser

L, P = F.LABS, F.PEOPLE
UI_KEY = "atelier.ui.v1"
STATE_KEY = "atelier.status.v2"
PANEL = "#panel-people"
SEES = ("labs", "people", "everything")
PROGRAMS = [x["id"] for x in F.payload()["labs"] if x["program"]]  # a center, a collaboration
GROUPS = ("field", "org", "dept", "none")

# every row as a reader meets it: its key, kind, the heading and the band it stands under
ROWS = """(panel) => { const out = []; let group = '', band = false, starred = false, sub = false;
  for (const tr of document.querySelectorAll(panel + ' .grid tbody tr')) {
    const c = tr.classList, name = tr.querySelector('.grp-name');
    if (c.contains('grp-starred')) { starred = true; }
    else if (c.contains('band')) { band = true; group = ''; sub = false; starred = false; }
    else if (c.contains('grp')) { group = name.textContent; sub = false; starred = false; }
    else if (c.contains('sub')) sub = true;
    else if (c.contains('fold-row') || c.contains('gather')) starred = false;
    out.push({key: tr.dataset.key || '', id: tr.dataset.parent || tr.dataset.key || '',
      cls: tr.className, group, band, starred: starred || c.contains('starred-copy'), sub,
      lab: c.contains('labrow'), row: c.contains('prow'), child: c.contains('lab-child'),
      name: (tr.querySelector('td.name') || {}).innerText || '',
      x: (tr.querySelector('td.star') || {}).textContent || '',
      text: (name ? name.innerText + ' ' + tr.querySelector('.grp-n').innerText
                  : tr.innerText).replace(/\\s+/g, ' ').trim()}); }
  return out; }"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("research") / "site").as_uri()


@pytest.fixture
def opened(browser: Any, site: str) -> Iterator[Any]:
    """Opens the page (as often as a test likes) and checks for errors at the end."""
    held: list[Loaded] = []

    def go(url: str = "", state: Any = None, ui: Any = None, base: str = site, **kw: Any) -> Any:
        init = (
            f"if (!localStorage.getItem('{UI_KEY}')) "
            f"localStorage.setItem('{UI_KEY}', {json.dumps(json.dumps(ui))});"
            if ui is not None
            else None
        )
        o = open_url(browser, base + url, state=state, init=init, **kw)
        ready(o.page)
        held.append(o)
        return o.page

    yield go
    for o in held:
        assert o.errors == []
        o.context.close()


def rows(page: Any, panel: str = PANEL) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = page.evaluate(ROWS, panel)
    return out


def listed(page: Any, panel: str = PANEL) -> list[dict[str, Any]]:
    """The records of the complete table: no copies, no opened people, no "also" lines."""
    return [
        r
        for r in rows(page, panel)
        if r["row"] and not r["starred"] and not r["child"] and not r["key"].startswith("also:")
    ]


def see(page: Any) -> str:
    out: str = page.get_attribute("#see [aria-pressed=true]", "data-see")
    return out


def look(page: Any, want: str) -> None:
    page.click(f"#see [data-see={want}]")
    assert see(page) == want


def at(page: Any) -> str:
    out: str = page.evaluate("document.querySelector('.panel:not([hidden]) tr.sel').dataset.key")
    return out


def stand(page: Any, key: str) -> None:
    """Put the cursor on a row by a click on its fit cell (which opens nothing)."""
    page.click(f".panel:not([hidden]) tr[data-key='{key}'] td.relevance")
    assert at(page) == key


def later(page: Any, minutes: int) -> None:
    """The page's clock stands still: this many minutes past the start, for a press of its own time."""
    page.clock.set_fixed_time(CLOCK + timedelta(minutes=minutes))


def saved(page: Any) -> dict[str, Any]:
    raw = page.evaluate(f"localStorage.getItem('{STATE_KEY}')")
    out: dict[str, Any] = json.loads(raw or "{}").get("items", {})
    return out


def group_by(page: Any, by: str) -> None:
    page.click("#group")
    page.click(f"#menu [data-value='group:{by}']")


def names(rs: list[dict[str, Any]]) -> list[str]:
    return [r["name"].replace("▸", "").replace("▾", "").strip() for r in rs]


# ---- what it is and how it opens ----------------------------------------------------------------


def test_d014_labs_and_people_share_one_page_called_research(opened: Any) -> None:
    page = opened()
    assert page.inner_text("#tab-people .tab-name") == "Research"
    assert page.inner_text("#count-people") == ""  # the number stands on the tab row, once
    assert page.evaluate("location.hash") == "#research"
    assert page.evaluate(
        "[...document.querySelectorAll('.subtab')].filter((b) => !b.hidden)"
        ".map((b) => b.firstChild.textContent)"
    ) == ["All", "Starred", "Email list"]


def test_it_opens_on_labs_and_the_choice_is_always_in_view(opened: Any) -> None:
    """Ledger D003 and D015."""
    page = opened(state=F.state())
    assert see(page) == "labs"
    text = page.inner_text("#see").replace("\n", " ")
    assert text.split() == ["see", "labs", "23", "people", "55", "everything", "starred"] or (
        text.split()[:3] == ["see", "labs", "23"]
    )
    assert all(r["lab"] for r in listed(page))
    look(page, "people")
    press(page, "3")
    press(page, "1")
    assert see(page) == "people"  # held while you move between pages
    page.reload()
    ready(page)
    assert see(page) == "labs"  # and labs again the next time


def test_g_steps_through_and_p_shows_the_starred(opened: Any) -> None:
    """The word "see starred" stands on the page; the same key p on both pages."""
    page = opened(state=F.state())
    seen = []
    for key in ("g", "g", "g", "G", "p", "p"):
        press(page, key)
        seen.append(see(page))
    assert seen == ["people", "everything", "labs", "everything", "starred", "everything"]
    press(page, "p")
    assert [r["key"][:5] for r in rows(page) if r["row"]] == ["star:"] * 4
    assert not any(r["group"] or r["band"] for r in rows(page))


# ---- D001, D002, D003: labs ---------------------------------------------------------------------


def test_d001_a_lab_stands_for_its_leader_and_opens_to_its_people(opened: Any) -> None:
    page = opened()
    look(page, "everything")
    ids = [r["id"] for r in listed(page)]
    assert L["one_leader"] in ids and P["solo"] not in ids  # one leader is enough for a lab row
    row = next(r for r in listed(page) if r["id"] == L["one_leader"])
    assert "Wren Halloway" in row["text"]
    stand(page, L["one_leader"])
    press(page, "ArrowLeft", "Enter")  # item 21: Enter on its name opens it; it was →
    kids = [r for r in rows(page) if r["child"]]
    assert [k["key"] for k in kids][:2] == [
        f"in:{L['one_leader']}:{P['solo']}",
        f"in:{L['one_leader']}:{P['member']}",
    ]
    # item 23: what each is in the lab stands in the lead's column
    said = page.locator(f"{PANEL} tr.lab-child").evaluate_all(
        "(rs) => rs.map((r) => r.querySelector('.name').innerText + ' '"
        " + r.querySelector('.dept').innerText).join(' | ')"
    )
    assert "Wren Halloway leads" in said and "Tamsin Orrell member" in said
    assert "Nils Example member" in said and "Percival Stroud alum" in said
    press(page, "ArrowLeft", "ArrowRight")  # item 21: ← and → only move; ← folded it
    assert [r for r in rows(page) if r["child"]] == kids and at(page) == L["one_leader"]
    press(page, "Enter")
    assert not [r for r in rows(page) if r["child"]] and at(page) == L["one_leader"]


def test_d002_a_lab_is_told_from_a_person_without_opening(opened: Any) -> None:
    page = opened()
    look(page, "everything")
    words = page.evaluate(
        "AtlrResearch.kit && ['lab','group','center','studio','team',"
        "'collaboration','program','institute','facility','project']"
    )
    for r in listed(page):
        assert ("▸" in r["name"]) == r["lab"], r
        if r["lab"]:
            assert any(w in r["name"].lower() for w in words), r["name"]


def test_d003_labs_come_first_in_every_group(opened: Any) -> None:
    page = opened(ui={"perGroup": "all"})
    look(page, "everything")
    for by in ("field", "org", "dept"):
        group_by(page, by)
        seen_person: set[tuple[str, bool]] = set()
        for r in listed(page):
            place = (r["group"], r["band"])
            if r["lab"]:
                assert place not in seen_person, (by, r)
            else:
                seen_person.add(place)
        assert seen_person


def test_d004_the_row_says_the_labs_own_words(opened: Any) -> None:
    page = opened()
    row = next(r for r in listed(page) if r["id"] == L["studio"])
    assert "Printing machines that draw what they hear." in row["text"]


def test_see_labs_shows_every_lab(opened: Any) -> None:
    """Ledger D005, D013: a fold is a lab you can miss."""
    page = opened()
    assert sorted(r["id"] for r in listed(page)) == sorted(L.values())
    assert names(listed(page)).count("Tarwyk Lab") == 2  # two labs of one name


# ---- D012, D016, D018: groups -------------------------------------------------------------------


def test_d016_rows_are_grouped_by_field_in_a_fixed_order(opened: Any) -> None:
    page = opened()
    heads = [r["group"] for r in rows(page) if "grp" in r["cls"].split() and not r["band"]]
    order = [f["name"] for f in F.payload()["fields"]]
    assert heads == [n for n in order if n in heads] and heads[0] == "AI and machine learning"
    line = next(r["text"] for r in rows(page) if "gather" in r["cls"])
    assert line.startswith("No lab listed yet") and "Education" in line
    assert not set(heads) & {"Education and social work", "Philosophy and religion"}
    ai = next(r["text"] for r in rows(page) if r["group"] == heads[0])
    assert ai == "AI and machine learning 2 labs · 2 more at TTIC, below"


def test_d012_outside_is_always_apart(opened: Any) -> None:
    data = F.payload()
    org = {i["id"]: i.get("org") for i in data["items"] + data["labs"]}
    page = opened(ui={"perGroup": "all"})
    for by in GROUPS:
        group_by(page, by)
        for what in SEES:
            look(page, what)
            for r in listed(page):
                assert r["band"] == (org[r["id"]] != "UChicago"), (by, r)
            bands = [r["group"] for r in rows(page) if "grp" in r["cls"].split() and r["band"]]
            assert bands == ["TTIC", "Argonne", "Fermilab", "MBL"], (by, what)


@pytest.mark.parametrize("what", SEES)
def test_everything_adds_up(opened: Any, what: str) -> None:
    """Ledger D013: every record has one home row, or stands in a lab or a named fold."""
    want = set()
    if what != "people":
        want |= set(L.values())
    if what != "labs":
        want |= set(P.values())
    if what == "everything":
        want -= {p for lab in F.payload()["labs"] for p in lab["leaders"]}
    page = opened(ui={"perGroup": "all"})
    if what != "labs":
        look(page, what)
        for key in ("outside", "unconfirmed", "nosignal"):
            page.click(f"{PANEL} tr[data-key='fold:{key}'] td")
    for by in GROUPS:
        group_by(page, by)
        for col in ("name", "ug", "recent", "relevance"):
            page.click("#sort")
            page.click(f"#menu [data-value='{col}']")
            ids = [r["id"] for r in listed(page)]
            assert len(ids) == len(set(ids)) and set(ids) == want, (by, col)


def test_someone_with_two_posts_is_listed_once_above_the_line(opened: Any) -> None:
    page = opened(ui={"perGroup": "all"}, width=1920)
    look(page, "people")
    mine = [r for r in listed(page) if r["id"] == P["joint"]]
    assert len(mine) == 1 and not mine[0]["band"] and "TTIC" in mine[0]["text"]
    only = next(r for r in listed(page) if r["id"] == P["joint_only"])
    assert not only["band"] and "joint, Argonne" in only["text"]


def test_d044_who_is_not_current_stands_at_the_end(opened: Any) -> None:
    page = opened()
    look(page, "people")
    for by in GROUPS:
        group_by(page, by)
        all_rows = rows(page)
        last = max(i for i, r in enumerate(all_rows) if r["row"])
        folds = [r["key"] for r in all_rows[last + 1 :] if r["key"].startswith("fold:")]
        ends = ["fold:unconfirmed", "fold:outside", "fold:nosignal"]
        assert [k for k in folds if k.count(":") == 1] == ends, by
    said = [r["text"] for r in all_rows if r["key"] in folds]
    assert any("no UChicago post confirmed (2)" in t for t in said)
    # opened, a person seen on a list only says which page named them (D045)
    page.click(f"{PANEL} tr[data-key='fold:unconfirmed'] td")
    row = next(r for r in rows(page) if r["key"] == P["listed"])
    assert "fellows.example.edu" in row["text"]


def test_d018_the_sort_works_on_labs_too(opened: Any) -> None:
    page = opened(ui={"group": {"all": "none", "starred": "none"}})
    home = [r for r in listed(page) if not r["band"] and r["key"] not in PROGRAMS]
    fits = [int(page.inner_text(f"{PANEL} tr[data-key='{r['key']}'] td.relevance") or 0)
            for r in home]  # fmt: skip
    assert fits == sorted(fits, reverse=True) and fits[0] == 5
    page.click(f"{PANEL} th[data-col=name]")
    got = names([r for r in listed(page) if not r["band"] and r["key"] not in PROGRAMS])
    assert got == sorted(got, key=str.lower)
    page.click("#sort")
    page.click("#menu [data-value=recent]")
    first = next(r for r in listed(page))
    assert first["id"] == L["one_leader"] and "Nov 2026" in first["text"]
    group_by(page, "field")
    assert "Nov 2026 · A paper on arguing" in next(r for r in listed(page))["text"]
    page.reload()
    ready(page)
    assert "recent" in page.inner_text("#sort")  # kept


def test_d042_ease_never_ranks(opened: Any) -> None:
    """Two labs of one fit: the one that takes undergraduates is not lifted."""
    page = opened(ui={"group": {"all": "none", "starred": "none"}, "resort": "name"})
    page.click(f"{PANEL} th[data-col=dept]")
    data = F.payload()
    fit = {i["id"]: (i["evidence"] or {}).get("fit") or 0 for i in data["items"] if "org" in i}
    by_dept: dict[str, list[int]] = {}
    for r in [r for r in listed(page) if not r["band"]]:
        lab = next(x for x in data["labs"] if x["id"] == r["id"])
        key = (lab["units"] or [""])[0]
        by_dept.setdefault(key, []).append(max([fit[p] for p in lab["leaders"]] or [0]))
    assert by_dept["Neurobiology"] == sorted(by_dept["Neurobiology"], reverse=True)


# ---- folds and headings -------------------------------------------------------------------------


def test_everything_shows_five_then_says_how_many_more(opened: Any) -> None:
    page = opened()
    look(page, "everything")
    ai = [r for r in rows(page) if r["group"] == "AI and machine learning"]
    text = [r["text"] for r in ai if not r["row"]]
    assert text[0].startswith("AI and machine learning 2 labs")
    assert "8 people with no lab of their own listed" in text
    assert "▸ 3 more people" in text
    assert "▸ 1 lab and 1 person listed under other fields also work on AI" in text or any(
        "listed under other fields also work on AI" in t for t in text
    )
    page.click(f"{PANEL} tr[data-key='fold:field:ai:people'] td")
    again = [r for r in rows(page) if r["group"] == "AI and machine learning" and r["row"]]
    assert len([r for r in again if not r["lab"]]) == 8
    assert at(page) == "fold:field:ai:people"


def test_a_heading_opens_and_closes_by_arrows(opened: Any) -> None:
    page = opened()
    look(page, "everything")
    head = "g:field:neuro"
    page.click(f"{PANEL} tr[data-key='{head}'] .grp-name")

    def count() -> int:
        return len([r for r in listed(page) if r["group"].startswith("Neuro")])

    assert count() == 0  # a click closes it, as Enter does
    press(page, "ArrowRight")
    assert count() == 5
    press(page, "ArrowRight")
    assert count() == 6
    press(page, "ArrowLeft")
    press(page, "ArrowLeft")
    assert count() == 0 and at(page) == head
    page.reload()
    ready(page)
    assert "▸" in next(r["text"] for r in rows(page) if r["key"] == head)  # stays closed


def test_other_fields_are_said_in_a_sentence_and_open_with_their_own_field(opened: Any) -> None:
    page = opened()
    fold = f"{PANEL} tr[data-key='fold:field:ai:also'] td"
    said = page.inner_text(fold).replace("\n", " ")
    assert said == "▸ 1 lab listed under another field also works on AI"
    page.click(fold)
    row = next(r for r in rows(page) if r["key"].startswith("also:ai:"))
    assert row["id"] == L["neuro_1"] and "Neuro" in row["text"]


def test_option_arrows_go_from_heading_to_heading(opened: Any) -> None:
    page = opened()
    press(page, "Alt+ArrowDown")
    first = at(page)
    press(page, "Alt+ArrowDown")
    assert first.startswith("g:field:") and at(page).startswith("g:field:") and at(page) != first
    # at the top, so that what stands under it is in view
    tops = """() => [document.querySelector('tr.sel').getBoundingClientRect().top,
      document.querySelector('.panel:not([hidden]) thead th').getBoundingClientRect().bottom]"""
    heading, header = page.evaluate(tops)
    assert abs(heading - header) < 2
    press(page, "Alt+ArrowUp")
    assert at(page) == first


# ---- filters and search -------------------------------------------------------------------------


def test_d013_no_filter_is_on_at_the_start(opened: Any) -> None:
    """Ledger D013, D053, D094: somebody whose work has nothing to do with AI is there."""
    page = opened()
    assert page.inner_text("#tb-count") == "nothing filtered out"
    assert page.inner_text("#ai-role") == "AI: any ▾"
    assert page.inner_text("#field") == "field: any ▾"
    look(page, "people")
    assert P["chem"] in [r["id"] for r in listed(page)]
    press(page, "a")
    page.click("#menu [data-value=builds]")
    left = page.inner_text("#tb-count")
    assert left.endswith("left out by AI · esc clears") and int(left.split()[0]) > 10
    press(page, "Escape", "Escape")  # out of the toolbar, then the filter goes
    assert page.inner_text("#tb-count") == "nothing filtered out"


def test_one_field_shows_what_elsewhere_touches_on_it(opened: Any) -> None:
    page = opened()
    press(page, "f")
    options = page.evaluate("[...document.querySelectorAll('#menu .opt')].map((o) => o.innerText)")
    assert len(options) == 19 and options[0].split()[-1] == "23"
    page.click("#menu [data-value=film]")
    got = rows(page)
    assert any(r["key"].startswith("also:") for r in got) is False
    assert "No lab listed yet" in " ".join(r["text"] for r in got)
    press(page, "f")
    page.click("#menu [data-value=soc]")
    got = rows(page)
    assert [r["id"] for r in got if r["key"].startswith("also:soc:")] == [L["one_leader"]]
    assert page.inner_text("#field") == "field: Society ▾"


def test_a_search_under_labs_never_hides_a_person(opened: Any) -> None:
    """The user opened the page on labs only; that must not make anyone seem missing."""
    page = opened()
    page.fill("#search", "ashdown")  # nobody's lab
    assert listed(page) == []
    line = next(r["text"] for r in rows(page) if r["key"] == "fold:people-too")
    assert line == "▸ 1 person with no lab also matches · g shows them"
    page.click(f"{PANEL} tr[data-key='fold:people-too'] td")  # Enter does the same
    assert see(page) == "people"
    assert [r["id"] for r in listed(page)] == [P["nolab"]]
    look(page, "labs")
    page.fill("#search", "halloway")  # a leader
    assert [r["id"] for r in listed(page)] == [L["one_leader"]]
    page.fill("#search", "nils example")  # a member atlr has no record of
    assert [r["id"] for r in listed(page)] == [L["one_leader"]]
    assert [r for r in rows(page) if r["child"] and "Nils" in r["name"]]  # opened, to show why


def test_a_search_lists_what_a_filter_leaves_out(opened: Any) -> None:
    """DESIGN 50: a name is never hidden behind a filter."""
    page = opened(ui={"ai": "builds"})
    look(page, "people")
    page.fill("#search", "kestrel")
    got = rows(page)
    assert any("left out by" in r["text"] for r in got)
    assert P["chem"] in [r["id"] for r in got if r["row"]]


# ---- the Starred section ------------------------------------------------------------------------


def test_d038_starred_is_a_section_and_the_table_keeps_its_order(opened: Any) -> None:
    """A small section on top, then the complete table, which still holds the
    starred rows and is sorted by relevance."""
    page = opened(state=F.state())
    got = rows(page)
    top = [r for r in got if r["starred"] and r["row"]]
    # DESIGN 60, turned round: a star on a professor showed their labs. It shows the professor, with
    # the lab named in the row; a star on a lab shows the lab
    assert [r["id"] for r in top] == [P["nolab"], P["solo"], P["member"], P["duo_b"]]
    assert "Lantern Language Lab" in top[1]["text"] and not any(r["lab"] for r in top)
    assert all(r["key"].startswith("star:") for r in top)
    assert got[0]["text"] == "Starred 4" or got[0]["text"].startswith("Starred")
    assert sorted(r["id"] for r in listed(page)) == sorted(L.values())  # still in the table
    neuro = [r["id"] for r in listed(page) if r["group"].startswith("Neuro")]
    stand(page, L["neuro_3"])
    before = page.evaluate("document.querySelector('tr.sel').getBoundingClientRect().top")
    press(page, "x")
    after = page.evaluate("document.querySelector('tr.sel').getBoundingClientRect().top")
    assert [r["id"] for r in listed(page) if r["group"].startswith("Neuro")] == neuro
    assert at(page) == L["neuro_3"] and abs(before - after) < 1
    assert f"star:{L['neuro_3']}" in [r["key"] for r in rows(page)]


def test_a_star_on_a_lab_shows_the_lab_and_on_a_professor_the_professor(opened: Any) -> None:
    """DESIGN 60: starring one professor put two labs of theirs in the section instead of them."""
    both = P["both"]  # leads two
    page = opened(state={"version": 2, "items": {both: {"star": True}}, "manual": []})
    top = [r for r in rows(page) if r["starred"] and r["row"]]
    assert [r["id"] for r in top] == [both]
    # a lab still shows that its leader is starred, in its own place
    row = next(r for r in listed(page) if r["key"] == L["first_of_two"])
    assert row["x"] == "x"
    press(page, "p")
    assert [r["id"] for r in rows(page) if r["row"]] == [both]
    press(page, "p")
    # x on a lab: the lab, not a second row for the leader it stars with it
    stand(page, L["neuro_1"])
    press(page, "x")
    top = [r["id"] for r in rows(page) if r["starred"] and r["row"]]
    assert set(top) == {both, L["neuro_1"]}
    assert saved(page)[P["n1"]]["star"] is True


def test_d011_x_on_a_lab_twice_leaves_its_professors_own_star(opened: Any) -> None:
    """Addendum 11: x on a professor, x on their lab, x on the lab again took both stars off."""
    page = opened(state={"version": 2, "items": {}, "manual": []})

    def top() -> list[str]:
        return [r["id"] for r in rows(page) if r["starred"] and r["row"]]

    look(page, "people")
    stand(page, P["n1"])
    press(page, "x")
    mine = saved(page)[P["n1"]]
    look(page, "labs")
    stand(page, L["neuro_1"])
    # the lab shows the star of its professor: off, and on again as its own
    for on, listed_there in ((False, [P["n1"]]), (True, [L["neuro_1"], P["n1"]])):
        later(page, 1 + on)
        press(page, "x")
        assert saved(page)[L["neuro_1"]].get("star", False) is on
        assert saved(page)[P["n1"]] == mine and sorted(top()) == sorted(listed_there)
    press(page, "x")
    assert saved(page)[P["n1"]] == mine and top() == [P["n1"]]


def test_a_professor_goes_with_the_last_star_of_their_two_labs(opened: Any) -> None:
    """Starred by x on one lab, then x on the other: they stand in the row of the lab that is left, and
    their star goes with it."""
    page = opened(state={"version": 2, "items": {}, "manual": []})
    # the second one shows the star of its professor already: off with that, on with its own
    order = ("first_of_two", "second_of_two", "second_of_two", "first_of_two")
    for minutes, lab in enumerate(order):
        stand(page, L[lab])
        later(page, minutes)
        press(page, "x")
    assert [r["id"] for r in rows(page) if r["starred"] and r["row"]] == [L["second_of_two"]]
    assert saved(page)[P["both"]]["star"] is True
    stand(page, L["second_of_two"])
    press(page, "x")
    assert not any(r.get("star") for r in saved(page).values())


def test_labs_means_labs_and_groups(opened: Any) -> None:
    """DESIGN 60: centers, programs and journals follow the labs of a field under a quiet heading, and
    the number beside "labs" counts labs only. Nothing is dropped, and no name gains a word."""
    page = opened()
    got = rows(page)
    eng = [r for r in got if r["group"].startswith("Engineering") and (r["row"] or r["sub"])]
    at_heading = next(i for i, r in enumerate(eng) if "centers and programs · 1" in r["text"])
    assert [r["key"] for r in eng[:at_heading]] == [L["quantum"]]
    assert [r["key"] for r in eng[at_heading + 1 :] if r["row"]] == [L["second_of_two"]]
    assert {r["key"] for r in listed(page)} == set(L.values())
    assert set(PROGRAMS) == {L["second_of_two"], L["fermi"]}
    look(page, "everything")
    assert any("1 lab" in r["text"] for r in rows(page) if r["key"] == "g:field:eng")


def test_what_a_record_is_stands_beside_its_name(browser: Any, tmp_path: Any) -> None:
    data = F.payload()
    lab = next(x for x in data["labs"] if x["id"] == L["chem"])
    lab.update(name="Word & Coast", short="Word & Coast", kind="journal", program=True)
    o = open_url(browser, F.write_research(tmp_path / "site", data).as_uri())
    ready(o.page)
    cell = o.page.locator(f"{PANEL} tr[data-key='{lab['id']}'] td.name")
    assert cell.inner_text().replace("▸", "").split() == ["Word", "&", "Coast", "journal"]
    assert cell.locator(".role").inner_text() == "journal"
    o.context.close()


def test_somebody_on_leave_says_so(opened: Any) -> None:
    """DESIGN 60: in the row of a professor, in the row of the lab they lead alone, and in both panels;
    after its last day nobody says it any more."""
    page = opened()
    row = page.locator(f"{PANEL} tr[data-key='{L['studio']}']")
    assert row.locator("td.dept").inner_text().split("\n") == [
        "Oriel Fenwick",
        "on leave 2026-27",
    ]
    row.locator("td.research").click()  # item 27: its name opens it down
    assert "Oriel Fenwick (on leave 2026-27)" in page.inner_text("#detail .d-lead")
    press(page, "Escape")
    look(page, "people")
    group_by(page, "none")
    who = page.locator(f"{PANEL} tr[data-key='{P['econ']}']")
    assert "on leave 2026-27" in who.locator("td.dept").inner_text()
    who.locator("td.name").click()
    assert "on leave 2026-27" in page.inner_text("#detail .d-sub")
    page.clock.set_fixed_time("2027-07-02T15:00:00Z")
    page.reload()
    ready(page)
    assert "on leave" not in page.inner_text(PANEL)


def test_d082_starring_says_nothing(opened: Any) -> None:
    page = opened()
    stand(page, L["neuro_3"])
    for _ in range(2):
        press(page, "x")
        assert page.inner_text("#msg") == ""


def test_the_starred_tab_lists_all_of_them_and_counts_a_lab_once(opened: Any) -> None:
    """Ledger D190: the tab stays. It opens on everything you starred, so no star seems lost."""
    page = opened(state=F.state())
    assert page.inner_text("#subtab-starred .subtab-n") == "4"
    press(page, "}")
    ids = [r["id"] for r in listed(page, "#panel-starred")]
    assert set(ids[:2]) == {P["solo"], P["nolab"]}  # the fives, then the four and the three
    assert ids[2:] == [P["member"], P["duo_b"]]
    assert see(page) == "everything"
    press(page, "}")
    assert see(page) == "people"  # you email a person: the list stays people only (item 26: said)


# ---- B3: a lab's own star, note, status ----------------------------------------------------------


def test_d011_x_and_d_act_on_the_lab_and_its_leaders(opened: Any) -> None:
    page = opened()
    stand(page, L["one_leader"])
    press(page, "x")
    marks = saved(page)
    assert {k for k, r in marks.items() if r.get("star")} == {L["one_leader"], P["solo"]}
    press(page, "Meta+z")
    assert not any(r.get("star") for r in saved(page).values())  # one step
    stand(page, L["one_leader"])
    press(page, "d")
    assert L["one_leader"] not in [r["id"] for r in listed(page)]
    fold = next(r["text"] for r in rows(page) if r["key"] == "fold:notdoing")
    assert "Not doing (1)" in fold
    assert {k for k, r in saved(page).items() if r.get("nfm")} == {L["one_leader"], P["solo"]}


def test_n_writes_the_labs_own_note(opened: Any) -> None:
    page = opened()
    stand(page, L["two_leaders"])
    press(page, "n")
    page.keyboard.type("yes, email after finals")
    press(page, "Enter")
    assert saved(page)[L["two_leaders"]]["note"] == "yes, email after finals"
    assert at(page) == L["two_leaders"]
    page.fill("#search", "after finals")
    assert [r["id"] for r in listed(page)] == [L["two_leaders"]]


def test_s_and_r_on_a_lab_go_to_its_one_leader(opened: Any) -> None:
    page = opened()
    stand(page, L["one_leader"])
    press(page, "s")
    assert saved(page)[P["solo"]]["level"] == "interested" and L["one_leader"] not in saved(page)
    assert "Wren Halloway" in page.inner_text("#msg")
    press(page, "r")
    assert "Wren Halloway" in page.get_attribute("#rate-box", "aria-label")
    press(page, "3")
    press(page, "Escape")
    assert saved(page)[P["solo"]]["mine_fit"] == 3
    stand(page, L["two_leaders"])
    press(page, "s")  # two leaders: it opens and says to choose
    assert [r for r in rows(page) if r["child"]] and "choose" in page.inner_text("#msg")
    assert P["duo_a"] not in saved(page)
    stand(page, L["no_leader"])
    press(page, "s")
    assert "no leader" in page.inner_text("#msg").lower()


def test_marks_under_a_labs_old_id_follow_it(opened: Any) -> None:
    old = next(lab for lab in F.payload()["labs"] if lab["id"] == L["renamed"])["former_ids"][0]
    page = opened(state={"version": 2, "items": {old: {"star": True}}, "manual": []})
    assert [r["id"] for r in rows(page) if r["starred"] and r["row"]] == [L["renamed"]]


def test_follow_ups_due_lists_people_and_esc_goes_back(opened: Any) -> None:
    """The emailed leader is a person to write to again, so the list shows people while it is on."""
    page = opened(state=F.state())
    page.click(".due-btn")
    assert see(page) == "people" and [r["id"] for r in rows(page) if r["row"]] == [P["solo"]]
    press(page, "Escape")
    if page.query_selector(".due-btn.on"):
        press(page, "Escape")
    assert see(page) == "labs" and len(listed(page)) == len(L)


def test_a_status_and_every_unit_can_be_read(opened: Any) -> None:
    """DESIGN 46, 50: the status words are never cut, and stay at 1280."""
    for width in (1280, 1440, 1920):
        page = opened(state=F.state(), width=width)
        cell = page.locator(f"{PANEL} tr[data-key='{L['one_leader']}'] td.status")
        assert cell.inner_text() == "↩ follow up"
        assert cell.evaluate("(td) => td.scrollWidth <= td.clientWidth")
    lead = page.get_attribute(f"{PANEL} tr[data-key='{L['two_leaders']}'] td.dept", "aria-label")
    assert lead == "led by Ilse Varnhagen, Tobiah Quist · CS, Stats"


def test_a_chosen_range_copies_records_and_not_headings(opened: Any) -> None:
    """Ledger D085."""
    page = opened()
    stand(page, L["two_leaders"])
    for _ in range(4):  # over the "also" line and the next heading to two labs
        press(page, "Shift+ArrowDown")
    press(page, "Meta+c")
    copied = page.evaluate("window.__copied")[-1].split("\n")
    assert len(copied) == 3 and copied[0].startswith("Harbor Vision Group — Ilse Varnhagen")


# ---- what was saved before -----------------------------------------------------------------------


def test_the_old_choices_and_marks_carry_over(opened: Any) -> None:
    ui = {"labs": True, "pin": False, "field": "Biology/Medicine", "ai": "builds",
          "density": "compact", "theme": "dark", "open": ["suggest"]}  # fmt: skip
    page = opened(state=F.state(), ui=ui)
    assert page.inner_text("#ai-role") == "AI: Builds ▾" or "Builds" in page.inner_text("#ai-role")
    assert "Biology" in page.inner_text("#field")
    press(page, "Escape")
    kept = json.loads(page.evaluate(f"localStorage.getItem('{UI_KEY}')"))
    assert kept["density"] == "compact" and kept["theme"] == "dark" and "suggest" in kept["open"]
    assert not {"labs", "pin", "field", "ai", "fields"} & set(kept)
    marks = saved(page)
    assert marks[P["solo"]]["level"] == "emailed" and marks[P["member"]]["note"]
    assert marks[P["more07"]]["nfm"]


@pytest.mark.parametrize(
    ("link", "seen"),
    [("#people", "people"), ("?view=people", "people"), ("#research", "labs"), ("", "labs")],
)
def test_old_links_land(opened: Any, link: str, seen: str) -> None:
    page = opened(link)
    assert see(page) == seen and page.is_visible(PANEL)


def test_a_link_to_a_record_lands_on_its_row(opened: Any) -> None:
    from urllib.parse import quote

    for rec, key, seen in (
        (P["nolab"], P["nolab"], "people"),
        (P["solo"], f"in:{L['one_leader']}:{P['solo']}", "labs"),
        (L["ttic"], L["ttic"], "labs"),
        (P["retired"], P["retired"], "people"),
    ):
        page = opened("#item=" + quote(rec, safe=""))
        assert (at(page), see(page)) == (key, seen)
    page = opened()
    press(page, "Meta+k")
    page.keyboard.type("solheim learning")
    press(page, "Enter")
    assert at(page) == L["ttic"]
    press(page, "Meta+k")
    page.keyboard.type("lll")  # the lab's own letters
    press(page, "Enter")
    assert at(page) == L["one_leader"]


def test_undo_takes_back_what_is_listed_and_how(opened: Any) -> None:
    """Ledger D083."""
    page = opened()
    press(page, "g")
    group_by(page, "dept")
    press(page, "a")
    page.click("#menu [data-value=builds]")
    for _ in range(3):
        press(page, "Meta+z")
    assert see(page) == "labs"
    assert page.inner_text("#group") == "list: by field ▾"
    assert page.inner_text("#ai-role") == "AI: any ▾"


# ---- how it looks -------------------------------------------------------------------------------


def test_d074_a_field_is_a_word_with_no_picture_or_colour(opened: Any) -> None:
    """The user, 2026-12-22, of a picture beside each field and of a coloured box before that: neither.
    A field is plain type: the group heading of every page, its word in a row, a menu and the panel."""
    drawn = """() => [...document.querySelectorAll('.panel svg, #detail svg, #compare svg, #menu svg,'
      + ' #jump svg, .panel img, #detail img')].filter((n) => n.getClientRects().length).length"""
    type_ = """(sel) => { const n = document.querySelector(sel), c = getComputedStyle(n), t = n.parentElement,
      k = getComputedStyle(t.querySelector('.grp-n')); return [c.fontSize, c.fontWeight, c.color,
      k.fontSize, k.fontWeight, k.color, k.marginLeft, t.getBoundingClientRect().height]; }"""
    page = opened(state=F.state(), width=1920, height=1080)
    # a heading that is neither the first of the table nor the one the cursor is near
    field = page.evaluate(type_, f"{PANEL} [data-key='g:field:cs'] .grp-name")
    assert page.evaluate(drawn) == 0
    lefts = page.evaluate(
        """() => { const at = (s) => { const r = document.createRange(), n = document.querySelector(s);
             r.selectNodeContents(n); const w = document.createTreeWalker(n, 4); let t = w.nextNode();
             while (/^[▸▾]?$/.test(t.data)) t = w.nextNode(); r.selectNode(t);
             return Math.round(r.getBoundingClientRect().left); };
             return [at('#panel-people tr[data-key="g:field:cs"] .grp-name'),
                     at('#panel-people tr[data-key="g:field:cs"] + tr td.name')]; }"""
    )
    assert lefts[0] == lefts[1]  # aligned with the names below
    look(page, "everything")
    page.click(f"{PANEL} tr[data-key='fold:field:ai:also'] .stop")
    word = page.locator(f"{PANEL} tr[data-key^='also:ai:'] .field-word").first
    assert (
        word.inner_text() in ("Neuro", "Society") and word.evaluate("(n) => n.children.length") == 0
    )
    group_by(page, "none")
    press(page, "f")
    assert page.evaluate(drawn) == 0
    press(page, "Escape", "Meta+k")
    page.fill("#jump-input", "lantern")
    assert page.evaluate(drawn) == 0
    press(page, "Escape")
    press(page, "3")
    page.wait_for_selector("#panel-deadlines tr.grp")
    other = page.evaluate(type_, "#panel-deadlines tr.grp:not(:first-child) .grp-name")
    assert field == other


LOOK = """() => { const out = {cut: [], small: [], wide: document.documentElement.scrollWidth > innerWidth};
  const over = (n) => n.scrollWidth > n.clientWidth + 1;
  for (const td of document.querySelectorAll('#panel-people .grid td')) {
    const tr = td.parentNode;
    if ((td.matches('.name, .relevance, .ug, .fld, .dept') || !tr.matches('.prow')) && over(td))
      out.cut.push(tr.dataset.key + ' ' + td.className + ' ' + td.innerText); }
  for (const b of document.querySelectorAll('.top button, #tb-count'))
    if (b.getClientRects().length && (over(b) || b.getBoundingClientRect().right > innerWidth))
      out.cut.push('top: ' + b.innerText);
  for (const n of document.querySelectorAll('#panel-people .grid *'))
    if (n.childNodes.length && [...n.childNodes].some((c) => c.nodeType === 3 && c.data.trim()) &&
        parseFloat(getComputedStyle(n).fontSize) < 12 && !n.matches('.mine-mark')) out.small.push(n.className);
  return out; }"""


@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("what", SEES)
def test_d022_d176_no_name_or_lead_is_cut(opened: Any, width: int, what: str, panel: bool) -> None:
    page = opened(state=F.state(), width=width, height=900)
    look(page, what)
    for by in GROUPS:
        if by != "field":
            group_by(page, by)
        if panel and by == "field":
            stand(page, rows(page)[1]["key"])
            details(page)
        got = page.evaluate(LOOK)
        assert got == {"cut": [], "small": [], "wide": False}, (by, got)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_d074_it_reads_and_shows_where_you_are(opened: Any, width: int, scheme: str) -> None:
    """Text at 4.5:1 or better, no row sliced by the footer, and the deep fill on one thing only: a
    cell, a heading's words or a fold's words (ledger D074, D075)."""
    page = opened(state=F.state(), width=width, height=900, color_scheme=scheme)
    fills = """() => { const deep = getComputedStyle(document.body).getPropertyValue('--focus').trim();
      const probe = document.createElement('i'); probe.style.background = deep;
      document.body.append(probe); const want = getComputedStyle(probe).backgroundColor; probe.remove();
      return [...document.querySelectorAll('#panel-people .grid *')]
        .filter((n) => getComputedStyle(n).backgroundColor === want).map((n) => n.className); }"""
    look(page, "everything")
    page.wait_for_function(f"() => ({LAST})().length === 0")  # the foot is fitted a frame later
    for key in (L["one_leader"], "fold:field:ai:also", "g:field:cs"):
        row = page.locator(f"{PANEL} tr[data-key='{key}']")
        page.evaluate("([k]) => document.querySelector(`#panel-people tr[data-key='${k}']`)"
                      ".scrollIntoView({block: 'center'})", [key])  # fmt: skip
        if key.startswith("lab:"):
            stand(page, key)
        else:  # by the keys: a click would open it
            press(page, "Escape")
            page.evaluate("document.querySelector('#panel-people tr.sel .stop').focus()")
            for _ in range(80):
                if at(page) == key:
                    break
                press(page, "ArrowDown")
        assert at(page) == key and len(page.evaluate(fills)) == 1, (key, page.evaluate(fills))
        assert page.evaluate(CONTRAST) == [], key
        assert row.evaluate(
            "(r) => { const b = r.querySelector('.stop').getBoundingClientRect(),"
            " v = document.querySelector('#views').getBoundingClientRect();"
            " return b.top >= v.top + 30 && b.bottom <= v.bottom; }"
        )


def test_five_thousand_rows(browser: Any, tmp_path: Any) -> None:
    """1,000 labs and 5,000 people: a step or another grouping within 150 ms, all of them in one
    list within 500 (three times that here: the test machine shares its processors)."""
    data = F.payload()
    person = next(i for i in data["items"] if i["id"] == P["nolab"])
    lab = next(x for x in data["labs"] if x["id"] == L["neuro_5"])
    fields = [f["id"] for f in data["fields"]]
    data["items"] += [
        {**person, "id": f"p{n:05d}", "title": f"Invented Person {n}", "field_main": fields[n % 18],
         "contact_url": f"https://p{n}.example.edu/", "contact_email": f"p{n}@example.edu"}
        for n in range(5000)
    ]  # fmt: skip
    data["labs"] += [
        {**lab, "id": f"lab:{n:016x}", "name": f"Invented {n} Lab", "short": f"Invented {n} Lab",
         "field_main": fields[n % 18], "leaders": [f"p{n:05d}"], "url": f"https://l{n}.example.edu/"}
        for n in range(1000)
    ]  # fmt: skip
    o = open_url(browser, F.write_research(tmp_path / "big", data).as_uri())
    page = o.page
    ready(page)
    took = page.evaluate(
        """async () => { const t = {}, key = (k) => document.activeElement.dispatchEvent(
             new KeyboardEvent('keydown', {key: k, bubbles: true}));
           const run = (name, f) => { const s = performance.now(); f();
             document.querySelector('.views').getBoundingClientRect(); t[name] = performance.now() - s; };
           run('people', () => key('g')); run('everything', () => key('g'));
           run('none', () => key('b')); run('field', () => key('b'));
           return t; }"""
    )
    assert took["people"] < 450 and took["everything"] < 450 and took["field"] < 450, took
    assert took["none"] < 1500, took
    assert o.errors == []
    o.context.close()


def test_one_long_list_shows_its_first_rows_at_once(browser: Any, tmp_path: Any) -> None:
    """The first rows of a list of 1,200 stand there after the key, the rest a moment later, and
    the cursor keeps its row; a key that needs the end gets all of it at once."""
    data = F.payload()
    person = next(i for i in data["items"] if i["id"] == P["nolab"])
    data["items"] += [
        {**person, "id": f"p{n:05d}", "title": f"Invented Person {n}",
         "contact_url": f"https://p{n}.example.edu/", "contact_email": f"p{n}@example.edu"}
        for n in range(1200)
    ]  # fmt: skip
    o = open_url(browser, F.write_research(tmp_path / "long", data).as_uri())
    page = o.page
    ready(page)
    rows = "document.querySelectorAll('#panel-people tr[data-nav]').length"
    key = (
        "(k) => { document.activeElement.dispatchEvent(new KeyboardEvent('keydown',"
        f" {{key: k, bubbles: true}})); return {rows}; }}"
    )
    page.evaluate(key, "g")
    page.evaluate(key, "g")  # labs and people
    was = at(page)
    assert page.evaluate(key, "b") < 400 and at(page) == was
    page.wait_for_function(f"() => {rows} > 1200")
    assert at(page) == was
    page.evaluate(key, "b")
    page.evaluate(key, "b")
    assert page.evaluate(key, "End") > 1200
    last = "Array.from(document.querySelectorAll('#panel-people tr[data-nav]')).at(-1)"
    assert page.evaluate(f"{last}.classList.contains('sel')")
    assert o.errors == []
    o.context.close()


# ---- a search for a name ------------------------------------------------------------------------


FIELD_OF = {"neuro_2": "Neuro", "one_leader": "AI", "second_of_two": "Engineering",
            "same_name_a": "Medicine", "same_name_b": "Medicine"}  # fmt: skip


@pytest.mark.parametrize(
    ("typed", "lab"),
    [
        ("Vale Memory Lab", "neuro_2"),
        ("vale memory", "neuro_2"),  # how a name begins
        ("LLL", "one_leader"),  # the short form in its brackets
        ("Tarwyk Lab (Corwin Tarwyk)", "same_name_a"),  # of two, whose it is tells
        ("Tarwyk Lab (Delphine Tarwyk)", "same_name_b"),
        ("tidewater autonomy", "second_of_two"),  # a center too
    ],
)
def test_a_search_for_a_labs_name_puts_that_lab_first(opened: Any, typed: str, lab: str) -> None:
    """The lab you typed stood under others, because the groups keep their
    order. It stands first, above the headings, and the first ↓ lands on it."""
    page = opened()
    press(page, "/")
    page.keyboard.type(typed)
    first = next(r for r in rows(page) if r["row"] or r["group"])
    assert first["id"] == L[lab], first
    said = page.locator(f"{PANEL} tr[data-key='{first['key']}'] td.dept .field-word")
    assert said.inner_text() == FIELD_OF[lab]  # no heading over it, so the row names its field
    assert [r["id"] for r in listed(page)].count(L[lab]) == 1  # moved, not listed twice
    press(page, "ArrowDown")
    assert at(page) == L[lab]


def test_the_best_name_wins_over_a_name_that_only_holds_it(
    opened: Any, tmp_path_factory: pytest.TempPathFactory
) -> None:
    data = F.payload()
    by = {lab["id"]: lab for lab in data["labs"]}
    by[L["neuro_1"]].update(name="Memory of Tide Lab Rooms", short="Memory of Tide Lab Rooms")
    by[L["chem"]].update(name="Old Tide Lab", short="Old Tide Lab")
    by[L["mbl"]].update(name="Tide Lab", short="Tide Lab")  # at a partner, last on the page
    page = opened(base=F.write_research(tmp_path_factory.mktemp("best") / "site", data).as_uri())
    press(page, "/")
    page.keyboard.type("tide lab")
    assert next(r["id"] for r in listed(page)) == L["mbl"]
    # where a lab is, written before its name, is no part of what it is called; and of two names that
    # answer alike the one at home stands first, also when the other has the better fit
    by[L["neuro_1"]].update(name="Buoy Lab New Harbor", short="Buoy Lab New Harbor")
    by[L["neuro_6"]].update(
        name="University of Chicago Buoy Lab", short="University of Chicago Buoy Lab"
    )
    by[L["mbl"]].update(name="Kelp Lab", short="Kelp Lab", leaders=by[L["one_leader"]]["leaders"])
    by[L["neuro_5"]].update(name="UChicago Kelp Lab", short="UChicago Kelp Lab")
    for lab in (by[L["neuro_5"]], by[L["mbl"]]):
        lab["members"] = []
    home = opened(base=F.write_research(tmp_path_factory.mktemp("home") / "site", data).as_uri())
    press(home, "/")
    for typed, lab in (
        ("buoy lab", "neuro_6"),
        ("University of Chicago Buoy Lab", "neuro_6"),
        ("kelp lab", "neuro_5"),
    ):
        home.keyboard.press("ControlOrMeta+a")
        home.keyboard.type(typed)
        assert next(r["id"] for r in listed(home)) == L[lab], typed
    # words that no name has leave the page's order alone
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type("invented paper")
    assert next(r for r in rows(page) if r["row"] or r["group"])["group"]


@pytest.mark.parametrize(
    "typed",
    [
        "Dormouse Laboratory",
        "the dormouse lab",  # "Lab" or "Laboratory", with or without "The"
        "University of Chicago Dormouse Lab",
        "night rest and memory group",
        "Dörmouse",
        "Dormouse Laboratory (Solveig Tarn)",  # as a page writes it, with whose it is behind it
        "Dormouse Lab (sleep)",
        "Dormouse Lab @ UChicago",
    ],
)
def test_a_lab_is_found_by_its_other_names(opened: Any, typed: str) -> None:
    """Nobody has to know which of a lab's names atlr shows: ⌘K and the search read all of them."""
    page = opened()
    press(page, "/")
    page.keyboard.type(typed)
    first = next(r for r in rows(page) if r["row"] or r["group"])
    assert first["id"] == L["neuro_3"], first
    assert "▸" in first["name"]  # its name answers, so it does not open as if a member had
    press(page, "Escape", "Escape")
    assert jump(page, typed)[0]["id"] == L["neuro_3"]


def test_an_other_name_comes_after_the_lab_whose_own_it_is(
    opened: Any, tmp_path_factory: pytest.TempPathFactory
) -> None:
    data = F.payload()
    by = {lab["id"]: lab for lab in data["labs"]}
    by[L["neuro_1"]]["other_names"] = ["Kelp Lab", "Buoy Lab"]  # the best rated, at home
    by[L["mbl"]].update(name="Kelp Lab", short="Kelp Lab")  # at a partner
    by[L["quantum"]].update(name="Buoy Lab New Harbor", short="Buoy Lab New Harbor")
    page = opened(base=F.write_research(tmp_path_factory.mktemp("other") / "site", data).as_uri())
    for typed, lab in (
        ("kelp lab", "mbl"),
        ("Kelp Lab (Junia Straker)", "neuro_1"),  # whose it is tells
        ("buoy lab", "neuro_1"),
        ("buoy lab new", "quantum"),
    ):
        press(page, "/")
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type(typed)
        assert next(r["id"] for r in listed(page)) == L[lab], typed
        press(page, "Escape", "Escape")
        found = jump(page, typed)
        assert found[0]["id"] == L[lab], typed
        press(page, "Escape")
    # the line in ⌘K says by which name it was found, when the name it shows does not
    press(page, "Escape")
    kinds = {f["id"]: f["kind"] for f in jump(page, "kelp lab")}
    assert kinds[L["neuro_1"]].endswith("also called Kelp Lab")
    assert "also called" not in kinds[L["mbl"]]


# ---- labs that no longer run ----------------------------------------------------------------------


def _past(data: dict[str, Any], **labs: str) -> dict[str, Any]:
    """``data`` with these labs as the loader writes one whose leader has left."""
    for lab in data["labs"]:
        said = next((k for h, k in labs.items() if lab["id"] == L[h]), None)
        if said:
            lab.update(kind=said, program=True, undergrads=None, how_to_join=None)
    return data


def test_labs_that_no_longer_run_stand_last(
    opened: Any, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """They stood among the centers and programs of their field. They have one group of their own under
    the fields, not a fold: a fold is a lab you can miss (D005, D013)."""
    data = _past(F.payload(), neuro_1="leader has left", chem="inactive", mbl="inactive")
    next(i for i in data["items"] if i["id"] == P["n1"])["lab_crawl"] = {
        "signal": "welcomes", "evidence": "Undergraduates, write to us.", "status": "ok", "pages": 6,
        "lab_check": "verified", "lab_url": "https://straker.example.edu/", "flags": [],
        "source_url": "https://straker.example.edu/join", "checked": F.READ,
    }  # fmt: skip
    page = opened(base=F.write_research(tmp_path_factory.mktemp("past") / "site", data).as_uri())
    for by in GROUPS:
        group_by(page, by)
        got = [r for r in rows(page) if r["row"] or r["group"]]
        gone = [r for r in got if r["group"] == "No longer running here" and r["row"]]
        assert sorted(r["id"] for r in gone) == sorted([L["neuro_1"], L["chem"]]), by
        assert not any(r["band"] for r in gone)  # a partner's stays with the partner
        home = [r for r in got if r["row"] and not r["band"]]
        assert home[-2:] == gone, by
        assert {r["id"] for r in listed(page)} == set(L.values()), by
        heading = next(r for r in rows(page) if r["key"] == f"g:{by}:gone")
        assert heading["text"] == "No longer running here 2 labs"
        if by == "field":  # its field is not above it any more, so the row says it
            assert "Neuro " in next(r["text"] for r in gone if r["id"] == L["neuro_1"])
    assert "leader has left" in next(r["text"] for r in gone if r["id"] == L["neuro_1"])
    # what its leader's page says about undergraduates is no invitation to this lab (D044)
    assert page.inner_text(f"{PANEL} tr[data-key='{L['neuro_1']}'] td.ug") == ""
    stand(page, L["neuro_1"])
    details(page)
    said = "#detail .d-sec:has(> .d-h:text-is('Undergrads and how to join'))"
    assert page.inner_text(said).split("\n")[-1] == "leader has left"
    press(page, "Escape")
    # found by its name like any other, and ⌘K lands on it
    press(page, "/")
    page.keyboard.type("tidepool circuits")
    assert next(r["id"] for r in listed(page)) == L["neuro_1"]
    press(page, "Escape", "Escape")
    jump(page, "kestrel catalysis")
    press(page, "Enter")
    assert at(page) == L["chem"]


def test_a_professor_does_not_go_with_a_lab_that_no_longer_runs(
    opened: Any, tmp_path_factory: pytest.TempPathFactory
) -> None:
    data = _past(F.payload(), chem="inactive")
    page = opened(
        ui={"perGroup": "all"},
        base=F.write_research(tmp_path_factory.mktemp("stays") / "site", data).as_uri(),
    )
    look(page, "everything")
    mine = [r for r in listed(page) if r["id"] == P["chem"]]
    assert [r["group"] for r in mine] == ["Chemistry and materials"]


# ---- a whole university ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def many(tmp_path_factory: pytest.TempPathFactory) -> str:
    """1,500 invented labs, each a copy of one of the fixture's under its own id and name."""
    data = F.payload()
    first = list(data["labs"])
    for n in range(1500 - len(first)):
        lab = dict(first[n % len(first)])
        lab.update(id=f"lab:{n:016x}", name=f"{lab['name']} {n}", short=f"{lab['short']} {n}")
        lab.update(leaders=[], former_ids=[], members=[])
        data["labs"].append(lab)
    return F.write_research(tmp_path_factory.mktemp("many") / "site", data).as_uri()


def test_a_long_page_answers_at_once_and_holds_every_row(opened: Any, many: str) -> None:
    """DESIGN 60: a star on a page of 2,000 labs took a second, because every row was drawn again. A row
    that says the same is kept, and the end of a long table follows its first rows."""
    page = opened(base=many)
    count = f"document.querySelectorAll('{PANEL} tr.labrow').length"
    page.wait_for_function(f"() => {count} === 1500")
    stand(page, L["one_leader"])
    page.evaluate(
        f"() => document.querySelectorAll('{PANEL} tr[data-nav]').forEach((r) => {{ r.drawnBefore = true; }})"
    )
    press(page, "x")
    new = page.evaluate(
        f"""() => [...document.querySelectorAll('{PANEL} tr[data-nav]')].filter((r) => !r.drawnBefore)
              .map((r) => r.dataset.key)"""
    )
    assert sorted(new) == sorted([L["one_leader"], "star:" + L["one_leader"]])
    # a key that needs the last row does not wait for it
    press(page, "g", "G", "End")
    assert page.evaluate(count) == 1501  # with the starred copy
    last = page.evaluate(
        f"[...document.querySelectorAll('{PANEL} tr[data-nav]')].pop().dataset.key"
    )
    assert at(page) == last


def test_the_cells_fill_is_quiet_while_the_keys_go_elsewhere(opened: Any) -> None:
    """D075: the deep fill is only ever where the keys go."""
    page = opened()
    stand(page, L["one_leader"])
    fill = """() => getComputedStyle(document.querySelector('#panel-people tr.sel .stop[tabindex="0"]'))
      .backgroundColor"""
    deep = page.evaluate(fill)
    press(page, "/")
    quiet = page.evaluate(fill)
    assert quiet != deep and page.evaluate("document.body.classList.contains('away')")
    press(page, "Escape")
    stand(page, L["one_leader"])
    assert page.evaluate(fill) == deep
