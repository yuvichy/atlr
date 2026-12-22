"""P2 of the 2026-12-21 design plan: the ? sheet becomes "Pages and keys", a concise inventory
grouped by page (docs/DESIGN.md 34).

One place lists everything the app can do, briefly and without overwhelming the reader: well
separated, not shortened.

Acceptance (design/PLAN.md, P2, as amended by S0):

- at 1280x720, 1280x800, 1440x900 and 1920x1080 the title and the last line can both be reached,
  down and PgDn scroll the box, Esc or ? closes it;
- every sidebar page and tab, and every page reachable only by the jump box or a hash, has
  exactly one line (cross-checked against ``PAGES`` in site/app.js);
- no stale line: "0-3", "dotted underline", "chosen row", the old people vocabulary;
- ? on Opportunities opens on the Opportunities group, its heading under the cursor mark;
- one line per feature, at most 12 words (keys not counted), no bold but the title;
- the stage words are read from Settings (a rename shows in the sheet);
- Settings > Data & refresh has the calendar feed, next to "Last refresh".

Headless Chromium with its sandbox on; outside URLs answered locally, every non-GET /api request
aborted in the served test.
"""

import re
import threading
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import Loaded, launch, open_url, press, ready, v6_state, write_v6

from atelier.server import TrackingStore, make_server

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
APP_JS = Path(__file__).resolve().parent.parent / "site" / "app.js"
GROUPS = ["overview", "everywhere", "people", "todo", "deadlines", "status", "you", "settings"]
LABELS = [
    "What atlr does",  # D192: every feature in ten lines, before any key
    "Everywhere",
    "Research",
    "To do",
    "Opportunities",
    "Status",
    "You",
    "Settings",
]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("pages-and-keys") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(hash_: str = "#people", **kw: Any) -> Loaded:
        kw.setdefault("state", v6_state())
        loaded = open_url(browser, (site / "index.html").as_uri() + hash_, **kw)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        assert loaded.dialogs == []
        loaded.context.close()


def pages_config() -> list[dict[str, str]]:
    """The ``PAGES`` entries of site/app.js: id, parent and whether the sidebar lists it."""
    src = APP_JS.read_text()
    block = src[src.index("const PAGES = [") : src.index("const TABS = PAGES.map")]
    out: list[dict[str, str]] = []

    def field(name: str, chunk: str) -> str:
        found = re.search(rf'^\s*{name}: "([^"]+)"', chunk, re.MULTILINE)
        return found.group(1) if found else ""

    # each entry starts at "{\n      id:" at the array's own indent
    for chunk in re.split(r"\n    \{\n", block)[1:]:
        hidden = re.search(r"^\s*sidebar: false", chunk, re.MULTILINE)
        out.append(
            {
                "id": field("id", chunk),
                "parent": field("parent", chunk),
                "sidebar": "no" if hidden else "yes",
                "label": field("label", chunk),
            }
        )
    return out


def open_sheet(page: Any) -> None:
    press(page, "?")
    page.wait_for_selector("#help:not([hidden])")


def geometry(page: Any) -> dict[str, Any]:
    value: dict[str, Any] = page.evaluate(
        """() => {
          const b = document.getElementById('help-box');
          const r = b.getBoundingClientRect();
          const t = document.getElementById('help-title').getBoundingClientRect();
          return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,
                  scrollTop: b.scrollTop, scrollHeight: b.scrollHeight,
                  clientHeight: b.clientHeight, scrollWidth: b.scrollWidth,
                  clientWidth: b.clientWidth, titleTop: t.top, titleBottom: t.bottom,
                  vh: innerHeight, vw: innerWidth};
        }"""
    )
    return value


def last_line_visible(page: Any) -> bool:
    seen: bool = page.evaluate(
        """() => {
          const b = document.getElementById('help-box').getBoundingClientRect();
          const rows = document.querySelectorAll('#help-box dl > div');
          const r = rows[rows.length - 1].getBoundingClientRect();
          return r.top >= b.top - 0.5 && r.bottom <= b.bottom + 0.5;
        }"""
    )
    return seen


def lines(page: Any) -> list[dict[str, str]]:
    value: list[dict[str, str]] = page.eval_on_selector_all(
        "#help-box dl > div",
        """ds => ds.map(d => ({
            page: d.dataset.page || '',
            group: d.closest('section').dataset.page,
            name: d.querySelector('dt').textContent,
            key: d.querySelector('dd.k').textContent,
            what: d.querySelector('dd:not(.k)').textContent}))""",
    )
    return value


