"""Combined QA (DESIGN 50) on Opportunities and Funded: the kind column outranks getting there
and length, Funded's covers keep "travel" whenever getting there is off screen, a title keeps
its 32-character floor with a stage and a length word beside it, and a fold row's cursor fills
only its words.

Headless Chromium; invented programs and readings only (test_reach_browser's fixture).
"""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import test_reach_browser as R
from v6_helpers import Loaded, launch, open_url, press, ready, write

pytestmark = pytest.mark.browser

LONG = R.INSIGHT  # "Fake Insight Day With An Uncommonly Long Name So Its Length Word ..."


def cqa_items() -> list[Any]:
    out = R.items()
    # the long title is funded too (travel on its catalogue entry), so Funded has a row with a
    # stage and a length word beside a long title
    return [replace(i, category="travel") if i.title == LONG else i for i in out]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    its = cqa_items()
    return write(tmp_path_factory.mktemp("cqa-opps") / "site", its, reach=(R.rows(its), R.CONFIG))


def ids() -> dict[str, str]:
    return {i.title: i.id for i in cqa_items()}


def state(**extra: Any) -> dict[str, Any]:
    by = ids()
    items: dict[str, Any] = {
        by[LONG]: {"app": "applied", "dates": {"applied": "2026-12-10T12:00:00Z"}},
    }
    items.update(extra)
    return {"version": 2, "items": items, "manual": []}


def opened(
    browser: Any,
    url: str,
    *,
    width: int = 1440,
    scheme: str = "light",
    hash_: str = "#deadlines",
    st: dict[str, Any] | None = None,
) -> Loaded:
    got = open_url(
        browser,
        url + hash_,
        width=width,
        color_scheme=scheme,
        clock=R.CLOCK,
        state=st if st is not None else state(),
        timezone_id="America/Chicago",
    )
    ready(got.page)
    return got


def open_panel(page: Any) -> None:
    page.locator("#panel-deadlines td.program").first.click()
    press(page, "Enter")
    page.wait_for_function("() => !document.querySelector('#detail').hidden")


HEADS = """() => Array.from(document.querySelectorAll('#panel-deadlines th')).map((t) => t.dataset.col)"""

CASES = [
    (hash_, width, panel)
    for hash_ in ("#deadlines", "#funded")
    for width in (1280, 1440, 1920)
    for panel in (False, True)
]


@pytest.mark.parametrize(("hash_", "width", "panel"), CASES)
def test_kind_outranks_getting_there_and_length(
    browser: Any, site: Path, hash_: str, width: int, panel: bool
) -> None:
    """At 1280 kind went while getting there stayed; at 1920 with the panel open kind went
    while length (the lowest priority) stayed. Kind leaves last of the three."""
    got = opened(browser, site.as_uri(), width=width, hash_=hash_)
    if panel:
        open_panel(got.page)
    heads = got.page.evaluate(HEADS)
    if "reach" in heads or "length" in heads:
        assert "otype" in heads, heads
    if "length" in heads:
        assert "reach" in heads, heads
    if not panel:
        assert "otype" in heads, heads  # DESIGN 48: kind leaves only with the panel open
    assert got.errors == []
    got.context.close()


COVERS = """() => Array.from(document.querySelectorAll('#panel-deadlines tr[data-nav]')).map((tr) => ({
  title: (tr.querySelector('td.program') || {textContent: ''}).textContent,
  reach: !!tr.querySelector('td.reach'),
  perks: (tr.querySelector('td.perks') || {textContent: ''}).textContent,
  label: (tr.querySelector('td.perks') || {getAttribute: () => ''}).getAttribute('aria-label')}))"""


@pytest.mark.parametrize(("width", "panel"), [(w, p) for w in (1280, 1440, 1920) for p in (0, 1)])
def test_funded_covers_keep_travel_while_getting_there_is_off_screen(
    browser: Any, site: Path, width: int, panel: int
) -> None:
    """Covers dropped "travel" whenever the reading had a fare, even with getting there off
    screen: 111 Funded rows read "Covers: nothing stated"."""
    got = opened(browser, site.as_uri(), width=width, hash_="#funded")
    if panel:
        open_panel(got.page)
    rows = got.page.evaluate(COVERS)
    funded = [r for r in rows if r["title"].startswith(R.FUNDED)]
    assert funded, rows
    for r in funded:
        if r["reach"]:
            assert "travel" not in r["perks"]
            # re-QA: the travel getting there states is still read out, never "nothing stated"
            assert "travel" in r["label"] and "getting there: " in r["label"], r
            assert "nothing stated" not in r["label"], r
        else:
            assert "travel" in r["perks"] and "nothing stated" not in r["label"], r
    assert got.errors == []
    got.context.close()


