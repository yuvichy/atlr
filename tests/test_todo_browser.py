"""The Opportunities page (tab 3, DESIGN.md v8 and the design system, entry 117) on the static
site and, for the application kits, the real local server: programs only (DESIGN.md 33), grouped
by when (Starred, Closing this week, Next few weeks, Later, Not announced, Passed) under one header
each, no highlight column and no pills, x stars, d not for me, c done, s stages, target dates, the
kit panel and graceful degradation without the new fields.

Headless Chromium with its sandbox on; outside URLs answered locally; the clock is pinned to
``CLOCK`` (2026-12-17). Fixture fields mirror what the opportunities data adds: ``rec_level``,
``rec_why``, ``application``, ``stage``, ``kit`` and a boolean ``verified``.
"""

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import CLOCK
from v6_helpers import (
    CLIPBOARD_STUB,
    FIRST_YEARS,
    URGENT,
    URGENT_APPLIED,
    URGENT_INELIGIBLE,
    URGENT_UNCONFIRMED,
    Loaded,
    answer_locally,
    detail,
    details,
    iso_days_ago,
    launch,
    msg,
    open_url,
    patch_items,
    press,
    ready,
    sel,
    stored_items,
    v6_items,
    v6_state,
    write_v6,
)

from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
QUANTUM = "Summer Undergraduate Research in Quantum"
NEURO = "Neuroscience summer fellowship"
CS_AWARD = "CS undergraduate research award"
COMMONS = "Commons Undergraduate Research Scholars"
ARGONNE = "Argonne summer internship"
CLINIC = "Data science clinic research assistant"
KIT = "2027-01-10-first-years.md"
KIT_TEXT = """# First-year friendly research program

## At a glance

- **Link:** https://first.example.org/about

## Exactly what they ask

**Short responses**

- **Q1.** "Why this lab?" (250 words)
- **Q2.** "A project you are proud of." (max 1,500 characters)

## What I need from you

- [ ] Resume as a PDF
- [x] Transcript

## Submit steps

1. Fill in https://forms.example.org/first-years and submit.
"""
README = """# Kits

## Overlaps (shared questions)

| Topic | Asked in | Plan |
| ----- | ---------------- | ---------- |
| **A. Why research** | First-year program Q1; Commons essay | One paragraph. |
| **B. Background facts** | All six forms | Once. |
"""


def _fields(items: list[dict[str, Any]]) -> None:
    by = {i["title"]: i for i in items}
    by[URGENT_UNCONFIRMED].update(rec_level="red", rec_why="closes Monday; pays travel")
    by[QUANTUM].update(rec_level="red", rec_why="quantum lab summer, paid")
    by[NEURO].update(rec_level="yellow", rec_why="comp-neuro summer with a stipend")
    by[CS_AWARD].update(rec_level="none", rec_why="not shown")
    by[FIRST_YEARS].update(application=True, stage="working", kit=KIT)
    by[COMMONS].update(
        application={"url": "https://forms.example.org/commons", "kit": "commons.md"},
        stage="not_started",
    )
    by[CLINIC].update(verified=True)


def _ids() -> dict[str, str]:
    return {i.title: i.id for i in v6_items()}


def todo_state() -> dict[str, Any]:
    state = v6_state()
    i = _ids()
    state["items"][i[URGENT]] = {"star": True, "star_at": iso_days_ago(1)}
    state["items"][i[ARGONNE]] = {
        "star": True,
        "star_at": iso_days_ago(3),
        "done": True,
        "done_at": iso_days_ago(1),
    }
    return state


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("todo") / "site"
    write_v6(out)
    patch_items(out, _fields)
    return out


@pytest.fixture(scope="module")
def plain_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("todo-plain") / "site"
    write_v6(out)
    return out


def _go(browser: Any, base: Path, opened: list[Loaded], query: str, **kw: Any) -> Loaded:
    kw.setdefault("state", todo_state())
    loaded = open_url(browser, (base / "index.html").as_uri() + query + "#deadlines", **kw)
    ready(loaded.page)
    opened.append(loaded)
    return loaded


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []
    yield lambda query="", **kw: _go(browser, site, opened, query, **kw)
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


