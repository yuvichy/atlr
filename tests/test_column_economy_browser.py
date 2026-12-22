"""Column economy on Opportunities and Funded (DESIGN.md 36, plan P4).

Readable means well separated, not less; repetition and "?" marks are clutter. A column that says something
on only a few rows (mentor, stage, your x) gives its width to the item; its words follow the
title, stage words first and whole. The item's tail no longer repeats the date and open columns,
and "3 ?" is a dim "–".

Headless Chromium on a file:// site with fake data; the clock is pinned to Thu 17 Dec 2026.
"""

from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, person, program
from v6_helpers import Loaded, details, launch, open_url, patch_items, press, ready, write

from atelier.models import DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser

WIDTHS = [1280, 1440, 1920]
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)

PLAIN = [f"Fake summer program {n:02d}" for n in range(34)]
LONG_APP = (
    "Fake application program with a title long enough to fill the whole item column at any "
    "width, about undergraduate research across several departments and summers"
)
LONG_STAR = (
    "Starred fake fellowship whose title is far too long to fit in the item column at 1920 "
    "even before any words follow it, as some real listings are"
)
MENTOR = "Mentor-needed fake award"
ROUTED = "Fake route-to-funding award"
WHY_DATE = "Fake safety fellowship"
WHY_ELIG = "Fake ML residency"
WHY_ROLL = "Fake quant program"
LAKEMONT = "Lakemont Summer Undergraduate Research Program (LSURP) 2027"
COMMONS = "Fake commons scholars"
# a listing's rules, three of them about a mentor (one shortens to "needs a mentor")
COMMONS_RULES = (
    "faculty mentor needed",
    "Students assisting their faculty mentor with a lab or studio project of their own choosing",
    (
        "Second- and third-years helping out on a project a faculty mentor runs, in any field, "
        "are welcome to ap"
    ),
)
FUNDED = [f"Fake travel grant {n:02d}" for n in range(11)]
FAN = "Ada Fakeperson"

REASONS = {
    WHY_DATE: "tide tables · first-year: unclear · closes Dec 31",
    WHY_ELIG: "ice · first-year eligible · funded · on Jan 3?",
    WHY_ROLL: "looms & dyes · first-year: unclear · rolling",
    LAKEMONT: "kite design and other flying things · first-year: unclear · funded · closes Jan 20",
    FUNDED[0]: "funded travel · first-year eligible · funded · closes Jan 6",
}


def _day(n: int) -> date:
    return TODAY + timedelta(days=n)


def items() -> list[Opportunity]:
    real = DeadlineKind.REAL

    def dated(title: str, n: int, kind: OppType = OppType.POSITION, **kw: Any) -> Opportunity:
        return program(title, kind, deadline=_day(n), deadline_kind=real, **kw)

    out = [dated(t, 8 + n) for n, t in enumerate(PLAIN)]
    out += [
        dated(LONG_APP, 9),
        dated(LONG_STAR, 12),
        dated(MENTOR, 14, restrictions=("Faculty mentor needed for all applicants",)),
        dated(ROUTED, 15, OppType.FUNDING),
        dated(WHY_DATE, 14),
        dated(WHY_ELIG, 17),
        dated(WHY_ROLL, 18),
        dated(LAKEMONT, 34, restrictions=("faculty mentor needed", "US citizen / PR")),
        dated(COMMONS, 35, restrictions=COMMONS_RULES),
    ]
    out += [dated(t, 20 + n, OppType.FUNDING) for n, t in enumerate(FUNDED)]
    out.append(person(FAN, "physics", 0.9))
    return out


def ids() -> dict[str, str]:
    return {i.title: i.id for i in items()}


def _open(score: int, label: str) -> dict[str, Any]:
    return {"open_score": score, "open_label": label, "confidence": "high"}


def _patch(rows: list[dict[str, Any]]) -> None:
    by = {r["title"]: r for r in rows}
    # most readings say nothing about first-years (as on real listings), a few say something
    for n, r in enumerate(rows):
        if r["type"] != "lab":
            r["assessment"] = _open(3, "unclear") if n % 4 else _open(5, "open")
    by[PLAIN[1]]["assessment"] = _open(1, "not open")
    by[PLAIN[2]]["assessment"] = _open(4, "likely open")
    for title, why in REASONS.items():
        by[title]["rec_why"] = why
    by[LONG_APP].update({"application": True, "stage": "not_started"})
    for t in [LAKEMONT, *FUNDED]:
        by[t]["assessment"] = dict(
            by[t]["assessment"], funded=True, perks=[{"kind": "travel", "value": "full"}]
        )
    by[FAN]["extras"] = {"funding_routes": [by[ROUTED]["id"]]}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("columns") / "site"
    write(out, items())
    patch_items(out, _patch)
    return out


