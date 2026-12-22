"""P6 (DESIGN.md 38): the header bands of the list pages.

- Within one page, switching tabs never moves the table: People's All, Starred and Email list
  share one header y, and so do Opportunities and Funded, at 1280, 1440 and 1920.
- On a page with tabs the right-hand group (notices, the count, ⋯) ends the tab row, as it
  already did on To do; People's count and the Email list's words sit there, never on a line
  of their own. Coverage's count sits in that group on its toolbar line.
- The top bar never scrolls: a long "not saved" note gives way (ellipsis) before ⋯ would leave
  the screen.
- The † legend never shows on To do (its rows carry no links, so no †).
- The Opportunities band names one item, from the tab on screen: the soonest open item that is
  yours, else the soonest core one (P7's order), never off-topic or a row the list hides, and
  no "then …" tail. Funded adds the one count its table does not say: how many pay for travel.
- Every number in a band has its noun on the same line (Rule 7).

Headless Chromium on a generated site with fake data; the clock is pinned to Thu 17 Dec 2026."""

import re
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, person, program
from test_site_browser import serve
from v6_helpers import Loaded, launch, open_url, patch_items, press, ready, write

from atelier.fit import config_json, load_fit
from atelier.models import Coverage, DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]
WIDTHS = [(1280, 800), (1440, 900), (1920, 1080)]
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)

OFF_HACK = "Off-topic fake hackathon closing today"
MAYBE_SOON = "Maybe-tier fake workshop"
CORE_SOON = "Core fake research program"
CORE_LATER = "Later core fake fellowship"
TRAVEL_MAYBE = "Fake travel-tagged conference"
TRAVEL_CORE = "Core fake travel grant"
STAR_LATER = "Starred fake summer school"
UNC_CORE = "Unconfirmed core fake fellowship"
PEOPLE = ["Ada Fakeperson", "Ben Fakeperson", "Cy Fakeperson", "Di Fakeperson"]
RESEARCHED = "Di Fakeperson"  # an address only AI research found: a † in People


def _day(n: int) -> date:
    return TODAY + timedelta(days=n)


def items() -> list[Opportunity]:
    real = DeadlineKind.REAL

    def dated(title: str, kind: OppType, n: int) -> Opportunity:
        return program(title, kind, deadline=_day(n), deadline_kind=real)

    return [
        dated(OFF_HACK, OppType.EVENT, 0),
        dated(MAYBE_SOON, OppType.EVENT, 1),
        dated(TRAVEL_MAYBE, OppType.EVENT, 2),
        dated(CORE_SOON, OppType.POSITION, 6),
        dated(TRAVEL_CORE, OppType.FUNDING, 9),
        dated(CORE_LATER, OppType.POSITION, 20),
        dated(STAR_LATER, OppType.EVENT, 30),
        program(
            UNC_CORE, OppType.FUNDING, deadline=_day(40), deadline_kind=DeadlineKind.UNCONFIRMED
        ),
        *[person(n, "physics", 0.9 - k / 10) for k, n in enumerate(PEOPLE)],
    ]


TIER = {
    OFF_HACK: "off-topic",
    MAYBE_SOON: "maybe",
    TRAVEL_MAYBE: "maybe",
    CORE_SOON: "core",
    TRAVEL_CORE: "core",
    CORE_LATER: "core",
    STAR_LATER: "maybe",
    UNC_CORE: "core",
}
FIELDS: dict[str, dict[str, Any]] = {
    OFF_HACK: {"opp_type": "hackathon", "category": "competition"},
    TRAVEL_MAYBE: {"category": "travel", "opp_type": "conference_travel"},
    TRAVEL_CORE: {"category": "travel", "opp_type": "travel_grant"},
}


def _patch(rows: list[dict[str, Any]]) -> None:
    for r in rows:
        t = r["title"]
        if t in TIER:
            r.update(fit_tier=TIER[t], fit_why="fake why")
        r.update(FIELDS.get(t, {}))
        if t == TRAVEL_CORE:  # its page says first-years can apply (the y filter keeps it)
            r["assessment"] = {"open_score": 5}
        if t == RESEARCHED:
            r["contact_email"] = None
            r["contacts"] = {"research_email": "di.fake@uchicago.edu"}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("bands") / "site"
    config = load_fit(ROOT / "fit.example.toml")
    write(
        out,
        items(),
        fit=config_json(config),
        coverage=[
            Coverage("Physics", "https://physics.example.edu/people", "ok", 1270, ""),
            Coverage("Chemistry", "https://chem.example.edu/people", "failed", 0, "timed out"),
        ],
    )
    patch_items(out, _patch)
    return out


