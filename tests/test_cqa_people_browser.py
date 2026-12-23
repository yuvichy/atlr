"""Combined QA (DESIGN 50) on People: the links column at 1280 with a status, status words
whole, Starred's count, a star the AI filter hid, a search past the AI filter, → in the panel,
and a toolbar menu opened from the table returning there.

Headless Chromium; the invented v6 world (every name a placeholder).
"""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import PROGRAM_EXTRAS, extras_for, inject
from test_email_links_keys_browser import STARRED, _links
from v6_helpers import (
    CLOCK,
    details,
    iso_days_ago,
    launch,
    open_url,
    patch_items,
    press,
    v6_items,
    v6_state,
    write,
    write_v6,
)

from atelier.models import Opportunity
from atelier.people_dedupe import dedupe_people

pytestmark = pytest.mark.browser

NO_AI_STAR = "Edric Sorensen"  # starred, rated as not using AI
NO_AI = "Beatrix Holm"  # not starred, rated as not using AI
OUTSIDER = "Ivan Petrov"  # starred, not verified as current faculty
DRAFTED = "Madoc Okafor"  # "drafted today"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def _world(items: list[dict[str, Any]]) -> None:
    _links(items)
    for n, it in enumerate(items):
        if it.get("type") != "lab":
            continue
        role = "none" if it["title"] in (NO_AI_STAR, NO_AI) else "builds"
        if it["title"] == OUTSIDER:
            it["faculty_status"] = "emeritus"
        it["evidence"] = {"fit": 1 + n % 5, "why": "w", "ai_role": role}


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("cqa-people") / "site"
    write_v6(out)
    patch_items(out, _world)
    return out


def state() -> dict[str, Any]:
    from v6_helpers import ids_of, v6_items

    s = v6_state()
    by = ids_of(v6_items())
    s["items"][by[DRAFTED]].update(
        level="interested", dates={"interested": (CLOCK - timedelta(hours=1)).isoformat()}
    )
    # sent two days ago: "Dec 15 · follow up Dec 22" on the Email list
    s["items"][by["Rainier Ortega"]].update(
        level="emailed", dates={"interested": iso_days_ago(3), "emailed": iso_days_ago(2)}
    )
    return s


@pytest.fixture
def opened(browser: Any, site: Path) -> Iterator[Callable[..., Any]]:
    loaded: list[Any] = []

    def go(tab: str = "people", width: int = 1440, scheme: str = "light") -> Any:
        run = open_url(
            browser,
            (site / "index.html").as_uri() + "#" + tab,
            width=width,
            height=900,
            state=state(),
            color_scheme=scheme,
        )
        run.page.wait_for_selector(f"#panel-{tab} .grid tbody tr[data-nav]")
        loaded.append(run)
        return run

    yield go
    for run in loaded:
        assert run.errors == []
        run.context.close()


HEADS = """(tab) => Array.from(document.querySelectorAll('#panel-' + tab + ' th'))
  .map((t) => t.dataset.col)"""
CUT = """(tab) => Array.from(document.querySelectorAll('#panel-' + tab + ' td.status'))
  .filter((td) => td.scrollWidth > td.clientWidth).map((td) => td.textContent)"""
