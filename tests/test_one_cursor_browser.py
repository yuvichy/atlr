"""P3 (DESIGN.md 35): one cursor everywhere. The deep fill (``--cursor-fill``) marks only the
place the keys go, and it appears once on screen. A whole row never has it,
and nothing shows on hover.

- A Status or You row under the cursor whispers (``--cursor-row``); the deep fill sits on its
  title only, as v20 did for headings.
- A link stop has no ring: the same fill and foot rule as a cell.
- With focus outside the table (sidebar, panel), the remembered cell whispers and keeps its
  foot rule, so two places never both look like "here".
- A kit section: the whisper, no ring; the fill and the foot rule on its heading.
- Settings calls the default style "cell tint".

The real local server on an ephemeral port (status file, kits), headless Chromium with its
sandbox on; every non-loopback request is answered locally."""

import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from me_api_mock import RESUME, suggestions_doc
from v6_helpers import (
    CLIPBOARD_STUB,
    V2_KEY,
    answer_locally,
    details,
    launch,
    press,
    v6_state,
    write_v6,
)

from atelier.inbox import Inbox
from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

NOW = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)  # 18:00 in Chicago on 19 Dec
SCHEMES = ["light", "dark"]

STATUS: dict[str, Any] = {
    "version": 1,
    "updated": "2026-12-19T09:35:00-06:00",
    "needs_you": [
        {"title": "Rope", "text": "buy forty meters."},
        {"title": "Anchor", "text": "look at the chain once more."},
    ],
    "did": [{"when": "Dec 15–16", "items": ["Mended the sail.", "Oiled the `winch` again."]}],
    "weak": {"note": "on the workbench", "items": ["The bell."]},
    "setup": [{"label": "Knots", "path": "~/harbor/w/notes/2026-12-15-knots.md"}],
    "details": [],
}