def ids() -> dict[str, str]:
    return {i.title: i.id for i in items()}


def state(star: tuple[str, ...] = ()) -> dict[str, Any]:
    i = ids()
    rec = {"star": True, "star_at": "2026-12-16T10:00:00Z"}
    return {"version": 2, "items": {i[t]: dict(rec) for t in (*PEOPLE[:3], *star)}}


Opener = Callable[..., Loaded]


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(
        hash_: str = "#deadlines",
        width: int = 1440,
        height: int = 900,
        st: dict[str, Any] | None = None,
    ) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            width=width,
            height=height,
            state=st if st is not None else state(),
            init=NOTICES,
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def to_tab(page: Any, tab: str) -> None:
    page.evaluate(f"location.hash = '#{tab}'")
    page.wait_for_selector(f"#panel-{tab if tab != 'funded' else 'deadlines'}:not([hidden])")
    page.wait_for_timeout(150)


def thead_y(page: Any) -> float:
    y: float = page.evaluate(
        """() => { const t = [...document.querySelectorAll('main .panel:not([hidden]) table')]
             .find((x) => x.getClientRects().length);
           return t.querySelector('thead').getBoundingClientRect().top; }"""
    )
    return y


def band(page: Any) -> str:
    """Everything the header says besides its controls: the strip and the count."""
    text: str = page.evaluate(
        """() => ['#lens-strip', '#tb-count'].map((s) => document.querySelector(s))
             .filter((n) => n && n.getClientRects().length)
             .map((n) => n.innerText.replace(/\\s+/g, ' ').trim()).join(' | ')"""
    )
    return text


def lead(page: Any) -> str:
    loc = page.locator("#lens-strip .lead")
    return str(loc.inner_text()) if loc.count() else ""


def listed(page: Any) -> list[str]:
    out: list[str] = page.evaluate(
        """() => [...document.querySelectorAll('#panel-deadlines tbody tr[data-nav]:not(.fold-row)')]
             .map((r) => r.querySelector('td.program, td.title'))
             .filter(Boolean)
             .map((t) => (t.firstChild ? t.firstChild.textContent : t.textContent).trim())"""
    )
    return out


# ---- 1. switching tabs never moves the table --------------------------------------------------


@pytest.mark.parametrize(("width", "height"), WIDTHS)
def test_people_tabs_share_one_header_y(opener: Opener, width: int, height: int) -> None:
    page = opener("#people", width=width, height=height).page
    ys = {}
    for tab in ("people", "starred", "email"):
        to_tab(page, tab)
        ys[tab] = thead_y(page)
        # the count, or the Email list's words, end the tab row; no line of its own
        assert page.locator("#lens-strip").is_hidden(), tab
        count = page.locator("#subtabs #tb-count")
        assert count.is_visible(), tab
        assert count.inner_text().strip(), tab
    assert max(ys.values()) - min(ys.values()) <= 1, ys
    to_tab(page, "email")
    assert re.match(r"\d+ to email · \d+ waiting", page.inner_text("#subtabs #tb-count"))


@pytest.mark.parametrize(("width", "height"), WIDTHS)
def test_opportunities_and_funded_share_one_header_y(
    opener: Opener, width: int, height: int
) -> None:
    page = opener("#deadlines", width=width, height=height).page
    a = thead_y(page)
    to_tab(page, "funded")
    assert abs(thead_y(page) - a) <= 1


@pytest.mark.parametrize(("width", "height"), WIDTHS)
def test_the_right_hand_group_ends_the_tab_row_and_nothing_scrolls(
    opener: Opener, width: int, height: int
) -> None:
    page = opener("#people", width=width, height=height).page
    for tab in ("people", "starred", "email", "deadlines", "funded", "todo"):
        to_tab(page, tab)
        assert page.locator("#subtabs #more").is_visible(), tab
        for row in ("#subtabs", "#toolbar"):
            over = page.evaluate(
                "(s) => { const r = document.querySelector(s);"
                " return r.scrollWidth - r.clientWidth; }",
                row,
            )
            assert over <= 1, (tab, row, over)
    # a page without tabs keeps the group on its toolbar line
    to_tab(page, "coverage")
    assert page.locator("#toolbar #more").is_visible()