NAMES = """(tab) => Array.from(document.querySelectorAll('#panel-' + tab + ' tbody tr[data-nav] td.name'))
  .map((td) => td.textContent.trim())"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_people_keeps_its_links_at_1280_with_a_status(
    opened: Callable[..., Any], scheme: str
) -> None:
    """DESIGN 46: the links column keeps its place at 1280 on People when an email status
    column shows. QA measured it gone (name 176, ug 82, dept 128, work 440, email 100)."""
    page = opened("people", 1280, scheme).page
    heads = page.evaluate(HEADS, "people")
    assert "status" in heads and "links" in heads, heads


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_status_words_are_whole(opened: Callable[..., Any], width: int) -> None:
    """ "drafted t…" in People's 100px email column; "Dec 22 · follow up…" in the Email list's
    170px, the follow-up day (the part you act on) lost."""
    page = opened("people", width).page
    assert page.evaluate(CUT, "people") == []
    cells = page.locator("#panel-people td.status").all_inner_texts()
    assert any(c.startswith("drafted") for c in cells), cells
    page = opened("email", width).page
    assert page.evaluate(CUT, "email") == []
    cells = page.locator("#panel-email td.status").all_inner_texts()
    assert any("follow up" in c for c in cells), cells


def test_starred_counts_listed_outsiders_as_shown(opened: Callable[..., Any]) -> None:
    """Starred said "10 shown · 3 folded" over 3 visible rows under a caption, no fold."""
    page = opened("starred").page
    names = page.evaluate(NAMES, "starred")
    assert OUTSIDER in names
    band = page.inner_text(".tb-count")
    assert band == f"{len(names)} shown", band


def test_a_star_the_ai_filter_hides_is_still_pinned(opened: Callable[..., Any]) -> None:
    """All pinned 9 stars, Starred showed 10: "AI involvement: Any AI" hid a starred person
    from the pinned block with nothing saying so."""
    page = opened("people").page
    names = page.evaluate(NAMES, "people")
    assert NO_AI_STAR in names
    assert NO_AI not in names  # the filter still filters everyone else
    for name in STARRED:
        if name != OUTSIDER:
            assert name in names[: len(STARRED)], (name, names[:6])


def test_a_search_finds_a_name_the_ai_filter_hides(opened: Callable[..., Any]) -> None:
    """You and ⌘K listed a fit-5 person whom People's / search said nothing matches: the AI
    filter hid him. A name match outside the filter is listed, and says why it was hidden."""
    page = opened("people").page
    page.locator("#search").fill("Beatrix")
    page.wait_for_timeout(300)
    names = page.evaluate(NAMES, "people")
    assert NO_AI in names, names
    text = page.inner_text("#panel-people")
    assert "Nothing matches" not in text
    assert "left out by the filter “Any AI” (1), they match the search" in text, text


IN_TABLE = "(tab) => document.activeElement.closest('#panel-' + tab) !== null"


@pytest.mark.parametrize(
    "keys", [["a", "Enter"], ["a", "Escape"], ["f", "Escape"], ["e", "Escape"]]
)
def test_a_menu_opened_from_the_table_gives_focus_back_to_it(
    opened: Callable[..., Any], keys: list[str]
) -> None:
    """a then Enter, or f then Esc, left focus on the toolbar button, where a or f then said
    "does nothing in the toolbar"; Esc out of e landed on Sort."""
    page = opened("people").page
    page.locator("#panel-people tbody tr[data-nav] td.name").first.click()
    assert page.evaluate(IN_TABLE, "people")
    for k in keys:
        press(page, k)
        page.wait_for_timeout(50)
    assert page.evaluate("() => document.getElementById('menu').hidden")
    assert page.evaluate(IN_TABLE, "people"), page.evaluate(
        "() => document.activeElement.outerHTML.slice(0, 120)"
    )


def test_a_and_f_open_their_menus_from_the_toolbar(opened: Callable[..., Any]) -> None:
    page = opened("people").page
    page.locator("#ai-role").focus()
    press(page, "a")
    assert not page.evaluate("() => document.getElementById('menu').hidden")
    assert "does nothing" not in page.inner_text("#msg")
    press(page, "Escape")
    assert page.evaluate("() => document.activeElement.id") == "ai-role"


@pytest.mark.parametrize("tab", ["people", "email"])
def test_right_arrow_in_the_panel_stays_in_the_panel(opened: Callable[..., Any], tab: str) -> None:
    """→ on a panel link threw focus to the fit cell of the table row (People), or to the panel
    container so ↓ restarted at the first link (Email list)."""
    page = opened(tab).page
    page.locator(f"#panel-{tab} tbody tr[data-nav] td.name").first.click()
    press(page, "Enter")
    page.wait_for_function("() => !document.getElementById('detail').hidden")
    links = page.locator("#detail a[href]")
    assert links.count() >= 2
    links.nth(1).focus()
    before = page.evaluate("() => document.activeElement.outerHTML")
    press(page, "ArrowRight")
    assert page.evaluate("() => document.activeElement.outerHTML") == before
    press(page, "ArrowRight")
    assert page.evaluate("() => document.activeElement.outerHTML") == before


WIDTHS = """(tab) => Object.fromEntries(Array.from(document.querySelectorAll('#panel-' + tab + ' th'))
  .map((t) => [t.dataset.col, Math.round(t.getBoundingClientRect().width)]))"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_keeping_the_links_never_narrows_the_names(opened: Callable[..., Any], scheme: str) -> None:
    """Re-QA: to keep the links at 1280 with a status, name went 176 -> 136px and ug 82 -> 62
    (107 of 379 names cut, "underg…"). The explanation, cut on most rows there anyway, gives the
    room down to 300px."""
    page = opened("people", 1280, scheme).page
    w = page.evaluate(WIDTHS, "people")
    assert "links" in w and "status" in w, w
    assert w["name"] >= 176 and w["ug"] >= 82, w
    assert w["research"] >= 300, w
    # with the panel open the status stays too, and the explanation gives the room, not names
    press(page, "ArrowDown")
    details(page)
    page.wait_for_function("() => document.body.classList.contains('with-panel')")
    w = page.evaluate(WIDTHS, "people")
    assert "status" in w, w
    assert w["name"] >= 176 and w["ug"] >= 82, w
    assert w["research"] >= 216, w


