"""P8 (DESIGN 40): one set of status words. The panel's status buttons read the words the stage
column, Applications and Settings use ("not started · working · submitted · result", "drafted ·
sent · replied · meeting"), never the stored keys ("planning", "applied", "decision",
"interested", "emailed"). A rename in Settings reaches the panel, the stage column and
Applications. A program with a kit reads one stage everywhere: Applications and Opportunities
agree (the kit says you are working on it unless you marked it sent). The stored keys never
change.

Headless Chromium; the kits are served by the real local server; every non-GET /api request is
answered locally; the clock is pinned to Sat 19 Dec 2026, 18:00 in Chicago.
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
    answer_locally,
    details,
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
KITTED = "Neuroscience summer fellowship"  # a listing on file whose kit you are working on
KIT_SLUG = "2026-12-20-tomorrow-course"
RAW_KEYS = {"planning", "applied", "decision", "interested", "emailed"}

KIT = """# Tomorrow course

## At a glance

- **Deadline:** Dec 20 at 2 pm
- **Due:** 2026-12-20T14:00-06:00
- **Link:** https://example.org/tomorrow.

## Exactly what they ask

- [ ] **Statement:** 500 words, your own
"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("status-words") / "site"
    write_v6(out)

    def on_file(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == KITTED:
                it["deadline"] = "2026-12-21"
                it["deadline_kind"] = "confirmed"
                it["application"] = {"kit": KIT_SLUG + ".md"}

    patch_items(out, on_file)
    return out


def serve(site: Path, tmp_path: Path, kit: str) -> Iterator[str]:
    """The real local server over ``site`` with one kit, whose text is ``kit``."""
    local = tmp_path / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    (kits / f"{KIT_SLUG}.md").write_text(kit, encoding="utf-8")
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


@pytest.fixture
def served(site: Path, tmp_path: Path) -> Iterator[str]:
    yield from serve(site, tmp_path, KIT)


@pytest.fixture
def served_undated(site: Path, tmp_path: Path) -> Iterator[str]:
    """The same kit without its "Due:" line: it says where you are, never when."""
    undated = "".join(ln for ln in KIT.splitlines(keepends=True) if "**Due:**" not in ln)
    assert undated != KIT
    yield from serve(site, tmp_path, undated)


def read_only(route: Any) -> None:
    """Pages and GETs go through; every other /api request is answered here, never saved."""
    req = route.request
    local = req.url.startswith("http://127.0.0.1")
    if local and (req.method == "GET" or "/api" not in req.url):
        route.continue_()
    elif local:
        route.fulfill(status=200, content_type="application/json", body="{}")
    else:
        answer_locally(route)


class Page:
    """The page, once its kits are in (the server answers them after the first rows are drawn);
    ``hold_kits`` keeps that answer back until ``release_kits``."""

    def __init__(
        self, browser: Any, url: str, hash_: str, state: dict[str, Any], hold_kits: bool = False
    ) -> None:
        self.context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            reduced_motion="reduce",
            timezone_id="America/Chicago",
        )
        self.context.route("**/*", read_only)
        self.held: list[Any] = []
        if hold_kits:  # registered last, so it wins over read_only
            self.context.route("**/api/kits", self.held.append)
        self.context.add_init_script(CLIPBOARD_STUB)
        self.context.add_init_script(
            f"if (!localStorage.getItem({json.dumps(V2_KEY)})) "
            f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(state))});"
        )
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.clock.set_fixed_time(NOW)
        self.url = url
        self.page.goto(url + hash_)
        self.until("!!document.querySelector('.panel:not([hidden]) .grid tbody tr[data-nav]')")
        if hash_ in ("#deadlines", "#applications") and not hold_kits:
            self.kits_in(hash_[1:])

    def kits_in(self, panel: str = "deadlines") -> None:
        """Until the kitted program's row reads its kit. The rows are drawn first and the kits
        arrive after them, so a check made on the rows alone can read the stage before the kit."""
        stage = stage_js(panel, BY[KITTED], "stage" if panel == "applications" else "status")
        self.until(f"!['', 'not started'].includes({stage} || '')")

    def release_kits(self) -> None:
        for _ in range(200):  # the request itself may still be on its way
            if self.held:
                break
            self.page.wait_for_timeout(25)
        assert self.held
        while self.held:
            self.held.pop().continue_()

    def until(self, expr: str, tries: int = 200) -> None:
        for _ in range(tries):
            if self.page.evaluate(f"() => Boolean({expr})"):
                return
            self.page.wait_for_timeout(25)
        raise AssertionError(f"never true: {expr}")

    def show(self, hash_: str) -> None:
        self.page.evaluate(f"location.hash = '{hash_}'")
        panel = "deadlines" if hash_ == "#deadlines" else hash_[1:]
        self.until(f"document.body.dataset.tab === '{panel}'")
        self.until(f"!!document.querySelector('#panel-{panel} tbody tr[data-nav]')")

    def row_key(self) -> str:
        out: str = self.page.evaluate(
            "(() => { const r = document.activeElement.closest('tr[data-nav]');"
            " return r ? r.dataset.key : ''; })()"
        )
        return out

    def go(self, key: str) -> None:
        """The cursor onto the row ``key`` of the page showing, by arrow keys."""
        press(self.page, "Home")
        for _ in range(120):
            if self.row_key() == key:
                return
            press(self.page, "ArrowDown")
        raise AssertionError(f"the cursor never reached {key}")

    def buttons(self, kind: str) -> list[str]:
        out: list[str] = self.page.locator(
            f'#detail [data-act="set-status"][data-kind="{kind}"]'
        ).all_inner_texts()
        return [t.strip() for t in out]

    def on(self, kind: str) -> list[str]:
        out: list[str] = self.page.locator(
            f'#detail [data-act="set-status"][data-kind="{kind}"].on'
        ).all_inner_texts()
        return [t.strip() for t in out]

    def stage(self, panel: str, key: str, cell: str = "status") -> str:
        out: str = self.page.evaluate("() => " + stage_js(panel, key, cell))
        return out

    def stored(self) -> Any:
        return json.loads(self.page.evaluate(f"localStorage.getItem('{V2_KEY}') || 'null'"))

    def close(self) -> None:
        self.context.close()