def test_a_long_not_saved_note_never_pushes_the_more_button_off_screen(
    browser: Any, site: Path
) -> None:
    srv = serve(browser, site, lambda: (500, "oops"), put_status=500)
    page = srv.loaded.page
    try:
        page.wait_for_selector("#disk-note:not([hidden])")
        for tab in ("people", "coverage", "you"):
            page.evaluate(f"location.hash = '#{tab}'")
            page.wait_for_timeout(300)
            note = page.locator("#disk-note")
            assert (note.text_content() or "").startswith("! not saved to disk")
            assert note.is_visible()
            box = page.evaluate(
                """() => { const m = document.getElementById('more').getBoundingClientRect();
                  const n = document.getElementById('disk-note');
                  const row = n.closest('[data-tb-row]');
                  return {right: m.right, win: innerWidth, over: row.scrollWidth - row.clientWidth,
                          cut: n.scrollWidth > n.clientWidth + 1,
                          ell: getComputedStyle(n).textOverflow,
                          said: n.getAttribute('aria-description') || ''}; }"""
            )
            assert 0 < box["right"] <= box["win"], (tab, box)
            assert box["over"] <= 1, (tab, box)
            # cut only with an ellipsis, and the whole note is still read out
            assert not box["cut"] or box["ell"] == "ellipsis", (tab, box)
            assert box["said"].startswith("not saved to disk"), (tab, box)
    finally:
        srv.loaded.context.close()


def test_coverage_count_sits_in_the_right_hand_group(opener: Opener) -> None:
    page = opener("#coverage").page
    assert page.locator("#lens-strip").is_hidden()
    count = page.locator("#toolbar #tb-count")
    assert count.is_visible()
    # D193: "1,270 people found" counted people twice and matched no other number; it is gone
    assert count.inner_text() == "2 lists read · 1 failed"


# ---- 2. no † legend without a † -----------------------------------------------------------------


def test_no_dagger_legend_on_pages_without_a_dagger(opener: Opener) -> None:
    # the fixture has a researched address (the legend used to show on To do for any)
    page = opener("#people").page
    for tab in ("people", "starred", "email", "todo", "applications", "deadlines"):
        to_tab(page, tab)
        daggers = page.locator(".panel:not([hidden]) .lk-mark:text-is('†')").count()
        if not daggers:
            assert page.locator("#mark-legend").is_hidden(), tab
        assert "† email from AI research" not in band(page), tab


# ---- 3. the band names one item, from the tab on screen ---------------------------------------


def test_the_band_names_the_next_core_item_never_an_off_topic_one(opener: Opener) -> None:
    page = opener("#deadlines").page
    text = lead(page)
    assert text == f"next for you: {CORE_SOON} · Dec 23 · 6 days", text
    whole = band(page)
    for other in (OFF_HACK, MAYBE_SOON, TRAVEL_MAYBE, TRAVEL_CORE, CORE_LATER):
        assert other not in whole, other
    assert "then" not in whole
    assert CORE_SOON in listed(page)


def test_your_own_item_comes_before_any_core_one(opener: Opener) -> None:
    page = opener("#deadlines", st=state(star=(STAR_LATER,))).page
    assert lead(page) == f"next for you: {STAR_LATER} · Jan 16 · 30 days"


def test_funded_names_an_item_in_funded_and_says_how_many_pay_for_travel(
    opener: Opener,
) -> None:
    page = opener("#funded").page
    names = listed(page)
    assert CORE_SOON not in names and TRAVEL_CORE in names
    assert lead(page) == f"next for you: {TRAVEL_CORE} · Dec 26 · 9 days"
    assert "2 pay for travel" in band(page)


def test_with_the_fit_menu_set_the_band_never_names_a_hidden_row(opener: Opener) -> None:
    page = opener("#deadlines").page
    page.click("#tier")
    # D033: the filter speaks in the fit's numbers. Nothing here is rated 5, so the list is empty
    page.locator('#menu .opt[data-value="5"]').click()
    page.wait_for_timeout(200)
    names = listed(page)
    assert CORE_SOON not in names
    text = lead(page)
    # no row of yours and no core row is listed: the band names nothing rather than a maybe
    assert "next for you" not in text
    for title in (CORE_SOON, CORE_LATER, TRAVEL_CORE, UNC_CORE):
        assert title not in band(page)