KIT = """# Tomorrow course

## At a glance

- **Deadline:** 2026-12-20 at midnight
- **Due:** 2026-12-20T14:00-06:00 (the kit's own words)

## Exactly what they ask

A plain paragraph of prose that stays on paper when the section is the cursor.

## Submit steps

1. Open https://forms.example.org/tomorrow.
"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("one-cursor")
    write_v6(root / "site")
    local = root / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    (kits / "2026-12-20-tomorrow-course.md").write_text(KIT, encoding="utf-8")
    (local / "status.json").write_text(json.dumps(STATUS), encoding="utf-8")
    srv: AtelierServer = make_server(
        root / "site",
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
        status_path=local / "status.json",
        inbox=Inbox(local / "inbox", ingest=lambda: {"ingested": [], "skipped": []}),
        kits_dir=kits,
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def _route(route: Any) -> None:
    req = route.request
    if not req.url.startswith("http://127.0.0.1"):
        answer_locally(route)
    elif "/api/" in req.url and req.method != "GET":
        route.fulfill(status=200, content_type="application/json", body="{}")  # read-only
    else:
        route.continue_()


@dataclass
class Opened:
    page: Any
    context: Any
    errors: list[str]


@pytest.fixture
def open_at(browser: Any, served: str) -> Iterator[Callable[..., Any]]:
    opened: list[Opened] = []

    def go(
        hash_: str,
        *,
        scheme: str = "light",
        width: int = 1440,
        height: int = 900,
        state: dict[str, Any] | None = None,
        me: dict[str, Any] | None = None,
    ) -> Any:
        context = browser.new_context(
            viewport={"width": width, "height": height},
            reduced_motion="reduce",
            color_scheme=scheme,
            timezone_id="America/Chicago",
        )
        context.route("**/*", _route)
        if me is not None:  # the local server's /api/me answer (materials, suggestions)
            body = json.dumps(me)
            context.route(
                "**/api/me",
                lambda r: (
                    r.fulfill(status=200, content_type="application/json", body=body)
                    if r.request.method == "GET"
                    else _route(r)
                ),
            )
        context.add_init_script(CLIPBOARD_STUB)
        saved = json.dumps(json.dumps(state or v6_state()))
        context.add_init_script(
            f"if (!localStorage.getItem({json.dumps(V2_KEY)})) "
            f"localStorage.setItem({json.dumps(V2_KEY)}, {saved});"
        )
        page = context.new_page()
        o = Opened(page, context, [])
        page.on("pageerror", lambda e: o.errors.append(str(e)))
        page.clock.set_fixed_time(NOW)
        page.goto(served + hash_)
        page.wait_for_selector(".panel:not([hidden]) .grid tbody tr, .panel:not([hidden]) .st-col")
        page.evaluate(
            """() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() =>
              (window.requestIdleCallback || ((f) => setTimeout(f, 0)))(() => done(true),
              { timeout: 2000 }))))"""
        )
        opened.append(o)
        return page

    yield go
    for o in opened:
        assert o.errors == []
        o.context.close()


# Every element on screen whose background is the deep cursor fill, plus where focus is, and
# the two cursor colours resolved to rgb.
LOOK = """() => {
  const probe = (v) => { const d = document.createElement('div');
    d.style.background = 'var(' + v + ')'; document.body.appendChild(d);
    const c = getComputedStyle(d).backgroundColor; d.remove(); return c; };
  const deep = probe('--cursor-fill'), faint = probe('--cursor-row');
  const shown = (e) => e.getClientRects().length && !e.closest('[hidden]')
    && getComputedStyle(e).visibility !== 'hidden';
  const tag = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '')
    + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\\s+/).join('.') : '');
  const hits = [...document.querySelectorAll('body *')].filter(
    (e) => shown(e) && getComputedStyle(e).backgroundColor === deep);
  const a = document.activeElement;
  return { deep, faint,
    hits: hits.map((e) => ({ tag: tag(e), text: (e.textContent || '').trim().slice(0, 60),
      w: e.getBoundingClientRect().width, h: e.getBoundingClientRect().height,
      isActive: e === a, inActive: a !== e && a.contains(e) })),
    active: tag(a) };
}"""


def look(page: Any) -> dict[str, Any]:
    out: dict[str, Any] = page.evaluate(LOOK)
    return out


def one_place(page: Any) -> dict[str, Any]:
    """Exactly one deep fill on screen, and it is where focus is (or the title inside it)."""
    got = look(page)
    assert len(got["hits"]) == 1, got
    hit: dict[str, Any] = got["hits"][0]
    assert hit["isActive"] or hit["inActive"], got
    return hit


def cell_look(page: Any) -> dict[str, str]:
    """The table's remembered cursor cell: its background and foot rule."""
    out: dict[str, str] = page.evaluate(
        """() => { const c = document.querySelector(
             '.panel:not([hidden]) .grid tr.sel .stop[tabindex="0"]');
          const s = getComputedStyle(c);
          return { bg: s.backgroundColor, mark: s.boxShadow, outline: s.outlineStyle,
                   focused: c === document.activeElement }; }"""
    )
    return out


# ---- the deep fill appears once, on every page -------------------------------------------------

LIST_PAGES = ["people", "starred", "email", "todo", "deadlines", "funded", "settings", "coverage"]


@pytest.mark.parametrize("scheme", SCHEMES)
@pytest.mark.parametrize("tab", LIST_PAGES)
def test_a_list_page_has_one_deep_fill_where_the_keys_go(
    open_at: Callable[..., Any], tab: str, scheme: str
) -> None:
    page = open_at("#" + tab, scheme=scheme)
    assert len(look(page)["hits"]) <= 1  # on load, before any key
    press(page, "ArrowDown")
    one_place(page)
    press(page, "ArrowRight")
    one_place(page)


