"""The public demo page in a browser (``scripts/demo_site.py``, DESIGN 69): it needs no server and asks
nobody for anything, never goes out of date, keeps a visitor's marks in their own browser, and on a
phone it is laid out for one. Headless Chromium on the folder as it is built."""

import functools
import http.server
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import CLOCK, launch, press

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import demo_site

from atelier.server import TrackingStore, make_server
from atelier.site import STATIC_DIR, STATIC_FILES

pytestmark = pytest.mark.browser

DAY = CLOCK.date()  # the day the page is built
PAGES = ("research", "starred", "email", "todo", "applications", "deadlines", "funded", "settings")
LIST = ".panel:not([hidden]) tr[data-nav]:not(.starred-copy, .fold-row, .grp)"
LAB = "tr.labrow:not(.starred-copy)"
PHONES = (360, 390, 430)
# words of a page that misses its server, or that names who helped to write it
NEVER = ("127.0.0.1", "local server", "atlr serve", "refresh failed", "not saved", "unreadable", "Claude")  # fmt: skip


@dataclass
class Visit:
    page: Any
    requests: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    popups: list[str] = field(default_factory=list)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The folder behind a plain file server on this machine: the one place where the page would ask
    a local program for its marks, if its data did not say that it is the demo."""
    folder = tmp_path_factory.mktemp("demo") / "site"
    demo_site.build(folder, DAY)

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            pass

    serve = functools.partial(Quiet, directory=str(folder))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve) as srv:
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        yield f"http://127.0.0.1:{srv.server_address[1]}/"
        srv.shutdown()


@pytest.fixture
def visit(browser: Any, url: str) -> Iterator[Any]:
    """Opens the page as a new visitor: at a size, on a phone or not, at a time."""
    contexts = []

    def go(
        width: int = 1440, height: int = 900, clock: datetime = CLOCK, phone: bool = False
    ) -> Visit:
        ctx = browser.new_context(
            viewport={"width": width, "height": height},
            has_touch=phone,
            is_mobile=phone,
            reduced_motion="reduce",
            timezone_id="America/Chicago",
        )
        contexts.append(ctx)
        page = ctx.new_page()
        seen = Visit(page)
        ctx.on("request", lambda r: seen.requests.append(r.url))
        page.on("popup", lambda p: seen.popups.append(p.url))
        page.on("pageerror", lambda e: seen.errors.append(str(e)))
        page.on("console", lambda m: seen.errors.append(m.text) if m.type == "error" else None)
        page.clock.set_fixed_time(clock)
        page.goto(url)
        page.wait_for_selector(LIST)
        return seen

    yield go
    for ctx in contexts:
        ctx.close()


def show(page: Any, name: str) -> None:
    page.evaluate("(h) => { location.hash = h; }", name)
    page.wait_for_timeout(150)


def titles(page: Any) -> list[str]:
    found: list[str] = page.evaluate(
        """(s) => Array.from(document.querySelectorAll(s), (tr) =>
             (tr.querySelector('.pt') || tr.querySelector('td.name, td.program')).textContent.replace(/^[▸▾]/, ''))""",
        LIST,
    )
    return found


# ---- anywhere ---------------------------------------------------------------------------------


def test_every_page_works_without_a_server(visit: Any, url: str) -> None:
    v = visit()
    for name in PAGES:
        show(v.page, name)
        assert v.page.locator(".panel:not([hidden])").inner_text().strip(), name
        text = v.page.evaluate("document.body.innerText")
        assert not [w for w in NEVER if w.lower() in text.lower()], name
    press(v.page, "?")
    assert "Claude" not in v.page.locator("#help").inner_text()
    assert v.errors == []
    assert len(v.requests) == len(demo_site.FILES)  # each file once, and nothing else
    assert all(r.startswith(url) and "/api" not in r for r in v.requests)


def test_it_says_what_it_is_and_where_its_source_is(visit: Any) -> None:
    for width, where in ((1440, ".demo-note"), (1024, ".demo-about"), (390, ".demo-about")):
        page = visit(width, 844).page
        assert page.locator(":is(.demo-note, .demo-about):visible").count() == 1
        assert "a university" in page.locator(where).inner_text() or width < 1180
        link = page.locator(f"{where} a")
        assert link.is_visible() and link.get_attribute("href") == "https://github.com/yuvichy/atlr"


def test_the_two_pages_of_the_local_program_are_not_offered(visit: Any) -> None:
    page = visit().page
    shown = page.locator("#tabs .tab:visible .tab-name").all_text_contents()
    assert shown == ["Research", "To do", "Opportunities", "Settings"]
    page.click("#jump-open")
    page.keyboard.type("status")
    assert "Status" not in page.locator("#jump-list .jump-name").all_text_contents()
    for name in ("status", "you"):  # nor by their address
        show(page, name)
        assert where(page)[0] == "people"


def test_a_visitor_who_comes_back_finds_no_old_marks(browser: Any, url: str) -> None:
    ctx = browser.new_context(timezone_id="America/Chicago")
    page = ctx.new_page()
    page.clock.set_fixed_time(CLOCK)
    page.goto(url)
    page.wait_for_selector(LIST)
    page.clock.set_fixed_time(CLOCK + timedelta(days=91))
    page.reload()
    page.wait_for_selector(LIST)
    show(page, "todo")
    assert "issed" not in page.locator("#panel-todo").inner_text()
    page.locator("#panel-todo tr", has_text="Print the poster").locator("td.check").click()
    page.wait_for_timeout(400)
    page.reload()  # from the first own mark on, they are the visitor's and stay as they are
    page.wait_for_selector(LIST)
    show(page, "todo")
    assert "Print the poster" in page.locator("#panel-todo .done-row").all_inner_texts()[0]
    ctx.close()


def test_a_lab_says_nothing_of_what_nobody_collected(visit: Any) -> None:
    page = visit().page
    for n in range(3):
        page.locator(f"{LAB} td.research").nth(n).click()
        assert "Not collected" not in page.locator("#detail").inner_text()


def test_the_page_is_never_out_of_date(visit: Any) -> None:
    first = visit()
    show(first.page, "deadlines")
    later = visit(clock=CLOCK + timedelta(days=364))
    show(later.page, "deadlines")
    counts = (
        "Array.from(document.querySelectorAll('#panel-deadlines td.left'), (td) => td.textContent)"
    )
    assert later.page.evaluate(counts) == first.page.evaluate(counts)
    assert "1d" in later.page.evaluate(counts) and "passed" not in later.page.evaluate(counts)
    assert later.page.locator("#updated").inner_text().startswith("updated today")
    assert later.page.locator("#panel-deadlines tr.grp-passed").count() == 0


def test_an_invented_address_opens_nothing_and_says_so(visit: Any) -> None:
    v = visit()
    v.page.locator(f"{LAB} td.links a").first.click()
    assert "invented" in v.page.locator("#msg").inner_text()
    v.page.locator(f"{LAB} td.links a").first.click(button="middle")
    press(v.page, "l", "ControlOrMeta+Enter")  # by a key too
    assert "invented" in v.page.locator("#msg").inner_text()
    v.page.wait_for_timeout(300)
    assert len(v.page.context.pages) == 1
    assert v.popups == [] and len(v.requests) == len(demo_site.FILES)


# ---- on a laptop ------------------------------------------------------------------------------


def test_a_lab_opens_with_its_details(visit: Any) -> None:
    page = visit().page
    lab = page.locator(LAB, has_text="Lantern Language Lab")
    lab.locator("td.research").click()
    text = page.locator("#detail").inner_text()
    assert "Lantern Language Lab" in text and "Why it fits" in text and "Wren Halloway" in text
    lab.locator("td.name").click()
    assert "Tamsin Orrell member" in page.locator(".lab-child td.name").all_inner_texts()


def test_worth_it_hides_a_third_and_says_why(visit: Any) -> None:
    page = visit().page
    show(page, "deadlines")
    worth = titles(page)
    assert "Pocket App Jam" not in worth and len(worth) == 25
    assert "14 not worth it by your rules" in page.locator("#panel-deadlines").inner_text()
    page.click("#worth")
    page.locator("#menu .opt", has_text="everything").click()
    assert "Pocket App Jam" in titles(page) and len(titles(page)) == 41


def test_the_search_finds_a_lab(visit: Any) -> None:
    page = visit().page
    page.click("#search")
    page.keyboard.type("diamond")
    page.wait_for_timeout(300)
    assert "Sable Quantum Devices Group" in titles(page)
    assert "Lantern Language Lab" not in titles(page)


def test_marks_stay_in_the_visitors_own_browser(visit: Any) -> None:
    page = visit().page
    row = page.locator(LAB, has_text="Footnote Group")
    row.locator("td.star").click()
    press(page, "Alt+Shift+ArrowUp", "n")
    page.keyboard.type("Ask about the library.")
    press(page, "Enter")
    page.wait_for_timeout(500)
    order = titles(page)
    assert order.index("Footnote Group") < order.index("Plumb Line Reasoning Lab")
    page.reload()
    page.wait_for_selector(LIST)
    assert titles(page) == order
    assert row.locator("td.star").inner_text() == "x"
    row.locator("td.research").click()
    assert "Ask about the library." in page.locator("#detail").inner_text()
    other = visit().page
    assert other.locator(LAB, has_text="Footnote Group").locator("td.star").inner_text() == ""


def where(page: Any) -> tuple[str, bool]:
    """The page that is shown, and whether details are open on it."""
    page.wait_for_timeout(120)
    name = page.locator("#panel-" + page.evaluate("document.body.dataset.tab")).get_attribute("id")
    return name.removeprefix("panel-"), page.locator("#detail").is_visible()


def test_the_browsers_back_button_stays_on_the_site(visit: Any, url: str) -> None:
    v = visit()
    page = v.page
    press(page, "3")
    assert where(page) == ("deadlines", False)
    page.locator("#panel-deadlines td.program").first.click()
    press(page, "j")  # the next row, in the same details: no step of its own
    assert where(page) == ("deadlines", True)
    press(page, "2")
    assert where(page) == ("todo", False)
    page.go_back()
    assert where(page) == ("deadlines", False)
    page.go_back()
    assert where(page) == ("people", False)
    page.go_forward()
    assert where(page) == ("deadlines", False)
    page.go_back()
    assert where(page) == ("people", False)
    assert page.url == url + "#research" and v.errors == []


def test_back_closes_the_details_and_skips_what_is_closed_already(visit: Any) -> None:
    page = visit().page
    press(page, "3")
    page.locator("#panel-deadlines td.program").first.click()
    assert where(page) == ("deadlines", True)
    page.go_back()
    assert where(page) == ("deadlines", False)
    page.locator("#panel-deadlines td.program").first.click()
    press(page, "Escape")
    assert where(page) == ("deadlines", False)
    page.evaluate("history.back()")  # the details were closed by hand: this is the page before
    assert where(page) == ("people", False)


def test_forward_to_closed_details_stays_on_the_page(visit: Any, url: str) -> None:
    """The visitor's browser had the page they came from one step before ours, and forward led there."""
    v = visit()
    page = v.page
    page.locator("#panel-people tr.labrow td.research").first.click()
    assert where(page) == ("people", True)
    page.go_back()
    assert where(page) == ("people", False)
    for _ in range(2):
        page.evaluate("history.forward()")
        page.wait_for_timeout(150)
        assert where(page) == ("people", False) and page.url == url + "#research"
    press(page, "3")
    assert where(page) == ("deadlines", False)
    page.go_back()
    assert where(page) == ("people", False) and v.errors == []


