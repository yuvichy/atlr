"""The pages that are not lists of people or programs (DESIGN 58): Status, You, Settings, New,
Coverage, the ? sheet, ⌘K and the keys every page shares. Each test names the decision it guards.

Headless Chromium against the real local server, with its own ``local`` folder per test. Every
person, lab, program and word of "your own" writing is invented.
"""

import json
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import ical_strict
import pytest
from research_fixture import LABS, write_research
from site_demo import lab_profile, person, program
from test_apply_details import DOC_ID, write_writing
from test_me_service import World
from v6_helpers import (
    CLIPBOARD_STUB,
    CLOCK,
    go_col,
    go_to,
    ids_of,
    launch,
    patch_items,
    press,
    write,
)

from atelier.inbox import Inbox
from atelier.me.areas import FILE_NAME, save_interest_weights
from atelier.me.rate import Person
from atelier.models import Coverage, DeadlineKind, OppType
from atelier.refresh_health import REFRESH_FILE
from atelier.server import TrackingStore, make_server

pytestmark = pytest.mark.browser

RATED, STARRED, KITES, PLAIN = "Orla Quenby", "Tamsin Holloway", "Kite Dynamics Group", "Idris Pell"
SOON, MAYBE, MISS, TIDES = "Harbor grant", "Maybe prize", "Lantern stipend", "Tides summer school"
SIZES = ((1280, 800), (1440, 900), (1920, 1080))
SUMMARY = """# Notes
## 1. Kites they cannot stop drawing
- Do kites think? [S] They built three. [I] The same question as tides.
- Tides as music. [S]
## 2. Gaps [I]
- Which kite first?
"""
RESEARCH_LINE = "How a kite finds the wind without being told where it is"


def world_items() -> list[Any]:
    def prof(name: str, **kw: Any) -> Any:
        line = lab_profile(name, f"{name} studies kites.", ("robotics",))
        return person(name, "cs", 0.5, departments=("Computer Science",), profile=line, **kw)

    def opp(title: str, day: int | None, **kw: Any) -> Any:
        kind = kw.pop("kind", DeadlineKind.REAL if day else DeadlineKind.NONE)
        due = date(2026, 12, day) if day else None
        return program(title, OppType.FUNDING, deadline=due, deadline_kind=kind, **kw)

    late = date(2026, 12, 16)
    return [
        person(RATED, "cs", 0.5, departments=("Computer Science",)),  # no profile: the rater's line
        prof(STARRED),
        replace(prof(KITES, new=True), first_seen=late),
        prof(PLAIN),
        opp(SOON, 21, new=True),
        opp(MAYBE, 24, kind=DeadlineKind.UNCONFIRMED),
        replace(opp(MISS, None, new=True), why_match="", first_seen=late),
        replace(
            opp(TIDES, 30, new=True),
            first_seen=late,
            description="A whole week on the tides of the harbor. You bring a boat.",
        ),
    ]


def shape(items: list[dict[str, Any]]) -> None:
    for i in items:
        if i["type"] == "lab":
            i["evidence"] = {
                "fit": 5 if i["title"] == RATED else 3,
                "why": "Close to your interests.",
                "ai_role": "studies",
                "ai_evidence": RESEARCH_LINE if i["title"] == RATED else "",
                "insufficient": False,
                "fields": ["CS"],
            }
            i["contact_email"] = f"{i['title'].split()[0].lower()}@example.edu"
        if i["title"] == SOON:  # 11:59 PM anywhere on Earth: 5:59 AM the next day in Chicago
            i["assessment"] = {"deadline_at": "2026-12-21T23:59:00-12:00"}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("system") / "site"
    write(
        out,
        world_items(),
        coverage=[
            Coverage("Kite faculty", "https://kites.example.edu/people", "ok", 12, "read twice"),
            Coverage("Tide faculty", "https://tides.example.edu/people", "empty", 0, ""),
            Coverage("Harbor faculty", "https://harbor.example.edu/", "failed", 0, "HTTP 500"),
        ],
        failed=["An invented feed"],
        warnings=["The feed answered late, so " + "the older copy was used and " * 6 + "kept"],
        health=["2 pages need a human click: run `atelier unblock`"],
        fit={
            "interests": [{"id": "kites", "name": "Kites", "topics": ["kites"]}],
            "exclusions": ["ledgers"],
        },
    )
    patch_items(out, shape)
    return out