@pytest.mark.parametrize("scheme", SCHEMES)
@pytest.mark.parametrize("tab", ["status", "you"])
def test_status_and_you_have_one_deep_fill_on_every_row(
    open_at: Callable[..., Any], tab: str, scheme: str
) -> None:
    """Headings and rows alike: the fill is inside the row (its title), never the row."""
    page = open_at("#" + tab, scheme=scheme)
    keys = set()
    for _ in range(40):
        press(page, "ArrowDown")
        row = page.evaluate(ROW_LOOK)
        hit = one_place(page)
        assert hit["inActive"] and hit["w"] < row["w"] * 0.6, (row, hit)
        assert row["bg"] == look(page)["faint"], row
        keys.add(row["key"])
    assert len(keys) >= 8, keys  # it walked real rows, not one row forty times


# ---- Status and You: the row whispers, the title is the place ----------------------------------

ROW_LOOK = """() => { const r = document.activeElement;
  const s = getComputedStyle(r);
  return { key: r.dataset.key || '', heading: r.classList.contains('st-h'),
           bg: s.backgroundColor, w: r.getBoundingClientRect().width,
           firstLine: (r.innerText || '').split('\\n')[0].trim() }; }"""


@pytest.mark.parametrize("scheme", SCHEMES)
def test_a_status_row_under_the_cursor_whispers_and_fills_only_its_title(
    open_at: Callable[..., Any], scheme: str
) -> None:
    """The deep highlight is only on the place you are at, never on a whole row."""
    page = open_at("#status", scheme=scheme)
    titles: dict[str, str] = {}
    for _ in range(20):
        press(page, "ArrowDown")
        row = page.evaluate(ROW_LOOK)
        if row["heading"]:
            continue
        got = look(page)
        assert row["bg"] == got["faint"], row  # the row is only a whisper
        hit = one_place(page)
        assert hit["inActive"], hit  # the fill is inside the row, not the row itself
        assert hit["w"] < row["w"] / 2 and hit["h"] <= 30, (row, hit)
        titles[row["key"]] = hit["text"]
    assert titles["needs-1"] == "Rope"  # a numbered to-do: its bold title, not the number
    assert titles["did-0-0"] == "Mended the sail."  # a plain line of text: the text itself
    assert titles["setup-0"] == "Knots"  # a path row: its label, not the copy button


@pytest.mark.parametrize("width", [1280, 1920])
@pytest.mark.parametrize("tab", ["status", "you"])
def test_the_title_fill_does_not_move_the_row(
    open_at: Callable[..., Any], tab: str, width: int
) -> None:
    page = open_at("#" + tab, width=width)
    geo = """(tab) => [...document.querySelectorAll('#panel-' + tab + ' .st-col .st-row')].map(
      (r) => { const w = document.createTreeWalker(r, NodeFilter.SHOW_TEXT,
          { acceptNode: (n) => (n.textContent.trim() ? 1 : 3) });
        const t = w.nextNode(); const q = document.createRange(); q.selectNodeContents(t);
        const a = q.getBoundingClientRect(), b = r.getBoundingClientRect();
        return [r.dataset.key, r.offsetTop, r.offsetHeight, r.scrollWidth,
                Math.round(a.left - b.left), Math.round(a.top - b.top), Math.round(a.width)]; })"""
    before = page.evaluate(geo, tab)
    for _ in range(12):
        press(page, "ArrowDown")
    after = page.evaluate(geo, tab)
    assert after == before


# ---- links: the same fill and foot rule as a cell, no ring -------------------------------------

ON_LINK = """() => {
  const p = document.querySelector('.panel:not([hidden])');
  const a = [...p.querySelectorAll('.grid tr[data-nav] a.stop')].find((x) => x.getClientRects().length);
  const row = a.closest('tr[data-nav]');
  for (const r of p.querySelectorAll('tr.sel')) r.classList.remove('sel');
  for (const s of p.querySelectorAll('.stop[tabindex="0"]')) s.tabIndex = -1;
  row.classList.add('sel');
  a.tabIndex = 0;
  a.focus();
  return a.matches(':focus-visible');
}"""