# ---- 1. reachable at laptop heights ----------------------------------------------------------


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1280, 800), (1440, 900), (1920, 1080)])
def test_title_and_last_line_can_both_be_reached(opener: Opener, width: int, height: int) -> None:
    page = opener(width=width, height=height).page
    ready(page)
    open_sheet(page)
    g = geometry(page)
    assert g["top"] >= 0 and g["bottom"] <= g["vh"], g  # the box fits the window
    assert g["titleTop"] >= g["top"] and g["titleBottom"] <= g["bottom"], g
    assert g["scrollWidth"] <= g["clientWidth"], g  # no hidden column to the right
    assert g["right"] - g["left"] <= g["vw"], g
    press(page, "End")
    assert last_line_visible(page)
    g = geometry(page)
    # the title stays in reach while the end is shown (it sits above the scrolling list)
    assert g["titleTop"] >= g["top"] - 0.5 and g["titleBottom"] <= g["bottom"], g


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1280, 800)])
def test_down_and_page_down_scroll_the_sheet(opener: Opener, width: int, height: int) -> None:
    page = opener(width=width, height=height).page
    ready(page)
    open_sheet(page)
    press(page, "Home")
    assert geometry(page)["scrollTop"] == 0
    press(page, "ArrowDown")
    after_down = geometry(page)["scrollTop"]
    assert after_down > 0
    press(page, "PageDown")
    after_page = geometry(page)["scrollTop"]
    assert after_page - after_down > 200
    press(page, "PageUp")
    assert geometry(page)["scrollTop"] < after_page
    press(page, "Home")
    assert geometry(page)["scrollTop"] == 0
    assert page.evaluate("document.body.dataset.tab") == "people"  # the table did not move


@pytest.mark.parametrize("closer", ["Escape", "?"])
def test_esc_or_question_mark_closes(opener: Opener, closer: str) -> None:
    page = opener().page
    ready(page)
    open_sheet(page)
    press(page, closer)
    assert page.locator("#help").is_hidden()
    assert page.evaluate("!!document.activeElement.closest('.grid')")


# ---- 2. one line for every page, tab and hidden route -----------------------------------------


def test_every_page_tab_and_hidden_page_has_exactly_one_place(opener: Opener) -> None:
    page = opener().page
    ready(page)
    open_sheet(page)
    heads = page.eval_on_selector_all(
        "#help-box .help-h", "hs => hs.map(h => [h.closest('section').dataset.page, h.textContent])"
    )
    assert heads == [list(x) for x in zip(GROUPS, LABELS, strict=True)]
    tagged = [ln for ln in lines(page) if ln["page"]]
    for p in pages_config():
        top = not p["parent"] and p["sidebar"] == "yes"
        if top:  # a sidebar page is a group of its own
            assert p["id"] in GROUPS, p
            assert not [ln for ln in tagged if ln["page"] == p["id"]], p
        else:  # a tab or a page with no sidebar entry is one line
            mine = [ln for ln in tagged if ln["page"] == p["id"]]
            assert len(mine) == 1, (p, mine)
            assert p["label"].lower() in (mine[0]["name"] + " " + mine[0]["what"]).lower(), mine
            if p["parent"]:  # a tab sits in its page's group
                assert mine[0]["group"] == p["parent"], mine


def test_the_named_features_are_there(opener: Opener) -> None:
    page = opener().page
    ready(page)
    open_sheet(page)
    by_name = {ln["name"]: ln for ln in lines(page)}
    assert "{ }" in by_name["Funded"]["key"] and "#funded" in by_name["Funded"]["key"]
    assert by_name["Calendar feed"]["key"] == "Settings › Calendar"
    assert by_name["Google Calendar"]["group"] == "settings"
    assert "a snapshot" in by_name["Google Calendar"]["what"]
    assert by_name["Calendar feed"]["group"] == "settings"
    assert "subscribe once" in by_name["Calendar feed"]["what"]
    assert by_name["New since last refresh"]["key"] == "⌘K new"
    assert by_name["Story bank"]["group"] == "you"
    assert by_name["Smart filters"]["key"] == "e · [ ]"
    assert by_name["AI research email"]["key"] == "†"
    assert by_name["Open to you"]["group"] == "deadlines"


# ---- 3. nothing stale -------------------------------------------------------------------------