@pytest.fixture
def opened(browser: Any, served: str) -> Iterator[Any]:
    pages: list[Page] = []

    def go(hash_: str = "#deadlines", state: dict[str, Any] | None = None) -> Page:
        p = Page(browser, served, hash_, state or v6_state())
        pages.append(p)
        return p

    yield go
    for p in pages:
        assert p.errors == []
        p.close()


BY = ids_of(v6_items())


def rename(p: Page, key: str, word: str) -> None:
    """Settings > Statuses: Enter on the row, type the word, Enter."""
    p.show("#settings")
    p.page.locator(f'#panel-settings tr[data-key="name-{key}"] td.value').click()
    p.page.wait_for_selector("#area-dialog:not([hidden])")
    p.page.fill("#area-name", word)
    p.page.keyboard.press("Enter")
    p.until("document.getElementById('area-dialog').hidden")


# ---- the panel reads the words, never the keys ------------------------------------------------


def test_a_programs_panel_reads_the_stage_words(opened: Any) -> None:
    p = opened()
    p.go(BY[FIRST_YEARS])  # not starred, no stage
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    words = p.buttons("app")
    assert words[0] == "not started"  # one order: from the start, as To do and Applications read
    assert {"not started", "working", "submitted", "result"} <= set(words)
    assert not RAW_KEYS.intersection(words) and "none" not in words
    assert p.on("app") == ["not started"]


def test_working_in_the_panel_is_working_in_the_stage_column(opened: Any) -> None:
    p = opened()
    key = BY[FIRST_YEARS]
    p.go(key)
    details(p.page)
    p.page.locator(
        '#detail [data-act="set-status"][data-kind="app"][data-value="planning"]'
    ).click()
    assert p.stored()["items"][key]["app"] == "planning"  # the stored key is unchanged
    p.until(stage_js("deadlines", key))
    assert p.stage("deadlines", key).startswith("working")
    assert "Marked working." in p.page.inner_text("#msg")
    assert p.on("app") == ["working"]
    assert "planning" not in p.page.inner_text("#detail")  # the dated trail too


def test_a_rename_in_settings_reaches_the_panel_the_column_and_applications(
    opened: Any,
) -> None:
    state = v6_state()
    key = BY[URGENT]
    state["items"][key] = {"app": "planning", "dates": {"planning": iso_days_ago(3)}}
    p = opened("#deadlines", state)
    rename(p, "app:planning", "drafting")
    p.show("#deadlines")
    assert p.stage("deadlines", key).startswith("drafting")
    p.go(key)
    details(p.page)
    assert "drafting" in p.buttons("app") and "working" not in p.buttons("app")
    p.show("#applications")
    assert p.stage("applications", key, "stage") == "drafting"