@dataclass
class Run:
    page: Any
    local: Path
    url: str
    errors: list[str] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)  # addresses the page asked to open

    def text(self, tab: str) -> str:
        return str(self.page.inner_text(f"#panel-{tab}"))

    def go(self, tab: str) -> None:
        self.page.evaluate("(t) => { location.hash = '#' + t; }", tab)
        self.page.wait_for_selector(f"#panel-{tab}:not([hidden])")
        self.page.wait_for_timeout(150)

    def msg(self) -> str:
        return str(self.page.locator("#msg").text_content() or "")

    def focus(self, key: str) -> None:
        self.page.evaluate(
            "(k) => document.querySelector('.panel:not([hidden]) [data-key=\"' + k + '\"]')"
            ".closest('[data-row]').focus()",
            key,
        )

    def setting(self, key: str) -> None:
        self.page.locator(f'#panel-settings tr[data-key="{key}"] td.stop').click()


Open = Callable[..., Run]

RECORD_OPENS = """window.__opened = [];
window.open = (url) => { window.__opened.push(String(url)); return null; };"""


def stars(*titles: str) -> dict[str, Any]:
    ids = ids_of(world_items())
    at = "2026-12-10T15:00:00Z"
    return {
        "version": 2,
        "items": {ids[t]: {"star": True, "star_at": at} for t in titles},
        "manual": [],
    }


@pytest.fixture
def opened(browser: Any, site: Path, tmp_path: Path) -> Iterator[Open]:
    closers: list[Callable[[], None]] = []

    def go(
        tab: str,
        *,
        width: int = 1440,
        height: int = 900,
        scheme: str = "light",
        state: dict[str, Any] | None = None,
        setup: Callable[[Path, Any], None] | None = None,
        prefs: dict[str, Any] | None = None,
        where: Path | None = None,
        ingest: dict[str, Any] | None = None,
        block: str = "",
    ) -> Run:
        root = tmp_path / f"run{len(closers)}"
        root.mkdir()
        local = root / "local"
        me = World(root)
        me.summary = local / "me" / "summaries" / "interests.md"
        me.areas = local / FILE_NAME
        me.people = [Person(i.id, {"id": i.id}) for i in world_items()]
        service = me.service()
        store = TrackingStore(local / "tracking.json", backups=local / "backups")
        local.mkdir(exist_ok=True)
        if state:
            store.write(state)
        if setup:
            setup(local, service)
        srv = make_server(
            where or site,
            store,
            port=0,
            status_path=local / "status.json",
            inbox=Inbox(local / "inbox", ingest=lambda: ingest or {"ingested": [], "skipped": []}),
            me=service,
            weights_path=local / FILE_NAME,
            writing_dir=local / "writing" if (local / "writing").is_dir() else None,
        )
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        context = browser.new_context(
            viewport={"width": width, "height": height},
            color_scheme=scheme,
            reduced_motion="reduce",
            timezone_id="America/Chicago",
            accept_downloads=True,
        )
        url = f"http://127.0.0.1:{srv.server_address[1]}/"

        def only_ours(route: Any) -> None:
            ours = route.request.url.startswith(url) or route.request.url.startswith("blob:")
            if not ours or (block and block in route.request.url):
                route.abort()
            else:
                route.continue_()

        context.route("**/*", only_ours)
        context.add_init_script(CLIPBOARD_STUB + RECORD_OPENS)
        if prefs:
            stored = json.dumps(json.dumps(prefs))
            context.add_init_script(
                f"if (!localStorage.getItem('atelier.ui.v1')) localStorage.setItem('atelier.ui.v1', {stored});"
            )
        page = context.new_page()
        run = Run(page, local, url)
        page.on("pageerror", lambda e: run.errors.append(str(e)))
        page.clock.set_fixed_time(CLOCK)
        page.goto(f"{url}#{tab}")
        page.wait_for_selector(f"#panel-{tab}:not([hidden]) *")
        page.wait_for_timeout(400)

        def close() -> None:
            errors = list(run.errors)
            context.close()
            srv.shutdown()
            srv.server_close()
            thread.join(5)
            assert errors == []

        closers.append(close)
        return run

    yield go
    for close in closers:
        close()


def full(local: Path, service: Any) -> None:
    """A local folder with everything in it: a summary, areas, writing, a rating that moved."""
    summary = local / "me" / "summaries" / "interests.md"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(SUMMARY, encoding="utf-8")
    save_interest_weights(
        local / FILE_NAME,
        [{"name": "Kites", "weight": 1}, {"name": "Tides", "weight": 0.33}],
        ["ledgers and nothing else but ledgers, whatever they are kept for"],
    )
    write_writing(local)
    ids = ids_of(world_items())
    for day, fits in (("19", {RATED: 2, PLAIN: 5}), ("20", {RATED: 5, PLAIN: 5})):
        service.store.save_evidence(
            {
                ids[name]: {
                    "fit": fit,
                    "why": f"Now reads as {fit}.",
                    "key": day,
                    "model": "m",
                    "rated": f"2026-12-{day}T10:00:00",
                    "signals": {
                        k: {"value": True, "evidence": "e"}
                        for k in ("frontier", "cross_field", "public_presence", "builds_things")
                    },
                    "ai_role": "studies_ai",
                    "ai_evidence": "kites",
                    "fields": ["CS"],
                }
                for name, fit in fits.items()
            },
            model="m",
            rubric_key=day,
        )


