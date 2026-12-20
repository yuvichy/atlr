"""The To do page (tab 2, DESIGN.md v13 and the design system, entry 117): one shared table.grid
of application kits, starred deadlines and your own tasks, grouped by when (Due today, Due
tomorrow, This week, Next few weeks, Later, No date, Missed, Done) with a check cell and a title
cell, and the keyboard-first kit view (j k c C o x Left Esc) that copies rich text for Google Docs.

Headless Chromium with its sandbox on; the kits are served by the real local server; the clock
is pinned to Sat 19 Dec 2026, 18:00 in Chicago, so "today" has 6 hours left.
"""

import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    CLIPBOARD_STUB,
    answer_locally,
    details,
    ids_of,
    launch,
    patch_items,
    press,
    v6_items,
    write_v6,
)

from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

NOW = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)  # 18:00 in Chicago on 19 Dec
V2_KEY = "atelier.status.v2"
UI_KEY = "atelier.ui.v1"

KIT = """# {title}

## At a glance

- **Deadline:** {note}
{due}- **Link:** https://example.org/{slug}.

## Exactly what they ask

**Basic profile**

- Name, email
  - nested *hint* with `code`
- [ ] **Pick a cohort:** intensive
1. First step
2. Second step, see [the page](https://example.org/page)

Plain paragraph.

## Submit steps

1. Open https://forms.example.org/{slug}.
"""

KITS = {
    "2026-10-30-neurocomp-travel-grant": "Neurocomp Undergraduate Travel Grant",
    "2026-12-19-today-course": "Today course",
    "2026-12-19-too-late": "Too late form",
    "2026-12-20-tomorrow-course": "Tomorrow course",
    "2026-12-20-aoe-thing": "AoE thing",
    "2027-01-10-later-fellowship": "Later fellowship",
}
# exact due lines (ISO 8601 with offset); the others fall back to the filename day, 23:59 Chicago
DUE = {
    "2026-12-19-too-late": "2026-12-19T17:00-06:00",
    "2026-12-20-tomorrow-course": "2026-12-20T14:00-06:00",
    "2026-12-20-aoe-thing": "2026-12-21T05:59-06:00",
}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("todo-page") / "site"
    write_v6(out)

    def dated(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == "Neuroscience summer fellowship":
                it["deadline"] = "2026-12-22"
                it["deadline_kind"] = "confirmed"

    patch_items(out, dated)
    return out


@pytest.fixture
def kits(tmp_path: Path) -> Path:
    d = tmp_path / "local" / "applications"
    d.mkdir(parents=True)
    for slug, title in KITS.items():
        due = f"- **Due:** {DUE[slug]} (the kit's own words)\n" if slug in DUE else ""
        text = KIT.format(title=title, slug=slug, note=f"{slug[:10]} at midnight", due=due)
        (d / f"{slug}.md").write_text(text, encoding="utf-8")
    (d / "README.md").write_text("# readme\n", encoding="utf-8")
    return d


@pytest.fixture
def served(site: Path, kits: Path) -> Iterator[str]:
    local = kits.parent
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


ROWS_JS = """(g) => {
  let cur = "";
  const out = [];
  for (const tr of document.querySelectorAll("#panel-todo tbody tr")) {
    if (tr.classList.contains("grp")) {
      cur = [...tr.classList].find((c) => c.startsWith("grp-")).slice(4);
      continue;
    }
    if (tr.dataset.nav === undefined) continue;
    if (g !== "open" ? cur !== g : ["missed", "done"].includes(cur)) continue;
    const t = (sel) => tr.querySelector(sel).textContent.trim();
    out.push({ key: tr.dataset.key, cls: tr.className, title: t("td.program"),
               date: t("td.date"), left: t("td.left"), group: cur });
  }
  return out;
}"""


class Page:
    def __init__(
        self,
        browser: Any,
        url: str,
        *,
        scheme: str = "light",
        width: int = 1440,
        height: int = 900,
        state: dict[str, Any] | None = None,
        rows: bool = True,
    ) -> None:
        self.context = browser.new_context(
            viewport={"width": width, "height": height},
            reduced_motion="reduce",
            color_scheme=scheme,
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
        self.context.add_init_script(CLIPBOARD_STUB)
        self.context.add_init_script(
            """window.__rich = [];
            document.addEventListener('copy', (e) => {
              if (e.clipboardData && e.clipboardData.getData('text/html'))
                window.__rich.push({html: e.clipboardData.getData('text/html'),
                                    text: e.clipboardData.getData('text/plain')});
            });"""
        )
        if state is not None:
            self.context.add_init_script(
                f"if (!localStorage.getItem({json.dumps(V2_KEY)})) "
                f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(state))});"
            )
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.clock.set_fixed_time(NOW)
        self.page.goto(url + "#todo")
        self.page.wait_for_selector("#panel-todo table.grid")
        if rows:
            self.page.wait_for_selector("#panel-todo tr[data-nav]")
            # the cursor lands on the first row once the kits have arrived
            self.page.wait_for_function(
                "() => !!document.activeElement.closest('#panel-todo tr[data-nav]')"
            )

    def text(self, sel: str) -> list[str]:
        return [t.strip() for t in self.page.locator(sel).all_inner_texts()]

    def rows(self, group: str) -> list[dict[str, str]]:
        """The rows under one group header ("open" is every group but Missed and Done)."""
        out: list[dict[str, str]] = self.page.evaluate(ROWS_JS, group)
        return out

    def names(self, group: str) -> list[str]:
        return [r["title"] for r in self.rows(group)]

    def lefts(self, group: str) -> list[str]:
        return [r["left"] for r in self.rows(group)]

    def heads(self) -> list[str]:
        return self.text("#panel-todo tr.grp .grp-name")

    def row(self, key: str) -> Any:
        return self.page.locator(f"#panel-todo tr[data-nav][data-key='{key}']")

    def close(self) -> None:
        self.context.close()


@pytest.fixture
def todo(browser: Any, served: str) -> Iterator[Page]:
    p = Page(browser, served)
    yield p
    assert p.errors == []
    p.close()


def goto_row(page: Any, key: str) -> None:
    """Walk the cursor down to a row with the arrow key (a programmatic focus is not a move)."""
    for _ in range(30):
        if cursor(page) == key:
            return
        page.keyboard.press("ArrowDown")
    raise AssertionError(f"the cursor never reached {key}")


def cursor(page: Any) -> str:
    """The key of the row the cursor is on (a section's key inside a kit)."""
    out: str = page.evaluate(
        """(() => { const a = document.activeElement;
          const r = a.closest('tr[data-nav]');
          return r ? r.dataset.key : (a.dataset.key || a.id || a.tagName); })()"""
    )
    return out


TODAY = "kit:2026-12-19-today-course"
TOMORROW = "kit:2026-12-20-tomorrow-course"


