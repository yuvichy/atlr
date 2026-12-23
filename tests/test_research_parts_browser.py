"""The shared parts of Research (DESIGN.md 53) in headless Chromium, on the invented world: the
Starred section and the "see" words, the saved choices, a lab's marks, what app.js hands over, and
the date words where they are drawn. Each test names the ledger entry or answer it guards.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F
from v6_helpers import Loaded, details, launch, open_url, press, ready

pytestmark = pytest.mark.browser

UI_KEY = "atelier.ui.v1"
ALIASES = F.payload()["field_aliases"]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("research") / "site").as_uri()


@pytest.fixture(scope="module")
def shared(browser: Any, site: str) -> Iterator[Loaded]:
    o = open_url(browser, site, state=F.state())
    ready(o.page)
    yield o
    assert o.errors == []
    o.context.close()


@pytest.fixture
def page(shared: Loaded) -> Any:
    return shared.page


# ---- the page runs on the new data --------------------------------------------------------------


def test_the_page_opens_on_the_new_data_with_every_part_loaded(page: Any) -> None:
    """The invented world runs in the page as it is, and app.js hands over what the kit promises."""
    assert page.evaluate("AtlrResearch.ready(ATELIER_DATA)") is True
    assert page.evaluate("AtlrResearch.ready({items: []})") is False
    missing = page.evaluate(
        """() => { const k = AtlrResearch.kit();
          return Object.keys(k).filter((n) => k[n] == null).concat(
            ['clean', 'navRow', 'personRow', 'ugShown', 'relevance', 'foldLine', 'subLine', 'rec',
             'actsBlock', 'stageStrip', 'buildGrid', 'mountGrid'].filter((n) => !(n in k))); }"""
    )
    assert missing == []


def test_every_file_exports_the_names_the_contract_gives(page: Any) -> None:
    names = page.evaluate(
        """() => Object.fromEntries(['AtlrWhen', 'AtlrStarred', 'AtlrResearchState',
             'AtlrLabMarks', 'AtlrResearch', 'AtlrLabPanel', 'AtlrCompare',
             'AtlrOrder', 'AtlrLearned'].map((n) =>
               [n, Object.keys(window[n]).filter((k) => k !== 'stub').sort().join(' ')]))"""
    )
    assert names == {
        "AtlrWhen": "NOT_ANNOUNCED RED_DAYS aoeWords dateWords dayCount nextRound paint roundDue "
        "start tick when",
        "AtlrStarred": "PREFIX copyKey isCopy keepPlace nextKey plainKey section seeRow",
        "AtlrResearchState": "GROUPS ROWS SEE SORTS closedKey fresh load openKey save step",
        "AtlrLabMarks": "eachOnce marked starred toggle",
        # DESIGN 55 added to the five of the contract: what app.js asks after a draw; DESIGN 54 how a
        # lab's names answer (EXACT, nameAnswers), for ⌘K, and whether it still runs, for the panel;
        # DESIGN 66 where a row can be moved (lists, standing)
        "AtlrResearch": "COLS EXACT counts draw fieldChoices isGone isLab kit labsWith leadersOf line "
        "lists model nameAnswers nameOf passes ready reveal soleLeader standing turn use",
        "AtlrLabPanel": "SILENT UNCOLLECTED UNDER UNREAD draw known person showing",
        "AtlrCompare": "open refuse",
        "AtlrOrder": "END MAX TOP any check follow forget grab isMoved key list merge move plain "
        "replaced sequence stop use",
        "AtlrLearned": "MAX any change check current flip merge newRow places plain reword section "
        "set statements statusParts strangerParts tell turn use wordsOf",
    }


# ---- saved choices ------------------------------------------------------------------------------


def load(page: Any, raw: Any) -> dict[str, Any]:
    out: dict[str, Any] = page.evaluate(
        "([raw, aliases]) => AtlrResearchState.load(raw, aliases)", [raw, ALIASES]
    )
    return out


def test_d013_nothing_is_filtered_and_labs_are_seen_first(page: Any) -> None:
    """Ledger D013, D094: no filter at the start, and labs only."""
    fresh = {
        "see": "labs",
        "ai": "any",
        "fields": [],
        "group": {"all": "field", "starred": "none"},
        "resort": "fit",
        "perGroup": 5,
    }
    for raw in (None, {}, "broken", {"labs": True}, {"labs": False}, {"pin": False}):
        assert load(page, raw) == fresh, raw


@pytest.mark.parametrize(
    ("raw", "changed"),
    [
        ({"ai": "builds"}, {"ai": "builds"}),
        ({"ai": "nonsense"}, {}),
        ({"field": "Biology/Medicine"}, {"fields": ["bio", "med"]}),
        ({"field": "Other"}, {}),
        ({"field": "Alchemy"}, {}),
        ({"field": "constructor"}, {}),
        ({"fields": ["bio", "alchemy"]}, {"fields": ["bio"]}),
        ({"group": {"all": "dept", "starred": "field"}}, {"group": {"all": "dept", "starred": "field"}}),
        ({"group": {"all": "lab"}}, {}),
        ({"resort": "recent", "perGroup": "all"}, {"resort": "recent", "perGroup": "all"}),
        ({"resort": "best", "perGroup": 4}, {}),
    ],
)  # fmt: skip
def test_old_choices_carry_over(page: Any, raw: dict[str, Any], changed: dict[str, Any]) -> None:
    got = load(page, raw)
    assert got == {**load(page, {}), **changed}
    # what is written back reads the same again, and holds none of the retired keys
    saved = page.evaluate("(s) => AtlrResearchState.save(s)", got)
    assert load(page, saved) == got
    assert set(saved) == set(changed)


def test_g_steps_through_the_three_and_open_groups_have_keys(page: Any) -> None:
    steps = page.evaluate(
        """() => { const s = AtlrResearchState, out = [];
          for (const dir of [1, -1]) { let at = 'labs';
            for (let i = 0; i < 3; i++) out.push(at = s.step(at, dir)); }
          return out.concat(s.step('starred', 1), s.step('starred', -1),
                            s.openKey('field', 'ai'), s.closedKey('field', 'ai')); }"""
    )
    assert steps == [
        "people", "everything", "labs", "everything", "people", "labs",
        "labs", "everything", "rs+:field:ai", "rs-:field:ai",
    ]  # fmt: skip


# ---- a lab's marks ------------------------------------------------------------------------------

MARKS = """([marks, call, handle, kind]) => {
  const rec = (id) => Object.assign({star: false, star_at: null, nfm: false, nfm_at: null}, marks[id]);
  const labs = ATELIER_DATA.labs, people = ATELIER_DATA.items.filter((i) => i.type === 'lab');
  const lab = labs.find((l) => l.id === handle);
  if (call === 'marked') return AtlrLabMarks.marked(lab, kind, rec);
  if (call === 'toggle') return AtlrLabMarks.toggle(lab, labs, kind, rec);
  return AtlrLabMarks.starred(labs, people, rec).map((r) => r.id);
}"""


def marks(page: Any, saved: dict[str, Any], call: str, lab: str = "", kind: str = "star") -> Any:
    return page.evaluate(MARKS, [saved, call, F.LABS.get(lab), kind])


def test_d011_the_stars_you_had_show_on_their_labs(page: Any) -> None:
    """Ledger D011: a lab can be starred. A star given to a leader before labs were records shows
    on the lab; the lab's own mark decides once there is one. A member's star says nothing."""
    saved = F.state()["items"]
    assert marks(page, saved, "marked", "one_leader")
    assert marks(page, saved, "marked", "two_leaders")  # one of its two leaders
    assert not marks(page, saved, "marked", "no_leader")
    off = {**saved, F.LABS["one_leader"]: {"star": False, "star_at": "2026-12-11T00:00:00Z"}}
    assert not marks(page, off, "marked", "one_leader")
    only_member = {F.PEOPLE["member"]: {"star": True}}
    assert not marks(page, only_member, "marked", "one_leader")
    # not doing is a decision about the lab: one of two leaders is not enough
    one = {F.PEOPLE["duo_a"]: {"nfm": True}}
    both = {**one, F.PEOPLE["duo_b"]: {"nfm": True}}
    assert not marks(page, one, "marked", "two_leaders", "nfm")
    assert marks(page, both, "marked", "two_leaders", "nfm")


def test_x_on_a_lab_touches_its_leaders_only(page: Any) -> None:
    lab, solo = F.LABS["one_leader"], F.PEOPLE["solo"]
    assert marks(page, {}, "toggle", "one_leader") == [[lab, True], [solo, True]]
    starred = {lab: {"star": True}, solo: {"star": True}}
    assert marks(page, starred, "toggle", "one_leader") == [[lab, False], [solo, False]]


def test_d011_taking_a_labs_star_off_leaves_the_star_you_gave_its_professor(page: Any) -> None:
    """Addendum 11, ledger D011: a star on a person is the person's, one on a lab the lab's. Turned
    round: a professor starred by themselves, before the lab, after it or with no star on the lab, lost
    that star with the lab's. Only what the same x set goes."""
    lab, solo = F.LABS["one_leader"], F.PEOPLE["solo"]
    at = {n: {"star": True, "star_at": f"2026-12-2{n}T09:00:00Z"} for n in (0, 1)}
    assert marks(page, {solo: at[0]}, "toggle", "one_leader") == [[lab, False]]
    for own, theirs in ((at[1], at[0]), (at[0], at[1])):
        assert marks(page, {lab: own, solo: theirs}, "toggle", "one_leader") == [[lab, False]]
    assert marks(page, {lab: at[0], solo: at[0]}, "toggle", "one_leader") == [
        [lab, False],
        [solo, False],
    ]
    # and x again stars the lab, with nothing to write on the professor
    off = {lab: {"star": False, "star_at": at[1]["star_at"]}, solo: at[0]}
    assert marks(page, off, "toggle", "one_leader") == [[lab, True]]


