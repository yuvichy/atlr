"""P11 (DESIGN.md 43): Status and You, every number says what it is, Suggestions folds.

The page was a set of numbers that did not say what they count; the suggestions are optional and
fold. Headless Chromium against the static
site with every ``/api`` answer mocked (``/api/state``, ``/api/status``, ``/api/inbox`` and
``/api/me``); state PUTs are recorded and answered, never written anywhere."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from me_api_mock import ORIGIN, MeApi, serve, suggestion, suggestions_doc
from site_fixtures import PROGRAM_EXTRAS, extras_for, inject
from v6_helpers import launch, patch_items, press, v6_items, write

from atelier.fit import annotate, config_json, load_fit

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]

# keys in the order the old saved items list sorts them (by key)
STAR_EVIDENCE = "feed000000000a01"  # a star the data can place: same name, one person
DRAFTED = "feed000000000a02"  # an email status with a date
EMPTY = "feed000000000a03"  # nothing saved in it (an old star_at only)
STAR_ALONE = "feed000000000a04"  # a star nobody can place
REPLIED = "feed000000000a05"  # an email status, no date
HALLOWAY_LINE = "How tide pools recover after storms, and why barnacles return first"
QUENBY_LINE = "Glacier melt models; braided river sediment budgets"
HEX16 = re.compile(r"\b[0-9a-f]{16}\b")

STATUS_DOC: dict[str, Any] = {
    "state": "ok",
    "version": 1,
    "updated": "2026-12-16T09:35:00-06:00",
    "needs_you": [
        {"title": "Rope", "text": "buy forty meters."},
        {"title": "Compass", "text": "turn `n` to the north."},
        {"title": "Flags", "text": "which color flies first.", "later": True},
    ],
    "did": [{"when": "Dec 14–15", "items": ["Mended the sail.", "Oiled the winch."]}],
    "weak": {"note": "on the workbench", "items": ["The bell."]},
    "setup": [],
    "details": [],
    "problems": [],
    "refresh": {
        "state": "fresh",
        "text": "refreshed today 7:45 PM · next 9:00 AM tomorrow",
        "detail": "",
        "key": "",
    },
}


def tracking(target: str) -> dict[str, Any]:
    return {
        "version": 2,
        "items": {
            STAR_EVIDENCE: {"star": True, "star_at": "2026-12-20T09:00:00.000Z"},
            STAR_ALONE: {"star": True},
            DRAFTED: {"level": "interested", "dates": {"interested": "2026-12-17T18:00:00.000Z"}},
            REPLIED: {"level": "replied"},
            EMPTY: {"star_at": "2026-12-18T21:00:00.000Z"},
            target: {},
        },
        "manual": [],
        "stories": [],
    }


@dataclass
class Mock:
    site: Path
    target: str
    status: dict[str, Any] = field(default_factory=lambda: json.loads(json.dumps(STATUS_DOC)))
    me: MeApi = field(default_factory=MeApi)
    puts: list[dict[str, Any]] = field(default_factory=list)

    def route(self, route: Any) -> None:
        req = route.request
        path = urlparse(req.url).path
        if path == "/api/state":
            if req.method == "GET":
                route.fulfill(
                    status=200,
                    headers={"ETag": '"r0"'},
                    content_type="application/json",
                    body=json.dumps(tracking(self.target)),
                )
                return
            self.puts.append(json.loads(req.post_data_buffer or b"{}"))
            route.fulfill(status=200, headers={"ETag": f'"r{len(self.puts)}"'}, body="{}")
            return
        if path == "/api/status":
            route.fulfill(content_type="application/json", body=json.dumps(self.status))
            return
        if path == "/api/inbox":
            body = {"token": "t", "screenshots": [], "pages": 7, "max_bytes": 20000000}
            route.fulfill(content_type="application/json", body=json.dumps(body))
            return
        serve(self.site, self.me, route)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str, str]:
    out = tmp_path_factory.mktemp("p11") / "site"
    config = load_fit(ROOT / "fit.example.toml")
    items = annotate(v6_items(), config)
    person = next(i for i in items if i.type.value == "lab")
    notes = {
        STAR_EVIDENCE: {
            "name": person.title,
            "kind": "person",
            "one_liner": HALLOWAY_LINE,
            "move_to": person.id,
            "evidence": "same name",
        },
        STAR_ALONE: {
            "name": "Tobiah R. Quenby",
            "kind": "person",
            "one_liner": QUENBY_LINE,
            "move_to": None,
            "evidence": "",
        },
    }
    write(out, items, fit=config_json(config), orphans=notes)
    inject(out, extras_for(), PROGRAM_EXTRAS)

    def core_programs(rows: list[dict[str, Any]]) -> None:
        # every program core, its why the vague repeat rejected before ("AI safety: ai safety"),
        # so What you might be missing overflows and shows the why
        for row in rows:
            if row["type"] != "lab":
                row["fit_tier"], row["fit_why"] = "core", "AI safety: ai safety"

    patch_items(out, core_programs)
    return out, person.id, person.title


def open_mock(
    browser: Any, mock: Mock, tab: str, *, width: int = 1440, store: dict[str, Any] | None = None
) -> Any:
    context = browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce")
    if store is not None:
        context.add_init_script(
            f"localStorage.setItem('atelier.ui.v1', {json.dumps(json.dumps(store))});"
        )
    context.add_init_script(
        "window.__copied = []; Object.defineProperty(navigator, 'clipboard', "
        "{configurable: true, value: {writeText: (t) => { window.__copied.push(t); "
        "return Promise.resolve(); }}});"
    )
    context.route("**/*", mock.route)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{ORIGIN}/#{tab}")
    if tab == "you":
        page.wait_for_selector('.you-col[data-me="ready"]')
    else:
        page.wait_for_selector("#panel-status .st-col #s-inbox")
    page.wait_for_timeout(150)
    page.errors = errors
    return page


@pytest.fixture
def mock(built: tuple[Path, str, str]) -> Mock:
    return Mock(built[0], built[1])


def key_of(page: Any) -> str:
    value: str = page.evaluate("document.activeElement.dataset.key || ''")
    return value


def focus_key(page: Any, key: str) -> None:
    page.focus(f'[data-row][data-key="{key}"]')


# ---- every number says what it is -------------------------------------------------------------

MONTH_DAY = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Ju[nl]|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2}(?:[–-]\d{1,2})?"
    r"(?:, \d{4})?"
)
CLOCK = re.compile(r"\b\d{1,2}:\d{2}\s?(?:AM|PM)\b")
NUMBER = re.compile(r"(?<![\w.\-/:])\d[\d,]*(?:\.\d+)?(?![\w.\-/])")


def bare_numbers(text: str) -> list[str]:
    """Lines holding a number with no word after it ("5", "people · 8", "0/4988"): dates and
    clock times are words already."""
    bad = []
    for line in text.splitlines():
        rest = CLOCK.sub("", MONTH_DAY.sub("", line))
        for m in NUMBER.finditer(rest):
            after = rest[m.end() :]
            if not re.match(r"\s*(%|[A-Za-z(“‘'\"…])", after):
                bad.append(line.strip())
                break
    return bad


DUMP = """(sel) => {
  const root = document.querySelector(sel).cloneNode(true);
  // list ordinals are the list's own marks, like a table's row numbers
  root.querySelectorAll('.st-todo .n, code').forEach((n) => n.remove());
  document.body.appendChild(root);
  const t = root.innerText;
  root.remove();
  return t;
}"""


def test_status_numbers_all_say_what_they_count(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        text = page.evaluate(DUMP, "#panel-status")
        assert bare_numbers(text) == [], text
        band = page.locator("#lens-strip").inner_text()
        assert bare_numbers(band) == [], band
        rail = page.locator("#panel-status .rail").inner_text()
        assert not re.search(r"\d", rail), rail
        assert page.locator("#lens-strip kbd").count() == 0  # no key box inside a sentence
        assert page.errors == []
    finally:
        page.context.close()


def test_you_numbers_all_say_what_they_count(browser: Any, mock: Mock) -> None:
    mock.me.suggestions = suggestions_doc()
    mock.me.ratings.update(rated=38, total=40, model="claude-opus-5-6")
    page = open_mock(browser, mock, "you")
    try:
        text = page.evaluate(DUMP, "#panel-you")
        assert bare_numbers(text) == [], text
        band = page.locator("#lens-strip").inner_text()
        assert bare_numbers(band) == [], band
        rail = page.locator("#panel-you .rail").inner_text()
        assert not re.search(r"\d", rail), rail
    finally:
        page.context.close()


def test_the_bare_number_check_catches_what_the_user_could_not_read() -> None:
    assert bare_numbers("needs you 5") == ["needs you 5"]
    assert bare_numbers("people · 8") == ["people · 8"]
    assert bare_numbers("1 · 5 · 0/4988 · 753") != []
    assert (
        bare_numbers("8 people · updated Dec 17, 11:10 AM · 48% · rated by claude-opus-5-6") == []
    )


# ---- Status: the sidebar, the first line, the band ----------------------------------------------


def test_the_sidebar_counts_only_what_needs_you_now(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        assert page.locator("#count-status").inner_text() == "2 to check"  # not the orphans
    finally:
        page.context.close()
    mock.status["needs_you"] = [n | {"later": True} for n in STATUS_DOC["needs_you"]]
    page = open_mock(browser, mock, "status")
    try:
        assert page.locator("#count-status").inner_text() == ""
    finally:
        page.context.close()


def test_status_opens_on_the_last_refresh_and_its_outcome(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        # D193: first what the page is for, then the refresh, what was read and what failed
        first = page.locator("#panel-status .st-col > :first-child").inner_text()
        assert first.startswith("Whether atlr’s data is fresh"), first
        data = page.locator("#s-data").inner_text()
        assert "today 7:45 PM" in data and "next 9:00 AM tomorrow" in data
        assert page.locator("[data-key='data-clicks']").count() == 0  # nothing waits, nothing said
        assert "Nothing reported yet." not in page.locator("#panel-status").inner_text()
    finally:
        page.context.close()
    mock.status["refresh"] = {
        "state": "fresh",
        "text": "refreshed today 7:45 PM · next 9:00 AM tomorrow",
        "detail": "12 sources failed; 13 pages need a human click.",
        "key": "",
    }
    page = open_mock(browser, mock, "status")
    try:
        clicks = page.locator("[data-key='data-clicks']").inner_text()
        assert "13 pages need a human click" in clicks and "run atlr unblock" in clicks, clicks
        # D195: one count of failures, the page's own, whatever number the server's line gives
        failed = page.locator("[data-key='data-sources']").inner_text()
        assert "12" not in failed, failed
    finally:
        page.context.close()


def test_the_status_band_names_what_needs_you_in_words(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        band = page.locator("#lens-strip .lead").inner_text()
        assert "2 things need you" in band and "2 stars" in band and "2 email statuses" in band
        assert "old saved items" in band
        assert "next deadline" not in band and "To do page lists" not in band
    finally:
        page.context.close()


def test_inbox_says_what_waits(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        head = page.locator("#h-inbox").inner_text()
        assert "7 saved pages wait for the next refresh" in head
        assert "0 " not in head  # D193: what does not wait is not counted
    finally:
        page.context.close()


def test_the_calendar_link_never_breaks_mid_word_and_c_copies_it(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status", width=1280)
    try:
        sub = page.locator("#panel-status .rail-sub")
        assert sub.inner_text() == "Subscribe in Calendar\nc copies the link"
        link = sub.locator("a")
        assert link.get_attribute("href") == "webcal://127.0.0.1:8099/calendar.ics"
        # every word on one line: no word is split across two
        split = sub.evaluate(
            """(p) => { const r = document.createRange(); const t = p.querySelector('a').firstChild;
              r.selectNodeContents(t); return r.getClientRects().length; }"""
        )
        assert split == 1
        focus_key(page, "h-needs")
        press(page, "c")
        assert page.evaluate("window.__copied") == ["webcal://127.0.0.1:8099/calendar.ics"]
    finally:
        page.context.close()


def test_the_drop_row_has_no_dashed_box_at_rest(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        drop = page.locator("#inbox-drop")
        styles = drop.evaluate(
            "(d) => ['Top','Right','Bottom','Left'].map(s => getComputedStyle(d)['border' + s + 'Style'])"
        )
        assert "dashed" not in styles
        assert "Drop files here · Enter chooses them" in drop.inner_text()
        page.evaluate("document.body.classList.add('dropping')")
        assert drop.evaluate("(d) => getComputedStyle(d).outlineStyle") == "dashed"
    finally:
        page.context.close()


# ---- Status: old saved items --------------------------------------------------------------------


def test_old_saved_items_fold_to_the_end_of_status(
    browser: Any, mock: Mock, built: tuple[Path, str, str]
) -> None:
    page = open_mock(browser, mock, "status")
    try:
        secs = page.eval_on_selector_all("#panel-status .st-sec", "s => s.map(x => x.id)")
        assert secs[-1] == "s-orphans"
        head = page.locator("#h-orphans").inner_text()
        assert head.startswith("▸ 4 old saved items no longer match · Enter lists them"), head
        assert page.locator("#s-orphans .orphan").count() == 0  # folded
        labels = page.locator("#panel-status .rail-label").all_inner_texts()
        assert labels[-1] == "old saved items"
        focus_key(page, "h-orphans")
        press(page, "Enter")
        page.wait_for_selector("#s-orphans .orphan")
        assert page.locator("#h-orphans").inner_text().startswith("▾ ")
        # the empty record is not listed
        assert page.locator(f'#s-orphans [data-key="orphan-{EMPTY}"]').count() == 0
        rows = page.locator("#s-orphans .orphan")
        assert rows.count() == 4
        for n in range(rows.count()):
            primary = rows.nth(n).locator(".orphan-what").inner_text()
            assert not HEX16.search(primary), primary
        placed = page.locator(f'#s-orphans [data-key="orphan-{STAR_EVIDENCE}"]').inner_text()
        assert placed.startswith(f"starred · {built[2]} · {HALLOWAY_LINE}"), placed
        drafted = page.locator(f'#s-orphans [data-key="orphan-{DRAFTED}"]').inner_text()
        assert drafted.startswith("email status ‘drafted’ · set Dec 17"), drafted
        replied = page.locator(f'#s-orphans [data-key="orphan-{REPLIED}"]').inner_text()
        assert replied.startswith("email status ‘replied’"), replied
        # the open fold is remembered
        page.reload()
        page.wait_for_selector("#s-orphans .orphan")
    finally:
        page.context.close()


def test_a_move_is_offered_only_with_evidence_and_sends_one_put(
    browser: Any, mock: Mock, built: tuple[Path, str, str]
) -> None:
    _, target, name = built
    page = open_mock(browser, mock, "status", store={"followDays": 7, "open": ["orphans"]})
    try:
        page.wait_for_selector("#s-orphans .orphan")
        placed = page.locator(f'#s-orphans [data-key="orphan-{STAR_EVIDENCE}"]')
        assert f"Enter moves the star to {name}" in placed.inner_text()
        alone = page.locator(f'#s-orphans [data-key="orphan-{STAR_ALONE}"]').inner_text()
        assert "moves" not in alone and QUENBY_LINE in alone and "forget" in alone
        before = len(mock.puts)
        focus_key(page, f"orphan-{STAR_EVIDENCE}")
        press(page, "Enter")
        deadline = 50
        while len(mock.puts) == before and deadline:
            page.wait_for_timeout(100)
            deadline -= 1
        page.wait_for_timeout(400)
        assert len(mock.puts) == before + 1
        items = mock.puts[-1]["items"]
        assert items[target]["star"] is True
        assert STAR_EVIDENCE not in items
        assert page.locator(f'[data-key="orphan-{STAR_EVIDENCE}"]').count() == 0
        # Enter on a row with no evidence moves nothing
        focus_key(page, f"orphan-{STAR_ALONE}")
        press(page, "Enter")
        page.wait_for_timeout(700)
        assert len(mock.puts) == before + 1
    finally:
        page.context.close()


# ---- You ---------------------------------------------------------------------------------------


def you_sections(page: Any) -> list[str]:
    out: list[str] = page.eval_on_selector_all("#panel-you .st-sec", "s => s.map(x => x.id)")
    return out


def test_you_order_puts_your_materials_first_and_the_rules_last(browser: Any, mock: Mock) -> None:
    mock.me.suggestions = suggestions_doc()
    page = open_mock(browser, mock, "you")
    try:
        assert you_sections(page) == [
            "y-materials",
            "y-suggest",
            "y-interests",
            "y-exclusions",
            "y-ratings",
            "y-missing",
            "y-stories",
            "y-tiers",
        ]
        mats = page.locator("#y-materials").inner_text()
        assert mats.index("what you seem drawn to") < mats.index("add a resume")
        tiers = page.locator("#h-tiers").inner_text()
        assert tiers.startswith("▸ Rule-based order for unrated rows"), tiers
        assert page.locator("#y-tiers [data-act='tier']").count() == 0  # folded
        assert "Fit tiers" not in page.locator("#panel-you").inner_text()
    finally:
        page.context.close()


def test_suggestions_fold_to_one_line_and_the_choice_survives_a_reload(
    browser: Any, mock: Mock
) -> None:
    doc = suggestions_doc()
    doc["items"] += [
        suggestion("s4", "add_interest", "robotics"),
        suggestion("s5", "add_exclusion", "tax"),
    ]
    mock.me.suggestions = doc
    page = open_mock(browser, mock, "you")
    try:
        sec = page.locator("#y-suggest")
        assert sec.locator("[data-row]").count() == 1
        head = sec.locator("[data-row]").inner_text()
        assert head == "▸ 5 suggestions from your materials and corrections · Enter opens", head
        focus_key(page, "h-suggest")
        press(page, "Enter")
        page.wait_for_selector('#y-suggest [data-key="sug-s1"]')
        assert page.locator("#h-suggest").inner_text().startswith("▾ ")
        assert key_of(page) == "h-suggest"
        page.wait_for_timeout(100)
        page.reload()
        page.wait_for_selector('.you-col[data-me="ready"]')
        page.wait_for_selector('#y-suggest [data-key="sug-s1"]')
        focus_key(page, "h-suggest")
        press(page, "Enter")
        page.wait_for_timeout(100)
        assert page.locator('#y-suggest [data-key="sug-s1"]').count() == 0
    finally:
        page.context.close()


def test_each_interest_shows_its_first_terms_and_names_the_rest(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "you", width=1280)
    try:
        mores = page.locator("#y-interests .terms-more")
        assert mores.count() >= 1
        text = mores.first.inner_text()
        assert re.fullmatch(r"… \d+ more terms? · Enter shows them", text), text
        # each is one line of words at the narrowest width (no word stacked under another)
        lines = """(e) => { const r = document.createRange(); r.selectNodeContents(e);
          return new Set(Array.from(r.getClientRects()).map((x) => Math.round(x.top))).size; }"""
        assert mores.first.evaluate(lines) == 1
        for first in page.locator("#y-interests [data-act='interest'] .first").all():
            assert first.evaluate(lines) == 1, first.inner_text()
        key = mores.first.get_attribute("data-key")
        interest = page.locator(f'[data-key="interest-{key[len("terms-") :]}"] .first')
        short = interest.inner_text()
        focus_key(page, key)
        press(page, "Enter")
        page.wait_for_timeout(100)
        assert key_of(page) == key
        assert page.locator(f'[data-key="{key}"]').inner_text() == "fewer terms · Enter folds them"
        assert len(interest.inner_text()) > len(short)
        page.reload()
        page.wait_for_selector('.you-col[data-me="ready"]')
        assert page.locator(f'[data-key="{key}"]').inner_text() == "fewer terms · Enter folds them"
    finally:
        page.context.close()


def test_you_names_no_model_by_a_literal_and_no_vague_why(browser: Any, mock: Mock) -> None:
    mock.me.ratings.update(
        rated=38,
        total=40,
        model="claude-opus-5-6",
        calibration={
            "reference": "claude-opus-5-6",
            "candidate": "claude-sonnet-5-6",
            "candidate_misses": 1,
            "reference_high": 12,
            "n": 40,
            "chosen": "claude-sonnet-5-6",
        },
    )
    page = open_mock(browser, mock, "you", store={"followDays": 7, "open": ["tiers"]})
    try:
        text = page.locator("#panel-you").inner_text()
        assert "Haiku" not in text and "Sonnet" not in text
        assert "claude-sonnet-5-6 missed 1 of the 12 people" in text
        missing = page.locator("#y-missing").inner_text()
        assert " left" not in missing and "AI safety: ai safety" not in missing
        assert "AI safety" in missing
        for why in page.locator("#y-missing .you-item .first").all_inner_texts():
            m = re.search(r"([^·]+): ([^·,]+)", why)
            if m:
                assert m.group(1).strip().lower() != m.group(2).strip().lower(), why
    finally:
        page.context.close()


def test_the_programs_overflow_opens_opportunities_on_the_closest(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "you")
    try:
        more = page.locator('[data-key="miss-more-g"]')
        assert more.inner_text().endswith("more, in Opportunities (Enter)")
        focus_key(page, "miss-more-g")
        press(page, "Enter")
        page.wait_for_selector("#panel-deadlines:not([hidden])")
        assert page.evaluate("location.hash") == "#deadlines"
        # D033: nothing is rated here, and the rules' closest stand at 3
        assert page.locator("#tier").inner_text() == "fit: 3 and up ▾"
    finally:
        page.context.close()


def test_the_you_band_names_one_next_step(browser: Any, mock: Mock) -> None:
    mock.me.suggestions = suggestions_doc()  # a profile, not approved yet
    page = open_mock(browser, mock, "you")
    try:
        band = page.locator("#lens-strip .lead").inner_text()
        assert band == "Next: approve your profile so ratings can use it"
        assert "rule-based" not in band
    finally:
        page.context.close()
    mock.me.suggestions = {**suggestions_doc(), "profile_approved": True}
    mock.me.ratings.update(rated=40, total=40)
    page = open_mock(browser, mock, "you")
    try:
        assert page.locator("#lens-strip .lead").inner_text() == ""
    finally:
        page.context.close()


# ---- QA round 1 (P11): keyboard flow, one count once, evidence in words -------------------------


def wait_puts(page: Any, mock: Mock, before: int) -> None:
    deadline = 50
    while len(mock.puts) == before and deadline:
        page.wait_for_timeout(100)
        deadline -= 1
    page.wait_for_timeout(300)


def test_after_a_move_the_cursor_stays_on_the_next_old_saved_item(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status", store={"followDays": 7, "open": ["orphans"]})
    try:
        page.wait_for_selector("#s-orphans .orphan")
        focus_key(page, f"orphan-{STAR_EVIDENCE}")
        before = len(mock.puts)
        press(page, "Enter")
        wait_puts(page, mock, before)
        assert len(mock.puts) == before + 1
        # the next row of the same list, not the page's first row
        assert key_of(page) == f"orphan-{DRAFTED}"
        assert page.evaluate("document.activeElement.matches(':focus')")
    finally:
        page.context.close()


def test_d_forgets_an_old_saved_item_and_the_cursor_moves_on(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status", store={"followDays": 7, "open": ["orphans"]})
    try:
        page.wait_for_selector("#s-orphans .orphan")
        assert "d forget" in page.locator("#keys").inner_text()
        before = len(mock.puts)
        focus_key(page, f"orphan-{STAR_ALONE}")
        press(page, "d")
        wait_puts(page, mock, before)
        assert len(mock.puts) == before + 1
        assert STAR_ALONE not in mock.puts[-1]["items"]
        assert page.locator(f'[data-key="forgotten-{STAR_ALONE}"]').count() == 1
        assert key_of(page) == f"orphan-{REPLIED}"
        # the last one: the cursor goes to the one before it
        press(page, "d")
        wait_puts(page, mock, before + 1)
        assert key_of(page) == f"orphan-{DRAFTED}"
        # d on a row that is not an old saved item changes nothing
        n = len(mock.puts)
        focus_key(page, "h-inbox")
        press(page, "d")
        page.wait_for_timeout(400)
        assert len(mock.puts) == n
        # Enter on a forgotten row restores it, and the cursor stays on it
        focus_key(page, f"forgotten-{STAR_ALONE}")
        press(page, "Enter")
        wait_puts(page, mock, n)
        assert mock.puts[-1]["items"][STAR_ALONE]["star"] is True
        assert key_of(page) == f"orphan-{STAR_ALONE}"
    finally:
        page.context.close()


def test_with_every_old_item_moved_or_forgotten_the_cursor_lands_on_the_fold(
    browser: Any, mock: Mock
) -> None:
    page = open_mock(browser, mock, "status", store={"followDays": 7, "open": ["orphans"]})
    try:
        page.wait_for_selector("#s-orphans .orphan")
        focus_key(page, f"orphan-{STAR_EVIDENCE}")
        press(page, "Enter")
        for _ in range(3):
            press(page, "d")
            page.wait_for_timeout(150)
        assert page.locator("#s-orphans .orphan:not(.forgotten)").count() == 0
        assert key_of(page) == "h-orphans"
    finally:
        page.context.close()


def test_enter_without_evidence_names_a_key_not_a_button(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status", store={"followDays": 7, "open": ["orphans"]})
    try:
        page.wait_for_selector("#s-orphans .orphan")
        focus_key(page, f"orphan-{STAR_ALONE}")
        press(page, "Enter")
        page.wait_for_timeout(200)
        said = page.locator("#msg").inner_text()
        assert "button" not in said and "d forgets it" in said, said
    finally:
        page.context.close()


def test_the_ratings_count_is_said_once(browser: Any, mock: Mock) -> None:
    """Combined QA (DESIGN 50): the rater counts people and open programs, so the line says so
    ("5324 of 5364 people rated" sat over a People page of 3,070)."""
    mock.me.ratings.update(rated=38, total=40, model="claude-opus-5-6")
    page = open_mock(browser, mock, "you")
    try:
        assert page.locator("#h-ratings").inner_text() == "Ratings"
        text = page.locator("#y-ratings").inner_text()
        assert text.count("38 of 40") == 1, text
        assert "38 of 40 people and programs rated" in text
    finally:
        page.context.close()


def test_the_rule_based_fold_names_its_file_only(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "you", store={"followDays": 7, "open": ["tiers"]})
    try:
        assert page.locator("#h-tiers .st-meta").inner_text() == "fit.toml"
    finally:
        page.context.close()


def test_both_overflow_lines_say_enter(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "you")
    try:
        more = page.locator('[data-key="miss-more-g"]').inner_text()
        assert more.endswith("more, in Opportunities (Enter)"), more
    finally:
        page.context.close()


def test_the_band_calls_old_saved_items_by_their_name(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        band = page.locator("#lens-strip .lead").inner_text()
        assert "lost their person · see old saved items below" in band, band
    finally:
        page.context.close()


def test_the_first_line_says_where_to_look_and_breaks_only_between_parts(
    browser: Any, mock: Mock
) -> None:
    mock.status["refresh"] = {
        "state": "fresh",
        "text": "refreshed yesterday 8:58 PM · next 9:00 AM today",
        "detail": "12 sources failed; 13 pages need a human click.",
        "key": "",
    }
    for width in (1280, 1440, 1920):
        page = open_mock(browser, mock, "status", width=width)
        try:
            top = page.locator("#s-data")
            text = top.inner_text().replace("\n", " ")
            assert "13 pages need a human click\u00a0· run atlr unblock" in text, text
            # each part is one line: a break falls only after a "·"
            for part in top.locator(".st-part").all():
                tops = part.evaluate(
                    """(e) => { const r = document.createRange(); r.selectNodeContents(e);
                      return new Set(Array.from(r.getClientRects()).map((x) =>
                        Math.round(x.top))).size; }"""
                )
                assert tops == 1, (width, part.inner_text())
            heights = {round(r.bounding_box()["height"]) for r in top.locator(".st-fact").all()}
            assert heights == {32}, heights  # each fact on one line, on the row height of a list
        finally:
            page.context.close()


def test_the_drop_row_lines_up_and_takes_the_cursor_like_any_row(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status")
    try:
        # the first letter's x (P3's title span carries the fill's padding, not the text)
        x = """(e) => { const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
          const r = document.createRange(); r.selectNodeContents(w.nextNode());
          return Math.round(r.getClientRects()[0].left); }"""
        drop_x = page.locator("#inbox-drop .drop-main").evaluate(x)
        note_x = page.locator("#s-inbox .st-note, #s-inbox .st-hint").first.evaluate(x)
        assert drop_x == note_x
        focus_key(page, "inbox-drop")
        sides = page.locator("#inbox-drop").evaluate(
            """(d) => { const s = getComputedStyle(d);
              return [s.borderTopWidth, s.borderLeftWidth, s.borderRightWidth]; }"""
        )
        assert sides == ["0px", "0px", "0px"], sides
        page.evaluate("document.body.classList.add('dropping')")
        assert (
            page.locator("#inbox-drop").evaluate("(d) => getComputedStyle(d).outlineStyle")
            == "dashed"
        )
        assert page.locator("#inbox-drop .drop-main").evaluate(x) == drop_x  # no shift
    finally:
        page.context.close()


def test_k_back_to_the_first_section_shows_the_first_line_whole(browser: Any, mock: Mock) -> None:
    page = open_mock(browser, mock, "status", store={"followDays": 7, "open": ["orphans"]})
    try:
        page.set_viewport_size({"width": 1440, "height": 600})
        page.wait_for_timeout(100)
        press(page, "End")
        page.wait_for_timeout(200)
        for _ in range(6):
            press(page, "k")
        page.wait_for_timeout(200)
        top = page.locator("#panel-status .st-top").evaluate("(e) => e.getBoundingClientRect().top")
        band = page.locator("#lens-strip").evaluate("(e) => e.getBoundingClientRect().bottom")
        assert top >= band, (top, band)
    finally:
        page.context.close()


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_settings_values_are_whole(browser: Any, mock: Mock, width: int) -> None:
    """Combined QA (DESIGN 50): "refreshed today 9:25am…" in Settings' fixed 200px "now"
    column at every width; "· next 9:00am tomorrow" never showed. And the interest areas'
    explanation row was cut at 1280."""
    page = open_mock(browser, mock, "status", width=width)
    try:
        page.evaluate("() => document.body.focus()")
        press(page, ",")
        page.wait_for_function(
            "() => (document.querySelector('#panel-settings tr[data-key=\"refresh\"]')"
            " || {textContent: ''}).textContent.includes('next 9:00 AM tomorrow')"
        )
        # re-QA: the now column says when (371px wide with the whole line, 13 "about" cells cut
        # beside "on" and "7 days"); the about column says what comes next, and wraps
        row = page.locator('#panel-settings tr[data-key="refresh"]')
        assert row.locator("td.value").inner_text() == "refreshed today 7:45 PM"
        assert row.locator("td.dim").inner_text().startswith("next 9:00 AM tomorrow · Enter")
        now = page.locator("#panel-settings th").nth(1).evaluate("(t) => t.offsetWidth")
        assert now <= 240, now
        cut = page.evaluate(
            """() => Array.from(document.querySelectorAll('#panel-settings td'))
                  .filter((td) => td.scrollWidth > td.clientWidth + 1).map((td) => td.textContent)"""
        )
        assert cut == []
    finally:
        page.context.close()


REFRESHES = [
    (
        "refreshing now (light: update deadlines)",
        "refreshing now",
        "at the step “light: update deadlines”",
    ),
    ("last refresh failed at write site", "last refresh failed", "at the step “write site”"),
    ("last refresh stopped during rank", "last refresh stopped", "during the step “rank”"),
    ("not refreshed for 3 days", "not refreshed for 3 days", "Enter opens the coverage report"),
]


@pytest.mark.parametrize(("text", "when", "about"), REFRESHES)
def test_settings_now_stays_narrow_while_a_refresh_runs(
    browser: Any, mock: Mock, text: str, when: str, about: str
) -> None:
    """Re-QA 2: during a refresh the value is "refreshing now (light: update deadlines)", with
    no " · " to split on, so the now column grew to 332px (400 in another run) and about 13
    about cells wrapped at 1280. The step goes to the about column, as a failed step does."""
    mock.status["refresh"] = {"state": "running", "text": text, "detail": "", "key": ""}
    page = open_mock(browser, mock, "status", width=1280)
    try:
        page.evaluate("() => document.body.focus()")
        press(page, ",")
        row = page.locator('#panel-settings tr[data-key="refresh"]')
        page.wait_for_function(
            "(w) => (document.querySelector('#panel-settings tr[data-key=\"refresh\"] td.value')"
            " || {textContent: ''}).textContent === w",
            arg=when,
        )
        assert row.locator("td.dim").inner_text().startswith(about), row.inner_text()
        now = page.locator("#panel-settings th").nth(1).evaluate("(t) => t.offsetWidth")
        assert now <= 210, now  # the stale line is 206px; the running one was 332
        tall = page.evaluate(
            """() => Array.from(document.querySelectorAll('#panel-settings tr[data-key="refresh"]'))
                  .map((tr) => tr.getBoundingClientRect().height)"""
        )
        assert all(h < 40 for h in tall), tall
    finally:
        page.context.close()