def test_the_people_panel_reads_the_email_words_and_the_column_agrees(opened: Any) -> None:
    p = opened("#people")
    key = BY["Azra Lindqvist"]
    p.go(key)
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"level\"]')")
    words = p.buttons("level")
    assert words[:4] == ["drafted", "sent", "replied", "meeting"]
    assert not RAW_KEYS.intersection(words)
    p.page.locator(
        '#detail [data-act="set-status"][data-kind="level"][data-value="emailed"]'
    ).click()
    assert p.stored()["items"][key]["level"] == "emailed"
    assert "Marked sent." in p.page.inner_text("#msg")
    p.until(f"document.querySelector('#panel-people tr[data-key=\"{key}\"] td.status')")
    assert p.stage("people", key).startswith("sent")
    assert p.on("level") == ["sent"]
    rename(p, "out:emailed", "written")
    p.show("#people")
    assert p.stage("people", key).startswith("written")


# ---- one stage per program: the kit's word wins everywhere ------------------------------------


def test_a_program_with_a_kit_reads_working_on_opportunities_and_applications(
    opened: Any,
) -> None:
    p = opened("#applications")
    key = BY[KITTED]
    p.until(f"document.querySelector('#panel-applications tr[data-key=\"{key}\"]')")
    assert p.stage("applications", key, "stage") == "working"
    p.show("#deadlines")
    p.until(stage_js("deadlines", key))
    assert p.stage("deadlines", key) == "working"
    p.go(key)
    details(p.page)
    assert p.on("app") == ["working"]


# ---- QA fixes (P8 QA, 2026-12-22): every choice the panel offers shows once chosen ----------

KIT_ID = "kit:" + KIT_SLUG
STAGES = ["not started", "working", "submitted", "interview", "result"]


def click_stage(p: Page, value: str) -> None:
    p.page.locator(
        f'#detail [data-act="set-status"][data-kind="app"][data-value="{value}"]'
    ).click()


def msg(p: Page) -> str:
    out: str = p.page.inner_text("#msg")
    return out


def stage_js(panel: str, key: str, cell: str = "status") -> str:
    """A JS expression: the stage a row reads, or null. P4 (DESIGN.md 36): where the stage
    column is sparse it is left out and the stage follows the item's title (".ps"), whole."""
    return f"""(() => {{
      const row = document.querySelector('#panel-{panel} tr[data-key="{key}"]');
      const td = row && row.querySelector('td.{cell}');
      if (td) return td.textContent.trim();
      const ps = '{cell}' === 'status' && row && row.querySelector('td.program .ps');
      return ps ? ps.textContent.replace(/^\\s*·\\s*/, '').trim() : null;
    }})()"""


def headings(p: Page) -> list[str]:
    out: list[str] = p.page.locator("#detail h3.d-h").all_inner_texts()
    return [h.strip() for h in out]


def test_a_program_with_a_kit_offers_no_not_started_anywhere(opened: Any) -> None:
    """A kit means you are on it, so "not started" could never show: it is not offered (the QA:
    the button said "Status cleared." while the row and panel stayed "working")."""
    p = opened()
    key = BY[KITTED]
    p.go(key)
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    assert p.buttons("app") == ["working", "submitted", "interview", "result"]
    assert p.on("app") == ["working"]
    p.show("#applications")
    p.go(key)
    press(p.page, "Enter")
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    assert p.buttons("app") == ["working", "submitted", "interview", "result"]


def test_s_on_a_program_with_a_kit_shows_every_step_it_says(opened: Any) -> None:
    """s reads the stage the page shows (the kit's), so each step changes what it says it did."""
    p = opened()
    key = BY[KITTED]
    p.go(key)
    for want in ["submitted", "result", "working", "submitted"]:
        press(p.page, "s")
        p.until(f"({stage_js('deadlines', key)} || '').startsWith({json.dumps(want)})")
        assert msg(p) == f"Marked {want}."
    assert p.stored()["items"][KIT_ID]["done"] is True  # submitted ticks the kit, as Applications


def test_s_on_a_program_without_a_kit_steps_from_not_started_and_back(opened: Any) -> None:
    p = opened()
    key = BY[FIRST_YEARS]
    p.go(key)
    seen = []
    for _ in range(4):
        press(p.page, "s")
        seen.append(msg(p))
    assert seen == ["Marked working.", "Marked submitted.", "Marked result.", "Status cleared."]
    assert p.stored()["items"].get(key, {}).get("app", "") == ""
    assert not p.stage("deadlines", key)  # cleared reads blank, not a kit's or seed's word