def test_a_leader_of_two_labs_keeps_the_star_of_the_other(page: Any) -> None:
    one, two = F.LABS["first_of_two"], F.LABS["second_of_two"]
    both, co = F.PEOPLE["both"], F.PEOPLE["co"]
    saved = {k: {"star": True} for k in (one, two, both, co)}
    assert marks(page, saved, "toggle", "first_of_two") == [[one, False]]
    saved.pop(one)
    assert marks(page, saved, "toggle", "second_of_two") == [
        [two, False],
        [co, False],
        [both, False],
    ]
    # the lab starred later takes the professor over, so that they go with its star and stand in its row
    at = {n: {"star": True, "star_at": f"2026-12-2{n}T09:00:00Z"} for n in (0, 1)}
    later = {one: at[0], both: at[0], two: at[1], co: at[1]}
    taken = [both, True, at[1]["star_at"]]
    assert marks(page, later, "toggle", "first_of_two") == [[one, False], taken]
    later |= {one: {"star": False}, both: at[1]}
    assert marks(page, later, "starred") == [two]
    assert marks(page, later, "toggle", "second_of_two") == [
        [two, False],
        [co, False],
        [both, False],
    ]
    # one starred before you starred the professor through this lab did not hold them
    before = {two: at[0], one: at[1], both: at[1]}
    assert marks(page, before, "toggle", "first_of_two") == [[one, False], [both, False]]


