"""The People table after the design-system pass: the column order, the narrow 1-5 fit, the
undergrads label column, lab rows that replace their professors, Enter-opens-the-details, and the
two-axis area filter (AI involvement x field). Headless Chromium, sandbox on, a file:// site.
"""

import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
import research_fixture as F
from v6_helpers import launch, open_url, patch_items, press, ready, write_v6

pytestmark = pytest.mark.browser

LAB_URL = "https://lab.example.edu/lindqvist"
QUOTE = "We welcome motivated undergraduates"
SOURCE = "https://lab.example.edu/lindqvist/join"


def _crawl(signal: str, **more: Any) -> dict[str, Any]:
    return {
        "lab_url": LAB_URL,
        "lab_name": "Quantum Codes Lab",
        "signal": signal,
        "evidence": QUOTE,
        "source_url": SOURCE,
        "pages": 3,
        **more,
    }


def _enrich(items: list[dict[str, Any]]) -> None:
    by = {i["title"]: i for i in items}
    azra, aisha = by["Azra Lindqvist"], by["Aisha Ravensby"]
    azra["lab_crawl"] = _crawl("welcomes")
    aisha["lab_crawl"] = _crawl("welcomes")
    by["Beatrix Holm"]["lab_crawl"] = {**_crawl("none found"), "lab_url": "https://solo.example"}
    by["Edric Sorensen"]["lab_crawl"] = {
        **_crawl("not taking"),
        "lab_url": "https://other.example",
    }
    by["Dyfan Reyes-Hart"]["lab_crawl"] = {
        **_crawl("past undergrads"),
        "lab_url": "https://doug.example",
    }
    by["Kwame Asante"]["lab_crawl"] = {
        **_crawl("has undergrads"),
        "lab_url": "https://kwame.example",
    }
    by["Merewyn Bell"]["lab_crawl"] = {**_crawl("unread"), "lab_url": "https://pralt.example"}
    # hand-researched stances (contacts.undergrads): a fallback, never over the crawl's verdict
    for name, stance in (
        ("Theo Navarette", "welcomes"),
        ("Person07 SurnameH07", "past undergrads"),
        ("Edric Sorensen", "welcomes"),
    ):
        by[name]["contacts"] = {
            **(by[name].get("contacts") or {}),
            "undergrads": stance,
            "undergrad_quote": "Undergraduates are welcome to email.",
        }
    # research of a link the page does not show: no source link
    by["Theo Navarette"]["contacts"]["research_lab_url"] = "https://theo-research.example.org/"
    # the crawler has read the researched link: its verdict replaces the research
    by["Person08 SurnameI08"]["contacts"] = {
        **(by["Person08 SurnameI08"].get("contacts") or {}),
        "undergrads": "welcomes",
        "research_lab_url": "https://p8.example/",
    }
    by["Person08 SurnameI08"]["lab_crawl"] = {
        **_crawl("none found"),
        "lab_url": "https://p8.example",
    }
    # a verified profile quote the gate read as a roster ("has") or as dated ("past"): shown
    # where the crawl found nothing or did not read the lab, never over a crawl verdict
    for name, policy, crawl in (
        ("Person09 SurnameJ09", "has", "none found"),
        ("Person10 SurnameK10", "past", None),
        ("Person11 SurnameL11", "has", "past undergrads"),
        ("Person12 SurnameM12", "past", "has undergrads"),
    ):
        by[name]["profile"] = {
            **(by[name].get("profile") or {}),
            "undergrad_policy": policy,
            "undergrad_quote": "Undergraduate Researcher in the Example Lab",
            "undergrad_quote_url": "https://p9.example/people",
        }
        if crawl:
            by[name]["lab_crawl"] = {**_crawl(crawl), "lab_url": f"https://{name[:8]}.example"}
    by["Person09 SurnameJ09"]["profile"]["needs_review"] = True  # an unpublished departure
    azra["evidence"] = {
        "fit": 5,
        "why": "Her erasure-qubit paper is your thread",
        "ai_role": "builds",
        "ai_evidence": "trains decoders with neural nets",
        "fields": ["Physics"],
    }
    aisha["evidence"] = {
        "fit": 3,
        "why": "Methods overlap",
        "ai_role": "uses",
        "fields": ["Physics", "Chemistry"],
    }
    by["Beatrix Holm"]["evidence"] = {
        "fit": 4,
        "why": "Philosophy of mind",
        "ai_role": "studies",
        "fields": ["Philosophy"],
    }
    # the rater could not back a role: unset, never hidden by the default Any AI filter
    by["Theo Navarette"]["evidence"] = {"fit": 4, "why": "One AI title", "ai_role": "uncertain"}
    # rated, with no AI involvement: the one kind of person "Any AI" hides (unrated people stay)
    by["Person20 SurnameU20"]["evidence"] = {"fit": 2, "why": "Cells", "ai_role": "none"}
    azra["departments"] = ["Molecular Engineering", "Physics"]
    azra["extras"] = {
        **(azra.get("extras") or {}),
        "awards": [{"text": "Sloan Fellowship", "url": "https://x"}],
    }
    aisha["recent_works"] = ["A study in 2026 of things"]
    # only the shared lab carries the lab's name (a name shared across links joins them)
    for item in items:
        crawl = item.get("lab_crawl")
        if isinstance(crawl, dict) and crawl.get("lab_url") != LAB_URL:
            crawl["lab_name"] = None


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    out = tmp_path_factory.mktemp("people-ds") / "site"
    write_v6(out)
    patch_items(out, _enrich)
    return (out / "index.html").as_uri()