EMPTY = """(tab) => { const t = document.querySelector('#panel-' + tab + ' table');
  const heads = Array.from(t.querySelectorAll('th')).map((h) => h.dataset.col);
  const rows = Array.from(t.querySelectorAll('tbody tr[data-nav]'));
  return heads.filter((c, n) => c !== 'star' && rows.every((r) => {
    const td = r.querySelector('td.' + c); return !td || !td.textContent.trim(); })); }"""


def test_a_search_counts_the_names_the_filter_leaves_out(opened: Callable[..., Any]) -> None:
    """Re-QA: "0 of 3,070 match · 947 of 3,070 after the filters" sat over the two rows listed
    under "left out by the filter", and an all-empty email column showed beside them."""
    page = opened("people").page
    page.locator("#search").fill("Beatrix")
    page.wait_for_timeout(300)
    band = page.inner_text(".tb-count")
    assert band.startswith("1 of ") and "1 of them left out by the filter" in band, band
    assert page.evaluate(EMPTY, "people") == []


KIN = "feedfacefeed0001"  # "Madoc B. Okafor": the dedupe reads her as maybe Madoc Okafor
CLASH = "feedfacefeed0002"  # a second "Rainier Ortega" with another own email


@pytest.fixture(scope="module")
def kin_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Rows the dedupe reads as one name although printed apart, and a pair a conflict keeps
    apart, built through ``write_site`` so the page reads the pipeline's own ``namesakes``."""
    items = v6_items()
    one = next(i for i in items if i.title == DRAFTED)
    ortega = next(i for i in items if i.title == "Rainier Ortega")
    page = "https://collegium.example/people/madoc-b-okafor"
    kin = replace(
        one,
        id=KIN,
        title="Madoc B. Okafor",
        contact_name="Madoc B. Okafor",
        departments=("Fake Collegium",),
        source_urls=(page,),
        contact_url=page,
        contact_email=None,
        contacts=None,
        profile=None,
    )
    items = [
        replace(i, contact_email="rortega@pme.example.edu") if i is ortega else i for i in items
    ]
    clash = replace(
        ortega,
        id=CLASH,
        departments=("Fake Chemistry",),
        source_urls=("https://chem.example.edu/people/rafael-ortega",),
        contact_url="https://chem.example.edu/people/rafael-ortega",
        contact_email="rafael.o@chem.example.edu",
        contacts=None,
        profile=None,
    )
    out = tmp_path_factory.mktemp("cqa-kin") / "site"
    write(out, [*items, kin, clash])
    inject(out, extras_for(), PROGRAM_EXTRAS)
    patch_items(out, _world)
    return out