def test_the_starred_section_holds_every_star_once(page: Any) -> None:
    """Turned round (DESIGN 60): a star on a person shows that person, never a lab of theirs. A leader
    starred together with their lab, by one x, stands in the lab's row."""
    starred = {F.PEOPLE[p] for p in ("solo", "duo_b", "member", "nolab")}
    people = [i["id"] for i in F.payload()["items"] if i["id"] in starred]
    assert marks(page, F.state()["items"], "starred") == people
    lab, solo, at = F.LABS["one_leader"], F.PEOPLE["solo"], "2026-12-20T09:00:00Z"
    both = {k: {"star": True, "star_at": at} for k in (lab, solo)}
    assert marks(page, both, "starred") == [lab]
    earlier = both | {solo: {"star": True, "star_at": "2026-12-01T09:00:00Z"}}
    assert marks(page, earlier, "starred") == [lab, solo]


# ---- the Starred section ------------------------------------------------------------------------

SECTION = """(o) => {
  const draw = (id) => { const row = (key, parent) => { const tr = document.createElement('tr');
      tr.dataset.key = key; if (parent) tr.dataset.parent = parent;
      tr.innerHTML = '<td>' + id + '</td>'; return tr; };
    return id === 'open' ? [row('open'), row('in:open:p', 'p')] : row(id); };
  const foot = o.foot ? document.createElement('tr') : null;
  return AtlrStarred.section({items: o.items, ncols: 7, draw, foot, rest: o.rest, alone: o.alone})
    .map((tr) => [tr.className.trim(), tr.dataset.key || '', tr.dataset.parent || '',
                  tr.textContent]);
}"""


def test_d038_starred_is_a_section_with_copies(page: Any) -> None:
    """Ledger D038, D116: a small Starred section, then the complete table, which still holds the
    starred rows. The rows are copies with their own keys."""
    got = page.evaluate(SECTION, {"items": ["a", "open"], "rest": ["Every lab", 25]})
    assert got == [
        ["grp grp-starred", "", "", "Starred2"],
        ["starred-copy", "star:a", "a", "a"],
        ["starred-copy", "star:open", "open", "open"],
        ["starred-copy starred-last", "star:in:open:p", "p", "open"],
        ["grp grp-rest", "", "", "Every lab25"],
    ]