def state() -> dict[str, Any]:
    i = ids()
    star = {"star": True, "star_at": "2026-12-16T10:00:00Z"}
    return {
        "version": 2,
        "items": {
            i[LONG_STAR]: dict(star, app="applied"),
            i[FAN]: dict(star),
        },
    }


Opener = Callable[..., Any]


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(hash_: str = "#deadlines", width: int = 1440) -> Any:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            width=width,
            state=state(),
            init=NOTICES,
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded.page

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def heads(page: Any) -> list[str]:
    out: list[str] = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) thead th')]"
        ".map((t) => t.dataset.col)"
    )
    return out


def item_cell(page: Any, title: str) -> Any:
    return page.locator(".panel:not([hidden]) tr[data-nav] td.program", has_text=title).first


CELLS = """() => [...document.querySelectorAll('.panel:not([hidden]) tbody tr[data-nav]')]
  .filter((r) => !r.classList.contains('fold-row'))
  .map((r) => [...r.children].map((td) => (td.innerText || '').trim()))"""


def all_shown(page: Any) -> None:
    """Open the fold under the dated groups (if any), so every row is on screen."""
    fold = page.locator(".panel:not([hidden]) tr.fold-row td.fold[aria-expanded=false]")
    if fold.count():
        fold.first.click()
        page.wait_for_selector(".panel:not([hidden]) tr.fold-row td.fold[aria-expanded=true]")


# ---- 1. no shown column is empty on every row -------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("tab", ["deadlines", "funded"])
def test_no_shown_column_is_empty_in_every_rendered_row(
    opener: Opener, tab: str, width: int
) -> None:
    page = opener("#" + tab, width)
    cols = heads(page)
    rows = page.evaluate(CELLS)
    assert rows, "no rows rendered"
    # "star" is the x key's own cell, a control like a checkbox, not a column of data
    empty = [
        c for n, c in enumerate(cols) if c != "star" and all(not r[n] for r in rows if n < len(r))
    ]
    assert empty == [], empty


@pytest.mark.parametrize("width", WIDTHS)
def test_mentor_stage_and_your_x_are_sparse_columns(opener: Opener, width: int) -> None:
    page = opener("#deadlines", width)
    cols = heads(page)
    # each says something on one or two rows of forty-odd: its words go to the item instead
    assert "mentor" not in cols and "status" not in cols and "starred" not in cols, cols
    assert "program" in cols


def test_a_narrowed_list_brings_a_sparse_column_back(opener: Opener) -> None:
    page = opener("#deadlines", 1440)
    page.fill("#search", "Mentor-needed")
    page.wait_for_function(
        "() => document.querySelectorAll('.panel:not([hidden]) tr[data-nav]:not(.fold-row)')"
        ".length === 1"
    )
    assert "mentor" in heads(page)
    cell = item_cell(page, MENTOR)
    # the column says it: the item does not say it a second time
    assert "mentor" not in cell.inner_text().replace(MENTOR, "")


# ---- 2. the sparse columns' words follow the title --------------------------------------------


def test_a_hidden_mentor_column_leaves_its_words_in_the_item(opener: Opener) -> None:
    page = opener("#deadlines", 1440)
    tail = item_cell(page, MENTOR).inner_text().replace(MENTOR, "")
    # the listing's own rule says it, so the check's "needs a mentor" is not added beside it
    assert "Faculty mentor needed for all applicants" in tail
    assert "needs a mentor" not in tail


def test_a_hidden_mentor_column_leaves_one_mentor_tag(opener: Opener) -> None:
    """QA P4 #4: with the column gone, its tags no longer say "mentor" two or three times."""
    page = opener("#deadlines", 1440)
    tags = item_cell(page, COMMONS).evaluate(
        "(td) => [...td.querySelectorAll('.tag')].map((t) => t.textContent)"
    )
    assert [t for t in tags if "mentor" in t.lower()] == ["faculty mentor needed"], tags


def open_details(page: Any, title: str) -> str:
    """Put the cursor on the row with the keyboard and open its details (i)."""
    press(page, "Home")
    for _ in range(80):
        name = page.evaluate(
            "() => { const p = document.querySelector('.panel:not([hidden]) tr.sel td.program');"
            " return p ? p.textContent : ''; }"
        )
        if name.startswith(title):
            break
        press(page, "ArrowDown")
    else:
        raise AssertionError(f"{title} not reachable")
    details(page)
    page.wait_for_selector("#detail:not([hidden]) .d-body")
    text: str = page.locator("#detail").inner_text()
    return text


