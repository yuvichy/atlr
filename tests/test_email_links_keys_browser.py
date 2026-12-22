"""P14: the Email list shows each person's links and the arrow keys reach them.

The links are seen on the Email list, the arrow keys walk it, and it stays beautiful.

Acceptance encoded here:

- every Email list row shows its links (⌂ lab, ↗ page, @ email) whole, at 1280, 1440 and 1920,
  with the details panel closed and open, and with the status · follow-up column present;
- → from the name walks the row's cells, then ⌂ ↗ @, and stops at the last; ← walks back (it went on
  into the panel until DESIGN 60, ledger D080);
- ↑ ↓ keep the cursor on the same link; Enter opens the link under the cursor, and copies an address
  (DESIGN 62: it was a mail link until 2026-12-22);
- the cursor marks only the link: the row and its other cells are never deep-filled;
- the header names the marks in 12px words, uncut, on People, Starred and Email list
  (Rule 8: no text under 12px), at AA contrast or better in both themes, as are the marks;
- every rendered link is well formed (http(s), never empty), and every address is a plain one.

Headless Chromium with its sandbox on; the v6 dataset; every outside URL answered locally.
"""

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import details, go_col, launch, open_url, patch_items, press, write_v6

pytestmark = pytest.mark.browser

STARRED = ("Madoc Okafor", "Rainier Ortega", "Edric Sorensen", "Ivan Petrov")
WIDTHS = ((1280, 800), (1440, 900), (1920, 1080))


def slug(name: str) -> str:
    return name.lower().replace(" ", "-")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def _links(items: list[dict[str, Any]]) -> None:
    for it in items:
        if it["title"] in STARRED:
            s = slug(it["title"])
            it["lab_url"] = f"https://{s}.lab.example.edu/"
            it["contact_url"] = f"https://dept.example.edu/people/{s}"
            it["contact_email"] = f"{s.split('-')[0]}@example.edu"
            if it["title"] == "Ivan Petrov":  # an address only AI research found: "@†"
                it["contact_email"] = None
                if it.get("profile"):
                    it["profile"]["email"] = None
                it["contacts"] = {
                    **(it.get("contacts") or {}),
                    "research_email": "ivan@example.edu",
                }


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("email-links") / "site"
    write_v6(out)
    patch_items(out, _links)
    return out


@pytest.fixture
def opened(browser: Any, site: Path) -> Iterator[Callable[..., Any]]:
    from v6_helpers import v6_state

    loaded: list[Any] = []

    def go(tab: str = "email", width: int = 1440, height: int = 900, **kw: Any) -> Any:
        run = open_url(
            browser,
            (site / "index.html").as_uri() + "#" + tab,
            width=width,
            height=height,
            state=v6_state(),
            **kw,
        )
        run.page.wait_for_selector(f"#panel-{tab} .grid tbody tr[data-nav]")
        loaded.append(run)
        return run

    yield go
    for run in loaded:
        assert run.errors == []
        run.context.close()


# ---- helpers ------------------------------------------------------------------------------------

FOCUS = """() => {
  const a = document.activeElement;
  if (!a) return null;
  if (a.closest('#detail')) return 'panel';
  if (a.matches('.cell-link')) return 'link:' + a.closest('.slot').className.split('slot-')[1];
  return a.dataset.key || a.tagName;
}"""


def focus(page: Any) -> str:
    value: str = page.evaluate(FOCUS)
    return value


def open_panel(page: Any) -> None:
    """Cursor on the first row's name, the details panel open, focus back in the table."""
    press(page, "Home")
    page.wait_for_function("() => document.querySelector('#panel-email tr.sel')")
    details(page)
    page.wait_for_function("() => !document.getElementById('detail').hidden")
    page.wait_for_function(
        "() => !document.activeElement.closest('#detail') && "
        "document.activeElement.closest('#panel-email')"
    )


def walk_to(page: Any, target: str) -> None:
    """Press Right until the focus is on ``target`` (bounded: a row has fewer than 12 stops)."""
    for _ in range(12):
        if focus(page) == target:
            return
        press(page, "ArrowRight")
    raise AssertionError(f"{target} not reachable by Right")


def to_name(page: Any) -> None:
    press(page, "Home")
    for _ in range(12):
        if focus(page) == "name":
            return
        press(page, "ArrowLeft")
    raise AssertionError("name cell not reachable")


ROWS_LINKS = """() => Array.from(document.querySelectorAll('#panel-email tbody tr[data-nav]'))
  .filter((tr) => tr.querySelector('td.name'))
  .map((tr) => {
    const td = tr.querySelector('td.links');
    if (!td) return {name: tr.querySelector('td.name').textContent, cell: false, links: []};
    const box = td.getBoundingClientRect();
    return {
      name: tr.querySelector('td.name').textContent,
      cell: true,
      links: Array.from(td.querySelectorAll('.cell-link')).map((a) => {
        const r = a.getBoundingClientRect();
        const cs = getComputedStyle(a);
        return {
          text: a.textContent.trim(),
          href: a.getAttribute('href') || a.dataset.address || '',
          whole: r.width > 0 && r.left >= box.left - 0.5 && r.right <= box.right + 0.5,
          shown: cs.visibility === 'visible' && cs.opacity === '1' && cs.display !== 'none',
        };
      }),
    };
  })"""