def test_an_application_shows_its_questions_limits_and_overlaps(visit: Any, url: str) -> None:
    v = visit()
    page = v.page
    show(page, "todo")
    page.locator("#panel-todo tr", has_text="Neuroscience Summer").locator("td.program").click()
    kit = page.locator(".kit-view").inner_text()
    assert "Which lab would you like to join, and why that one? (max 250 words)" in kit
    assert "Lakeshore Winter Travel Grant asks this too" in kit
    page.go_back()
    assert where(page) == ("todo", False) and page.locator(".kit-view").count() == 0
    show(page, "applications")
    for name in ("Neuroscience Summer", "Lakeshore Winter"):
        page.locator("#panel-applications tr", has_text=name).locator("td.program").click()
        text = page.locator("#detail").inner_text()
        assert "Questions" in text and "words)" in text and "local/" not in text
    show(page, "deadlines")
    for name in ("Neuroscience Summer", "Lakeshore Winter"):
        page.locator("#panel-deadlines tr", has_text=name).locator("td.program").first.click()
        page.locator("#detail .kit-need", has_text="The answer on what broke").wait_for()
    assert v.errors == [] and all("/api" not in r for r in v.requests)


def test_nothing_is_offered_that_leads_nowhere(visit: Any) -> None:
    page = visit().page
    show(page, "deadlines")
    assert not page.locator("#talks").is_visible()
    copies = page.locator("#panel-deadlines td.docs .cell-link:visible")
    assert copies.count() >= 10 and "–" not in "".join(copies.all_inner_texts())
    page.wait_for_function("document.querySelectorAll('#panel-deadlines td.docs').length > 0")
    shown = page.evaluate(
        """Array.from(document.querySelectorAll('#panel-deadlines td.docs'))
             .filter((td) => getComputedStyle(td.firstChild).visibility === 'visible').map((td) => td.textContent)"""
    )
    assert shown and all(text.endswith(" q") for text in shown)