def _open_row(page: Any, query: str, title: str) -> None:
    page.locator("#search").fill(query)
    page.wait_for_timeout(300)
    page.locator("#panel-people tbody tr[data-nav] td.name", has_text=title).first.click()
    press(page, "Enter")
    page.wait_for_function("() => !document.getElementById('detail').hidden")


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_equals_reaches_rows_printed_apart(browser: Any, kin_site: Path, width: int) -> None:
    """Re-QA 2: = matched printed names, so "Wren M Hollis" / "Wren M. Hollis" (30 of 91
    groups) got no panel block, and = said "has one row, nothing to join" with the second row
    right under it. The page now reads the dedupe's own ``namesakes``."""
    from v6_helpers import detail, msg, stored_items

    run = open_url(
        browser,
        (kin_site / "index.html").as_uri() + "#people",
        width=width,
        height=900,
        state=state(),
    )
    page = run.page
    page.wait_for_selector("#panel-people .grid tbody tr[data-nav]")
    _open_row(page, "Okafor", DRAFTED)
    text = detail(page)
    assert "Another row that may be this person" in text, text
    assert "Madoc B. Okafor · Fake Collegium" in text, text
    press(page, "=")
    assert "one person" in msg(page) and "next refresh" in msg(page), msg(page)
    same = {k: v["same"] for k, v in stored_items(page).items() if v.get("same")}
    assert [set(v) for v in same.values()] == [{*same, KIN}], same  # its own id with the other's
    press(page, "=")
    assert "two people again" in msg(page)
    assert not [v for v in stored_items(page).values() if v.get("same")]
    # a conflict keeps two rows apart even when you say so: the panel and = say so, nothing saved
    _open_row(page, "Ortega", "Rainier Ortega")
    text = detail(page)
    assert "kept apart: different emails" in text and "= cannot join them" in text, text
    press(page, "=")
    assert "keeps Rainier Ortega's rows apart (different emails)" in msg(page), msg(page)
    assert not [v for v in stored_items(page).values() if v.get("same")]
    assert run.errors == []
    run.context.close()


def _row(like: Opportunity, name: str, dept: str, **kw: Any) -> Opportunity:
    page = f"https://{dept.split()[-1].lower()}.example.edu/people/{name.replace(' ', '-').lower()}"
    return replace(
        like,
        id=f"{name} {dept}".replace(" ", "-").replace(".", "").lower(),
        title=name,
        contact_name=name,
        departments=(dept,),
        sources=(dept,),
        source_urls=kw.pop("urls", (page,)),
        contact_url=page,
        contact_email=kw.pop("email", None),
        recent_works=(),
        contacts=None,
        profile=None,
        lab_crawl=None,
        extras=None,
        **kw,
    )


def _group_items() -> list[Opportunity]:
    """Invented people whose rows can be one person only in part: two Merricks with other
    emails and a third row that fits either; two Tarrows a shared page joins, and an Alder
    whose name fits one of them only; three Vosses that all fit."""
    items = v6_items()
    one = next(i for i in items if i.title == DRAFTED)
    shared = ("https://tarrow.example/about/me",)
    return [
        *items,
        _row(one, "Wilmot Merrick", "Fake Economics", email="wm@econ.example.edu"),
        _row(one, "Wilmot Merrick", "Fake Philosophy", email="merrick@phil.example.edu"),
        _row(one, "Wilmot R. Merrick", "Fake Medicine"),
        _row(one, "Alder Tarrow", "Fake Physics"),
        _row(one, "D. Alder Tarrow", "Fake Medicine", urls=shared),
        _row(one, "Dorita Alder Tarrow", "Fake Music", urls=shared),
        _row(one, "Ilse Voss", "Fake Physics"),
        _row(one, "Ilse K Voss", "Fake Law"),
        _row(one, "Ilse K. Voss", "Fake Music"),
    ]