def test_working_in_opportunities_unticks_the_kit_as_applications_does(opened: Any) -> None:
    """The QA: once the kit was ticked, "working" in Opportunities said "Marked working." while
    every page still read "submitted". Opportunities now writes the stage the way Applications
    does: the kit's To do tick follows it."""
    state = v6_state()
    state["items"][KIT_ID] = {"done": True, "done_at": iso_days_ago(1)}
    p = opened("#deadlines", state)
    key = BY[KITTED]
    assert p.stage("deadlines", key).startswith("submitted")
    p.go(key)
    details(p.page)
    click_stage(p, "planning")
    assert msg(p) == "Marked working."
    assert not p.stored()["items"].get(KIT_ID, {}).get("done")  # a false tick is not kept
    assert p.stage("deadlines", key).startswith("working")
    assert p.on("app") == ["working"]
    click_stage(p, "applied")
    assert p.stored()["items"][KIT_ID]["done"] is True
    p.show("#applications")
    assert p.stage("applications", key, "stage") == "submitted"


@pytest.mark.parametrize("panel", [False, True])
def test_a_kit_with_no_due_line_reaches_opportunities_when_it_arrives(
    browser: Any, served_undated: str, panel: bool
) -> None:
    """The kits arrive after the first draw. Only a kit with a "Due:" line redrew Opportunities,
    so a program whose kit had none read "not started" there for good, while Applications said
    "submitted"."""
    state = v6_state()
    state["items"][KIT_ID] = {"done": True, "done_at": iso_days_ago(1)}
    p = Page(browser, served_undated, "#deadlines", state, hold_kits=True)
    key = BY[KITTED]
    assert p.stage("deadlines", key).startswith("not started")  # drawn before the kits
    p.go(key)
    if panel:
        details(p.page)
        p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    p.release_kits()
    p.kits_in()
    assert p.stage("deadlines", key).startswith("submitted")
    if panel:
        assert p.on("app") == ["submitted"]
    p.show("#applications")
    assert p.stage("applications", key, "stage") == "submitted"
    assert p.errors == []
    p.close()


def test_kits_arriving_late_leave_the_cursor_and_its_focus_on_the_row(
    browser: Any, served: str
) -> None:
    """The redraw the kits cause replaced the table and dropped the focus to the page's body: the
    cursor's row kept its mark, but a screen reader (and Tab) lost its place."""
    p = Page(browser, served, "#deadlines", v6_state(), hold_kits=True)
    key = BY[KITTED]
    p.go(key)
    assert p.row_key() == key
    p.release_kits()
    p.kits_in()
    assert p.row_key() == key
    assert p.errors == []
    p.close()


def test_not_started_without_a_kit_clears_and_shows(opened: Any) -> None:
    state = v6_state()
    key = BY[FIRST_YEARS]
    state["items"][key] = {"app": "planning", "dates": {"planning": iso_days_ago(2)}}
    p = opened("#deadlines", state)
    p.go(key)
    details(p.page)
    click_stage(p, "")
    assert msg(p) == "Status cleared."
    assert p.on("app") == ["not started"]
    # null: with the panel open the stage column has given way, and no stage follows the title
    assert not (p.stage("deadlines", key) or "").startswith("working")


def test_one_stage_control_before_and_after_the_first_mark(opened: Any) -> None:
    """The QA: an unmarked program showed "Your status" with five buttons and a dated trail; once
    marked it moved to "Stage" with four and no trail. One control, one name, one set."""
    p = opened()
    key = BY[FIRST_YEARS]
    p.go(key)
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    # P5 (DESIGN.md 37): on Opportunities the one stage row sits in the links-and-actions
    # block, which has no heading; "Your status" is gone either way
    one_row = "#detail .status-ctl:has([data-act=set-status][data-kind=app])"
    assert p.page.locator(one_row).count() == 1 and "Your status" not in headings(p)
    assert p.buttons("app") == STAGES
    click_stage(p, "planning")
    p.until("document.querySelector('#detail [data-kind=\"app\"].on')")
    assert p.page.locator(one_row).count() == 1 and "Your status" not in headings(p)
    assert p.buttons("app") == STAGES
    trail = p.page.locator("#detail .d-stage .status-ctl + .d-trail").first.inner_text()
    assert trail.startswith("working")  # the dated trail stays with the buttons


