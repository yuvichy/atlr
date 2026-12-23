"""The redesign (DESIGN 51) on Opportunities and People, and the parts both share.

The ledger's D072 (the arrow keys go everywhere), D075 (the deep fill is only where the cursor is) and
the rule that nothing is said twice. Encoded here:

- the answers a row is opened for lead the panel, as label and value rows, on both pages;
- a fact never ends a line on a hanging " · ", at any width;
- actions and stages are words, never boxes; one stage control per panel, the same on both pages;
- links and link marks are at least 24px targets;
- the last row on screen is whole, at rest and after the arrow keys;
- group names are not fainter than their rows, and fold rows fill only their words;
- People's department and lab stay in the table at 1440 with the details open.

Headless Chromium; invented programs and people only.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import test_reach_browser as R
from test_email_links_keys_browser import _links
from v6_helpers import (
    CLOCK,
    ids_of,
    launch,
    open_url,
    patch_items,
    press,
    ready,
    v6_state,
    write,
    write_v6,
)

pytestmark = pytest.mark.browser

SIZES = ((1280, 800), (1440, 900), (1920, 1080))
FAR = R.NOREAD  # its deadline is moved a year out, with an hour
LAB_PERSON = "Person01 SurnameB01"
LONG_LAB = "Example Human and Machine Collaboration Lab"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def opp_items() -> list[Any]:
    out = []
    for i in R.items(60):
        if i.title == FAR:
            i = replace(i, deadline=date(2027, 11, 30))
        out.append(i)
    return out


def _opp_world(items: list[dict[str, Any]]) -> None:
    for i in items:
        if i["title"] == R.FELLOW:
            i["assessment"] = {
                "open_score": 4,
                "open_label": "likely open",
                "deadline_at": "2027-01-02T17:00:00-05:00",
            }
        if i["title"] == FAR:
            i["assessment"] = {"deadline_at": "2027-11-30T17:00:00-05:00"}


@pytest.fixture(scope="module")
def opps(tmp_path_factory: pytest.TempPathFactory) -> Path:
    its = opp_items()
    out = tmp_path_factory.mktemp("redesign-opps") / "site"
    write(out, its, reach=(R.rows(its), R.CONFIG))
    patch_items(out, _opp_world)
    return out


def _people_world(items: list[dict[str, Any]]) -> None:
    _links(items)
    n = 0
    for it in items:
        if it.get("type") != "lab":
            continue
        n += 1
        if it["title"] == "Ivan Petrov":
            it["faculty_status"] = "emeritus"
        it["evidence"] = {
            "fit": 1 + n % 5,
            "why": "Builds tools that people can question.",
            "ai_role": "builds",
            "ai_evidence": "models that explain what they were trained on and where they fail",
            "fields": ["Computer Science", "Design"],
        }
        if it["title"] == LAB_PERSON:
            it["departments"] = ["Computer Science", "Physics", "Astronomy and Astrophysics"]
            it["lab_name"] = "Example Lab"
            it["lab_url"] = "https://lab.example.edu/"
            it["contact_url"] = "https://dept.example.edu/people/person01"
            it["contact_email"] = "person01@example.edu"
            it["evidence"]["fit"] = 5


@pytest.fixture(scope="module")
def folk(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("redesign-people") / "site"
    write_v6(out)
    patch_items(out, _people_world)
    return out


@pytest.fixture
def go(browser: Any, opps: Path, folk: Path) -> Iterator[Callable[..., Any]]:
    loaded: list[Any] = []

    def opened(
        tab: str, width: int = 1440, height: int = 900, scheme: str = "light", **kw: Any
    ) -> Any:
        site = opps if tab in ("deadlines", "funded") else folk
        kw.setdefault("state", None if site is opps else v6_state())
        run = open_url(
            browser,
            (site / "index.html").as_uri() + "#" + tab,
            width=width,
            height=height,
            color_scheme=scheme,
            clock=R.CLOCK if site is opps else CLOCK,
            timezone_id="America/Chicago",
            **kw,
        )
        ready(run.page)
        loaded.append(run)
        return run.page

    yield opened
    for run in loaded:
        assert run.errors == []
        run.context.close()


def show(page: Any, title: str) -> None:
    """The details of the row called ``title``."""
    row = page.locator(f'.panel:not([hidden]) tr[data-nav]:has-text("{title}")').first
    row.locator("td.program, td.name").first.click()
    if page.locator("#detail").get_attribute("hidden") is not None:
        press(page, "Enter")
    page.wait_for_function(
        "(t) => (document.querySelector('#detail .d-title') || {textContent: ''})"
        ".textContent.includes(t)",
        arg=title,
    )


BOTH = [("deadlines", R.FELLOW), ("people", LAB_PERSON)]

# ---- the panel's shared parts --------------------------------------------------------------------

FACTS = """() => Array.from(document.querySelectorAll('#detail .d-facts .d-fact')).map((f) =>
  [f.querySelector('dt').textContent, f.querySelector('dd').textContent])"""


def facts(page: Any) -> dict[str, str]:
    return dict(page.evaluate(FACTS))


def test_a_programs_answers_come_first_as_label_and_value(go: Callable[..., Any]) -> None:
    page = go("deadlines")
    show(page, R.FELLOW)
    got = facts(page)
    assert re.fullmatch(r"Jan 2, 4:00 PM CST · 16d left", got["apply by"]), got
    assert got["where"].startswith("flight · paid · Berkeley, ") and got["where"].endswith(
        " mi from Chicago"
    ), got
    assert got["open"] == "4 of 5 · likely", got
    # above the links and actions, and each said once in the panel
    top = page.evaluate(
        """() => { const y = (s) => document.querySelector('#detail ' + s).getBoundingClientRect().top;
             return y('.d-facts') < y('.d-acts'); }"""
    )
    assert top
    text = page.locator("#detail").inner_text()
    assert text.count("Jan 2") == 1 and text.count("4 of 5") == 1, text
    assert text.count("Berkeley") == 1, text


def test_the_panel_says_the_year_and_the_hour_the_row_leaves_out(go: Callable[..., Any]) -> None:
    page = go("deadlines")
    show(page, FAR)
    row = page.locator(f'#panel-deadlines tr[data-nav]:has-text("{FAR}") td.date').inner_text()
    assert row.strip() == "Nov 30, 2027 · 348d"  # D174: the days left, beside the open panel
    assert facts(page)["apply by"].startswith("Nov 30, 2027, 4:00 PM CST · "), facts(page)


def test_a_date_that_is_the_day_it_happens_and_one_not_announced(go: Callable[..., Any]) -> None:
    page = go("deadlines")
    show(page, R.SUMMIT)
    got = facts(page)
    assert "apply by" not in got and "register-by date not stated" in got["happens"], got


def test_a_persons_reasons_are_the_same_rows(go: Callable[..., Any]) -> None:
    page = go("people")
    show(page, LAB_PERSON)
    got = facts(page)
    assert got["fit"] == "5 of 5 · core", got
    assert got["AI role"].startswith("Builds AI · models that explain"), got
    assert got["field"] == "CS, Design" or "Design" in got["field"], got
    assert "topics" in got, got


# Every "·" on screen in the panel's facts, subtitle, links and evidence, with whether something
# follows it on its own line. One that starts a line is clipped by .d-parts, so it is not on screen.
HANGING = """() => {
  const out = [];
  const rects = (node, from, to) => { const r = document.createRange();
    r.setStart(node, from); r.setEnd(node, to); return r.getClientRects(); };
  for (const box of document.querySelectorAll('#detail .d-sub, #detail .d-facts, #detail .d-acts, #detail .d-sec')) {
    if (box.closest('details:not([open])')) continue;
    const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    const all = [];
    while (walk.nextNode()) {
      const n = walk.currentNode;
      for (let i = 0; i < n.data.length; i++) {
        if (!n.data[i].trim()) continue;
        const r = rects(n, i, i + 1)[0];
        if (!r || !r.width) continue;
        const clip = n.parentElement.closest('.d-parts');
        let left = -1;
        if (clip) left = clip.getBoundingClientRect().left - parseFloat(getComputedStyle(clip).marginLeft);
        if (clip && r.right <= left + 0.5) continue;
        all.push({ c: n.data[i], x: r.left, y: r.top + r.height / 2, near: n.data.slice(Math.max(0, i - 24), i + 1) });
      }
    }
    for (const d of all) if (d.c === '·') {
      const line = all.filter((o) => Math.abs(o.y - d.y) < 8);
      if (!line.some((o) => o.x > d.x + 1)) out.push('ends a line: ' + d.near);
      if (!line.some((o) => o.x < d.x - 1)) out.push('starts a line: ' + d.near);
    }
  }
  return out; }"""


@pytest.mark.parametrize(("width", "height"), SIZES)
def test_no_fact_hangs_on_a_dot(go: Callable[..., Any], width: int, height: int) -> None:
    page = go("deadlines", width, height)
    for title in R.TITLES:
        show(page, title)
        assert page.evaluate(HANGING) == [], (title, width)
    page = go("people", width, height)
    for name in (LAB_PERSON, "Madoc Okafor", "Rainier Ortega", "Person02 SurnameC02"):
        show(page, name)
        assert page.evaluate(HANGING) == [], (name, width)


@pytest.mark.parametrize(("tab", "title"), BOTH)
def test_actions_and_the_stage_are_words_and_one_control(
    go: Callable[..., Any], tab: str, title: str
) -> None:
    page = go(tab)
    show(page, title)
    boxed = page.evaluate(
        """() => Array.from(document.querySelectorAll('#detail .act')).filter((b) => {
             const s = getComputedStyle(b);
             return parseFloat(s.borderTopWidth) > 0 || s.backgroundColor !== 'rgba(0, 0, 0, 0)'; })
             .map((b) => b.textContent)"""
    )
    assert boxed == []
    keys = page.locator("#detail .d-keys .act").all_text_contents()
    want = ["x star", "C copy for Docs", "d not doing"] if tab == "deadlines" else None
    assert keys == (want or ["x star", "d not doing"]), keys
    stage = page.locator("#detail .d-acts .d-stage")
    assert stage.count() == 1 and page.locator("#detail .d-stage").count() == 1
    assert stage.locator("dt").inner_text() == ("stage" if tab == "deadlines" else "email")
    on = stage.locator('[aria-pressed="true"]')
    assert on.count() == 1
    page.wait_for_function(
        """() => Number(getComputedStyle(document.querySelector(
             '#detail .d-stage [aria-pressed="true"]')).fontWeight) >= 600"""
    )
    # choosing one moves the mark
    other = stage.locator('[aria-pressed="false"]').first
    word = other.inner_text()
    other.click()
    page.wait_for_function(
        """(w) => { const n = document.querySelector('#detail .d-stage [aria-pressed="true"]');
             return n && n.textContent === w; }""",
        arg=word,
    )


@pytest.mark.parametrize(("tab", "title"), BOTH)
def test_links_actions_and_marks_are_24px_targets(
    go: Callable[..., Any], tab: str, title: str
) -> None:
    for width, height in SIZES:
        page = go(tab, width, height)
        marks = page.evaluate(
            """() => Array.from(document.querySelectorAll('.panel:not([hidden]) td.links a.cell-link'))
                 .slice(0, 30).map((a) => { const r = a.getBoundingClientRect();
                   return [a.getAttribute('aria-label') || a.textContent, r.width, r.height]; })
                 .filter((x) => x[1] < 24 || x[2] < 24)"""
        )
        assert marks == [], (width, marks[:3])
        show(page, title)
        small = page.evaluate(
            """() => Array.from(document.querySelectorAll('#detail .d-acts :is(a, button)'))
                 .map((a) => { const r = a.getBoundingClientRect();
                   return [a.textContent, r.width, r.height]; })
                 .filter((x) => x[2] < 24 || x[1] < 24)"""
        )
        assert small == [], (width, small)


@pytest.mark.parametrize(("tab", "title"), BOTH)
def test_the_bar_names_the_row_and_stays(go: Callable[..., Any], tab: str, title: str) -> None:
    page = go(tab, 1280, 800)
    show(page, title)
    bar = page.locator("#detail .d-bar")
    assert title in bar.locator("h2.d-title").inner_text()
    assert page.locator("#detail .d-title").count() == 1
    page.evaluate("() => { document.querySelector('#detail').scrollTop = 400; }")
    top = page.evaluate(
        """() => document.querySelector('#detail .d-title').getBoundingClientRect().top
             - document.querySelector('#detail').getBoundingClientRect().top"""
    )
    assert 0 <= top < 20, top


@pytest.mark.parametrize(("tab", "title"), BOTH)
def test_the_arrow_keys_reach_every_control_of_the_panel(
    go: Callable[..., Any], tab: str, title: str
) -> None:
    page = go(tab)
    show(page, title)
    page.evaluate(
        "() => { const d = document.querySelector('#detail'); d.tabIndex = -1; d.focus(); }"
    )
    want = set(page.locator("#detail .d-acts :is(a, button)").all_text_contents())
    # the place by number: a late answer may draw the panel again meanwhile
    items = "[...document.querySelectorAll('#detail :is(a[href], button, summary, select, input)')]"
    here = f"""() => {{ window.at = {items}.indexOf(document.activeElement);
      return document.activeElement.textContent; }}"""
    out = "() => !document.querySelector('#detail').contains(document.activeElement)"
    seen = set()
    for _ in want:  # DESIGN 60: ↓ goes line by line, ← → along the line
        press(page, "ArrowDown")
        for key in ("ArrowLeft", "ArrowRight"):
            was = None
            while (now := page.evaluate(here)) != was:
                seen.add(now)
                was = now
                press(page, key)
                if page.evaluate(out):  # D080: ← from the leftmost goes back to the row
                    assert key == "ArrowLeft" and page.is_visible("#detail")
                    page.evaluate(f"() => {items}[window.at].focus()")
    assert want <= seen


def test_a_marks_date_sits_with_the_marks_and_a_stages_with_the_stage(
    go: Callable[..., Any],
) -> None:
    """ "starred Dec 9, 2026" under the "email" label read as something about the email."""
    page = go("people")
    show(page, "Rainier Ortega")  # starred, and emailed nine days ago
    marks = page.locator("#detail .d-keys + .d-trail").inner_text()
    stage = page.locator("#detail .d-stage .d-trail").inner_text()
    assert marks.startswith("starred Dec ") and "sent" not in marks, marks
    assert "sent Dec " in stage and "starred" not in stage, stage


# ---- contrast ------------------------------------------------------------------------------------

CONTRAST = """() => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const x = cv.getContext('2d', { willReadFrequently: true });
  const rgb = (c) => { x.clearRect(0, 0, 1, 1); x.fillStyle = c; x.fillRect(0, 0, 1, 1);
    return [...x.getImageData(0, 0, 1, 1).data]; };
  const lum = (c) => { const f = c.slice(0, 3).map((v) => { v /= 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]; };
  const under = (e) => { for (; e; e = e.parentElement) {
    const c = rgb(getComputedStyle(e).backgroundColor); if (c[3] > 250) return c; } return [255, 255, 255]; };
  const low = new Set();
  for (const e of document.querySelectorAll('.panel:not([hidden]) .grid *, #detail *')) {
    if (![...e.childNodes].some((n) => n.nodeType === 3 && /[^\\s·]/.test(n.data))) continue;
    if (!e.getClientRects().length) continue;
    const a = lum(rgb(getComputedStyle(e).color)), b = lum(under(e));
    const r = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (r < 4.5) low.add(r.toFixed(2) + ' ' + (e.className || e.tagName) + ' ' + e.textContent.slice(0, 20));
  }
  return [...low]; }"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize(("tab", "title"), BOTH)