# ---- the keys every page shares ------------------------------------------------------------------


def test_D079_nothing_appears_on_hover(opened: Open) -> None:
    """A tooltip had come back on every line the rater wrote; no test person had one."""
    run = opened("people", state=stars(RATED, SOON), setup=full)
    assert run.page.locator("td.research", has_text=RESEARCH_LINE).count() == 1
    for tab in (
        "people",
        "starred",
        "email",
        "todo",
        "deadlines",
        "new",
        "status",
        "you",
        "settings",
        "coverage",
    ):
        run.go(tab)
        assert run.page.locator("[title]").count() == 0, tab


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_D154_the_note_box_has_one_edge(opened: Open, scheme: str) -> None:
    run = opened("people", scheme=scheme)
    press(run.page, "ArrowDown", "n")
    style = run.page.locator("#note-editor").evaluate(
        "n => { const s = getComputedStyle(n);"
        " return [n === document.activeElement, s.outlineStyle, s.borderTopWidth, s.boxShadow]; }"
    )
    assert style[:3] == [True, "none", "1px"], style
    assert style[3] == "none", style


def test_D150_enter_steps_the_email_status_and_undo_takes_it_back(opened: Open) -> None:
    state = stars(RATED, STARRED)
    ids = ids_of(world_items())
    sent = {"level": "emailed", "dates": {"emailed": "2026-12-12T15:00:00Z"}}
    state["items"][ids[RATED]].update(sent)  # the column is there once anyone has a status
    run = opened("email", state=state)
    page = run.page
    key = ids[STARRED]
    level = (
        "(k) => (JSON.parse(localStorage.getItem('atelier.status.v2')).items[k] || {}).level || ''"
    )
    go_to(page, STARRED)
    go_col(page, "status")
    for want in ("emailed", "replied"):
        press(page, "Enter")
        assert page.evaluate(level, key) == want
        assert page.locator("#detail").is_hidden()  # it opened the details, and only s stepped it
    press(page, "ControlOrMeta+z")
    assert page.evaluate(level, key) == "emailed"


SETTING_READS = (
    "() => Array.from(document.querySelectorAll('#panel-settings tr.srow')).map(r => r.innerText)"
)


@pytest.mark.parametrize("key", ["theme", "cursor", "density", "hideDone", "ugKey", "followDays"])
def test_D083_undo_takes_back_a_setting(opened: Open, key: str) -> None:
    run = opened("settings", setup=full)
    before = run.page.evaluate(SETTING_READS)
    look = "() => document.documentElement.getAttribute('style') + document.documentElement.dataset.theme"
    was = run.page.evaluate(look)
    run.setting(key)
    assert run.page.evaluate(SETTING_READS) != before
    press(run.page, "ControlOrMeta+z")
    assert run.msg().startswith("Undid: "), run.msg()
    assert run.page.evaluate(SETTING_READS) == before and run.page.evaluate(look) == was
    press(run.page, "ControlOrMeta+Shift+z")
    assert run.page.evaluate(SETTING_READS) != before


def test_D083_undo_takes_back_the_areas_and_saves_them(opened: Open) -> None:
    run = opened("settings", setup=full)
    file = run.local / FILE_NAME
    start = json.loads(file.read_text())

    def areas() -> Any:
        run.page.wait_for_timeout(200)
        return json.loads(file.read_text())["areas"]

    run.setting("area:kites")  # high → off
    assert areas()[0]["weight"] == 0
    press(run.page, "ControlOrMeta+z")
    assert areas() == start["areas"]
    press(run.page, "d")  # remove it
    assert [a["name"] for a in areas()] == ["Tides"]
    press(run.page, "ControlOrMeta+z")
    assert areas() == start["areas"]
    assert json.loads(file.read_text())["not_interested"] == start["not_interested"]


