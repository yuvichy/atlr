"""P12 (DESIGN.md 44): To do and Applications say one name, one date form and one red.

Repeated information does not help, and DESIGN 12: "a kit and its listing are one
row". The audit found one program under three titles, one deadline written three ways ("Sat,
Dec 26 · 10:00 PM EST | in 5 days", "Dec 26 · in 5 days", "4d"), red at three thresholds (To do:
today, Applications: within 7 days, the sidebar: within a day), one course three times on To do
(the sidebar, the "Next 7 days" strip, the "This week" group) and a workshop on To do twice (a
missed kit and a submitted listing its slug matcher did not pair).

The checklist this file encodes:
- To do's main column names no program twice; the strip keeps only its events line.
- The 7-day group is "Closing this week", the name Opportunities and the sidebar use.
- A kit whose listing was submitted is one row on To do (Done, "submitted") and on Applications.
- A kit's row is called by its program's name on To do, Applications, Opportunities and the
  sidebar; the kit's own title is the Applications panel's "Your kit:" line.
- Cells: "Dec 26" (", 10:00 PM" when the hour is known), never a weekday or a time zone; the
  countdown is "today / 1d / 5d / 2d ago".
- Red on a deadline at 3 days or less, the same on every page (D171, D174; it was within a day).

Headless Chromium with its sandbox on; the kits are served by the real local server; every
non-GET /api request is refused; the clock is pinned to Sat 19 Dec 2026, 18:00 in Chicago.
"""

import json
import re
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import COMMONS, CS_AWARD, NEURO_FELLOWSHIP, SUMMER
from v6_helpers import (
    CLIPBOARD_STUB,
    FIRST_YEARS,
    URGENT,
    URGENT_UNCONFIRMED,
    answer_locally,
    ids_of,
    iso_days_ago,
    launch,
    patch_items,
    press,
    v6_items,
    v6_state,
    write_v6,
)

from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

NOW = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)  # 18:00 in Chicago on Sat 19 Dec
V2_KEY = "atelier.status.v2"

# A listing and its kit under two titles ("Northlight Kite Safety course" listed,
# "Northlight Impact: Kite Safety course" in the kit). Due tomorrow 2 PM: within a day.
TWIN = NEURO_FELLOWSHIP
TWIN_KIT = "2026-12-20-neuroscience-summer"
TWIN_KIT_TITLE = "Neuro Institute: summer fellowship kit"
# Skyward: a kit nothing names whose slug has a word the listing lacks ("intensive"), and the
# listing marked submitted. Both closed the day before the clock.
SKYWARD = "Skyward workshop for student newsletter editors (future rounds)"
SKYWARD_KIT = "2026-12-18-skyward-intensive-workshop"
SKYWARD_KIT_TITLE = "Skyward: Intensive Workshop"
# Neurocomp: a listing with no deadline of its own whose kit states one (passed).
NEUROCOMP = "Neurocomp 2027 first-timer travel grant"
NEUROCOMP_KIT = "2026-12-17-neurocomp-first-timer"
NEUROCOMP_KIT_TITLE = "Neurocomp 2027 First-Timers Travel Grant"
ALONE_KIT = "2027-01-10-later-fellowship"  # a kit with no listing and no "Due:" line
APPLYING = SUMMER  # an application in progress due in two days (no kit)
# A listing nobody starred that closes before 6 AM (1:59 AM Mon Dec 28 in Chicago): the evening
# before's, so "7d" from Sun Dec 20 though eight calendar days out.
NIGHT = FIRST_YEARS
NIGHT_AT = "2026-12-28T01:59:00-06:00"
# The same calendar day with no hour (its own end, 11:59 PM), under a title that sorts before
# NIGHT's: by calendar day then title it went above NIGHT though it has a day more left.
EARLY = "Aardvark night-owl fund"

KIT = """# {title}

## At a glance

- **Deadline:** {note}
{due}- **Link:** https://example.org/{slug}.

## Exactly what they ask

- [x] **Transcript:** unofficial is fine
- [ ] **Statement:** 500 words, your own

## Submit steps

1. Open https://forms.example.org/{slug}.
"""

