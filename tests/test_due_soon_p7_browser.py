"""P7 (DESIGN.md 39): the sidebar's Due soon is easy to see and for you first.

Turned round on 2026-12-22 (ledger D191, DESIGN.md 57): the core programs still get the room, but
what is shown reads soonest first; it ran today, 1d, 5d, then today again.

Due soon and Closing this week were hard to read. So: Closing this week lists core programs before maybe ones
(off-topic ones only count in "+N more"), an unconfirmed date hangs the table's "~" instead of
a "?", titles are 13px (the page names' size) on one left edge in a 224px sidebar, "Closing
this week" stands 10px apart from Due soon, and the "+N more →" line is never clipped.

Headless Chromium on a file:// site with fake data, fit tiers set per item; the clock is pinned
to Thu 17 Dec 2026, noon in Chicago (``CLOCK``)."""

import itertools
import json
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, program
from v6_helpers import Loaded, launch, open_url, patch_items, ready, write

from atelier.fit import annotate, config_json, load_fit
from atelier.models import DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser

ROOT = Path(__file__).resolve().parents[1]
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)
CORE = "Fakeverse Research Mentorship"  # core, closes in 6 days: the latest of the week
OFF = "Fake Gardening Jam"  # off-topic, closes tomorrow
UNC = "Fake Seminar Travel Award"  # maybe, closes today, the date unconfirmed
MINE = "Fake Starred Fellowship"  # starred: Due soon, above
MAYBES = [f"Fakeathon Winter Build Sprint {n}" for n in range(1, 13)]  # maybe, 0-3 days
# core, 5 days: about 20 characters a line, so this takes three lines and then "…"
LONGEST = "Fake Institute Summer Research Program in Computational Neuroscience and Astrophysics"

Row = tuple[str, int, str, DeadlineKind]
ROWS: list[Row] = [
    (CORE, 6, "core", DeadlineKind.REAL),
    (OFF, 1, "off-topic", DeadlineKind.REAL),
    (UNC, 0, "maybe", DeadlineKind.UNCONFIRMED),
    (MINE, 2, "core", DeadlineKind.REAL),
    (LONGEST, 5, "core", DeadlineKind.REAL),
] + [(t, n % 4, "maybe", DeadlineKind.REAL) for n, t in enumerate(MAYBES)]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("p7") / "site"
    items: list[Opportunity] = [
        program(t, OppType.POSITION, deadline=TODAY + timedelta(days=n), deadline_kind=k)
        for t, n, _, k in ROWS
    ]
    config = load_fit(ROOT / "fit.example.toml")
    write(out, annotate(items, config), fit=config_json(config))
    tiers = {t: tier for t, _, tier, _ in ROWS}

    def change(items_: list[dict[str, Any]]) -> None:
        for item in items_:
            if item["title"] in tiers:
                item.update(fit_tier=tiers[item["title"]], fit_why="test")

    patch_items(out, change)
    return out


def state_for(site: Path) -> dict[str, Any]:
    items = json.loads((site / "data.json").read_text(encoding="utf-8"))["items"]
    mine = next(i["id"] for i in items if i["title"] == MINE)
    return {"version": 2, "items": {mine: {"star": True, "star_at": "2026-12-16T10:00:00Z"}}}


Opener = Callable[..., Loaded]


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(hash_: str = "#deadlines", width: int = 1440, height: int = 900, **kw: Any) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            state=state_for(site),
            init=NOTICES,
            width=width,
            height=height,
            **kw,
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def measure(page: Any) -> dict[str, Any]:
    out: dict[str, Any] = page.evaluate(
        """() => {
          const list = document.getElementById('due-list');
          const rows = [...list.querySelectorAll('.due-row')];
          const more = list.querySelector('.due-more');
          const sub = list.querySelector('.due-sub');
          const box = e => e.getBoundingClientRect();
          return {
            rows: rows.map(r => ({
              kind: r.dataset.kind,
              title: r.querySelector('.due-title').textContent,
              when: r.querySelector('.due-when').textContent,
              unc: r.querySelector('.due-when').classList.contains('unc'),
              mark: getComputedStyle(r.querySelector('.due-when'), '::before').content,
              left: box(r.querySelector('.due-title')).left,
              font: getComputedStyle(r.querySelector('.due-title')).fontSize,
              whenFont: getComputedStyle(r.querySelector('.due-when')).fontSize,
              top: box(r).top, bottom: box(r).bottom,
            })),
            more: more ? {text: more.textContent, aria: more.getAttribute('aria-label'),
                          sw: more.scrollWidth, cw: more.clientWidth} : null,
            sub: sub ? {top: box(sub).top, prev: box(sub.previousElementSibling).bottom} : null,
            text: list.innerText,
            side: document.getElementById('pages').getBoundingClientRect().width,
          };
        }"""
    )
    return out


def test_D191_core_gets_the_room_and_the_rows_read_soonest_first(opener: Opener) -> None:
    """Inside the week: yours on top, then the programs to choose from. Core ones are chosen first
    and maybe ones fill what is left; the chosen rows stand soonest first. Off-topic drops out of
    the list but is counted in "+N more" (DESIGN 29: no cut-offs)."""
    page = opener(height=1400).page
    m = measure(page)
    mine = [r["title"] for r in m["rows"] if r["kind"] != "opp"]
    closing = [r["title"] for r in m["rows"] if r["kind"] == "opp"]
    assert mine == [MINE]
    assert LONGEST in closing and CORE in closing  # core, though they close last
    assert OFF not in closing
    order = {t: n for t, n, _, _ in ROWS}
    assert [order[t] for t in closing] == sorted(order[t] for t in closing)
    # the rows left out (15 closing, DUE_MAX of them at most) plus the one off-topic program
    left = 15 - len(closing) + 1
    assert m["more"] is not None and m["more"]["text"] == f"+{left} more →"
    assert m["more"]["aria"] == f"{left} more closing this week, in Opportunities"