def test_D083_undo_takes_back_the_two_people_filters(opened: Open) -> None:
    run = opened("people")
    page = run.page
    for button, choice in (("#ai-role", "builds"), ("#field", "CS")):
        was = page.inner_text(button)
        page.click(button)
        page.locator(f'#menu .opt[data-value="{choice}"]').click()
        assert page.inner_text(button) != was
        press(page, "Escape", "ControlOrMeta+z")
        assert page.inner_text(button) == was, button


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_D091_D092_the_box_says_it_can_search_by_meaning(opened: Open, width: int) -> None:
    """The hint gave way to a full toolbar at the two widths most used, so nothing said it exists."""
    run = opened("people", width=width)
    page = run.page
    hint = page.locator("#search-meaning-hint")
    assert hint.is_hidden()
    press(page, "/")
    page.keyboard.type("kites")
    assert hint.is_visible() and "by meaning" in hint.inner_text()
    box = hint.bounding_box()
    assert box["x"] >= 224 and box["x"] + box["width"] <= width
    over = page.evaluate(
        "() => ['toolbar', 'subtabs'].filter(i => { const n = document.getElementById(i);"
        " return n.scrollWidth > n.clientWidth + 1; })"
    )
    assert over == []
    page.fill("#search", "")
    assert hint.is_hidden()


# ---- Coverage ------------------------------------------------------------------------------------


def test_D072_arrows_reach_every_line_and_cell_of_coverage(opened: Open) -> None:
    run = opened("coverage")
    page = run.page
    seen: list[str] = []
    for _ in range(20):
        now = page.evaluate(
            "document.activeElement.closest('tr').innerText.trim().split(/[\\t\\n]/)[0]"
        )
        if seen and seen[-1] == now:
            break
        seen.append(now)
        press(page, "ArrowDown")
    assert seen[:2] == ["Harbor faculty", "An invented feed"]
    assert seen[2].startswith("The feed answered late")
    assert "atlr unblock" in seen[3]  # and its name is the one you type (D200)
    assert seen[4:] == ["Tide faculty", "Kite faculty"]
    cells = []
    for _ in range(3):
        cells.append(page.evaluate("document.activeElement.dataset.key"))
        press(page, "ArrowRight")
    assert cells == ["unit", "people", "note"]
    press(page, "ControlOrMeta+c")
    assert page.evaluate("window.__copied") == ["Kite faculty · 12 · read twice"]


@pytest.mark.parametrize(("width", "height"), SIZES)
def test_D075_only_the_words_are_filled_and_nothing_is_cut(
    opened: Open, width: int, height: int
) -> None:
    run = opened("coverage", width=width, height=height)
    page = run.page
    press(page, "ArrowDown")  # "An invented feed", a line of words across the table
    fill = page.evaluate(
        "() => { const s = document.activeElement; const r = s.getBoundingClientRect();"
        " return [getComputedStyle(s).backgroundColor, r.width / s.closest('tr').offsetWidth,"
        " getComputedStyle(s.closest('td')).backgroundColor]; }"
    )
    assert fill[0] != "rgba(0, 0, 0, 0)" and fill[1] < 0.4, fill
    assert fill[2] != fill[0], fill  # the cell only whispers, as its row does


# ---- nothing cut, at three widths, on every page of this file ---------------------------------------

CUT = """() => {
  const out = [];
  const sel = '.top *, .panel:not([hidden]) td, .panel:not([hidden]) .st-col *, .rail *, .keys *';
  for (const n of document.querySelectorAll(sel)) {
    if (n.closest('.sr-only, #search-example, select, textarea') || n.matches('input, svg, svg *')) continue;
    if (!n.getClientRects().length || !n.textContent.trim()) continue;
    if (n.matches('td.title, td.nwhy')) continue;  // a list's names and lines end in "…"; the panel is whole
    const s = getComputedStyle(n);
    if (s.overflowX !== 'visible' && n.scrollWidth > n.clientWidth + 1) out.push(n.className + ': ' + n.textContent.slice(0, 60));
  }
  return out; }"""

CONTRAST = """() => {
  const lum = (c) => { const [r, g, b] = c.map((v) => { v /= 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const rgb = (s) => (s.match(/[\\d.]+/g) || []).map(Number);
  const back = (n) => { for (; n; n = n.parentElement) { const c = rgb(getComputedStyle(n).backgroundColor);
    if (c.length === 3 || (c.length === 4 && c[3] === 1)) return c.slice(0, 3); }
    return [255, 255, 255]; };
  const out = [];
  for (const n of document.querySelectorAll('.app *, #pages *, .overlay:not([hidden]) *')) {
    if (!n.getClientRects().length || ![...n.childNodes].some((c) => c.nodeType === 3 && c.data.trim())) continue;
    const s = getComputedStyle(n);
    if (s.visibility === 'hidden' || n.closest('.sr-only, #search-example')) continue;
    if (n.closest('.overlay') === null && document.querySelector('.overlay:not([hidden])')) continue;
    const a = lum(rgb(s.color).slice(0, 3)); const b = lum(back(n));
    const r = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (r < 4.5) out.push([r.toFixed(2), n.className, n.textContent.slice(0, 40)]);
  }
  return out; }"""

PAGES = ("status", "you", "settings", "new", "coverage")


