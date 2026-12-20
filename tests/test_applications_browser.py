"""The Applications page (key 0, under Done in the sidebar): every program you are applying to or
have applied to, one row each, from the stage you set and from your kits in local/applications.
A kit and its listing are one row. Groups: In progress (by deadline), Submitted · waiting,
Results. s moves the stage the same way it does in Opportunities and keeps the kit's To do mark in
step; Enter on the program opens the details. atlr never writes or sends an application.

Headless Chromium with its sandbox on; the kits are served by the real local server; the clock is
pinned to Sat 19 Dec 2026, 18:00 in Chicago.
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
    FIRST_YEARS,
    URGENT,
    URGENT_APPLIED,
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

NOW = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)  # 18:00 in Chicago on 19 Dec
V2_KEY = "atelier.status.v2"
TWIN = "Neuroscience summer fellowship"  # a listing whose kit is the "Tomorrow course" file
TWIN_KIT = "2026-12-20-tomorrow-course"
ALONE_KIT = "2027-01-10-later-fellowship"  # a kit with no listing

KIT = """# {title}

## At a glance

- **Deadline:** {note}
{due}- **Link:** https://example.org/{slug}.

## Exactly what they ask

- [x] **Transcript:** unofficial is fine
- [ ] **Statement:** 500 words, your own
- [ ] **Letter:** one recommender

## Submit steps

1. Open https://forms.example.org/{slug}.
"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("apps-page") / "site"
    write_v6(out)

    def twin(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == TWIN:
                it["deadline"] = "2026-12-21"
                it["deadline_kind"] = "confirmed"
                it["kit"] = TWIN_KIT + ".md"

    patch_items(out, twin)
    return out


@pytest.fixture
def served(site: Path, tmp_path: Path) -> Iterator[str]:
    local = tmp_path / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    (kits / f"{TWIN_KIT}.md").write_text(
        KIT.format(
            title="Tomorrow course",
            slug=TWIN_KIT,
            note="Dec 20 at 2 pm",
            due="- **Due:** 2026-12-20T14:00-06:00\n",
        ),
        encoding="utf-8",
    )
    (kits / f"{ALONE_KIT}.md").write_text(
        KIT.format(title="Later fellowship", slug=ALONE_KIT, note="Jan 10", due=""),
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


def apps_state() -> dict[str, Any]:
    """v6's applied program, one in progress, one with a result, and the twin starred."""
    by = ids_of(v6_items())
    state = v6_state()
    state["items"][by[URGENT]] = {"app": "planning", "dates": {"planning": iso_days_ago(3)}}
    state["items"][by[FIRST_YEARS]] = {
        "app": "decision",
        "dates": {"applied": iso_days_ago(6), "decision": iso_days_ago(2)},
    }
    state["items"][by[TWIN]] = {"star": True}
    return state


ROWS_JS = """() => {
  let cur = "";
  const out = [];
  for (const tr of document.querySelectorAll("#panel-applications tbody tr")) {
    if (tr.classList.contains("grp")) {
      cur = tr.querySelector(".grp-name").textContent.trim();
      continue;
    }
    if (tr.dataset.nav === undefined) continue;
    const t = (sel) => (tr.querySelector(sel) || {textContent: ""}).textContent.trim();
    out.push({ key: tr.dataset.key, group: cur, title: t("td.program"), due: t("td.due"),
               stage: t("td.stage"), kit: t("td.kit"), since: t("td.since"),
               link: t("td.links") });
  }
  return out;
}"""


class Page:
    def __init__(
        self,
        browser: Any,
        url: str,
        *,
        state: dict[str, Any] | None = None,
        hash_: str = "#applications",
        width: int = 1440,
        scheme: str = "light",
        rows: bool = True,
    ) -> None:
        self.context = browser.new_context(
            viewport={"width": width, "height": 900},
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
        if state is not None:
            self.context.add_init_script(
                f"if (!localStorage.getItem({json.dumps(V2_KEY)})) "
                f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(state))});"
            )
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.clock.set_fixed_time(NOW)
        self.page.goto(url + hash_)
        if rows:
            self.until("!!document.querySelector('#panel-applications tr[data-nav]')")

    def until(self, expr: str, tries: int = 200) -> None:
        """Poll a JavaScript expression from Python (the page's CSP forbids string evaluation
        inside wait_for_function)."""
        for _ in range(tries):
            if self.page.evaluate(f"() => Boolean({expr})"):
                return
            self.page.wait_for_timeout(25)
        raise AssertionError(f"never true: {expr}")

    def rows(self) -> list[dict[str, str]]:
        out: list[dict[str, str]] = self.page.evaluate(ROWS_JS)
        return out

    def by_title(self) -> dict[str, dict[str, str]]:
        return {r["title"]: r for r in self.rows()}

    def cursor(self) -> str:
        out: str = self.page.evaluate(
            "(() => { const r = document.activeElement.closest('tr[data-nav]');"
            " return r ? r.dataset.key : ''; })()"
        )
        return out

    def goto(self, key: str) -> None:
        press(self.page, "Home")
        for _ in range(20):
            if self.cursor() == key:
                return
            press(self.page, "ArrowDown")
        raise AssertionError(f"the cursor never reached {key}")

    def stored(self) -> Any:
        return json.loads(self.page.evaluate(f"localStorage.getItem('{V2_KEY}') || 'null'"))

    def close(self) -> None:
        self.context.close()