# ---- the page and its tab ------------------------------------------------------------------


def test_the_tabs_are_numbered_and_opportunities_is_its_own_page(todo: Page) -> None:
    page = todo.page
    names = todo.text("#pages .tab:not([hidden]) .tab-name")
    assert names == ["Research", "To do", "Opportunities", "Status", "You", "Settings"]
    keys = page.eval_on_selector_all(
        "#pages .tab:not([hidden])", "bs => bs.map(b => b.getAttribute('aria-keyshortcuts'))"
    )
    assert keys == ["1", "2", "3", "4", "5", ","]  # v17: in visual order
    press(page, "3")
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    page.wait_for_selector("#panel-deadlines .grid")
    press(page, "2")
    assert page.evaluate("document.body.dataset.tab") == "todo"
    assert page.locator("#panel-todo").is_visible()
    assert page.locator("#panel-deadlines").is_hidden()


def test_the_help_sheet_lists_the_pages_and_the_todo_keys(todo: Page) -> None:
    press(todo.page, "?")
    text = todo.page.inner_text("#help-box")
    assert "1 Research, 2 To do, 3 Opportunities, 4 Status, 5 You · , Settings" in text
    # P2: grouped by page; To do's keys sit under its own heading
    todo = todo.page.inner_text("#help-box .help-grp[data-page=todo]")
    assert todo.startswith("To do") and "h hide done" in todo


def test_the_sidebar_counts_what_is_left_to_do(todo: Page) -> None:
    assert todo.page.inner_text("#count-todo") == "4"


def test_the_page_is_the_shared_grid_with_the_check_and_title_stops(todo: Page) -> None:
    page = todo.page
    assert page.locator("#panel-todo table.grid[role=grid]").count() == 1
    assert page.locator("#panel-todo .td-row, #panel-todo .td-wrap, .td-sec").count() == 0
    first = page.locator("#panel-todo tr[data-nav]").first
    assert first.locator(".stop[data-action=td-done]").count() == 1
    assert first.locator(".stop[data-action=td-open]").count() == 1
    assert page.evaluate("document.activeElement.dataset.action") == "td-open"


# ---- grouped by when: today and tomorrow first, missed last -------------------------------------


def test_kits_are_grouped_by_when_and_sorted_with_a_countdown(todo: Page) -> None:
    assert todo.heads() == ["Due today", "Due tomorrow", "Next few weeks", "Missed"]
    assert todo.names("open") == [
        "Today course",
        "Tomorrow course",
        "AoE thing",
        "Later fellowship",
    ]
    assert todo.names("today") == ["Today course"]
    assert todo.names("tomorrow") == ["Tomorrow course", "AoE thing"]
    assert todo.names("weeks") == ["Later fellowship"]
    # one countdown (DESIGN 44), in hours inside a day when the time is stated (DESIGN 53)
    assert todo.lefts("open") == ["today", "20 hours left", "1d", "22d"]
    # the group header says it once: no row repeats "due today" or "missed"
    rows = todo.text("#panel-todo tr[data-nav]")
    assert not any("due today" in r or "due tomorrow" in r or "missed" in r for r in rows)


def test_the_groups_say_how_many_rows_they_hold(todo: Page) -> None:
    assert todo.text("#panel-todo tr.grp .grp-n") == ["1", "2", "1", "2"]


def test_today_and_tomorrow_are_loud_in_words_not_in_bold(todo: Page) -> None:
    """Nothing is bold without a reason. The header carries the urgency."""
    css = todo.page.evaluate(
        """() => [...document.querySelectorAll('#panel-todo tr[data-nav]')].map((r) => {
            const l = getComputedStyle(r.querySelector('td.left'));
            const n = getComputedStyle(r.querySelector('td.program'));
            return [parseInt(l.fontWeight), parseInt(n.fontWeight), parseFloat(n.fontSize)];
        })"""
    )
    assert all(w[0] < 600 and w[1] < 600 for w in css), css
    assert len({w[2] for w in css}) == 1, css  # one size: today's rows are not bigger


def test_an_expired_kit_is_missed_not_due(todo: Page) -> None:
    assert todo.names("missed") == ["Too late form", "Neurocomp Undergraduate Travel Grant"]
    assert "Neurocomp Undergraduate Travel Grant" not in todo.names("open")
    assert todo.lefts("missed") == ["passed", "50d ago"]  # "today" is still ahead (DESIGN 53)
    assert todo.heads()[-1] == "Missed"
    assert all("is-grey" in r["cls"] for r in todo.rows("missed"))
    assert todo.page.inner_text("#count-todo") == "4"  # a missed kit is not counted as due


def test_a_date_that_is_assumed_has_the_quiet_marker_and_the_band_explains_it(
    todo: Page,
) -> None:
    page = todo.page
    marked = page.locator("#panel-todo td.date .unc")
    assert marked.count() >= 1
    # v9: a "~" before the date, no dotted underline (it read as "hover for more")
    assert marked.first.evaluate("e => getComputedStyle(e, '::before').content") == '"~"'
    assert marked.first.evaluate("e => getComputedStyle(e).textDecorationLine") == "none"
    assert "~ date not confirmed" in page.inner_text("#lens-strip")
    # an exact time ("Due:" line in the kit) is confirmed: no marker on that row
    assert todo.row(TOMORROW).locator(".unc").count() == 0
    assert todo.row(TODAY).locator("td.date .unc").count() == 1
    dates = todo.text("#panel-todo td.date")
    assert not any("?" in d or "assumed" in d for d in dates)


# ---- keys on the list and inside a kit ---------------------------------------------------------


def test_j_k_move_and_enter_opens_a_kit_and_esc_returns(todo: Page) -> None:
    page = todo.page
    assert cursor(page) == TODAY
    press(page, "j")
    assert cursor(page) == TOMORROW  # the group header is skipped
    press(page, "k")
    assert cursor(page) == TODAY
    press(page, "j", "Enter")
    assert page.locator(".kit-view .kit-title").inner_text() == "Tomorrow course"
    assert todo.text(".kit-sec h3") == ["At a glance", "Exactly what they ask", "Submit steps"]
    assert cursor(page) == "s0"
    press(page, "j")
    assert cursor(page) == "s1"
    press(page, "Escape")
    assert page.locator(".kit-view").count() == 0
    assert cursor(page) == TOMORROW
    assert page.evaluate("document.body.dataset.tab") == "todo"


def test_left_closes_a_kit_like_esc(todo: Page) -> None:
    page = todo.page
    press(page, "ArrowDown", "Enter")
    page.wait_for_selector(".kit-view")
    press(page, "ArrowDown", "ArrowLeft")
    assert page.locator(".kit-view").count() == 0
    assert cursor(page) == TOMORROW


