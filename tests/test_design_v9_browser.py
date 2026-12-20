"""Design v9 (2026-12-20):

1. The cursor could not be seen in dark mode, and a deep band ran across the whole row. The focused cell is the clear mark; the row only a whisper.
2. Nothing shows on hover; Enter opens the details. No hover tints, no tooltips, no dotted "hover for more" underlines.
3. The details panel is in order: one section order everywhere.
4. The prestige breakdown in the details panel.
5. Most people are active, so only the others are marked: a quiet "inactive" mark.
6. The specific opportunity type (hackathon, bootcamp, ...) on Opportunities.
7. One rating scale: your own rating is 1 to 5, like the fit; old 0 to 3 ratings still load.

Headless Chromium with its sandbox on; outside URLs answered locally; the clock pinned.
"""

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import COMMONS
from v6_helpers import (
    FIRST_YEARS,
    URGENT,
    URGENT_UNCONFIRMED,
    Loaded,
    detail,
    details,
    go_to,
    ids_of,
    launch,
    open_url,
    patch_items,
    press,
    ready,
    row,
    stored_items,
    v6_items,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
SITE = Path(__file__).resolve().parents[1] / "site"
INACTIVE = "Dyfan Reyes-Hart"
LEGACY = "Madoc Okafor"  # rated 2 of 3 under the old scale: 4 of 5 now


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = write_v6(tmp_path_factory.mktemp("v9") / "site").parent

    def change(items: list[dict[str, Any]]) -> None:
        for i in items:
            if i["type"] == "lab":
                i["research_active"] = i["title"] != INACTIVE
            if i["title"] == INACTIVE:
                i["extras"] = dict(i.get("extras") or {})
                i["extras"]["prestige"] = 0.0
                i["extras"]["prestige_parts"] = [
                    [k, 0.0, "no data"] for k in ("citations", "awards")
                ]
            if i["title"] == FIRST_YEARS:
                i["opp_type"] = "hackathon"
                i["kind"] = {"verb": "compete", "noun": "hackathon"}  # as the build would say
            if i["title"] == URGENT:
                i["opp_type"] = "conference_travel"
                i["kind"] = {"verb": "apply", "noun": "travel grant"}

    patch_items(out, change)
    return out


def state() -> dict[str, Any]:
    s = v6_state()
    pid = ids_of(v6_items())[LEGACY]
    s["items"][pid].update(mine=2, mine_at="2026-12-10T10:00:00Z")
    return s


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(scheme: str = "light", **kw: Any) -> Loaded:
        kw.setdefault("state", state())
        loaded = open_url(browser, (site / "index.html").as_uri(), **kw)
        loaded.page.emulate_media(color_scheme=scheme)
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []


# ---- contrast helpers --------------------------------------------------------------------------


def rgb(css: str) -> tuple[float, float, float]:
    nums = [float(x) for x in re.findall(r"[\d.]+", css)[:3]]
    return nums[0], nums[1], nums[2]


def lum(css: str) -> float:
    def ch(v: float) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = rgb(css)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


CURSOR = """() => {
  const bg = (e) => getComputedStyle(e).backgroundColor;
  const r = document.querySelector('.panel:not([hidden]) tr.sel');
  if (!r) return null;
  const s = r.querySelector('.stop[tabindex="0"]');
  if (!s) return {cell: null};
  const host = s.closest('td');
  const other = Array.from(r.children).find((td) => td !== host);
  return {cell: bg(s), ink: getComputedStyle(s).color, row: other ? bg(other) : null,
          page: getComputedStyle(document.body).backgroundColor, key: s.dataset.key};
}"""

# v17: Starred and Email list are tabs of People ("}" steps to them), Status is 4
TABS = {
    "people": ["1"],
    "todo": ["2"],
    "deadlines": ["3"],
    "starred": ["1", "}"],
    "email": ["1", "}", "}"],
    "status": ["4"],
}


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_focused_cell_is_the_place_and_the_row_only_a_whisper(
    opener: Opener, scheme: str
) -> None:
    page = opener(scheme).page
    seen = []
    for name, key in TABS.items():
        press(page, "Escape", "Escape", *key)
        page.wait_for_timeout(60)
        if page.evaluate("document.body.dataset.tab") != name:
            continue
        press(page, "ArrowDown", "ArrowRight")
        got = page.evaluate(CURSOR)
        # a line ("▸ 3 people to email", D135) has one cell: no other to compare it with
        if not got or got["cell"] is None or got["row"] is None:
            continue
        seen.append(name)
        assert contrast(got["cell"], got["row"]) >= 1.3, (name, got)
        assert contrast(got["row"], got["page"]) <= 1.15, (name, got)  # v18: dark 1.14
        assert contrast(got["ink"], got["cell"]) >= 4.5, (name, got)
    assert {"people", "deadlines", "starred"} <= set(seen), seen


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_text_colour_reads_inside_the_focused_cell(opener: Opener, scheme: str) -> None:
    page = opener(scheme).page
    press(page, "ArrowDown", "ArrowRight")
    got = page.evaluate(
        """() => {
          const s = document.querySelector('.panel:not([hidden]) tr.sel .stop[tabindex="0"]');
          const out = {bg: getComputedStyle(s).backgroundColor};
          for (const t of ['--ink', '--ink-2', '--ink-3', '--red', '--green', '--yellow']) {
            const p = document.createElement('span');
            p.style.color = 'var(' + t + ')';
            s.appendChild(p);
            out[t] = getComputedStyle(p).color;
            p.remove();
          }
          return out;
        }"""
    )
    for token in ("--ink", "--ink-2", "--ink-3", "--red", "--green", "--yellow"):
        assert contrast(got[token], got["bg"]) >= 4.5, (token, got)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_sidebar_cursor_is_as_clear_as_a_cell(opener: Opener, scheme: str) -> None:
    page = opener(scheme).page
    press(page, "ArrowDown")
    for _ in range(15):  # ← on the first cell enters the sidebar
        if "tab" in page.evaluate("document.activeElement.className"):
            break
        press(page, "ArrowLeft")
    got = page.evaluate(
        """() => { const a = document.activeElement;
          return {cls: a.className, bg: getComputedStyle(a).backgroundColor,
                  ink: getComputedStyle(a).color,
                  page: getComputedStyle(document.body).backgroundColor}; }"""
    )
    assert "tab" in got["cls"]
    assert contrast(got["bg"], got["page"]) >= 1.3
    assert contrast(got["ink"], got["bg"]) >= 4.5


# ---- 2. nothing on hover ---------------------------------------------------------------------


def test_the_style_sheet_has_no_hover_rules() -> None:
    css = (SITE / "style.css").read_text(encoding="utf-8")
    assert ":hover" not in css


def test_hovering_a_row_changes_nothing(opener: Opener) -> None:
    page = opener("dark").page
    press(page, "ArrowDown")
    other = page.locator(".panel:not([hidden]) tr[data-key]:not(.sel) > td").nth(3)
    before = other.evaluate("e => getComputedStyle(e).backgroundColor")
    other.hover()
    assert other.evaluate("e => getComputedStyle(e).backgroundColor") == before


def test_no_page_carries_a_tooltip(opener: Opener) -> None:
    page = opener().page
    for key in ("1", "2", "3", "4", "5", "6", "9"):
        press(page, "Escape", "Escape", *key)
        page.wait_for_timeout(60)
        press(page, "ArrowDown")
        titled = page.evaluate(
            "() => Array.from(document.querySelectorAll('body [title]')).map(e => e.outerHTML.slice(0, 80))"
        )
        assert titled == [], (key, titled)


def test_an_unconfirmed_date_has_no_dotted_underline_and_the_panel_says_it(
    opener: Opener,
) -> None:
    page = opener().page
    press(page, "3")
    marked = row(page, URGENT_UNCONFIRMED).locator("td.date .unc")
    assert marked.count() == 1
    style = marked.evaluate("e => getComputedStyle(e).textDecorationLine")
    assert style == "none"
    assert "dotted" not in page.locator("#lens-strip").inner_text()
    go_to(page, URGENT_UNCONFIRMED)
    details(page)
    assert " · not confirmed" in detail(page)  # DESIGN 51: "apply by  Dec 21 · 4d left · …"


# ---- 3. the details panel's order --------------------------------------------------------------


def headings(page: Any) -> list[str]:
    out: list[str] = page.locator("#detail h3.d-h").all_text_contents()
    return out


def before(hs: list[str], *names: str) -> None:
    at = [next((n for n, h in enumerate(hs) if h.startswith(name)), -1) for name in names]
    assert -1 not in at, (names, hs)
    assert at == sorted(at), (names, hs)


def test_a_persons_details_read_identity_why_actions_facts_evidence_links(
    opener: Opener,
) -> None:
    # since the People audit: who, then one block of links and actions, why they fit,
    # undergrads, what they work on; the rest sits behind one "More"
    page = opener().page
    go_to(page, LEGACY)
    details(page)
    acts = page.locator("#detail .d-acts")
    assert "Faculty page" in acts.inner_text() and "not doing" in acts.inner_text()
    page.click("#detail .d-more > summary")
    hs = headings(page)
    before(
        hs,
        "Why they fit",
        "Undergrads",
        "What they work on",
        "Prestige",
        "Awards",
        "Similar professors",
    )
    top = page.evaluate(
        "() => [document.querySelector('#detail .d-acts'), "
        "document.querySelector('#detail .d-more')].map(e => e.getBoundingClientRect().top)"
    )
    assert top[0] < top[1]
    assert len(hs) == len(set(hs)), hs


def test_a_programs_details_follow_the_same_order(opener: Opener) -> None:
    page = opener().page
    press(page, "3")
    go_to(page, COMMONS)
    details(page)
    hs = headings(page)
    # P5: the person panel's order: links and actions first (one block, no heading), then
    # why it is here, then the facts
    acts = page.locator("#detail .d-acts")
    assert "Source page" in acts.inner_text() and "not doing" in acts.inner_text()
    top = page.evaluate(
        "() => [document.querySelector('#detail .d-acts'), "
        "document.querySelector('#detail h3.d-h')].map(e => e.getBoundingClientRect().top)"
    )
    assert top[0] < top[1]
    # DESIGN 51: the date is the first fact, above the actions; "When" is only for its evidence
    # D180: this program matched nothing, and that is not said, so "Why it's here" is not there
    assert "Why it's here" not in hs
    before(hs, "Your note", "Who can apply")
    # (read in one go: the panel is drawn again as the table settles beside it)
    first = page.evaluate(
        "() => { const f = document.querySelector('#detail .d-facts');"
        " const y = (n) => n.getBoundingClientRect().top;"
        " return [f.querySelector('dt').textContent,"
        " y(f) < y(document.querySelector('#detail .d-acts'))]; }"
    )
    assert first == ["apply by", True]
    # P8: the stage buttons are the one control, in the actions block (P5 dropped its heading)
    assert acts.locator("button[data-act=set-status]").count() >= 3
    assert len(hs) == len(set(hs)), hs


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_details_panel_never_clips(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    go_to(page, LEGACY)
    details(page)
    over = page.evaluate(
        """() => { const b = document.querySelector('#detail');
          return Array.from(b.querySelectorAll('*')).filter((e) => e.scrollWidth > e.clientWidth + 1
            && getComputedStyle(e).overflowX !== 'visible').map((e) => e.className); }"""
    )
    assert over == []


# ---- 4. prestige -----------------------------------------------------------------------------


def test_the_prestige_breakdown_is_in_the_details(opener: Opener) -> None:
    page = opener().page
    go_to(page, LEGACY)
    details(page)
    page.click("#detail .d-more > summary")  # prestige only breaks ties: it is under More
    box = page.locator("#detail section", has=page.locator("h3", has_text="Prestige"))
    text = box.inner_text()
    assert "0.81" in text
    assert "citations" in text and "top 40%" in text
    assert "1 active NSF award" in text
    assert "only breaks ties" in text


def test_a_prestige_made_only_of_missing_data_is_not_shown_as_a_zero(opener: Opener) -> None:
    page = opener().page
    go_to(page, INACTIVE)
    details(page)
    page.click("#detail .d-more > summary")
    box = page.locator("#detail section", has=page.locator("h3", has_text="Prestige"))
    text = box.inner_text()
    assert "0.00" not in text and "nothing found yet for citations, awards" in text


# ---- 5. inactive ------------------------------------------------------------------------------


def test_only_an_inactive_researcher_is_marked(opener: Opener) -> None:
    page = opener().page
    marked = page.locator(".panel:not([hidden]) tr[data-nav] td.dept[data-mark*='inactive']")
    assert marked.count() == 1
    assert "inactive" in (row(page, INACTIVE).locator("td.dept").get_attribute("data-mark") or "")
    assert "active" not in (row(page, LEGACY).locator("td.dept").get_attribute("data-mark") or "")
    go_to(page, INACTIVE)
    details(page)
    assert "inactive" in page.locator("#detail .d-sub").inner_text()


# ---- 6. opportunity types ----------------------------------------------------------------------


def test_opportunities_show_the_specific_type(opener: Opener) -> None:
    page = opener(width=1920).page
    press(page, "3")
    assert "otype" in page.evaluate(
        "() => Array.from(document.querySelectorAll('.panel:not([hidden]) th')).map(t => t.dataset.col)"
    )
    assert row(page, FIRST_YEARS).locator("td.otype").inner_text() == "compete hackathon"
    assert row(page, URGENT).locator("td.otype").inner_text() == "apply travel grant"
    assert row(page, COMMONS).locator("td.otype").inner_text().startswith("apply ")
    page.fill("#search", "hackathon")
    page.wait_for_timeout(300)
    shown = page.locator(".panel:not([hidden]) tbody tr[data-nav] td.program").all_text_contents()
    assert FIRST_YEARS in shown and URGENT not in shown


# ---- 7. one rating scale -----------------------------------------------------------------------


def test_no_rule_based_guess_wording_is_left() -> None:
    js = (SITE / "app.js").read_text(encoding="utf-8")
    assert "rule-based guess" not in js
    assert "0 not a fit" not in js


def test_an_old_0_to_3_rating_shows_on_the_1_to_5_scale(opener: Opener) -> None:
    page = opener().page
    assert row(page, LEGACY).locator("td.relevance").inner_text().startswith("4")
    go_to(page, LEGACY)
    details(page)
    text = detail(page)
    assert re.search(r"your fit\s*4 of 5", text) and "of 3" not in text


def test_r_rates_1_to_5_and_saves_the_new_scale(opener: Opener) -> None:
    page = opener().page
    go_to(page, LEGACY)
    press(page, "r")
    box = page.locator("#rate-box")
    assert "1 off-topic" in box.inner_text() and "5 core" in box.inner_text()
    press(page, "5")
    assert "5 of 5" in box.inner_text()
    press(page, "Enter")
    pid = ids_of(v6_items())[LEGACY]
    for _ in range(40):
        rec = stored_items(page).get(pid, {})
        if rec.get("mine_fit") == 5:
            break
        page.wait_for_timeout(50)
    assert rec.get("mine_fit") == 5 and "mine" not in rec
    assert row(page, LEGACY).locator("td.relevance").inner_text().startswith("5")
    go_to(page, LEGACY)
    press(page, "r", "0")  # 0 is not on the scale: nothing changes
    assert "5 of 5" in page.locator("#rate-box").inner_text()
    press(page, "Escape")
    assert json.dumps(stored_items(page)[pid]).count("mine_fit") == 1