def kits_loaded(p: Page) -> None:
    p.until(f"document.querySelector('#panel-applications tr[data-key=\"kit:{ALONE_KIT}\"]')")


@pytest.fixture
def apps(browser: Any, served: str) -> Iterator[Page]:
    p = Page(browser, served, state=apps_state())
    kits_loaded(p)
    yield p
    assert p.errors == []
    p.close()


# ---- the page, its tab and its key ------------------------------------------------------------


def test_applications_is_a_tab_of_to_do(apps: Page) -> None:
    # v17: Applications is a tab of To do (To do · Applications; v18 made Done a section), its own
    # table and its own #applications; the sidebar keeps six places with keys 1 to 5 and ","
    page = apps.page
    names = [
        t.strip() for t in page.locator("#pages .tab:not([hidden]) .tab-name").all_inner_texts()
    ]
    assert names == ["Research", "To do", "Opportunities", "Status", "You", "Settings"]
    assert page.locator("#tab-todo").get_attribute("aria-selected") == "true"
    assert page.locator("#subtab-applications").get_attribute("aria-selected") == "true"
    tabs = page.locator("#subtabs .subtab:not([hidden]) .subtab-name").all_inner_texts()
    assert tabs == ["To do", "Applications"]
    press(page, "1")
    assert page.evaluate("document.body.dataset.tab") == "people"
    press(page, "0")  # opens nothing now
    assert page.evaluate("document.body.dataset.tab") == "people"
    press(page, "2", "}")
    assert page.evaluate("document.body.dataset.tab") == "applications"
    assert page.locator("#panel-applications").is_visible()
    assert (page.text_content("#keys") or "").startswith("? all keys · 1–5 pages")


def test_the_keys_sheet_names_the_page(apps: Page) -> None:
    press(apps.page, "?")
    text = apps.page.inner_text("#help-box")
    assert "4 Status, 5 You · , Settings" in text  # with commas the line stays one line
    # P2: one line per tab, in its page's group; the stage words are Settings' own
    todo = apps.page.inner_text("#help-box .help-grp[data-page=todo]")
    assert "Applications" in todo and "each program you apply to, by stage" in todo
    assert "finished applications, to-dos and replies, at the foot" in todo
    assert "not started → working → submitted → result" in todo


# ---- rows and groups ------------------------------------------------------------------------


def test_every_application_is_one_row_grouped_by_where_it_stands(apps: Page) -> None:
    page = apps.page
    heads = [
        t.strip() for t in page.locator("#panel-applications tr.grp .grp-name").all_inner_texts()
    ]
    assert heads == ["In progress", "Submitted · waiting", "Results"]
    rows = apps.rows()
    assert [(r["group"], r["title"]) for r in rows] == [
        ("In progress", TWIN),  # its kit is due tomorrow at 2 pm: the kit's time wins
        ("In progress", URGENT),
        ("In progress", "Later fellowship"),
        ("Submitted · waiting", URGENT_APPLIED),
        ("Results", FIRST_YEARS),
    ]
    # the kit and its listing are one row, keyed by the listing
    assert rows[0]["key"] == ids_of(v6_items())[TWIN]
    assert rows[2]["key"] == f"kit:{ALONE_KIT}"
    assert page.inner_text("#count-applications") == "3"