def test_arrows_move_the_cursor_like_j_and_k(todo: Page) -> None:
    page = todo.page
    press(page, "ArrowDown", "ArrowDown")
    assert cursor(page) == "kit:2026-12-20-aoe-thing"
    press(page, "ArrowUp")
    assert cursor(page) == TOMORROW
    assert todo.row(TOMORROW).get_attribute("aria-selected") == "true"
    assert todo.page.locator("#panel-todo tr[aria-selected=true][data-nav]").count() == 1


def test_the_focused_section_marks_its_heading_without_a_ring_in_both_themes(
    browser: Any, served: str
) -> None:
    """P3 (DESIGN.md 35): no ring and no deep fill across the prose; the heading's words carry the
    cursor fill and its 2px foot rule, a mark at least 3:1 against the page."""
    for scheme in ("light", "dark"):
        p = Page(browser, served, scheme=scheme)
        press(p.page, "Enter", "j")
        got = p.page.evaluate(
            """() => {
              const s = getComputedStyle(document.activeElement);
              const h = getComputedStyle(document.activeElement.querySelector('.kit-sh h3'));
              const rgb = (c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number).map((v) => (c.startsWith("color(") ? v * 255 : v));
              const lum = (c) => { const [r, g, b] = rgb(c).map((v) => { v /= 255;
                return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
                return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
              const bg = getComputedStyle(document.body).backgroundColor;
              const mark = h.boxShadow.match(/rgba?\\([^)]*\\)/)[0];
              const a = lum(mark) + 0.05, b = lum(bg) + 0.05;
              return [s.outlineStyle, h.boxShadow.includes('-2px'), Math.max(a, b) / Math.min(a, b)];
            }"""
        )
        assert got[0] == "none" and got[1] and got[2] >= 3, (scheme, got)
        assert p.errors == []
        p.close()


def test_c_copies_the_section_as_rich_text_with_a_plain_fallback_and_a_toast(todo: Page) -> None:
    page = todo.page
    press(page, "Enter", "j", "c")
    [rich] = page.evaluate("window.__rich")
    html, text = rich["html"], rich["text"]
    assert "<h2>Exactly what they ask</h2>" in html
    assert "<ul>" in html and "<ol>" in html and "<li>" in html
    assert "<b>Pick a cohort:</b>" in html and "<i>hint</i>" in html and "<code>code</code>" in html
    assert 'href="https://example.org/page"' in html
    assert "style=" not in html and "<script" not in html
    assert text.splitlines()[0] == "Exactly what they ask"
    assert "- Name, email" in text and "  - nested hint with code" in text
    assert "1. First step" in text and "- [ ] Pick a cohort: intensive" in text
    assert "Copied “Exactly what they ask”" in page.inner_text("#td-toast")
    assert page.locator("#td-toast.on").count() == 1


def test_a_nested_list_is_a_real_nested_list(todo: Page) -> None:
    press(todo.page, "Enter", "j", "c")
    html = todo.page.evaluate("window.__rich")[0]["html"]
    assert "<ul><li>Name, email<ul><li>" in html


def test_capital_c_copies_the_whole_kit(todo: Page) -> None:
    page = todo.page
    press(page, "Enter", "Shift+C")
    [rich] = page.evaluate("window.__rich")
    assert rich["html"].startswith("<h1>Today course</h1><h2>At a glance</h2>")
    assert rich["html"].count("<h2>") == 3
    assert rich["text"].splitlines()[0] == "Today course"
    assert "Submit steps" in rich["text"]
    assert "whole kit" in page.inner_text("#td-toast")


def test_the_copy_falls_back_to_plain_text_when_the_browser_refuses(todo: Page) -> None:
    page = todo.page
    page.evaluate("document.execCommand = () => false")
    press(page, "Enter", "j", "c")
    assert page.evaluate("window.__rich") == []
    [plain] = page.evaluate("window.__copied")
    assert plain.startswith("Exactly what they ask\n")
    assert "as plain text" in page.inner_text("#td-toast")


def test_the_copy_button_copies_that_section(todo: Page) -> None:
    page = todo.page
    press(page, "Enter")
    page.locator(".kit-sec").nth(2).locator(".kit-copy").click()
    [rich] = page.evaluate("window.__rich")
    assert rich["html"].startswith("<h2>Submit steps</h2>")


def test_o_opens_the_form_in_a_new_tab(todo: Page) -> None:
    page = todo.page
    with todo.context.expect_page() as popup:
        press(page, "o")
    assert popup.value.url == "https://forms.example.org/2026-12-19-today-course"
    press(page, "j", "Enter")
    with todo.context.expect_page() as popup:
        press(page, "o")
    assert popup.value.url == "https://forms.example.org/2026-12-20-tomorrow-course"


def test_kit_text_is_placed_with_text_nodes_only(todo: Page) -> None:
    press(todo.page, "Enter")
    assert todo.page.locator(".kit-body script, .kit-body img").count() == 0
    hrefs = todo.page.eval_on_selector_all(
        ".kit-body a", "(as) => as.map((a) => [a.href, a.target, a.rel])"
    )
    assert hrefs and all(h[1] == "_blank" and "noopener" in h[2] for h in hrefs)


def test_clicking_a_title_opens_the_kit_and_the_back_button_returns(todo: Page) -> None:
    page = todo.page
    todo.row(TOMORROW).locator("td.program").click()
    page.wait_for_selector(".kit-view")
    assert page.locator(".kit-title").inner_text() == "Tomorrow course"
    page.locator(".td-back").click()
    page.wait_for_selector("#panel-todo table.grid")
    assert cursor(page) == TOMORROW


# ---- done: strike, grey, sink into the Done group, persist, hide ---------------------------------


def contrast(page: Any, sel: str) -> float:
    out: float = page.evaluate(
        """(sel) => {
          const rgb = (c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number).map((v) => (c.startsWith("color(") ? v * 255 : v));
          const lum = (c) => { const [r, g, b] = rgb(c).map((v) => { v /= 255;
            return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
            return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
          const a = lum(getComputedStyle(document.querySelector(sel)).color) + 0.05;
          const b = lum(getComputedStyle(document.body).backgroundColor) + 0.05;
          return Math.max(a, b) / Math.min(a, b);
        }""",
        sel,
    )
    return out