@pytest.fixture
def plain_opener(browser: Any, plain_site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []
    yield lambda query="", **kw: _go(browser, plain_site, opened, query, **kw)
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def sections(page: Any) -> list[tuple[str, list[str]]]:
    """Each group header with the item titles under it (the fold row and its rows are left out)."""
    value: list[tuple[str, list[str]]] = page.evaluate(
        """() => {
          // P4: a row whose stage or tags join its item cell keeps its title in .pt
          const titleOf = (td) => (td.querySelector('.pt') || td).firstChild.textContent;
          const out = [];
          for (const tr of document.querySelectorAll('#panel-deadlines tbody tr')) {
            if (tr.classList.contains('grp'))
              out.push([tr.querySelector('.grp-name').textContent, []]);
            else if (tr.classList.contains('fold-row')) break;
            else if (out.length && tr.dataset.nav)
              out[out.length - 1][1].push(titleOf(tr.querySelector('td.program')));
          }
          return out;
        }"""
    )
    return [(name, rows) for name, rows in value]


def titles_of(page: Any) -> list[str]:
    value: list[str] = page.evaluate(
        "() => Array.from(document.querySelectorAll('#panel-deadlines td.program'))"
        ".map(td => { const t = td.querySelector('.pt') || td;"
        " return t.firstChild ? t.firstChild.textContent : ''; })"
    )
    return value


def go_title(page: Any, title: str) -> None:
    press(page, "Home")
    for _ in range(80):
        name = page.evaluate(
            "() => { const td = document.querySelector('#panel-deadlines tr.sel td.program');"
            " const r = td && (td.querySelector('.pt') || td);"
            " return r && r.firstChild && r.firstChild.textContent; }"
        )
        if name == title:
            return
        press(page, "ArrowDown")
    raise AssertionError(f"{title} not reachable")


def test_opportunities_groups_the_rows_by_when_in_order(opener: Opener) -> None:
    page = opener().page
    assert page.locator("#tab-deadlines .tab-name").inner_text() == "Opportunities"
    got = sections(page)
    assert [name for name, _ in got] == [
        "Starred",  # v18: what you starred is pinned on top
        "Closing this week",
        "Next few weeks",
        "Later",
    ]  # DESIGN.md 33: programs only; the starred professors live in People › Email list
    rows = dict(got)
    assert rows["Starred"] == [URGENT, ARGONNE]  # a done star keeps its place, marked done
    # v20: every dated program still open is in its date group, a pick or not (the 2nd-year
    # fellowship greyed, not hidden)
    # D038 (turned round): the starred row stands in its date group too
    assert rows["Closing this week"] == [
        URGENT_APPLIED,
        URGENT_UNCONFIRMED,
        URGENT_INELIGIBLE,
        URGENT,
    ]
    assert rows["Next few weeks"] == [QUANTUM, "Quantum hackathon"]  # v20: an event to apply to
    assert rows["Later"] == [COMMONS, FIRST_YEARS, CLINIC, NEURO, CS_AWARD]
    everything = " ".join(titles_of(page))
    for name in ("Ivan Petrov", "Madoc Okafor", "Rainier Ortega", "Edric Sorensen"):
        assert name not in everything
    folds = page.locator("#panel-deadlines tr.fold-row").all_inner_texts()
    assert [t.split(" · ")[0] for t in folds] == ["▸ 1 with no date announced", "▸ 1 passed"]


def test_each_item_is_listed_once(opener: Opener) -> None:
    page = opener().page
    keys = page.evaluate(
        "() => Array.from(document.querySelectorAll('#panel-deadlines tr[data-nav]'))"
        ".map(r => r.dataset.key)"
    )
    assert len(keys) == len(set(keys))


def test_there_is_no_highlight_column_or_pill_and_the_group_says_when(opener: Opener) -> None:
    """The group header says "Closing this week" once; no row carries a pill, a caption or a "?"."""
    page = opener().page
    assert page.locator("#panel-deadlines th[data-col=flag], #panel-deadlines td.flag").count() == 0
    assert page.locator("#panel-deadlines .flag-red, #panel-deadlines .flag-yellow").count() == 0
    text = page.locator("#panel-deadlines").inner_text()
    for words in ("closing soon", "worth a look", "follow-up due", "unrated", "highlight"):
        assert words not in text
    assert page.locator("#panel-deadlines td.left:text-matches('^!')").count() == 0
    cells = page.locator("#panel-deadlines td.date, #panel-deadlines td.left").all_inner_texts()
    assert not any("?" in c for c in cells)
    rows = dict(sections(page))
    assert URGENT_UNCONFIRMED in rows["Closing this week"]  # was "closing soon": 4 days
    assert QUANTUM in rows["Next few weeks"]  # was "worth a look", 34 days away


def test_nothing_on_the_page_is_bold_for_no_reason(opener: Opener) -> None:
    """Nothing is bold without a reason. Names, dates and counts stay regular."""
    page = opener().page
    weights = page.evaluate(
        """() => [...document.querySelectorAll('#panel-deadlines tr[data-nav] td')]
          .map((td) => parseInt(getComputedStyle(td).fontWeight))"""
    )
    assert weights and all(w < 600 for w in weights), sorted(set(weights))


def test_the_why_follows_the_title(opener: Opener) -> None:
    page = opener(width=1440 + 224).page  # v8c: the old 1440 columns beside the sidebar (224, P7)
    why = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-deadlines .t-why'))
          .map(w => w.closest('td').textContent)"""
    )
    assert f"{QUANTUM} · quantum lab summer, paid" in why
    assert all("not shown" not in w for w in why)
    assert page.locator("#panel-deadlines td.kind").count() == 0  # no kind column here


def test_x_accepts_a_pick_into_to_do_and_d_dismisses_one(opener: Opener) -> None:
    page = opener().page
    go_title(page, NEURO)
    press(page, "x")
    neuro = page.locator(f"#panel-deadlines tr[data-key='{_ids()[NEURO]}']")
    assert "sec-todo" in neuro.get_attribute("class")  # chosen now
    assert neuro.locator("td.star").inner_text().strip() != ""
    # D038 (turned round): in the Starred section and still in its place, the cursor on it
    assert NEURO in dict(sections(page))["Starred"] and NEURO in dict(sections(page))["Later"]
    assert sel(page)["key"] == _ids()[NEURO]
    go_title(page, QUANTUM)
    press(page, "d")
    assert QUANTUM not in [
        t for _, rows in sections(page) for t in rows
    ]  # moved down, off the list
    stored = stored_items(page)
    assert stored[_ids()[NEURO]]["star"] is True
    assert stored[_ids()[QUANTUM]]["nfm"] is True


def test_c_marks_a_to_do_row_done_and_back(opener: Opener) -> None:
    page = opener().page
    go_title(page, URGENT)
    press(page, "c")
    rows = dict(sections(page))
    # DESIGN.md 33: no "Done" group here; a done star keeps its place in Starred, marked done
    assert URGENT in rows["Starred"] and "Done" not in rows
    assert stored_items(page)[_ids()[URGENT]]["done"] is True
    done = page.locator("#panel-deadlines tr.is-done td.program", has_text=URGENT)
    assert done.count() == 2  # in Starred and in its place
    go_title(page, URGENT)
    press(page, "c")
    assert URGENT in dict(sections(page))["Starred"]  # still starred: back on top
    assert "done" not in stored_items(page)[_ids()[URGENT]]


def test_c_on_an_application_explains_stages(opener: Opener) -> None:
    page = opener().page
    go_title(page, COMMONS)
    press(page, "c")
    assert "s moves this one on" in msg(page)


def test_s_moves_an_application_through_its_stages(opener: Opener) -> None:
    page = opener().page

    def stage() -> list[str]:
        # the stage column, or (P4, when it has given way) the stage words after the title
        words: list[str] = page.evaluate(
            "() => { const tr = document.querySelector('#panel-deadlines tr.sel');"
            " const c = tr.querySelector('td.status') || tr.querySelector('td.program .ps');"
            " return c.textContent.replace(/^\\s*·\\s*/, ''); }"
        ).split()
        return words

    go_title(page, COMMONS)
    assert stage() == ["not", "started"]
    seen: list[str] = []
    for _ in range(4):
        press(page, "s")
        seen.append(stage()[0])
    assert seen[:3] == ["working", "submitted", "result"]
    go_title(page, FIRST_YEARS)
    assert stage()[0] == "working"  # seeded by the data
    press(page, "s")
    assert stage()[0] == "submitted"
    assert stored_items(page)[_ids()[FIRST_YEARS]]["app"] == "applied"


def test_a_target_date_dates_an_undated_to_do(opener: Opener) -> None:
    page = opener().page
    assert dict(sections(page))["Starred"] == [URGENT, ARGONNE]  # undated: after the dated star
    go_title(page, ARGONNE)
    details(page)
    assert "Target date" in detail(page)
    page.click('#detail .act[data-act="due"][data-value="3"]')
    assert stored_items(page)[_ids()[ARGONNE]]["due"] == "2026-12-20"
    # dated now: it moves up among the stars, soonest first (DESIGN.md 33)
    starred = [t.split(" · ")[0] for t in dict(sections(page))["Starred"]]
    assert starred == [ARGONNE, URGENT]
    row = (
        page.locator("#panel-deadlines tr[data-nav]")
        .filter(has=page.locator("td.program", has_text=ARGONNE))
        .first
    )
    # D174: beside the open panel the days left stand in the date cell (their column has no room)
    assert row.locator("td.date").inner_text() == "Dec 20 · 3d"
    assert row.locator("td.flag").count() == 0
    page.click('#detail .act[data-act="due"][data-value=""]')
    assert "due" not in stored_items(page)[_ids()[ARGONNE]]


def test_the_panel_follows_the_cursor_row(opener: Opener) -> None:
    page = opener().page
    details(page)
    for title in (URGENT, COMMONS, CLINIC):
        go_title(page, title)
        assert page.locator("#detail .d-title").inner_text().endswith(title)


def test_a_pick_explains_itself_in_the_panel(opener: Opener) -> None:
    page = opener().page
    go_title(page, URGENT_UNCONFIRMED)
    details(page)
    text = detail(page)
    # P5: one "Why it's here" line (was "Why Claude picked it" plus "Why listed")
    # the line starts with a capital whatever the lens (P5 QA: "ML ·" but "quantum ·")
    assert "Why it's here" in text and "Closes Monday; pays travel" in text
    assert "Why Claude picked it" not in text and "Why listed" not in text


def test_an_application_on_file_says_where_the_questions_are(opener: Opener) -> None:
    page = opener().page
    go_title(page, FIRST_YEARS)
    details(page)
    text = detail(page)
    assert "local/applications/" + KIT in text and "atlr serve" in text
    assert "never drafts one" in text
    # one stage control (DESIGN 51: the strip beside the links, as on every program)
    assert "Your status" not in text and page.locator("#detail .d-stage").count() == 1
    assert "Stage" not in text
    # the data seeds it "working", so clearing would read "working" again: no dead "not started"
    assert page.locator('#detail .act[data-act="set-status"]').all_inner_texts() == [
        "working",
        "submitted",
        "interview",
        "result",
    ]


def test_f_opens_the_form_and_explains_elsewhere(opener: Opener) -> None:
    page = opener().page
    go_title(page, COMMONS)
    press(page, "f")
    assert "forms.example.org" in msg(page)
    go_title(page, URGENT)
    press(page, "f")
    assert "f opens an application's form" in msg(page)


def test_the_data_verified_flag_is_not_a_checked_deadline(opener: Opener) -> None:
    page = opener().page
    # v20: it is listed by its date like every open program, but never as a pick
    assert CLINIC in [t for _, rows in sections(page) for t in rows]
    clinic = page.locator("#panel-deadlines tr[data-nav]").filter(
        has=page.locator(f"td.program:text-is('{CLINIC}')")
    )
    assert "sec-rec" not in (clinic.get_attribute("class") or "")
    assert "checked" not in page.locator("#panel-deadlines").inner_text().split("\n")


def test_without_any_new_fields_or_choices_the_page_is_the_full_list(
    plain_opener: Opener,
) -> None:
    page = plain_opener(state={"version": 2, "items": {}, "manual": []}).page
    assert page.locator("#panel-deadlines tr.fold-row").count() == 0
    assert page.locator("#panel-deadlines tr.grp").count() >= 1
    titles = titles_of(page)
    assert URGENT in titles and COMMONS in titles
    assert page.locator("#panel-deadlines td.flag").count() == 0


def test_with_only_people_chosen_the_page_lists_programs_only(plain_opener: Opener) -> None:
    i = _ids()
    state = {"version": 2, "items": {i["Ivan Petrov"]: {"level": "emailed"}}, "manual": []}
    page = plain_opener(state=state).page
    rows = dict(sections(page))
    # DESIGN.md 33: an email in progress is in People › Email list, not here
    assert "Emails in progress" not in rows and "Starred" not in rows
    assert "Ivan Petrov" not in " ".join(titles_of(page))
    assert page.locator("#panel-deadlines tr.todo-empty").count() == 0


def test_a_search_lists_matches_in_every_section_and_the_list(opener: Opener) -> None:
    page = opener().page
    page.fill("#search", "research")
    page.keyboard.press("Enter")
    titles = titles_of(page)
    assert CS_AWARD in titles  # from the list, without opening the fold
    assert page.locator("#panel-deadlines tr.fold-row").count() == 0


def test_enter_on_the_fold_lists_everything_else(opener: Opener) -> None:
    page = opener().page
    press(page, "End")
    press(page, "Enter")
    titles = titles_of(page)
    assert CS_AWARD in titles
    assert page.locator("#panel-deadlines tr.fold-row").last.inner_text().startswith("▾ 1 passed")


def test_footer_and_help_name_the_new_keys(opener: Opener) -> None:
    page = opener(width=1920).page
    keys = page.locator("#keys").inner_text()
    assert "c done" in keys and "x star" in keys and "d not doing" in keys
    help_text = page.locator("#help").inner_text()
    assert "2 To do" in help_text and "3 Opportunities" in help_text
    assert "not started → working → submitted → result" in help_text  # the s key's stages
    assert "closing soon" not in help_text


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_group_headers_fit_and_nothing_scrolls_sideways(opener: Opener, width: int) -> None:
    page = opener(width=width).page
    cut = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-deadlines tr.grp td'))
          .filter(td => td.scrollWidth > td.clientWidth + 1).map(td => td.textContent)"""
    )
    assert cut == []
    assert page.evaluate(
        "(() => { const v = document.getElementById('views');"
        " return v.scrollWidth <= v.clientWidth; })()"
    )