def test_every_word_reads_at_aa(go: Callable[..., Any], tab: str, title: str, scheme: str) -> None:
    page = go(tab, scheme=scheme)
    show(page, title)
    assert page.evaluate(CONTRAST) == []
    # and with the cursor on a stage in the panel
    page.locator("#detail .d-stage .act").nth(1).focus()
    assert page.evaluate(CONTRAST) == []


# ---- the list ------------------------------------------------------------------------------------

LAST = """() => { const v = document.querySelector('#views').getBoundingClientRect();
  const foot = document.querySelector('.keys').getBoundingClientRect().top;
  return Array.from(document.querySelectorAll('.panel:not([hidden]) .grid tbody tr')).filter((r) => {
    const b = r.getBoundingClientRect(); return b.top < v.bottom - 0.5 && b.bottom > v.bottom + 0.5; })
    .map((r) => r.textContent.slice(0, 40)).concat(v.bottom > foot + 0.5 ? ['under the footer'] : []); }"""


@pytest.mark.parametrize("tab", ["deadlines", "people"])
@pytest.mark.parametrize(("width", "height"), [*SIZES, (1440, 871), (1440, 912)])
def test_the_footer_never_slices_a_row(
    go: Callable[..., Any], tab: str, width: int, height: int
) -> None:
    page = go(tab, width, height)
    page.wait_for_function(f"() => ({LAST})().length === 0")
    for _ in range(40):
        press(page, "ArrowDown")
    page.wait_for_function(f"() => ({LAST})().length === 0")
    page.evaluate("() => { document.querySelector('#views').scrollTop = 0; }")
    page.set_viewport_size({"width": width, "height": height - 37})
    page.wait_for_function(f"() => ({LAST})().length === 0")


