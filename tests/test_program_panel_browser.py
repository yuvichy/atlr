"""Design P5: the program panel says why a program is here once, with no copy errors, in the
person panel's order, and PgUp/PgDn read it from the keyboard (headless Chromium, synthetic
world; every name is a placeholder).

What this encodes: repetition that does not matter goes, the arrow keys reach everything, and every
line has a reason. A program had three "why" blocks (Why they fit, Why Claude
picked it, Why listed), "today left", "for 1 people" and how-to lines under its buttons.
"""

import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from site_demo import lab_profile, person, program
from v6_helpers import Loaded, launch, open_url, patch_items, press, ready, write

from atelier.models import DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser

PICK = "Example Safety Fellowship"  # Claude's pick: rec_why and why_match, a long panel
TALK = "Example Reasoning Hackathon"  # an event on the clock's day
ROUTE = "Example Summer Grant"  # a funding route for exactly one person
PLAIN = "Example Plain Internship"  # not a pick: why_match only
OUTSIDE = "Example Biology Program"  # maybe: "Mostly outside your interests (biology)"
APPLIED = "Example Applied Course"  # one of your applications: its Stage block
PROF = "Casey Holloway"  # a person with p6's panel (a professor with a lab page)
NOMATCH = "Example Policy Program"  # "No match with your interests", with a field
QUANTUM = "Example Quantum School"  # a pick whose lens repeats one of the matched interests
TRAVEL = "Example Travel Award"  # a pick with a lowercase lens and no match
PAGES = "Example Course Series"  # four source pages: one twice, three with one label
UCPAGES = "Example Campus Lab Program"  # two campus pages (no domain shown) with one label
LIKEPAGES = "Example Yearly Grant"  # two pages whose paths end alike
WWWPAGES = "Example Exchange Program"  # two pages on one site, one with "www."
NOFRONT = "Example Lab Fellowship"  # two long pages on one site, neither its front page
PREFIX = "Example School Course"  # pages whose paths' last parts share their first words
DEEP = "Example Deep Dive Program"  # the first's slug begins like the second's whole slug
ECHO = "Example Neuroscience Course"  # its field is all among the matched interests

PICK_WHY = "AI safety · first-year eligible · funded · closes Jan 10"
PICK_MATCH = "Matches your interests: ai, machine learning"
RULES = tuple(f"Enrolled at a US college, rule {n}" for n in range(1, 31))