@pytest.mark.parametrize(("width", "height"), SIZES)
def test_D183_nothing_is_cut_or_overflows(opened: Open, width: int, height: int) -> None:
    run = opened("status", width=width, height=height, setup=full, state=stars(SOON))
    for tab in PAGES:
        run.go(tab)
        assert run.page.evaluate(CUT) == [], (tab, width)
        wide = run.page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert wide, (tab, width)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_text_of_these_pages_is_readable(opened: Open, scheme: str) -> None:
    prefs = {"open": ["writing", "tiers", "suggest", "about:0"]}
    run = opened("status", scheme=scheme, setup=full, prefs=prefs, state=stars(SOON))
    for tab in PAGES:
        run.go(tab)
        assert run.page.evaluate(CONTRAST) == [], (tab, scheme)
    press(run.page, "?")
    assert run.page.evaluate(CONTRAST) == [], ("the sheet", scheme)


def test_D177_no_sentence_repeats_down_a_page(opened: Open) -> None:
    run = opened("settings", setup=full)
    for tab in ("settings", "new"):
        run.go(tab)
        said = [
            t.strip()
            for t in run.page.locator(f"#panel-{tab} tbody td:last-child").all_inner_texts()
            if len(t.split()) >= 3
        ]
        assert len(said) == len(set(said)), sorted(said)
    assert "Matches your interests" not in run.text("new")


# ---- New -----------------------------------------------------------------------------------------


def test_D182_new_says_lab_and_the_day_once(opened: Open) -> None:
    run = opened("new")
    page = run.page
    kinds = dict(
        page.eval_on_selector_all(
            "#panel-new tr.nrow",
            "rs => rs.map(r => [r.querySelector('td.title').innerText, r.querySelector('td.otype').innerText])",
        )
    )
    assert kinds[KITES] == "lab"  # it said "person"
    heads = [" ".join(t.split()) for t in page.locator("#panel-new tr.grp").all_inner_texts()]
    assert len(heads) == 2 and all(h.startswith("Found Dec ") for h in heads), heads
    assert (
        re.search(r"\bDec \d", " ".join(page.locator("#panel-new tr.nrow").all_inner_texts()))
        is None
    )
    # the focus words are words, as "see" is, never boxes
    chip = page.locator("#lens-strip .chip.on").first
    assert chip.evaluate("c => getComputedStyle(c).borderTopWidth") == "0px"


def test_D180_no_miss_is_shown(opened: Open) -> None:
    run = opened("new")
    text = run.text("new")
    assert "no match" not in text.lower() and "outside your interests" not in text.lower()
    assert (
        "A whole week on the tides of the harbor." in text and "You bring a boat" not in text
    )  # what it is, one sentence
    row = run.page.locator("#panel-new tr.nrow", has_text=MISS)
    assert row.locator("td.nwhy").inner_text() == ""


# ---- Status --------------------------------------------------------------------------------------


def refreshed(local: Path, _: Any) -> None:
    now = datetime.now(UTC)
    last = {
        "started": (now - timedelta(minutes=9)).isoformat(),
        "finished": now.isoformat(),
        "ok": True,
        "failed_step": "",
        "error": "",
        "sources_failed": 9,
        "needs_human": 2,
    }
    (local / REFRESH_FILE).write_text(
        json.dumps({"version": 1, "last": last, "current": None, "notified": None})
    )


def test_D193_status_says_what_it_is_for_and_counts_one_way(opened: Open) -> None:
    run = opened("status", setup=refreshed)
    first = run.page.locator("#panel-status .st-col > :first-child").inner_text()
    assert first.startswith("Whether atlr’s data is fresh") and first.count(".") == 1
    text = run.text("status")
    # D195: one count of what failed, on every page, whatever number the refresh wrote down
    said = "2 failed · 1 warning"
    assert said in text.replace("\u00a0", " ")
    assert "2 pages need a human click" in text and "atlr unblock" in text
    assert "wait" not in run.page.inner_text("#h-inbox")  # nothing waits, so nothing is counted
    run.focus("data-sources")
    press(run.page, "Enter")
    assert run.page.evaluate("document.body.dataset.tab") == "coverage"
    assert said in run.page.inner_text("#tb-count")
    run.go("settings")
    assert said in run.page.inner_text('#panel-settings tr[data-key="coverage"]')