def heads(p: Page) -> list[str]:
    return [h.strip() for h in p.page.locator("#panel-applications thead th").all_inner_texts()]


def test_the_cursor_starts_on_the_first_row_once_the_kits_arrive(apps: Page) -> None:
    apps.until("document.activeElement.closest('tr[data-nav]')")
    assert apps.cursor() == ids_of(v6_items())[TWIN]


def test_the_columns_say_deadline_stage_materials_since_and_link(apps: Page) -> None:
    assert heads(apps) == ["program", "deadline", "stage", "materials", "since", "link"]
    r = apps.by_title()
    # P12 (DESIGN 44): To do's date form and countdown; the hour only when it is known
    assert r[TWIN]["due"] == "Dec 20 · 20 hours left"
    assert r[URGENT]["due"] == "Dec 21 · 2d"
    assert r["Later fellowship"]["due"] == "Jan 10 · 22d"
    assert r[TWIN]["stage"] == "working"  # a kit means you are working on it
    assert r[URGENT]["stage"] == "working"
    assert r[URGENT_APPLIED]["stage"] == "submitted"
    assert r[FIRST_YEARS]["stage"] == "result"
    # materials: only your own kit's checklist is counted; nothing is written for you
    assert r[TWIN]["kit"] == "kit · 1/3 ticked"
    assert r[URGENT]["kit"] == ""
    # since: the day it reached its stage (working, submitted, its result)
    assert r[URGENT]["since"] == "Dec 14"
    assert r[TWIN]["since"] == ""  # working because of its kit: no day to show
    assert r[URGENT_APPLIED]["since"] == "Dec 16"
    assert r[FIRST_YEARS]["since"] == "Dec 15"
    assert r[TWIN]["link"] == "form"
    assert r["Later fellowship"]["link"] == "form"

    # ledger D171, D174: red at 3 days or less, on every page (the twin is 20 hours away, URGENT
    # two days; P12 had it within a day)
    def red(title: str) -> int:
        key = ids_of(v6_items())[title]
        n: int = apps.page.locator(
            f"#panel-applications tr[data-key='{key}'] td.due .urgent"
        ).count()
        return n

    assert red(TWIN) == 1
    assert red(URGENT) == 1


due_cut = """Array.from(document.querySelectorAll('#panel-applications td.due')).filter((td) => {
  const r = document.createRange();
  r.selectNodeContents(td);
  const cs = getComputedStyle(td);
  const room = td.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  return r.getBoundingClientRect().width > room + 0.5;
}).map((td) => td.textContent)"""


def test_nothing_overflows_sideways(browser: Any, served: str) -> None:
    for width in (1280, 1440):
        p = Page(browser, served, state=apps_state(), width=width)
        kits_loaded(p)
        fits = "(() => { const v = document.getElementById('views'); return v.scrollWidth <= v.clientWidth; })()"
        assert p.page.evaluate(fits)
        press(p.page, "Enter")  # the details panel takes room
        assert p.page.evaluate(fits)
        # the program keeps room to be read: link and since give way first
        width_of = "document.querySelector('#panel-applications td.program').offsetWidth"
        assert p.page.evaluate(width_of) >= 240
        # P12: the deadline column is as wide as its widest date, which is drawn whole
        assert p.page.evaluate(due_cut) == []
        if width == 1280:
            assert heads(p) == ["program", "deadline", "stage", "materials"]
        press(p.page, "Escape")
        assert "since" in heads(p) and "link" in heads(p)
        p.close()


def test_the_deadline_column_is_drawn_whole_at_every_width(browser: Any, served: str) -> None:
    """v18 QA: the sidebar's Due soon section was class "due", so its rules (a top border, and
    display: none below 1180px) also hit every td.due: the deadline cells vanished and the
    other columns slid under the wrong headers. The class is "due-soon" now."""
    for width in (1100, 1280, 1920):
        p = Page(browser, served, state=apps_state(), width=width)
        kits_loaded(p)
        got = p.page.evaluate(
            """() => [...document.querySelectorAll('#panel-applications td.due')].map(td => {
                 const s = getComputedStyle(td);
                 return [s.display, s.borderTopWidth, td.scrollWidth <= td.clientWidth]; })"""
        )
        assert got and all(g == ["table-cell", "0px", True] for g in got), (width, got)
        p.close()