def test_x_marks_done_strikes_greys_sinks_and_x_undoes(todo: Page) -> None:
    page = todo.page
    press(page, "x")
    assert todo.names("open") == ["Tomorrow course", "AoE thing", "Later fellowship"]
    assert todo.names("done") == ["Today course"]
    assert todo.heads()[-1] == "Done" and "Missed" in todo.heads()
    row = todo.row(TODAY)
    assert "is-done" in row.get_attribute("class")
    title = row.locator("td.program")
    assert "line-through" in title.evaluate("e => getComputedStyle(e).textDecorationLine")
    assert row.locator("td.check").text_content().strip() == "✓"
    assert row.locator("td.check").get_attribute("aria-label").startswith("Done, undo")
    # v18: in the Done section, the status word and the day it was finished
    assert row.locator("td.step").inner_text() == "done"
    assert row.locator("td.left").inner_text() == "Dec 19"  # P12: the one cell date form
    assert page.inner_text("#count-todo") == "3"
    assert cursor(page) == TOMORROW  # the cursor stays at its place
    page.wait_for_function(
        "fetch('/api/state').then(r => r.status === 200 ? r.json() : {items: {}}).then(s => "
        "s.items['kit:2026-12-19-today-course'] && s.items['kit:2026-12-19-today-course'].done)"
    )
    goto_row(page, TODAY)
    press(page, "x")
    assert todo.names("open")[:2] == ["Today course", "Tomorrow course"]
    assert todo.names("done") == []
    assert "is-done" not in todo.row(TODAY).get_attribute("class")


def test_the_check_cell_toggles_done_too(todo: Page) -> None:
    page = todo.page
    todo.row(TOMORROW).locator("td.check").click()
    assert todo.names("done") == ["Tomorrow course"]
    todo.row(TOMORROW).locator("td.check").click()
    assert todo.names("done") == []
    assert todo.names("open") == [
        "Today course",
        "Tomorrow course",
        "AoE thing",
        "Later fellowship",
    ]
    assert page.locator(".kit-view").count() == 0  # a click on the check never opens the kit


def test_the_check_is_off_the_arrow_path_and_left_reaches_the_sidebar(todo: Page) -> None:
    """P9 (DESIGN 41): Enter on the check marked a row done without a word; the check is for the
    mouse now, x marks done (and says so), and ← from the title goes to the sidebar."""
    page = todo.page
    press(page, "ArrowLeft")
    assert page.evaluate("document.activeElement.dataset.key") != "check"
    assert page.evaluate("!!document.activeElement.closest('#pages')")
    assert todo.names("done") == []


def test_done_is_undoable_with_the_global_undo(todo: Page) -> None:
    press(todo.page, "x", "Meta+z")
    assert todo.names("open")[0] == "Today course"


def test_done_text_is_grey_but_legible_in_both_themes(browser: Any, served: str) -> None:
    for scheme in ("light", "dark"):
        p = Page(browser, served, scheme=scheme)
        press(p.page, "x")
        assert contrast(p.page, "tr.is-done td.program") >= 3, scheme
        assert contrast(p.page, "tr.is-done td.date") >= 3, scheme
        assert contrast(p.page, "tr.is-grey td.program") >= 4.4, scheme
        assert contrast(p.page, "tr.is-grey td.left") >= 4.4, scheme
        assert contrast(p.page, "tr.grp .grp-name") >= 4.4, scheme
        dim = p.page.evaluate(
            "[...document.querySelectorAll('tr.is-done td.program, tr.is-grey td.program')]"
            ".map((e) => getComputedStyle(e).color)"
        )
        assert all(c != "rgba(0, 0, 0, 0)" for c in dim), scheme
        press(p.page, "Enter")
        assert contrast(p.page, ".kit-title") >= 3
        p.close()


def test_a_done_missed_kit_leaves_the_missed_group(todo: Page) -> None:
    todo.row("kit:2026-10-30-neurocomp-travel-grant").locator("td.check").click()
    assert todo.names("missed") == ["Too late form"]
    assert todo.names("done") == ["Neurocomp Undergraduate Travel Grant"]
    assert todo.lefts("done")[0] == "Dec 19"  # v18: the day it was finished (P12's form)


def test_hide_done_is_off_by_default_and_h_toggles_and_remembers(browser: Any, served: str) -> None:
    p = Page(browser, served)
    page = p.page
    assert page.locator(".td-hide").get_attribute("aria-pressed") == "false"
    press(page, "x", "h")
    assert p.names("open") == ["Tomorrow course", "AoE thing", "Later fellowship"]
    assert p.names("done") == [] and "Done" not in p.heads()
    assert page.locator(".td-hide").get_attribute("aria-pressed") == "true"
    assert json.loads(page.evaluate(f"localStorage.getItem('{UI_KEY}')"))["hideDone"] is True
    page.reload()
    page.wait_for_selector("#panel-todo tr[data-nav]")
    assert p.names("open") == ["Tomorrow course", "AoE thing", "Later fellowship"]
    page.locator(".td-hide").click()
    assert p.names("done") == ["Today course"]
    assert p.errors == []
    p.close()


def test_x_inside_a_kit_marks_the_kit_done(todo: Page) -> None:
    page = todo.page
    press(page, "Enter", "x")
    assert "is-done" in page.locator(".kit-title").get_attribute("class")
    press(page, "Escape")
    assert todo.names("done") == ["Today course"]


# ---- the other things on the page, and what happens without a server --------------------------


def starred_state() -> tuple[dict[str, str], dict[str, Any]]:
    ids = ids_of(v6_items())
    state = {
        "version": 2,
        "items": {
            ids["Neuroscience summer fellowship"]: {
                "star": True,
                "star_at": "2026-12-10T10:00:00Z",
            },
            "manual:t1": {"star": True, "star_at": "2026-12-10T10:00:00Z", "due": "2026-12-21"},
            "manual:t2": {"star": True, "star_at": "2026-12-10T10:00:00Z"},
        },
        "manual": [
            {
                "id": "manual:t1",
                "title": "Email the registrar",
                "kind": "other",
                "url": "",
                "added": "2026-12-10T10:00:00Z",
            },
            {
                "id": "manual:t2",
                "title": "Renew passport",
                "kind": "other",
                "url": "",
                "added": "2026-12-10T10:00:00Z",
            },
        ],
    }
    return ids, state


def test_starred_deadlines_and_your_tasks_are_listed_with_done(browser: Any, site: Path) -> None:
    ids, state = starred_state()
    p = Page(browser, (site / "index.html").as_uri(), state=state)
    page = p.page
    assert p.heads() == ["Closing this week", "No date"]  # P12: Opportunities' name
    assert p.names("week") == ["Email the registrar", "Neuroscience summer fellowship"]
    assert p.lefts("week") == ["2d", "3d"]
    assert p.names("undated") == ["Renew passport"]
    assert p.lefts("undated") == [""]
    neuro = ids["Neuroscience summer fellowship"]
    # a confirmed deadline has no dotted marker
    assert p.row(neuro).locator(".unc").count() == 0
    goto_row(page, neuro)
    press(page, "x")
    assert "is-done" in p.row(neuro).get_attribute("class")
    assert p.names("done") == ["Neuroscience summer fellowship"]
    assert (
        json.loads(page.evaluate(f"localStorage.getItem('{V2_KEY}')"))["items"][neuro]["done"]
        is True
    )
    # D135, turned round: a task went to Opportunities, a list of programs. It stays on To do, and
    # Enter opens the form you wrote it in
    goto_row(page, "manual:t2")
    press(page, "Enter")
    assert page.evaluate("document.body.dataset.tab") == "todo"
    assert page.locator("#entry").is_visible()
    assert page.input_value("#entry-title") == "Renew passport"
    press(page, "Escape")
    assert p.errors == []
    p.close()


