"""DESIGN 61: the "to Docs" cell in every program row, and the one document that the cell, C and the
panel's button copy (Times New Roman 11, the questions in bold with their limits, three empty
lines to write in). Headless Chromium with its own clipboard; invented programs and questions only;
every non-GET /api request is refused by a route."""

import json
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, program
from v6_helpers import INK, answer_locally, details, launch, open_url, ready, write

from atelier.models import DeadlineKind, OppType
from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

CLOCK = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)
ESSAYS = "Fake Essay Fellowship"
SHUT = "Fake Shut Form Program"
UNREAD = "Fake Unread Workshop"
LIMITS = "Fake Program Of Many Limits"
LONG = "Fake Program With " + "A Remarkably Long And Winding Name " * 4
UNKNOWN = "Questions: not visible without opening the form"
Q1 = "Why this fake fellowship?"
Q2 = "[Paraphrase from the program page] A short goals statement."
Q3 = "[OPTIONAL]\nAnything\nelse?"
Q4 = "Say more (paraphrased from the fake page; exact form wording not visible)."
DOC = "1FaKeDoCiDeNtIfIeR12345"
UNSURE = "1UnSuReIdEnTiFiEr11111"
# the free text of a limit, and what the copy prints
SHORT = {
    "500 words": "500 words",
    "505 words or less": "505 words",
    "Maximum 2,500 characters (approx. 410 words)": "2,500 characters",
    "2600 characters": "2,600 characters",
    "one page maximum, typed": "1 page",
    "1-2 pages, 13pt font, 1.5 spaced": "1–2 pages, 1.5-spaced",
    "4-page double spaced": "4 pages, double-spaced",
    "3 pages, or up to 4 pages if you like": "3–4 pages",
    "one page, or up to two to three pages": "1–3 pages",
    "a line or two": "1–2 lines",
    "less than half a page, please": "under half a page",
    "~220 words": "about 220 words",
    "<510 words, as a file": "under 510 words",
    "110 words minimum": "at least 110 words",
    "at least two paragraphs": "at least 2 paragraphs",
    "About 210 words; 3100 characters max; no robots": "about 210 words, up to 3,100 characters",
    "part of the 5-6 page fake plan": "5–6 pages in all",
    "3300 characters with spaces (whole answer)": "3,300 characters in all",
    "A and B together 450 to 700 words total, per fake lab": "450–700 words in all, per fake lab",
    "4 bullets, one line each": "4 bullets, 1 line each",
    "3 pages + up to 1 page of references": "3 pages",
    "1100 (likely characters)": "1,100, likely characters",
    "long answer (portal long answers: up to 5100 characters)": "5,100 characters",
    "just a few sentences": "a few sentences",
    "one short paragraph": "short paragraph",
    "not stated; the form is behind a login": "",
    "none stated (5200 characters if sent elsewhere)": "",
    "no hard limit; 4-6 bullet points would be nice": "",
    "limit not published on the fake page": "",
    "pick from a menu": "",
    "choose 4-5": "",
    # a decimal, a paper size, short units
    "1.5 pages": "1.5 pages",
    "1.5 to 2.5 pages": "1.5–2.5 pages",
    "1–2 A4 pages": "1–2 pages",
    "2 US letter-size pages, double-spaced": "2 pages, double-spaced",
    "1200 chars": "1,200 characters",
    "510 (words)": "510 words",
    "five hundred ten (510) words": "510 words",
    "seven to nine pages": "7–9 pages",
    # a number it cannot read whole is not read in part
    "1.500 words": "",
    "0,5 pages": "",
    "10 000 characters": "",
    "1 1/2 pages": "",
    "twenty-five words": "",
    "one hundred and five words": "",
    "one 8.5 x 11 page": "",
}


RULE = "Please write your fake answers yourself, without AI."