@pytest.fixture(scope="module")
def plain_site(tmp_path_factory: pytest.TempPathFactory) -> str:
    out = tmp_path_factory.mktemp("people-plain") / "site"
    write_v6(out)
    return (out / "index.html").as_uri()


@pytest.fixture
def open_at(browser: Any, site: str) -> Iterator[Callable[..., Any]]:
    loaded: list[Any] = []

    def go(url: str | None = None, width: int = 1440, scheme: str = "light") -> Any:
        ld = open_url(browser, url or site, width=width)
        loaded.append(ld)
        ready(ld.page)
        return ld.page

    yield go
    for ld in loaded:
        assert [e for e in ld.errors if "ERR_" not in e] == []
        ld.context.close()


def _any_role(page: Any) -> None:
    """The default filter (Any AI) hides people with no ai_role; most tests want everyone."""
    page.click("#ai-role")
    page.locator('#menu .opt[data-value="any"]').click()


def _headers(page: Any) -> list[str]:
    return [t.strip() for t in page.locator("#panel-people thead th .th-label").all_inner_texts()]


def _goto(page: Any, name: str) -> None:
    """Put the cursor on the row by name with the keyboard (focus() alone does not select)."""
    sel = "document.querySelector('#panel-people tr.sel td.name')?.innerText.trim()"
    page.evaluate("document.querySelector('#panel-people tr.sel .stop[tabindex=\"0\"]')?.focus()")
    for _ in range(60):
        if page.evaluate(sel) == name:
            return
        page.keyboard.press("ArrowDown")
    raise AssertionError(f"cursor never reached {name}")


def _count(page: Any) -> str:
    """The list's count: on the toolbar line, or on its own line when the toolbar is full."""
    bar = page.locator("#tb-count")
    return str(
        bar.get_attribute("aria-label")
        if bar.is_visible()
        else page.inner_text("#lens-strip .strip-count")
    )


def _col(page: Any, key: str, name: str) -> str:
    return str(
        page.locator("#panel-people tbody tr[data-nav]")
        .filter(has=page.locator(f'td.name:text-is("{name}")'))
        .locator(f"td.{key}")
        .first.inner_text()
    ).strip()


# ---- columns -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def research(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The Research page, for the tests that locked what the ledger undid (DESIGN 55)."""
    return F.write_research(tmp_path_factory.mktemp("research") / "site").as_uri()