def test_the_edge_follows_the_page_you_are_on(go: Callable[..., Any]) -> None:
    page = go("people", 1440, 871)
    margin = "() => document.querySelector('#views').style.marginBottom"
    page.wait_for_function(f"() => ({LAST})().length === 0 && ({margin})() !== ''")
    press(page, "3")
    page.wait_for_function(
        f"() => document.body.dataset.tab === 'deadlines' && ({LAST})().length === 0"
    )
    press(page, "4")  # Status has no table: it keeps its whole height
    page.wait_for_function(f"() => document.body.dataset.tab === 'status' && ({margin})() === ''")
    press(page, "1")
    page.wait_for_function(
        f"() => document.body.dataset.tab === 'people' && ({LAST})().length === 0"
        f" && ({margin})() !== ''"
    )


HEADS = """() => Array.from(document.querySelectorAll('.panel:not([hidden]) th')).map((t) => t.dataset.col)"""


def test_the_item_sits_beside_its_kind_and_open_after_it(go: Callable[..., Any]) -> None:
    page = go("deadlines")
    heads = page.evaluate(HEADS)
    want = ["star", "date", "left", "otype", "program", "open", "reach", "length", "link"]
    assert [h for h in heads if h in want] == want, heads
    assert page.locator("#panel-deadlines th.h-left").inner_text() == "left"
    cell = page.locator(f'#panel-deadlines tr:has-text("{R.FELLOW}") td.date')
    assert cell.inner_text() == "Jan 2, 4:00 PM"
    assert cell.locator(".dt-hour").inner_text().strip(", ") == "4:00 PM"
    link = page.locator(f'#panel-deadlines tr:has-text("{R.HACK}") td.links a')
    assert link.inner_text() == "↗" and link.get_attribute("aria-label") == "page"


