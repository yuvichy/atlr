"""Combined QA (DESIGN 50) on To do and Applications: a kit whose listing lost its date is still
one row, To do's cursor starts on the first thing due, and Applications' program names stay
whole with the panel open at 1440.

Headless Chromium; invented programs and kits only; every non-GET /api request is refused.
"""

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import COMMONS, CS_AWARD
from test_todo_apps_p12_browser import (
    ALONE_KIT,
    APPLYING,
    KIT,
    NEUROCOMP,
    NEUROCOMP_KIT,
    NEUROCOMP_KIT_TITLE,
    SKYWARD,
    SKYWARD_KIT,
    SKYWARD_KIT_TITLE,
    TWIN,
    TWIN_KIT,
    TWIN_KIT_TITLE,
    Page,
    ids,
)
from v6_helpers import launch, patch_items, press, write_v6

from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

HOST = "https://www.fake-skyward-camp.example/"
# a kit whose "Link:" line names the program's page, and no "Submit steps" (the real Skyward kit)
LINKED_KIT = """# {title}

## At a glance

- **Due:** {due}
- **Link:** {host}. The form is at https://forms.example.org/fake-form

## Check before submitting

- [ ] **Statement:** 500 words, your own
"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("cqa-todo") / "site"
    write_v6(out)

    def shape(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == TWIN:
                it.update(deadline="2026-12-21", deadline_kind="real", kit=TWIN_KIT + ".md")
            elif it["title"] == APPLYING:
                it.update(deadline="2026-12-21", deadline_kind="real")
            elif it["title"] == CS_AWARD:
                # the listing is now the program's next round: no date, a former id, its own page
                it.update(
                    title=SKYWARD,
                    deadline=None,
                    deadline_kind="none",
                    open_status="next_year",
                    former_ids=["0123456789abcdef"],
                    url=None,
                    apply_url=None,
                    source_urls=[HOST],
                )
            elif it["title"] == COMMONS:
                it.update(
                    title=NEUROCOMP, deadline=None, deadline_kind="none", kit=NEUROCOMP_KIT + ".md"
                )

    patch_items(out, shape)
    return out


def serve(site: Path, local: Path) -> Iterator[str]:
    kits = local / "applications"
    kits.mkdir(parents=True)
    for slug, title, due in (
        (TWIN_KIT, TWIN_KIT_TITLE, "2026-12-20T14:00-06:00"),
        (NEUROCOMP_KIT, NEUROCOMP_KIT_TITLE, "2026-12-17T23:59-12:00"),
        (ALONE_KIT, "Later fellowship", ""),
    ):
        line = f"- **Due:** {due}\n" if due else ""
        (kits / f"{slug}.md").write_text(
            KIT.format(title=title, slug=slug, note=slug[:10], due=line), encoding="utf-8"
        )
    (kits / f"{SKYWARD_KIT}.md").write_text(
        LINKED_KIT.format(title=SKYWARD_KIT_TITLE, due="2026-12-18T23:59-12:00", host=HOST),
        encoding="utf-8",
    )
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


@pytest.fixture(scope="module")
def served(site: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    yield from serve(site, tmp_path_factory.mktemp("cqa-local") / "local")


def test_a_kit_whose_listing_lost_its_date_is_still_its_listings_row(
    browser: Any, served: str
) -> None:
    """The live Skyward listing became "(future rounds)" with no date; the kit no longer paired
    (P12 only took a listing due on the kit's own day) and showed as Missed beside the submitted
    listing. The kit's Link line names the listing's page: that pairs them, with no date."""
    p = Page(browser, served)
    try:
        text = p.page.inner_text("#panel-todo")
        assert text.count("Skyward") == 1, text
        assert SKYWARD_KIT_TITLE not in text
        row = p.by_title("todo")[SKYWARD]
        assert row["group"] == "Done" and row["step"] == "submitted"
        assert p.page.locator(f"#panel-todo tr[data-key='kit:{SKYWARD_KIT}']").count() == 0
        press(p.page, "}")
        p.until("document.body.dataset.tab === 'applications'")
        fold = p.page.locator("#panel-applications tr[data-key='fold:missed'] td")
        if fold.count():
            fold.click()
            press(p.page, "Enter")
        hits = [r for r in p.rows("applications") if "Skyward" in r["title"]]
        assert [(r["group"], r["title"]) for r in hits] == [("Submitted · waiting", SKYWARD)]
        kit = p.page.inner_text(f"#panel-applications tr[data-key='{ids()[SKYWARD]}'] td.kit")
        assert kit.strip() == "kit"
        assert p.errors == []
    finally:
        p.close()


def test_to_do_starts_on_the_first_thing_due_when_the_kits_come_late(
    browser: Any, served: str
) -> None:
    """Before /api/kits answers, the first row is a listing; when the kits arrive the cursor
    followed that listing into its new place (a missed row), so Enter or x acted on it."""
    context = browser.new_context(
        viewport={"width": 1440, "height": 900},
        reduced_motion="reduce",
        color_scheme="light",
        timezone_id="America/Chicago",
    )
    from test_todo_apps_p12_browser import NOW, V2_KEY, guard, state

    def slow(route: Any) -> None:
        if "/api/kits" in route.request.url:
            import time

            time.sleep(1.2)
        guard(route)

    import json

    context.route("**/*", slow)
    # the kit due first has no listing row of its own until the kits come (its listing is not
    # starred), so the first row before them is a listing that stays a listing after them
    st = state()
    del st["items"][ids()[TWIN]]
    # no follow-up either: one that is due stands first, under "Due today" (D135)
    st["items"] = {k: v for k, v in st["items"].items() if v.get("level") != "emailed"}
    context.add_init_script(
        f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(st))});"
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.clock.set_fixed_time(NOW)
    try:
        page.goto(served + "#todo")
        page.wait_for_selector("#panel-todo tr[data-nav]")
        page.wait_for_selector(f"tr[data-key='kit:{ALONE_KIT}']", timeout=10000)
        page.wait_for_timeout(200)
        got = page.evaluate(
            """() => { const rows = Array.from(document.querySelectorAll('#panel-todo tr[data-nav]'));
                const cur = document.querySelector('#panel-todo tr.sel');
                return {first: rows[0] && rows[0].dataset.key, cur: cur && cur.dataset.key}; }"""
        )
        assert got["first"] == f"kit:{TWIN_KIT}"
        assert got["cur"] == got["first"], got
        assert errors == []
    finally:
        context.close()


CUT = """() => Array.from(document.querySelectorAll('#panel-applications td.program'))
  .filter((td) => td.scrollWidth > td.clientWidth + 1).map((td) => td.textContent.trim())"""
HEADS = """() => Array.from(document.querySelectorAll('#panel-applications th'))
  .map((th) => th.textContent.trim().split(' ')[0])"""


@pytest.mark.parametrize("width", [1280, 1440])
def test_applications_gives_since_away_before_a_program_name(
    browser: Any, served: str, width: int
) -> None:
    """With the panel open at 1440 four of eight names were cut while "since", empty on seven
    rows, kept its 80px (link went first). A mostly empty since goes first now, and link and
    since both give way while a name that would fit without them is cut."""
    p = Page(browser, served, "#applications", width=width)
    try:
        page = p.page
        key = ids()[NEUROCOMP]
        fold = page.locator("#panel-applications tr[data-key='fold:missed'] td")
        if fold.count():
            fold.click()
            press(page, "Enter")
        page.locator(f'#panel-applications tr[data-key="{key}"] td.program').click()
        press(page, "Enter")
        p.until("document.querySelector('#detail').innerText.includes('Your kit')")
        heads = page.evaluate(HEADS)
        assert "since" not in heads, heads
        if width == 1440:  # at 1280 the panel leaves too little (DESIGN 44 accepts the cut)
            cut = page.evaluate(CUT)
            assert NEUROCOMP not in cut and TWIN not in cut, cut
        assert p.errors == []
    finally:
        p.close()


def test_tab_reaches_due_soon_without_switching_the_page(browser: Any, served: str) -> None:
    """From Applications the only keyboard path to Due soon was ↓ through every page (each one
    opened on the way). Due soon is its own Tab region now: sidebar → Due soon → toolbar."""
    p = Page(browser, served, "#applications")
    try:
        page = p.page
        page.wait_for_selector("#due-list .due-row")
        page.locator("#panel-applications td.program").first.click()
        press(page, "Escape", "Escape")  # the details the click opened (D080), then the sidebar
        assert page.evaluate("() => document.activeElement.closest('#tabs') !== null")
        press(page, "Tab")
        got = page.evaluate(
            "() => [document.activeElement.classList.contains('due-row'), location.hash]"
        )
        assert got == [True, "#applications"], got
        press(page, "Tab")
        assert page.evaluate("() => document.activeElement.closest('.top') !== null")
        press(page, "Shift+Tab")
        assert page.evaluate("() => document.activeElement.classList.contains('due-row')")
        assert p.errors == []
    finally:
        p.close()


def test_enter_on_a_done_row_with_a_kit_opens_the_kit(browser: Any, served: str) -> None:
    """Re-QA: Enter on To do's Done row "Skyward" went to Opportunities with the cursor on the
    first row (the program sat in a folded group), while Northlight's row opened its kit. A Done
    row whose program has a kit opens the kit; Esc comes back to the row."""
    p = Page(browser, served)
    try:
        key = ids()[SKYWARD]
        p.page.locator(f"#panel-todo tr[data-key='{key}'] td.program").click()
        press(p.page, "Enter")
        p.until("document.querySelector('#panel-todo .kit-sec') !== null")
        assert p.page.evaluate("document.body.dataset.tab") == "todo"
        assert "At a glance" in p.page.inner_text("#panel-todo")
        press(p.page, "Escape")
        p.until(f"(document.querySelector('#panel-todo tr.sel') || {{}}).dataset?.key === '{key}'")
        assert p.errors == []
    finally:
        p.close()
