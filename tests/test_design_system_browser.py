"""One design system (docs/design/site-v6-DESIGN.md, "The design system"): every page has the same
cursor, the same keys and the same shell.

The arrow keys reach everything; the highlight and the moves work the same on every page; no page has
the old bar; and nothing is bold without a reason.

Headless Chromium, sandbox on; the real local server; the clock pinned to Sat 19 Dec 2026, 18:00
in Chicago.
"""

import threading
from collections.abc import Iterator
from typing import Any

import pytest
from test_todo_page_browser import DUE, KIT, KITS, NOW
from v6_helpers import answer_locally, launch, write_v6

from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

# every page of the app: (tab id, label in the sidebar)
PAGES = [
    ("people", "Research"),  # D014: labs and people in one place
    ("todo", "To do"),
    ("applications", "Applications"),
    ("deadlines", "Opportunities"),
    ("starred", "Starred"),
    ("email", "Email list"),
    ("status", "Status"),
    ("you", "You"),
    ("settings", "Settings"),
]
# v17: the sidebar's six places and their keys; Starred / Email list are tabs of People and
# Applications a tab of To do (v18: Done is To do's last section, not a tab)
SIDE = [
    ("people", "1"),
    ("todo", "2"),
    ("deadlines", "3"),
    ("status", "4"),
    ("you", "5"),
    ("settings", ","),
]
TABS_OF = {"people": ["people", "starred", "email"], "todo": ["todo", "applications"]}
GRIDS = ["people", "todo", "deadlines", "starred", "email", "settings"]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("ds")
    site = root / "site"
    write_v6(site)
    kits = root / "local" / "applications"
    kits.mkdir(parents=True)
    for slug, title in KITS.items():
        due = f"- **Due:** {DUE[slug]} (the kit's own words)\n" if slug in DUE else ""
        text = KIT.format(title=title, slug=slug, note=f"{slug[:10]} at midnight", due=due)
        (kits / f"{slug}.md").write_text(text, encoding="utf-8")
    local = root / "local"
    srv: AtelierServer = make_server(
        site,
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
        kits_dir=kits,
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()
    srv.server_close()
    thread.join(5)


class Opened:
    def __init__(self, browser: Any, url: str, tab: str, scheme: str, width: int) -> None:
        self.context = browser.new_context(
            viewport={"width": width, "height": 900},
            color_scheme=scheme,
            reduced_motion="reduce",
            timezone_id="America/Chicago",
        )
        self.context.route(
            "**/*",
            lambda r: (
                r.continue_()
                if r.request.url.startswith(("file:", "http://127.0.0.1"))
                else answer_locally(r)
            ),
        )
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.clock.set_fixed_time(NOW)
        self.page.goto(url + "#" + tab)
        self.page.wait_for_selector(f"#panel-{tab}:not([hidden]) *")
        if tab == "todo":  # its rows come with the kits, a request later
            self.page.wait_for_selector('#panel-todo tr[data-key^="kit:"]')
        self.page.wait_for_timeout(300)

    def key(self, *keys: str) -> None:
        for k in keys:
            self.page.keyboard.press(k)
            self.page.wait_for_timeout(40)

    def where(self) -> str:
        """Which region holds focus: sidebar, toolbar, list or detail."""
        return str(
            self.page.evaluate(
                """() => {
                  const a = document.activeElement;
                  if (!a) return 'none';
                  if (a.closest('#pages')) return 'sidebar';
                  if (a.closest('.top')) return 'toolbar';
                  if (a.closest('#detail')) return 'detail';
                  if (a.closest('.panel')) return 'list';
                  return 'other';
                }"""
            )
        )

    def cursor(self) -> str:
        return str(
            self.page.evaluate(
                """() => {
                  const a = document.activeElement;
                  const r = a && (a.closest('tr[data-nav]') || a.closest('[data-row]'));
                  return r ? (r.dataset.key || '') : '';
                }"""
            )
        )

    def close(self) -> None:
        assert self.errors == []
        self.context.close()


@pytest.fixture
def open_page(browser: Any, url: str) -> Iterator[Any]:
    opened: list[Opened] = []

    def go(tab: str, scheme: str = "light", width: int = 1440) -> Opened:
        # Starred and the Email list show starred people: star three on People first, then go there
        needs_stars = tab in ("starred", "email")
        o = Opened(browser, url, "people" if needs_stars else tab, scheme, width)
        opened.append(o)
        if needs_stars:
            for _ in range(3):  # idempotent: earlier tests share this server's tracking file
                o.key("ArrowDown")
                if o.page.evaluate(
                    "!document.activeElement.closest('tr').querySelector('td.star.on')"
                ):
                    o.key("x")
            o.page.evaluate(f"location.hash = '#{tab}'")
            o.page.wait_for_selector(f"#panel-{tab} tr[data-nav]")
            o.page.wait_for_timeout(200)
            o.page.focus(f"#panel-{tab} tr[data-nav] .stop")
        return o

    yield go
    for o in opened:
        o.close()


# ---- the shell: every page is one config ---------------------------------------------------------


def test_the_sidebar_is_built_from_the_page_config(open_page: Any) -> None:
    o = open_page("people")
    labels = o.page.locator("#pages .tab:visible .tab-name").all_inner_texts()
    names = dict(PAGES)
    assert labels == [names[t] for t, _ in SIDE]
    keys = o.page.eval_on_selector_all(
        "#pages .tab:visible", "bs => bs.map(b => b.getAttribute('aria-keyshortcuts'))"
    )
    assert keys == [k for _, k in SIDE]
    assert o.page.locator("#pages .tab:visible svg.tab-ic").count() == len(SIDE)
    # New and Coverage are no longer sidebar pages, but their panels exist (jump box, hash)
    assert o.page.locator("#panel-new, #panel-coverage").count() == 2
    assert o.page.locator("#tab-new").is_hidden() and o.page.locator("#tab-coverage").is_hidden()


@pytest.mark.parametrize(("tab", "label"), PAGES)
def test_every_page_has_its_title_and_the_same_footer(open_page: Any, tab: str, label: str) -> None:
    o = open_page(tab)
    assert o.page.locator("#page-title").inner_text() == label
    hints = o.page.locator("#keys").inner_text()
    assert "? all keys" in hints and "pages" in hints and "←→" in hints


@pytest.mark.parametrize(("tab", "key"), SIDE)
def test_a_number_key_opens_each_page(open_page: Any, tab: str, key: str) -> None:
    o = open_page("people")
    o.key("Escape")  # to the sidebar, where a digit switches pages
    o.key(key)
    assert o.page.evaluate("document.body.dataset.tab") == tab
    # a page with tabs: } steps through them in order
    for t in TABS_OF.get(tab, [])[1:]:
        o.key("}")
        assert o.page.evaluate("document.body.dataset.tab") == t


# ---- the cursor: the focused cell, a whisper on its row, no bar ---------------------------------------


def _luminance(rgb: list[float]) -> float:
    def ch(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (ch(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: list[float], b: list[float]) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("tab", ["people", "deadlines", "todo", "email", "settings"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_cursor_is_the_focused_cell_on_a_whisper_of_a_row_with_no_bar(
    open_page: Any, tab: str, scheme: str
) -> None:
    """v9: only the place you are at: the cell is the mark, the row only a whisper."""
    o = open_page(tab, scheme)
    o.key("ArrowDown")
    info = o.page.evaluate(
        """() => {
          const tr = document.querySelector('.panel:not([hidden]) tr.sel');
          const stop = tr.querySelector('.stop[tabindex="0"]');
          const host = stop.closest('td');
          const cells = [...tr.children].map(td => getComputedStyle(td));
          const rgb = (s) => s.match(/[\\d.]+/g).map(Number);
          return {
            bg: cells.map(c => rgb(c.backgroundColor)),
            shadows: cells.map(c => c.boxShadow),
            page: rgb(getComputedStyle(document.body).backgroundColor),
            text: cells.map(c => rgb(c.color)),
            at: [...tr.children].indexOf(host),
          };
        }"""
    )
    # no bar on the row: only the focused cell carries v18's 2px rule along its foot
    others = [s for n, s in enumerate(info["shadows"]) if n != info["at"]]
    assert all(s == "none" for s in others), info["shadows"]
    if info["shadows"][info["at"]] != "none":  # a link slot carries it on the link itself
        assert "inset" in info["shadows"][info["at"]] and "-2px" in info["shadows"][info["at"]]
    cell = info["bg"][info["at"]]
    rest = [b for n, b in enumerate(info["bg"]) if n != info["at"]]
    assert len({tuple(b[:3]) for b in rest}) == 1, rest  # the rest of the row is one tint
    # v18: a whisper in light, a little more present in dark (the row first, then the cell)
    assert _contrast(rest[0], info["page"]) <= (1.08 if scheme == "light" else 1.15)
    assert _contrast(cell, rest[0]) >= 1.3
    for text, bg in zip(info["text"], info["bg"], strict=True):
        assert _contrast(text, bg) >= 4.5, (text, bg)


def test_the_sidebar_cursor_is_a_tint_too(open_page: Any) -> None:
    o = open_page("people", "light")
    o.key("Escape")
    on = o.page.evaluate(
        """() => {
          const s = getComputedStyle(document.activeElement);
          return {bg: s.backgroundColor, shadow: s.boxShadow};
        }"""
    )
    # v18: the same soft fill and 2px foot rule as a focused cell
    assert on["shadow"] == "rgb(102, 102, 102) 0px -2px 0px 0px inset"
    assert on["bg"] not in ("rgba(0, 0, 0, 0)", "rgb(255, 255, 255)")


@pytest.mark.parametrize(("style", "expect"), [("outline", "outline"), ("strong-tint", "bg")])
def test_the_cursor_style_is_one_token(open_page: Any, style: str, expect: str) -> None:
    o = open_page("people")
    o.key("ArrowDown")
    cell = "document.querySelector('.panel:not([hidden]) tr.sel .stop[tabindex=\"0\"]')"
    base = o.page.evaluate(f"(() => getComputedStyle({cell}).backgroundColor)()")
    o.page.evaluate(f"document.documentElement.style.setProperty('--cursor-style', '{style}')")
    after = o.page.evaluate(
        f"""() => {{ const tr = document.querySelector('tr.sel');
                   return {{bg: getComputedStyle({cell}).backgroundColor,
                           outline: getComputedStyle(tr).outlineStyle}}; }}"""
    )
    if expect == "outline":
        assert after["outline"] == "solid" and after["bg"] != base
    else:
        assert after["bg"] != base and after["outline"] in ("none", "")


def test_no_text_is_bold_except_titles(open_page: Any) -> None:
    for tab in ("people", "deadlines", "todo", "email", "status", "you", "settings"):
        o = open_page(tab)
        bold = o.page.evaluate(
            """() => [...document.querySelectorAll('body *')]
                 .filter(e => e.getClientRects().length && e.childNodes.length
                              && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())
                              && Number(getComputedStyle(e).fontWeight) >= 600)
                 .map(e => e.className || e.tagName)"""
        )
        # v17: the current tab's name is the title on pages with tabs
        # DESIGN 51: a group's name is a title too, as strong as the rows it heads
        allowed = {"page-title", "brand", "kit-title", "d-title", "subtab-name", "grp-name"}
        assert [b for b in bold if b.split()[0] not in allowed] == [], (tab, bold)


# ---- arrow keys everywhere ------------------------------------------------------------------------


@pytest.mark.parametrize("tab", GRIDS)
def test_arrow_keys_move_between_the_regions_of_a_grid_page(open_page: Any, tab: str) -> None:
    o = open_page(tab)
    o.key("ArrowDown")
    assert o.where() == "list"
    first = o.cursor()
    o.key("ArrowDown")
    second = o.cursor()
    assert first and second and first != second, (first, second)
    o.key("ArrowUp")
    assert o.cursor() == first
    # ← walks out through the cells to the sidebar
    for _ in range(14):
        if o.where() == "sidebar":
            break
        o.key("ArrowLeft")
    assert o.where() == "sidebar"
    # a tab of People lands on People's entry (v17)
    side = {"starred": "people", "email": "people"}.get(tab, tab)
    assert o.page.evaluate("document.activeElement.id") == "tab-" + side
    # → from the sidebar reaches the toolbar, ↓ comes down to the list
    o.key("ArrowRight")
    assert o.where() == "toolbar"
    for _ in range(4):
        if o.where() == "list":
            break
        o.key("ArrowDown")
    assert o.where() == "list"
    # ↑ from the first row reaches the toolbar
    o.key("Home")
    o.key("ArrowUp")
    assert o.where() == "toolbar"
    o.key("ArrowDown", "ArrowDown")
    assert o.where() == "list"
    # Esc goes up one level: the sidebar
    o.key("Escape")
    assert o.where() == "sidebar"


@pytest.mark.parametrize("tab", ["status", "you"])
def test_arrow_keys_move_between_the_regions_of_a_flow_page(open_page: Any, tab: str) -> None:
    o = open_page(tab)
    o.key("ArrowDown")
    assert o.where() == "list"
    first = o.cursor()
    o.key("ArrowDown")
    # Status with no status file has only a heading and the drop zone: the first step may already
    # be the last row, so the walk is checked in whichever direction there is room
    if o.cursor() == first:
        o.key("ArrowUp")
    assert o.cursor() != first
    o.key("ArrowLeft")
    assert o.where() == "sidebar"
    o.key("ArrowRight")
    assert o.where() == "toolbar"
    o.key("ArrowDown", "ArrowDown")
    assert o.where() == "list"
    for _ in range(40):
        if o.cursor() == first:
            break
        o.key("ArrowUp")
    o.key("ArrowUp")
    assert o.where() in ("toolbar", "list")


def test_the_kit_view_is_the_to_do_detail_region(open_page: Any) -> None:
    o = open_page("todo")
    o.key("ArrowDown")
    o.page.wait_for_selector("#panel-todo tr[data-key^='kit:']")
    o.page.focus("#panel-todo tr[data-key^='kit:'] .stop[data-key='title']")
    o.key("Enter")  # D080: only Enter opens; → stops at the row's last cell
    o.page.wait_for_selector(".kit-view")
    assert o.where() == "list"
    o.key("ArrowDown")
    o.key("ArrowDown")
    o.key("ArrowLeft")  # back out to the list
    o.page.wait_for_selector("#panel-todo .grid")
    assert o.page.locator(".kit-view").count() == 0
    assert o.cursor().startswith("kit:")
    o.key("ArrowLeft", "ArrowLeft")
    assert o.where() == "sidebar"


def test_enter_opens_a_rows_details_and_esc_comes_back(open_page: Any) -> None:
    o = open_page("deadlines")
    o.key("ArrowDown")
    for _ in range(14):  # D080: → stops at the last cell and ← comes back along the row
        o.key("ArrowRight")
        assert o.where() == "list"
    for _ in range(14):
        if o.page.evaluate("() => document.activeElement.matches('td.program')"):
            break
        o.key("ArrowLeft")
    o.key("Enter")
    assert o.where() == "detail"
    assert o.page.locator("#detail").is_visible()
    # D080 ("Yes, let it follow"): ← from the leftmost goes back to the row, the details stay open
    o.key("ArrowLeft")
    assert o.where() == "list" and o.page.locator("#detail").is_visible()
    o.key("Enter")
    assert o.where() == "detail"
    o.key("Escape")
    assert o.where() == "list"
    assert o.page.locator("#detail").is_hidden()


# ---- groups instead of repeated labels --------------------------------------------------------------


def test_opportunities_say_when_once_in_a_group_header(open_page: Any) -> None:
    o = open_page("deadlines")
    heads = o.page.locator("#panel-deadlines tr.grp .grp-name").all_inner_texts()
    assert heads[0] == "Closing this week"
    assert set(heads) <= {  # DESIGN.md 33: programs only, no "Emails in progress" or "Done"
        "Starred",
        "Closing this week",
        "Next few weeks",
        "Later",
        "Not announced",
        "Passed",
    }
    text = o.page.locator("#panel-deadlines").inner_text()
    for words in ("closing soon", "worth a look", "unrated", "highlight"):
        assert words not in text
    assert o.page.locator("#panel-deadlines .flag-red, #panel-deadlines .flag-yellow").count() == 0


def test_an_unconfirmed_date_has_one_quiet_marker_explained_in_the_header(open_page: Any) -> None:
    o = open_page("deadlines")
    cells = o.page.locator("#panel-deadlines td.date, #panel-deadlines td.left").all_inner_texts()
    assert not any("?" in c for c in cells)
    marked = o.page.locator("#panel-deadlines .unc")
    assert marked.count() >= 1
    # v9: a "~" in the date cell, no dotted "hover for more" underline, not on days left too
    assert marked.first.evaluate("e => getComputedStyle(e, '::before').content") == '"~"'
    style = marked.first.evaluate("e => getComputedStyle(e).textDecorationLine")
    assert style == "none"
    assert o.page.locator("#panel-deadlines td.left .unc").count() == 0
    assert "~ date not confirmed" in o.page.locator("#lens-strip").inner_text()


def test_the_to_do_list_is_grouped_by_when(open_page: Any) -> None:
    o = open_page("todo")
    heads = o.page.locator("#panel-todo tr.grp .grp-name").all_inner_texts()
    assert heads[:2] == ["Due today", "Due tomorrow"]
    assert "Missed" in heads
    rows = o.page.locator("#panel-todo tr[data-nav]").all_inner_texts()
    assert not any("missed ·" in r or "due today" in r for r in rows)
    assert "~ date not confirmed" in o.page.locator("#lens-strip").inner_text()


def test_the_to_do_list_uses_the_shared_grid_not_its_own_markup(open_page: Any) -> None:
    o = open_page("todo")
    assert o.page.locator("#panel-todo table.grid[role=grid]").count() == 1
    assert o.page.locator("#panel-todo .td-row, #panel-todo .td-wrap").count() == 0
    o.key("ArrowDown")
    o.key("x")
    o.page.wait_for_timeout(100)
    assert o.page.locator("#panel-todo tr.is-done").count() >= 1
    o.key(
        "Enter"
    )  # Enter on the title opens the kit or the deadline; here the cursor is still a row
    assert o.where() in ("list", "other")


# ---- settings ---------------------------------------------------------------------------------------


def test_settings_change_with_enter_and_persist(open_page: Any) -> None:
    o = open_page("settings")  # the cursor starts on the first setting: light or dark
    o.key("Enter")
    assert o.page.evaluate("document.documentElement.dataset.theme") == "light"
    o.key("ArrowDown", "Enter")  # cursor style
    assert (
        o.page.evaluate(
            "getComputedStyle(document.documentElement).getPropertyValue('--cursor-style').trim()"
        )
        == "outline"
    )
    assert o.page.evaluate("JSON.parse(localStorage.getItem('atelier.ui.v1')).cursor") == "outline"
    o.key("ArrowDown", "Enter")  # density
    assert (
        o.page.evaluate(
            "getComputedStyle(document.documentElement).getPropertyValue('--row-h').trim()"
        )
        == "38px"
    )
    heads = o.page.locator("#panel-settings tr.grp .grp-name").all_inner_texts()
    assert heads[:3] == ["Interest areas & weights", "Appearance", "Lists"]
    assert "Data & refresh" in heads


def test_data_and_refresh_absorbs_coverage(open_page: Any) -> None:
    o = open_page("settings")
    o.page.click("#panel-settings tr[data-key='coverage'] .stop")
    assert o.page.evaluate("document.body.dataset.tab") == "coverage"


def test_a_page_not_in_the_sidebar_is_still_reachable_from_the_jump_box(open_page: Any) -> None:
    o = open_page("people")
    o.key("Meta+k")
    o.page.keyboard.type("coverage")
    o.key("Enter")
    assert o.page.evaluate("document.body.dataset.tab") == "coverage"