def test_from_1920_getting_there_names_the_place(go: Callable[..., Any]) -> None:
    page = go("deadlines", 1920, 1080)
    cell = page.locator(f'#panel-deadlines tr:has-text("{R.FELLOW}") td.reach')
    assert cell.inner_text() == "flight · paid · Berkeley"


def test_group_names_are_as_strong_as_their_rows_and_share_the_dates_edge(
    go: Callable[..., Any],
) -> None:
    page = go("deadlines")
    got = page.evaluate(
        """() => { const g = document.querySelector('#panel-deadlines .grp-name');
             const s = getComputedStyle(g);
             const td = document.querySelector('#panel-deadlines tr[data-nav] td.date');
             const r = document.createRange(); r.selectNodeContents(td);
             return { size: parseFloat(s.fontSize), weight: Number(s.fontWeight), color: s.color,
               ink: getComputedStyle(document.body).color,
               edge: g.getBoundingClientRect().left - (td.getBoundingClientRect().left + 8) }; }"""
    )
    assert got["size"] == 13 and got["weight"] == 600 and got["color"] == got["ink"], got
    assert abs(got["edge"]) < 1, got


def test_a_fold_rows_cursor_fills_what_it_holds_and_nothing_else(go: Callable[..., Any]) -> None:
    by = ids_of(opp_items())
    page = go(
        "deadlines",
        state={
            "version": 2,
            "items": {by[R.HACK]: {"nfm": True, "nfm_at": "2026-12-10T12:00:00Z"}},
            "manual": [],
        },
    )
    row = page.locator("#panel-deadlines tr.nd-fold")
    row.locator("td").click()
    page.wait_for_function(
        "() => document.querySelector('#panel-deadlines tr.nd-fold td').tabIndex === 0"
    )
    got = page.evaluate(
        """() => { const td = document.querySelector('#panel-deadlines tr.nd-fold td');
             const bg = (n) => getComputedStyle(n).backgroundColor;
             const words = td.querySelector('.fold-label');
             return { td: bg(td), words: bg(words), text: words.textContent, all: td.textContent,
               edge: words.getBoundingClientRect().left + parseFloat(getComputedStyle(words).paddingLeft),
               date: document.querySelector('#panel-deadlines tr[data-nav] td.date').getBoundingClientRect().left + 8,
             }; }"""
    )
    assert got["words"] != got["td"], got
    assert got["text"] == "Not doing (1)", got
    assert got["all"].endswith(" · Enter lists them") or got["all"].endswith(" · Enter folds them")
    assert abs(got["edge"] - got["date"]) < 1, got