def test_interview_lights_interview_in_every_panel(opened: Any) -> None:
    """A program at interview lights "interview" on Opportunities and Applications, the word its
    cell and trail read (the QA: it lit "submitted" beside a cell reading "interview")."""
    state = v6_state()
    key = BY[URGENT]
    state["items"][key] = {
        "app": "interview",
        "dates": {
            "planning": iso_days_ago(5),
            "applied": iso_days_ago(3),
            "interview": iso_days_ago(1),
        },
    }
    p = opened("#deadlines", state)
    p.go(key)
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    assert p.on("app") == ["interview"]
    press(p.page, "Escape")
    press(p.page, "s")  # s steps past interview, as To do and Applications always did
    assert msg(p) == "Marked result."
    p.show("#applications")
    p.go(key)
    press(p.page, "Enter")
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    assert p.on("app") == ["result"]


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_stage_buttons_fit_the_panel(browser: Any, served: str, width: int) -> None:
    """The QA: five words wrapped at every width ("result" alone at 1920). With "interview" kept
    settable the row may take two lines on a narrow panel (a review item, DESIGN 40), but no
    button is cut, split or pushed outside the panel."""
    p = Page(browser, served, "#deadlines", v6_state())
    p.page.set_viewport_size({"width": width, "height": 900})
    try:
        p.go(BY[FIRST_YEARS])
        details(p.page)
        p.until("document.querySelector('#detail [data-kind=\"app\"]')")
        boxes = p.page.evaluate(
            """() => {
              const row = document.querySelector('#detail .status-ctl').getBoundingClientRect();
              return [...document.querySelectorAll('#detail [data-kind="app"]')].map(b => {
                const r = b.getBoundingClientRect();
                return {top: Math.round(r.top), h: Math.round(r.height),
                        inside: r.left >= row.left - 0.5 && r.right <= row.right + 0.5,
                        whole: b.scrollWidth <= b.clientWidth + 1};
              });
            }"""
        )
        assert len(boxes) == 5
        assert all(b["inside"] and b["whole"] for b in boxes), boxes
        assert len({b["h"] for b in boxes}) == 1, boxes  # no word breaks inside its button
        assert len({b["top"] for b in boxes}) <= 2, boxes
        assert p.errors == []
    finally:
        p.close()


# ---- QA round 2 (P8 final QA, 2026-12-22) ----------------------------------------------------


def test_a_kit_program_marked_not_doing_reads_one_stage(opened: Any) -> None:
    """The QA: d on a program with a kit moved it to Not doing, where its stage cell was blank
    ("Application: none") while its panel lit "working". The cell reads the kit's stage too."""
    p = opened()
    key = BY[KITTED]
    p.go(key)
    press(p.page, "d")
    p.page.click("#panel-deadlines tr.nd-fold td")  # listed under the Not doing fold
    p.until(stage_js("deadlines", key))
    assert p.stage("deadlines", key).startswith("working")
    cell = f'#panel-deadlines tr[data-key="{key}"] td.status'
    if p.page.locator(cell).count():  # P4: a sparse stage column is left out
        assert p.page.get_attribute(cell, "aria-label") == "Application: working"
    p.go(key)
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    assert p.on("app") == ["working"]


def test_interview_is_settable_and_lights_itself(opened: Any) -> None:
    """Dev's Opportunities panel offered "interview"; it stays settable from every program panel
    (never remove a capability), and a program at it lights "interview", the word its cell and
    trail read."""
    p = opened()
    key = BY[FIRST_YEARS]
    p.go(key)
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    assert p.buttons("app") == ["not started", "working", "submitted", "interview", "result"]
    click_stage(p, "interview")
    assert p.stored()["items"][key]["app"] == "interview"
    assert msg(p) == "Marked interview."
    assert p.on("app") == ["interview"]
    assert p.stage("deadlines", key).startswith("interview")


def test_an_empty_programs_trail_says_s_advances_the_stage(opened: Any) -> None:
    """P8 said "stage" for a program's empty trail; P5 (DESIGN.md 37) then dropped that how-to
    line from the Opportunities panel ("the buttons say what they do"). Neither word for it
    reads there now."""
    p = opened()
    p.go(BY[FIRST_YEARS])
    details(p.page)
    p.until("document.querySelector('#detail [data-kind=\"app\"]')")
    text = p.page.inner_text("#detail")
    assert "nothing yet" not in text
    assert "advances the status" not in text and "advances the stage" not in text