@pytest.fixture(scope="module")
def part_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The funded row's reading says travel is partly paid ("travel (part)")."""
    from v6_helpers import patch_items

    its = cqa_items()
    out = tmp_path_factory.mktemp("cqa-part") / "site"
    index = write(out, its, reach=(R.rows(its), R.CONFIG))

    def part(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"].startswith(R.FUNDED):
                it["assessment"] = {
                    **(it.get("assessment") or {}),
                    "perks": [
                        {"kind": "travel", "value": "partial", "quote": "Some travel is paid"}
                    ],
                }

    patch_items(out, part)
    return index


def test_partial_travel_reads_one_bracket(browser: Any, part_site: Path) -> None:
    """Re-QA 2 (nit): "Covers: travel (part) (getting there: …)" read two brackets in a row."""
    got = opened(browser, part_site.as_uri(), width=1920, hash_="#funded")
    rows = [r for r in got.page.evaluate(COVERS) if r["title"].startswith(R.FUNDED)]
    assert rows and all(r["reach"] for r in rows), rows
    for r in rows:
        assert "travel (part; getting there: " in r["label"], r
        assert ") (" not in r["label"], r
    assert got.errors == []
    got.context.close()


FLOOR_AT = """(n) => {
  const out = [];
  for (const td of document.querySelectorAll('#panel-deadlines td.program')) {
    const pt = td.querySelector('.pt') || td;
    const title = pt.firstChild ? pt.firstChild.textContent : '';
    const probe = document.createElement('span');
    probe.textContent = title.slice(0, n);
    probe.style.cssText = 'position:absolute; visibility:hidden; white-space:nowrap';
    td.appendChild(probe);
    const need = probe.getBoundingClientRect().width;
    probe.remove();
    out.push({title, text: td.textContent, len: !!td.querySelector('.t-len'),
              fits: pt.getBoundingClientRect().width + 0.5 >= need});
  }
  return out; }"""

PLAIN = {"version": 2, "items": {}, "manual": []}
WIDTHS = [(h, w, p) for h in ("#deadlines", "#funded") for w in (1280, 1440, 1920) for p in (0, 1)]


@pytest.mark.parametrize(("hash_", "width", "panel"), WIDTHS)
def test_a_title_keeps_its_floor_and_a_stage_takes_the_length_words_place(
    browser: Any, site: Path, hash_: str, width: int, panel: int
) -> None:
    """Funded at 1440 cut titles to 22-24 characters ("Skyward bootcamp for u… · submitted ·
    12 d"); the fix measured the widest row, stage and length word included, so one stage row
    took getting there off Opportunities at 1440 (re-QA). A plain row keeps 32 characters and
    its length word; a row with a stage keeps the stage whole in the length word's place and at
    least 24 characters of its title."""
    got = opened(browser, site.as_uri(), width=width, hash_=hash_)
    if panel:
        open_panel(got.page)
    page = got.page
    for row in page.evaluate(FLOOR_AT, 32):
        if not row["title"].startswith("Fake Insight Day"):
            assert row["fits"], row
    long = [r for r in page.evaluate(FLOOR_AT, 24) if r["title"].startswith("Fake Insight Day")]
    assert long and long[0]["fits"], long
    heads = page.evaluate(HEADS)
    if "status" not in heads:
        assert "submitted" in long[0]["text"] and not long[0]["len"], long
    assert got.errors == []
    got.context.close()


@pytest.mark.parametrize(("hash_", "width", "panel"), WIDTHS)
def test_one_stage_row_never_takes_a_column_away(
    browser: Any, site: Path, hash_: str, width: int, panel: int
) -> None:
    """Re-QA: one Skyward row ("…university " · submitted · 12 d) set the item floor for 944 rows,
    and getting there left Opportunities at 1440 for want of about 15px."""
    sets = []
    for st in (state(), PLAIN):
        got = opened(browser, site.as_uri(), width=width, hash_=hash_, st=st)
        if panel:
            open_panel(got.page)
        sets.append([c for c in got.page.evaluate(HEADS) if c != "status"])
        assert got.errors == []
        got.context.close()
    assert sets[0] == sets[1], sets


def test_the_length_word_joins_the_item_whenever_its_column_is_gone(
    browser: Any, site: Path
) -> None:
    """With getting there gone too (1280, the panel open) the length word was lost: it joined
    the item only while getting there was on screen."""
    got = opened(browser, site.as_uri(), width=1280)
    open_panel(got.page)
    heads = got.page.evaluate(HEADS)
    assert "length" not in heads and "reach" not in heads, heads
    rows = got.page.evaluate(FLOOR_AT, 32)
    tails = [r for r in rows if r["len"]]
    assert tails, rows
    assert not [r for r in tails if r["title"].startswith("Fake Insight Day")]
    assert got.errors == []
    got.context.close()


@pytest.fixture(scope="module")
def covers_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """40 invented funded programs whose covers run from one word to several perks."""
    from v6_helpers import patch_items

    its = R.items(extra=40)
    out = write(tmp_path_factory.mktemp("cqa-cov") / "site", its, reach=(R.rows(its), R.CONFIG))
    perks = [
        {"kind": "travel", "value": "partial"},
        {"kind": "stipend", "value": "full", "amount": "$7,400"},
        {"kind": "housing", "value": "full"},
        {"kind": "credits", "value": "full"},
        {"kind": "prize", "value": "full", "amount": "$1,000"},
    ]

    # as on the real list: most cells one word, a few long (p90 204px)
    shapes = [[0], [1], [0], [2], [0], [3], [0, 2], [1, 2], [2, 3], [0, 1, 2, 3, 4]]

    def patch(rows_: list[dict[str, Any]]) -> None:
        for n, r in enumerate(x for x in rows_ if x["title"].startswith("Fake bulk")):
            r["assessment"] = {"funded": True, "perks": [perks[k] for k in shapes[n % 10]]}

    patch_items(out.parent, patch)
    return out


CUT_COVERS = """() => { const tds = Array.from(document.querySelectorAll('#panel-deadlines td.perks'))
  .filter((td) => td.textContent.trim());
  return [tds.length, tds.filter((td) => td.scrollWidth > td.clientWidth + 1).length,
          (document.querySelector('#panel-deadlines th[data-col="perks"]') || {}).offsetWidth]; }"""


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_covers_narrow_only_as_far_as_nine_in_ten_stay_whole(
    browser: Any, covers_site: Path, width: int
) -> None:
    """Re-QA: covers narrowed 240 -> 150 to keep kind, cutting 315 of 913 cells (280 with
    travel); at 1280 kind left anyway, so the cut bought nothing."""
    got = opened(browser, covers_site.as_uri(), width=width, hash_="#funded")
    n, cut, w = got.page.evaluate(CUT_COVERS)
    assert n and cut <= n // 10, (n, cut, w)
    assert got.errors == []
    got.context.close()


DEEP = """() => {
  const probe = document.createElement('div');
  probe.style.background = 'var(--cursor-fill)';
  document.body.appendChild(probe);
  const deep = getComputedStyle(probe).backgroundColor;
  probe.remove();
  const td = document.querySelector('#panel-deadlines tr[data-key="fold:starred"] td');
  const wide = Array.from(td.querySelectorAll('*')).concat([td])
    .filter((n) => getComputedStyle(n).backgroundColor === deep)
    .map((n) => n.getBoundingClientRect().width);
  return {focused: document.activeElement === td, deep: wide, td: td.getBoundingClientRect().width,
          text: td.textContent}; }"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_fold_rows_cursor_fills_its_words_not_the_row(
    browser: Any, site: Path, scheme: str
) -> None:
    """D075: the deep fill is only where the cursor is, never along a whole row.
    The passed-stars fold is one cell across every column, so its fill was the full width."""
    by = ids()
    st = state(**{by[R.HACK]: {"star": True}})
    got = opened(browser, site.as_uri(), scheme=scheme, st=st)
    page = got.page
    # the starred row's date passes: the clock moves past it
    page.clock.set_fixed_time(R.CLOCK.replace(day=28))
    page.reload()
    ready(page)
    page.locator('#panel-deadlines tr[data-key="fold:starred"] td').click()
    got_ = page.evaluate(DEEP)
    assert got_["focused"], got_
    assert len(got_["deep"]) == 1, got_
    assert got_["deep"][0] < got_["td"] / 2, got_
    assert got.errors == []
    got.context.close()


def test_a_jump_to_a_folded_star_lists_the_fold_and_lands_on_it(browser: Any, site: Path) -> None:
    """Re-QA: a jump (To do's Enter, a link to #item=…) to a starred program under "▸ N starred
    have passed" left the cursor on the first row: the fold still hid it."""
    by = ids()
    st = state(**{by[R.HACK]: {"star": True}})
    got = opened(browser, site.as_uri(), st=st)
    page = got.page
    page.clock.set_fixed_time(R.CLOCK.replace(day=28))
    page.reload()
    ready(page)
    # D038 (DESIGN 57): the complete table holds it too, so its group there is folded first
    while page.locator("#panel-deadlines td[data-action=fold-dl][aria-expanded=true]").count():
        page.locator("#panel-deadlines td[data-action=fold-dl][aria-expanded=true]").first.click()
    assert page.locator(f'#panel-deadlines tr[data-parent="{by[R.HACK]}"]').count() == 0
    assert page.locator(f'#panel-deadlines tr[data-key="{by[R.HACK]}"]').count() == 0
    page.evaluate("(id) => { location.hash = '#item=' + id; }", by[R.HACK])
    page.wait_for_function(
        "(id) => (document.querySelector('#panel-deadlines tr.sel') || {dataset: {}}).dataset.key === id",
        arg="star:" + by[R.HACK],
    )
    assert got.errors == []
    got.context.close()


def open_reading(score: int, low: bool) -> dict[str, Any]:
    return {
        "open_score": score,
        "open_label": "x",
        "open_reason": "x",
        "provenance": "page",
        "confidence": "low" if low else "high",
        "perks": [],
    }


@pytest.fixture(scope="module")
def fy_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from v6_helpers import patch_items

    its = cqa_items()
    out = write(tmp_path_factory.mktemp("cqa-fy") / "site", its, reach=(R.rows(its), R.CONFIG))

    def patch(rows_: list[dict[str, Any]]) -> None:
        for r in rows_:
            if r["title"] == R.FELLOW:  # listed "yes", read "4 likely" with low confidence
                r["assessment"] = open_reading(4, True)
            elif r["title"] == R.HACK:  # listed "no", read "unclear": the list says "–"
                r["first_year"] = "no"
                r["assessment"] = open_reading(3, False)
            elif r["title"] == R.SUMMIT:  # listed "unclear", read "1 no"
                r["first_year"] = "unclear"
                r["assessment"] = open_reading(1, False)

    patch_items(out.parent, patch)
    return out


def test_the_docs_copy_says_first_years_as_the_list_does(browser: Any, fy_site: Path) -> None:
    """The list said "–" where the copy said "yes" on 51 rows, "1 no" against "unclear" on 6, and
    the copy dropped the low-confidence mark ("~4 likely" in the list, plain "yes" copied). One
    program is a document to write in now (DESIGN 61); the words stand in the copy of the list."""
    got = open_url(
        browser,
        fy_site.as_uri() + "#deadlines",
        width=1440,
        clock=R.CLOCK,
        state=state(),
        init=R.RICH,
        timezone_id="America/Chicago",
    )
    page = got.page
    ready(page)
    opens = R.by_title(page, "open")
    want = {R.FELLOW: "~4 likely (low confidence)", R.HACK: "unclear", R.SUMMIT: "1 no"}
    assert opens[R.FELLOW].endswith("4 likely") and opens[R.HACK] == "–"
    assert opens[R.SUMMIT] == "1 no"
    R.focus_row(page, R.FELLOW)
    page.keyboard.press("Shift+C")
    page.keyboard.press("Shift+C")  # twice: the whole list, as a table
    page.wait_for_timeout(50)
    head, *lines = [ln.split("\t") for ln in R.rich(page)[-1]["text"].split("\n") if "\t" in ln]
    at = head.index("First-years")
    for title, word in want.items():
        said = [ln[at] for ln in lines if ln[0].startswith(title[:40])]
        assert said and said[0].startswith(word), (title, lines)
    # the paste table's inline styles are built off-page, where the page's CSP reports them
    assert [e for e in got.errors if not e.startswith("Applying inline style")] == []
    got.context.close()


@pytest.fixture(scope="module")
def undated_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from v6_helpers import patch_items

    its = cqa_items()
    out = write(tmp_path_factory.mktemp("cqa-nd") / "site", its, reach=(R.rows(its), R.CONFIG))

    def patch(rows_: list[dict[str, Any]]) -> None:
        for r in rows_:
            if r["title"] == R.MYSTERY:
                r.update(deadline=None, deadline_kind="none")

    patch_items(out.parent, patch)
    return out


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_an_undated_program_is_not_announced_in_the_list_as_in_the_panel(
    browser: Any, undated_site: Path, width: int
) -> None:
    """The list said "no date" (and grouped it under "No date yet") while the panel and the Docs
    copy said "Not announced". One word, the lead's: "not announced"."""
    by = ids()
    st = state(**{by[R.MYSTERY]: {"star": True}})
    got = opened(browser, undated_site.as_uri(), width=width, st=st)
    page = got.page
    dates = R.by_title(page, "date")
    assert dates[R.MYSTERY] == "not announced"
    clipped = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-deadlines td.date'))
              .filter((td) => td.scrollWidth > td.clientWidth).map((td) => td.textContent)"""
    )
    assert clipped == []
    R.panel_of(page, R.MYSTERY)
    assert R.facts_of(page)["when"] == "not announced"
    heads = page.locator("#panel-deadlines tr.grp .grp-name").all_inner_texts()
    assert "No date yet" not in heads
    assert got.errors == []
    got.context.close()