def test_starred_heads_the_people_who_left_as_every_group_is_headed(
    go: Callable[..., Any],
) -> None:
    page = go("starred")
    heads = page.locator("#panel-starred tr.grp .grp-name").all_inner_texts()
    assert heads == ["Not current UChicago faculty"], heads


# ---- People --------------------------------------------------------------------------------------

DEPT = """(name) => { const tr = Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))
    .find((r) => (r.querySelector('td.name') || {textContent: ''}).textContent === name);
  const td = tr && tr.querySelector('td.dept');
  if (!td) return null;
  return { text: td.textContent, cut: td.scrollWidth > td.clientWidth,
    said: td.getAttribute('aria-label') || td.textContent }; }"""


@pytest.mark.parametrize("tracked", [False, True], ids=["no-emails", "emails"])
@pytest.mark.parametrize("panel", [False, True], ids=["list", "panel-open"])
def test_the_lab_name_stays_in_the_table_at_1440(
    go: Callable[..., Any], panel: bool, tracked: bool
) -> None:
    """The prototype hid the department and lab column at 1440 with the details open; the lab is
    how the list is read, so it stays (and the explanation keeps at least its floor)."""
    page = go("people", 1440, **({} if tracked else {"state": None}))
    if panel:
        show(page, LAB_PERSON)
    got = page.evaluate(DEPT, LAB_PERSON)
    assert got and "Example Lab" in got["text"] and not got["cut"], got
    room = page.evaluate("() => document.querySelector('#panel-people td.research').clientWidth")
    assert room >= 216, room


def test_departments_are_whole_units_and_a_count(go: Callable[..., Any]) -> None:
    page = go("people", 1440)
    cells = page.locator("#panel-people td.dept").evaluate_all(
        "(ns) => ns.filter((n) => n.scrollWidth > n.clientWidth && n.textContent.includes(','))"
        ".map((n) => n.textContent)"
    )
    assert cells == []
    got = page.evaluate(DEPT, LAB_PERSON)
    assert "Physics" in got["said"], got  # the cell's name has every unit


@pytest.mark.parametrize(("width", "height"), SIZES)
def test_peoples_headers_are_one_line_and_whole(
    go: Callable[..., Any], width: int, height: int
) -> None:
    page = go("people", width, height)
    got = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-people th')).map((t) => ({
             text: t.textContent, cut: t.scrollWidth > t.clientWidth,
             lines: t.querySelectorAll('.th-sub').length }))"""
    )
    assert [g for g in got if g["cut"] or g["lines"]] == [], got
    heads = [re.sub(r" [↑↓]$", "", g["text"]) for g in got]
    assert "undergrads" in heads and "lab page email" in heads, heads
    assert "email" not in heads, heads  # two columns must not both read "email"