def rows_links(page: Any) -> list[dict[str, Any]]:
    value: list[dict[str, Any]] = page.evaluate(ROWS_LINKS)
    return value


# ---- the links are seen -------------------------------------------------------------------------


@pytest.mark.parametrize("width,height", WIDTHS)
@pytest.mark.parametrize("panel", [False, True], ids=["list", "panel-open"])
def test_every_row_shows_its_links_whole(opened: Any, width: int, height: int, panel: bool) -> None:
    page = opened(width=width, height=height).page
    if panel:
        open_panel(page)
    cols = page.evaluate(
        "() => Array.from(document.querySelectorAll('#panel-email th')).map((t) => t.dataset.col)"
    )
    # the status · follow-up column is there (one person emailed, one replied): links keep
    # their place beside it
    assert "links" in cols, cols
    rows = rows_links(page)
    assert {r["name"] for r in rows} >= {"Madoc Okafor", "Rainier Ortega", "Edric Sorensen"}
    for r in rows:
        assert r["cell"], r
        assert [x["text"][0] for x in r["links"]] == ["⌂", "↗", "@"], r
        for x in r["links"]:
            assert x["whole"] and x["shown"], (r["name"], x)


def test_links_are_well_formed(opened: Any) -> None:
    page = opened().page
    for r in rows_links(page):
        for x in r["links"]:
            assert re.match(
                r"^(https?://[^\s/]+\.[^\s/]+/?\S*|[^\s@:]+@[^\s@]+\.\w+)$", x["href"]
            ), x


# ---- the arrow keys reach them ------------------------------------------------------------------


@pytest.mark.parametrize("width,height", WIDTHS)
@pytest.mark.parametrize("panel", [False, True], ids=["list", "panel-open"])
def test_right_walks_each_link_and_stops_and_left_walks_back(
    opened: Any, width: int, height: int, panel: bool
) -> None:
    page = opened(width=width, height=height).page
    if panel:
        open_panel(page)
    to_name(page)
    walk = []
    for _ in range(10):
        press(page, "ArrowRight")
        walk.append(focus(page))
    # the three marks in reading order, one press each; the notes cell may follow; it stops there
    assert "link:lab" in walk, walk
    at = walk.index("link:lab")
    assert walk[at : at + 3] == ["link:lab", "link:page", "link:email"], walk
    assert "panel" not in walk and walk[-1] == walk[-2] in ("link:email", "notes"), walk
    # from @, ← walks the marks in reverse
    go_col(page, "email")
    back = [focus(page)]
    for _ in range(2):
        press(page, "ArrowLeft")
        back.append(focus(page))
    assert back == ["link:email", "link:page", "link:lab"], (walk, back)


def test_up_and_down_keep_the_cursor_on_the_same_link(opened: Any) -> None:
    page = opened(width=1440, height=900).page
    open_panel(page)
    to_name(page)
    walk_to(page, "link:page")
    first = page.evaluate("() => document.activeElement.getAttribute('href')")
    press(page, "ArrowDown")
    assert focus(page) == "link:page"
    second = page.evaluate("() => document.activeElement.getAttribute('href')")
    assert second != first and second.startswith("https://dept.example.edu/people/")
    press(page, "ArrowUp")
    assert focus(page) == "link:page"
    assert page.evaluate("() => document.activeElement.getAttribute('href')") == first


def test_enter_opens_the_link_under_the_cursor(opened: Any) -> None:
    run = opened(width=1280, height=800)
    page = run.page
    open_panel(page)
    to_name(page)
    walk_to(page, "link:lab")
    href = page.evaluate("() => document.activeElement.href")
    with run.context.expect_page() as popup:
        press(page, "Enter")
    assert popup.value.url == href


def test_the_cursor_marks_only_the_link_never_the_row(opened: Any) -> None:
    page = opened(width=1440, height=900).page
    to_name(page)
    walk_to(page, "link:page")
    fills = page.evaluate(
        """() => {
          const a = document.activeElement;
          const tr = a.closest('tr');
          const fill = getComputedStyle(document.body).getPropertyValue('--cursor-fill').trim();
          const probe = document.createElement('span');
          probe.style.backgroundColor = fill;
          document.body.appendChild(probe);
          const deep = getComputedStyle(probe).backgroundColor;
          probe.remove();
          return {
            deep,
            row: getComputedStyle(tr).backgroundColor,
            cells: Array.from(tr.children).map((td) => getComputedStyle(td).backgroundColor),
            siblings: Array.from(a.closest('td').querySelectorAll('.cell-link'))
              .filter((x) => x !== a).map((x) => getComputedStyle(x).backgroundColor),
          };
        }"""
    )
    assert fills["deep"] not in ("", "rgba(0, 0, 0, 0)")
    assert fills["row"] != fills["deep"]
    assert fills["deep"] not in fills["cells"], fills
    assert fills["deep"] not in fills["siblings"], fills