# ---- the kit panel against the real server -------------------------------------------------


@pytest.fixture
def served(site: Path, tmp_path: Path) -> Iterator[str]:
    local = tmp_path / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    (kits / KIT).write_text(KIT_TEXT, encoding="utf-8")
    (kits / "README.md").write_text(README, encoding="utf-8")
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


def _serve_page(browser: Any, url: str, width: int = 1440) -> Any:
    context = browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce")
    context.route(
        "**/*", lambda r: r.continue_() if "127.0.0.1" in r.request.url else answer_locally(r)
    )
    context.add_init_script(CLIPBOARD_STUB)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.clock.set_fixed_time(CLOCK)
    page.goto(url + "#deadlines")
    ready(page)
    return context, page, errors


def test_the_application_panel_shows_the_kit(browser: Any, served: str) -> None:
    context, page, errors = _serve_page(browser, served)
    try:
        go_title(page, FIRST_YEARS)
        details(page)
        page.wait_for_selector("#detail .kit-q")
        text = detail(page)
        assert "Questions · from " + KIT in text
        assert "250 words" in text and "max 1,500 characters" in text
        assert "Overlaps with your other applications" in text
        assert "A. Why research" in text and "B. Background facts" in text
        assert "Resume as a PDF" in text and "Transcript (done)" in text
        assert "never drafts one" in text
        form = page.locator("#detail .d-links a").first  # DESIGN 51: said once, first
        assert form.inner_text() == "Application form ↗"
        assert form.get_attribute("href") == "https://forms.example.org/first-years"
        assert (
            page.locator("#panel-deadlines tr.sel a.cell-link").get_attribute("href")
            == "https://forms.example.org/first-years"
        )
        go_title(page, COMMONS)
        page.wait_for_selector("#detail .d-sec")
        page.wait_for_function(
            "() => /Could not read commons.md/.test(document.getElementById('detail').innerText)"
        )
        assert errors == []
    finally:
        context.close()


# ---- names win over "who can apply" with the panel open (DESIGN.md v12) -----------------------


def _columns(page: Any) -> dict[str, float]:
    cols: dict[str, float] = page.evaluate(
        "() => Object.fromEntries(Array.from(document.querySelectorAll("
        "'#panel-deadlines thead th')).map(t => [t.dataset.col, t.getBoundingClientRect().width]))"
    )
    return cols


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_with_the_panel_open_the_item_name_gets_room_before_the_other_columns(
    opener: Opener, width: int
) -> None:
    page = opener(width=width).page
    if page.locator("#detail").is_hidden():
        details(page)
    cols = _columns(page)
    assert cols["program"] >= 400, cols  # the promise: 400px for the name
    assert "kind" not in cols  # the panel says the kind
    if "who" in cols:
        # "who can apply" shrinks to its narrowest (150px, plus the few px the layout leaves over)
        assert cols["who"] <= 180, cols
    if width < 1500:
        # days left gives way before the name does. P4's sparse columns (DESIGN.md 36) had kept
        # it on screen from 1440; P7's 224px sidebar (DESIGN.md 39) takes that 40px back
        assert "left" not in cols
    else:
        assert cols["left"] > 0