# ---- on a phone -------------------------------------------------------------------------------

BAR, NAV = ".ph-bar button", ".ph-nav button"


def tap(page: Any, selector: str, text: str | None = None) -> None:
    found = page.locator(selector)
    if text:
        found = found.filter(has=page.get_by_text(text, exact=True))
    found.first.tap()
    page.wait_for_timeout(80)


def fits(page: Any) -> None:
    """Nothing is wider than the screen, so there is nothing to push sideways."""
    wide = page.evaluate(
        """() => Array.from(document.querySelectorAll('body *')).filter((n) => {
             const r = n.getBoundingClientRect();
             return r.width && r.height && (r.right > innerWidth + 1 || r.left < -1) && !n.closest('.sr-only, .d-parts');
           }).map((n) => n.tagName + '.' + n.className + ' ' + n.textContent.slice(0, 40))"""
    )
    assert wide == []
    assert page.evaluate(
        "[document.scrollingElement, document.querySelector('#views'), document.querySelector('#detail')]"
        ".every((n) => n.scrollWidth <= n.clientWidth)"
    )


@pytest.mark.parametrize("width", PHONES)
def test_a_phone_reads_the_labs(visit: Any, width: int) -> None:
    v = visit(width, 844, phone=True)
    page = v.page
    assert page.locator(".ph-nav").inner_text().split("\n") == [
        "Research",
        "Opportunities",
        "To do",
        "Search",
    ]
    assert demo_site.ABOUT in page.locator("#views").inner_text()
    fits(page)
    page.locator(LAB, has_text="Lantern Language Lab").locator("td.name").tap()  # folds it open
    assert "Tamsin Orrell" in page.locator(".lab-child td.name").all_inner_texts()
    fits(page)
    page.evaluate("document.querySelector('#views').scrollTop = 400")
    row = page.locator(LAB, has_text="Footnote Group")
    before = row.bounding_box()["y"]
    row.locator("td.research").tap()  # its words open the details
    detail = page.locator("#detail")
    assert "Every sentence a model writes should point to a page" in detail.inner_text()
    assert detail.bounding_box()["width"] == width
    fits(page)
    tap(page, BAR, "star")
    assert page.locator(BAR).last.inner_text() == "starred"
    tap(page, BAR, "← back")
    assert not detail.is_visible()
    assert row.bounding_box()["y"] == pytest.approx(
        before, abs=1
    )  # though a starred row is new above it
    assert v.errors == []


