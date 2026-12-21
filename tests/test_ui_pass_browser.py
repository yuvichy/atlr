"""The assessment on the page (2026-12-21 UI pass): exact deadline instants in the viewer's own
time zone, how open each opportunity is to a first-year, the Funded tab with its perk chips, the
"?" of a fit with not enough public information, and the design-QA nits. Headless Chromium, a
file:// site, the clock pinned to 2026-12-17 18:00 UTC (1 PM in New York)."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from site_demo import program
from v6_helpers import (
    FIRST_YEARS,
    URGENT,
    URGENT_INELIGIBLE,
    Loaded,
    details,
    launch,
    open_url,
    patch_items,
    press,
    ready,
    v6_state,
    write,
)

from atelier.models import DeadlineKind, OppType

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]

NEW_YORK = "America/New_York"
TOKYO = "Asia/Tokyo"
PASSED_TODAY = "Morning-deadline fellowship"
FUNDED_FAR = "Round-the-world travel credits award"
LOW_FIT_FUNDED = "Off-topic expenses-paid summit"
LONG_CLOSING = "Neuroscience and Astrophysics Paris research program"
MID_CLOSING = "Paris summer research program"
# catalogue-only funding (no page reading says so yet)
CAT_TRAVEL = "Invented study abroad award"
FIELD_TRAVEL = "Fellowship with a flyout"
CAT_CREDITS = "Cloud credits for student builders"
PAID_GRANT = "Undergraduate research grant"
PAID_JOB = "Paid summer internship"
DENIED_TRAVEL = "Travel-tagged program that pays nothing"
CATALOGUE_FUNDED = [CAT_TRAVEL, FIELD_TRAVEL, CAT_CREDITS, PAID_GRANT]
# the shared fixture's own paid funding programs (site_demo / site_fixtures)
PAID_FUNDING = ["Commons Undergraduate Research Scholars", "Neuroscience summer fellowship"]


def assessment(**kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "citizenship": None,
        "citizenship_quote": None,
        "confidence": "high",
        "deadline_at": None,
        "deadline_note": None,
        "deadline_text": None,
        "funded": False,
        "open_by": "code",
        "open_label": "unclear",
        "open_quote": None,
        "open_reason": "the page does not say whether first-years can apply",
        "open_score": 3,
        "perks": [],
        "provenance": "page",
        "source_url": None,
        "unreadable": None,
    }
    out.update(kw)
    return out


def perk(kind: str, quote: str, **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": kind, "quote": quote, "by": "code"}
    out.update({"value": None, "amount": None, "provider": None})
    out.update(kw)
    return out


ASSESSMENTS: dict[str, dict[str, Any]] = {
    URGENT: assessment(
        deadline_at="2026-12-21T23:59:00-12:00",
        deadline_text="Applications close December 21 at 11:59 PM AoE.",
        deadline_note="AoE is UTC-12, the last time zone on Earth",
        open_score=5,
        open_label="open to first-years",
        open_reason="the page invites first-year students",
        open_quote="First-year students are encouraged to apply.",
        funded=True,
        perks=[
            perk("travel", "Round-trip airfare is covered.", value="full"),
            perk("stipend", "Fellows receive a $1,500 stipend.", amount="$1,500"),
        ],
    ),
    URGENT_INELIGIBLE: assessment(
        open_score=1,
        open_label="not open",
        open_reason="the page shuts first-years out",
        open_quote="This program is for senior harbor professionals.",
    ),
    FIRST_YEARS: assessment(
        open_score=4,
        open_label="likely open",
        open_reason="the page says undergraduates are eligible",
        open_quote="Undergraduates are eligible.",
        confidence="low",
        provenance="web-fetch (Claude)",
    ),
    PASSED_TODAY: assessment(
        deadline_at="2026-12-17T12:00:00-05:00",
        deadline_text="Due by noon Eastern on December 17.",
    ),
    FUNDED_FAR: assessment(
        funded=True,
        open_score=4,
        open_label="likely open",
        open_reason="undergraduates are eligible",
        perks=[
            perk("credits", "Winners get $10,000 in AWS credits.", provider="AWS"),
            perk("housing", "Housing is provided on campus."),
            perk("travel", "Travel is not covered.", value="none"),
        ],
    ),
    DENIED_TRAVEL: assessment(
        perks=[perk("travel", "Travel is not covered.", value="none")],
    ),
    LOW_FIT_FUNDED: assessment(
        funded=True,
        perks=[perk("travel", "We reimburse part of your travel.", value="partial")],
    ),
}


def listed(title: str, kind: OppType, **catalogue: Any) -> Any:
    """A catalogue entry with no page reading: its funding is in its catalogue fields."""
    item = program(title, kind, deadline=date(2027, 4, 1), deadline_kind=DeadlineKind.REAL)
    return replace(item, **catalogue)


def extra_programs() -> list[Any]:
    return [
        listed(CAT_TRAVEL, OppType.FUNDING, category="travel"),
        listed(FIELD_TRAVEL, OppType.POSITION, category="fellowship", fields=("travel",)),
        listed(CAT_CREDITS, OppType.FUNDING, opp_type="credits_tools"),
        listed(PAID_GRANT, OppType.FUNDING, paid=True, opp_type="grant"),
        listed(PAID_JOB, OppType.POSITION, paid=True, opp_type="internship"),
        listed(DENIED_TRAVEL, OppType.FUNDING, category="travel"),
        program(
            MID_CLOSING,
            OppType.FUNDING,
            deadline=date(2026, 12, 20),
            deadline_kind=DeadlineKind.REAL,
        ),
        program(
            LONG_CLOSING,
            OppType.FUNDING,
            deadline=date(2026, 12, 19),
            deadline_kind=DeadlineKind.REAL,
        ),
        program(
            PASSED_TODAY,
            OppType.FUNDING,
            deadline=date(2026, 12, 17),
            deadline_kind=DeadlineKind.REAL,
        ),
        program(
            FUNDED_FAR,
            OppType.FUNDING,
            deadline=date(2027, 3, 1),
            deadline_kind=DeadlineKind.REAL,
        ),
        program(
            LOW_FIT_FUNDED,
            OppType.FUNDING,
            deadline=date(2027, 2, 1),
            deadline_kind=DeadlineKind.REAL,
            score=0.05,
            maybe=True,
        ),
    ]


THIN = "Kwame Asante"  # rated, but the text described no work: fit null, insufficient
RATED = "Azra Lindqvist"
MOVED = "Halvard Tanabe"


def assess_items(items: list[dict[str, Any]]) -> None:
    for item in items:
        if item["title"] == THIN:
            item["evidence"] = {
                "fit": None,
                "insufficient": True,
                "why": "Their page lists only a title and an office.",
                "signals": {},
            }
            item["lab_fit"] = None
        if item["title"] == RATED:
            item["evidence"] = {
                "fit": 4,
                "insufficient": False,
                "why": "Works on X.",
                "signals": {},
            }
        if item["title"] == MOVED:
            item["faculty_status"] = "moved"
            item["rank_group"] = 2
        found = ASSESSMENTS.get(item["title"])
        if found is not None:
            item["assessment"] = found
            if item["title"] == URGENT:
                item["deadline"] = "2026-12-20"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from v6_helpers import v6_items

    out = tmp_path_factory.mktemp("uipass") / "site"
    write(out, v6_items() + extra_programs())
    patch_items(out, assess_items)
    return out


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(
        query: str = "#deadlines",
        state: dict[str, Any] | None = None,
        width: int = 1440,
        tz: str = NEW_YORK,
        **kw: Any,
    ) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + query,
            state=state or v6_state(),
            width=width,
            timezone_id=tz,
            **kw,
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def cell(page: Any, title: str, key: str) -> str:
    """The text of one cell of the Opportunities row whose program cell starts with ``title``."""
    text: str = page.evaluate(
        """([title, key]) => {
          const rows = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')];
          const r = rows.find((r) => {
            const p = r.querySelector('td.program');
            return p && p.textContent.startsWith(title);
          });
          const c = r && r.querySelector('td.' + key);
          return c ? c.textContent.replace(/\\u202f/g, ' ') : '<none>';
        }""",
        [title, key],
    )
    return text


def unconfirmed_mark(page: Any, title: str, key: str) -> bool:
    """Whether the cell carries the quiet "~" (``.unc``, drawn by CSS in the left padding)."""
    found: bool = page.evaluate(
        """([title, key]) => {
          const r = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')].find(
            (r) => (r.querySelector('td.program') || {textContent: ''}).textContent.startsWith(title));
          return Boolean(r && r.querySelector('td.' + key + ' .unc'));
        }""",
        [title, key],
    )
    return found


def open_details(page: Any, title: str) -> str:
    """Put the cursor on the row with the keyboard and open its details (i)."""
    press(page, "Home")
    for _ in range(200):
        name = page.evaluate(
            "() => { const p = document.querySelector('.panel:not([hidden]) tr.sel td.program');"
            " return p ? p.textContent : ''; }"
        )
        if name.startswith(title):
            break
        press(page, "ArrowDown")
    else:
        raise AssertionError(f"{title} not reachable")
    details(page)
    page.wait_for_selector("#detail:not([hidden]) .d-body")
    text: str = page.locator("#detail").inner_text()
    return text.replace("\u202f", " ")


# ---- deadlines: the exact instant, in your own time zone --------------------------------------


def test_an_aoe_deadline_shows_as_the_next_morning_in_your_time_zone(opener: Opener) -> None:
    # anywhere on Earth is twelve hours behind UTC, so its midnight is a morning in America
    page = opener().page
    assert cell(page, URGENT, "date") == "Dec 22, 6:59 AM"
    assert cell(page, URGENT, "left") == "5d"
    tokyo = opener(tz=TOKYO).page
    assert cell(tokyo, URGENT, "date") == "Dec 22, 8:59 PM"
    # the date cell holds the whole text (nothing cut off)
    clipped = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) td.date')]"
        ".some((c) => c.scrollWidth > c.clientWidth + 1)"
    )
    assert clipped is False


def test_the_details_carry_the_deadline_sentence_and_what_was_assumed(opener: Opener) -> None:
    text = open_details(opener().page, URGENT)
    assert "Dec 22, 6:59 AM EST" in text  # your zone, named
    assert "Applications close December 21 at 11:59 PM AoE." in text
    assert "AoE is UTC-12, the last time zone on Earth" in text


def test_a_deadline_whose_hour_has_passed_today_reads_passed(opener: Opener) -> None:
    page = opener().page
    assert cell(page, PASSED_TODAY, "left") == "passed"
    # and it is not "closing this week" in the sidebar
    assert PASSED_TODAY not in page.inner_text("#due-list")


def test_a_starred_deadline_on_to_do_is_due_at_its_own_hour(opener: Opener) -> None:
    from v6_helpers import ids_of, v6_items

    state = v6_state()
    state["items"][ids_of(v6_items())[URGENT]] = {"star": True}
    page = opener("#todo", state).page
    row = page.locator("#panel-todo tr[data-nav]", has_text=URGENT)
    # P12 (DESIGN 44): the hour in your zone, in the one cell form (no zone named)
    assert "Dec 22, 6:59 AM" in row.inner_text().replace("\u202f", " ")


# ---- open to you: how open each opportunity is to a current first-year -----------------------


def test_the_open_column_shows_the_score_in_a_word(opener: Opener) -> None:
    # how open each program is for somebody in their first year
    page = opener().page
    heads = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) th')].map((t) => t.dataset.col)"
    )
    assert heads.index("open") == heads.index("program") + 1  # DESIGN 51: after the item
    assert cell(page, URGENT, "open") == "5 open"
    assert cell(page, URGENT_INELIGIBLE, "open") == "1 no"
    # P4 (DESIGN.md 36): "the page doesn't say" is a dim "–", as in People's ug column
    assert cell(page, PASSED_TODAY, "open") == "–"
    # a low-confidence reading (the quote could not be checked) carries the quiet "~"
    assert cell(page, FIRST_YEARS, "open") == "4 likely"
    assert unconfirmed_mark(page, FIRST_YEARS, "open") is True
    assert unconfirmed_mark(page, URGENT, "open") is False
    clipped = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) td.open')]"
        ".some((c) => c.scrollWidth > c.clientWidth + 1)"
    )
    assert clipped is False


def test_y_keeps_what_is_open_to_first_years_by_the_page_reading(opener: Opener) -> None:
    page = opener().page
    press(page, "y")
    shown = page.locator(".panel:not([hidden]) td.program").all_inner_texts()
    assert any(t.startswith(URGENT) for t in shown)
    assert any(t.startswith(FIRST_YEARS) for t in shown)
    assert not any(t.startswith(URGENT_INELIGIBLE) for t in shown)


def test_the_open_column_sorts_most_open_first_from_the_keyboard(opener: Opener) -> None:
    page = opener().page
    page.locator("#sort").focus()
    press(page, "Enter")
    page.wait_for_selector("#menu:not([hidden])")
    opts = [" ".join(o.split()) for o in page.locator("#menu .opt").all_inner_texts()]
    assert "open to you" in opts, opts
    press(page, *["ArrowDown"] * opts.index("open to you"), "Enter")
    first = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav] td.open')]"
        ".map((c) => c.textContent).filter(Boolean)[0]"
    )
    assert first == "5 open"


def test_the_details_say_why_with_the_page_quote(opener: Opener) -> None:
    text = open_details(opener().page, URGENT_INELIGIBLE)
    assert "Open to you" in text
    assert "1 of 5 · no" in text  # P5: under "Open to you" the line does not say "open" again
    assert "The page shuts first-years out" in text
    assert "“This program is for senior harbor professionals.”" in text
    low = open_details(opener().page, FIRST_YEARS)
    assert "4 of 5 · likely" in low and "likely open" not in low
    assert "low confidence" in low


# ---- Funded: expenses paid, free flights, credits, regardless of fit --------------------------


def shown_programs(page: Any) -> list[str]:
    out: list[str] = page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav] td.program')]"
        ".map((c) => c.firstChild ? c.firstChild.textContent : c.textContent)"
    )
    return out


def test_funded_is_a_tab_of_opportunities(opener: Opener) -> None:
    # programs that pay the trip or give credits, whatever their fit, have a tab of their own
    page = opener().page
    tabs = page.locator("#subtabs .subtab:not([hidden]) .subtab-name")
    assert tabs.all_inner_texts() == ["Opportunities", "Funded"]
    assert page.locator("#subtab-funded .subtab-n").inner_text() == "9"
    press(page, "}")
    assert page.evaluate("location.hash") == "#funded"
    assert page.locator("#subtab-funded").get_attribute("aria-selected") == "true"
    assert page.locator("#subtab-deadlines").get_attribute("aria-selected") == "false"
    shown = shown_programs(page)
    assert sorted(s.split(" · ")[0] for s in shown) == sorted(
        [URGENT, FUNDED_FAR, LOW_FIT_FUNDED, *CATALOGUE_FUNDED, *PAID_FUNDING]
    )
    # the sidebar still marks Opportunities, and { goes back
    assert page.locator("#tab-deadlines").get_attribute("aria-selected") == "true"
    press(page, "{")
    assert page.evaluate("location.hash") == "#deadlines"
    assert len(shown_programs(page)) > 3


def test_funded_ignores_the_fit_filter_and_opens_from_its_address(opener: Opener) -> None:
    page = opener("#funded").page
    assert page.locator("#subtab-funded").get_attribute("aria-selected") == "true"
    assert any(s.startswith(LOW_FIT_FUNDED) for s in shown_programs(page))
    # no "everything else" fold: every funded program is listed
    assert page.locator(".panel:not([hidden]) tr.fold-row").count() == 0
    # talks are never funded: their toggle steps aside on this tab
    assert page.locator("#talks").is_hidden()


def test_funded_rows_carry_perk_chips(opener: Opener) -> None:
    page = opener("#funded").page
    assert "perks" in page.evaluate(
        "() => [...document.querySelectorAll('.panel:not([hidden]) th')].map((t) => t.dataset.col)"
    )
    chips = page.evaluate(
        """(title) => {
          const r = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')].find(
            (r) => r.querySelector('td.program').textContent.startsWith(title));
          return [...r.querySelectorAll('td.perks .perk')].map((c) => c.textContent);
        }""",
        FUNDED_FAR,
    )
    # what it pays for, travel first; "travel is not covered" is not a perk
    assert chips == ["housing", "credits AWS"]
    urgent = page.evaluate(
        """(title) => {
          const r = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')].find(
            (r) => r.querySelector('td.program').textContent.startsWith(title));
          return [...r.querySelectorAll('td.perks .perk')].map((c) => c.textContent);
        }""",
        URGENT,
    )
    assert urgent == ["travel", "stipend $1,500"]
    partial = cell(page, LOW_FIT_FUNDED, "perks")
    assert partial == "travel (part)"


def test_the_details_say_what_it_pays_for_with_the_quotes(opener: Opener) -> None:
    text = open_details(opener("#funded").page, URGENT)
    assert "Pays for" in text
    assert "“Round-trip airfare is covered.”" in text
    assert "“Fellows receive a $1,500 stipend.”" in text


# ---- ratings: not enough public info is "?", never a low number -----------------------------


def person_cell(page: Any, name: str, key: str) -> str:
    text: str = page.evaluate(
        """([name, key]) => {
          const r = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')].find(
            (r) => (r.querySelector('td.name') || {textContent: ''}).textContent === name);
          const c = r && r.querySelector('td.' + key);
          return c ? c.textContent : '<none>';
        }""",
        [name, key],
    )
    return text


def test_a_fit_with_not_enough_public_info_is_a_question_mark(opener: Opener) -> None:
    page = opener("#people").page
    assert person_cell(page, THIN, "relevance") == "?"
    assert person_cell(page, RATED, "relevance") == "4"
    press(page, "Home")
    for _ in range(200):
        if (
            page.evaluate(
                "() => (document.querySelector('.panel:not([hidden]) tr.sel td.name') || {}).textContent"
            )
            == THIN
        ):
            break
        press(page, "ArrowDown")
    details(page)
    page.wait_for_selector("#detail:not([hidden]) .d-body")
    text = page.locator("#detail").inner_text()
    assert "not enough public info" in text
    assert "Their page lists only a title and an office." in text
    assert "Fit 1 of 5" not in text and "Relevance 1" not in text


def test_a_person_who_probably_moved_says_so_in_the_department_cell(opener: Opener) -> None:
    page = opener("#people").page
    page.locator(
        ".panel:not([hidden]) tr.fold-row", has_text="not current UChicago faculty"
    ).click()
    dept = page.evaluate(
        """(name) => {
          const r = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')].find(
            (r) => (r.querySelector('td.name') || {textContent: ''}).textContent === name);
          return r ? r.querySelector('td.dept').dataset.mark : '<none>';
        }""",
        MOVED,
    )
    # the quiet faculty word that leads the cell (drawn from data-mark), like "unverified"
    assert dept == "moved"


# ---- design QA nits -------------------------------------------------------------------------


def test_sidebar_titles_wrap_before_an_ellipsis(opener: Opener) -> None:
    """v19, revised by P7 (DESIGN.md 39): 13px titles wrap up to three lines (P7's own test
    covers the ellipsis after the third); a one-line row is 27px (5 + 17 + 5)."""
    page = opener().page
    measure = """(title) => {
          const r = [...document.querySelectorAll('#due-list .due-row')].find(
            (r) => r.querySelector('.due-title').textContent === title);
          if (!r) return null;
          const t = r.querySelector('.due-title');
          const due = document.getElementById('due').getBoundingClientRect();
          const stops = [...document.querySelectorAll('#due-list .due-row, #due-list .due-more')];
          return {lines: Math.round(t.getBoundingClientRect().height / parseFloat(getComputedStyle(t).lineHeight)),
                  cut: t.scrollHeight > t.clientHeight + 1,
                  short: Math.round(stops[0].querySelector('.due-title').getBoundingClientRect().height),
                  over: stops[stops.length - 1].getBoundingClientRect().bottom > due.bottom + 0.5};
        }"""
    mid = page.evaluate(measure, MID_CLOSING)
    assert mid is not None and mid["lines"] == 2 and mid["cut"] is False
    long = page.evaluate(measure, LONG_CLOSING)
    assert long is not None and long["lines"] == 3 and long["cut"] is False
    # a one-line title keeps its 17px (D137: a line under it says why it is there)
    assert long["short"] == 17 and long["over"] is False


@pytest.mark.parametrize("where", ["#todo", "#applications"])
def test_the_more_menu_sits_at_the_end_of_the_tab_row_on_to_do(opener: Opener, where: str) -> None:
    page = opener(where).page
    m = page.evaluate(
        """() => {
          const more = document.getElementById('more');
          const row = document.getElementById('subtabs').getBoundingClientRect();
          const b = more.getBoundingClientRect();
          return {inRow: Boolean(more.closest('#subtabs')),
                  right: row.right - b.right,
                  toolbar: document.getElementById('toolbar').getBoundingClientRect().height,
                  title: document.getElementById('page-title').textContent};
        }"""
    )
    assert m["inRow"] is True and m["right"] < 24
    assert m["toolbar"] == 0  # the row that held only "⋯" is gone
    assert m["title"] in ("To do", "Applications")  # still read out
    # the tab row's keys reach it: → past the last tab, Enter opens the menu
    page.locator("#subtab-applications").focus()
    press(page, "ArrowRight", "Enter")
    page.wait_for_selector("#menu:not([hidden])")
    press(page, "Escape")
    # P6 (DESIGN.md 38): on every page with tabs it ends the tab row (People too); on a page
    # without tabs it is back at the toolbar's end
    press(page, "1")
    assert page.evaluate("Boolean(document.getElementById('more').closest('#subtabs'))")
    page.evaluate("location.hash = '#coverage'")
    page.wait_for_selector("#panel-coverage:not([hidden])")
    assert page.evaluate("Boolean(document.getElementById('more').closest('#toolbar'))")


def test_funded_reads_the_catalogue_when_no_page_reading_says_so(opener: Opener) -> None:
    """Catalogue travel (category or field), usage credits (credits_tools) and a paid grant are
    funded; a paid job is not (its pay is a wage, not a perk); a page that says travel is not
    covered wins over the catalogue's travel tag."""
    page = opener("#funded").page
    shown = [s.split(" · ")[0] for s in shown_programs(page)]
    assert set(CATALOGUE_FUNDED) <= set(shown)
    assert PAID_JOB not in shown and DENIED_TRAVEL not in shown
    assert cell(page, CAT_TRAVEL, "perks") == "travel"
    assert cell(page, FIELD_TRAVEL, "perks") == "travel"
    assert cell(page, CAT_CREDITS, "perks") == "credits"
    assert cell(page, PAID_GRANT, "perks") == "grant"
    text = open_details(page, CAT_TRAVEL)
    assert "Pays for" in text and "from the catalogue entry" in text