WEEKDAY = re.compile(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)(day)?\b")
ZONE = re.compile(r"\b(?:[ECMP][SD]T|AKST|HST|UTC|GMT|AoE)\b|GMT[+-]")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("p12") / "site"
    write_v6(out)

    def shape(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == TWIN:
                it.update(deadline="2026-12-21", deadline_kind="real", kit=TWIN_KIT + ".md")
            elif it["title"] == APPLYING:
                it.update(deadline="2026-12-21", deadline_kind="real")
            elif it["title"] == CS_AWARD:
                it.update(title=SKYWARD, deadline="2026-12-18", deadline_kind="unconfirmed")
            elif it["title"] == COMMONS:
                it.update(
                    title=NEUROCOMP, deadline=None, deadline_kind="none", kit=NEUROCOMP_KIT + ".md"
                )
            elif it["title"] == NIGHT:
                it.update(deadline="2026-12-28", deadline_kind="real")
                it["assessment"] = {**(it.get("assessment") or {}), "deadline_at": NIGHT_AT}
            elif it["title"] == URGENT_UNCONFIRMED:
                it.update(title=EARLY, deadline="2026-12-28", deadline_kind="real")

    patch_items(out, shape)
    return out


def ids() -> dict[str, str]:
    out = ids_of(v6_items())
    out[SKYWARD] = out[CS_AWARD]
    out[NEUROCOMP] = out[COMMONS]
    out[EARLY] = out[URGENT_UNCONFIRMED]
    return out


@pytest.fixture(scope="module")
def served(site: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    local = tmp_path_factory.mktemp("p12-local") / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    for slug, title, due in (
        (TWIN_KIT, TWIN_KIT_TITLE, "2026-12-20T14:00-06:00"),
        (SKYWARD_KIT, SKYWARD_KIT_TITLE, "2026-12-18T23:59-12:00"),
        (NEUROCOMP_KIT, NEUROCOMP_KIT_TITLE, "2026-12-17T23:59-12:00"),
        (ALONE_KIT, "Later fellowship", ""),
    ):
        line = f"- **Due:** {due}\n" if due else ""
        (kits / f"{slug}.md").write_text(
            KIT.format(title=title, slug=slug, note=slug[:10], due=line), encoding="utf-8"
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


def state() -> dict[str, Any]:
    by = ids()
    s = v6_state()
    s["items"][by[URGENT]] = {"star": True}
    s["items"][by[APPLYING]] = {"app": "planning", "dates": {"planning": iso_days_ago(3)}}
    s["items"][by[TWIN]] = {"star": True}
    s["items"][by[NEUROCOMP]] = {"star": True}
    s["items"][by[SKYWARD]] = {
        "star": True,
        "app": "applied",
        "dates": {"applied": iso_days_ago(1)},
    }
    return s


def guard(route: Any) -> None:
    req = route.request
    if "/api" in req.url and req.method != "GET":
        route.abort()  # read-only: nothing is saved
    elif req.url.startswith(("file:", "http://127.0.0.1")):
        route.continue_()
    else:
        answer_locally(route)


class Page:
    def __init__(
        self,
        browser: Any,
        url: str,
        hash_: str = "#todo",
        width: int = 1440,
        now: datetime = NOW,
        stars: tuple[str, ...] = (),
    ) -> None:
        st = state()
        for title in stars:
            st["items"][ids()[title]] = {"star": True}
        self.context = browser.new_context(
            viewport={"width": width, "height": 900},
            reduced_motion="reduce",
            color_scheme="light",
            timezone_id="America/Chicago",
        )
        self.context.route("**/*", guard)
        self.context.add_init_script(CLIPBOARD_STUB)
        self.context.add_init_script(
            f"if (!localStorage.getItem({json.dumps(V2_KEY)})) "
            f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(st))});"
        )
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.puts: list[str] = []
        self.page.on(
            "request",
            lambda r: self.puts.append(r.url) if "/api" in r.url and r.method != "GET" else None,
        )
        self.page.clock.set_fixed_time(now)
        self.page.goto(url + hash_)
        # the kits have arrived once the lone kit has a row on To do or Applications
        self.until(f"document.querySelector('tr[data-key=\"kit:{ALONE_KIT}\"]')")

    def until(self, expr: str, tries: int = 200) -> None:
        for _ in range(tries):
            if self.page.evaluate(f"() => Boolean({expr})"):
                return
            self.page.wait_for_timeout(25)
        raise AssertionError(f"never true: {expr}")

    def rows(self, panel: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = self.page.evaluate(
            """(panel) => {
              let cur = "";
              const out = [];
              for (const tr of document.querySelectorAll(`#panel-${panel} tbody tr`)) {
                if (tr.classList.contains("grp")) {
                  cur = tr.querySelector(".grp-name").textContent.trim();
                  continue;
                }
                if (tr.dataset.nav === undefined || !tr.dataset.key) continue;
                const t = (s) => (tr.querySelector(s) || {textContent: ""}).textContent.trim();
                out.push({key: tr.dataset.key, group: cur, title: t("td.program"),
                          step: t("td.step"), date: t("td.date"), left: t("td.left"),
                          due: t("td.due")});
              }
              return out;
            }""",
            panel,
        )
        return out

    def by_title(self, panel: str) -> dict[str, dict[str, str]]:
        return {r["title"]: r for r in self.rows(panel)}

    def cells(self, panel: str) -> list[str]:
        out: list[str] = self.page.eval_on_selector_all(
            f"#panel-{panel} tbody td", "tds => tds.map((t) => t.textContent.trim())"
        )
        return out

    def close(self) -> None:
        self.context.close()


@pytest.fixture
def todo(browser: Any, served: str) -> Iterator[Page]:
    p = Page(browser, served)
    yield p
    assert p.errors == []
    p.close()


@pytest.fixture
def apps(browser: Any, served: str) -> Iterator[Page]:
    p = Page(browser, served, "#applications")
    yield p
    assert p.errors == []
    p.close()


def open_passed_stars(p: Page) -> None:
    """DESIGN 33: a starred listing whose date has passed folds into Starred's last line."""
    fold = p.page.locator("#panel-deadlines tr[data-key='fold:starred'] td")
    fold.wait_for()
    if fold.get_attribute("aria-expanded") != "true":
        fold.click()
        p.until(
            "document.querySelector(\"#panel-deadlines tr[data-key='fold:starred'] td\")"
            ".getAttribute('aria-expanded') === 'true'"
        )


def open_missed(p: Page) -> None:
    fold = p.page.locator("#panel-applications tr[data-key='fold:missed'] td")
    if fold.count() and "▸" in fold.inner_text():
        fold.click()
        press(p.page, "Enter")
        p.until(
            "document.querySelector(\"#panel-applications tr[data-key='fold:missed'] td\")"
            ".textContent.includes('▾')"
        )


# ---- 1. one item, once, on To do --------------------------------------------------------------


def test_the_strip_says_no_item_the_groups_already_say(todo: Page) -> None:
    text = todo.page.inner_text("#panel-todo")
    assert "Next 7 days" not in text
    # the strip keeps only its events line, and only when there are events
    assert todo.page.locator("#panel-todo .wk-line:not(.wk-events)").count() == 0
    for line in todo.page.locator("#panel-todo .wk-events .wk-label").all_inner_texts():
        assert line.strip() == "Events this week"


def test_no_program_title_appears_twice_in_the_main_column(todo: Page) -> None:
    text = todo.page.inner_text("#panel-todo")
    for title in (TWIN, URGENT, SKYWARD, NEUROCOMP, "Later fellowship"):
        assert text.count(title) == 1, (title, text.count(title))


def test_the_seven_day_group_is_closing_this_week(todo: Page) -> None:
    heads = [h.strip() for h in todo.page.locator("#panel-todo tr.grp .grp-name").all_inner_texts()]
    assert "Closing this week" in heads
    assert "This week" not in heads
    assert todo.by_title("todo")[URGENT]["group"] == "Closing this week"


# ---- 2. a submitted kit is one row (the Skyward regression) -----------------------------------


def test_a_kit_whose_listing_was_submitted_is_one_done_row_on_to_do(todo: Page) -> None:
    text = todo.page.inner_text("#panel-todo")
    assert text.count("Skyward") == 1
    assert SKYWARD_KIT_TITLE not in text
    row = todo.by_title("todo")[SKYWARD]
    assert row["group"] == "Done" and row["step"] == "submitted"
    assert todo.page.locator(f"#panel-todo tr[data-key='kit:{SKYWARD_KIT}']").count() == 0
    assert todo.page.inner_text("#count-todo") == "4"  # and the follow-up due (D135)


def test_a_kit_whose_listing_was_submitted_is_one_row_on_applications(apps: Page) -> None:
    open_missed(apps)
    hits = [r for r in apps.rows("applications") if "Skyward" in r["title"]]
    assert [(r["group"], r["title"]) for r in hits] == [("Submitted · waiting", SKYWARD)]
    assert hits[0]["key"] == ids()[SKYWARD]  # keyed by the listing, with its kit


# ---- 3. one name ----------------------------------------------------------------------------


def test_a_kit_is_called_by_its_programs_name_on_every_page(todo: Page) -> None:
    page = todo.page
    kit_titles = (TWIN_KIT_TITLE, NEUROCOMP_KIT_TITLE, SKYWARD_KIT_TITLE)
    rows = todo.by_title("todo")
    assert rows[TWIN]["key"] == f"kit:{TWIN_KIT}"  # still the kit's row, under the program's name
    assert rows[NEUROCOMP]["key"] == f"kit:{NEUROCOMP_KIT}"
    side = page.locator("#due-list .due-title").all_inner_texts()
    assert TWIN in side
    for title in kit_titles:
        assert title not in page.inner_text("#panel-todo")
        assert title not in side
    press(page, "3")
    page.wait_for_selector(f"#panel-deadlines tr[data-key='{ids()[TWIN]}']")
    opp = page.inner_text(f"#panel-deadlines tr[data-key='{ids()[TWIN]}'] td.program")
    assert opp.startswith(TWIN)


def test_the_kits_own_title_is_the_applications_panel_line(apps: Page) -> None:
    rows = apps.by_title("applications")
    assert TWIN in rows and TWIN_KIT_TITLE not in rows
    key = ids()[TWIN]
    apps.page.locator(f'#panel-applications tr[data-key="{key}"] td.program').click()
    press(apps.page, "Enter")
    apps.until("document.querySelector('#detail').innerText.includes('Your kit')")
    kit = apps.page.locator("#detail section", has_text="Your kit").first.inner_text()
    assert TWIN_KIT_TITLE in kit


def test_the_kit_view_is_headed_by_the_programs_name(todo: Page) -> None:
    todo.page.locator(f"#panel-todo tr[data-key='kit:{TWIN_KIT}'] td.program").click()
    press(todo.page, "Enter")
    todo.until("document.querySelector('#panel-todo .kit-title')")
    assert todo.page.inner_text("#panel-todo .kit-title") == TWIN


# ---- 4. one date form -----------------------------------------------------------------------


def test_to_do_cells_say_the_day_the_hour_when_known_and_a_short_countdown(todo: Page) -> None:
    r = todo.by_title("todo")
    assert (r[TWIN]["date"], r[TWIN]["left"]) == ("Dec 20, 2:00 PM", "20 hours left")
    assert (r[URGENT]["date"], r[URGENT]["left"]) == ("Dec 21", "2d")
    # a kit without its own "Due:" line: the day only (the hour would be a guess)
    assert r["Later fellowship"]["date"].lstrip("~") == "Jan 10"
    assert r["Later fellowship"]["left"] == "22d"
    assert (r[NEUROCOMP]["date"], r[NEUROCOMP]["left"]) == ("Dec 18, 5:59 AM", "1d ago")
    assert r[NEUROCOMP]["group"] == "Missed"


def test_applications_cells_use_the_same_forms(apps: Page) -> None:
    open_missed(apps)
    r = apps.by_title("applications")
    assert r[TWIN]["due"] == "Dec 20 · 20 hours left"
    assert r[APPLYING]["due"] == "Dec 21 · 2d"
    assert r["Later fellowship"]["due"] == "Jan 10 · 22d"
    assert r[NEUROCOMP]["due"] == "Dec 18, 5:59 AM · 1d ago"


# due cells whose words are wider than the cell's room inside its padding
DUE_CUT = """Array.from(document.querySelectorAll('#panel-applications td.due')).filter((td) => {
  const r = document.createRange();
  r.selectNodeContents(td);
  const cs = getComputedStyle(td);
  const room = td.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  return r.getBoundingClientRect().width > room + 0.5;
}).map((td) => td.textContent)"""


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_longer_deadline_cell_is_drawn_whole(browser: Any, served: str, width: int) -> None:
    """The hour made the cell longer: "Dec 18, 5:59 AM · 1d ago" is never cut."""
    p = Page(browser, served, "#applications", width=width)
    try:
        open_missed(p)
        cut = p.page.eval_on_selector_all(
            "#panel-applications td.due",
            "tds => tds.filter((t) => t.scrollWidth > t.clientWidth).map((t) => t.textContent)",
        )
        assert cut == []
        assert "Dec 18, 5:59 AM · 1d ago" in p.cells("applications")
        # the column fits its widest date (dueColW) with the details panel open too
        p.page.locator(f"#panel-applications tr[data-key='{ids()[TWIN]}'] td.program").click()
        press(p.page, "Enter")
        p.until("document.body.classList.contains('with-panel')")
        assert p.page.evaluate(DUE_CUT) == []
    finally:
        p.close()


@pytest.mark.parametrize("panel", ["todo", "applications"])
def test_no_cell_names_a_weekday_or_a_time_zone(browser: Any, served: str, panel: str) -> None:
    p = Page(browser, served, "#" + panel)
    try:
        if panel == "applications":
            open_missed(p)
        cells = p.cells(panel)
        assert cells
        assert [c for c in cells if WEEKDAY.search(c) or ZONE.search(c)] == []
        assert p.errors == []
    finally:
        p.close()


def test_a_listing_with_no_date_of_its_own_shows_its_kits_date(todo: Page) -> None:
    """Neurocomp: To do said "Missed · Dec 18", Opportunities said "no date" for the same grant."""
    press(todo.page, "3")
    key = ids()[NEUROCOMP]
    open_passed_stars(todo)
    todo.page.wait_for_selector(f"#panel-deadlines tr[data-key='{key}']")
    row = todo.page.inner_text(f"#panel-deadlines tr[data-key='{key}']")
    assert "no date" not in row
    assert "Dec 18, 5:59 AM" in row


# ---- 5. one red -----------------------------------------------------------------------------


def test_d171_applications_is_red_at_three_days_or_less(apps: Page) -> None:
    """The user, 2026-12-22 (ledger D171, D174): red is 3 days or less. P12 had made it one day."""
    by = ids()

    def red(key: str) -> int:
        n: int = apps.page.locator(
            f"#panel-applications tr[data-key='{key}'] td.due .urgent"
        ).count()
        return n

    assert red(by[TWIN]) == 1  # 20 hours
    assert red(by[APPLYING]) == 1  # 2 days
    assert red(f"kit:{ALONE_KIT}") == 0


def test_the_kit_view_is_red_by_the_same_rule(todo: Page) -> None:
    # due tomorrow at 2 PM, 20 hours away: red, as in the sidebar, and counted in hours (DESIGN 53)
    todo.page.locator(f"#panel-todo tr[data-key='kit:{TWIN_KIT}'] td.program").click()
    press(todo.page, "Enter")
    todo.until("document.querySelector('#panel-todo .kit-meta')")
    assert todo.page.locator("#panel-todo .kit-meta .lv-urgent").count() == 1
    assert todo.page.inner_text("#panel-todo .td-count") == "due tomorrow · 20 hours left"
    press(todo.page, "Escape")
    todo.until("!document.querySelector('#panel-todo .kit-meta')")
    todo.page.locator(f"#panel-todo tr[data-key='kit:{ALONE_KIT}'] td.program").click()
    press(todo.page, "Enter")
    todo.until("document.querySelector('#panel-todo .kit-meta')")
    assert todo.page.locator("#panel-todo .kit-meta .lv-urgent").count() == 0


def test_d171_every_page_draws_the_same_red(todo: Page) -> None:
    """The sidebar, Applications and To do share the rule (ledger D171, D174): what is due in 3
    days or less is red wherever it is shown, and nothing later is. The words agree with it."""
    page = todo.page
    read = """(es) => es.map((e) => [e.textContent, e.classList.contains('urgent')])"""
    side = page.eval_on_selector_all(
        "#due-list .due-row:not([data-kind=follow], [aria-label^='Applied already']) .due-when",
        read,
    )
    # what you already sent is no longer yours to do: two days left, and quiet
    sent = page.locator("#due-list .due-row[aria-label^='Applied already'] .due-when")
    assert sent.inner_text() == "2d" and "urgent" not in (sent.get_attribute("class") or "")
    rows = page.eval_on_selector_all("#panel-todo .todo-row td.left > span:first-child", read)
    assert {red for _, red in side + rows} == {True, False}
    for shown in (side, rows):
        for text, red in shown:
            soon = text in ("today", "1d", "2d", "3d") or text.endswith(" left")
            assert red is soon, (text, red)
    press(page, "}")  # To do → Applications
    todo.until("document.body.dataset.tab === 'applications'")
    reds = page.eval_on_selector_all(
        "#panel-applications td.due .urgent",
        "es => es.map((e) => e.closest('tr').querySelector('td.program').textContent.trim())",
    )
    assert set(reds) == {TWIN, APPLYING}
    press(page, "3")
    page.wait_for_selector("#panel-deadlines tr[data-nav] td.left")
    opps = page.eval_on_selector_all("#panel-deadlines td.left", read)
    assert any(red for _, red in opps)
    for text, red in opps:
        assert not red or text in ("today", "1d", "2d", "3d") or text.endswith(" left"), text


# ---- QA fixes (P12 QA, 2026-12-22) ----------------------------------------------------------


def test_opportunities_counts_the_days_left_as_to_do_does(browser: Any, served: str) -> None:
    """A program due Jan 11, 5:59 AM read "19d" on To do and Applications and "20d" on Opportunities:
    a deadline before 6 AM is the evening before's, on every page. At 10 AM on Dec 17 the grant
    due Dec 18, 5:59 AM is "19 hours left" everywhere (DESIGN 53), and a date with no hour keeps its count."""
    p = Page(browser, served, now=datetime(2026, 12, 17, 16, 0, tzinfo=UTC))
    try:
        assert p.by_title("todo")[NEUROCOMP]["left"] == "19 hours left"
        press(p.page, "3")
        by = ids()
        p.page.wait_for_selector(f"#panel-deadlines tr[data-key='{by[NEUROCOMP]}']")

        def left(key: str) -> str:
            out: str = p.page.inner_text(f"#panel-deadlines tr[data-key='{key}'] td.left")
            return out.strip()

        assert left(by[NEUROCOMP]) == "19 hours left"
        assert left(by[URGENT]) == "4d"  # Dec 21, no hour: calendar days, as on To do
        assert p.errors == []
    finally:
        p.close()


def test_a_slug_matched_kit_dates_its_listing_on_every_page(todo: Page) -> None:
    """Skyward: Opportunities said "~Dec 18" (the listing) while Applications and the kit view said
    Dec 19, 5:59 AM (the kit the slug matched). One instant, as for a kit the data names."""
    press(todo.page, "3")
    key = ids()[SKYWARD]
    open_passed_stars(todo)
    todo.page.wait_for_selector(f"#panel-deadlines tr[data-key='{key}']")
    opp = todo.page.inner_text(f"#panel-deadlines tr[data-key='{key}'] td.date").strip()
    assert opp.lstrip("~") == "Dec 19, 5:59 AM"
    press(todo.page, "2")
    todo.until("document.body.dataset.tab === 'todo'")
    press(todo.page, "}")
    todo.until("document.body.dataset.tab === 'applications'")
    assert todo.by_title("applications")[SKYWARD]["due"] == "Dec 19, 5:59 AM"


def test_a_submitted_programs_materials_cell_counts_no_ticks(apps: Page) -> None:
    """A submitted kit's "0/3 ticked" read as unfinished while To do counted it done."""
    by = ids()

    def kit(key: str) -> str:
        out: str = apps.page.inner_text(f"#panel-applications tr[data-key='{key}'] td.kit")
        return out.strip()

    assert kit(by[SKYWARD]) == "kit"
    assert kit(by[TWIN]) == "kit · 1/2 ticked"  # still yours to do: the count stays


def open_skyward_kit(p: Page) -> None:
    p.page.locator(f"#panel-applications tr[data-key='{ids()[SKYWARD]}'] td.kit").click()
    press(p.page, "Enter")
    p.until("document.querySelector('#panel-todo .kit-title')")


def test_x_on_a_kit_done_by_its_submission_says_why_and_writes_nothing(apps: Page) -> None:
    """P9's "no silent changes": x wrote a tick nobody could see. The kit is done because its
    program is submitted, so x says so and changes nothing, and the keys line does not offer it."""
    open_skyward_kit(apps)
    page = apps.page
    assert page.inner_text("#panel-todo .kit-title") == SKYWARD
    assert "x done" not in page.inner_text("#keys")  # the one line of keys (DESIGN 57)
    for _ in range(200):  # the save the page makes on load, once the server's copy is read
        if apps.puts:
            break
        page.wait_for_timeout(25)
    puts = len(apps.puts)
    assert puts == 1
    before = page.evaluate(f"() => localStorage.getItem({json.dumps(V2_KEY)})")
    press(page, "x")
    apps.until("document.getElementById('msg').textContent.includes('submitted')")
    assert "Applications" in page.inner_text("#msg")
    assert page.evaluate(f"() => localStorage.getItem({json.dumps(V2_KEY)})") == before
    page.wait_for_timeout(300)
    assert len(apps.puts) == puts
    assert page.locator("#panel-todo .kit-head .td-check.on").count() == 1


def test_x_on_a_kit_still_to_do_still_ticks_it(todo: Page) -> None:
    todo.page.locator(f"#panel-todo tr[data-key='kit:{TWIN_KIT}'] td.program").click()
    press(todo.page, "Enter")
    todo.until("document.querySelector('#panel-todo .kit-title')")
    assert "x done" in todo.page.inner_text("#keys")
    press(todo.page, "x")
    todo.until("document.querySelector('#panel-todo .kit-head .td-check.on')")


def test_the_kit_views_hour_is_at_least_12px(todo: Page) -> None:
    """Rule 8: no text under 12px. The kit head's "2:00 PM CST" was 11.5px."""
    todo.page.locator(f"#panel-todo tr[data-key='kit:{TWIN_KIT}'] td.program").click()
    press(todo.page, "Enter")
    todo.until("document.querySelector('#panel-todo .kit-meta .td-time')")
    size = todo.page.eval_on_selector(
        "#panel-todo .kit-meta .td-time", "e => parseFloat(getComputedStyle(e).fontSize)"
    )
    assert size >= 12


def test_a_missed_rows_date_is_as_quiet_as_its_title(todo: Page) -> None:
    sel = f"#panel-todo tr[data-key='kit:{NEUROCOMP_KIT}']"
    todo.page.wait_for_selector(sel)
    colors = todo.page.eval_on_selector(
        sel,
        "tr => ['td.program', 'td.date', 'td.left'].map("
        "(s) => getComputedStyle(tr.querySelector(s)).color)",
    )
    assert colors[0] == colors[1] == colors[2], colors


def test_the_applications_panel_states_a_kits_deadline_once(apps: Page) -> None:
    """The panel said "due Sun, Dec 20 · 2:00 PM CST" above the listing's own date ("apply by
    Dec 20, 2:00 PM CST"): the same instant twice. A kit alone keeps its line."""
    key = ids()[TWIN]
    apps.page.locator(f'#panel-applications tr[data-key="{key}"] td.program').click()
    press(apps.page, "Enter")
    apps.until("document.querySelector('#detail').innerText.includes('Your kit')")
    text = apps.page.inner_text("#detail")
    assert "2:00 PM CST" in text
    assert text.count("2:00 PM") == 1, text
    press(apps.page, "Escape")
    apps.page.locator(f"#panel-applications tr[data-key='kit:{ALONE_KIT}'] td.program").click()
    press(apps.page, "Enter")
    apps.until("document.querySelector('#detail').innerText.includes('Your kit')")
    assert "due\nJan 10" in apps.page.inner_text("#detail")  # a fact, as in every panel


# ---- QA round 2 (2026-12-22): a row's count, its group and the sidebar say one number -------


def opp_row(p: Page, key: str) -> dict[str, str]:
    for r in p.rows("deadlines"):
        if r["key"] == key:
            return r
    raise AssertionError(f"no Opportunities row {key}")


def test_a_7d_row_on_opportunities_is_closing_this_week(browser: Any, served: str) -> None:
    """At Sun Dec 20, 10 AM a listing closing Mon Dec 28, 1:59 AM read "7d" (the evening before's
    day, as To do counts) yet sat under "Next few weeks" (eight calendar days). Its group counts
    the same n as its count, so every "7d" is closing this week, on To do and Opportunities."""
    p = Page(browser, served, now=datetime(2026, 12, 20, 16, 0, tzinfo=UTC))
    try:
        press(p.page, "3")
        key = ids()[NIGHT]
        p.page.wait_for_selector(f"#panel-deadlines tr[data-key='{key}']")
        row = opp_row(p, key)
        assert row["left"] == "7d"
        assert row["group"].startswith("Closing this week"), row
        assert p.errors == []
    finally:
        p.close()


def test_the_sidebar_counts_a_closing_program_as_opportunities_does(
    browser: Any, served: str
) -> None:
    """At Sun Dec 27, 10 AM the same listing (Mon Dec 28, 1:59 AM) read "1d" in the sidebar's
    "Closing this week" and "today" on Opportunities: one deadline, two numbers."""
    p = Page(browser, served, now=datetime(2026, 12, 27, 16, 0, tzinfo=UTC))
    try:
        press(p.page, "3")
        key = ids()[NIGHT]
        p.page.wait_for_selector(f"#panel-deadlines tr[data-key='{key}']")
        assert opp_row(p, key)["left"] == "15 hours left"  # the real time left (DESIGN 53)
        side = f"#due-list .due-row[data-key='{key}']"
        p.page.wait_for_selector(side)
        assert p.page.inner_text(f"{side} .due-when").strip() == "15 hours left"
        assert "closes in 15 hours" in (p.page.get_attribute(side, "aria-label") or "")
        assert p.errors == []
    finally:
        p.close()


# ---- QA round 3 (2026-12-22): soonest first means by the count each row shows ---------------
#
# Both lists sorted by calendar day, then title, while their labels count dayBucket's days (a
# deadline before 6 AM is the evening before's). NIGHT (Mon Dec 28, 1:59 AM) and EARLY (Mon Dec
# 28, no hour) share a calendar day, so EARLY, by its title, went first: "1d" above "today", and
# the sidebar, which cuts its rows to fit, could drop the "today" one.

# (Chicago clock, NIGHT's count, EARLY's count)
BOUNDARIES = [
    (datetime(2026, 12, 27, 10, 0, tzinfo=UTC), "21 hours left", "1d"),  # Sun 4:00 AM, before 6 AM
    (datetime(2026, 12, 28, 5, 30, tzinfo=UTC), "2 hours left", "1d"),  # Sun 11:30 PM
    (
        datetime(2026, 12, 28, 6, 30, tzinfo=UTC),
        "1 hour left",
        "today",
    ),  # Mon 12:30 AM, past midnight
]


def day_count(text: str) -> int:
    t = text.rstrip("?")
    return 0 if t == "today" or t.endswith(" left") else int(t.removesuffix("d"))


@pytest.mark.parametrize(("now", "night", "early"), BOUNDARIES)
def test_opportunities_soonest_first_never_steps_back_a_day(
    browser: Any, served: str, now: datetime, night: str, early: str
) -> None:
    p = Page(browser, served, now=now)
    try:
        press(p.page, "3")
        by = ids()
        p.page.wait_for_selector(f"#panel-deadlines tr[data-key='{by[EARLY]}']")
        rows = p.rows("deadlines")
        keys = [r["key"] for r in rows]
        assert opp_row(p, by[NIGHT])["left"] == night
        assert opp_row(p, by[EARLY])["left"] == early
        assert keys.index(by[NIGHT]) < keys.index(by[EARLY])
        # within each date group, days left never goes down the page
        for group in ("Closing this week", "Next few weeks", "Later"):
            counts = [
                day_count(r["left"])
                for r in rows
                if r["group"].startswith(group) and r["left"] not in ("", "passed", "past")
            ]
            assert counts == sorted(counts), (group, counts)
        assert p.errors == []
    finally:
        p.close()


@pytest.mark.parametrize(("now", "night", "early"), BOUNDARIES)
def test_the_sidebar_closing_this_week_is_in_the_order_it_counts(
    browser: Any, served: str, now: datetime, night: str, early: str
) -> None:
    p = Page(browser, served, now=now)
    try:
        press(p.page, "3")
        by = ids()
        p.page.wait_for_selector(f"#due-list .due-row[data-key='{by[NIGHT]}']")
        opp: list[dict[str, str]] = p.page.eval_on_selector_all(
            "#due-list .due-row[data-kind='opp']",
            "bs => bs.map((b) => ({key: b.dataset.key,"
            " when: b.querySelector('.due-when').textContent.trim()}))",
        )
        keys = [o["key"] for o in opp]
        when = {o["key"]: o["when"] for o in opp}
        assert when[by[NIGHT]] == night
        assert when[by[EARLY]] == early
        assert keys.index(by[NIGHT]) < keys.index(by[EARLY])
        counts = [day_count(o["when"]) for o in opp]
        assert counts == sorted(counts), opp
        assert p.errors == []
    finally:
        p.close()


def test_the_next_deadline_line_counts_and_orders_as_the_rows_do(browser: Any, served: str) -> None:
    """Opportunities' lead line counted calendar days and kept the data's order within a day:
    at Sun 4 AM it named NIGHT "1 day" (its row says "today") or EARLY first. P6 made it one
    item, "next for you", so both are starred here (yours, P7's first rank): the line must name
    NIGHT, the sooner by its count, and say "21 hours left" as NIGHT's row does."""
    p = Page(browser, served, now=BOUNDARIES[0][0], stars=(NIGHT, EARLY))
    try:
        press(p.page, "3")
        p.page.wait_for_selector(f"#panel-deadlines tr[data-key='{ids()[NIGHT]}']")
        lead = p.page.locator(".lead:visible").first.inner_text()
        assert lead.startswith("next for you: First-year"), lead
        assert lead.endswith("· 21 hours left"), lead
        assert EARLY not in lead, lead
        assert p.errors == []
    finally:
        p.close()