def test_your_x_lives_in_the_details(opener: Opener) -> None:
    page = opener("#deadlines", 1440)
    # P5 fixed the copy error "for 1 people"
    assert "A funding route for 1 person (1 starred)" in open_details(page, ROUTED)


@pytest.mark.parametrize("width", WIDTHS)
def test_stage_words_stay_whole_whatever_the_title(opener: Opener, width: int) -> None:
    page = opener("#deadlines", width)
    for title, words in ((LONG_APP, "not started"), (LONG_STAR, "submitted")):
        cell = item_cell(page, title[:40])
        got = cell.evaluate(
            """(td) => {
              const s = td.querySelector('.ps'); const t = td.querySelector('.pt');
              if (!s) return null;
              const box = td.getBoundingClientRect(), r = s.getBoundingClientRect();
              const lead = document.createRange();
              lead.setStart(s.querySelector('.sep').firstChild, 0);
              lead.setEnd(s.querySelector('.sep').firstChild, 1);
              return {text: s.textContent.replace(/^ · /, ''), whole: s.scrollWidth <= s.clientWidth + 1,
                      spaced: lead.getBoundingClientRect().width > 1,
                      inside: r.right <= box.right + 1 && r.width > 0,
                      titleCut: t.scrollWidth > t.clientWidth + 1};
            }"""
        )
        assert got is not None, f"no stage words in {title!r}"
        assert got["text"] == words
        assert got["whole"] and got["inside"], got
        assert got["spaced"], got  # " · " keeps its leading space at the flex item's start
        assert got["titleCut"], got  # the long title is what gave way


# ---- 3. the title before the tail -------------------------------------------------------------


TITLES = """() => [...document.querySelectorAll('.panel:not([hidden]) td.program .pcell')].map((c) => {
  const t = c.querySelector('.pt'), w = c.querySelector('.pw');
  const ch = parseFloat(getComputedStyle(t).fontSize) * 0.5;
  return {title: t.textContent, cut: t.scrollWidth > t.clientWidth + 1,
          width: t.getBoundingClientRect().width, cell: c.getBoundingClientRect().width,
          tail: w ? w.getBoundingClientRect().width : 0, ch};
})"""


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("tab", ["deadlines", "funded"])
def test_no_title_is_cut_while_its_tail_shows(opener: Opener, tab: str, width: int) -> None:
    page = opener("#" + tab, width)
    for t in page.evaluate(TITLES):
        if t["cut"]:
            assert t["tail"] < 1, t  # the tail gave way first, all of it
            assert t["width"] >= min(t["cell"], 32 * t["ch"]) - 1, t


@pytest.mark.parametrize("width", [1440, 1480, 1528, 1616])
def test_fred_hutch_title_comes_before_its_tags_on_funded_at_1440(
    opener: Opener, width: int
) -> None:
    """P4 QA: the title comes before its tags. With P7's 224px sidebar (DESIGN.md 39) and P15's
    160px kind column (DESIGN.md 47, was 112) the item column at 1440 is 406px, 80px short of
    the whole title: its tags give way first, all of them, and the title is whole from 1616
    (1440 plus the sidebar's 40px, the kind column's 48px and the copy column's 88px, DESIGN 61)."""
    page = opener("#funded", width)
    cell = item_cell(page, LAKEMONT)
    got = cell.evaluate(
        "(td) => { const t = td.querySelector('.pt') || td, w = td.querySelector('.pw');"
        " return {cut: t.scrollWidth > t.clientWidth + 1,"
        " tail: w ? w.getBoundingClientRect().width : 0}; }"
    )
    if width >= 1616:
        assert got["cut"] is False, got
    if got["cut"]:
        assert got["tail"] < 1, got  # the tags gave way before the title
    assert cell.inner_text().startswith(LAKEMONT[:40])


# ---- 3b. the tail shows whole-ish or not at all, set like the plain rows (QA P4 #1-3) ---------


