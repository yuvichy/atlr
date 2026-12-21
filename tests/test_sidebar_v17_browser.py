"""v17 sidebar (DESIGN.md 17): six destinations with line icons and sequential keys, Starred /
Email list / Applications / Done as tabs of their page, the Due soon panel in the space below
the pages, the data's date in the foot, and the Mac app's title-bar room. Headless Chromium, a
file:// site, the clock pinned to Thu 17 Dec 2026, noon in Chicago."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    URGENT,
    Loaded,
    ids_of,
    iso_days_ago,
    launch,
    open_url,
    press,
    ready,
    tab,
    v6_items,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
PLANNED = "Second-year research fellowship"
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("v17") / "site").parent


def due_state() -> dict[str, Any]:
    """v6_state (Rainier Ortega emailed 9 days ago: a follow-up due) plus a starred program due
    in 4 days and an application in progress due the same day."""
    state = v6_state()
    i = ids_of(v6_items())
    state["items"][i[URGENT]] = {"star": True, "star_at": iso_days_ago(1)}
    state["items"][i[PLANNED]] = {"app": "planning", "dates": {"planning": iso_days_ago(2)}}
    return state


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(
        hash_: str = "",
        state: dict[str, Any] | None = None,
        width: int = 1440,
        height: int = 900,
        init: str | None = NOTICES,
        **kw: Any,
    ) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            state=due_state() if state is None else state,
            width=width,
            height=height,
            init=init,
            **kw,
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def until(page: Any, expr: str, timeout: float = 5.0) -> None:
    """Poll ``expr`` from Python (the page's CSP forbids the eval behind wait_for_function)."""
    end = time.monotonic() + timeout
    while not page.evaluate(f"() => Boolean({expr})"):
        assert time.monotonic() < end, f"timed out waiting for {expr}"
        page.wait_for_timeout(50)


def side(page: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = page.evaluate(
        """() => [...document.querySelectorAll('#tabs .tab')].filter(b => !b.hidden).map(b => ({
             name: b.querySelector('.tab-name').textContent,
             key: b.getAttribute('aria-keyshortcuts'),
             icon: !!b.querySelector('svg.tab-ic path, svg.tab-ic circle'),
             boxes: b.querySelectorAll('.tab-k').length,
             active: b.classList.contains('active')}))"""
    )
    return out


def subtabs(page: Any) -> list[tuple[str, bool]]:
    out = page.evaluate(
        """() => [...document.querySelectorAll('#subtabs .subtab')].filter(b => !b.hidden)
             .map(b => [b.querySelector('.subtab-name').textContent,
                        b.getAttribute('aria-selected') === 'true'])"""
    )
    return [(n, s) for n, s in out]


def due_rows(page: Any) -> list[list[str]]:
    out: list[list[str]] = page.evaluate(
        """() => [...document.querySelectorAll('#due-list .due-row')].map(r =>
             [r.querySelector('.due-when').textContent, r.querySelector('.due-title').textContent,
              r.querySelector('.due-when').classList.contains('urgent') ? 'red' : ''])"""
    )
    return out


def test_six_destinations_with_icons_in_key_order(opener: Opener) -> None:
    page = opener().page
    s = side(page)
    assert [x["name"] for x in s] == [
        "Research",  # D014
        "To do",
        "Opportunities",
        "Status",
        "You",
        "Settings",
    ]
    assert [x["key"] for x in s] == ["1", "2", "3", "4", "5", ","]
    assert all(x["icon"] and x["boxes"] == 0 for x in s)
    assert page.get_attribute("#tabs", "aria-label") == "Pages (keys 1 2 3 4 5 ,)"
    # the icon takes the label's colour, a step quieter off the current page
    colours = page.evaluate(
        """() => [...document.querySelectorAll('#tabs .tab:not([hidden]) .tab-ic')]
             .slice(0, 2).map(i => getComputedStyle(i).color)"""
    )
    assert colours[0] != colours[1]
    # the old tab pages keep no sidebar entry of their own
    for t in ("starred", "email", "applications", "done"):
        assert page.locator(f"#tab-{t}").is_hidden()


def test_number_keys_follow_the_sidebar_and_comma_is_settings(opener: Opener) -> None:
    page = opener().page
    for key, want in (
        ("4", "status"),
        ("5", "you"),
        (",", "settings"),
        ("2", "todo"),
        ("3", "deadlines"),
        ("1", "people"),
    ):
        press(page, key)
        until(page, f"document.body.dataset.tab === '{want}'")
    for key in ("0", "6", "9"):  # open nothing now
        press(page, key)
        assert tab(page) == "people"
    page.locator("#tab-people").focus()
    press(page, ",")
    # P9 (DESIGN 41): a digit pressed in the sidebar lands in the page it opens
    assert tab(page) == "settings"
    assert page.evaluate("!!document.activeElement.closest('#panel-settings')")
    page.locator("#sort").wait_for(state="attached")
    press(page, "1")
    page.locator("#sort").focus()
    press(page, "2")
    assert tab(page) == "todo"
    page.locator("#sort").evaluate("b => b.hidden = false")
    page.locator("#sort").focus()
    press(page, "0")
    assert tab(page) == "todo"


def test_starred_and_email_list_are_tabs_of_people(opener: Opener) -> None:
    page = opener("#starred").page
    assert tab(page) == "starred"
    assert [x["name"] for x in side(page) if x["active"]] == ["Research"]
    assert subtabs(page) == [("All", False), ("Starred", True), ("Email list", False)]
    # the row is the title: the toolbar's title steps aside but is still read out
    assert page.evaluate("document.getElementById('page-title').classList.contains('sr-only')")
    press(page, "}")
    until(page, "document.body.dataset.tab === 'email'")
    assert location_hash(page) == "#email"
    press(page, "}")  # the end stays put
    assert tab(page) == "email"
    press(page, "{", "{", "{")
    assert tab(page) == "people"
    assert subtabs(page)[0] == ("All", True)
    # the first tab's count is the sidebar's; the others show theirs
    assert page.inner_text("#subtab-people .subtab-n") == ""
    assert page.inner_text("#subtab-starred .subtab-n") == "4"


def location_hash(page: Any) -> str:
    value: str = page.evaluate("location.hash")
    return value


def test_applications_is_a_tab_of_to_do(opener: Opener) -> None:
    # v18: Done is the To do page's last section, so To do has two tabs
    page = opener("#applications").page
    assert [x["name"] for x in side(page) if x["active"]] == ["To do"]
    assert subtabs(page) == [("To do", False), ("Applications", True)]
    assert page.locator("#panel-applications").is_visible()
    # the tab row is a header row: ← → between tabs, Enter opens one, focus stays on the row
    page.locator("#subtab-applications").focus()
    press(page, "ArrowLeft", "Enter")
    until(page, "document.body.dataset.tab === 'todo'")
    assert page.evaluate("document.activeElement.id") == "subtab-todo"
    press(page, "}")
    assert tab(page) == "applications"
    assert page.evaluate("document.activeElement.id") == "subtab-applications"
    press(page, "ArrowLeft", "ArrowLeft")  # past the first tab: the sidebar
    assert page.evaluate("document.activeElement.id") == "tab-todo"
    # a click opens the tab and moves on to its table
    page.click("#subtab-todo")
    assert tab(page) == "todo"
    # pages without tabs have no tab row and keep their title (v19: Opportunities has
    # Opportunities · Funded, so the page here is You)
    press(page, "5")
    assert page.locator("#subtabs").is_hidden()
    assert not page.evaluate("document.getElementById('page-title').classList.contains('sr-only')")
    press(page, "}")  # nothing to step through
    assert tab(page) == "you"


def test_sidebar_arrows_step_pages_from_a_tab(opener: Opener) -> None:
    page = opener("#email").page
    page.locator("#tab-people").focus()
    press(page, "ArrowDown")
    assert tab(page) == "todo"
    press(page, "ArrowUp")
    assert tab(page) == "people"
    press(page, "Meta+ArrowDown")
    assert tab(page) == "todo"


def test_due_soon_lists_what_needs_you_this_week(opener: Opener) -> None:
    page = opener().page
    got = due_rows(page)
    assert ["now", "↩ Rainier Ortega", "red"] in got
    assert ["4d", URGENT, ""] in got
    assert ["4d", PLANNED, ""] in got
    assert got[0][1] == "↩ Rainier Ortega"  # soonest first: a follow-up is due already
    assert page.locator("#due-list .due-more").count() == 0
    # D133: the first row is what is next, with its next step; the rest is Due soon
    assert page.inner_text("#due-label") == "Next for you"
    assert page.inner_text("#due-list .due-row >> nth=0").endswith("follow up")
    assert page.locator("#due-list .due-sub").first.inner_text() == "Due soon"
    # read out in full
    label = page.get_attribute("#due-list .due-row >> nth=1", "aria-label") or ""
    assert label.endswith("due in 4 days")


def test_due_soon_is_red_only_within_a_day(opener: Opener) -> None:
    page = opener().page
    page.clock.set_fixed_time("2026-12-21T12:00:00-06:00")
    press(page, "2", "1")  # redraw at the new time
    got = {t: (w, red) for w, t, red in due_rows(page)}
    assert got[URGENT] == ("today", "red")


def test_due_soon_keyboard_and_enter_opens_the_item(opener: Opener) -> None:
    page = opener().page
    press(page, ",")
    page.locator("#tab-settings").focus()
    press(page, "ArrowDown")  # past the last page: Due soon
    assert page.evaluate("document.activeElement.classList.contains('due-row')")
    assert tab(page) == "settings"
    press(page, "ArrowDown")
    assert page.evaluate("document.activeElement.dataset.kind") in ("todo", "app")
    press(page, "ArrowUp", "ArrowUp")  # above the first row: back to your page
    assert page.evaluate("document.activeElement.id") == "tab-settings"
    press(page, "ArrowDown", "Enter")  # the follow-up: the person, details open
    until(page, "document.body.dataset.tab === 'people'")
    assert page.locator("#detail").is_visible()
    assert "Rainier Ortega" in page.inner_text("#detail")
    # a starred program opens at its row in Opportunities with its details
    page.evaluate(
        """t => [...document.querySelectorAll('#due-list .due-row')]
             .find(r => r.textContent.includes(t)).click()""",
        URGENT,
    )
    until(page, "document.body.dataset.tab === 'deadlines'")
    assert page.locator("#detail").is_visible() and URGENT in page.inner_text("#detail")
    page.evaluate(
        """t => [...document.querySelectorAll('#due-list .due-row')]
             .find(r => r.textContent.includes(t)).click()""",
        PLANNED,
    )
    until(page, "document.body.dataset.tab === 'applications'")
    assert page.locator("#detail").is_visible() and PLANNED in page.inner_text("#detail")


def test_due_soon_shows_whole_rows_that_fit_then_more(opener: Opener) -> None:
    state = due_state()
    for item in v6_items():
        if (
            item.type != "lab"
            and item.deadline
            and "2026-12-17" <= str(item.deadline) <= "2026-12-24"
        ):
            state["items"].setdefault(item.id, {"star": True, "star_at": iso_days_ago(1)})
    page = opener(state=state, height=470).page  # 50px more: "Next for you" has its own label
    m = page.evaluate(
        """() => { const due = document.getElementById('due');
             const stops = [...due.querySelectorAll('.due-row, .due-more')];
             const last = stops[stops.length - 1].getBoundingClientRect();
             return {rows: due.querySelectorAll('.due-row').length,
                     more: (due.querySelector('.due-more') || {}).textContent || '',
                     cut: last.bottom > due.getBoundingClientRect().bottom + 0.5,
                     scroll: document.getElementById('pages').scrollHeight >
                             document.getElementById('pages').clientHeight} }"""
    )
    # P7: "+N more →", where it goes in its label
    assert m["more"].startswith("+") and m["more"].endswith(" more →")
    more_label = page.get_attribute("#due-list .due-more", "aria-label") or ""
    assert more_label.endswith(" more due soon, in To do")
    assert not m["cut"] and not m["scroll"]
    shown = m["rows"]
    total = shown + int(m["more"][1:].split()[0])
    assert total >= 4
    page.set_viewport_size({"width": 1440, "height": 900})
    mine = "#due-list .due-row:not([data-kind='opp'])"  # v18 QA: Closing rows fill what is left
    until(page, f'document.querySelectorAll("{mine}").length === {total}')
    assert page.locator("#due-list .due-more[data-to='todo']").count() == 0
    page.set_viewport_size({"width": 1440, "height": 470})
    until(page, f'document.querySelectorAll("{mine}").length === {shown}')
    assert page.locator("#due-list .due-row[data-kind='opp']").count() == 0  # no room left
    page.locator("#due-list .due-more").click()
    assert tab(page) == "todo"


def test_due_soon_says_when_nothing_is_due(opener: Opener) -> None:
    page = opener(state={"version": 2, "items": {}, "manual": []}).page
    assert page.inner_text("#due-list .due-empty") == "nothing due this week"
    # folded below 1180px: only the icons, no Due soon
    page.set_viewport_size({"width": 1100, "height": 900})
    until(page, "getComputedStyle(document.getElementById('due')).display === 'none'")


def test_closing_this_week_fills_the_rows_due_soon_leaves(opener: Opener) -> None:
    """v18 QA (the sidebar was mostly empty): the whole rows left under Due
    soon list the programs closing within the week you have not starred, red by the one rule (3
    days or less: ledger D171, D174; it was never red here); the label is not a stop; Enter opens
    the program with its details."""
    state = due_state()
    page = opener(state=state).page
    labels = page.locator("#due-list .due-sub")
    assert labels.all_inner_texts() == ["Due soon", "Closing this week"]
    assert labels.last.get_attribute("aria-hidden") == "true"
    rows = page.locator("#due-list .due-row[data-kind='opp']")
    assert rows.count() >= 1
    got = due_rows(page)
    mine = [t for _, t, _ in got[: len(got) - rows.count()]]
    closing = got[len(got) - rows.count() :]
    for when, _, red in closing:
        assert (red == "red") is (when in ("today", "1d", "2d", "3d") or when.endswith(" left"))
    assert URGENT in mine and URGENT not in [t for _, t, _ in closing]  # starred: already yours
    # D137: it says why it is suggested, after the date
    assert ", closes " in (rows.first.get_attribute("aria-label") or "")
    assert rows.first.locator(".due-why").inner_text()
    title = rows.first.locator(".due-title").inner_text()
    rows.first.focus()
    press(page, "Enter")
    until(page, "document.body.dataset.tab === 'deadlines'")
    assert page.locator("#detail").is_visible()
    assert title.rstrip("…") in page.inner_text("#detail")
    # with no room left after Due soon, nothing of it is drawn (whole rows only)
    page.set_viewport_size({"width": 1440, "height": 300})
    until(page, "document.querySelectorAll(\"#due-list .due-row[data-kind='opp']\").length === 0")


def test_foot_has_the_date_on_one_line_beside_the_keys(opener: Opener) -> None:
    page = opener().page
    text = page.inner_text("#updated")
    assert text.startswith("updated ") and "," not in text
    assert (page.get_attribute("#updated", "aria-label") or "").startswith("Data updated ")
    box = page.evaluate(
        """() => { const u = document.getElementById('updated').getBoundingClientRect();
             const h = document.getElementById('help-open').getBoundingClientRect();
             return {h: u.height, sameLine: Math.abs(u.top - h.top) < 4, apart: h.left >= u.right} }"""
    )
    assert box["h"] < 20 and box["sameLine"] and box["apart"]
    assert page.inner_text("#help-open") == "?"
    page.click("#help-open")
    assert page.locator("#help").is_visible()


def contrast(page: Any, selector: str) -> float:
    ratio: float = page.evaluate(
        """sel => { const lum = c => { const [r, g, b] = c.match(/[\\d.]+/g).slice(0, 3).map(Number)
               .map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
               return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
             const fg = lum(getComputedStyle(document.querySelector(sel)).color);
             const bg = lum(getComputedStyle(document.body).backgroundColor);
             return (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05); }""",
        selector,
    )
    return ratio


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_quiet_labels_still_read(opener: Opener, scheme: str) -> None:
    page = opener("#starred", color_scheme=scheme).page
    for sel in (
        "#due-label",
        ".due-when:not(.urgent)",
        "#subtab-people",
        "#updated",
        "#tab-you .tab-name",
    ):
        assert contrast(page, sel) >= 4.5, sel


def test_mac_app_keeps_the_window_buttons_row_free(opener: Opener, browser: Any) -> None:
    base = browser.new_page()
    ua = base.evaluate("navigator.userAgent")
    base.close()
    mac = opener(user_agent=ua + " atlr-mac").page
    web = opener().page
    measure = """() => ({mac: document.documentElement.classList.contains('in-mac-app'),
        pad: getComputedStyle(document.querySelector('.side-head')).paddingTop,
        brand: document.querySelector('.brand').getBoundingClientRect().left,
        icon: document.querySelector('#tabs .tab-ic').getBoundingClientRect().left,
        due: document.querySelector('#due-label').getBoundingClientRect().left + 14,
        top: document.querySelector('.top').getBoundingClientRect().top,
        side: document.getElementById('pages').getBoundingClientRect().width})"""
    m, w = mac.evaluate(measure), web.evaluate(measure)
    assert m["mac"] and not w["mac"]
    assert m["pad"] == "34px" and w["pad"] == "10px"
    # the brand starts on the sidebar's one left edge, under the buttons' row (28px)
    assert m["brand"] == m["icon"] == 14
    assert mac.evaluate("document.querySelector('.brand').getBoundingClientRect().top") >= 28
    # only the sidebar moves down; the top bar starts at the top in both
    assert m["top"] == w["top"] == 0
    assert m["side"] == w["side"] == 224  # P7 (DESIGN.md 39): 184 → 224
    # folded, the column holds the 70px of buttons
    mac.set_viewport_size({"width": 1100, "height": 800})
    until(mac, "document.getElementById('pages').getBoundingClientRect().width === 78")
    web.set_viewport_size({"width": 1100, "height": 800})
    until(web, "document.getElementById('pages').getBoundingClientRect().width === 56")


def test_keys_changed_is_said_once_to_someone_with_saved_state(opener: Opener) -> None:
    loaded = opener(init="localStorage.setItem('atelier.notice.x-stars.v1', 'seen');")
    page = loaded.page
    until(page, "document.getElementById('msg').textContent.includes('Keys changed')")
    text = page.inner_text("#msg")
    assert "4 Status · 5 You · , Settings" in text and "{ } switch tabs" in text
    assert "x stars" not in text
    assert page.evaluate("localStorage.getItem('atelier.notice.keys.v2')") == "seen"
    page.reload()
    ready(page)
    page.wait_for_timeout(200)
    assert "Keys changed" not in page.inner_text("#msg")


def test_both_notices_at_once_say_both(opener: Opener) -> None:
    page = opener(init=None).page
    until(page, "document.getElementById('msg').textContent.includes('Keys changed')")
    text = page.inner_text("#msg")
    assert "x stars now" in text and "4 Status" in text