@pytest.mark.parametrize("width", PHONES)
def test_a_phone_flips_worth_it(visit: Any, width: int) -> None:
    v = visit(width, 844, phone=True)
    page = v.page
    tap(page, NAV, "Opportunities")
    assert page.locator(BAR + "[aria-pressed=true]").all_inner_texts() == ["worth it"]
    assert "Pocket App Jam" not in titles(page)
    fits(page)
    tap(page, BAR, "everything")
    assert "Pocket App Jam" in titles(page)
    row = page.locator(LIST, has_text="Lakeshore Winter Travel Grant")
    assert row.get_attribute("data-ln") == "Pays the whole trip to one winter conference"
    assert row.get_attribute("data-fx") == "Dec 18 · travel grant · working · trip paid"
    row.tap()
    assert "Worth it: paid trip to Lisbon" in page.locator("#detail").inner_text()
    fits(page)
    page.go_back()  # the phone's own back
    assert not page.locator("#detail").is_visible()
    tap(page, BAR, "worth it")
    assert "Pocket App Jam" not in titles(page)
    assert v.errors == []


@pytest.mark.parametrize("width", PHONES)
def test_a_phone_searches(visit: Any, width: int) -> None:
    v = visit(width, 844, phone=True)
    page = v.page
    tap(page, NAV, "Search")
    page.keyboard.type("tar")
    page.wait_for_timeout(100)
    assert page.locator(".ph-g b").all_inner_texts() == ["Labs", "Programs", "People"]
    assert page.locator(".jump-name").first.inner_text() == "Tarn Sleep Lab"
    fits(page)
    tap(page, ".jump-opt", "Tarn Sleep Lab")
    assert "The brain repeats the day at night" in page.locator("#detail").inner_text()
    tap(page, BAR, "← back")
    assert page.locator("#jump-input").input_value() == "tar"
    tap(page, NAV, "Research")
    assert not page.locator("#jump").is_visible()
    assert v.errors == []