# ---- the header names the marks legibly ---------------------------------------------------------


def _lum(rgb: str) -> float:
    nums = [float(v) for v in re.findall(r"[\d.]+", rgb)[:3]]
    out = []
    for c in nums:
        c /= 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(fg: str, bg: str) -> float:
    a, b = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


BG_OF = """(n) => { let e = n; while (e) { const c = getComputedStyle(e).backgroundColor;
  if (c && c !== 'rgba(0, 0, 0, 0)' && c !== 'transparent') return c; e = e.parentElement; }
  return 'rgb(255, 255, 255)'; }"""


@pytest.mark.parametrize("width,height", WIDTHS)
@pytest.mark.parametrize("tab", ["email", "people", "starred"])
def test_the_header_words_are_12px_whole_and_legible(
    opened: Any, width: int, height: int, tab: str
) -> None:
    for scheme in ("light", "dark"):
        page = opened(tab=tab, width=width, height=height, color_scheme=scheme).page
        subs = page.evaluate(
            f"""() => Array.from(document.querySelectorAll('#panel-{tab} th .th-label')).map((s) => ({{
              col: s.closest('th').dataset.col, text: s.textContent,
              size: parseFloat(getComputedStyle(s).fontSize),
              cut: s.closest('th').scrollWidth > s.closest('th').clientWidth,
              color: getComputedStyle(s).color, bg: ({BG_OF})(s),
            }}))"""
        )
        assert {s["col"] for s in subs} >= {"links"}, subs
        for s in subs:
            assert s["size"] >= 12, s
            assert not s["cut"], (scheme, s)
            assert contrast(s["color"], s["bg"]) >= 4.5, (scheme, s)
        # DESIGN 51: one line ("links" over "lab page email" said one thing twice)
        links = page.locator(f"#panel-{tab} th.h-links .th-label")
        assert links.inner_text() == "lab page email"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_link_marks_meet_aa_contrast(opened: Any, scheme: str) -> None:
    page = opened(color_scheme=scheme).page
    marks = page.evaluate(
        f"""() => Array.from(document.querySelectorAll('#panel-email td.links .cell-link'))
          .slice(0, 9).map((a) => [getComputedStyle(a).color, ({BG_OF})(a)])"""
    )
    assert marks
    for fg, bg in marks:
        assert contrast(fg, bg) >= 4.5, (fg, bg)


def test_the_page_state_was_never_written(opened: Any) -> None:
    """Walking the links changes nothing that is saved."""
    run = opened()
    page = run.page
    before = page.evaluate("() => JSON.stringify(Object.assign({}, localStorage))")
    to_name(page)
    for _ in range(8):
        press(page, "ArrowRight")
    press(page, "ArrowDown", "ArrowUp")
    after = page.evaluate("() => JSON.stringify(Object.assign({}, localStorage))")
    saved = {k: v for k, v in json.loads(after).items() if "ui" not in k}
    assert saved == {k: v for k, v in json.loads(before).items() if "ui" not in k}


WORD_CENTRES = """(tab) => {
  const sub = document.querySelector('#panel-' + tab + ' th.h-links .th-label');
  const text = sub.firstChild;
  const out = {};
  for (const w of ['lab', 'page', 'email']) {
    const i = text.textContent.indexOf(w);
    const r = document.createRange();
    r.setStart(text, i);
    r.setEnd(text, i + w.length);
    const b = r.getBoundingClientRect();
    out[w] = b.left + b.width / 2;
  }
  return out;
}"""

MARK_CENTRES = """(tab) => Array.from(
  document.querySelectorAll('#panel-' + tab + ' tbody tr[data-nav] td.links')).map((td) => {
    const out = {};
    for (const k of ['lab', 'page', 'email']) {
      const a = td.querySelector('.slot-' + k + ' .cell-link');
      if (!a) continue;
      const r = document.createRange();
      r.setStart(a.firstChild, 0);
      r.setEnd(a.firstChild, 1);  // the mark itself, not the † after it
      const b = r.getBoundingClientRect();
      out[k] = b.left + b.width / 2;
    }
    return out;
  })"""


@pytest.mark.parametrize("tab", ["email", "people"])
@pytest.mark.parametrize("width,height", WIDTHS)
def test_each_mark_sits_under_its_header_word(
    opened: Any, tab: str, width: int, height: int
) -> None:
    """The header is the legend: ⌂ under "lab", ↗ under "page", @ under "email"."""
    page = opened(tab=tab, width=width, height=height).page
    words = page.evaluate(WORD_CENTRES, tab)
    marks = page.evaluate(MARK_CENTRES, tab)
    assert any(len(m) == 3 for m in marks), marks
    for m in marks:
        for k, x in m.items():
            assert abs(x - words[k]) <= 1.5, (k, x, words)
    # a researched address carries a † after the @, and the @ still sits under "email"
    tagged = page.evaluate(
        f"() => document.querySelectorAll('#panel-{tab} td.links .slot-email .lk-mark').length"
    )
    assert tagged >= 1