def test_an_unconfirmed_date_carries_the_tables_mark_in_the_band(opener: Opener) -> None:
    i = ids()
    hide = {"nfm": True}
    st = state()
    for t in (CORE_SOON, TRAVEL_CORE, CORE_LATER):
        st["items"][i[t]] = dict(hide)
    page = opener("#deadlines", st=st).page
    assert lead(page) == f"next for you: {UNC_CORE} · ~Jan 26 · 40 days"
    assert "~ date not confirmed" in band(page)


def test_funded_shows_no_unconfirmed_note_when_none_of_its_rows_has_one(opener: Opener) -> None:
    page = opener("#funded").page
    assert "~ date not confirmed" not in band(page)


# ---- 4. every number has its noun (Rule 7) ----------------------------------------------------

BARE = re.compile(r"^[\d,.]+$")


@pytest.mark.parametrize(("width", "height"), WIDTHS)
def test_every_number_in_a_band_names_itself(opener: Opener, width: int, height: int) -> None:
    page = opener("#people", width=width, height=height).page
    for tab in ("people", "starred", "email", "deadlines", "funded", "coverage", "todo"):
        to_tab(page, tab)
        text = band(page)
        for part in re.split(r" · | \| ", text):
            assert not BARE.match(part.strip()), (tab, part, text)


# QA P6 (HIGH): a "not saved" note with the server's reason (a 400) or the 412 retry text is long.
# In the tab row it wrapped to 2-3 lines (the first cut off above the screen, the last over the
# toolbar's controls) because only .toolbar had nowrap. It must stay one line, ending in "…".
LONG_REASON = (
    "invalid state: items.abc123.lens must be one of all, starred, email, deadlines, funded;"
    " got 'opportunities' and the record was kept in this browser until it is fixed"
)


@pytest.mark.parametrize(
    ("width", "height", "status", "said"),
    [
        *[(w, h, 400, "items.abc123.lens") for w, h in WIDTHS],
        # the 412 retry text: "…: another tab keeps saving; reload this page"
        (1280, 800, 412, "another tab keeps saving"),
    ],
)
def test_a_long_not_saved_reason_stays_one_line_in_the_tab_row(
    browser: Any, site: Path, width: int, height: int, status: int, said: str
) -> None:
    srv = serve(browser, site, lambda: (204, ""), put_status=status, put_body=LONG_REASON)
    page = srv.loaded.page
    try:
        page.set_viewport_size({"width": width, "height": height})
        ready(page)
        to_tab(page, "deadlines")
        press(page, "s")  # a change, so a save, which the server refuses
        page.wait_for_function(
            "(s) => (document.getElementById('disk-note').textContent || '').includes(s)",
            arg=said,
            timeout=15000,
        )
        for tab in ("people", "starred", "email", "deadlines", "funded", "todo"):
            page.evaluate(f"location.hash = '#{tab}'")
            page.wait_for_timeout(250)
            box = page.evaluate(
                """() => { const n = document.getElementById('disk-note');
                  const r = n.getBoundingClientRect();
                  const line = parseFloat(getComputedStyle(n).lineHeight)
                    || parseFloat(getComputedStyle(n).fontSize) * 1.6;
                  const row = n.closest('[data-tb-row]');
                  const rr = row.getBoundingClientRect();
                  const m = document.getElementById('more').getBoundingClientRect();
                  const ctl = [...document.querySelectorAll('#toolbar > :not(.bar-right)')]
                    .filter((c) => c.getClientRects().length)
                    .map((c) => c.getBoundingClientRect().top);
                  return {top: r.top, bottom: r.bottom, h: r.height, line,
                          rowTop: rr.top, rowBottom: rr.bottom, inSubtabs: !!n.closest('#subtabs'),
                          ctlTop: ctl.length ? Math.min(...ctl) : null,
                          cut: n.scrollWidth > n.clientWidth + 1,
                          ell: getComputedStyle(n).textOverflow,
                          ws: getComputedStyle(n).whiteSpace,
                          more: m.right, win: innerWidth,
                          said: n.getAttribute('aria-description') || ''}; }"""
            )
            where = (width, tab, box)
            assert box["inSubtabs"], where
            # one line, inside its own row, above the toolbar's controls
            assert box["h"] <= box["line"] + 1, where
            assert box["top"] >= box["rowTop"] - 1 and box["bottom"] <= box["rowBottom"] + 1, where
            assert box["top"] >= 0, where
            if box["ctlTop"] is not None:
                assert box["bottom"] <= box["ctlTop"], where
            # cut with "…", never wrapped; the whole reason is still read out
            assert box["ws"] == "nowrap", where
            assert box["ell"] == "ellipsis", where
            # (whether it is cut depends on the row: with "! not saved: <reason>" the long 400
            # reason fits whole at 1920 on a tab row with short tabs, which is the point)
            assert said in box["said"], where
            assert 0 < box["more"] <= box["win"], where
    finally:
        srv.loaded.context.close()