@pytest.mark.parametrize("scheme", SCHEMES)
def test_a_link_cursor_has_no_ring_and_the_cells_fill_and_foot_rule(
    open_at: Callable[..., Any], scheme: str
) -> None:
    page = open_at("#people", scheme=scheme)
    press(page, "ArrowDown")
    cell = cell_look(page)
    assert page.evaluate(ON_LINK) is True  # a keyboard user's focus: the ring would show
    link = cell_look(page)
    assert link["focused"]
    assert link["outline"] == "none"
    assert link["bg"] == cell["bg"] == look(page)["deep"]
    assert link["mark"] == cell["mark"] and "2px" in link["mark"]
    one_place(page)


# ---- focus outside the table: the remembered cell whispers -------------------------------------


@pytest.mark.parametrize("scheme", SCHEMES)
@pytest.mark.parametrize("tab", ["people", "deadlines", "todo"])
def test_with_focus_in_the_sidebar_the_remembered_cell_whispers(
    open_at: Callable[..., Any], tab: str, scheme: str
) -> None:
    page = open_at("#" + tab, scheme=scheme)
    press(page, "ArrowDown")
    mark = cell_look(page)["mark"]
    for _ in range(12):  # left until focus leaves the row for the sidebar
        if page.evaluate("!!document.activeElement.closest('#pages, nav, aside.side, .side')"):
            break
        press(page, "ArrowLeft")
    got = look(page)
    cell = cell_look(page)
    assert not cell["focused"]
    assert cell["bg"] == got["faint"], (cell, got)
    assert cell["mark"] == mark  # the 2px foot rule stays, so your place still shows, quietly
    hit = one_place(page)
    assert hit["tag"].startswith("button") and "tab" in hit["tag"], hit


# ---- the details panel: one deep fill inside it ------------------------------------------------


@pytest.mark.parametrize("scheme", SCHEMES)
def test_with_focus_in_the_panel_its_stop_is_the_one_place_and_the_cell_whispers(
    open_at: Callable[..., Any], scheme: str
) -> None:
    page = open_at("#people", scheme=scheme)
    press(page, "ArrowDown")
    details(page)
    page.wait_for_selector("#detail .d-more > summary")
    page.evaluate("document.getElementById('detail').focus()")
    kinds: set[str] = set()
    for _ in range(40):
        press(page, "ArrowDown")
        active = page.evaluate(
            """() => { const a = document.activeElement; const s = getComputedStyle(a);
              return { tag: a.tagName.toLowerCase(), inPanel: !!a.closest('#detail'),
                       outline: s.outlineStyle, mark: s.boxShadow }; }"""
        )
        assert active["inPanel"], active
        cell = cell_look(page)
        got = look(page)
        assert cell["bg"] == got["faint"], (cell, got)
        hit = one_place(page)
        assert active["outline"] == "none", active
        if active["tag"] == "summary":  # p6's More line: the fill is on its words, inside it
            assert hit["inActive"], hit
            kinds.add("summary")
            break
        assert hit["isActive"], hit
        assert "2px" in active["mark"], active
        kinds.add(active["tag"])
    assert {"a", "summary"} <= kinds, kinds


# ---- the kit section ---------------------------------------------------------------------------