def test_no_stale_line_remains(opener: Opener) -> None:
    page = opener().page
    ready(page)
    open_sheet(page)
    text = page.inner_text("#help-box")
    for stale in [
        "0–3",
        "dotted underline",
        "a chosen row",
        "interested → emailed",
        "blank →",
        "nothing is hidden unless you pick a tier",
    ]:
        assert stale not in text, stale
    assert "~" in text and "not confirmed" in text
    # p6's lines are kept
    by_key = {ln["key"]: ln for ln in lines(page)}
    inside = by_key["↑↓ ←→ · j k"]["what"]  # D080: the arrows move inside the details
    assert "j k" in inside and "links and buttons" in inside
    # D015: g chooses what is listed; labs lead without a switch (D003)
    assert "labs, people, everything" in by_key["g G"]["what"]
    assert (
        by_key["r"]["name"] + " " + by_key["r"]["what"]
        == "Rate the row 1–5; your fit overrides the AI’s"
    )


# ---- 4. opens on the page you are on ----------------------------------------------------------


@pytest.mark.parametrize(
    ("hash_", "group"),
    [
        ("#deadlines", "deadlines"),
        ("#funded", "deadlines"),
        ("#starred", "people"),
        ("#todo", "todo"),
        ("#settings", "settings"),
    ],
)
def test_the_sheet_opens_on_the_current_pages_group(opener: Opener, hash_: str, group: str) -> None:
    page = opener(hash_, width=1280, height=800).page
    ready(page)
    open_sheet(page)
    here = page.evaluate(
        """() => {
          const a = document.activeElement;
          const h = a.closest('.help-h');
          const box = document.getElementById('help-box').getBoundingClientRect();
          const title = document.getElementById('help-title').getBoundingClientRect();
          const r = h ? h.getBoundingClientRect() : null;
          const b = document.getElementById('help-box');
          return {group: h ? h.closest('section').dataset.page : '',
                  below: r ? r.top - title.bottom : null,
                  atEnd: b.scrollTop >= b.scrollHeight - b.clientHeight - 1,
                  inBox: r ? r.top >= box.top && r.bottom <= box.bottom : false,
                  fill: h ? getComputedStyle(h.firstElementChild).backgroundColor : '',
                  mark: h ? getComputedStyle(h.firstElementChild).boxShadow : ''};
        }"""
    )
    assert here["group"] == group, here
    assert here["inBox"], here
    # right under the title, unless the list ends first (then as near the top as it goes)
    assert here["below"] >= -2, here
    assert here["below"] < 24 or here["atEnd"], here
    # the cursor: the deep fill and the rule only on the heading's words, as on Status
    assert here["fill"] not in ("rgba(0, 0, 0, 0)", "transparent"), here
    assert "inset" in here["mark"], here


def test_opportunities_lands_on_its_group_and_people_on_everywhere(opener: Opener) -> None:
    page = opener("#deadlines").page
    ready(page)
    open_sheet(page)
    assert page.evaluate("document.activeElement.closest('section').dataset.page") == "deadlines"
    assert geometry(page)["scrollTop"] > 0
    press(page, "Escape")
    page.evaluate("location.hash = '#people'")
    page.wait_for_function("document.body.dataset.tab === 'people'")
    open_sheet(page)
    # People's own keys are in the People group, but the sheet opens on People's heading
    assert page.evaluate("document.activeElement.closest('section').dataset.page") == "people"


# ---- 5. concise -------------------------------------------------------------------------------


def test_one_short_line_per_feature_and_no_bold_but_the_title(opener: Opener) -> None:
    page = opener(width=1440, height=900).page
    ready(page)
    open_sheet(page)
    long_ones = []
    for ln in lines(page):
        words = [w for w in (ln["name"] + " " + ln["what"]).split() if re.search(r"[A-Za-z]", w)]
        if len(words) > 12:
            long_ones.append((len(words), ln["name"], ln["what"]))
    assert long_ones == []
    one_line = page.eval_on_selector_all(
        "#help-box dl > div",
        """ds => ds.filter(d => [...d.children].some(c => {
            const r = document.createRange(); r.selectNodeContents(c);
            return new Set([...r.getClientRects()].map(q => Math.round(q.top))).size > 1;
          })).map(d => d.textContent)""",
    )
    assert one_line == []  # every feature is one line at 1440
    bold = page.eval_on_selector_all(
        "#help-box *",
        """es => es.filter(e => !e.closest('#help-title')
            && Number(getComputedStyle(e).fontWeight) > 400).map(e => e.outerHTML.slice(0, 80))""",
    )
    assert bold == []
    small = page.eval_on_selector_all(
        "#help-box dt, #help-box dd, #help-box .help-h",
        "es => es.filter(e => parseFloat(getComputedStyle(e).fontSize) < 12).length",
    )
    assert small == 0
    assert page.locator("#help-box p").count() == 0  # no paragraphs: the old prose became lines