ECON, PHIL, EITHER = (
    "wilmot-merrick-fake-economics",
    "wilmot-merrick-fake-philosophy",
    "wilmot-r-merrick-fake-medicine",
)


MSG_FITS = (
    "() => { const m = document.getElementById('msg'); return m.scrollWidth <= m.clientWidth; }"
)


@pytest.fixture(scope="module")
def group_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("cqa-group") / "site"
    write(out, _group_items())
    inject(out, extras_for(), PROGRAM_EXTRAS)
    patch_items(out, _world)
    return out


def _open_id(page: Any, item_id: str) -> str:
    from v6_helpers import detail

    title = next(i.title for i in _group_items() if i.id == item_id)
    page.locator("#search").fill(title.split()[-1])
    page.wait_for_timeout(300)
    page.locator(f'#panel-people tbody tr[data-key*="{item_id}"] td.name').first.click()
    if page.evaluate("() => document.getElementById('detail').hidden"):
        press(page, "Enter")
        page.wait_for_function("() => !document.getElementById('detail').hidden")
    return detail(page)


def _refresh(page: Any) -> list[set[str]]:
    """The rows the real dedupe makes of what the page saved: each folded row's ids."""
    from v6_helpers import stored_items

    pairs = [(k, o) for k, v in stored_items(page).items() for o in v.get("same") or ()]
    out, _ = dedupe_people(_group_items(), together=pairs)
    return [{i.id, *i.merged_ids} for i in out if i.merged_ids]


def _people(browser: Any, site: Path, width: int = 1440, **records: Any) -> Any:
    saved = state()
    saved["items"].update(records)
    run = open_url(
        browser, (site / "index.html").as_uri() + "#people", width=width, height=900, state=saved
    )
    run.page.wait_for_selector("#panel-people .grid tbody tr[data-nav]")
    return run


def test_equals_picks_no_one_of_two_that_clash(browser: Any, group_site: Path) -> None:
    """Re-QA 3: on a row two different people's rows fit, = joined the first one listed and
    said only "the two rows"; then = on the other one promised a fold the refresh refuses."""
    from v6_helpers import detail, msg, stored_items

    run = _people(browser, group_site, 1280)
    page = run.page
    text = _open_id(page, EITHER)
    assert "cannot all be one person (different emails)" in text, text
    assert "folds" not in text, text
    press(page, "=")
    assert "= joins none" in msg(page) and "(different emails)" in msg(page), msg(page)
    assert "press = on the one that is Wilmot R. Merrick" in msg(page), msg(page)
    assert page.evaluate(MSG_FITS), msg(page)
    assert not [v for v in stored_items(page).values() if v.get("same")]
    # on the one that is this person, the panel marks the row = joins, and = names it
    text = _open_id(page, ECON)
    assert "Wilmot R. Merrick · Fake Medicine · = joins it" in text, text
    assert "Wilmot Merrick · Fake Philosophy · kept apart: different emails" in text, text
    press(page, "=")
    assert "Wilmot Merrick and Wilmot R. Merrick · Fake Medicine: one person" in msg(page)
    assert "folds the two rows" in msg(page) and page.evaluate(MSG_FITS), msg(page)
    assert "Fake Medicine · you said one person" in detail(page), detail(page)
    assert {ECON, EITHER} in _refresh(page)
    # what you said of a candidate counts: the third row can no longer join it
    saved = stored_items(page)
    text = _open_id(page, PHIL)
    assert "kept apart: different emails with a row you joined" in text, text
    assert "cannot join them" in text and "folds" not in text, text
    press(page, "=")
    assert "so = cannot join them" in msg(page), msg(page)
    assert stored_items(page) == saved
    # = on either row of the pair undoes it
    _open_id(page, EITHER)
    press(page, "=")
    assert "two people again" in msg(page), msg(page)
    assert not [v for v in stored_items(page).values() if v.get("same")]
    assert run.errors == []
    run.context.close()