def test_a_phone_filters_and_reads_on(visit: Any) -> None:
    page = visit(390, 844, phone=True).page
    tap(page, BAR, "filter")
    fits(page)
    tap(page, ".ph-opts button", "Physics and astronomy")
    tap(page, ".ph-do")
    assert "Cold Dark Group" in titles(page) and "Footnote Group" not in titles(page)
    assert page.locator(BAR, has_text="filter").get_attribute("aria-pressed") == "true"
    tap(page, f"{LAB} td.research")
    tap(page, ".ph-next")
    assert page.locator("#detail .d-title").inner_text() == titles(page)[1]
    tap(page, NAV, "Opportunities")
    assert not page.locator("#detail").is_visible()
    tap(page, BAR, "filter")
    tap(page, ".ph-opts button", "travel, a stipend or housing")
    tap(page, ".ph-do")
    show(page, "funded")
    kept = titles(page)
    assert (
        "Shuttle Poster Travel Award" in kept and "Prairie First-Year Research Program" not in kept
    )
    assert page.locator(BAR, has_text="filter").get_attribute("aria-pressed") == "true"


def test_back_on_a_phone(visit: Any, url: str) -> None:
    v = visit(390, 844, phone=True)
    page = v.page
    tap(page, NAV, "Opportunities")
    tap(page, NAV, "To do")
    page.go_back()
    assert where(page) == ("deadlines", False)
    tap(page, BAR, "filter")
    tap(page, ".ph-opts button", "travel, a stipend or housing")
    page.go_back()  # the filters close, and what was chosen holds
    assert not page.locator(".ph-sheet").is_visible() and page.url.endswith("#funded")
    page.go_back()
    assert page.url.endswith("#deadlines")
    page.go_back()
    assert where(page) == ("people", False)
    tap(page, NAV, "Search")
    page.keyboard.type("quill")
    tap(page, ".jump-opt", "Quill and Compass Essay Prize")
    assert where(page) == ("deadlines", True)
    page.go_back()
    assert page.locator("#jump-input").input_value() == "quill"
    page.go_back()
    assert not page.locator("#jump").is_visible() and where(page) == ("people", False)
    tap(page, NAV, "Search")
    tap(page, NAV, "To do")
    page.go_back()
    assert where(page) == ("people", False) and page.url.startswith(url)
    assert v.errors == []