# ---- 6. the stage words come from Settings ----------------------------------------------------


def test_the_stage_words_are_read_from_settings(opener: Opener) -> None:
    page = opener(
        init="localStorage.setItem('atelier.ui.v1', JSON.stringify({names: {'app:applied': 'sent off', 'out:emailed': 'mailed'}}));"
    ).page
    ready(page)
    open_sheet(page)
    by_name = {ln["name"]: ln for ln in lines(page)}
    assert by_name["Application stage"]["what"].startswith(
        "not started → working → sent off → result"
    )
    assert by_name["Email status"]["what"].startswith("drafted → mailed → replied → meeting")


def test_the_default_stage_words(opener: Opener) -> None:
    page = opener().page
    ready(page)
    open_sheet(page)
    text = page.inner_text("#help-box")
    assert "not started → working → submitted → result" in text
    assert "drafted → sent → replied → meeting" in text


# ---- 7. Settings > Data & refresh: the calendar feed ------------------------------------------


def settings_rows(page: Any) -> list[list[str]]:
    rows: list[list[str]] = page.eval_on_selector_all(
        "#panel-settings tbody tr",
        "rs => rs.map(r => [...r.children].map(c => c.textContent.trim()))",
    )
    return rows


def test_file_mode_settings_says_the_feed_needs_the_local_server(opener: Opener) -> None:
    page = opener("#settings").page
    ready(page)
    rows = settings_rows(page)
    labels = [r[0] for r in rows]
    at = labels.index("Google Calendar")  # D147: any account, beside the feed for this Mac
    assert labels[at + 1] == "Calendar feed"
    assert rows[at + 1][1] == "needs atlr serve"
    assert page.locator("#panel-settings a[href^='webcal:']").count() == 0