def test_every_promise_of_equals_is_what_the_dedupe_does(browser: Any, group_site: Path) -> None:
    """Re-QA 3: a clash with a third record (an "Alder" and a "Dorita Alder", both like "D.
    Alder") was promised as a fold, and saying it undid the fold a shared page proves. Each
    row's = is pressed on its own and what it saved goes through the real dedupe."""
    from v6_helpers import msg, stored_items

    run = _people(browser, group_site)
    page = run.page
    proven = _refresh(page)
    assert len(proven) == 1, proven
    family = ("Merrick", "Tarrow", "Voss")
    joined = 0
    for item in [i for i in _group_items() if i.title.endswith(family)]:
        text = _open_id(page, item.id)
        press(page, "=")
        said = {k: v["same"] for k, v in stored_items(page).items() if v.get("same")}
        rows = _refresh(page)
        assert all(any(p <= r for r in rows) for p in proven), (item.id, rows)
        assert bool(said) == ("The next refresh folds" in msg(page)), (item.id, msg(page))
        assert bool(said) == ("the next refresh folds" in text), (item.id, text)
        if said:
            joined += 1
            assert any({item.id, *said[item.id]} <= r for r in rows), (item.id, said, rows)
            press(page, "=")
            assert not [v for v in stored_items(page).values() if v.get("same")]
    assert joined == 7, joined  # all but the Merrick either fits, and Alder Tarrow
    # three rows that all fit join at once, each named
    _open_id(page, "ilse-voss-fake-physics")
    press(page, "=")
    assert "Fake Law and Ilse K. Voss · Fake Music: one person" in msg(page), msg(page)
    assert "folds the 3 rows" in msg(page), msg(page)
    press(page, "=")
    assert "3 people again" in msg(page), msg(page)
    assert run.errors == []
    run.context.close()


def test_a_saved_pair_the_refresh_refuses_says_so(browser: Any, group_site: Path) -> None:
    """A pair saved before the conflict showed (or by an older page) is not promised either."""
    from v6_helpers import msg, stored_items

    run = _people(browser, group_site, **{ECON: {"same": [PHIL]}})
    page = run.page
    text = _open_id(page, ECON)
    assert "but the refresh keeps them apart (different emails). = undoes" in text, text
    assert not any({ECON, PHIL} <= r for r in _refresh(page))
    press(page, "=")
    assert "two people again" in msg(page), msg(page)
    assert not [v for v in stored_items(page).values() if v.get("same")]
    assert run.errors == []
    run.context.close()


def test_data_without_the_dedupes_reading_promises_nothing(browser: Any, tmp_path: Path) -> None:
    """Data written before ``namesakes`` cannot tell which rows the refresh would join."""
    from v6_helpers import msg, stored_items

    out = tmp_path / "site"
    write(out, _group_items())
    patch_items(out, lambda items: [i.pop("namesakes", None) for i in items] and None)
    run = _people(browser, out)
    page = run.page
    assert "may be this person" not in _open_id(page, ECON)
    press(page, "=")
    assert "the next refresh works out which rows may be Wilmot Merrick" in msg(page), msg(page)
    assert not [v for v in stored_items(page).values() if v.get("same")]
    assert run.errors == []
    run.context.close()


def test_a_search_nothing_matches_says_only_that(opened: Callable[..., Any]) -> None:
    """Re-QA 2: "0 of 3,070 match · 947 of 3,070 after the filters" over an empty list; the
    filters' count is about rows the search does not list."""
    page = opened("people").page
    page.locator("#search").fill("Zzqxv")
    page.wait_for_timeout(300)
    band = page.inner_text(".tb-count")
    assert band.startswith("0 of ") and "after the filters" not in band, band