def test_the_columns_are_in_the_order_the_user_asked_for(open_at: Callable[..., Any]) -> None:
    page = open_at()
    _any_role(page)
    heads = _headers(page)
    assert heads[:7] == [
        "x",
        "name",
        "fit",
        "undergrads",
        "dept / lab",
        "what they work on",
        "lab page email",
    ]
    # DESIGN 51: "signal" (23% of rows) is in the table from 1500px of it, and in the panel below
    page = open_at(width=1920)
    _any_role(page)
    assert "signal" in _headers(page)
    assert "topics" not in heads and "lab" not in heads


def test_relevance_is_a_number_one_to_five_or_nothing_and_never_says_unrated(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    _any_role(page)
    assert _col(page, "relevance", "Quantum Codes Lab") == "5"
    assert _col(page, "relevance", "Beatrix Holm") == "4"
    assert _col(page, "relevance", "Edric Sorensen") == ""
    body = page.inner_text("body").lower()
    assert "unrated" not in body and "guess" not in body
    # no rating dots anywhere in the table
    assert page.locator("#panel-people .dots").count() == 0


def test_the_undergrads_column_maps_the_crawl_verdict_one_to_one(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    _any_role(page)
    page.keyboard.press("Escape")
    expected = {
        "Beatrix Holm": "–",
        "Edric Sorensen": "no",
        "Dyfan Reyes-Hart": "had",
        "Kwame Asante": "has",
        "Merewyn Bell": "",
    }
    for name, label in expected.items():
        assert _col(page, "ug", name) == label, name
    assert "✓" not in page.locator("#panel-people td.ug").all_inner_texts().__str__()


def test_a_welcomes_label_is_the_only_quiet_accent(open_at: Callable[..., Any]) -> None:
    page = open_at()
    _any_role(page)
    colour = page.evaluate(
        "getComputedStyle(document.querySelector('#panel-people td.ug.good')).color"
    )
    r, g, b = (int(n) for n in colour[4:-1].split(","))
    assert g > r + 30 and g > b + 30  # the one green of the palette, no glyph
    other = page.evaluate(
        "getComputedStyle(document.querySelector('#panel-people td.ug:not(.good)')).color"
    )
    assert other != colour


def test_departments_are_joined_and_the_signal_is_an_award_or_a_metric_never_prose(
    open_at: Callable[..., Any],
) -> None:
    page = open_at(width=1920)  # DESIGN 51: the signal column is there from 1500px of table
    _any_role(page)
    page.locator("#search").fill("Lindqvist")
    # a lab opens under a search, so the professor's own row is on screen
    # DESIGN 51: the lab leads; units that do not fit whole beside it are in the cell's name
    dept = (
        page.locator("#panel-people tbody tr[data-nav]")
        .filter(has=page.locator('td.name:text-is("Azra Lindqvist")'))
        .locator("td.dept")
    )
    assert dept.inner_text().startswith("Quantum Codes Lab")
    assert "Molecular Engineering, Physics" in (dept.get_attribute("aria-label") or "")
    assert _col(page, "signal", "Azra Lindqvist") == "Sloan Fellowship"
    page.locator("#search").fill("Aisha")
    assert _col(page, "signal", "Aisha Ravensby") == "h-index 27"  # no "paper YYYY" any more


def test_email_status_is_blank_until_contacted(open_at: Callable[..., Any]) -> None:
    page = open_at()
    _any_role(page)
    assert "email" not in _headers(page)  # nobody contacted: no empty column
    assert page.locator("#panel-people td.status").count() == 0


# ---- labs ----------------------------------------------------------------------------------


def _row_names(page: Any) -> list[str]:
    return [
        t.strip()
        for t in page.locator("#panel-people tbody tr[data-nav] td.name").all_inner_texts()
    ]


def test_a_lab_replaces_its_professors_and_opens_downward(open_at: Callable[..., Any]) -> None:
    page = open_at()
    _any_role(page)
    names = _row_names(page)
    assert "Quantum Codes Lab" in names
    assert "Azra Lindqvist" not in names and "Aisha Ravensby" not in names
    assert "Beatrix Holm" in names  # a solo professor stays a plain row
    lab = page.locator('#panel-people tr[data-lab="' + LAB_URL + '"]')
    assert lab.get_attribute("aria-expanded") == "false"
    assert _col(page, "ug", "Quantum Codes Lab") == "open"
    assert _col(page, "relevance", "Quantum Codes Lab") == "5"  # the best of its professors
    # item 21: Enter on its name opens it (it was →): the professors follow, indented
    _goto(page, "Quantum Codes Lab")
    page.keyboard.press("Enter")
    assert lab.get_attribute("aria-expanded") == "true"
    names = _row_names(page)
    at = names.index("Quantum Codes Lab")
    assert names[at + 1 : at + 3] in (
        ["Azra Lindqvist", "Aisha Ravensby"],
        ["Aisha Ravensby", "Azra Lindqvist"],
    )
    indent = page.evaluate(
        "parseFloat(getComputedStyle(document.querySelector('tr.lab-child td.name')).paddingLeft)"
    )
    assert indent > 16
    # ← and → only move; Enter again closes it
    _goto(page, "Quantum Codes Lab")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowLeft")
    assert lab.get_attribute("aria-expanded") == "true"
    page.keyboard.press("Enter")
    assert lab.get_attribute("aria-expanded") == "false"
    assert "Azra Lindqvist" not in _row_names(page)


def test_left_on_a_professor_goes_up_to_the_lab_and_enter_on_its_words_opens_its_details(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    _any_role(page)
    _goto(page, "Quantum Codes Lab")
    page.keyboard.press("Enter")  # opens the lab (item 21)
    page.keyboard.press("j")
    page.keyboard.press("ArrowLeft")
    assert page.evaluate("document.querySelector('tr.sel').dataset.lab") == LAB_URL
    page.locator(f'tr[data-lab="{LAB_URL}"] td.research').click()
    page.keyboard.press("Enter")
    assert page.locator("#detail").is_visible()
    detail = page.inner_text("#detail")
    assert "Quantum Codes Lab" in detail and QUOTE in detail
    assert page.locator(f'#detail a[href="{SOURCE}"]').count() == 1
    assert "Azra Lindqvist" in detail


def test_d001_a_search_matching_one_of_a_labs_leaders_shows_the_lab(
    browser: Any, research: str
) -> None:
    """Ledger D001, turned round: this asked for the professor's own row and no lab. A lab stands in
    for its leaders, so the search shows the lab, with the name it was found by."""
    o = open_url(browser, research)
    ready(o.page)
    o.page.locator("#search").fill("Quist")  # one of two leaders
    listed = o.page.locator("#panel-people tr.prow:not(.starred-copy)")
    assert listed.count() == 1
    assert listed.get_attribute("data-key") == F.LABS["two_leaders"]
    o.context.close()


# ---- the details panel ---------------------------------------------------------------------


def test_the_table_is_full_width_until_enter_opens_the_details(open_at: Callable[..., Any]) -> None:
    page = open_at()
    _any_role(page)
    assert page.locator("#detail").is_hidden()
    _goto(page, "Beatrix Holm")
    page.keyboard.press("Enter")
    assert page.locator("#detail").is_visible()
    detail = page.inner_text("#detail")
    assert (
        re.search(r"fit\s+4 of 5", detail) and "Philosophy of" in detail
    )  # the why lives here only
    assert re.search(r"AI role\s+Studies AI", detail)
    # D080: the cursor is inside, so ↓ stays with this person, and j goes to the next
    page.keyboard.press("ArrowDown")
    assert page.inner_text("#detail") == detail
    page.keyboard.press("j")
    assert page.inner_text("#detail") != detail
    page.keyboard.press("Escape")
    assert page.locator("#detail").is_hidden()


def test_the_detail_panel_shows_the_ai_evidence_and_the_verbatim_undergrad_quote(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    page.locator("#search").fill("Lindqvist")
    _goto(page, "Azra Lindqvist")
    page.keyboard.press("Enter")
    detail = page.inner_text("#detail")
    assert "Builds AI · trains decoders with neural nets" in detail
    assert f"“{QUOTE}”" in detail
    assert page.locator(f'#detail a[href="{SOURCE}"]').count() == 1


# ---- the area filter -----------------------------------------------------------------------


def test_d013_no_filter_is_on_and_the_count_line_says_so(browser: Any, research: str) -> None:
    """Ledger D013, D053 and D094, turned round: this locked "Any AI" at the start, which left two
    people in three off the page. Nothing is filtered out until you ask for it."""
    o = open_url(browser, research)
    page = o.page
    ready(page)
    press(page, "g")
    assert _count(page) == "nothing filtered out"
    assert page.inner_text("#ai-role") == "AI: any ▾"
    everyone = page.locator("#panel-people tr.grp").count()
    press(page, "a")
    page.click('#menu [data-value="any-ai"]')
    assert "left out by AI" in _count(page)
    assert page.locator("#panel-people tr.grp").count() <= everyone
    o.context.close()


def test_d001_the_ai_menu_picks_a_role_and_the_lab_stays_a_lab(browser: Any, research: str) -> None:
    """Ledger D001, turned round: with one professor left by the filter the lab became that
    professor's plain row. It stays the lab's row, for as many leaders as it has."""
    o = open_url(browser, research)
    page = o.page
    ready(page)
    page.evaluate("document.querySelector('#panel-people tr.sel .stop').focus()")
    press(page, "a")  # a opens the AI menu
    page.locator('#menu .opt[data-value="builds"]').click()
    assert page.inner_text("#ai-role") == "AI: Builds AI ▾"
    keys = page.locator("#panel-people tr.prow").evaluate_all(
        "(rs) => rs.map((r) => r.dataset.key)"
    )
    assert F.LABS["two_leaders"] in keys and F.LABS["one_leader"] in keys
    assert F.PEOPLE["solo"] not in keys and F.LABS["chem"] not in keys
    o.context.close()


def test_the_field_menu_lists_the_fields_in_the_data_and_matches_any_of_a_persons(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    _any_role(page)
    press(page, "Escape")
    press(page, "f")
    options = [t.strip() for t in page.locator("#menu .opt").all_inner_texts()]
    assert any(o.startswith("Chemistry") for o in options)
    assert any(o.startswith("Philosophy") for o in options)
    page.locator('#menu .opt[data-value="Chemistry"]').click()
    assert page.inner_text("#field") == "field: Chemistry ▾"
    # Aisha has Physics and Chemistry: she matches Chemistry through the second one
    page.locator("#search").fill("")
    assert "Quantum Codes Lab" in _row_names(page) or "Aisha Ravensby" in _row_names(page)
    assert "Beatrix Holm" not in _row_names(page)


def test_the_choice_survives_a_reload(open_at: Callable[..., Any], site: str) -> None:
    page = open_at()
    _any_role(page)
    page.reload()
    page.wait_for_selector(".panel:not([hidden]) .grid tbody tr")
    assert page.inner_text("#ai-role") == "AI involvement: Any ▾"


def test_with_no_ai_roles_in_the_data_the_filter_changes_nothing(
    open_at: Callable[..., Any], plain_site: str
) -> None:
    page = open_at(plain_site)
    assert len(_row_names(page)) > 20
    assert "Any AI" not in _count(page) and "filtered out" not in _count(page)


def test_the_old_focus_chips_are_gone_from_people(open_at: Callable[..., Any]) -> None:
    page = open_at()
    assert page.locator("#lens-strip .chip[data-lens]").count() == 0
    assert page.locator("#lens-strip .strip-label", has_text="focus").count() == 0


# ---- sorting -------------------------------------------------------------------------------


def _sort_by(page: Any, label: str) -> None:
    page.click("#sort")
    page.locator("#menu .opt", has_text=label).first.click()


def test_sorting_by_fit_name_and_signal(open_at: Callable[..., Any]) -> None:
    page = open_at()
    _any_role(page)
    page.locator("#search").fill("")
    # default: best fit first (the lab stands where its best professor would)
    assert _row_names(page)[0] == "Quantum Codes Lab"
    _sort_by(page, "name")
    names = [n for n in _row_names(page) if n != "Quantum Codes Lab"]
    assert names == sorted(names, key=str.lower)
    _sort_by(page, "signal")
    assert page.inner_text("#sort").startswith("sort: signal")


def test_a_labs_professors_show_their_star_and_the_lab_row_leads_with_a_head_count(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    _any_role(page)
    _goto(page, "Quantum Codes Lab")
    lab_line = _col(page, "research", "Quantum Codes Lab")
    assert lab_line.startswith("2 professors")
    page.keyboard.press("Enter")  # opens the lab (item 21)
    page.keyboard.press("ArrowDown")
    name = page.evaluate("document.querySelector('#panel-people tr.sel td.name').innerText.trim()")
    page.keyboard.press("x")  # star the professor under the lab
    assert _col(page, "star", name) == "x"
    shown = page.evaluate(
        "getComputedStyle(document.querySelector('tr.lab-child td.star.on')).color"
    )
    assert shown != "rgba(0, 0, 0, 0)"  # a starred professor is visibly starred under the lab
    child_line = _col(page, "research", name)
    assert lab_line != child_line  # the lab row never repeats a professor's line verbatim


def test_a_researched_stance_fills_in_where_the_crawl_and_profile_are_silent(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    _any_role(page)
    page.keyboard.press("Escape")
    assert _col(page, "ug", "Theo Navarette") == "open"
    assert _col(page, "ug", "Person07 SurnameH07") == "had"
    assert _col(page, "ug", "Edric Sorensen") == "no"  # the lab's own "not taking" wins
    assert _col(page, "ug", "Person08 SurnameI08") == "–"  # crawled: research hidden
    _goto(page, "Theo Navarette")
    page.keyboard.press("Enter")
    box = page.locator(".detail, #detail, [role=dialog]").first
    detail = box.inner_text()
    assert "welcomes undergraduates" in detail
    # labelled as AI research, not quoted as the lab's words, no source link
    assert "AI research says: Undergraduates are welcome to email." in detail
    assert "\u201cUndergraduates are welcome" not in detail
    said = box.locator(".d-p.quote.summary").first
    assert said.locator("a").count() == 0
    assert "From lab-site research" in detail


def test_a_gated_profile_quote_fills_in_where_the_crawl_is_silent(
    open_at: Callable[..., Any],
) -> None:
    page = open_at()
    _any_role(page)
    page.keyboard.press("Escape")
    assert _col(page, "ug", "Person09 SurnameJ09") == "has"  # crawl found nothing
    assert _col(page, "ug", "Person10 SurnameK10") == "had"  # no crawl
    assert _col(page, "ug", "Person11 SurnameL11") == "has"  # a current roster beats "had"
    assert _col(page, "ug", "Person12 SurnameM12") == "has"  # the crawl's roster wins
    _goto(page, "Person09 SurnameJ09")
    page.keyboard.press("Enter")
    detail = page.locator(".detail, #detail, [role=dialog]").first.inner_text()
    assert "Undergraduate Researcher in the Example Lab" in detail
    assert "has undergraduates" in detail and "none found after reading" not in detail
    assert "may have left UChicago (not confirmed)" in detail


def test_no_departure_note_without_a_review_flag(open_at: Callable[..., Any]) -> None:
    page = open_at()
    _any_role(page)
    page.keyboard.press("Escape")
    _goto(page, "Person10 SurnameK10")
    page.keyboard.press("Enter")
    detail = page.locator(".detail, #detail, [role=dialog]").first.inner_text()
    assert "may have left UChicago" not in detail


def test_n_r_and_s_on_a_lab_row_all_say_the_same_thing(open_at: Callable[..., Any]) -> None:
    """P9 QA: one phrasing for the letters that act on a person, on a lab row, and how to
    reach one (item 21: Enter on its name)."""
    page = open_at()
    _any_role(page)
    _goto(page, "Quantum Codes Lab")
    lines = {}
    for key in ("n", "r", "s"):
        page.evaluate("document.getElementById('msg').textContent = ''")
        page.keyboard.press(key)
        lines[key] = (page.locator("#msg").text_content() or "").strip()
    assert lines == {
        "n": "n writes a note on a person: Enter on the lab's name shows its people.",
        "r": "r rates a person: Enter on the lab's name shows its people.",
        "s": "s sets a person's status: Enter on the lab's name shows its people.",
    }, lines