def req(item_id: str, prompts: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    base = {
        "id": item_id,
        "first_year_ok": "yes",
        "materials": ["CV", "one fake essay"],
        "prompts": prompts,
        "recommenders": "1 fake letter",
        "url": "https://fake.example/form",
        "note": "A private note.",
    }
    return base | kw


def build(root: Path) -> tuple[Path, Path]:
    real = DeadlineKind.REAL
    its = [
        replace(
            program(t, OppType.FUNDING, deadline=TODAY + timedelta(days=9 + n), deadline_kind=real),
            category="travel",
            opp_type="fellowship",
        )
        for n, t in enumerate((ESSAYS, SHUT, UNREAD, LIMITS, LONG.strip()))
    ]
    by = {i.title: i.id for i in its}
    out = write(root / "site", its)
    writing = root / "writing"
    (writing / "docs").mkdir(parents=True)
    essays = [
        {"text": Q1, "limit": "500 words or less"},
        {"text": Q2, "limit": None},
        {"text": Q3, "limit": "not stated; behind a login"},
        {"text": Q4, "limit": "3 pages"},
    ]
    reqs = [
        req(by[ESSAYS], essays, materials=["CV", "one fake essay", "not listed on page"]),
        req(by[SHUT], [], materials=["unknown"], recommenders="none listed", url=None),
        req(
            by[LIMITS],
            [{"text": f"Fake {n}?", "limit": x} for n, x in enumerate(SHORT)],
            materials=["not required: a fake CV", "not yet published", "unclear: fake page"],
            recommenders="Not mandatory (fake rule 9)",
        ),
    ]
    (writing / "application-requirements-all.json").write_text(json.dumps(reqs))
    audit = [{"id": by[ESSAYS], "ai_rule": RULE, "ai_rule_source": "https://fake.example/form"},
             {"id": by[SHUT], "ai_rule": "The fake form asks for no AI. (paraphrase)"}]  # fmt: skip
    (writing / "questions-audit.json").write_text(json.dumps(audit))
    found = [{"piece": DOC, "why_lines": ["never sent"]}, {"piece": UNSURE, "why_lines": []}]
    match = {"opportunity_id": by[ESSAYS], "prompt": Q1, "matches": found}
    (writing / "prompt-matches.jsonl").write_text(json.dumps(match) + "\n")
    pieces = [
        {"canonical_id": DOC, "title": "My fake essay", "authorship": "user"},
        {"canonical_id": UNSURE, "title": "A fake draft", "authorship": "uncertain"},
    ]
    (writing / "catalog.json").write_text(json.dumps({"pieces": pieces}))
    (writing / "docs" / f"{DOC}.md").write_text(
        '---\nmimeType: "application/vnd.google-apps.document"\n---\n'
    )
    return out, writing


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    return build(tmp_path_factory.mktemp("docs"))


@pytest.fixture(scope="module")
def served(site: tuple[Path, Path], tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    local = tmp_path_factory.mktemp("local")
    srv: AtelierServer = make_server(
        site[0].parent,
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
        writing_dir=site[1],
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()
    srv.server_close()
    thread.join(5)


@contextmanager
def opened(
    browser: Any,
    url: str,
    *,
    width: int = 1440,
    hash_: str = "#deadlines",
    init: str = "",
    apply: Callable[[Any], None] | None = None,
) -> Iterator[Any]:
    """The served page; ``apply`` answers GET /api/apply instead of the server."""
    context = browser.new_context(
        viewport={"width": width, "height": 900},
        timezone_id="America/Chicago",
        reduced_motion="reduce",
    )
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=url.rstrip("/"))

    def route(r: Any) -> None:
        if not r.request.url.startswith(url):
            answer_locally(r)
        elif "/api/" in r.request.url and r.request.method != "GET":
            r.abort()
        elif apply and r.request.url.endswith("/api/apply"):
            apply(r)
        else:
            r.continue_()

    context.route("**/*", route)
    if init:
        context.add_init_script(init)
    page = context.new_page()
    page.clock.install(time=CLOCK)
    page.goto(url + hash_)
    ready(page)
    try:
        yield page
    finally:
        context.close()


def loaded(page: Any) -> None:
    page.wait_for_function(
        "() => [...document.querySelectorAll('td.docs')].some((t) => t.textContent === 'copy 4 q')"
    )


def docs(page: Any, title: str) -> Any:
    row = page.locator("#panel-deadlines tr[data-nav]").filter(
        has=page.locator("td.program", has_text=title)
    )
    return row.locator("td.docs")


def clip(page: Any) -> dict[str, str]:
    return dict(
        page.evaluate(
            """async () => { const [it] = await navigator.clipboard.read();
              const get = async (t) => (await it.getType(t)).text();
              return {html: await get('text/html'), text: await get('text/plain')}; }"""
        )
    )


def said(page: Any, where: str, words: str) -> None:
    page.locator(where, has_text=words).wait_for(state="attached")


def wipe(page: Any) -> None:
    page.evaluate("() => navigator.clipboard.writeText('nothing yet')")


def test_every_program_row_says_what_it_copies(browser: Any, served: str) -> None:
    for hash_ in ("#deadlines", "#funded"):
        with opened(browser, served, hash_=hash_) as page:
            loaded(page)
            assert docs(page, ESSAYS).inner_text() == "copy 4 q"
            assert docs(page, SHUT).inner_text() == docs(page, UNREAD).inner_text() == "copy –"
            assert docs(page, ESSAYS).get_attribute("aria-label") == (
                "Copy for Google Docs, 4 questions"
            )
            assert docs(page, SHUT).get_attribute("aria-label") == (
                "Copy for Google Docs, questions not known"
            )
            # it looks like a link in words ("form"); the marks beside it have none (DESIGN 51)
            look = """(n) => { const s = getComputedStyle(n);
              return [s.color, s.textDecorationLine, s.textDecorationColor, s.fontSize]; }"""
            word = docs(page, ESSAYS).locator(".cell-link")
            assert word.evaluate(look) == [INK, "underline", "rgb(185, 182, 176)", "13px"]


@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("hash_", ["#deadlines", "#funded"])
def test_the_cell_stays_in_the_row_whole(browser: Any, served: str, width: int, hash_: str) -> None:
    whole = """() => { const v = document.querySelector('#views').getBoundingClientRect();
      const cells = [...document.querySelectorAll('#panel-deadlines td.docs')];
      return cells.length >= 5 && cells.every((c) => { const b = c.getBoundingClientRect();
        return c.scrollWidth <= c.clientWidth && b.left >= v.left && b.right <= v.right; }); }"""
    with opened(browser, served, width=width, hash_=hash_) as page:
        loaded(page)
        assert docs(page, LIMITS).inner_text() == f"copy {len(SHORT)} q"  # two digits
        assert page.evaluate(whole)
        page.locator("#panel-deadlines td.program").first.click()
        page.wait_for_selector("#detail:not([hidden])")
        assert page.evaluate(whole)


def test_l_opens_the_link_when_its_column_gave_way(browser: Any, served: str) -> None:
    with opened(browser, served, width=1024) as page:
        loaded(page)
        docs(page, ESSAYS).click()
        details(page)
        page.wait_for_selector("#detail:not([hidden])")
        assert page.locator("#panel-deadlines td.links").count() == 0
        with page.context.expect_page() as got:
            page.keyboard.press("l")
        assert got.value.url.startswith("https://")


def test_enter_copies_and_does_nothing_else(browser: Any, served: str) -> None:
    with opened(browser, served) as page:
        loaded(page)
        pages = len(page.context.pages)
        page.locator("#panel-deadlines tr[data-nav] td.links a").first.focus()
        docs(page, ESSAYS).click()
        page.clock.run_for(2000)
        assert docs(page, ESSAYS).inner_text() == "copy 4 q"
        # by the arrow keys, like any other cell
        page.keyboard.press("ArrowLeft")
        assert page.evaluate("() => document.activeElement.matches('td.links a')")
        page.keyboard.press("ArrowRight")
        assert page.evaluate("() => document.activeElement.matches('td.docs')")
        assert "⏎ copy for Docs" in page.inner_text("#keys")
        state = """() => [location.href, scrollY, document.querySelector('#detail').hidden,
          document.activeElement.closest('tr').dataset.key, document.activeElement.className,
          [...document.querySelectorAll('#panel-deadlines tr[data-nav]')].map((r) => r.dataset.key)]"""
        before = page.evaluate(state)
        wipe(page)
        page.keyboard.press("Enter")
        assert docs(page, ESSAYS).inner_text() == "copied"
        assert page.inner_text("#td-toast") == (
            f"Copied {ESSAYS} · 4 questions · paste into Google Docs"
        )
        assert page.evaluate(state) == before and len(page.context.pages) == pages
        one = clip(page)
        # twice on the cell is the same program twice; only C twice is the list
        page.keyboard.press("Enter")
        assert clip(page) == one and one["text"].startswith(ESSAYS + "\n")
        page.clock.run_for(2000)
        assert docs(page, ESSAYS).inner_text() == "copy 4 q"


def test_the_document(browser: Any, served: str) -> None:
    with opened(browser, served) as page:
        loaded(page)
        docs(page, ESSAYS).click()
        got = clip(page)
        assert got["text"].split("\n") == [
            ESSAYS,
            "Deadline: Dec 26, 2026 (no time stated)",
            "Application link: https://fake.example/form",
            "Materials: CV; one fake essay",
            "Letters: 1 fake letter",
            f"On AI: “{RULE}”",
            Q1 + " (500 words)",
            *[""] * 3,
            "A short goals statement. (no limit given) (not the form's exact words)",
            *[""] * 3,
            # a condition in brackets is the question's own and no paraphrase; a line break is a space
            "[OPTIONAL] Anything else? (no limit given)",
            *[""] * 3,
            # the reader's note is said after the question, never in it
            "Say more. (3 pages) (not the form's exact words)",
            *[""] * 3,
            "Past pieces",
            "Question 1: My fake essay; A fake draft (authorship uncertain)",
        ]
        for private in ("never sent", "private note", "behind a login"):
            assert private not in got["html"] + got["text"]
        # pasted into a page with another font, size and colour, it keeps its own (a page of its
        # own: the site's CSP would strip the pasted styles, which Google Docs does not)
        paper = page.context.new_page()
        paper.set_content(
            "<div id=paste contenteditable style='font: 20px Courier; color: #c00'></div>"
        )
        paper.focus("#paste")
        paper.keyboard.press("ControlOrMeta+V")
        ps = paper.evaluate(
            """() => [...document.querySelectorAll('#paste p')].map((p) => {
              const spans = [...p.querySelectorAll('span')];
              const leaves = spans.length ? spans : [p]; // Chrome drops an empty line's span
              return {text: p.textContent, tall: p.getBoundingClientRect().height > 10,
                set: leaves.map((s) => { const c = getComputedStyle(s);
                  return [c.fontFamily.replaceAll('"', ''), c.fontSize]; }),
                bold: leaves.filter((s) => getComputedStyle(s).fontWeight === '700')
                  .map((s) => s.textContent).join(''),
                links: [...p.querySelectorAll('a')].map((a) => { let n = a;
                  while (n.firstElementChild) n = n.firstElementChild;
                  return [a.href, getComputedStyle(n).color]; })}; })"""
        )
        assert [p["text"] for p in ps] == got["text"].split("\n")
        assert paper.locator("#paste table").count() == 0
        for p in ps:  # 11pt is 14.6667px; the empty lines have the font too
            assert p["tall"] and p["set"]
            assert all(s == ["Times New Roman, serif", "14.6667px"] for s in p["set"]), p
        assert [p["bold"] for p in ps if p["bold"]] == [
            ESSAYS,
            Q1,
            "A short goals statement.",
            "[OPTIONAL] Anything else?",
            "Say more.",
            "Past pieces",
        ]
        black = "rgb(0, 0, 0)"
        assert [x for p in ps for x in p["links"]] == [
            ["https://fake.example/form", black],
            [f"https://docs.google.com/document/d/{DOC}/edit", black],
        ]


def test_unknown_questions(browser: Any, served: str) -> None:
    with opened(browser, served) as page:
        loaded(page)
        for title in (SHUT, UNREAD):
            docs(page, title).click()
            lines = clip(page)["text"].split("\n")
            # "unknown" materials and "none listed" letters are left out, not printed
            assert lines[0] == title and lines[1].startswith("Deadline: ")
            assert lines[2].startswith("Program page: https://")
            said = (
                ["On AI: The fake form asks for no AI. (in atlr's words)"] if title == SHUT else []
            )
            assert lines[3:] == [*said, UNKNOWN, "", "", ""]
            assert "0 questions, none known" in page.inner_text("#td-toast")


def test_an_answer_that_begins_with_not_is_kept(browser: Any, served: str) -> None:
    with opened(browser, served) as page:
        loaded(page)
        docs(page, LIMITS).click()
        text = clip(page)["text"]
        assert "\nMaterials: not required: a fake CV\n" in text
        assert "\nLetters: Not mandatory (fake rule 9)\n" in text


def test_limits_are_short_and_never_the_note(browser: Any, served: str) -> None:
    with opened(browser, served) as page:
        loaded(page)
        docs(page, LIMITS).click()
        lines = [x for x in clip(page)["text"].split("\n") if x.startswith("Fake ") and "?" in x]
        got = [re.sub(r"^Fake \d+\? \((.*)\)$", r"\1", x) for x in lines]
        assert dict(zip(SHORT, got, strict=True)) == {
            k: v or "no limit given" for k, v in SHORT.items()
        }


def test_the_cell_c_and_the_panel_copy_the_same(browser: Any, served: str) -> None:
    with opened(browser, served) as page:
        loaded(page)
        docs(page, ESSAYS).click()
        want = clip(page)
        wipe(page)
        details(page)
        page.click('#detail [data-act="docs-copy"]')
        assert clip(page) == want
        page.keyboard.press("Escape")
        wipe(page)
        page.keyboard.press("Shift+C")
        assert clip(page) == want
        assert "C again: all 5 shown" in page.inner_text("#td-toast")
        page.keyboard.press("Shift+C")
        assert clip(page)["html"].count("<tr") == 6


def test_a_long_name_keeps_the_message_on_one_line(browser: Any, served: str) -> None:
    with opened(browser, served, width=1280) as page:
        loaded(page)
        docs(page, LONG.strip()).click()
        page.keyboard.press("Shift+C")
        box = page.locator("#td-toast").bounding_box()
        assert "…" in page.inner_text("#td-toast") and box["x"] > 0 and box["height"] < 40


HOLD = """window.__go = null; const real = window.fetch;
window.fetch = (u, o) => String(u).endsWith('/api/apply') && !window.__free
  ? new Promise((ok) => { window.__go = () => ok(real(u, o)); }) : real(u, o);"""


def held(page: Any) -> None:
    page.clock.run_for(4000)
    page.wait_for_function("() => window.__go")


def test_enter_waits_for_the_details(browser: Any, served: str) -> None:
    with opened(browser, served, init=HOLD) as page:
        held(page)
        assert docs(page, ESSAYS).inner_text() == "copy"
        assert "not loaded yet" in docs(page, ESSAYS).get_attribute("aria-label")
        wipe(page)
        docs(page, ESSAYS).click()
        assert "it copies when they are in" in page.inner_text("#td-toast")
        assert page.evaluate("() => navigator.clipboard.readText()") == "nothing yet"
        page.evaluate("() => window.__go()")
        said(page, "#td-toast", "4 questions")
        late = clip(page)
        page.keyboard.press("Enter")
        now = clip(page)
        assert late["text"] == now["text"]
        for part in ("Times New Roman", "font-size: 11pt", "font-weight: 700"):
            assert late["html"].count(part) == now["html"].count(part)


# without navigator.clipboard.write the page waits, then copies the older way
OLD = "Object.defineProperty(window, 'ClipboardItem', {value: undefined});"
REFUSED = """navigator.clipboard.write = () => Promise.reject(new Error('too late'));"""
NO_COMMAND = "document.execCommand = () => false;"


def test_a_late_copy_the_older_way(browser: Any, served: str) -> None:
    with opened(browser, served, init=HOLD + OLD) as page:
        held(page)
        docs(page, ESSAYS).click()
        page.evaluate("() => window.__go()")
        said(page, "#td-toast", "4 questions")
        assert clip(page)["text"].startswith(ESSAYS)


@pytest.mark.parametrize("how", [REFUSED, OLD + NO_COMMAND])
def test_a_refused_late_copy_says_so(browser: Any, served: str, how: str) -> None:
    with opened(browser, served, init=HOLD + how) as page:
        held(page)
        docs(page, ESSAYS).click()
        page.evaluate("() => window.__go()")
        said(page, "#msg", "Nothing copied: the browser refused")
        assert page.locator("#td-toast.on").count() == 0
        assert docs(page, ESSAYS).inner_text() == "copy 4 q"


def test_details_that_do_not_load(browser: Any, served: str) -> None:
    fails = {"on": True}

    def apply(r: Any) -> None:
        if fails["on"]:
            r.fulfill(status=500, body="no")
        else:
            r.continue_()

    with opened(browser, served, apply=apply) as page:
        docs(page, ESSAYS).click()
        said(page, "#msg", "the questions did not load")
        # the promise that it copies is taken back at once, not when it would have faded
        assert page.locator("#td-toast.on").count() == 0
        assert docs(page, ESSAYS).inner_text() == "copy"
        fails["on"] = False
        page.keyboard.press("Enter")  # asks again
        said(page, "#td-toast.on", "4 questions")
        assert page.inner_text("#msg") == ""  # and the failure is not left beside "Copied"
        assert clip(page)["text"].startswith(ESSAYS)


def test_no_writing_folder_is_not_an_error(browser: Any, served: str) -> None:
    with opened(browser, served, apply=lambda r: r.fulfill(status=404, body="{}")) as page:
        docs(page, ESSAYS).click()
        said(page, "#td-toast", "0 questions, none known")
        assert UNKNOWN in clip(page)["text"]


def test_a_refused_copy_falls_back_to_plain_text(browser: Any, served: str) -> None:
    with opened(browser, served, init=NO_COMMAND) as page:
        loaded(page)
        docs(page, ESSAYS).click()
        said(page, "#td-toast", "as plain text")
        assert page.evaluate("() => navigator.clipboard.readText()").startswith(ESSAYS)
        page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(1); }")
        page.keyboard.press("Enter")
        said(page, "#msg", "Could not copy")


def test_your_own_entry_has_no_copy(browser: Any, site: tuple[Path, Path]) -> None:
    mine = {"id": "manual:1", "kind": "deadline", "title": "My own fake entry", "url": ""}
    got = open_url(
        browser,
        site[0].as_uri() + "#deadlines",
        clock=CLOCK,
        state={"version": 2, "items": {}, "manual": [mine]},
    )
    ready(got.page)
    cells = got.page.evaluate(
        """() => [...document.querySelectorAll('#panel-deadlines tr[data-nav] td.docs')]
          .map((t) => [t.closest('tr').classList.contains('is-mine'), t.textContent])"""
    )
    # static mode: the rows still copy the name, the deadline and the link
    assert [False, "copy –"] in cells
    assert all(text == "" for own, text in cells if own)
    got.context.close()


# ---- what the program says about AI ---------------------------------------------------------------


def test_the_programs_rule_on_ai_stands_with_its_questions(browser: Any, served: str) -> None:
    """In its own words, in the panel and at the top of the document you write in."""
    with opened(browser, served) as page:
        loaded(page)
        page.locator("#panel-deadlines tr", has_text=ESSAYS).locator("td.program").click()
        said = page.locator("#detail .d-ai-rule")
        assert said.inner_text() == f"On AI: “{RULE}” source (fake.example)"
        order = page.evaluate(
            """() => { const r = document.querySelector('#detail .d-ai-rule');
                 return Boolean(r.compareDocumentPosition(document.querySelector('#detail .d-asks'))
                   & Node.DOCUMENT_POSITION_FOLLOWING); }"""
        )
        assert order
        wipe(page)
        docs(page, ESSAYS).click()
        text = page.evaluate("() => navigator.clipboard.readText()")
        assert text.index(f"On AI: “{RULE}”") < text.index(Q1)
        # a reader's words are not set as a quotation, and a rule shows without known questions
        page.locator("#panel-deadlines tr", has_text=SHUT).locator("td.program").click()
        assert said.inner_text() == "On AI: The fake form asks for no AI. (in atlr's words)"