@pytest.fixture
def served(site: Path, tmp_path: Path) -> Iterator[str]:
    local = tmp_path / "local"
    srv = make_server(
        site,
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def test_served_settings_links_the_feed_and_the_feed_answers(browser: Any, served: str) -> None:
    context = browser.new_context(viewport={"width": 1440, "height": 900})

    def guard(route: Any) -> None:
        if "/api/" in route.request.url and route.request.method != "GET":
            route.abort()
        else:
            route.continue_()

    context.route("**/*", guard)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(served + "#settings")
        ready(page)
        rows = settings_rows(page)
        labels = [r[0] for r in rows]
        at = labels.index("Google Calendar")
        assert labels[at + 1] == "Calendar feed"
        host = served.split("//")[1].rstrip("/")
        href = page.get_attribute("#panel-settings a[href^='webcal:']", "href")
        assert href == f"webcal://{host}/calendar.ics"
        assert rows[at + 1][1] == "calendar.ics"  # the whole address is the link's, not the text's
        cell = page.locator('#panel-settings tr[data-key="calendar"] td.stop')
        assert cell.get_attribute("aria-label") == f"Calendar feed: {href}"
        # the link is real: the same path answers over http
        with urllib.request.urlopen(f"http://{host}/calendar.ics", timeout=5) as resp:
            assert resp.status == 200
            assert resp.read().startswith(b"BEGIN:VCALENDAR")
        assert errors == []
    finally:
        context.close()


# ---- 8. QA fixes (qa-P2): the heading's cursor, line-by-line scrolling, one word for c ---------


def _lum(rgb: str) -> float:
    parts = [float(x) for x in re.findall(r"[\d.]+", rgb)[:3]]
    lin = [
        c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in parts
    ]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ratio(fg: str, bg: str) -> float:
    a, b = sorted([_lum(fg), _lum(bg)], reverse=True)
    return (a + 0.05) / (b + 0.05)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("hash_", ["#deadlines", "#settings", "#people"])
def test_the_focused_heading_is_dim_text_at_aa_with_no_full_width_line(
    opener: Opener, scheme: str, hash_: str
) -> None:
    # Rule 8: dim text at least 4.5:1, measured on the cursor fill it sits on. And only the
    # place you are at has the deep highlight, never the whole row: the heading's words
    # carry the fill and the mark; the heading's full width keeps only its own faint rule.
    page = opener(hash_, width=1440, height=900, color_scheme=scheme).page
    ready(page)
    open_sheet(page)
    got = page.evaluate(
        """() => {
          const h = document.activeElement;
          const s = h.firstElementChild;
          return {isHead: h.classList.contains('help-h'), visible: h.matches(':focus-visible'),
                  color: getComputedStyle(s).color, fill: getComputedStyle(s).backgroundColor,
                  headShadow: getComputedStyle(h).boxShadow, headOutline: getComputedStyle(h).outlineStyle,
                  border: getComputedStyle(h).borderBottomColor,
                  rule: getComputedStyle(document.documentElement).getPropertyValue('--rule').trim()};
        }"""
    )
    assert got["isHead"] and got["visible"], got  # a keyboard focus: :focus-visible applies
    assert _ratio(got["color"], got["fill"]) >= 4.5, got
    assert got["headShadow"] == "none", got
    assert got["headOutline"] == "none", got


def stops_and_cuts(page: Any) -> dict[str, Any]:
    value: dict[str, Any] = page.evaluate(
        """() => {
          const b = document.getElementById('help-box');
          const edge = document.getElementById('help-title').getBoundingClientRect().bottom;
          const cut = [...b.querySelectorAll('.help-h, dl > div')].filter(e => {
            const r = e.getBoundingClientRect();
            return r.top < edge - 0.5 && r.bottom > edge + 0.5;
          }).map(e => e.textContent.slice(0, 40));
          return {top: b.scrollTop, max: b.scrollHeight - b.clientHeight, cut};
        }"""
    )
    return value


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1280, 800), (1440, 900)])
@pytest.mark.parametrize("hash_", ["#people", "#deadlines", "#todo"])
def test_the_sheet_rests_on_whole_lines_under_the_title(
    opener: Opener, width: int, height: int, hash_: str
) -> None:
    # nit: rows are ~20px but up/down moved 40px, so lines were cut at the title's lower edge
    # (at End on 1280x800 the To do heading's rule and glyph specks showed under the title)
    page = opener(hash_, width=width, height=height).page
    ready(page)
    open_sheet(page)
    seen = [("open", stops_and_cuts(page))]
    keys = "Home ArrowDown ArrowDown ArrowDown PageDown ArrowDown PageDown ArrowUp PageUp End"
    for key in (keys + " ArrowUp PageUp End").split():
        press(page, key)
        seen.append((key, stops_and_cuts(page)))
    assert [(k, s) for k, s in seen if s["cut"]] == []
    assert seen[-1][1]["top"] == seen[-1][1]["max"]  # End still reaches the end
    assert last_line_visible(page)


def test_down_moves_exactly_one_line(opener: Opener) -> None:
    page = opener(width=1280, height=800).page
    ready(page)
    open_sheet(page)
    press(page, "Home")
    heights = page.evaluate(
        """() => [...document.querySelectorAll('#help-box .help-h, #help-box dl > div')]
            .slice(0, 4).map(e => e.getBoundingClientRect().top)"""
    )
    tops = []
    for _ in range(3):
        press(page, "ArrowDown")
        tops.append(geometry(page)["scrollTop"])
    # each step lands the next line (heading, then each row) right under the title
    assert [round(t) for t in tops] == [round(h - heights[0]) for h in heights[1:]]
    press(page, "ArrowUp")
    assert round(geometry(page)["scrollTop"]) == round(heights[2] - heights[0])


def test_c_on_an_unstarred_opportunity_says_starred_like_the_sheet(opener: Opener) -> None:
    # the sheet says c "marks a starred row done"; the message said "a chosen row"
    page = opener("#deadlines").page
    ready(page)
    press(page, "End")
    plain = """() => { const tr = document.activeElement.closest('tr');
        const star = tr && tr.querySelector('td.star');
        return !!star && star.getAttribute('aria-label') === 'Not starred'
          && !/\\bsec-(app|todo|done)\\b/.test(tr.className); }"""
    for _ in range(40):  # up from the foot to a program that is not starred
        if page.evaluate(plain):
            break
        press(page, "ArrowUp")
    assert page.evaluate(plain)
    press(page, "c")
    msg = page.inner_text("#msg")
    assert "chosen" not in msg, msg
    assert "starred row" in msg, msg


def test_settings_feed_note_reads_like_the_sheet() -> None:
    src = APP_JS.read_text()
    assert "subscribes, once" not in src
    assert "subscribe once and it follows every change. Google cannot read it" in src
