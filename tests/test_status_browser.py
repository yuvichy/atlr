"""The Status tab and the "Add from Handshake" upload against the real local server (127.0.0.1,
ephemeral port, ``local/status.json`` and ``local/inbox`` in a temporary folder). Headless
Chromium with its sandbox on; every non-loopback request is aborted; reduced motion, so the
section landing is checked without waiting for a fade."""

import json
import stat
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import (
    CLOCK,
    NOW,
    PROGRAM_EXTRAS,
    all_items,
    demo_coverage,
    extras_for,
    ids,
    inject,
    write_demo2,
)
from v6_helpers import details

from atelier.inbox import Inbox
from atelier.server import AtelierServer, TrackingStore, make_server
from atelier.site import write_site

playwright_api = pytest.importorskip("playwright.sync_api")

pytestmark = pytest.mark.browser

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
STATUS: dict[str, Any] = {
    "version": 1,
    "updated": "2026-12-16T09:35:00-06:00",
    "needs_you": [
        {"title": "Rope", "text": "buy forty meters."},
        {"title": "Anchor", "text": "look at the chain once more."},
        {"title": "Compass", "text": "turn `n` to the north."},
        {
            "title": "Paint the boat",
            "text": "two coats, blue.",
            "later": True,
            "optional": True,
            "first_step": "open “paint and brushes”.",
        },
        {"title": "Flags", "text": "which color flies first.", "later": True},
    ],
    "did": [
        {
            "when": "Dec 14–15",
            "items": ["Mended the sail.", "Oiled the winch.", "Coiled the ropes."],
        }
    ],
    "weak": {"note": "on the workbench", "items": ["The bell.", "One of the oars."]},
    "setup": [{"label": "Knots", "path": "~/harbor/w/notes/2026-12-15-knots.md"}],
    "details": [
        {"label": "The ship's log", "path": "~/harbor/r/.cabin/shelf/the-ships-log.md"},
        {"label": "Table of the tides", "path": "~/harbor/r/table-of-tides.md"},
    ],
}