def test_a_task_that_is_past_and_not_done_is_missed(browser: Any, site: Path) -> None:
    state = {
        "version": 2,
        "items": {
            "manual:t1": {"star": True, "star_at": "2026-12-10T10:00:00Z", "due": "2026-12-18"}
        },
        "manual": [
            {
                "id": "manual:t1",
                "title": "Email the registrar",
                "kind": "other",
                "url": "",
                "added": "2026-12-10T10:00:00Z",
            }
        ],
    }
    p = Page(browser, (site / "index.html").as_uri(), state=state)
    assert p.names("missed") == ["Email the registrar"]
    assert p.lefts("missed") == ["1d ago"]
    p.close()


def test_an_unconfirmed_deadline_gets_the_dotted_marker(browser: Any, site: Path) -> None:
    ids = ids_of(v6_items())

    def unconfirmed(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == "Neuroscience summer fellowship":
                it["deadline_kind"] = "unconfirmed"

    out = site.parent / "site-unconfirmed"
    write_v6(out)
    patch_items(out, unconfirmed)
    patch_items(
        out,
        lambda items: [
            i.update(deadline="2026-12-22")
            for i in items
            if i["title"] == "Neuroscience summer fellowship"
        ],
    )
    state = {
        "version": 2,
        "items": {
            ids["Neuroscience summer fellowship"]: {"star": True, "star_at": "2026-12-10T10:00:00Z"}
        },
        "manual": [],
    }
    p = Page(browser, (out / "index.html").as_uri(), state=state)
    assert p.row(ids["Neuroscience summer fellowship"]).locator("td.date .unc").count() == 1
    assert "~ date not confirmed" in p.page.inner_text("#lens-strip")
    p.close()


def test_without_the_server_the_page_says_how_to_see_kits(browser: Any, site: Path) -> None:
    p = Page(browser, (site / "index.html").as_uri(), rows=False)
    assert "atlr serve" in p.text("#panel-todo tr.empty")[0]
    assert p.page.locator("#panel-todo tr[data-nav]").count() == 0
    assert p.errors == []
    p.close()


def test_an_unreadable_kit_list_says_so(browser: Any, served: str) -> None:
    p = Page(browser, served)
    p.page.route("**/api/kits", lambda r: r.fulfill(status=500, body="no"))
    p.page.reload()
    p.page.wait_for_selector("#panel-todo tr.empty")
    assert "Could not read your kits" in p.text("#panel-todo tr.empty")[0]
    p.errors.clear()
    p.close()


def test_a_server_without_kits_says_so(browser: Any, site: Path, tmp_path: Path) -> None:
    local = tmp_path / "local"
    (local / "applications").mkdir(parents=True)
    srv = make_server(
        site,
        TrackingStore(local / "tracking.json", backups=local / "b"),
        port=0,
        kits_dir=local / "applications",
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        p = Page(browser, f"http://127.0.0.1:{srv.server_address[1]}/", rows=False)
        p.page.wait_for_function(
            "() => ((document.querySelector('#panel-todo tr.empty') || {}).textContent || '')"
            ".includes('No application kits')"
        )
        p.close()
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_nothing_overflows_sideways(browser: Any, served: str, width: int) -> None:
    p = Page(browser, served, width=width)
    overflow = "(() => { const v = document.getElementById('views'); return v.scrollWidth <= v.clientWidth; })()"
    assert p.page.evaluate(overflow)
    press(p.page, "Enter")
    assert p.page.evaluate(overflow)
    p.close()


def test_the_cursor_starts_on_the_first_row_once_the_kits_arrive(browser: Any, served: str) -> None:
    """Fixed by the combined QA (DESIGN 50): a cursor still on row 0 when the kits come stays on
    row 0 (it followed the first row drawn before them, manual:t1, to the 4th row)."""
    _, state = starred_state()
    p = Page(browser, served, state=state)
    p.page.wait_for_function(
        "() => { const r = document.activeElement.closest('tr[data-nav]');"
        " return !!r && r.dataset.key === 'kit:2026-12-19-today-course'; }"
    )
    p.close()


# ---- exact due times, the top band, the sticky header, keys and the Status page ----------------


def test_the_time_is_shown_and_an_assumed_one_is_dotted(todo: Page) -> None:
    # P12: "Dec 20, 2:00 PM", no weekday or zone; a kit with no "Due:" line has no hour to state
    assert [t.lstrip("~") for t in todo.text("#panel-todo td.date")[:4]] == [
        "Dec 19",
        "Dec 20, 2:00 PM",
        "Dec 21, 5:59 AM",
        "Jan 10",
    ]
    assert todo.row(TODAY).locator("td.date .unc").count() == 1
    assert todo.row(TOMORROW).locator("td.date .unc").count() == 0
    assert todo.row("kit:2026-12-20-aoe-thing").locator("td.date .unc").count() == 0


def test_the_title_count_and_hide_toggle_live_in_the_top_band(todo: Page) -> None:
    page = todo.page
    assert page.locator("#lens-strip .lead").inner_text().startswith("4 things to do")
    assert page.locator("#lens-strip .td-hide").count() == 1
    assert page.locator("#panel-todo .td-head, #panel-todo .td-hide").count() == 0
    page.locator("#lens-strip .td-hide").click()
    assert page.locator("#lens-strip .td-hide").get_attribute("aria-pressed") == "true"


def test_the_footer_hints_follow_the_list_and_the_kit(todo: Page) -> None:
    page = todo.page
    keys = page.inner_text("#keys")
    assert "⏎ open" in keys and "x done" in keys and "h hide done" in keys
    press(page, "Enter")
    keys = page.inner_text("#keys")
    assert (
        "c copy it" in keys
        and "j k sections" in keys
        and "⏎ open" not in keys
        and "Esc back" in keys
    )
    press(page, "Escape")
    assert "⏎ open" in page.inner_text("#keys")


def test_a_focused_section_is_never_under_the_sticky_header(todo: Page) -> None:
    page = todo.page
    press(page, "Enter")
    for _ in range(3):
        press(page, "j")
        got = page.evaluate(
            """() => [document.activeElement.getBoundingClientRect().top,
                      document.querySelector('.kit-head').getBoundingClientRect().bottom]"""
        )
        assert got[0] >= got[1] - 1, got


def test_f_opens_the_form_c_copies_a_kit_from_the_list_and_d_shows_the_deadline(todo: Page) -> None:
    page = todo.page
    with todo.context.expect_page() as popup:
        press(page, "f")
    assert popup.value.url == "https://forms.example.org/2026-12-19-today-course"
    press(page, "c")
    [rich] = page.evaluate("window.__rich")
    assert rich["html"].startswith("<h1>Today course</h1>") and "xmlns" not in rich["html"]
    assert "whole kit" in page.inner_text("#td-toast")
    press(page, "Enter")
    note = page.locator(".kit-note")
    assert note.inner_text().startswith("Deadline: 2026-12-19 at midnight")
    assert note.get_attribute("aria-expanded") == "false"
    press(page, "d")
    assert note.get_attribute("aria-expanded") == "true"
    press(page, "d")
    assert note.get_attribute("aria-expanded") == "false"
    with todo.context.expect_page() as popup:
        press(page, "f")
    assert popup.value.url.endswith("2026-12-19-today-course")


def test_the_cursor_row_is_tinted_and_no_row_has_a_side_bar(todo: Page) -> None:
    """One cursor for every page: a tint on the row, no bar down its left edge."""
    got = todo.page.evaluate(
        """() => {
          const bg = (r) => getComputedStyle(r.querySelector('td.program')).backgroundColor;
          const rows = [...document.querySelectorAll('#panel-todo tr[data-nav]')];
          const cur = document.activeElement.closest('tr[data-nav]');
          const other = rows.find((r) => r !== cur);
          const bars = rows.map((r) => ['borderLeftWidth', 'boxShadow', 'outlineStyle']
            .map((k) => getComputedStyle(r)[k]).join('|'));
          return [bg(cur), bg(other), bars];
        }"""
    )
    assert got[0] != got[1], got
    assert all(b.startswith("0px|none|none") for b in got[2]), got[2]


def test_the_toast_sits_in_the_top_band_not_over_the_rows(todo: Page) -> None:
    press(todo.page, "Enter", "c")
    box = todo.page.evaluate("document.getElementById('td-toast').getBoundingClientRect().bottom")
    assert box < 77


def test_a_kit_done_mark_is_not_an_orphan_on_the_status_page(browser: Any, site: Path) -> None:
    state = {
        "version": 2,
        "items": {
            "kit:2026-12-19-today-course": {"done": True, "done_at": "2026-12-19T10:00:00Z"},
            "gone-program-id": {"star": True, "star_at": "2026-12-10T10:00:00Z"},
        },
        "manual": [],
    }
    p = Page(browser, (site / "index.html").as_uri(), state=state, rows=False)
    p.page.goto((site / "index.html").as_uri() + "#status")
    p.page.reload()
    p.page.wait_for_selector("#panel-status [data-row]")
    p.page.click("#s-orphans h2")  # P11: old saved items are folded at the end of Status
    p.page.wait_for_selector("#s-orphans .orphan")
    keys = p.page.eval_on_selector_all(
        "#panel-status .orphan", "(n) => n.map((e) => e.dataset.key)"
    )
    assert keys == ["orphan-gone-program-id"]
    p.errors.clear()
    p.close()


def test_a_deadline_before_six_am_belongs_to_the_evening_before(
    browser: Any, site: Path, tmp_path: Path
) -> None:
    """NIGHT_CUTOFF_HOUR = 6: 5:59 AM is "tonight", 6:00 AM is "tomorrow". Now is Sat 18:00."""
    local = tmp_path / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    for slug, due in (
        ("2026-12-20-before-six", "2026-12-20T05:59-06:00"),
        ("2026-12-20-at-six", "2026-12-20T06:00-06:00"),
        ("2026-12-21-monday-before-six", "2026-12-21T05:59-06:00"),
        ("2026-12-22-tuesday-before-six", "2026-12-22T05:59-06:00"),
    ):
        text = KIT.format(title=slug, slug=slug, note="n", due=f"- **Due:** {due}\n")
        (kits / f"{slug}.md").write_text(text, encoding="utf-8")
    srv = make_server(
        site, TrackingStore(local / "tracking.json", backups=local / "b"), port=0, kits_dir=kits
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        p = Page(browser, f"http://127.0.0.1:{srv.server_address[1]}/")
        assert p.names("today") == ["2026-12-20-before-six"]
        assert p.names("tomorrow") == ["2026-12-20-at-six", "2026-12-21-monday-before-six"]
        assert p.names("week") == ["2026-12-22-tuesday-before-six"]
        assert p.lefts("open") == ["11 hours left", "12 hours left", "1d", "2d"]
        assert p.row("kit:2026-12-20-before-six").locator("td.date").inner_text() == (
            "Dec 20, 5:59 AM"
        )
        p.close()
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


# ---- scroll position, d, the toast, the band, Due and Aim -------------------------------------


def view_state(page: Any) -> dict[str, float]:
    out: dict[str, float] = page.evaluate(
        """() => { const v = document.getElementById('views').getBoundingClientRect();
          const r = document.activeElement.getBoundingClientRect();
          const h = document.querySelector('#panel-todo tr.grp');
          return { top: v.top, rowTop: r.top, rowBottom: r.bottom,
                   scroll: document.getElementById('views').scrollTop,
                   heading: h ? h.getBoundingClientRect().top : -1 }; }"""
    )
    return out


def test_esc_returns_the_list_to_where_it_was_at_1280_by_800(browser: Any, served: str) -> None:
    p = Page(browser, served, width=1280, height=800)
    page = p.page
    press(page, "j", "j", "Enter", "j", "j", "j", "j", "Escape")
    got = view_state(page)
    assert got["rowTop"] >= got["top"] - 1, got
    press(page, "x", "h")  # mark the cursor row done, then hide done
    got = view_state(page)
    assert got["rowTop"] >= got["top"] - 1, got
    first = page.evaluate(
        "document.querySelector('#panel-todo tr[data-nav]').getBoundingClientRect().top"
        " - document.getElementById('views').getBoundingClientRect().top"
    )
    assert first >= 0
    p.close()


def test_the_list_keeps_a_scrolled_position_across_a_kit(browser: Any, served: str) -> None:
    p = Page(browser, served, width=1280, height=400)
    page = p.page
    press(page, "j", "j", "j", "j", "j")
    before = page.evaluate("document.getElementById('views').scrollTop")
    assert before > 0
    press(page, "Enter")
    assert (
        page.evaluate("document.getElementById('views').scrollTop") <= 12
    )  # a kit starts at its top
    press(page, "Escape")
    assert page.evaluate("document.getElementById('views').scrollTop") == before
    p.close()


def test_d_removes_the_clamp_and_keeps_the_section_below_the_header(todo: Page) -> None:
    page = todo.page
    press(page, "Enter", "j")
    press(page, "d")
    note = page.locator(".kit-note")
    assert note.evaluate("e => getComputedStyle(e).whiteSpace") == "normal"
    got = page.evaluate(
        """() => [document.activeElement.getBoundingClientRect().top,
                  document.querySelector('.kit-head').getBoundingClientRect().bottom]"""
    )
    assert got[0] >= got[1] - 1, got


def test_the_toast_does_not_cover_the_hide_done_toggle(browser: Any, served: str) -> None:
    for width in (1280, 1920):
        p = Page(browser, served, width=width)
        press(p.page, "Enter", "c")
        boxes = p.page.evaluate(
            """() => [document.getElementById('td-toast').getBoundingClientRect(),
                      document.querySelector('#lens-strip .td-hide').getBoundingClientRect()]"""
        )
        assert boxes[0]["bottom"] <= boxes[1]["top"] or boxes[0]["right"] <= boxes[1]["left"], width
        p.close()


def test_the_band_lines_up_with_the_lists_column(browser: Any, served: str) -> None:
    for width in (1280, 1920):
        p = Page(browser, served, width=width)
        got = p.page.evaluate(
            """() => { const c = document.querySelector('#panel-todo table.grid').getBoundingClientRect();
              return [document.querySelector('#lens-strip .lead').getBoundingClientRect().left - c.left,
                      c.right - document.querySelector('#lens-strip .td-hide').getBoundingClientRect().right]; }"""
        )
        assert all(abs(v) <= 2 for v in got), (width, got)
        p.close()


def test_the_kit_view_shows_the_due_time_formatted_and_never_the_raw_line(todo: Page) -> None:
    page = todo.page
    press(page, "j", "Enter")
    assert page.locator(".kit-meta .td-time").inner_text() == "2:00 PM CST"
    text = page.inner_text("#panel-todo")
    assert "Due:" not in text and "2026-12-20T14:00" not in text
    press(page, "Shift+C")
    assert "Due:" not in page.evaluate("window.__rich")[0]["text"]
    assert "(the kit's own words)" in page.inner_text(".kit-meta")


def test_an_aim_moves_the_grouping_and_adds_a_muted_note(
    browser: Any, site: Path, tmp_path: Path
) -> None:
    """Due Mon 5:59 AM with an Aim of tonight 21:00: grouped under today, first, with a note."""
    local = tmp_path / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    for slug, extra in (
        (
            "2026-12-20-aimed",
            "- **Due:** 2026-12-21T05:59-06:00\n- **Aim:** 2026-12-19T21:00-06:00\n",
        ),
        ("2026-12-20-plain", "- **Due:** 2026-12-20T20:00-06:00\n"),
        (
            "2026-12-20-aim-passed",
            "- **Due:** 2026-12-23T12:00-06:00\n- **Aim:** 2026-12-19T09:00-06:00\n",
        ),
    ):
        text = KIT.format(title=slug, slug=slug, note="n", due=extra)
        (kits / f"{slug}.md").write_text(text, encoding="utf-8")
    srv = make_server(
        site, TrackingStore(local / "tracking.json", backups=local / "b"), port=0, kits_dir=kits
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        p = Page(browser, f"http://127.0.0.1:{srv.server_address[1]}/")
        assert p.names("open") == ["2026-12-20-aimed", "2026-12-20-plain", "2026-12-20-aim-passed"]
        assert p.names("today") == ["2026-12-20-aimed"]
        assert p.names("tomorrow") == ["2026-12-20-plain"]
        assert p.names("week") == ["2026-12-20-aim-passed"]
        lefts = p.lefts("open")
        # P12: the countdown is the deadline's; the note says the Aim in the one cell form (the
        # due day is the date cell's, so the note no longer repeats it with a weekday)
        # DESIGN 57: the Aim leads the next step; the countdown stands alone in its column
        assert lefts[0] == "1d"
        steps = p.page.locator("#panel-todo tr[data-nav] td.step").all_inner_texts()
        assert steps[0].startswith("aim Dec 19, 9:00 PM")
        assert not any("aim" in s for s in steps[1:])  # a past Aim changes nothing
        p.close()
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


# ---- the next-7-days strip: P12 dropped its items line (the groups below say them) -------------


def test_the_strip_names_no_item_the_list_names(todo: Page) -> None:
    # P12 (DESIGN 44): "Next 7 days" repeated the groups right under it; only events stay
    assert "Next 7 days" not in todo.page.inner_text("#panel-todo")
    assert todo.page.locator("#panel-todo .wk-line:not(.wk-events)").count() == 0


@pytest.fixture
def dup_served(tmp_path: Path, kits: Path) -> Iterator[str]:
    """The listing "Neuroscience summer fellowship" is the tomorrow kit's twin: it names that kit
    (as the pipeline does) but spells its title differently and dates it a day later."""
    site = tmp_path / "site"
    write_v6(site)

    def twin(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == "Neuroscience summer fellowship":
                it["deadline"] = "2026-12-21"
                it["deadline_kind"] = "confirmed"
                it["kit"] = "2026-12-20-tomorrow-course.md"

    patch_items(site, twin)
    local = kits.parent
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


def test_a_kit_and_its_listing_are_one_row_under_the_programs_name(
    browser: Any, dup_served: str
) -> None:
    twin = ids_of(v6_items())["Neuroscience summer fellowship"]
    state = {"version": 2, "items": {twin: {"star": True}}, "manual": []}
    p = Page(browser, dup_served, state=state)
    try:
        names = p.names("open")
        # P12: the kit's row, called by its program's name (the kit's title is not a second one)
        assert names.count("Neuroscience summer fellowship") == 1
        assert "Tomorrow course" not in names
        assert p.row(TOMORROW).locator("td.program").inner_text() == (
            "Neuroscience summer fellowship"
        )
        assert p.errors == []
    finally:
        p.close()


# ---- one effective due: a kit's own Due line times its program in Opportunities too -----------

LINKED = "Neuroscience summer fellowship"
CELL_JS = """(title) => {
  const rows = [...document.querySelectorAll('#panel-deadlines tr[data-nav]')];
  const r = rows.find((r) => {
    const p = r.querySelector('td.program');
    return p && p.textContent.startsWith(title);
  });
  return r ? r.querySelector('td.date').textContent.replace(/\\u202f/g, ' ') : '<none>';
}"""


def _serve_linked(
    tmp_path: Path,
    kits: Path,
    status: str = "active",
    open_status: str | None = None,
    reading: dict[str, Any] | None = None,
) -> Iterator[str]:
    site = tmp_path / "site"
    write_v6(site)

    def link(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == LINKED:
                it["deadline"] = "2026-12-20"
                it["deadline_kind"] = "real"
                it["kit"] = "2026-12-20-aoe-thing.md"
                it["status"] = status
                if open_status is not None:
                    it["open_status"] = open_status
                if reading is not None:
                    it["reading"] = reading

    patch_items(site, link)
    local = kits.parent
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


@pytest.fixture
def linked_served(tmp_path: Path, kits: Path) -> Iterator[str]:
    """The listing is dated Dec 20 with no time; its kit's own Due line says Dec 21, 5:59 AM
    Chicago (AoE). Another listing names the later kit, which has no Due line (filename only)."""
    yield from _serve_linked(tmp_path, kits)


@pytest.fixture
def past_linked_served(tmp_path: Path, kits: Path) -> Iterator[str]:
    """As ``linked_served``, after a run past the listing's day marked it "past" by date."""
    yield from _serve_linked(tmp_path, kits, status="past")


@pytest.fixture
def closed_linked_served(tmp_path: Path, kits: Path) -> Iterator[str]:
    """As ``past_linked_served``, past because the page says it is no longer accepting
    applications (not by date)."""
    yield from _serve_linked(
        tmp_path,
        kits,
        status="past",
        open_status="closed",
        reading={"closed_quote": "We are no longer accepting applications."},
    )


@pytest.fixture
def closed_by_date_linked_served(tmp_path: Path, kits: Path) -> Iterator[str]:
    """As ``past_linked_served``, marked "closed" by a run whose page-read date (by code) was
    before its own day: closed by date alone, the page never said so."""
    yield from _serve_linked(
        tmp_path,
        kits,
        status="past",
        open_status="closed",
        reading={"deadline_quote": "Apply by 20 Dec", "deadline_by": "code"},
    )


def test_a_program_closed_by_date_alone_yields_to_a_later_due_instant(
    browser: Any, closed_by_date_linked_served: str
) -> None:
    twin = ids_of(v6_items())[LINKED]
    p = Page(browser, closed_by_date_linked_served)
    try:
        p.page.clock.set_fixed_time(datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
        p.page.goto(closed_by_date_linked_served + "#item=" + twin)
        p.page.wait_for_function(
            "(t) => (" + CELL_JS + ")(t).includes('5:59 AM')", arg=LINKED, timeout=10000
        )
        grey = p.page.evaluate(
            "(t) => [...document.querySelectorAll('#panel-deadlines tr[data-nav]')].find((r) =>"
            " (r.querySelector('td.program') || {textContent: ''}).textContent.startsWith(t))"
            ".classList.contains('is-grey')",
            LINKED,
        )
        assert grey is False
        assert p.errors == []
    finally:
        p.close()


def test_a_program_its_page_says_is_closed_stays_past_before_its_due_instant(
    browser: Any, closed_linked_served: str
) -> None:
    twin = ids_of(v6_items())[LINKED]
    p = Page(browser, closed_linked_served)
    try:
        p.page.clock.set_fixed_time(datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
        p.page.goto(closed_linked_served + "#item=" + twin)
        p.page.wait_for_function(
            "(t) => [...document.querySelectorAll('#panel-deadlines tr[data-nav]')].some((r) =>"
            " (r.querySelector('td.program') || {textContent: ''}).textContent.startsWith(t))",
            arg=LINKED,
            timeout=10000,
        )
        grey = p.page.evaluate(
            "(t) => [...document.querySelectorAll('#panel-deadlines tr[data-nav]')].find((r) =>"
            " (r.querySelector('td.program') || {textContent: ''}).textContent.startsWith(t))"
            ".classList.contains('is-grey')",
            LINKED,
        )
        assert grey is True
        assert p.errors == []
    finally:
        p.close()


def test_a_past_status_by_date_alone_yields_to_a_later_due_instant(
    browser: Any, past_linked_served: str
) -> None:
    twin = ids_of(v6_items())[LINKED]
    p = Page(browser, past_linked_served)
    try:
        # at 3 AM on Dec 21 the run's date says past, but the kit's 5:59 AM time is still ahead
        p.page.clock.set_fixed_time(datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
        p.page.goto(past_linked_served + "#item=" + twin)
        p.page.wait_for_function(
            "(t) => (" + CELL_JS + ")(t).includes('5:59 AM')", arg=LINKED, timeout=10000
        )
        grey = p.page.evaluate(
            "(t) => [...document.querySelectorAll('#panel-deadlines tr[data-nav]')].find((r) =>"
            " (r.querySelector('td.program') || {textContent: ''}).textContent.startsWith(t))"
            ".classList.contains('is-grey')",
            LINKED,
        )
        assert grey is False
        # once the instant passes, it is past
        p.page.clock.set_fixed_time(datetime(2026, 12, 21, 12, 30, tzinfo=UTC))
        p.page.reload()
        p.page.wait_for_function(
            "(t) => (" + CELL_JS.replace("td.date", "td.left") + ")(t) === 'passed'",
            arg=LINKED,
            timeout=10000,
        )
        assert p.errors == []
    finally:
        p.close()


def test_opportunities_and_to_do_agree_on_a_kits_own_due_time(
    browser: Any, linked_served: str
) -> None:
    twin = ids_of(v6_items())[LINKED]
    state = {"version": 2, "items": {twin: {"star": True}}, "manual": []}
    p = Page(browser, linked_served, state=state)
    try:
        kit_row = p.row("kit:2026-12-20-aoe-thing")
        todo_date = kit_row.locator("td.date").inner_text().replace("\u202f", " ")
        assert todo_date == "Dec 21, 5:59 AM"
        # at 3 AM on Dec 21 the listing's own day (Dec 20) is over, but its kit's time is not
        p.page.clock.set_fixed_time(datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
        p.page.goto(linked_served + "#item=" + twin)
        p.page.wait_for_function(
            "(t) => (" + CELL_JS + ")(t).includes('5:59 AM')", arg=LINKED, timeout=10000
        )
        assert p.page.evaluate(CELL_JS, LINKED) == "Dec 21, 5:59 AM"
        left = p.page.evaluate(CELL_JS.replace("td.date", "td.left"), LINKED)
        assert left != "passed"
        details(p.page)
        p.page.wait_for_selector("#detail:not([hidden]) .d-body")
        detail = p.page.locator("#detail").inner_text().replace("\u202f", " ")
        assert "5:59 AM" in detail and "The hour is your kit's (assumed)." in detail
        assert p.errors == []
    finally:
        p.close()


def test_a_kit_due_far_from_the_listings_day_does_not_time_it(
    browser: Any, linked_served: str, kits: Path
) -> None:
    # the kit's Due line is for another round: the listing keeps its own date
    path = kits / "2026-12-20-aoe-thing.md"
    text = path.read_text(encoding="utf-8").replace(
        "2026-12-21T05:59-06:00", "2027-01-30T17:00-06:00"
    )
    path.write_text(text, encoding="utf-8")
    p = Page(browser, linked_served)
    try:
        p.page.goto(linked_served + "#deadlines")
        p.page.wait_for_function("(t) => (" + CELL_JS + ")(t) !== '<none>'", arg=LINKED)
        p.page.wait_for_timeout(300)
        assert p.page.evaluate(CELL_JS, LINKED) == "Dec 20"
        assert p.errors == []
    finally:
        p.close()