def test_D160_an_upload_says_which_page_it_got(opened: Open, tmp_path: Path) -> None:
    done = {"file": "Jobs.html", "source": "An invented job board", "page": 1, "pages": 13}
    run = opened("status", ingest={"ingested": [done], "skipped": []})
    assert "Add saved pages or screenshots" in run.text("status")
    assert "Handshake" in run.page.inner_text("#s-inbox .st-hint")  # one source among others
    saved = tmp_path / "Jobs.html"
    saved.write_text("<p>1-25 of 312</p>")
    run.page.set_input_files("#inbox-file", str(saved))
    run.page.wait_for_selector("#s-inbox .up-row.good")
    said = run.page.inner_text("#s-inbox .up-log")
    assert "read as An invented job board" in said
    assert "page 1 of 13: save the other 12 the same way" in said


def test_the_lab_lists_that_could_not_be_read_are_named(opened: Open, tmp_path: Path) -> None:
    out = tmp_path / "labs"
    write_research(out)
    run = opened("status", where=out)
    row = run.page.locator("[data-key='data-labs']").inner_text()
    assert "read" in row and "could not be" in row, row
    run.focus("data-labs")
    press(run.page, "Enter")
    names = run.page.locator("[data-key^='lablist-']")
    assert names.count() >= 1 and names.first.inner_text().strip()


# ---- not loaded is not empty -----------------------------------------------------------------------


def test_D195_not_loaded_is_not_empty(opened: Open) -> None:
    run = opened("people", block="data.js")
    page = run.page
    for tab in ("people", "deadlines", "todo"):
        run.go(tab)
        text = run.text(tab)
        assert "could not load its list" in text and "are safe" in text, (tab, text)
        assert "try again" in text
        # nothing to sort or filter, so no sorts or filters of lists that are not there
        bar = page.locator("#group, #sort, #tier, #ai-role, #field, #pin, #labs, #talks, #see")
        assert not any(b.is_visible() for b in bar.all()), tab
    counts = page.locator("#tabs .tab-n").all_text_contents()
    assert not any(c.strip() for c in counts), counts
    assert page.locator("#updated").text_content() == "list not loaded"


def test_the_foot_says_how_old_the_data_is_to_the_hour(opened: Open) -> None:
    run = opened("people", setup=refreshed)
    foot = run.page.locator("#refresh-health").inner_text()
    assert re.fullmatch(r"updated (today|yesterday) \d{1,2}:\d\d [AP]M", foot), foot


# ---- You -----------------------------------------------------------------------------------------


def test_D155_the_summary_is_your_own_words_and_asks_whether_it_is_right(opened: Open) -> None:
    run = opened("you", setup=full)
    page = run.page
    sec = page.inner_text("#y-about")
    assert page.locator(".you-col .st-sec").first.get_attribute("id") == "y-about"
    assert "Kites you cannot stop drawing" in sec
    assert "Do kites think?" in sec and "They built three" not in sec
    assert "Kites (high) · Tides (low)" in sec and "ledgers" in sec
    assert "Which kite first?" not in sec  # an open question of the writer's is not a wish of yours
    assert "How it shapes fit" in sec
    run.focus("about-0")
    press(page, "Enter")
    assert "They built three" in page.inner_text("#y-about")
    run.focus("about-confirm")
    press(page, "Enter")
    page.wait_for_function(
        "() => document.querySelector('#y-about').innerText.includes('you said this is right')"
    )
    assert json.loads((run.local / "me" / "about.json").read_text())["key"]


def test_D156_the_page_shows_who_moved_and_why(opened: Open) -> None:
    run = opened("you", setup=full)
    sec = run.page.inner_text("#y-ratings")
    assert "who moved in the rating of Dec 20: 1 person" in sec
    assert RATED in sec and "fit 2 → 5" in sec and "Now reads as 5." in sec
    assert PLAIN not in sec  # rated again, the same
    run.focus("moved-" + ids_of(world_items())[RATED])
    press(run.page, "Enter")
    assert run.page.evaluate("document.body.dataset.tab") == "people"
    assert "three steps" in _you_text(run)


def _you_text(run: Run) -> str:
    run.go("you")
    return run.text("you")


def test_D156_before_any_move_it_says_so(opened: Open) -> None:
    run = opened("you")
    assert "Nobody’s fit has moved since" in run.page.inner_text("#y-ratings")


def test_D157_past_writing_can_be_read_copied_and_opened(opened: Open) -> None:
    run = opened("you", setup=full)
    page = run.page
    fold = page.locator("#y-writing")
    assert "4 past pieces of your writing" in fold.inner_text()
    run.focus("h-writing")
    press(page, "Enter")
    text = fold.inner_text()
    assert "Essay one" in text and "3 versions" not in text
    assert "1 piece not written by you" in text and "Someone else" not in text
    run.focus("piece-" + DOC_ID)
    press(page, "Enter")
    page.wait_for_selector("#y-writing .piece-text")
    assert page.inner_text("#y-writing .piece-text") == "Body"
    press(page, "c")
    page.wait_for_function("() => window.__copied.length === 1")
    assert page.evaluate("window.__copied") == ["Body"]
    press(page, "l")
    assert page.evaluate("window.__opened") == [f"https://docs.google.com/document/d/{DOC_ID}/edit"]