# ---- keys: the shared cursor, s for the stage, Enter for the details --------------------------


def test_s_moves_the_stage_and_the_row_follows_its_group(apps: Page) -> None:
    by = ids_of(v6_items())
    apps.goto(by[URGENT])
    press(apps.page, "s")
    rec = apps.stored()["items"][by[URGENT]]
    assert rec["app"] == "applied" and rec["dates"]["applied"]
    r = apps.by_title()[URGENT]
    assert r["group"] == "Submitted · waiting" and r["stage"] == "submitted"
    assert r["since"] == "Dec 19"
    # the cursor follows the row, so a second s moves the same application on
    assert apps.cursor() == by[URGENT]
    # Opportunities reads the same record
    press(apps.page, "3")
    apps.until("document.querySelector('#panel-deadlines .grid')")
    assert apps.stored()["items"][by[URGENT]]["app"] == "applied"


def test_s_on_a_kit_keeps_its_to_do_mark_in_step(apps: Page) -> None:
    apps.goto(f"kit:{ALONE_KIT}")
    press(apps.page, "s")
    rec = apps.stored()["items"][f"kit:{ALONE_KIT}"]
    assert rec["app"] == "applied" and rec["done"] is True
    assert apps.by_title()["Later fellowship"]["group"] == "Submitted · waiting"
    press(apps.page, "2")  # To do shows it done
    apps.until("document.querySelector('#panel-todo tr[data-nav]')")
    row = apps.page.locator(f"#panel-todo tr[data-key='kit:{ALONE_KIT}']")
    assert "is-done" in (row.get_attribute("class") or "")
    # ticking it back in To do puts it back in progress here
    press(apps.page, "}")
    apps.goto(f"kit:{ALONE_KIT}")
    press(apps.page, "s", "s")  # submitted → result → not started (the kit is no longer done)
    rec = apps.stored()["items"][f"kit:{ALONE_KIT}"]
    assert not rec.get("done")
    assert apps.by_title()["Later fellowship"]["group"] == "In progress"


def test_a_kit_ticked_done_in_to_do_reads_as_submitted(browser: Any, served: str) -> None:
    state = apps_state()
    state["items"][f"kit:{ALONE_KIT}"] = {"done": True, "done_at": iso_days_ago(0)}
    p = Page(browser, served, state=state)
    kits_loaded(p)
    r = p.by_title()["Later fellowship"]
    assert r["group"] == "Submitted · waiting" and r["stage"] == "submitted"
    assert r["since"] == "Dec 17"
    assert p.errors == []
    p.close()


def test_enter_opens_the_details_with_the_stage_and_no_drafting(apps: Page) -> None:
    page = apps.page
    by = ids_of(v6_items())
    apps.goto(by[TWIN])
    press(page, "Enter")
    assert page.locator("#detail").is_visible()
    text = page.inner_text("#detail")
    # DESIGN 57: the panel's shared parts (it printed its own "Stage" and "Materials")
    assert TWIN in text and "stage" in text and "Your kit" in text and "Questions" in text
    assert "You write every answer yourself" in text
    assert "1 of 3 ticked" in text
    assert "Your status" not in text  # one stage control, not two
    # the panel's stage buttons are the same action as s
    page.locator("#detail .act[data-act='set-status'][data-value='applied']").click()
    assert apps.stored()["items"][by[TWIN]]["app"] == "applied"
    assert apps.stored()["items"][f"kit:{TWIN_KIT}"]["done"] is True
    press(page, "Escape")
    # a kit with no listing has details too
    apps.goto(f"kit:{ALONE_KIT}")
    press(page, "Enter")
    assert "Later fellowship" in page.inner_text("#detail")
    assert "stage" in page.inner_text("#detail")
    press(page, "Escape")


def test_enter_on_materials_opens_the_kit_in_to_do(apps: Page) -> None:
    page = apps.page
    apps.goto(ids_of(v6_items())[TWIN])
    press(page, "ArrowRight", "ArrowRight")
    assert page.evaluate("document.activeElement.dataset.key") == "kit"
    press(page, "Enter")
    apps.until("document.querySelector('#panel-todo .kit-view')")
    assert page.evaluate("document.body.dataset.tab") == "todo"
    # P12: the kit view is headed by its program's name, as every page calls it
    assert page.inner_text("#panel-todo .kit-title") == TWIN