def world() -> list[Opportunity]:
    return [
        program(
            PICK,
            OppType.POSITION,
            deadline=date(2027, 1, 10),
            deadline_kind=DeadlineKind.REAL,
            paid=True,
            restrictions=RULES,
            score=0.9,
        ),
        program(
            TALK,
            OppType.EVENT,
            deadline=date(2026, 12, 17),
            deadline_kind=DeadlineKind.REAL,
            score=0.8,
        ),
        program(
            ROUTE,
            OppType.FUNDING,
            deadline=date(2027, 2, 1),
            deadline_kind=DeadlineKind.REAL,
            paid=True,
            restrictions=RULES,  # long prose between the top and its funding route's button
            score=0.6,
        ),
        program(
            PLAIN,
            OppType.POSITION,
            deadline=date(2027, 3, 1),
            deadline_kind=DeadlineKind.REAL,
            fields=("physics", "travel"),
            score=0.5,
        ),
        program(
            OUTSIDE,
            OppType.POSITION,
            deadline=date(2027, 3, 2),
            deadline_kind=DeadlineKind.REAL,
            fields=("biology", "travel"),
            score=0.2,
            maybe=True,
        ),
        program(
            NOMATCH,
            OppType.POSITION,
            deadline=date(2027, 3, 4),
            deadline_kind=DeadlineKind.REAL,
            fields=("public policy", "travel"),
            score=0.1,
        ),
        program(
            QUANTUM,
            OppType.POSITION,
            deadline=date(2027, 3, 5),
            deadline_kind=DeadlineKind.REAL,
            score=0.5,
        ),
        program(
            TRAVEL,
            OppType.FUNDING,
            deadline=date(2027, 3, 6),
            deadline_kind=DeadlineKind.REAL,
            score=0.3,
        ),
        program(
            PAGES,
            OppType.POSITION,
            deadline=date(2027, 3, 7),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
        program(
            LIKEPAGES,
            OppType.FUNDING,
            deadline=date(2027, 3, 9),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
        program(
            WWWPAGES,
            OppType.POSITION,
            deadline=date(2027, 3, 10),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
        program(
            NOFRONT,
            OppType.POSITION,
            deadline=date(2027, 3, 11),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
        program(
            PREFIX,
            OppType.POSITION,
            deadline=date(2027, 3, 12),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
        program(
            DEEP,
            OppType.POSITION,
            deadline=date(2027, 3, 14),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
        program(
            ECHO,
            OppType.POSITION,
            deadline=date(2027, 3, 13),
            deadline_kind=DeadlineKind.REAL,
            fields=("Neuroscience", "robotics"),
            score=0.4,
        ),
        program(
            UCPAGES,
            OppType.POSITION,
            deadline=date(2027, 3, 8),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
        program(
            APPLIED,
            OppType.POSITION,
            deadline=date(2027, 3, 3),
            deadline_kind=DeadlineKind.REAL,
            score=0.6,
        ),
        person(
            PROF,
            "cs",
            0.9,
            departments=("Computer Science",),
            profile=lab_profile(
                PROF,
                "Human and AI collaboration.",
                ("machine learning",),
                undergrad_policy="welcomes",
                undergrad_quote="We welcome undergraduates.",
                undergrad_quote_url="https://hollowaylab.example.edu/join",
            ),
        ),
    ]


def shape(items: list[dict[str, Any]]) -> None:
    ids = {i["title"]: i["id"] for i in items}
    for item in items:
        t = item["title"]
        if t == PICK:
            item["rec_level"] = "red"
            item["first_year"] = "yes"
            item["rec_why"] = PICK_WHY
            item["why_match"] = PICK_MATCH
            item["evidence"] = {
                "fit": 4,
                "why": "Safety research with mentors.",
                "fields": ["research", "policy"],
                "insufficient": False,
            }
        elif t == TALK:
            item["rec_level"] = "yellow"
            item["rec_why"] = "ML · on Dec 17"
            item["why_match"] = PICK_MATCH
            item["assessment"] = {"open_score": 4, "open_label": "likely open"}
        elif t == PLAIN:
            item["why_match"] = "Matches your interests: physics"
            item["assessment"] = {"open_score": 1, "open_label": "not open"}
        elif t == ROUTE:
            item["assessment"] = {"open_score": 5, "open_label": "open to first-years"}
        elif t == NOMATCH:
            item["why_match"] = "No match with your interests"
        elif t == QUANTUM:
            item["rec_level"] = "yellow"
            item["rec_why"] = "quantum · funded"
            item["why_match"] = "Matches your interests: physics, quantum optics, quantum"
        elif t == TRAVEL:
            item["rec_level"] = "yellow"
            item["rec_why"] = "funded travel · first-year eligible"
            item["why_match"] = "No match with your interests"
        elif t == PAGES:
            item["source_urls"] = [
                "https://courses.example.org/courses/safety-project",
                "https://courses.example.org/courses/safety",
                "https://courses.example.org/",
                "https://www.courses.example.org/courses/safety-project/",
            ]
        elif t == LIKEPAGES:
            item["source_urls"] = [
                "https://grants.example.org/2026/apply",
                "https://grants.example.org/2027/apply",
            ]
        elif t == WWWPAGES:
            item["source_urls"] = [
                "https://exchange.example.org/summer/overview",
                "https://www.exchange.example.org/summer/",
            ]
        elif t == NOFRONT:
            item["source_urls"] = [
                "https://lab.example.org/scholars/deep-lab",
                "https://lab.example.org/interns/summer-research-fellows-program",
                "https://lab.example.org/interns/summer-research-scholars",
            ]
        elif t == PREFIX:
            item["source_urls"] = [
                "https://school.example.org/courses/applied-safety-project",
                "https://school.example.org/courses/applied-safety",
                "https://school.example.org/",
            ]
        elif t == DEEP:
            item["source_urls"] = [
                "https://deep.example.org/crew/deep-dive-guide",
                "https://deep.example.org/programs/deep-dive",
            ]
        elif t == ECHO:
            item["why_match"] = "Matches your interests: robotics, neuroscience, ai"
        elif t == UCPAGES:
            item["source_urls"] = [
                "https://physics.uchicago.edu/research/summer/",
                "https://physics.uchicago.edu/research/summer/apply",
            ]
        elif t == APPLIED:
            item["application"] = {"url": "https://forms.example.org/applied"}
            item["stage"] = "working"
            item["why_match"] = "Matches your interests: ai"
        elif t == OUTSIDE:
            item["why_match"] = "Mostly outside your interests (biology)"
        elif t == PROF:
            item["faculty_status"] = "core"
            item["evidence"] = {
                "fit": 5,
                "why": "Studies how people and AI work together.",
                "ai_role": "uses_ai",
                "ai_evidence": "human-AI teams",
                "insufficient": False,
            }
            item["extras"] = {"funding_routes": [ids[ROUTE]]}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("program-panel") / "site"
    write(out, world())
    patch_items(out, shape)
    return out


def load(browser: Any, site: Path, tab: str = "deadlines") -> Loaded:
    run = open_url(browser, (site / "index.html").as_uri() + "#" + tab)
    ready(run.page)
    return run


def open_panel(page: Any, title: str) -> None:
    page.fill("#search", title)
    page.wait_for_timeout(250)
    row = page.locator(f'.panel:not([hidden]) tr[data-nav]:has-text("{title}")').first
    row.locator("td.program, td.name").first.click()
    if not page.locator("#detail .d-title").count():
        press(page, "Enter")  # the panel is closed until Enter (or i / space)
    page.wait_for_selector("#detail .d-title")
    assert title in page.locator("#detail .d-title").inner_text()


def heads(page: Any) -> list[str]:
    out: list[str] = page.locator("#detail h3.d-h").all_text_contents()
    return out


def section(page: Any, head: str) -> str:
    text: str = page.evaluate(
        """(head) => { const h = [...document.querySelectorAll('#detail h3.d-h')]
             .find(n => n.textContent === head);
           return h ? h.parentElement.innerText.slice(h.innerText.length) : null; }""",
        head,
    )
    return text


# The order of the panel's blocks: the actions block has no heading, so it is named here.
ORDER = """() => [...document.querySelectorAll('#detail .d-body > *')].map(n =>
  n.classList.contains('d-acts') ? 'ACTS' : (n.querySelector(':scope > h3.d-h') || {}).textContent
    || n.tagName)"""

STOP = {"your", "you", "the", "for", "and", "its", "it's", "this", "that", "with", "from"}


def rows(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z']+", text.lower()) if len(w) >= 3} - STOP


# ---- one "why" ---------------------------------------------------------------------------------


def test_a_picked_program_says_why_it_is_here_once(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, PICK)
        hs = heads(page)
        assert [h for h in hs if h.lower().startswith("why")] == ["Why it's here"], hs
        text = page.locator("#detail").inner_text()
        for gone in ("Why Claude picked it", "Why listed", "Why they fit", "x stars it"):
            assert gone not in text, gone
        why = section(page, "Why it's here")
        # the lens and the actual reason, then the field; nothing the When, Open to you or
        # subtitle says
        assert rows(why) == [
            "AI safety · matches your interests: ai, machine learning",
            "Field: research, policy",
        ], why
        assert "3 of 5" not in why and "first-year" not in why and "funded" not in why
        # the fit keeps its own block, its number and the AI's sentence (the field is a why)
        fit = section(page, "Fit")
        assert "4 of 5" in fit and "Safety research with mentors." in fit
        assert "Field" not in fit
        assert not run.errors
    finally:
        run.context.close()


def test_a_program_that_is_not_a_pick_gives_its_match_and_an_outside_one_says_it_once(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, PLAIN)
        assert rows(section(page, "Why it's here"))[0] == "Matches your interests: physics"
        open_panel(page, OUTSIDE)
        text = page.locator("#detail").inner_text()
        assert "outside your interests" not in text, text  # D180: a miss is never shown
        assert rows(section(page, "Why it's here")) == ["Field: biology, travel"]
        open_panel(page, TALK)  # an event with no talk hits still says what it matched
        # "ML" is "machine learning": the lens would say the reason twice
        assert section(page, "Why it's here").strip() == (
            "Matches your interests: ai, machine learning"
        )
    finally:
        run.context.close()


def test_a_field_line_the_matched_interests_already_say_goes(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        # "Matches your interests: neuroscience" over "Field: neuroscience" said it twice (QA)
        open_panel(page, ECHO)
        assert rows(section(page, "Why it's here")) == [
            "Matches your interests: robotics, neuroscience, ai"
        ]
        open_panel(page, PLAIN)  # "travel" is not among them, so the field still says something
        assert rows(section(page, "Why it's here"))[1:] == ["Field: physics, travel"]
        assert not run.errors
    finally:
        run.context.close()


# The why's lines, with whether each is dim (a line that gives no reason is quiet, as on dev).
WHY_LINES = """() => { const h = [...document.querySelectorAll('#detail h3.d-h')]
  .find(n => n.textContent === "Why it's here");
  if (!h) return null;
  return [...h.parentElement.querySelectorAll('.d-p')].map(p => ({
    text: p.innerText.trim(),
    dim: p.classList.contains('dim'),
    quiet: [...p.querySelectorAll('.dim')].map(n => n.innerText.trim()),
  })); }"""


def test_fit_heads_a_block_only_when_there_is_a_fit_and_the_field_joins_the_why(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, PLAIN)  # no fit number: no "Fit" over a lone field line
        hs = heads(page)
        assert "Fit" not in hs and "Field" not in hs, hs
        assert rows(section(page, "Why it's here")) == [
            "Matches your interests: physics",
            "Field: physics, travel",
        ]
        open_panel(page, PICK)  # a fit number: its own block, then the one why
        order = page.evaluate(ORDER)
        assert order.index("Fit") + 1 == order.index("Why it's here"), order
        assert not run.errors
    finally:
        run.context.close()


def test_D180_what_did_not_match_is_not_said_and_the_field_says_what_it_is(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, NOMATCH)
        assert page.evaluate(WHY_LINES) == [
            {"text": "Field: public policy, travel", "dim": False, "quiet": []},
        ]
        open_panel(page, OUTSIDE)
        assert page.evaluate(WHY_LINES) == [
            {"text": "Field: biology, travel", "dim": False, "quiet": []}
        ]
        open_panel(page, TRAVEL)  # the pick's lens is the reason, and all there is to say
        assert page.evaluate(WHY_LINES) == [{"text": "Funded travel", "dim": False, "quiet": []}]
    finally:
        run.context.close()


def test_the_why_starts_with_a_capital_and_its_lens_never_repeats_the_reason(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, QUANTUM)
        assert section(page, "Why it's here").strip() == (
            "Matches your interests: physics, quantum optics, quantum"
        )
        for title in (PICK, TALK, PLAIN, NOMATCH, QUANTUM, TRAVEL, OUTSIDE):
            open_panel(page, title)
            first = page.evaluate(WHY_LINES)[0]["text"]
            assert first[0].isupper(), (title, first)
    finally:
        run.context.close()


def test_open_to_you_answers_without_saying_open_again(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        for title, line in (
            (TALK, "4 of 5 · likely"),
            (PLAIN, "1 of 5 · no"),
            (ROUTE, "5 of 5 · yes"),
        ):
            open_panel(page, title)
            # DESIGN 51: one of the first facts; the section keeps only the evidence, if any
            fact = page.locator("#detail .d-fact", has=page.locator('dt:text-is("open")'))
            assert fact.locator("dd").inner_text() == line, title
            assert line not in (section(page, "Open to you") or ""), title
    finally:
        run.context.close()


def test_pages_that_would_read_the_same_are_told_apart_by_their_path(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, PAGES)
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        # the same page listed twice (www., a trailing slash) is one line; the rest say which page,
        # shortly: the path's last part, the site for its front page
        assert links == [
            "Source page ↗ (safety-project)",
            "Source page ↗ (safety)",
            "Source page ↗ (courses.example.org)",
        ], links
        assert len(set(links)) == len(links)
        open_panel(page, UCPAGES)  # campus pages show no domain, so two read the same
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        assert links == ["Source page ↗ (summer)", "Source page ↗ (apply)"], links
        open_panel(page, LIKEPAGES)  # last parts alike too: the whole path
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        assert links == [
            "Source page ↗ (grants.example.org/2026/apply)",
            "Source page ↗ (grants.example.org/2027/apply)",
        ], links
        open_panel(page, WWWPAGES)  # "www.exchange…" and "exchange…" read alike too
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        # neither is the front page, so the first keeps the site's name (some line must say it)
        assert links == ["Source page ↗ (exchange.example.org)", "Source page ↗ (summer)"], links
        open_panel(page, NOFRONT)  # the words the last parts share go, so a line rarely wraps
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        assert links == [
            "Source page ↗ (lab.example.org)",
            "Source page ↗ (fellows-program)",
            "Source page ↗ (scholars)",
        ], links
        open_panel(page, DEEP)  # the first keeps its domain, so its words are not shared ones
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        assert links == ["Source page ↗ (deep.example.org)", "Source page ↗ (deep-dive)"], links
        open_panel(page, PREFIX)  # the front page names the site; each slug keeps a word
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        assert links == [
            "Source page ↗ (safety-project)",
            "Source page ↗ (safety)",
            "Source page ↗ (school.example.org)",
        ], links
        open_panel(page, PLAIN)  # one page keeps its plain label
        links = page.locator("#detail .d-acts .d-links .d-line").all_inner_texts()
        assert links == ["Source page ↗ (college.example.edu)"], links
    finally:
        run.context.close()


# ---- the person panel's order ------------------------------------------------------------------


def test_a_program_panel_leads_with_links_and_actions_then_fit_then_why(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, PICK)
        order = page.evaluate(ORDER)
        assert order.index("ACTS") < order.index("Fit") < order.index("Why it's here")
        # DESIGN 51: the date and "open" are above the actions; with no quote there is no "When"
        assert order.index("DL") < order.index("ACTS") and "When" not in order
        assert order.index("Why it's here") < order.index("Who can apply")
        acts = page.locator("#detail .d-acts").inner_text()
        assert "Source page ↗" in acts and "x star" in acts and "d not doing" in acts
        # the stage control, with the other actions (P8 says "working" for planning)
        assert (
            "working" in acts
            and page.locator("#detail .d-acts [data-act=set-status][data-kind=app]").count() >= 4
        )
        # the buttons say what they do: no how-to lines under them
        assert "nothing yet" not in acts and "d on any row" not in acts
        assert "Links" not in heads(page) and "Your status" not in heads(page)
        assert (
            page.locator("#detail [data-act=not-doing]").count() == 1
        )  # not doing is not repeated below
    finally:
        run.context.close()


def test_an_applications_stage_sits_with_its_actions_so_a_long_kit_never_buries_it(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, APPLIED)
        order = page.evaluate(ORDER)
        # DESIGN 51: the strip beside the links, as on every program: above the why and the kit
        assert order.index("ACTS") < order.index("Why it's here") < order.index("Questions"), order
        assert "Stage" not in order
        acts = page.locator("#detail .d-acts").inner_text()
        assert "working" in acts and "Application form ↗" in acts
        assert page.locator("#detail .d-stage").count() == 1  # the one stage control
        assert page.locator("#detail .status-ctl").count() == 1
        assert page.locator("#detail .act[data-act='star']").count() == 1
    finally:
        run.context.close()


def test_the_person_panel_keeps_p6s_heading_order(browser: Any, site: Path) -> None:
    run = load(browser, site, "people")
    try:
        page = run.page
        open_panel(page, PROF)
        order = page.evaluate(ORDER)
        assert order.index("ACTS") < order.index("Why they fit")
        assert (
            order.index("Why they fit")
            < order.index("Undergrads")
            < order.index("What they work on")
        )
        assert re.search(r"fit\s+5 of 5", section(page, "Why they fit"))
    finally:
        run.context.close()


# ---- copy --------------------------------------------------------------------------------------


def test_no_today_left_and_one_person_is_singular(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, TALK)
        when = page.locator("#detail .d-facts").first.inner_text()
        assert "today left" not in when
        # P15 (DESIGN.md 47): the date says what you do by it ("apply by", "happens")
        assert re.search(r"apply by\s+Dec 17 · today\b", when), when
        open_panel(page, ROUTE)
        text = page.locator("#detail").inner_text()
        assert "A funding route for 1 person (0 starred)" in text
        assert "1 people" not in text
        assert PROF in section(page, "A funding route for 1 person (0 starred)")
    finally:
        run.context.close()


@pytest.mark.parametrize("title", [PICK, TALK, ROUTE, PLAIN, OUTSIDE, NOMATCH, QUANTUM, TRAVEL])
def test_no_heading_word_is_repeated_in_its_own_lines(browser: Any, site: Path, title: str) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, title)
        for head in heads(page):
            body = section(page, head)
            assert not (words(head) & words(body)), (head, body)
    finally:
        run.context.close()


# ---- PgUp and PgDn -----------------------------------------------------------------------------

SCROLL = "() => document.querySelector('#detail').scrollTop"
IN_DETAIL = "() => !!document.activeElement.closest('#detail')"
SELECTED = (
    "() => document.querySelector('.panel:not([hidden]) tr[aria-selected=\"true\"]').dataset.key"
)


def test_page_down_scrolls_the_panel_and_leaves_the_table_cursor(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, PICK)
        row = page.evaluate(SELECTED)
        into_panel(page)
        assert page.evaluate(SCROLL) == 0
        press(page, "PageDown")
        down = page.evaluate(SCROLL)
        assert down > 300, down  # about a screen of the panel
        assert page.evaluate(SELECTED) == row  # the table cursor stayed
        assert page.evaluate(IN_DETAIL)
        # focus is on a control that is on screen, so ↓ goes on from here, not from the top
        seen = page.evaluate(
            """() => { const d = document.querySelector('#detail').getBoundingClientRect();
                 const a = document.activeElement.getBoundingClientRect();
                 return a.top >= d.top && a.bottom <= d.bottom || document.activeElement.id === 'detail'; }"""
        )
        assert seen
        press(page, "PageUp")
        assert page.evaluate(SCROLL) < down
        assert page.evaluate(SELECTED) == row
        assert not run.errors
    finally:
        run.context.close()


FOCUS_TOP = """() => { const d = document.querySelector('#detail');
  const a = document.activeElement;
  if (a === d) return null;
  const bar = d.querySelector('.d-bar');
  return a.getBoundingClientRect().top - d.getBoundingClientRect().top
    - (bar ? bar.offsetHeight : 0); }"""
ON_ASIDE = "() => document.activeElement === document.querySelector('#detail')"


def into_panel(page: Any) -> None:
    """Enter goes into the details; → never does (ledger D080, DESIGN 60)."""
    press(page, *["ArrowRight"] * 25)
    assert not page.evaluate(IN_DETAIL)
    page.locator(".panel:not([hidden]) tr.sel td.program").click()
    press(page, "Enter")
    assert page.evaluate(IN_DETAIL)


def test_arrow_after_page_down_goes_on_from_the_screen_not_from_the_top(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, ROUTE)  # 30 rules of prose, then the funding route's person
        into_panel(page)
        for _ in range(8):  # down into the prose, where no control is on screen
            press(page, "PageDown")
            if page.evaluate(ON_ASIDE):
                break
        assert page.evaluate(ON_ASIDE), "a screen with no control leaves focus on the panel"
        at = page.evaluate(SCROLL)
        assert at > 300
        # no control on screen: ↑ and ↓ stay where you read (QA: ↑ after PgDn ×3 on one course
        # jumped 1797px back up to "open the real form"; ↓ could jump screens forward)
        for key in ("ArrowUp", "ArrowDown"):
            press(page, key)
            assert page.evaluate(SCROLL) == at, key
            assert page.evaluate(ON_ASIDE), key
        # a control on screen: ↓ takes the first one on it, without scrolling
        page.evaluate(
            f"""() => {{ const b = [...document.querySelectorAll('#detail button, #detail a[href]')]
                 .find(n => n.textContent.includes({PROF!r}));
               b.scrollIntoView({{block: 'center'}}); document.querySelector('#detail').focus(); }}"""
        )
        at = page.evaluate(SCROLL)
        press(page, "ArrowDown")
        assert abs(page.evaluate(SCROLL) - at) <= 1  # centring can leave a fraction of a pixel
        top = page.evaluate(FOCUS_TOP)
        assert top is not None and top >= 0, top
        assert PROF in page.evaluate("() => document.activeElement.textContent")
        # ↑ from the panel's top takes the last control on screen, not one above it
        page.evaluate(
            "() => { const d = document.querySelector('#detail'); d.scrollTop = 0; d.focus(); }"
        )
        press(page, "ArrowUp")
        assert page.evaluate(SCROLL) == 0
        assert page.evaluate(IN_DETAIL) and not page.evaluate(ON_ASIDE)
        bottom = page.evaluate(
            """() => document.querySelector('#detail').getBoundingClientRect().bottom
                 - document.activeElement.getBoundingClientRect().bottom"""
        )
        assert bottom >= 0, bottom
        assert not run.errors
    finally:
        run.context.close()


def test_arrows_do_nothing_when_no_control_lies_that_way(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, PICK)  # its rules run to the foot, with no control after them
        into_panel(page)
        for _ in range(10):
            press(page, "PageDown")
        page.evaluate("() => document.querySelector('#detail').focus()")
        at = page.evaluate(SCROLL)
        assert at > 300
        press(page, "ArrowDown")
        assert page.evaluate(SCROLL) == at and page.evaluate(ON_ASIDE)
        assert not run.errors
    finally:
        run.context.close()


def test_a_redraw_of_the_same_panel_keeps_your_reading_place(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, ROUTE)
        into_panel(page)
        for _ in range(3):
            press(page, "PageDown")
        at = page.evaluate(SCROLL)
        assert at > 300
        # another tab changes a preference, so the lists (and this panel) are drawn again, as
        # a kit's load or the server's answer does (it threw a reader back to the top)
        page.evaluate(
            """() => { localStorage.setItem('atelier.ui.v1', JSON.stringify({followDays: 14}));
                 window.dispatchEvent(new StorageEvent('storage', {key: 'atelier.ui.v1'})); }"""
        )
        page.wait_for_timeout(100)
        assert page.evaluate(IN_DETAIL)
        assert abs(page.evaluate(SCROLL) - at) <= 1, (page.evaluate(SCROLL), at)
        assert not run.errors
    finally:
        run.context.close()