def test_D157_the_panel_names_past_pieces_under_each_question(opened: Open) -> None:
    ids = ids_of(world_items())

    def asks(local: Path, _: Any) -> None:
        writing = write_writing(local)
        for name in ("application-requirements-all.json", "prompt-matches.jsonl"):
            file = writing / name
            file.write_text(file.read_text().replace("item-a", ids[SOON]))

    run = opened("deadlines", setup=asks)
    page = run.page
    page.wait_for_timeout(500)
    page.locator("#panel-deadlines tr[data-nav]", has_text=SOON).locator("td.program").click()
    press(page, "Enter")
    asked = page.locator("#detail .d-asks > li")
    asked.first.wait_for()
    first = asked.first.inner_text()
    assert "Why this program?" in first and first.count("200 words") == 1  # its limit, said once
    assert "you wrote before: Essay one" in first
    link = asked.first.locator("a").first
    assert link.get_attribute("href") == f"https://docs.google.com/document/d/{DOC_ID}/edit"
    assert "a private line" not in page.inner_text("#detail")


def test_without_a_library_there_is_no_writing_section(opened: Open) -> None:
    run = opened("you")
    assert run.page.locator("#y-writing").count() == 0
    assert "past writing" not in run.page.inner_text("#panel-you .rail")


# ---- Settings ------------------------------------------------------------------------------------


def test_D059_a_file_that_cannot_be_read_is_an_error_never_a_stand_in(opened: Open) -> None:
    broken = '{"version": 1, "areas": [{"name": "Kites"}]}'
    run = opened("settings", setup=lambda local, _: (local / FILE_NAME).write_text(broken) and None)
    text = run.text("settings")
    assert "cannot be read whole" in text and "smart filters" not in text
    assert run.page.locator('[data-key="area-add"]').count() == 0
    press(run.page, "n")
    assert run.page.locator("#area-dialog").is_hidden()
    assert (run.local / FILE_NAME).read_text() == broken


def test_D059_a_long_topic_is_counted_never_cut(opened: Open) -> None:
    run = opened("settings", setup=full)
    row = run.page.locator('#panel-settings tr[data-key="area-avoid"]')
    assert row.locator("td.value").inner_text() == "1 topic"
    assert "ledgers and nothing else but ledgers, whatever they are kept for" in row.inner_text()


def test_starred_first_is_no_setting_any_more(opened: Open) -> None:
    """D038: Starred is a section of its own, not a way to sort."""
    run = opened("settings")
    assert "Starred first" not in run.text("settings")


# ---- the ? sheet ---------------------------------------------------------------------------------


def test_D192_the_overview_is_short_and_one_key_away(opened: Open) -> None:
    run = opened("settings")
    page = run.page
    press(page, "?")
    assert "Home: what atlr does" in page.inner_text("#help-title")
    press(page, "Home")
    top = page.locator('#help .help-grp[data-page="overview"]')
    lines = top.locator("dl > div")
    assert 8 <= lines.count() <= 10
    box, last = page.locator("#help-box").bounding_box(), lines.last.bounding_box()
    assert last["y"] + last["height"] <= box["y"] + box["height"]  # all of it on one screen


def test_D174_the_sheet_and_the_page_mean_the_same_red(opened: Open) -> None:
    run = opened("people")
    red = run.page.locator("#help dl > div", has_text="red words").first.text_content() or ""
    days = run.page.evaluate("window.AtlrWhen.RED_DAYS")
    assert f"due in {days} days or less" in red


def test_D200_one_name_in_everything_you_read(opened: Open) -> None:
    prefs = {"open": ["writing", "tiers", "suggest", "orphans"]}
    run = opened("status", setup=refreshed, prefs=prefs)
    for tab in ("people", "starred", "email", "todo", "applications", "deadlines", *PAGES):
        run.go(tab)
        assert "atelier" not in run.page.inner_text("body").lower(), tab
    assert "atelier" not in (run.page.locator("#help").text_content() or "").lower()


# ---- Google Calendar, in any account --------------------------------------------------------------


def on_todo(page: Any, title: str) -> None:
    """The cursor on the To do row called ``title``, with the keys (a click would open it)."""
    press(page, "Home")
    for _ in range(12):
        if title in page.locator("#panel-todo tr.sel").inner_text():
            return
        press(page, "ArrowDown")
    raise AssertionError(f"{title} is not on To do")