def test_letters_that_edit_elsewhere_do_nothing_here(apps: Page) -> None:
    by = ids_of(v6_items())
    apps.goto(by[URGENT])
    press(apps.page, "x", "o", "c")  # v18: d is "not applying" here (test_v18_browser)
    rec = apps.stored()["items"][by[URGENT]]
    assert not rec.get("star") and not rec.get("nfm")
    assert apps.cursor() == by[URGENT]
    press(apps.page, "j")
    assert apps.cursor() == f"kit:{ALONE_KIT}"
    press(apps.page, "k")
    assert apps.cursor() == by[URGENT]


def test_x_in_the_details_stars_the_program(apps: Page) -> None:
    """The details offer "x star" here as on every page, and x did nothing."""
    page, key = apps.page, ids_of(v6_items())[URGENT]
    apps.goto(key)
    press(page, "Enter")
    assert "x star" in page.inner_text("#keys")
    for on, word in ((True, "starred"), (False, "star")):
        press(page, "x")
        assert bool(apps.stored()["items"][key].get("star")) is on
        assert page.locator("#detail .act[data-act='star']").inner_text().split()[-1] == word
        assert page.evaluate("Boolean(document.activeElement.closest('#detail'))")
    press(page, "Escape")
    # a kit of your own with no listing: nothing to star, so it is not offered
    apps.goto(f"kit:{ALONE_KIT}")
    press(page, "Enter")
    assert "x star" not in page.inner_text("#keys") and "d not doing" in page.inner_text("#keys")
    press(page, "x")
    assert not apps.stored()["items"].get(f"kit:{ALONE_KIT}", {}).get("star")


def test_the_band_counts_each_group(apps: Page) -> None:
    assert apps.page.inner_text("#lens-strip .lead") == (
        "3 in progress · 1 waiting · 1 result · you write and send each one yourself"
    )


def test_without_the_server_the_listings_show_and_the_kits_say_where_they_live(
    browser: Any, site: Path
) -> None:
    p = Page(browser, (site / "index.html").as_uri(), state=apps_state())
    titles = [r["title"] for r in p.rows()]
    assert titles == [URGENT, URGENT_APPLIED, FIRST_YEARS]  # the twin is only starred
    assert p.errors == []
    p.close()
    empty = Page(
        browser,
        (site / "index.html").as_uri(),
        state={"version": 2, "items": {}, "manual": []},
        rows=False,
    )
    empty.until("document.querySelector('#panel-applications tr.empty')")
    assert "No applications yet" in empty.page.inner_text("#panel-applications")
    empty.close()


# ---- the People audit: kits matched by slug, missed deadlines folded, one Due soon row --------

SLUG_KIT = "2026-12-21-winter-research-travel-grant"  # names URGENT by its slug, no "kit" field
MISSED_KIT = "2026-12-18-missed-course"  # its deadline passed before the clock
# only generic words: they pick out "CS undergraduate research award", a different program
GENERIC_KIT = "2026-12-28-research-award"