def test_a_phone_keeps_a_to_do(visit: Any) -> None:
    page = visit(390, 844, phone=True).page
    tap(page, NAV, "To do")
    tap(page, BAR, "add")
    page.keyboard.type("Call the lab")
    page.locator("#entry-due").tap()
    page.keyboard.type("in 3 days")
    fits(page)
    tap(page, "#entry button[type=submit]")
    row = page.locator("#panel-todo tr.drow", has_text="Call the lab")
    assert row.locator("td.left").get_attribute("data-left") == "3 days"
    row.locator("td.check").tap()
    page.wait_for_timeout(100)
    assert not row.is_visible()
    tap(page, BAR, "done")
    assert row.is_visible()
    fits(page)


def test_a_phone_reads_an_application(visit: Any) -> None:
    page = visit(390, 844, phone=True).page
    tap(page, NAV, "To do")
    page.locator("#panel-todo tr", has_text="Neuroscience Summer").tap()
    assert "one week and one instrument? (max 150 words)" in page.locator(".kit-view").inner_text()
    fits(page)
    tap(page, BAR, "← back")
    assert page.locator(".kit-view").count() == 0
    assert page.locator(BAR + "[aria-pressed=true]").all_inner_texts() == ["to do"]


@pytest.mark.parametrize("title", ["Follow up with Junia Straker", "Fenwick Summer Scholarship"])
def test_a_phone_comes_back_from_a_to_do(visit: Any, title: str) -> None:
    for leave in ("bar", "browser"):
        page = visit(390, 844, phone=True).page
        tap(page, NAV, "To do")
        page.locator("#panel-todo tr", has_text=title).tap()
        page.wait_for_timeout(120)
        assert page.locator("#detail").is_visible()
        if leave == "bar":
            tap(page, BAR, "← back")
        else:
            page.go_back()
        assert where(page) == ("todo", False), leave
        page.go_back()
        assert where(page) == ("people", False), leave


def test_the_search_counts_the_days_as_the_list_does(browser: Any, url: str) -> None:
    for zone in ("America/Chicago", "America/New_York", "Asia/Tokyo"):
        ctx = browser.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, timezone_id=zone
        )
        page = ctx.new_page()
        page.clock.set_fixed_time(CLOCK)
        page.goto(url)
        page.wait_for_selector(LIST)
        tap(page, NAV, "Opportunities")
        tap(page, BAR, "everything")
        for name in (
            "Tarwyk Undergraduate Robotics Award",
            "Lakeshore Winter Travel Grant",
            "Pocket App Jam",
        ):
            listed = page.locator(LIST, has_text=name).locator("td.left").get_attribute("data-left")
            tap(page, NAV, "Search")
            page.keyboard.type(name)
            found = page.locator(".jump-opt", has_text=name)
            page.wait_for_timeout(80)
            assert found.first.get_attribute("data-right") == listed, (zone, name)
            tap(page, NAV, "Opportunities")
        ctx.close()


def test_what_is_tapped_is_large_enough(visit: Any) -> None:
    page = visit(390, 844, phone=True).page
    for name in ("Research", "Opportunities", "To do"):
        tap(page, NAV, name)
        small = page.evaluate(
            """() => Array.from(document.querySelectorAll('.ph-bar button, .ph-nav button, .panel:not([hidden]) tr[data-nav]:not(.grp)'))
                 .filter((n) => n.getClientRects().length && n.getBoundingClientRect().height < 44).map((n) => n.textContent)"""
        )
        assert small == [], name


def test_a_phone_on_its_side_and_a_wide_window(visit: Any) -> None:
    aside = visit(844, 390, phone=True).page
    assert aside.locator(".ph-nav").is_visible()
    fits(aside)
    wide = visit(1024, 768).page  # from 1001px on the table has room for its columns
    assert visit(1000, 768).page.locator(".ph-nav").is_visible()
    assert not wide.locator(".ph-nav").is_visible() and wide.locator("#pages").is_visible()
    assert "Everything here is invented" in wide.locator(".demo-about").inner_text()