def test_more_counts_rows_left_out_and_opens_opportunities(opener: Opener) -> None:
    page = opener(height=640).page
    m = measure(page)
    closing = [r for r in m["rows"] if r["kind"] == "opp"]
    assert closing and LONGEST in [r["title"] for r in closing]
    # 15 closing rows (LONGEST, CORE, UNC and 12 sprints), plus OFF in the count
    left = 15 - len(closing) + 1
    assert m["more"]["text"] == f"+{left} more →"
    assert m["more"]["aria"] == f"{left} more closing this week, in Opportunities"
    page.locator("#due-list .due-more").click()
    assert page.evaluate("document.body.dataset.tab") == "deadlines"


def test_a_title_wraps_to_three_lines_then_ellipsises(opener: Opener) -> None:
    page = opener(height=1400).page
    m = page.evaluate(
        """t => { const r = [...document.querySelectorAll('#due-list .due-row')]
             .find(r => r.querySelector('.due-title').textContent === t).querySelector('.due-title');
             return {lines: Math.round(r.getBoundingClientRect().height / parseFloat(getComputedStyle(r).lineHeight)),
                     cut: r.scrollHeight > r.clientHeight + 1}; }""",
        LONGEST,
    )
    assert m == {"lines": 3, "cut": True}


@pytest.mark.parametrize("width,height", [(1280, 800), (1440, 900), (1920, 1080)])
def test_more_line_is_never_clipped(opener: Opener, width: int, height: int) -> None:
    m = measure(opener(width=width, height=height).page)
    assert m["more"] is not None
    assert m["more"]["sw"] <= m["more"]["cw"]


def test_unconfirmed_hangs_a_tilde_and_titles_share_one_edge(opener: Opener) -> None:
    """No "?" in the sidebar: the table's "~" hangs in the left padding, so every title starts at
    the same x; titles are 13px (the page names'), the when stays 12px."""
    page = opener(height=1400).page
    m = measure(page)
    assert "?" not in m["text"]
    unc = next(r for r in m["rows"] if r["title"] == UNC)
    assert unc["when"] == "today" and unc["unc"] and unc["mark"] == '"~"'
    assert all(not r["unc"] for r in m["rows"] if r["title"] != UNC)
    lefts = [r["left"] for r in m["rows"]]
    assert max(lefts) - min(lefts) <= 0.5
    assert {r["font"] for r in m["rows"]} == {"13px"}
    assert {r["whenFont"] for r in m["rows"]} == {"12px"}
    nav = page.evaluate("getComputedStyle(document.querySelector('#tabs .tab')).fontSize")
    assert nav == "13px"
    row = page.locator("#due-list .due-row", has_text=UNC)
    assert (row.get_attribute("aria-label") or "").endswith("closes today, unconfirmed, test")


def test_closing_this_week_stands_apart(opener: Opener) -> None:
    """Two lists, not one: 10px more above "Closing this week" than between two rows."""
    m = measure(opener(height=1400).page)
    rows = m["rows"]
    # between two rows of one list (the pair either side of the label is not "between rows")
    gaps = [
        b["top"] - a["bottom"]
        for a, b in itertools.pairwise(rows)
        if (a["kind"] == "opp") == (b["kind"] == "opp")
    ]
    assert m["sub"] is not None
    assert m["sub"]["top"] - m["sub"]["prev"] >= max(gaps) + 10


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_sidebar_is_224px_and_the_panel_never_covers_the_table(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    assert measure(page)["side"] == 224
    page.locator("#due-list .due-row[data-kind='opp']").first.click()  # opens it with details
    page.wait_for_selector("#detail:not([hidden]) .d-body")
    box = page.evaluate(
        """() => ({views: document.getElementById('views').getBoundingClientRect().right,
                   detail: document.getElementById('detail').getBoundingClientRect().left,
                   pages: document.getElementById('pages').getBoundingClientRect().right,
                   viewsLeft: document.getElementById('views').getBoundingClientRect().left})"""
    )
    assert box["views"] <= box["detail"] + 0.5
    assert box["viewsLeft"] >= box["pages"] - 0.5


def test_the_sidebar_is_the_same_on_every_page(opener: Opener) -> None:
    page = opener().page
    seen = []
    for hash_ in ("deadlines", "people", "todo", "status", "you"):
        page.evaluate(f"location.hash = '#{hash_}'")
        page.wait_for_timeout(300)
        seen.append(measure(page)["text"])
    assert all(s == seen[0] for s in seen), seen


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_titles_read_as_body_text(opener: Opener, scheme: str) -> None:
    """Rule 8: body text at least 7:1, dim text 4.5:1, in both themes."""
    page = opener(color_scheme=scheme).page
    ratios = page.evaluate(
        """() => { const lum = c => { const [r, g, b] = c.match(/[\\d.]+/g).slice(0, 3).map(Number)
               .map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
               return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
             const bg = lum(getComputedStyle(document.body).backgroundColor);
             const ratio = sel => { const fg = lum(getComputedStyle(document.querySelector(sel)).color);
               return (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05); };
             return {title: ratio('#due-list .due-title'), when: ratio('#due-list .due-when:not(.urgent)'),
                     more: ratio('#due-list .due-more'), sub: ratio('#due-list .due-sub')}; }"""
    )
    assert ratios["title"] >= 7
    assert min(ratios["when"], ratios["more"], ratios["sub"]) >= 4.5
