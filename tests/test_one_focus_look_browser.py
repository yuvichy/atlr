"""One look for "the cursor is here" outside the tables (DESIGN.md 65, item 25): the soft fill of a
table's cell with its 2px rule at the foot, no box, nothing moving, on every page, in light and dark.
Every stop is reached by the keys, as a reader reaches it. Invented people and programs throughout.
"""

import re
from collections.abc import Iterator
from typing import Any

import pytest
import research_fixture as F
from test_site_tokens import CSS
from v6_helpers import launch, open_url, press, ready

pytestmark = pytest.mark.browser

PAGES = (
    ["research", "starred", "email", "todo", "applications", "deadlines", "funded"]
    + ["new", "coverage", "status", "you", "settings"]
)  # fmt: skip

# the element with the focus: its look, and what the look must stand out from
LOOK = """() => { const a = document.activeElement;
  if (!a || a === document.body || a.closest('.grid, .cmp')) return null;
  const rgb = (s) => (s.match(/[\\d.]+/g) || []).map(Number);
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const ratio = (x, y) => { const [p, q] = [lum(x), lum(y)].sort((m, n) => n - m); return (p + 0.05) / (q + 0.05); };
  const fill = (n) => { for (; n; n = n.parentElement) { const c = rgb(getComputedStyle(n).backgroundColor); if (c.length === 3 || c[3] > 0) return c; } return [255, 255, 255]; };
  // a heading or a row fills only its words
  const box = [a, ...a.querySelectorAll('*')].find((n) => /inset/.test(getComputedStyle(n).boxShadow)) || a;
  const s = getComputedStyle(box), mark = s.boxShadow;
  const r = a.getBoundingClientRect();
  return {what: a.tagName + '.' + a.className + '#' + a.id, words: (a.innerText || a.value || '').slice(0, 30),
    outline: getComputedStyle(a).outlineStyle + ' ' + s.outlineStyle, mark,
    tint: fill(box).join() !== fill(a.parentElement).join(),
    foot: /0px -2px 0px 0px inset/.test(mark) ? ratio(rgb(mark), fill(a.parentElement)) : 0,
    container: a.matches('.panel, .detail, #help-box, #jump-input, .note-editor')}; }"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("focus") / "site").as_uri()


def check(page: Any, seen: dict[str, Any], where: str) -> None:
    got = page.evaluate(LOOK)
    if got and not got["container"]:
        seen[where + " " + got["what"] + " " + got["words"]] = got


def walk(page: Any) -> dict[str, Any]:
    """The sidebar, the tab row and its words, the toolbar, the details and a menu, by the keys."""
    seen: dict[str, Any] = {}
    press(page, "Escape", "Escape", "Escape")
    for _ in range(14):
        check(page, seen, "side")
        press(page, "ArrowDown")
    page.keyboard.press("Tab")
    for _ in range(30):
        page.keyboard.press("Shift+Tab" if len(seen) % 2 else "Tab")
        check(page, seen, "tab")
    for sel in (".subtab", ".see-word", ".toolbar .tb", "#lens-strip :is(button, a)", "#help-open"):
        nodes = page.locator(f"{sel}:visible")
        for n in range(nodes.count()):
            nodes.nth(n).focus()
            check(page, seen, sel)
    if page.locator("#sort:visible").count():
        page.focus("#sort")
        press(page, "Enter", "ArrowDown")
        check(page, seen, "menu")
        press(page, "Escape")
    return seen


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("tab", PAGES)
def test_item25_the_cursor_is_a_tint_with_a_foot_rule_and_never_a_box(
    browser: Any, site: str, tab: str, scheme: str
) -> None:
    o = open_url(browser, f"{site}#{tab}", state=F.state(), color_scheme=scheme)
    o.page.wait_for_selector(".panel:not([hidden]) > *")  # not every page has a table
    seen = walk(o.page)
    if o.page.locator(".panel:not([hidden]) td.name, .panel:not([hidden]) td.program").count():
        o.page.locator(
            ".panel:not([hidden]) :is(td.research, td.program, td.nwhy, td.title)"
        ).first.click()
        press(o.page, "Enter")
        for _ in range(12):
            check(o.page, seen, "panel")
            press(o.page, "ArrowDown")
    assert len(seen) >= 5, list(seen)
    bad = {
        k: v
        for k, v in seen.items()
        if v["outline"] != "none none" or not v["tint"] or v["foot"] < 3
    }
    assert bad == {}
    assert o.errors == []
    o.context.close()


def test_item25_chosen_and_here_are_told_apart_and_no_word_moves(browser: Any, site: str) -> None:
    o = open_url(browser, f"{site}#research", state=F.state())
    page = o.page
    ready(page)
    spots = """(sel) => [...document.querySelectorAll(sel)].filter((n) => n.offsetWidth).map((n) => {
      const r = document.createRange(); r.selectNodeContents(n); const b = r.getBoundingClientRect();
      return [b.left, b.top, b.width].map((v) => Math.round(v * 10) / 10); })"""
    all_ = ".subtab, .see-word, .toolbar .tb, .tab, .due-row"
    was = page.evaluate(spots, all_)
    look = """(n) => { const s = getComputedStyle(n);
      return [s.fontWeight, s.boxShadow, s.backgroundColor]; }"""
    for group in (".subtab", ".see-word"):
        nodes = page.locator(f"{group}:visible")
        press(page, "ArrowDown")
        nodes.nth(0).focus()
        chosen = nodes.nth(0).evaluate(look)
        nodes.nth(1).focus()
        here = nodes.nth(1).evaluate(look)
        rest = nodes.nth(0).evaluate(look)
        assert rest[0] == chosen[0] == "600" and here[0] == "400"  # chosen is bold, with or without
        assert rest[1] == chosen[1]  # and keeps its dark underline under the cursor
        assert here[1] != rest[1] and here[2] == chosen[2] != rest[2]  # the cursor is the tint
        assert page.evaluate(spots, all_) == was
    o.context.close()


def test_item25_one_rule_draws_it() -> None:
    drawn = [
        m.group(1).split("*/")[-1].strip()
        for m in re.finditer(r"([^{}]+)\{[^}]*box-shadow:\s*var\(--cursor-mark\)", CSS)
    ]
    outside = [s for s in drawn if not re.match(r"^(body\.away )?(\.res )?\.grid ", s)]
    assert len(outside) == 1, outside
    assert "--ring" not in CSS and "--rule-under" not in CSS