@pytest.mark.parametrize("scheme", SCHEMES)
def test_a_kit_section_whispers_with_no_ring_and_marks_its_heading(
    open_at: Callable[..., Any], scheme: str
) -> None:
    page = open_at("#todo", scheme=scheme)
    page.wait_for_selector("#panel-todo tr[data-nav][data-key^='kit:']")
    for _ in range(30):  # walk to the kit's row (a programmatic focus is not a move)
        on_kit = "(document.activeElement.closest('tr[data-nav]') || {dataset: {}}).dataset.key"
        if str(page.evaluate(on_kit)).startswith("kit:"):
            break
        press(page, "ArrowDown")
    press(page, "Enter")
    page.wait_for_selector(".kit-view .kit-sec")
    press(page, "j")
    sec = page.evaluate(
        """() => { const a = document.activeElement; const s = getComputedStyle(a);
          const h = a.querySelector('.kit-sh h3'); const hs = getComputedStyle(h);
          const body = getComputedStyle(a.querySelector('.kit-body'));
          return { isSec: a.classList.contains('kit-sec'), outline: s.outlineStyle,
                   shadow: s.boxShadow, bg: s.backgroundColor, bodyBg: body.backgroundColor,
                   hBg: hs.backgroundColor, hMark: hs.boxShadow,
                   hW: h.getBoundingClientRect().width, w: a.getBoundingClientRect().width }; }"""
    )
    got = look(page)
    assert sec["isSec"], sec
    assert sec["outline"] == "none" and sec["shadow"] == "none", sec
    assert sec["bg"] == got["faint"], sec  # the prose stays on (a whisper of) paper
    assert sec["bodyBg"] == "rgba(0, 0, 0, 0)", sec
    assert sec["hBg"] == got["deep"] and "2px" in sec["hMark"], sec
    assert sec["hW"] < sec["w"] / 2, sec  # the heading's words, not the section's width
    one_place(page)


# ---- Settings ----------------------------------------------------------------------------------


def test_settings_calls_the_default_cursor_a_cell_tint(open_at: Callable[..., Any]) -> None:
    page = open_at("#settings")
    text = page.evaluate(
        """() => { const r = [...document.querySelectorAll('#panel-settings tr[data-nav]')]
            .find((tr) => tr.dataset.key === 'cursor');
          return [...r.children].slice(0, 2).map((c) => c.textContent.trim()).join(' '); }"""
    )
    assert text == "Cursor cell tint"


# ---- nothing changes on hover ------------------------------------------------------------------

STYLES = """(sel) => [...document.querySelectorAll(sel)].filter((e) => e.getClientRects().length)
  .slice(0, 6).map((e) => { const s = getComputedStyle(e);
    return [s.backgroundColor, s.boxShadow, s.outlineStyle, s.color]; })"""


@pytest.mark.parametrize(
    ("tab", "sel"),
    [
        ("people", ".panel:not([hidden]) .grid td.stop, .panel:not([hidden]) .grid a.stop"),
        ("status", "#panel-status .st-row, #panel-status .st-row *"),
    ],
)
def test_nothing_changes_on_hover(open_at: Callable[..., Any], tab: str, sel: str) -> None:
    page = open_at("#" + tab)
    press(page, "ArrowDown")
    before = page.evaluate(STYLES, sel)
    boxes = page.evaluate(
        """(sel) => [...document.querySelectorAll(sel)].filter((e) => e.getClientRects().length)
          .slice(0, 6).map((e) => { const b = e.getBoundingClientRect();
            return [b.left + b.width / 2, b.top + b.height / 2]; })""",
        sel,
    )
    for x, y in boxes:
        page.mouse.move(x, y)
        assert page.evaluate(STYLES, sel) == before


# ---- QA fixes (P3 round 2) ---------------------------------------------------------------------

# On load focus sits on <body>, and the keys drive the grid from there, so the cell they act on
# is the one deep fill (dev shows it; the first P3 build whispered it on six pages).
LOAD_PAGES = ["people", "deadlines", "funded", "starred", "email", "new"]


@pytest.mark.parametrize("scheme", SCHEMES)
@pytest.mark.parametrize("tab", LOAD_PAGES)
def test_on_load_the_cell_the_keys_drive_has_the_deep_fill(
    open_at: Callable[..., Any], tab: str, scheme: str
) -> None:
    page = open_at("#" + tab, scheme=scheme)
    got = look(page)
    cell = cell_look(page)
    assert cell["bg"] == got["deep"], (tab, got["active"], cell)
    assert len(got["hits"]) == 1, got