@dataclass
class World:
    srv: AtelierServer
    local: Path

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.srv.server_address[1]}/"

    def status(self, payload: Any) -> None:
        text = payload if isinstance(payload, str) else json.dumps(payload)
        (self.local / "status.json").write_text(text, encoding="utf-8")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True, chromium_sandbox=True)
        except playwright_api.Error as exc:  # pragma: no cover - depends on the environment
            pytest.skip(f"Chromium unavailable (run `uv run playwright install chromium`): {exc}")
        try:
            yield b
        finally:
            b.close()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    write_demo2(tmp_path / "site")
    local = tmp_path / "local"
    local.mkdir()
    store = TrackingStore(local / "tracking.json", backups=local / "backups")
    srv = make_server(
        tmp_path / "site",
        store,
        port=0,
        status_path=local / "status.json",
        inbox=Inbox(local / "inbox", ingest=lambda: {"ingested": [], "skipped": []}),
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield World(srv, local)
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def _only_loopback(route: Any) -> None:
    if route.request.url.startswith(("http://127.0.0.1:", "http://localhost:")):
        route.continue_()
    else:  # pragma: no cover - the page makes no outside requests
        route.abort()


@dataclass
class Page:
    page: Any
    errors: list[str]


@pytest.fixture
def open_page(browser: Any, world: World) -> Iterator[Any]:
    opened: list[tuple[Any, list[str]]] = []

    def go(suffix: str = "#status", *, width: int = 1440, height: int = 900) -> Any:
        context = browser.new_context(
            viewport={"width": width, "height": height}, reduced_motion="reduce"
        )
        context.route("**/*", _only_loopback)
        context.add_init_script(
            "window.__copied = []; Object.defineProperty(navigator, 'clipboard', "
            "{configurable: true, value: {writeText: (t) => { window.__copied.push(t); "
            "return Promise.resolve(); }}});"
        )
        page = context.new_page()
        # Subscribe to file choosers now, not inside the test's expect_file_chooser: Playwright
        # turns Chromium's file-chooser interception on with a fire-and-forget message, which
        # could land after the Enter that opens the picker; un-intercepted, headless Chromium
        # cancels the picker and the event never comes (a 30 s timeout on CI).
        page.on("filechooser", lambda chooser: None)
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.clock.set_fixed_time(CLOCK)
        page.goto(world.url + suffix)
        page.wait_for_selector(".panel:not([hidden]) .grid tbody tr, #panel-status .st-col")
        opened.append((context, errors))
        return page

    yield go
    for context, errors in opened:
        assert [e for e in errors if "status of 4" not in e] == []
        context.close()


def until(page: Any, script: str, timeout: float = 5.0) -> None:
    """Poll ``script`` (an expression) until it is truthy: the page's CSP forbids the eval
    that ``wait_for_function`` uses."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if page.evaluate(script):
            return
        time.sleep(0.03)
    raise AssertionError(f"not true in time: {script}")


def active(page: Any) -> str:
    value: str = page.evaluate(
        "(() => { const a = document.activeElement; return a.dataset.rowName || a.id || "
        "a.textContent.trim().slice(0, 40); })()"
    )
    return value


def rail_on(page: Any) -> str:
    text: str = page.locator("#panel-status .rail-item.on .rail-label").inner_text()
    return text


# ---- tabs -----------------------------------------------------------------------------------


def test_tabs_show_their_number_keys(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page("")
    keys = page.eval_on_selector_all(
        ".tabs .tab:not([hidden])", "bs => bs.map(b => b.getAttribute('aria-keyshortcuts'))"
    )
    assert keys == ["1", "2", "3", "4", "5", ","]
    labels = page.locator(".tabs .tab:not([hidden]) .tab-name").all_inner_texts()
    assert labels == ["Research", "To do", "Opportunities", "Status", "You", "Settings"]
    until(page, "document.getElementById('count-status').textContent === '3 to check'")


@pytest.mark.parametrize(
    ("key", "tab"),
    [
        ("1", "people"),
        ("2", "todo"),
        ("3", "deadlines"),
        ("4", "status"),
        ("5", "you"),
        (",", "settings"),
    ],
)
def test_number_keys_switch_pages_and_the_address_follows(
    world: World, open_page: Any, key: str, tab: str
) -> None:
    world.status(STATUS)
    page = open_page("")
    page.keyboard.press(key)
    assert page.evaluate("document.body.dataset.tab") == tab
    # D014: the page is Research; "#people" still opens it
    assert page.evaluate("location.hash") == "#" + {"people": "research"}.get(tab, tab)


def test_the_address_opens_a_page_and_hash_changes_switch(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page("#deadlines")
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    page.evaluate("location.hash = '#status'")
    until(page, "document.body.dataset.tab === 'status'")
    page.evaluate("location.hash = '#nonsense'")
    page.wait_for_timeout(50)
    assert page.evaluate("document.body.dataset.tab") == "status"


def test_an_item_address_opens_that_row_for_a_notification_click(
    world: World, open_page: Any
) -> None:
    every = ids()
    page = open_page("#item=" + every["Madoc Okafor"])
    assert page.evaluate("document.body.dataset.tab") == "people"
    until(page, f"document.activeElement.closest('tr')?.dataset.key === '{every['Madoc Okafor']}'")
    # a row of the To do page, reached from another page by its address
    page.evaluate("location.hash = '#deadlines'")
    until(page, "document.body.dataset.tab === 'deadlines'")
    row = page.evaluate(
        "[...document.querySelectorAll('#panel-deadlines tbody tr')]"
        ".map((r) => r.dataset.key).filter((k) => k && !k.startsWith('fold:'))[1]"
    )
    page.evaluate("location.hash = '#status'")
    until(page, "document.body.dataset.tab === 'status'")
    page.evaluate("location.hash = '#item=' + encodeURIComponent(" + json.dumps(row) + ")")
    until(page, "document.body.dataset.tab === 'deadlines'")
    until(
        page,
        f"document.querySelector('#panel-deadlines tr.sel')?.dataset.key === '{row}'",
    )


def test_an_unknown_item_address_changes_nothing(world: World, open_page: Any) -> None:
    page = open_page("#deadlines")
    page.evaluate("location.hash = '#item=nope'")
    page.wait_for_timeout(50)
    assert page.evaluate("document.body.dataset.tab") == "deadlines"


# ---- the Status page --------------------------------------------------------------------------


def test_status_shows_every_section_from_the_file(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    rail = page.locator("#panel-status .rail-item")
    assert rail.locator(".rail-label").all_inner_texts() == [
        "needs you",
        "data",
        "add pages",
        "what I did",
        "still weak",
        "Claude setup",
        "full details",
    ]
    # P11: the rail names sections only; each count sits on its heading, with its noun
    assert rail.locator(".rail-n").count() == 0
    assert "3 now, 2 later" in page.inner_text("#h-needs")
    text = page.inner_text("#panel-status")
    assert "Rope" in text and "buy forty meters." in text
    assert "when you have time" in text
    assert "First step: open “paint and brushes”." in text
    assert page.locator("#panel-status code").filter(has_text="n").count() >= 1
    assert "Dec 14–15" in text and "Mended the sail." in text
    assert "on the workbench" in text
    assert "~/harbor/w/notes/2026-12-15-knots.md" in text.replace("\n", "")
    assert "report updated Dec 16" in page.inner_text("#lens-strip")
    assert page.locator("#search-wrap").is_hidden()
    assert page.locator("#sort").is_hidden()


def test_j_and_k_move_between_sections_and_the_rail_follows(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    assert rail_on(page) == "needs you"
    page.keyboard.press("j")
    assert rail_on(page) == "data"
    page.keyboard.press("j")
    assert rail_on(page) == "add pages"
    page.keyboard.press("j")
    assert rail_on(page) == "what I did"
    sec = page.locator("#s-did")
    assert "landed" in (sec.get_attribute("class") or "")
    assert active(page) == "h-did"
    top = page.evaluate(
        "document.getElementById('s-did').getBoundingClientRect().top - "
        "document.getElementById('views').getBoundingClientRect().top"
    )
    assert 0 <= top < 24
    page.keyboard.press("k")
    assert rail_on(page) == "add pages"
    page.keyboard.press("End")
    assert rail_on(page) == "full details"
    page.keyboard.press("Home")
    assert rail_on(page) == "needs you"
    page.keyboard.press("ArrowDown")
    assert "landed" not in (page.locator("#s-needs").get_attribute("class") or "")


def test_arrows_walk_rows_across_sections(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    page.keyboard.press("ArrowDown")
    assert "Rope" in active(page)
    page.keyboard.press("ArrowUp")
    assert active(page) == "h-needs"
    page.keyboard.press("ArrowUp")  # up from the first row reaches the toolbar band
    assert page.evaluate("!!document.activeElement.closest('.top')")
    page.keyboard.press("ArrowDown")
    assert active(page) == "h-needs"
    for _ in range(6):
        page.keyboard.press("ArrowDown")
    assert rail_on(page) == "data"
    for _ in range(3):  # past the refresh and the sources
        page.keyboard.press("ArrowDown")
    assert rail_on(page) == "add pages"


def test_rail_click_jumps_to_the_section(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    page.click("#panel-status .rail-item[data-sec='s-weak']")
    assert rail_on(page) == "still weak"
    assert active(page) == "h-weak"


def test_c_and_the_copy_button_copy_the_path(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    page.click("#panel-status .rail-item[data-sec='s-setup']")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("c")
    page.click("#s-details .copy >> nth=1")
    assert page.evaluate("window.__copied") == [
        "~/harbor/w/notes/2026-12-15-knots.md",
        "~/harbor/r/table-of-tides.md",
    ]
    assert "Copied" in page.inner_text("#msg")


def test_a_missing_status_file_says_so_in_one_plain_line(world: World, open_page: Any) -> None:
    page = open_page()
    text = page.inner_text("#panel-status")
    # D193: the first line says what the page is for, then the refresh; never "Nothing reported yet."
    assert "Nothing reported yet." not in text and "status.json" not in text  # no developer notes
    assert (
        page.locator("#panel-status .st-top")
        .inner_text()
        .startswith("Whether atlr’s data is fresh")
    )
    assert "none recorded" in page.locator("[data-key='data-refresh']").inner_text()
    assert page.locator("#s-inbox").count() == 1  # the upload still works
    # empty sections are not drawn, nor listed in the rail
    for empty in ("s-needs", "s-did", "s-weak", "s-setup", "s-details"):
        assert page.locator(f"#{empty}").count() == 0
    assert page.locator("#panel-status .rail-item .rail-label").all_inner_texts() == [
        "data",
        "add pages",
    ]
    assert page.locator("#tab-status .tab-n").inner_text() == ""


def test_a_broken_status_file_is_named_and_the_page_still_works(
    world: World, open_page: Any
) -> None:
    world.status("{broken")
    page = open_page()
    assert "status.json could not be read" in page.inner_text("#panel-status")
    page.keyboard.press("j")
    assert rail_on(page) == "add pages"


def test_problems_in_the_file_are_listed_quietly(world: World, open_page: Any) -> None:
    world.status({**STATUS, "did": "oops"})
    page = open_page()
    assert "did: not a list" in page.inner_text("#panel-status .st-problems")
    assert "Mended the sail." not in page.inner_text("#panel-status")


def test_status_text_is_inert(world: World, open_page: Any) -> None:
    world.status(
        {"version": 1, "needs_you": [{"title": "<img src=x onerror=alert(1)>", "text": "`<b>`"}]}
    )
    page = open_page()
    assert page.locator("#panel-status img").count() == 0
    assert "<img src=x onerror=alert(1)>" in page.inner_text("#panel-status")


def test_status_reloads_when_you_come_back_to_it(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page("#people")
    world.status({**STATUS, "weak": {"items": ["Something new."]}})
    page.keyboard.press("4")
    until(page, "document.getElementById('panel-status').innerText.includes('Something new.')")


def test_stepping_through_the_sidebar_keeps_the_focus_in_the_sidebar(
    world: World, open_page: Any
) -> None:
    """v18 QA: ↓ from Opportunities shows Status; its data arriving afterwards pulled the focus
    into Status's rows, so the next ↓ walked the page instead of the sidebar."""
    world.status(STATUS)
    page = open_page("#deadlines")
    page.locator("#tab-deadlines").focus()
    page.keyboard.press("ArrowDown")
    until(page, "document.body.dataset.tab === 'status'")
    until(page, "document.getElementById('panel-status').innerText.length > 40")
    page.wait_for_timeout(150)
    assert page.evaluate("document.activeElement.id") == "tab-status"
    page.keyboard.press("ArrowDown")
    until(page, "document.body.dataset.tab === 'you'")


# ---- add from Handshake -----------------------------------------------------------------------


def test_a_screenshot_upload_lands_in_the_reading_queue(
    world: World, open_page: Any, tmp_path: Path
) -> None:
    world.status(STATUS)
    page = open_page()
    shot = tmp_path / "Screen Shot 1.png"
    shot.write_bytes(PNG)
    page.set_input_files("#inbox-file", str(shot))
    page.wait_for_selector("#s-inbox .up-row.good")
    assert "saved · waiting for Claude to read it" in page.inner_text("#s-inbox .up-log")
    target = world.local / "inbox" / "screenshots" / "Screen Shot 1.png"
    assert target.read_bytes() == PNG
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    until(page, "document.querySelector('#h-inbox').textContent.includes('1 screenshot waits')")
    assert "Screen Shot 1.png" in page.inner_text("#s-inbox .st-queue")
    assert "1 screenshot waits to be read" in page.inner_text("#s-inbox .st-h")


def test_a_saved_page_upload_reports_the_ingest(
    world: World, open_page: Any, tmp_path: Path
) -> None:
    world.status(STATUS)
    page = open_page()
    saved = tmp_path / "Jobs.html"
    saved.write_text("<!DOCTYPE html><p>saved</p>", encoding="utf-8")
    page.set_input_files("#inbox-file", str(saved))
    page.wait_for_selector("#s-inbox .up-row.good")
    assert "saved · read" in page.inner_text("#s-inbox .up-log")
    assert (world.local / "inbox" / "Jobs.html").exists()


def test_wrong_files_are_refused_before_sending(
    world: World, open_page: Any, tmp_path: Path
) -> None:
    world.status(STATUS)
    page = open_page()
    notes = tmp_path / "notes.txt"
    notes.write_text("hello", encoding="utf-8")
    fake = tmp_path / "fake.png"
    fake.write_bytes(b"GIF89a")
    page.set_input_files("#inbox-file", [str(notes), str(fake)])
    page.wait_for_selector("#s-inbox .up-row.error >> nth=1")
    log = page.inner_text("#s-inbox .up-log")
    assert "notes.txt" in log and "not a type the inbox takes" in log
    assert "fake.png" in log and "does not look like a png" in log
    assert not (world.local / "inbox" / "screenshots").exists()


def test_files_dropped_anywhere_go_to_the_inbox(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page("#people")
    page.evaluate(
        """() => {
          const dt = new DataTransfer();
          const bytes = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 0]);
          dt.items.add(new File([bytes], 'dropped.png', {type: 'image/png'}));
          const target = document.getElementById('views');
          for (const type of ['dragenter', 'dragover', 'drop'])
            target.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer: dt}));
        }"""
    )
    page.wait_for_selector("#s-inbox .up-row.good")
    assert page.evaluate("document.body.dataset.tab") == "status"
    assert (world.local / "inbox" / "screenshots" / "dropped.png").exists()


def test_enter_on_the_drop_zone_opens_the_file_picker(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    page.keyboard.press("j")
    page.keyboard.press("j")
    page.keyboard.press("ArrowDown")
    assert active(page) == "inbox-drop"
    with page.expect_file_chooser() as chooser:
        page.keyboard.press("Enter")
    assert chooser.value.is_multiple()


def test_status_needs_the_server(browser: Any, tmp_path: Path) -> None:
    index = write_demo2(tmp_path / "site")
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.goto(index.as_uri() + "#status")
    page.wait_for_selector("#panel-status .st-col")
    text = page.inner_text("#panel-status")
    assert "atlr serve" in text and "127.0.0.1:8765" in text
    assert page.locator("#inbox-file").count() == 0
    context.close()


# ---- the upgraded Deadlines page --------------------------------------------------------------


def verified_status() -> dict[str, Any]:
    from site_fixtures import ids

    known = ids()
    return {
        "version": 1,
        "deadlines": {
            "recommendation": "Row to the lighthouse first.",
            "aside": "The autumn regatta is over.",
            "verified": [
                {
                    "id": known["Summer Undergraduate Research in Quantum"],
                    "short": "SURQ",
                    "date": "2027-01-09",
                    "confirmed": False,
                    "mentor": "no",
                    "note": "Bring a lantern and two warm blankets",
                },
                {
                    "id": known["Commons Undergraduate Research Scholars"],
                    "short": "Commons",
                    "mentor": "yes",
                    "note": "Ask the harbor master",
                },
                {
                    "id": known["Data science clinic research assistant"],
                    "short": "DS clinic",
                    "date": "2027-02-20",
                    "mentor": "unknown",
                },
                {"id": "not-in-the-data", "short": "Robotics Club", "mentor": "unknown"},
            ],
        },
    }


def dl_rows(page: Any) -> list[str]:
    """The titles, without what follows one where its column gave way."""
    value: list[str] = page.evaluate(
        """() => [...document.querySelectorAll('#panel-deadlines tbody tr[data-nav] td.program')].map(
             (td) => (td.querySelector('.pt') || td).textContent)"""
    )
    return value


def test_verified_deadlines_are_pinned_with_mentor_and_notes(world: World, open_page: Any) -> None:
    world.status(verified_status())
    page = open_page("#deadlines", width=1528)  # at 1440 the notes give way (DESIGN 61)
    until(page, "document.querySelector('#panel-deadlines th[data-col=mentor]') !== null")
    # v20: the checked ones are picks among every dated open program, in date order
    rows_shown = dl_rows(page)
    assert [r for r in rows_shown if r in ("SURQ", "Commons", "DS clinic")] == [
        "SURQ",
        "Commons",
        "DS clinic",
    ]
    assert "Quantum hackathon" in rows_shown  # dated and open, though not checked
    heads = page.locator("#panel-deadlines th").all_inner_texts()
    assert "needs mentor" in " ".join(heads) and "notes" in heads
    first = page.locator("#panel-deadlines tbody tr[data-nav]").first
    assert first.locator("td.date").inner_text() == "Jan 9"  # no "?" suffix
    assert first.locator("td.left").inner_text() == "23d"
    assert first.locator("td.date .unc").count() == 1  # the one "~" marker instead
    assert first.locator("td.mentor").inner_text() == "no"
    assert first.locator("td.vnote").inner_text() == "Bring a lantern and two warm blankets"
    assert "sec-rec" in (first.get_attribute("class") or "")  # was the t1 tier class
    # the checked deadlines are Claude's picks (sec-rec rows); the caption is gone, a date
    # group header says when
    rows = page.locator("#panel-deadlines tbody tr")
    assert rows.nth(0).locator(".grp-name").inner_text() == "Next few weeks"
    assert page.locator("#panel-deadlines tr.sec-rec").count() == 3
    # D130: what folds is counted on a line of its own, not as "everything else in the list"
    folds = page.locator("#panel-deadlines tr.fold-row td.fold").all_inner_texts()
    assert [f.split(" · ")[0] for f in folds] == ["▸ 1 with no date announced", "▸ 1 passed"]
    rec = page.inner_text("#panel-deadlines .dl-rec")
    assert "Row to the lighthouse first." in rec and "The autumn regatta is over." in rec
    assert "Robotics Club" in rec  # named as not found in the data
    # P6 (DESIGN.md 38): the band names the next item that is yours or core; here nothing is
    # starred and nothing is tiered, so it names none (it used to name the table's first row)
    assert page.locator("#lens-strip .lead").count() == 0
    assert "SURQ" not in page.inner_text("#lens-strip")


def test_the_fold_opens_with_enter_and_search_shows_everything(
    world: World, open_page: Any
) -> None:
    world.status(verified_status())
    page = open_page("#deadlines")
    until(page, "document.querySelector('#panel-deadlines tr.fold-row') !== null")
    folded = dl_rows(page)  # v20: every dated open program; only the undated fold
    fold = page.locator("#panel-deadlines tr[data-key='fold:undated'] td.fold")
    fold.click()
    assert len(dl_rows(page)) > len(folded)
    assert fold.inner_text().startswith("▾")
    fold.click()
    assert dl_rows(page) == folded
    page.keyboard.press("/")
    page.keyboard.type("argonne")
    assert dl_rows(page) == ["Argonne summer internship"]
    assert page.locator("#panel-deadlines tr.fold-row").count() == 0


def test_the_panel_says_what_was_checked(world: World, open_page: Any) -> None:
    world.status(verified_status())
    page = open_page("#deadlines")
    until(page, "document.querySelector('#panel-deadlines th[data-col=mentor]') !== null")
    details(page)
    text = page.inner_text("#detail")
    assert "Checked" in text and "Bring a lantern and two warm blankets" in text
    assert "Summer Undergraduate Research in Quantum" in text  # the full title


def test_without_verified_deadlines_the_page_is_as_before(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page("#deadlines")
    page.wait_for_timeout(200)
    assert page.locator("#panel-deadlines tr.fold-row").count() == 0
    assert page.locator("#panel-deadlines th[data-col=vnote]").count() == 0
    assert page.locator("#panel-deadlines .dl-rec").count() == 0


def first_row(page: Any) -> Any:
    return page.locator("#panel-deadlines tbody tr[data-nav] td.program").first


def test_the_checked_block_has_a_group_header_and_the_panel_keeps_needs_mentor(
    world: World, open_page: Any
) -> None:
    world.status(verified_status())
    page = open_page("#deadlines", width=1440)
    until(page, "document.querySelector('#panel-deadlines th[data-col=mentor]') !== null")
    first = page.locator("#panel-deadlines tbody tr").first
    assert "grp" in (
        first.get_attribute("class") or ""
    )  # a date group, was a "Recommended" caption
    assert first.inner_text().strip().startswith("Next few weeks")
    assert "Recommended" not in page.inner_text("#panel-deadlines")
    assert first.get_attribute("data-nav") is None
    details(page)
    heads = page.locator("#panel-deadlines th").evaluate_all("ts => ts.map(t => t.dataset.col)")
    # DESIGN 61: with the panel open the copy column takes its place, and its words follow the title
    assert "mentor" not in heads
    assert "no mentor needed" in (first_row(page).text_content() or "")


def test_there_is_no_landing_bar_when_a_section_is_reached(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    until(page, "document.querySelector('#panel-status .st-sec') !== null")
    page.keyboard.press("j")
    until(page, "document.querySelector('.st-sec.landed') !== null")
    look = page.evaluate(
        """() => { const s = document.querySelector('.st-sec.landed');
          const b = getComputedStyle(s, '::before');
          return [getComputedStyle(s).borderRadius, b.content, b.width, b.backgroundColor,
                  parseFloat(b.height), s.getBoundingClientRect().height]; }"""
    )
    assert look[0] == "0px"
    assert look[1] == "none"  # one cursor, no bar: the landing bar is gone


def test_status_content_sits_beside_the_rail_at_every_width(world: World, open_page: Any) -> None:
    world.status(STATUS)
    for width in (1280, 1920):
        page = open_page(width=width)
        until(page, "document.querySelector('#panel-status .st-col') !== null")
        gap = page.evaluate(
            """() => document.querySelector('.st-col').getBoundingClientRect().left
              - document.querySelector('.rail').getBoundingClientRect().right"""
        )
        assert gap <= 40, (width, gap)


# ---- saved items that match nothing -----------------------------------------------------------


def test_orphaned_tracking_is_listed_on_status_and_can_be_forgotten(
    world: World, open_page: Any
) -> None:
    azra = ids()["Azra Lindqvist"]
    (world.local / "tracking.json").write_text(
        json.dumps(
            {
                "version": 2,
                "items": {
                    azra: {"star": True},
                    "feed0000000000aa": {
                        "level": "replied",
                        "dates": {"replied": "2026-12-17T18:00:00Z"},
                    },
                    "feed0000000000bb": {"level": "interested", "star": True},
                },
                "manual": [],
            }
        ),
        encoding="utf-8",
    )
    world.status(STATUS)
    page = open_page()
    # nothing is an old saved item until the server has answered with the tracking it holds
    page.wait_for_selector("#s-orphans")
    # P11: the sidebar counts what needs you now; old saved items fold to the page's end
    assert page.locator("#count-status").inner_text() == "3 to check"
    labels = page.locator("#panel-status .rail-item .rail-label").all_inner_texts()
    assert labels[-1] == "old saved items"
    sec = page.locator("#s-orphans")
    assert sec.inner_text().startswith("▸ 2 old saved items no longer match · Enter lists them")
    sec.locator("h2").click()
    page.wait_for_selector("#s-orphans .orphan")
    assert "email status ‘replied’" in sec.inner_text() and "feed0000000000bb" in sec.inner_text()
    sec.locator(".orphan-forget[data-id='feed0000000000aa']").click()
    until(
        page,
        "document.querySelector('#s-orphans h2').textContent.startsWith('▾ 1 old saved item ')",
    )
    until(page, "document.getElementById('count-status').textContent === '3 to check'")
    end = time.monotonic() + 5
    while time.monotonic() < end:
        saved = json.loads((world.local / "tracking.json").read_text())["items"]
        if "feed0000000000aa" not in saved:
            break
        page.wait_for_timeout(50)  # lets the page's save timer run (sync API)
    assert "feed0000000000aa" not in saved and "feed0000000000bb" in saved
    page.keyboard.press("Control+z")
    until(page, "document.querySelector('#s-orphans h2').textContent.startsWith('▾ 2 old saved')")


def test_no_orphans_no_section(world: World, open_page: Any) -> None:
    world.status(STATUS)
    page = open_page()
    assert page.locator("#s-orphans").count() == 0


def test_tracking_under_a_merged_program_id_follows_it_and_is_not_an_orphan(
    world: World, open_page: Any
) -> None:
    items = all_items()
    program = next(i for i in items if i.type.value != "lab")
    folded = [
        replace(i, merged_ids=("feed0000000000cc",)) if i.id == program.id else i for i in items
    ]
    out_dir = world.local.parent / "site"
    write_site(
        folded,
        coverage=demo_coverage(),
        failed=[],
        needs_check=[],
        warnings=[],
        out_dir=out_dir,
        now=NOW,
    )
    inject(out_dir, extras_for(), PROGRAM_EXTRAS)
    (world.local / "tracking.json").write_text(
        json.dumps({"version": 2, "items": {"feed0000000000cc": {"star": True}}, "manual": []}),
        encoding="utf-8",
    )
    world.status(STATUS)
    page = open_page()
    assert page.locator("#s-orphans").count() == 0
    until(
        page,
        "JSON.stringify(JSON.parse(localStorage.getItem('atelier.status.v2') || '{}'))"
        f".includes('{program.id}')",
    )


def test_forgotten_items_survive_a_reload_and_can_be_restored(world: World, open_page: Any) -> None:
    azra = ids()["Azra Lindqvist"]
    (world.local / "tracking.json").write_text(
        json.dumps(
            {
                "version": 2,
                "items": {azra: {"star": True}, "feed0000000000aa": {"level": "replied"}},
                "manual": [],
            }
        ),
        encoding="utf-8",
    )
    world.status(STATUS)
    page = open_page()
    page.locator("#s-orphans h2").click()  # P11: the old saved items are folded
    page.locator(".orphan-forget[data-id='feed0000000000aa']").click()
    page.wait_for_timeout(800)  # the page's save timer
    page.reload()
    page.wait_for_selector("#s-orphans .orphan")  # the open fold is remembered
    sec = page.locator("#s-orphans")
    assert "forgotten, restorable" in sec.inner_text()
    assert sec.locator(".orphan-restore[data-id='feed0000000000aa']").count() == 1
    assert sec.locator(".orphan-forget").count() == 0
    sec.locator(".orphan-restore").click()
    until(page, "document.querySelectorAll('#s-orphans .orphan-forget').length === 1")
    assert "forgotten, restorable" not in page.inner_text("#s-orphans")


def test_old_saved_items_show_once_the_server_answers_a_page_with_unsaved_changes(
    world: World, open_page: Any
) -> None:
    """Nothing is listed as an old saved item before the server's copy is read. With changes still
    to save the page keeps its own copy then, and never drew Status again: the old saved items
    stayed out of sight until something else redrew the page."""
    world.status(STATUS)
    page = open_page()
    state = {"version": 2, "items": {"feed0000000000aa": {"level": "replied"}}, "manual": []}
    page.evaluate(
        "([k, v]) => { localStorage.setItem(k, v); localStorage.setItem(k + '.dirty', '1'); }",
        ["atelier.status.v2", json.dumps(state)],
    )
    held: list[Any] = []
    page.route(
        "**/api/state", lambda r: held.append(r) if r.request.method == "GET" else r.continue_()
    )
    page.reload()
    page.wait_for_selector("#panel-status .st-col h2")  # Status is drawn, the answer is not in
    until(page, "document.querySelector('#s-needs') !== null")
    page.keyboard.press("j")
    at = page.evaluate("document.activeElement.dataset.key")
    assert at and held and page.locator("#s-orphans").count() == 0
    for route in held:
        route.continue_()
    page.wait_for_selector("#s-orphans")
    assert page.locator("#s-orphans").inner_text().startswith("▸ 1 old saved item no longer")
    assert page.evaluate("document.activeElement.dataset.key") == at  # the cursor stays put


def test_nothing_is_an_orphan_when_the_data_has_no_items(world: World, open_page: Any) -> None:
    out_dir = world.local.parent / "site"
    write_site(
        [],
        coverage=demo_coverage(),
        failed=[],
        needs_check=[],
        warnings=[],
        out_dir=out_dir,
        now=NOW,
    )
    (world.local / "tracking.json").write_text(
        json.dumps({"version": 2, "items": {"feed0000000000aa": {"star": True}}, "manual": []}),
        encoding="utf-8",
    )
    world.status(STATUS)
    page = open_page()
    page.wait_for_timeout(300)
    assert page.locator("#s-orphans").count() == 0
    assert page.locator("#count-status").inner_text() == "3 to check"


def test_sections_with_nothing_in_them_are_left_out(world: World, open_page: Any) -> None:
    world.status({**STATUS, "did": [], "weak": {"note": "", "items": []}, "setup": []})
    page = open_page()
    for empty in ("s-did", "s-weak", "s-setup"):
        assert page.locator(f"#{empty}").count() == 0
    assert page.locator("#s-needs").count() == 1 and page.locator("#s-details").count() == 1
    labels = page.locator("#panel-status .rail-item .rail-label").all_inner_texts()
    assert labels == ["needs you", "data", "add pages", "full details"]


@pytest.mark.parametrize("width", [1280, 1440])
def test_the_calendar_link_stays_inside_the_rail_and_the_cursor_row_has_no_rule(
    world: World, open_page: Any, width: int
) -> None:
    world.status(STATUS)
    page = open_page(width=width)
    box = page.evaluate(
        """() => { const r = document.querySelector('#panel-status .rail').getBoundingClientRect();
          const a = document.querySelector('#panel-status .rail-keys a');
          const q = document.createRange(); q.selectNodeContents(a);
          return {rail: r.right, link: Math.max(...[...q.getClientRects()].map((c) => c.right))}; }"""
    )
    assert box["link"] <= box["rail"] + 1, box
    page.keyboard.press("j")  # a keyboard move: the cursor row is focus-visible
    shadow = page.evaluate("getComputedStyle(document.activeElement).boxShadow")
    assert shadow == "none"


def test_the_cursor_on_a_heading_tints_the_row_and_fills_only_its_title(
    world: World, open_page: Any
) -> None:
    """The deep highlight is only on the place you are at, never on a whole row."""
    world.status(STATUS)
    page = open_page()
    until(page, "document.querySelector('#panel-status .st-sec .st-h') !== null")
    look = page.evaluate(
        """() => { const h = document.querySelector('#panel-status .st-sec .st-h');
          h.focus();
          const probe = (v) => { const d = document.createElement('div');
            d.style.background = 'var(' + v + ')'; document.body.appendChild(d);
            const c = getComputedStyle(d).backgroundColor; d.remove(); return c; };
          return [getComputedStyle(h).backgroundColor,
                  getComputedStyle(h.firstElementChild).backgroundColor,
                  probe('--cursor-row'), probe('--cursor-fill')]; }"""
    )
    row, title, faint, deep = look
    assert row == faint and row != deep
    assert title == deep


@pytest.mark.parametrize(("answer", "words"), [("no", "no mentor needed"), ("unknown", None)])
def test_a_hidden_mentor_column_says_the_checks_answer_after_the_title(
    world: World, open_page: Any, answer: str, words: str | None
) -> None:
    """P4 (DESIGN.md 36): with one checked program of eight, "needs mentor" is a sparse column;
    the check's "no" follows that program's title instead, and its "unknown" says nothing."""
    from site_fixtures import ids

    known = ids()
    quantum = "Summer Undergraduate Research in Quantum"
    world.status(
        {"version": 1, "deadlines": {"verified": [{"id": known[quantum], "mentor": answer}]}}
    )
    page = open_page("#deadlines")
    until(page, "document.querySelector('#panel-deadlines tr.fold-row td.fold') !== null")
    page.click("#panel-deadlines tr.fold-row td.fold")  # all eight programs on screen
    until(page, "document.querySelector('#panel-deadlines td.fold[aria-expanded=true]') !== null")
    assert page.locator("#panel-deadlines th[data-col=mentor]").count() == 0
    text = page.locator("#panel-deadlines td.program", has_text=quantum).first.inner_text()
    if words:
        assert words in text
    else:
        assert "mentor" not in text