def test_an_empty_starred_section_is_not_drawn(page: Any) -> None:
    assert page.evaluate(SECTION, {"items": []}) == []
    alone = page.evaluate(SECTION, {"items": [], "alone": True})
    assert alone == [["starred-none", "", "", "Nothing starred yet · x stars a row"]]
    # only the fold of what has passed: the section stands for it
    foot = page.evaluate(SECTION, {"items": [], "foot": True, "rest": ["All", 9], "alone": True})
    assert [r[0] for r in foot] == ["grp grp-starred", "starred-last"]


def test_the_cursor_stays_when_a_star_changes(page: Any) -> None:
    """Starring never moves the cursor; taking the star off a copy goes to the next copy."""
    step = "([b, k, a]) => AtlrStarred.nextKey(b, k, a)"
    before = ["star:a", "star:b", "star:c", "a", "b", "c", "d"]
    for key, after, want in (
        ("d", ["star:d", *before], "d"),
        ("star:b", ["star:a", "star:c", "a", "b", "c", "d"], "star:c"),
        ("star:c", ["star:a", "star:b", "a", "b", "c", "d"], "star:b"),
        ("star:b", ["a", "b", "c", "d"], "b"),
        ("star:b", ["a"], None),
        ("d", ["a"], None),
    ):
        assert page.evaluate(step, [before, key, after]) == want, (key, after)


def test_the_row_under_the_eye_does_not_move(page: Any) -> None:
    moved = page.evaluate(
        """() => { const box = document.createElement('div');
          box.style.cssText = 'height:100px;overflow:auto;overflow-anchor:none;position:fixed;top:0;left:0';
          const table = document.createElement('table');
          const add = (k, at) => { const tr = table.insertRow(at); tr.dataset.key = k;
            tr.insertCell().style.height = '30px'; };
          for (let i = 0; i < 40; i++) add('k' + i, -1);
          box.append(table); document.body.append(box); box.scrollTop = 300;
          const top = () => table.querySelector('[data-key=k12]').getBoundingClientRect().top;
          const was = top();
          AtlrStarred.keepPlace(box, 'k12', () => add('star:k12', 0));
          const one = top() - was;
          AtlrStarred.keepPlace(box, 'gone', () => add('star:x', 0));
          const two = top() - was - one; box.remove();
          return [Math.round(one), Math.round(two) > 0]; }"""
    )
    assert moved == [0, True]


# ---- the words that choose what is listed -------------------------------------------------------


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_see_words_fit_the_tab_row_on_both_pages(
    browser: Any, site: str, width: int, scheme: str
) -> None:
    """Ledger D015: "see starred" stands beside labs, people and
    everything, always on screen, and looks the same on Opportunities."""
    o = open_url(browser, site, width=width, height=900, color_scheme=scheme, state=F.state())
    page = o.page
    ready(page)
    styles = []
    for key, choices, on in (
        ("1", [["labs", "labs", 25], ["people", "people", 2303],
               ["everything", "everything", None], ["starred", "starred", None]], "labs"),
        ("3", [["starred", "starred", 4]], "starred"),
    ):  # fmt: skip
        press(page, key)
        got = page.evaluate(
            """([choices, current]) => { const host = document.getElementById('see');
              window.picked = [];
              const draw = (now) => AtlrStarred.seeRow(host, {choices, current: now,
                onPick: (id) => { picked.push(id); draw(id); }});
              host.hidden = false; draw(current);
              const on = host.querySelector('[aria-pressed=true]'), s = getComputedStyle(on);
              const box = host.getBoundingClientRect();
              const right = document.querySelector('#subtabs .bar-right');
              return {text: host.innerText.replace(/\\s+/g, ' ').trim(),
                style: [s.color, s.fontWeight, s.boxShadow, s.fontSize, box.height],
                left: box.left, tabs: document.getElementById('subtab-list').getBoundingClientRect().right,
                right: box.right, edge: right ? right.getBoundingClientRect().left : innerWidth,
                cut: [...host.querySelectorAll('button')].filter((b) => b.scrollWidth > b.clientWidth).length,
                ink: getComputedStyle(document.querySelector('.subtab.active')).color}; }""",
            [choices, on],
        )
        assert got["cut"] == 0
        assert got["tabs"] <= got["left"] and got["right"] <= got["edge"], got
        assert got["style"][0] == got["ink"] and got["style"][1] == "600"
        styles.append(got["style"])
        if key == "1":
            assert got["text"] == "see labs 25 people 2,303 everything starred"
            page.focus("#see [data-see=labs]")
            press(page, "ArrowRight")
            press(page, "Enter")
            # the word stays under the cursor after the row is drawn again
            assert page.evaluate("[picked, document.activeElement.dataset.see]") == [
                ["people"],
                "people",
            ]
    assert styles[0] == styles[1]
    assert o.errors == []
    o.context.close()