BLANK = """() => { const v = document.querySelector('.panel:not([hidden])').getBoundingClientRect();
  const t = document.querySelector('.panel:not([hidden]) .grid').getBoundingClientRect();
  return [v.left + 40, Math.min(innerHeight - 8, Math.max(t.bottom + 30, v.top + 8))]; }"""


@pytest.mark.parametrize("scheme", SCHEMES)
def test_after_a_click_on_blank_space_the_cell_keeps_the_deep_fill(
    open_at: Callable[..., Any], scheme: str
) -> None:
    page = open_at("#people", scheme=scheme)
    press(page, "ArrowDown")
    x, y = page.evaluate(BLANK)
    page.mouse.click(x, y)
    got = look(page)
    assert not page.evaluate(
        "!!document.activeElement.closest('#pages, .top, #detail, #menu, .overlay')"
    ), got["active"]
    assert cell_look(page)["bg"] == got["deep"], got
    assert len(got["hits"]) == 1, got


def test_with_focus_in_the_search_box_the_cell_whispers(open_at: Callable[..., Any]) -> None:
    page = open_at("#people")
    press(page, "ArrowDown")
    page.focus("#search")
    got = look(page)
    assert cell_look(page)["bg"] == got["faint"], got
    # item 25: the box has the one cursor look now (it had a ring), and nothing else has
    assert [h["tag"] for h in got["hits"]] == ["input#search.tb"], got


# Every row on Status and You, focused one by one (the 40-press walk never reached You's
# Exclusions row): one deep fill, inside the row, at most half its width.
EVERY_ROW = """async (tab) => {
  const probe = (v) => { const d = document.createElement('div');
    d.style.background = 'var(' + v + ')'; document.body.appendChild(d);
    const c = getComputedStyle(d).backgroundColor; d.remove(); return c; };
  const deep = probe('--cursor-fill');
  const rows = [...document.querySelectorAll('#panel-' + tab + ' .st-col [data-row]')]
    .filter((r) => r.getClientRects().length);
  const out = [];
  for (const r of rows) {
    r.focus();
    await new Promise((f) => requestAnimationFrame(f));
    if (document.activeElement !== r) continue;
    const hits = [...document.querySelectorAll('body *')].filter((e) => e.getClientRects().length
      && getComputedStyle(e).backgroundColor === deep);
    out.push({ key: r.dataset.key || '', first: (r.innerText || '').split('\\n')[0].slice(0, 60),
      rowW: r.getBoundingClientRect().width,
      hits: hits.map((e) => ({ inRow: r !== e && r.contains(e), w: e.getBoundingClientRect().width,
        lines: e.getClientRects().length, text: (e.textContent || '').trim().slice(0, 60) })) });
  }
  return out;
}"""

LONG_EXCLUSIONS = [
    "pottery", "potters", "knitting", "sailboats", "beekeeping", "origami", "calligraphy",
    "stamp collecting", "competitive yodelling",
]  # fmt: skip


def with_fit() -> dict[str, Any]:
    state = v6_state()
    state["fit"] = {
        "interests": [{"id": "lens:tides", "name": "Tides", "topics": ["tides", "moonlight"]}],
        "exclude": LONG_EXCLUSIONS,
    }
    return state


ME = {"token": "t", "materials": [RESUME], "suggestions": suggestions_doc()}


@pytest.mark.parametrize("width", [1280, 1920])
@pytest.mark.parametrize("tab", ["status", "you"])
def test_every_status_and_you_row_fills_a_title_not_the_row(
    open_at: Callable[..., Any], tab: str, width: int
) -> None:
    page = open_at("#" + tab, width=width, state=with_fit(), me=ME)
    rows = page.evaluate(EVERY_ROW, tab)
    assert len(rows) >= 8, rows
    for row in rows:
        assert len(row["hits"]) == 1, row
        hit = row["hits"][0]
        assert hit["inRow"], row
        assert hit["w"] <= row["rowW"] / 2, row  # the place you are at, never a band
    if tab == "you":
        exc = next(r for r in rows if r["key"] == "exclusions")
        assert exc["hits"][0]["text"] == "9 terms", exc  # a short title; the terms stay on paper
        assert "pottery · potters" in page.inner_text("#panel-you [data-key='exclusions']")