@pytest.fixture
def served_slugs(site: Path, tmp_path: Path) -> Iterator[str]:
    local = tmp_path / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    (kits / f"{SLUG_KIT}.md").write_text(
        KIT.format(
            title="Example Org: Winter research travel grant (2026 round)",
            slug=SLUG_KIT,
            note="Dec 21",
            due="- **Due:** 2026-12-21T17:00-06:00\n",
        ),
        encoding="utf-8",
    )
    (kits / f"{MISSED_KIT}.md").write_text(
        KIT.format(
            title="Missed course",
            slug=MISSED_KIT,
            note="Dec 18",
            due="- **Due:** 2026-12-18T17:00-06:00\n",
        ),
        encoding="utf-8",
    )
    (kits / f"{GENERIC_KIT}.md").write_text(
        KIT.format(
            title="Departmental research award",
            slug=GENERIC_KIT,
            note="Dec 28",
            due="- **Due:** 2026-12-28T17:00-06:00\n",
        ),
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


def test_a_kit_is_matched_to_its_listing_by_slug_and_a_missed_one_is_folded(
    browser: Any, served_slugs: str
) -> None:
    p = Page(browser, served_slugs, state=apps_state())
    try:
        p.until("document.querySelector('#panel-applications tr[data-key=\"fold:missed\"]')")
        rows = p.rows()
        urgent = [r for r in rows if r["title"] == URGENT or "travel grant" in r["title"]]
        assert len(urgent) == 1 and urgent[0]["kit"].startswith("kit")  # one row, with its kit
        assert urgent[0]["key"] == ids_of(v6_items())[URGENT]
        # a slug of generic words is no match: the kit is its own row, not another program's
        award = ids_of(v6_items())["CS undergraduate research award"]
        assert award not in [r["key"] for r in rows]
        assert "Departmental research award" in [r["title"] for r in rows]
        fold = p.page.locator("#panel-applications tr[data-key='fold:missed']").inner_text()
        assert "Closed — missed (1)" in fold
        assert "Missed course" not in [r["title"] for r in rows]
        p.page.locator("#panel-applications tr[data-key='fold:missed'] td").click()
        press(p.page, "Enter")
        assert "Missed course" in [r["title"] for r in p.rows()]
        # the panel gives the kit's own due time for a listing with a kit, once: the listing's
        # date fact carries it now that a slug-matched kit dates its listing (P12 QA)
        key = ids_of(v6_items())[URGENT]
        p.page.locator(f'#panel-applications tr[data-key="{key}"] td.program').click()
        press(p.page, "Enter")
        p.until("document.querySelector('#detail').innerText.includes('Your kit')")
        detail = p.page.inner_text("#detail")
        assert "Dec 21, 5:00 PM CST" in detail  # DESIGN 51: "apply by", the first fact
        assert "The hour is your kit's (assumed)." in detail
        assert detail.count("5:00 PM") == 1
        # Due soon lists the program once, by its title as written
        due = p.page.locator("#due-list .due-title").all_inner_texts()
        hits = [t for t in due if "travel grant" in t.lower()]
        assert len(hits) == 1
        assert p.errors == []
    finally:
        p.close()


def test_a_source_quote_that_names_another_program_is_not_shown(
    browser: Any, tmp_path: Path
) -> None:
    out = tmp_path / "site"
    write_v6(out)

    def quotes(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == FIRST_YEARS:
                it["evidence_quote"] = "Applications for the Other Bootcamp close Jan 10."
            if it["title"] == URGENT_APPLIED:
                it["evidence_quote"] = "The Applied already award closes on Dec 21."

    patch_items(out, quotes)
    p = Page(browser, (out / "index.html").as_uri(), state=apps_state())
    try:
        for title, shown in ((FIRST_YEARS, False), (URGENT_APPLIED, True)):
            key = ids_of(v6_items())[title]
            p.page.locator(f'#panel-applications tr[data-key="{key}"] td.program').click()
            press(p.page, "Enter")
            p.until("document.querySelector('#detail').innerText.includes('Your kit')")
            assert ("Source text" in p.page.inner_text("#detail")) is shown
            press(p.page, "Escape")
        assert p.errors == []
    finally:
        p.close()


def test_due_soon_shows_each_title_whole(browser: Any, tmp_path: Path) -> None:
    # no lead, season, year or aside is cut: "Example Org: Spring 2027" never shrinks to
    # "Spring", and "Example Org: Example City 2027" never loses the org that names it
    out = tmp_path / "site"
    write_v6(out)
    titles = {
        URGENT_UNCONFIRMED: "Example Org: Spring 2027",
        URGENT_APPLIED: "Example Org: Example City 2027",
        URGENT: "Example Org: Winter research travel grant (2026 round)",
    }

    def rename(items: list[dict[str, Any]]) -> None:
        for it in items:
            it["title"] = titles.get(it["title"], it["title"])

    patch_items(out, rename)
    p = Page(browser, (out / "index.html").as_uri(), state=apps_state())
    try:
        p.until("document.querySelectorAll('#due-list .due-row').length >= 4")
        due = p.page.locator("#due-list .due-title").all_inner_texts()
        for whole in titles.values():
            assert whole in due
        assert not {"Spring", "Example City", "Winter research travel grant"} & set(due)
        assert p.errors == []
    finally:
        p.close()