# QA P6 final (LOW): with a reason, the 44-character prefix "not saved to disk (kept in this
# browser): " used up the row, so the reason (the one thing to do: "reload this page") was cut to
# "…". With a reason the note reads "! not saved: <reason>"; the whole sentence stays in its
# aria-description. Without a reason it is unchanged.
RETRY_TEXT = "another tab keeps saving; reload this page"


@pytest.mark.parametrize(("width", "height"), [(1280, 800), (1440, 900)])
def test_a_not_saved_reason_is_shown_whole_after_a_short_prefix(
    browser: Any, site: Path, width: int, height: int
) -> None:
    srv = serve(browser, site, lambda: (204, ""), put_status=412)
    page = srv.loaded.page
    try:
        page.set_viewport_size({"width": width, "height": height})
        ready(page)
        to_tab(page, "deadlines")
        press(page, "s")  # a change, so a save, which the server keeps refusing
        page.wait_for_function(
            "(s) => (document.getElementById('disk-note').textContent || '').includes(s)",
            arg=RETRY_TEXT,
            timeout=15000,
        )
        for tab in ("people", "starred", "email", "coverage"):
            page.evaluate(f"location.hash = '#{tab}'")
            page.wait_for_timeout(250)
            note = page.locator("#disk-note")
            assert note.text_content() == "! not saved: " + RETRY_TEXT, (width, tab)
            assert note.get_attribute("aria-description") == (
                "not saved to disk (kept in this browser): " + RETRY_TEXT
            ), (width, tab)
            cut = note.evaluate("n => n.scrollWidth > n.clientWidth + 1")
            assert not cut, (width, tab)  # "reload this page" is on screen
            more = page.evaluate("document.getElementById('more').getBoundingClientRect().right")
            assert 0 < more <= width, (width, tab)
    finally:
        srv.loaded.context.close()


# QA P6 (MEDIUM): "450 pay for travel" counted every Funded row while the list and its match
# count followed the search and the 1st-years filter ("450 pay for travel   0 match"). The travel
# count follows the same rows as the list, and steps aside while a search is on: the match count
# is the one number a search needs, and two counts side by side read as one phrase.


def search(page: Any, q: str) -> None:
    page.fill("#search", q)
    page.wait_for_timeout(400)


def test_the_travel_count_follows_the_first_year_filter(opener: Opener) -> None:
    page = opener("#funded").page
    assert "2 pay for travel" in band(page)
    press(page, "y")
    page.wait_for_timeout(200)
    assert TRAVEL_MAYBE not in listed(page) and TRAVEL_CORE in listed(page)
    assert "1 pay for travel" in band(page), band(page)


@pytest.mark.parametrize("q", ["zzzqqq", "fake"])
def test_the_travel_count_steps_aside_while_a_search_is_on(opener: Opener, q: str) -> None:
    page = opener("#funded").page
    search(page, q)
    text = band(page)
    assert re.search(r"\d+ match", text), text
    assert "pay for travel" not in text, text
    search(page, "")
    assert "2 pay for travel" in band(page)


# QA P6 (a11y): the right-hand group (⋯, the count, notices) ends the tab row, but a tablist
# holds only tabs: the tabs have a list of their own inside the row, and the group sits beside it.
def test_the_tab_rows_tablist_holds_only_tabs(opener: Opener) -> None:
    page = opener("#people").page
    for tab in ("people", "email", "deadlines", "funded", "todo"):
        to_tab(page, tab)
        got = page.evaluate(
            """() => { const lists = [...document.querySelectorAll('#subtabs [role=tablist],'
                 + '#subtabs[role=tablist]')];
               return {n: lists.length,
                       kids: lists.flatMap((l) => [...l.children].map((c) => c.getAttribute('role'))),
                       more: Boolean(document.getElementById('more').closest('[role=tablist]')),
                       count: Boolean(document.getElementById('tb-count').closest('[role=tablist]')),
                       inRow: Boolean(document.getElementById('more').closest('#subtabs'))}; }"""
        )
        assert got["n"] == 1, (tab, got)
        assert set(got["kids"]) == {"tab"}, (tab, got)
        assert not got["more"] and not got["count"], (tab, got)
        assert got["inRow"], (tab, got)