def test_a_suggestion_fills_its_whole_phrase_not_half_of_it(open_at: Callable[..., Any]) -> None:
    """'protein design in Computational biology' is one item: the fill does not stop mid-phrase."""
    page = open_at("#you", state=with_fit(), me=ME)
    # P11 folds Suggestions behind one line: open it first
    page.evaluate("document.querySelector('#panel-you [data-key=\"h-suggest\"]').focus()")
    press(page, "Enter")
    page.wait_for_selector('#y-suggest [data-key="sug-s1"]')
    rows = {r["key"]: r for r in page.evaluate(EVERY_ROW, "you")}
    hit = rows["sug-s1"]["hits"][0]
    assert hit["text"] == "protein design in Computational biology", hit
    assert hit["lines"] == 1, hit


def test_the_more_line_fills_its_words_not_the_panel(open_at: Callable[..., Any]) -> None:
    """p6's More summary wraps on real data; the fill is on "▸ More", one short line."""
    page = open_at("#people", width=1280)
    press(page, "ArrowDown")
    details(page)
    page.wait_for_selector("#detail .d-more > summary")
    page.evaluate(
        """() => { const s = document.querySelector('#detail .d-more > summary');
          s.lastChild.textContent += ', Why listed, Prestige, In their words, Awards, '
            + 'Similar professors, Collaborators, Profile checked'; }"""
    )  # as long as the real summaries
    page.evaluate("document.getElementById('detail').focus()")
    for _ in range(40):
        press(page, "ArrowDown")
        if page.evaluate("document.activeElement.tagName") == "SUMMARY":
            break
    box = page.evaluate(
        """() => { const s = document.activeElement; const b = s.getBoundingClientRect();
          const c = getComputedStyle(s);
          return { w: b.width, h: b.height, shadow: c.boxShadow, outline: c.outlineStyle }; }"""
    )
    # no second mark on the summary: no ring, and no foot rule the width of the wrapped line
    assert box["shadow"] == "none" and box["outline"] == "none", box
    hit = one_place(page)
    assert hit["inActive"] and hit["text"] == "More", hit
    assert box["h"] > 30, box  # the summary itself wraps (the case QA found) ...
    assert hit["w"] < box["w"] / 4 and hit["h"] <= 24, (hit, box)  # ... the fill does not


def test_in_the_outline_style_a_status_row_is_boxed_like_a_table_row(
    open_at: Callable[..., Any],
) -> None:
    """v16's outline style is "a hairline box on the quiet tint" round the row, in tables
    (test_design_system_browser) and on Status alike; the fill stays on the title."""
    page = open_at("#status")
    page.evaluate("document.documentElement.style.setProperty('--cursor-style', 'outline')")
    for _ in range(4):
        press(page, "ArrowDown")
    got = page.evaluate(
        """() => { const r = document.activeElement; const t = r.querySelector('.st-t')
            || r.querySelector(':scope > span:first-child');
          return { row: getComputedStyle(r).outlineStyle, title: getComputedStyle(t).outlineStyle,
                   rowW: r.getBoundingClientRect().width, tW: t.getBoundingClientRect().width }; }"""
    )
    assert got["row"] == "solid" and got["title"] == "none", got
    assert got["tW"] < got["rowW"] / 2, got


def test_settings_says_the_cursor_shows_where_you_are(open_at: Callable[..., Any]) -> None:
    page = open_at("#settings")
    text = page.evaluate(
        """() => [...document.querySelectorAll('#panel-settings tr[data-nav]')]
            .find((tr) => tr.dataset.key === 'cursor').textContent"""
    )
    assert "how where you are is shown" in text, text
    assert "row you are on" not in text, text