TAIL_IN = """([title, room]) => {
  const td = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav] td.program')]
    .find((c) => c.textContent.startsWith(title));
  const cell = td.querySelector('.pcell'), pt = td.querySelector('.pt'), pw = td.querySelector('.pw');
  const ps = td.querySelector('.ps');
  const lead = pt.getBoundingClientRect().width + (ps ? ps.getBoundingClientRect().width : 0);
  cell.style.width = (lead + room) + 'px';
  // a part is on screen if any of it lies inside the tail's clip box; whole if all of it does
  const clip = (pw.querySelector('.pwi') || pw).getBoundingClientRect();
  const seen = (s) => { const r = s.getBoundingClientRect();
    return s.checkVisibility({visibilityProperty: true}) && r.width > 0.5 &&
      r.left < clip.right - 0.5 && r.right > clip.left + 0.5 &&
      r.top < clip.bottom - 0.5 && r.bottom > clip.top + 0.5; };
  const whole = (s) => { const r = s.getBoundingClientRect();
    return r.left >= clip.left - 0.5 && r.right <= clip.right + 0.5 &&
      r.top >= clip.top - 0.5 && r.bottom <= clip.bottom + 0.5 && s.scrollWidth <= s.clientWidth + 1; };
  const shown = [...pw.querySelectorAll('span:not(.pwi)')].filter((s) => s.textContent.trim() && seen(s));
  const parts = [...pw.querySelectorAll('.t-why, .tag')].filter(seen);
  const out = {pw: pw.getBoundingClientRect().width, shown: shown.map((s) => s.textContent),
               tags: parts.filter((s) => s.matches('.tag')).map((s) => ({t: s.textContent, whole: whole(s)})),
               why: parts.filter((s) => s.matches('.t-why')).map((s) => ({t: s.textContent,
                 cut: s.scrollWidth > s.clientWidth + 1 || !whole(s),
                 ellipsis: getComputedStyle(s.closest('.pp') || s).textOverflow})),
               ch: parseFloat(getComputedStyle(pw).fontSize) * 0.6};
  cell.style.width = '';
  return out;
}"""


@pytest.mark.parametrize("room", [2, 12, 30, 45])
def test_a_tail_too_narrow_for_a_word_shows_nothing(opener: Opener, room: int) -> None:
    """No "· …", "×…" or "…" stub after a title that left the tail a sliver."""
    page = opener("#deadlines", 1440)
    got = page.evaluate(TAIL_IN, [MENTOR, room])
    assert got["pw"] < 8 * got["ch"], got
    assert got["shown"] == [], got


def test_a_tag_shows_whole_when_it_fits(opener: Opener) -> None:
    page = opener("#deadlines", 1440)
    got = page.evaluate(TAIL_IN, [MENTOR, 420])
    assert got["tags"] == [{"t": "Faculty mentor needed for all applicants", "whole": True}], got


@pytest.mark.parametrize("room", [70, 140, 200])
def test_a_tag_that_does_not_fit_whole_is_not_shown_in_part(opener: Opener, room: int) -> None:
    """QA P4 #1: "× only: 2…" reads as another rule, and "× only: …" loses what it restricts."""
    page = opener("#deadlines", 1440)
    got = page.evaluate(TAIL_IN, [MENTOR, room])
    assert got["pw"] >= 8 * got["ch"], got  # wide enough that the 8ch rule is not what hides it
    assert got["shown"] == [], got


@pytest.mark.parametrize("title", [LAKEMONT, COMMONS, MENTOR])
@pytest.mark.parametrize("tab", ["deadlines", "funded"])
def test_no_tag_is_ever_cut_whatever_the_room(opener: Opener, tab: str, title: str) -> None:
    page = opener("#" + tab, 1440)
    if not page.locator(".panel:not([hidden]) td.program", has_text=title).count():
        pytest.skip(f"{title} is not on {tab}")
    for room in range(10, 600, 7):
        got = page.evaluate(TAIL_IN, [title, room])
        assert all(t["whole"] for t in got["tags"]), (room, got)


def test_a_long_why_still_cuts_with_an_ellipsis_and_its_tags_drop(opener: Opener) -> None:
    """The why is prose, so a cut keeps most of it; the tags after it go whole. DESIGN 51: a why
    of a word or two ("ML") is a tag like the others, whole or not there."""
    page = opener("#deadlines", 1440)
    full = page.evaluate(TAIL_IN, [LAKEMONT, 2000])
    assert full["why"] and not full["why"][0]["cut"] and full["tags"], full
    got = page.evaluate(TAIL_IN, [LAKEMONT, 8 * full["ch"] + 12])
    assert [w["t"] for w in got["why"]] == [full["why"][0]["t"]], got
    assert got["why"][0]["cut"] and got["why"][0]["ellipsis"] == "ellipsis", got
    assert got["tags"] == [], got