def test_D147_one_deadline_opens_googles_own_page_filled_in(opened: Open) -> None:
    run = opened("todo", state=stars(SOON, MAYBE))
    page = run.page
    on_todo(page, SOON)
    assert page.evaluate("window.__opened") == []  # nothing opens until it is asked for
    page.click("#more")
    options = page.locator("#menu .opt").all_inner_texts()
    assert any(SOON in o and "Google Calendar" in o for o in options), options
    page.locator('#menu .opt[data-value="gcal-one"]').click()
    (url,) = page.evaluate("window.__opened")
    parts = urlsplit(url)
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert (parts.scheme, parts.netloc) == ("https", "calendar.google.com")
    assert q["action"] == "TEMPLATE" and q["text"] == f"{SOON} deadline"
    assert q["dates"] == "20261222T115900Z/20261222T121400Z"  # 11:59 PM anywhere on Earth
    assert "11:59 PM anywhere on Earth" in q["details"] and "do not follow" in q["details"]
    assert "pick the account" in run.msg()


def test_D147_all_deadlines_save_a_file_and_open_the_import_page(opened: Open) -> None:
    run = opened("settings", state=stars(SOON, MAYBE, TIDES))
    page = run.page
    row = page.locator('#panel-settings tr[data-key="google"]')
    assert "snapshot" in row.inner_text() and "any account" in row.inner_text()
    with page.expect_download() as got:
        run.setting("google")
    assert got.value.suggested_filename == "atlr-deadlines.ics"
    assert page.evaluate("window.__opened") == [
        "https://calendar.google.com/calendar/r/settings/export"
    ]
    cal = ical_strict.parse(Path(got.value.path()).read_bytes())
    events = {e.get("SUMMARY"): e for e in cal.all("VEVENT")}
    assert set(events) == {
        f"{SOON} deadline",
        f"{TIDES} deadline",
    }  # the unconfirmed one is left out
    assert events[f"{SOON} deadline"].get("DTSTART") == "20261222T115900Z"
    # no stated hour: a whole day, never a made-up time
    assert events[f"{TIDES} deadline"].get("DTSTART") == "20261230"
    said = run.msg()
    assert "2 deadlines saved" in said and "1 date that is not confirmed was left out" in said


def test_an_unconfirmed_deadline_says_so_in_the_event(opened: Open) -> None:
    run = opened("todo", state=stars(MAYBE))
    page = run.page
    on_todo(page, MAYBE)
    page.click("#more")
    page.locator('#menu .opt[data-value="gcal-one"]').click()
    q = parse_qs(urlsplit(page.evaluate("window.__opened")[0]).query)
    assert q["text"][0] == f"~ {MAYBE} deadline (date not confirmed)"
    assert q["dates"][0] == "20261224/20261225"


# ---- ⌘K finds labs --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "first"),
    [
        ("lantern", "Lantern Language Lab (LLL)"),
        ("lll", "Lantern Language Lab (LLL)"),
        ("tidewater", "Tidewater Autonomy Center"),
        ("quiet systems lab", "Quiet Systems Laboratory"),
    ],
)
def test_the_palette_finds_a_lab_by_name_and_acronym(
    opened: Open, tmp_path: Path, typed: str, first: str
) -> None:
    out = tmp_path / "labs"
    write_research(out)
    run = opened("people", where=out)
    press(run.page, "ControlOrMeta+k")
    run.page.keyboard.type(typed)
    top = run.page.locator("#jump-list .jump-opt").first
    assert top.locator(".jump-name").inner_text() == first
    kind = "program" if "Center" in first else "lab"
    assert kind in top.locator(".jump-kind").inner_text().split(" · ")


def test_two_labs_of_one_name_are_told_apart_and_enter_lands(opened: Open, tmp_path: Path) -> None:
    out = tmp_path / "labs"
    write_research(out)
    run = opened("status", where=out)
    page = run.page
    press(page, "ControlOrMeta+k")
    page.keyboard.type("tarwyk lab")
    notes = page.locator("#jump-list .jump-opt", has_text="Tarwyk Lab").locator(".jump-kind")
    two = notes.all_inner_texts()[:2]
    assert {n.split(" · ")[-1] for n in two} == {"Corwin Tarwyk", "Delphine Tarwyk"}
    assert all(n.startswith("Medicine · lab") for n in two), two  # its field, in a word
    page.fill("#jump-input", "perceptual tides")
    assert "TTIC" in page.locator("#jump-list .jump-kind").first.inner_text()  # not at home
    page.fill("#jump-input", "lll")
    press(page, "Enter")
    page.wait_for_function("() => document.body.dataset.tab === 'people'")
    key = page.evaluate("document.querySelector('#panel-people tr.sel').dataset")
    assert LABS["one_leader"] in (key.get("key"), key.get("parent")) or "Wren Halloway" in str(
        page.inner_text("#panel-people tr.sel")
    )