# ---- the user's own page ----------------------------------------------------------------------


def test_the_local_site_has_no_phone_layout(tmp_path: Path) -> None:
    import urllib.error
    import urllib.request

    assert not set(demo_site.ADDED) & {*STATIC_FILES, *(p.name for p in STATIC_DIR.iterdir())}
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "phone" not in html and "demo" not in html
    srv = make_server(
        STATIC_DIR, TrackingStore(tmp_path / "t.json", backups=tmp_path / "b"), port=0
    )
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    try:
        assert urllib.request.urlopen(base + "style.css").status == 200
        for name in demo_site.ADDED:
            with pytest.raises(urllib.error.HTTPError, match="404"):
                urllib.request.urlopen(base + name)
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_header_fits_after_a_resize_with_the_details_open(visit: Any) -> None:
    """The words over a list are chosen for its width, also when its columns change with it: the
    count kept its long form, and the last button stood outside the window."""
    page = visit(1280).page
    show(page, "email")
    page.locator("#panel-email tr[data-nav] td.research").first.click()
    page.wait_for_selector("#detail:not([hidden])")
    for width, long in ((1024, False), (1280, True), (1024, False)):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(400)
        press(page, "Escape")
        page.wait_for_timeout(400)
        count = page.locator("#tb-count").inner_text()
        assert ("waiting" in count) == long, (width, count)
        assert (
            page.evaluate("document.querySelector('#more').getBoundingClientRect().right") <= width
        )
        page.locator("#panel-email tr[data-nav] td.research").first.click()
        page.wait_for_selector("#detail:not([hidden])")


def test_a_wider_mono_cuts_no_status_and_no_length(browser: Any, url: str) -> None:
    """The Mac app draws SF Mono, 8.04px a character; Menlo has 7.83. Any mono drawn as wide will do."""
    faces = "local(Menlo-Regular),local('DejaVu Sans Mono'),local('Liberation Mono')"
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True)
    try:
        page = ctx.new_page()
        page.goto(url)
        page.add_style_tag(content=f"@font-face{{font-family:Wide;src:{faces}}}")
        width = """(face) => document.fonts.load('13px ' + face).then(() => {
          const c = document.createElement('canvas').getContext('2d');
          c.font = '13px ' + face;
          return c.measureText('0'.repeat(100)).width; })"""
        size = f"{80400 / page.evaluate(width, 'Wide'):.3f}%"
        page.add_style_tag(
            content=f"@font-face{{font-family:Wider;src:{faces};size-adjust:{size}}}:root{{--mono:Wider}}"
        )
        # Linux rounds each character to whole pixels: 8, still wider than Menlo's 7.83
        assert 799 <= page.evaluate(width, "Wider") <= 805
        cut = """(cells) => [...document.querySelectorAll(cells)].filter((c) => c.getClientRects().length)
          .map((c) => {
            const s = getComputedStyle(c), words = document.createRange();
            words.selectNodeContents(c);
            const room = c.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
            return [c.textContent, words.getBoundingClientRect().width > room]; })"""
        for key, cells, one in (
            ("1", ".panel:not([hidden]) td.status", "✓ replied 2d"),
            ("3", ".panel:not([hidden]) th", "length"),
        ):
            press(page, key)
            for wide in (1520, 1512):  # the columns are worked out again
                page.set_viewport_size({"width": wide, "height": 900})
                page.wait_for_timeout(300)
            found = page.evaluate(cut, cells)
            assert [one, False] in found
            assert [text for text, is_cut in found if is_cut] == []
        # the longest hour a deadline can have: "10:00 …" does not say whether it is morning or evening
        hours = ".panel:not([hidden]) td.date:has(.dt-hour)"
        page.locator(f"{hours} .dt-hour").first.evaluate("(h) => { h.textContent = ', 12:59 PM'; }")
        assert page.evaluate(cut, hours)[0] == [page.locator(hours).first.text_content(), False]
    finally:
        ctx.close()