DOTS = """(titles) => titles.map((title) => {
  const td = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav] td.program')]
    .find((c) => c.textContent.startsWith(title));
  const dot = td.querySelector('.sep') || td.querySelector('.t-why');
  return getComputedStyle(dot).color;
})"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_item_cell_sets_its_dot_alike(opener: Opener, scheme: str) -> None:
    """The flex rows' " · " is the plain rows' why dot (ink-2), not --faint (2:1)."""
    page = opener("#deadlines", 1440)
    page.emulate_media(color_scheme=scheme)
    flex_tag, flex_stage, plain = page.evaluate(DOTS, [MENTOR, LONG_APP[:40], WHY_DATE])
    assert flex_tag == flex_stage == plain


BASELINES = """(titles) => titles.map((title) => {
  const td = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav] td.program')]
    .find((c) => c.textContent.startsWith(title));
  const top = td.closest('tr').getBoundingClientRect().top;
  const base = (e) => { const s = document.createElement('span');
    s.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
    e.appendChild(s); const y = s.getBoundingClientRect().top - top; s.remove(); return y; };
  const head = td.querySelector('.pt') || td;
  // a part that gave way sits on the clipped line below: only the parts on screen count
  const clip = td.querySelector('.pwi');
  const onScreen = (e) => !clip || e.closest('.ps') ||
    e.getBoundingClientRect().top < clip.getBoundingClientRect().bottom - 0.5;
  const parts = [...td.querySelectorAll('.ps > span:last-child, .pw .t-why, .pw .tag')]
    .filter(onScreen);
  return {title: base(head), parts: parts.map(base)};
})"""


@pytest.mark.parametrize("width", WIDTHS)
def test_an_item_cell_sets_title_and_tail_on_one_baseline(opener: Opener, width: int) -> None:
    page = opener("#deadlines", width)
    rows = page.evaluate(BASELINES, [MENTOR, LONG_APP[:40], COMMONS, WHY_DATE])
    plain = rows[-1]["title"]
    for row in rows:
        assert abs(row["title"] - plain) < 0.5, rows  # flex rows' titles sit where plain ones do
        assert all(abs(p - row["title"]) < 0.5 for p in row["parts"]), rows


# ---- 4. the tail repeats no column ------------------------------------------------------------


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("tab", ["deadlines", "funded"])
def test_the_item_tail_repeats_neither_the_date_nor_the_open_column(
    opener: Opener, tab: str, width: int
) -> None:
    page = opener("#" + tab, width)
    all_shown(page)
    cols = heads(page)
    assert "date" in cols and "open" in cols
    texts = page.locator(".panel:not([hidden]) tr[data-nav] td.program").all_inner_texts()
    for bad in ("closes", "on Dec", "on Jan", "first-year: unclear", "first-year eligible"):
        assert [t for t in texts if bad in t] == [], bad


def test_the_lens_word_and_what_no_column_says_stay(opener: Opener) -> None:
    page = opener("#deadlines", 1440)
    assert "tide tables" in item_cell(page, WHY_DATE).inner_text()
    elig = item_cell(page, WHY_ELIG).inner_text()
    assert "ice" in elig and "funded" in elig
    assert "rolling" in item_cell(page, WHY_ROLL).inner_text()


def test_funded_does_not_say_funded_on_every_row(opener: Opener) -> None:
    page = opener("#funded", 1440)
    assert "funded" not in item_cell(page, LAKEMONT).inner_text().replace(LAKEMONT, "")
    assert "funded" not in item_cell(page, FUNDED[0]).inner_text().replace(FUNDED[0], "")


# ---- 5. no "?" in the open column -------------------------------------------------------------


@pytest.mark.parametrize("tab", ["deadlines", "funded"])
def test_the_open_column_shows_no_question_mark(opener: Opener, tab: str) -> None:
    page = opener("#" + tab, 1440)
    all_shown(page)
    cells = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav] td.open')]"
        ".map((c) => ({text: c.textContent, label: c.getAttribute('aria-label') || '',"
        " dim: c.classList.contains('dim')}))"
    )
    assert cells
    assert [c for c in cells if "?" in c["text"]] == []
    unclear = [c for c in cells if c["text"] == "–"]
    assert unclear, "score 3 should read as a dash"
    assert all(c["dim"] and "unclear" in c["label"] for c in unclear), unclear
    if tab == "deadlines":
        assert {"5 open", "4 likely", "1 no"} <= {c["text"] for c in cells}


def test_the_details_still_say_unclear(opener: Opener) -> None:
    page = opener("#deadlines", 1440)
    assert "3 of 5 · unclear" in open_details(page, WHY_DATE)