# ---- the date words where they are drawn ---------------------------------------------------------

SOON = "Invented soon grant"


@pytest.fixture(scope="module")
def dated(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The first program closes at 11:59 PM anywhere on Earth on Dec 17, stated by its page."""
    data = F.payload()
    item = next(i for i in data["items"] if i["type"] == "funding")
    item.update(
        title=SOON,
        deadline="2026-12-17",
        deadline_kind="real",
        status="active",
        assessment={"deadline_at": "2026-12-17T23:59:00-12:00", "deadline_text": "11:59 PM AoE"},
    )
    return F.write_research(tmp_path_factory.mktemp("dated") / "site", data).as_uri()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_same_hours_in_the_list_the_sidebar_and_the_panel(
    browser: Any, dated: str, width: int, scheme: str
) -> None:
    """Ledger D131: a countdown in hours inside a day, the same words in
    every place, whole at every width, and right while the page stays open."""
    data = json.loads(Path(dated.removeprefix("file://")).with_name("data.json").read_text())
    key = next(i["id"] for i in data["items"] if i["title"] == SOON)
    o = open_url(
        browser,
        dated,
        width=width,
        color_scheme=scheme,
        timezone_id="America/Chicago",
        clock=datetime(2026, 12, 18, 5, 30, tzinfo=UTC),  # 11:30 PM in Chicago
        state={"version": 2, "items": {key: {"star": True}}, "manual": []},
    )
    page = o.page
    press(page, "3")
    row = f"#panel-deadlines tr[data-key='{key}']"
    page.wait_for_selector(row)
    page.focus(f"{row} td.program")
    details(page)
    page.wait_for_selector("#detail .d-facts")
    read = """(sel) => { const n = document.querySelector(sel);
      const r = document.createRange(); r.selectNodeContents(n);
      const box = n.closest('td, .due-soon, dd').getBoundingClientRect(), t = r.getBoundingClientRect();
      return [n.textContent, n.classList.contains('urgent'),
              t.left >= box.left && t.right <= box.right + 0.5]; }"""
    side = f"#due-list .due-row[data-key='{key}'] .due-when"
    panel = "#detail .d-facts .urgent"
    left = f"{row} td.left"
    if page.locator(left).count() == 0:  # with the panel open the panel and the date say it
        press(page, "Escape")
        page.wait_for_selector(left)
        assert page.evaluate(read, left) == ["6 hours left", True, True]
        details(page)
        page.wait_for_selector(panel)
    else:
        assert page.evaluate(read, left) == ["6 hours left", True, True]
    assert page.evaluate(read, side) == ["6 hours left", True, True]
    assert page.evaluate(read, panel) == ["6 hours left", True, True]
    facts = page.inner_text("#detail .d-facts")
    assert "Dec 18, 5:59 AM CST" in facts and "Dec 17, 11:59 PM anywhere on Earth" in facts
    page.clock.set_fixed_time(datetime(2026, 12, 18, 11, 19, tzinfo=UTC))
    assert page.evaluate("AtlrWhen.tick()") is False
    for place in (side, panel):
        assert page.evaluate(read, place) == ["40 minutes left", True, True]
    assert o.errors == []
    o.context.close()


def test_a_deadline_that_passes_moves_while_the_page_is_open(browser: Any, dated: str) -> None:
    """The list is drawn again when the clock runs out, but not under a text box in use."""
    context = browser.new_context(
        timezone_id="America/Chicago", viewport={"width": 1440, "height": 900}
    )
    page = context.new_page()
    page.clock.install(time=datetime(2026, 12, 18, 11, 49, 20, tzinfo=UTC))
    page.goto(dated + "#deadlines")
    key = next(i["id"] for i in F.payload()["items"] if i["type"] == "funding")
    row = f"#panel-deadlines tr[data-key='{key}']"
    page.wait_for_selector(row)
    assert page.inner_text(f"{row} td.left") == "9 minutes left"
    page.focus("#search")
    page.clock.run_for(10 * 60_000)
    group = """(sel) => { let tr = document.querySelector(sel);
      while (tr && !tr.classList.contains('grp')) tr = tr.previousElementSibling;
      return tr.querySelector('.grp-name').textContent; }"""
    assert page.inner_text(f"{row} td.left") == "passed"  # said at once, still in its place
    assert page.evaluate(group, row) != "Passed"
    page.locator("#search").blur()
    page.clock.run_for(60_000)
    assert page.evaluate(group, row) == "Passed"
    context.close()
