"""P9 (DESIGN.md 41): keys never change anything silently, Esc goes up one level at a time (search
text first), x walks down the list, a kit opened from Applications goes back there, the footer's
⏎ says what Enter does on the cell, a row under a group label scrolls clear of the sticky header,
and Tab moves between the regions (sidebar, toolbar, table, details), never to the page body.

Headless Chromium with its sandbox on. The list pages are a file:// site (v6 data); To do and
Applications need kits, so those tests run the real local server on a temporary folder.
"""

import json
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    CLIPBOARD_STUB,
    FIRST_YEARS,
    URGENT,
    Loaded,
    answer_locally,
    details,
    go_col,
    ids_of,
    iso_days_ago,
    launch,
    msg,
    open_url,
    patch_items,
    press,
    ready,
    sel,
    v6_items,
    v6_state,
    write_v6,
)

from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)
V2_KEY = "atelier.status.v2"
NOW = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)  # 18:00 in Chicago on 19 Dec
TWIN = "Neuroscience summer fellowship"  # a listing whose kit is the "Tomorrow course" file
TWIN_KIT = "2026-12-20-tomorrow-course"
ALONE_KIT = "2027-01-10-later-fellowship"
KIT = """# {title}

## At a glance

- **Deadline:** {note}
{due}- **Link:** https://example.org/{slug}.

## Exactly what they ask

- [ ] **Statement:** 500 words, your own

## Submit steps

1. Open https://forms.example.org/{slug}.
"""


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


# ---- the file:// site (People, Opportunities, Funded, Coverage) -------------------------------


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("p9") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(
        hash_: str = "",
        state: dict[str, Any] | None = None,
        width: int = 1440,
        height: int = 900,
    ) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + hash_,
            state=v6_state() if state is None else state,
            width=width,
            height=height,
            init=NOTICES,
        )
        if hash_ == "#you":
            loaded.page.wait_for_selector("#panel-you .st-row")
        else:
            ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def clear_msg(page: Any) -> None:
    page.evaluate(
        "document.getElementById('msg').textContent = '';"
        "const t = document.getElementById('td-toast'); if (t) t.classList.remove('on');"
    )


def said(page: Any) -> str:
    """The status line, or the copy toast (copies answer there), waiting a moment for either."""
    for _ in range(40):
        out: str = page.evaluate(
            """() => { const m = document.getElementById('msg').textContent.trim();
              const t = document.querySelector('#td-toast.on');
              return m || (t ? t.textContent.trim() : ''); }"""
        )
        if out:
            return out
        page.wait_for_timeout(25)
    return ""


def active(page: Any) -> str:
    """Where focus is: sidebar, toolbar, table, details, body or other."""
    out: str = page.evaluate(
        """() => { const a = document.activeElement;
          if (!a || a === document.body || a === document.documentElement) return 'body';
          if (a.closest('#due-list')) return 'due';
          if (a.closest('#pages')) return 'sidebar';
          if (a.closest('.top')) return 'toolbar';
          if (a.closest('#detail')) return 'details';
          if (a.closest('.panel:not([hidden]) tr[data-nav]')) return 'table';
          if (a.closest('.panel:not([hidden])')) return 'page';
          return 'other:' + a.tagName + '#' + a.id; }"""
    )
    return out


def stars(page: Any) -> set[str]:
    raw = page.evaluate(f"localStorage.getItem('{V2_KEY}') || 'null'")
    items = (json.loads(raw) or {}).get("items", {})
    return {k for k, v in items.items() if v.get("star")}


def group_rows(page: Any) -> list[tuple[str, str]]:
    """(group name, row key) for every row of the open table, in order."""
    out = page.evaluate(
        """() => { const res = []; let g = '';
          for (const r of document.querySelectorAll('.panel:not([hidden]) tbody tr')) {
            if (r.classList.contains('grp')) { g = r.querySelector('.grp-name').textContent.trim();
              continue; }
            if (r.dataset.nav !== undefined) res.push([g, r.dataset.key]); }
          return res; }"""
    )
    return [(g, k) for g, k in out]


# ---- 1. no key changes anything silently ------------------------------------------------------


@pytest.mark.parametrize("hash_", ["#people", "#starred", "#email", "#deadlines", "#funded"])
def test_every_mutating_key_but_x_leaves_a_line(opener: Opener, hash_: str) -> None:
    """D082, turned round for x: a star is silent on every page; the x in the row is the answer."""
    page = opener(hash_).page
    press(page, "ArrowDown")
    if page.locator(".panel:not([hidden]) tr[data-nav]").count():
        before = stars(page)
        clear_msg(page)
        press(page, "x")
        assert stars(page) != before and said(page) == "", hash_
        press(page, "ControlOrMeta+z")
    for key in ("d", "d", "s", "c"):
        if not page.locator(".panel:not([hidden]) tr[data-nav]").count():
            break
        clear_msg(page)
        press(page, key)
        assert bool(said(page)) is (key != "x"), f"{key} on {hash_} said {said(page)!r}"


def test_x_on_people_says_nothing_and_marks_the_row(opener: Opener) -> None:
    """D082, turned round: it said "Starred · pinned to the top" and "Unstarred"."""
    page = opener("#people").page
    starred = stars(page)
    for _ in range(40):
        press(page, "ArrowDown")
        if sel(page)["name"] and sel(page)["key"] not in starred:
            break
    key = sel(page)["key"]
    press(page, "x")
    assert msg(page) == ""
    assert page.locator(f'#panel-people tr[data-key="{key}"] td.star').first.inner_text() == "x"
    page = opener("#starred").page
    press(page, "ArrowDown", "x")
    assert msg(page) == ""


def test_x_moves_nothing_and_says_nothing_with_the_pin_off(opener: Opener) -> None:
    """P9 QA, turned round by D082: with the pin off the starred row stays put, and no line shows."""
    page = opener("#people").page
    starred = stars(page)
    press(page, "p")  # starred rows sorted like the rest
    assert page.get_attribute("#pin", "aria-pressed") == "false"
    for _ in range(40):
        press(page, "ArrowDown")
        if sel(page)["name"] and sel(page)["key"] not in starred:
            break
    here = sel(page)
    clear_msg(page)
    press(page, "x")
    assert msg(page) == ""
    assert sel(page)["key"] == here["key"] and sel(page)["index"] == here["index"]
    press(page, "x")
    assert msg(page) == ""
    assert sel(page)["key"] == here["key"]


def test_letters_that_mean_nothing_on_a_page_say_where_they_work(opener: Opener) -> None:
    page = opener("#people").page
    press(page, "ArrowDown")
    clear_msg(page)
    press(page, "t")
    assert msg(page) == "t: Opportunities only"
    press(page, "3")
    press(page, "ArrowDown")
    clear_msg(page)
    press(page, "g")
    assert msg(page) == "g: Research only"
    clear_msg(page)
    press(page, "b")
    assert msg(page) == "b: Research and Starred only"


def test_c_on_an_unstarred_opportunity_says_starred_not_chosen(opener: Opener) -> None:
    page = opener("#deadlines").page
    starred = stars(page)
    for _ in range(30):
        press(page, "ArrowDown")
        if sel(page)["key"] not in starred:
            break
    press(page, "c")
    line = msg(page)
    assert "starred" in line and "chosen" not in line, line


def test_coverage_footer_offers_no_star_or_not_doing(opener: Opener) -> None:
    page = opener("#coverage").page
    footer = page.inner_text("#keys")
    assert "x star" not in footer and "d not doing" not in footer, footer
    press(page, "ArrowDown")
    clear_msg(page)
    press(page, "x")
    assert msg(page) == "x does nothing on Coverage"


@pytest.mark.parametrize(("hash_", "name"), [("#coverage", "Coverage"), ("#new", "New")])
def test_o_on_pages_that_do_not_sort_says_so_and_the_footer_does_not_offer_it(
    opener: Opener, hash_: str, name: str
) -> None:
    page = opener(hash_).page
    press(page, "ArrowDown")
    assert "o sort" not in page.inner_text("#keys"), page.inner_text("#keys")
    clear_msg(page)
    press(page, "o")
    assert msg(page) == f"o does nothing on {name}"


def test_n_and_r_on_a_fold_row_say_it_is_a_group(opener: Opener) -> None:
    page = opener("#people").page
    for _ in range(80):
        if (sel(page)["key"] or "").startswith("fold:"):
            break
        press(page, "ArrowDown")
    assert (sel(page)["key"] or "").startswith("fold:"), sel(page)
    for key in ("n", "r"):
        clear_msg(page)
        press(page, key)
        assert msg(page) == (
            "This row is a group, not one person or program: Enter opens it, then "
            + key
            + " works on a row."
        ), key


def test_a_fold_on_the_email_list_says_it_is_not_one_person(opener: Opener) -> None:
    """P9 QA: every row on the Email list is a person, so "or program" was noise there."""
    page = opener("#email").page
    press(page, "d")  # one person to Not doing: the list gets a fold row at its foot
    for _ in range(80):
        if (sel(page)["key"] or "").startswith("fold:"):
            break
        press(page, "ArrowDown")
    assert (sel(page)["key"] or "").startswith("fold:"), sel(page)
    clear_msg(page)
    press(page, "n")
    assert (
        msg(page) == "This row is a group, not one person: Enter opens it, then n works on a row."
    )


# ---- 2. Esc: one level at a time, search text first --------------------------------------------


def test_esc_clears_the_search_then_goes_to_the_table_then_the_sidebar(opener: Opener) -> None:
    page = opener("#deadlines").page
    press(page, "/")
    page.keyboard.type("hackathon")
    press(page, "Escape")
    assert page.input_value("#search") == ""
    assert active(page) == "toolbar"
    assert page.evaluate("document.activeElement.id") == "search"
    press(page, "Escape")
    assert active(page) == "table"
    press(page, "Escape")
    assert active(page) == "sidebar"


def test_esc_in_the_table_clears_the_search_before_leaving(opener: Opener) -> None:
    page = opener("#deadlines").page
    press(page, "/")
    page.keyboard.type("research")
    press(page, "Enter")
    assert active(page) == "table"
    press(page, "Escape")
    assert page.input_value("#search") == ""
    assert active(page) == "table"
    press(page, "ControlOrMeta+z")  # clearing it was one undo step
    assert page.input_value("#search") == "research"


def test_esc_clearing_the_search_puts_the_cursor_back_where_it_was(opener: Opener) -> None:
    """P9 QA: one level up means back to the row you were on before you searched."""
    page = opener("#deadlines").page
    for _ in range(4):
        press(page, "ArrowDown")
    before = sel(page)["key"]
    assert before
    press(page, "/")
    page.keyboard.type("research")
    press(page, "Escape", "Escape")  # clear the box, then go to the table
    assert page.input_value("#search") == ""
    assert active(page) == "table"
    assert sel(page)["key"] == before
    # from the table too: search, Enter to the results, Esc clears and comes back
    press(page, "/")
    page.keyboard.type("research")
    press(page, "Enter", "Escape")
    assert page.input_value("#search") == ""
    assert sel(page)["key"] == before


def test_esc_after_an_edited_search_goes_back_to_the_row_before_it(opener: Opener) -> None:
    """P9 QA: emptying the box and typing again is still the same search; Esc goes back to the row
    from before the first letter, not to where the emptied box left the cursor."""
    page = opener("#deadlines").page
    for _ in range(4):
        press(page, "ArrowDown")
    before = sel(page)["key"]
    assert before and before != group_rows(page)[0][1]
    press(page, "/")
    page.keyboard.type("hack")
    for _ in range(4):
        press(page, "Backspace")
    page.keyboard.type("research")
    press(page, "Escape", "Escape")
    assert page.input_value("#search") == ""
    assert active(page) == "table"
    assert sel(page)["key"] == before


def test_esc_clearing_the_search_keeps_a_row_you_moved_to(opener: Opener) -> None:
    page = opener("#deadlines").page
    press(page, "/")
    page.keyboard.type("research")
    press(page, "Enter", "ArrowDown", "ArrowDown")
    found = sel(page)["key"]
    press(page, "Escape")
    assert page.input_value("#search") == ""
    assert sel(page)["key"] == found


# ---- 3. x walks down -------------------------------------------------------------------------


def test_D038_x_keeps_the_cursor_and_the_row_where_they_are(opener: Opener) -> None:
    """Turned round on 2026-12-22 (ledger D038 and D082): starring moved the row
    to the top, said so and sent the cursor to the next row. The row stays in the table, the
    cursor stays on it, and the row does not move under the eye."""
    page = opener("#deadlines").page
    before = group_rows(page)
    starred = stars(page)
    # the third row of the first date group (not Starred)
    dated = [k for g, k in before if g != "Starred" and k not in starred]
    group = next(g for g, k in before if k == dated[0])
    order = [k for g, k in before if g == group]
    assert len(order) >= 4
    target = order[2]
    for _ in range(40):
        if sel(page)["key"] == target:
            break
        press(page, "ArrowDown")
    assert sel(page)["key"] == target
    top = "() => document.querySelector('#panel-deadlines tr.sel').getBoundingClientRect().top"
    was = page.evaluate(top)
    press(page, "x")
    assert msg(page) == ""
    assert sel(page)["key"] == target
    # the list scrolled by what the section grew, as far as so short a list can
    end = "() => views.scrollTop + views.clientHeight >= views.scrollHeight - 1"
    assert abs(page.evaluate(top) - was) <= 1 or page.evaluate(end)
    assert [k for g, k in group_rows(page) if g == group] == order  # nothing left the group
    press(page, "ArrowDown", "x")
    assert stars(page) - starred == {order[2], order[3]}
    assert sel(page)["key"] == order[3]


def test_the_first_star_of_a_page_puts_the_section_above_the_cursors_row(opener: Opener) -> None:
    """Turned round (D038): the first star makes the Starred section; the cursor stays on its row
    in the table below it."""
    page = opener("#funded").page
    rows = group_rows(page)
    assert len(rows) >= 2 and rows[0][0] != "Starred", rows
    first, second = rows[0][1], rows[1][1]
    starred = stars(page)
    assert first not in starred and second not in starred
    for _ in range(3):
        if sel(page)["key"] == first:
            break
        press(page, "ArrowDown")
    assert sel(page)["key"] == first
    press(page, "x")
    assert msg(page) == "" and sel(page)["key"] == first
    assert tuple(group_rows(page)[0]) == ("Starred", "star:" + first)
    press(page, "ArrowDown", "x")
    assert stars(page) - starred == {first, second}


# ---- 4. the footer's ⏎ says what Enter does here -------------------------------------------------


def test_the_footer_enter_hint_follows_the_cell(opener: Opener) -> None:
    page = opener("#deadlines").page
    press(page, "ArrowDown")
    footer = page.inner_text("#keys")
    assert "space details" not in footer
    assert footer.replace("⌘⏎", "").replace("Ctrl+Enter", "").count("⏎") == 1, footer
    go_col(page, "program")
    assert "⏎ details" in page.inner_text("#keys")
    go_col(page, "star")
    assert "⏎ star" in page.inner_text("#keys")


# ---- 5. a row under a group label clears the sticky header -------------------------------------


def test_a_group_label_is_fully_visible_after_down_from_search(opener: Opener) -> None:
    page = opener("#deadlines", height=600).page
    page.evaluate("document.getElementById('views').scrollTop = 100000")
    press(page, "/")
    page.keyboard.type("e")
    press(page, "ArrowDown")
    assert active(page) == "table"
    geo = page.evaluate(
        """() => { const r = document.querySelector('.panel:not([hidden]) tr.sel');
          let g = r.previousElementSibling;
          while (g && !g.classList.contains('grp')) g = g.previousElementSibling;
          const th = document.querySelector('.panel:not([hidden]) thead th');
          return { label: g ? g.getBoundingClientRect().top : null,
                   follows: r.previousElementSibling === g,
                   head: th.getBoundingClientRect().bottom }; }"""
    )
    assert geo["follows"], geo
    assert geo["label"] >= geo["head"] - 0.5, geo


def test_up_onto_a_groups_first_row_shows_its_label(opener: Opener) -> None:
    page = opener("#deadlines", height=600).page
    rows = group_rows(page)
    firsts = [i for i in range(1, len(rows)) if rows[i][0] != rows[i - 1][0]]
    assert firsts
    i = firsts[0]
    for _ in range(i + 2):
        press(page, "ArrowDown")
    # the row two below the group's first row sits at the top of the view
    page.evaluate(
        """() => { const r = document.querySelector('.panel:not([hidden]) tr.sel');
          const v = document.getElementById('views');
          v.scrollTop += r.getBoundingClientRect().top - v.getBoundingClientRect().top - 36; }"""
    )
    press(page, "ArrowUp", "ArrowUp")
    assert sel(page)["key"] == rows[i][1]
    geo = page.evaluate(
        """() => { const r = document.querySelector('.panel:not([hidden]) tr.sel');
          const g = r.previousElementSibling;
          const th = document.querySelector('.panel:not([hidden]) thead th');
          return { grp: g.classList.contains('grp'), label: g.getBoundingClientRect().top,
                   head: th.getBoundingClientRect().bottom }; }"""
    )
    assert geo["grp"] and geo["label"] >= geo["head"] - 0.5, geo


# ---- 6. Tab by region ------------------------------------------------------------------------


@pytest.mark.parametrize("hash_", ["#people", "#deadlines", "#you"])
def test_tab_reaches_the_cursor_in_three_and_never_the_body(opener: Opener, hash_: str) -> None:
    page = opener(hash_).page
    page.evaluate("document.activeElement && document.activeElement.blur()")
    goal = "page" if hash_ == "#you" else "table"
    seen = []
    for _ in range(3):
        press(page, "Tab")
        seen.append(active(page))
        if seen[-1] == goal:
            break
    assert seen[-1] == goal, seen
    cycle = []
    for _ in range(6):
        press(page, "Tab")
        cycle.append(active(page))
    assert "body" not in cycle and not any(c.startswith("other") for c in cycle), cycle
    # Combined QA (DESIGN 50): Due soon is a region of its own, between the sidebar and the
    # toolbar (↓ through the sidebar opened every page on the way to it)
    assert cycle[:4] == ["sidebar", "due", "toolbar", goal], cycle
    press(page, "Shift+Tab")
    assert active(page) == "sidebar"


@pytest.mark.parametrize("hash_", ["#coverage", "#new"])
def test_tab_on_pages_outside_the_sidebar_still_reaches_every_region(
    opener: Opener, hash_: str
) -> None:
    """P9 QA: Coverage and New have no sidebar entry; Tab must not get stuck on the table."""
    page = opener(hash_).page
    press(page, "ArrowDown")
    assert active(page) == "table"
    cycle = []
    for _ in range(4):
        press(page, "Tab")
        cycle.append(active(page))
    assert cycle == ["sidebar", "due", "toolbar", "table"], cycle
    back = []
    for _ in range(4):
        press(page, "Shift+Tab")
        back.append(active(page))
    assert back == ["toolbar", "due", "sidebar", "table"], back
    press(page, "Escape")
    if hash_ == "#coverage":  # DESIGN 50: Esc goes back to its home, Settings' Coverage row
        assert page.evaluate("document.body.dataset.tab") == "settings"
        assert active(page) == "table"
    else:  # Esc from the table goes up to the sidebar here too
        assert active(page) == "sidebar"


def visible_entries(page: Any) -> list[str]:
    out: list[str] = page.evaluate(
        """() => Array.from(document.querySelectorAll('#tabs [id^="tab-"]'))
          .filter((b) => b.getClientRects().length).map((b) => b.id.slice(4))"""
    )
    return out


def test_coverage_stands_in_with_settings_and_the_arrows_step_from_it(opener: Opener) -> None:
    """P9 QA, then combined QA (DESIGN 50): Coverage's one home is Settings (the ? sheet's, and
    where Enter opens it from), so Settings stands in for it in the sidebar (not People, which
    read as "you are on People"), and ↑ steps from there."""
    page = opener("#coverage").page
    press(page, "ArrowDown", "Shift+Tab", "Shift+Tab", "Shift+Tab")
    assert active(page) == "sidebar"
    assert page.evaluate("document.activeElement.id") == "tab-settings"
    order = visible_entries(page)
    press(page, "ArrowUp")
    assert page.evaluate("document.body.dataset.tab") == order[order.index("settings") - 1]
    assert page.evaluate("document.activeElement.id") == "tab-" + order[order.index("settings") - 1]


def test_new_steps_from_its_stand_in_and_the_top_end_stays_put(opener: Opener) -> None:
    page = opener("#new").page
    press(page, "ArrowDown", "Escape")
    assert active(page) == "sidebar"
    order = visible_entries(page)
    assert page.evaluate("document.activeElement.id") == "tab-" + order[0]
    press(page, "ArrowUp")  # the top end: nowhere to go, so New stays open
    assert page.evaluate("document.body.dataset.tab") == "new"
    press(page, "ArrowDown")
    assert page.evaluate("document.body.dataset.tab") == order[1]


def test_tab_skips_the_refresh_line(opener: Opener) -> None:
    page = opener("#people").page
    assert page.evaluate("document.getElementById('refresh-health').tabIndex") == -1


def test_tab_from_the_table_returns_to_the_same_cell(opener: Opener) -> None:
    page = opener("#people").page
    press(page, "ArrowDown", "ArrowDown", "ArrowRight")
    start = sel(page)
    for _ in range(4):  # sidebar, Due soon, toolbar, table
        press(page, "Tab")
    assert active(page) == "table"
    assert sel(page)["key"] == start["key"] and sel(page)["col"] == start["col"]


def test_tab_reaches_the_details_when_open(opener: Opener) -> None:
    page = opener("#deadlines").page
    press(page, "ArrowDown")
    details(page)
    assert page.locator("#detail").is_visible()
    press(page, "Tab")
    assert active(page) == "details"
    press(page, "Tab")
    assert active(page) == "sidebar"


def test_a_page_digit_in_the_sidebar_lands_in_the_page(opener: Opener) -> None:
    page = opener("#people").page
    press(page, "ArrowDown", "Escape")
    assert active(page) == "sidebar"
    press(page, "3")
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    assert active(page) == "table"


# ---- To do and Applications (the local server, with kits) -------------------------------------


@pytest.fixture(scope="module")
def served_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("p9-served") / "site"
    write_v6(out)

    def twin(items: list[dict[str, Any]]) -> None:
        for it in items:
            if it["title"] == TWIN:
                it["deadline"] = "2026-12-21"
                it["deadline_kind"] = "confirmed"
                it["kit"] = TWIN_KIT + ".md"

    patch_items(out, twin)
    return out


@pytest.fixture
def served(served_site: Path, tmp_path: Path) -> Iterator[str]:
    local = tmp_path / "local"
    kits = local / "applications"
    kits.mkdir(parents=True)
    (kits / f"{TWIN_KIT}.md").write_text(
        KIT.format(
            title="Tomorrow course",
            slug=TWIN_KIT,
            note="Dec 20 at 2 pm",
            due="- **Due:** 2026-12-20T14:00-06:00\n",
        ),
        encoding="utf-8",
    )
    (kits / f"{ALONE_KIT}.md").write_text(
        KIT.format(title="Later fellowship", slug=ALONE_KIT, note="Jan 10", due=""),
        encoding="utf-8",
    )
    srv: AtelierServer = make_server(
        served_site,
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


MISSED = "Autumn research grant"  # its deadline (2026-10-15) has passed


def apps_state() -> dict[str, Any]:
    by = ids_of(v6_items())
    state = v6_state()
    state["items"][by[URGENT]] = {"app": "planning", "dates": {"planning": iso_days_ago(3)}}
    state["items"][by[FIRST_YEARS]] = {
        "app": "decision",
        "dates": {"applied": iso_days_ago(6), "decision": iso_days_ago(2)},
    }
    state["items"][by[TWIN]] = {"star": True}
    # still planned after its deadline: the folded "Closed — missed" group
    state["items"][by[MISSED]] = {"app": "planning", "dates": {"planning": iso_days_ago(90)}}
    return state


class Served:
    def __init__(self, browser: Any, url: str, hash_: str) -> None:
        self.context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            reduced_motion="reduce",
            timezone_id="America/Chicago",
        )
        self.context.route(
            "**/*",
            lambda r: (
                r.continue_()
                if r.request.url.startswith(("file:", "http://127.0.0.1"))
                else answer_locally(r)
            ),
        )
        self.context.add_init_script(CLIPBOARD_STUB)
        self.context.add_init_script(
            f"if (!localStorage.getItem({json.dumps(V2_KEY)})) "
            f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(apps_state()))});"
        )
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.clock.set_fixed_time(NOW)
        self.page.goto(url + hash_)
        self.until(f"document.querySelector('tr[data-key=\"kit:{ALONE_KIT}\"]')")
        self.until("!!document.activeElement.closest('.panel:not([hidden]) tr[data-nav]')")

    def until(self, expr: str, tries: int = 200) -> None:
        for _ in range(tries):
            if self.page.evaluate(f"() => Boolean({expr})"):
                return
            self.page.wait_for_timeout(25)
        raise AssertionError(f"never true: {expr}")

    def cursor(self) -> str:
        out: str = self.page.evaluate(
            "(() => { const r = document.activeElement.closest('tr[data-nav]');"
            " return r ? r.dataset.key : ''; })()"
        )
        return out

    def goto(self, key: str) -> None:
        press(self.page, "Home")
        for _ in range(20):
            if self.cursor() == key:
                return
            press(self.page, "ArrowDown")
        raise AssertionError(f"the cursor never reached {key}")


@pytest.fixture
def opened(browser: Any, served: str) -> Iterator[Callable[[str], Served]]:
    pages: list[Served] = []

    def go(hash_: str) -> Served:
        p = Served(browser, served, hash_)
        pages.append(p)
        return p

    yield go
    for p in pages:
        assert p.errors == []
        p.context.close()


def test_to_do_left_from_the_title_goes_to_the_sidebar(opened: Callable[[str], Served]) -> None:
    s = opened("#todo")
    page = s.page
    assert page.evaluate("document.activeElement.dataset.key") == "title"
    press(page, "ArrowLeft")
    assert active(page) == "sidebar"
    # and no key path lands on the check cell
    press(page, "Enter")
    for key in ("ArrowRight", "ArrowLeft", "ArrowDown", "ArrowLeft"):
        if active(page) != "table":
            press(page, "Enter")
        press(page, key)
        assert page.evaluate("document.activeElement.dataset.key") != "check"


def to_first_kit(page: Any) -> None:
    """Past the follow-ups that are due, which stand first on To do (D135)."""
    for _ in range(10):
        if (sel(page)["key"] or "").startswith("kit:"):
            return
        press(page, "ArrowDown")
    raise AssertionError("no kit on To do")


def test_to_do_done_and_undone_say_so(opened: Callable[[str], Served]) -> None:
    s = opened("#todo")
    page = s.page
    to_first_kit(page)
    first = s.cursor()
    press(page, "x")
    assert msg(page) == "Done · moved to Done"  # D082: no "⌘Z undoes" hint
    s.goto(first)
    press(page, "x")
    assert msg(page) == "Back in To do"


def test_to_do_a_click_on_the_check_still_marks_it_done(opened: Callable[[str], Served]) -> None:
    s = opened("#todo")
    page = s.page
    to_first_kit(page)
    key = s.cursor()
    page.locator(f"#panel-todo tr[data-key='{key}'] td.check").click()
    assert msg(page).startswith("Done · moved to Done")


def test_applications_silent_letters_say_so(opened: Callable[[str], Served]) -> None:
    s = opened("#applications")
    page = s.page
    for key in ("x", "n", "o"):
        clear_msg(page)
        press(page, key)
        assert msg(page) == f"{key} does nothing on Applications", key
        assert active(page) == "table"


def test_applications_kit_esc_returns_to_the_same_row(opened: Callable[[str], Served]) -> None:
    s = opened("#applications")
    page = s.page
    twin = ids_of(v6_items())[TWIN]
    s.goto(twin)
    go_col(page, "kit")
    press(page, "Enter")
    s.until("document.querySelector('#panel-todo .kit-view')")
    assert page.inner_text("#panel-todo .td-back") == "← Applications (Esc)"
    press(page, "Escape")
    assert page.evaluate("document.body.dataset.tab") == "applications"
    assert s.cursor() == twin
    # the link does the same
    go_col(page, "kit")
    press(page, "Enter")
    s.until("document.querySelector('#panel-todo .kit-view')")
    page.locator("#panel-todo .td-back").click()
    assert page.evaluate("document.body.dataset.tab") == "applications"
    assert s.cursor() == twin


def test_s_and_d_on_the_missed_fold_say_it_is_a_group(opened: Callable[[str], Served]) -> None:
    s = opened("#applications")
    page = s.page
    s.goto("fold:missed")
    for key in ("s", "d"):
        clear_msg(page)
        press(page, key)
        assert msg(page) == (
            "This row is a group, not one application: Enter opens it, then "
            + key
            + " works on a row."
        ), key
    assert s.cursor() == "fold:missed"


def test_a_kit_opened_from_to_do_still_goes_back_to_to_do(opened: Callable[[str], Served]) -> None:
    s = opened("#todo")
    page = s.page
    s.goto(f"kit:{ALONE_KIT}")
    press(page, "Enter")
    s.until("document.querySelector('#panel-todo .kit-view')")
    assert page.inner_text("#panel-todo .td-back") == "← To do (Esc)"
    press(page, "Escape")
    assert page.evaluate("document.body.dataset.tab") == "todo"
    assert s.cursor() == f"kit:{ALONE_KIT}"


def test_mutating_keys_on_to_do_and_applications_leave_a_line(
    opened: Callable[[str], Served],
) -> None:
    for hash_, keys in (("#applications", ("s", "d", "d")), ("#todo", ("x", "x", "d", "d", "c"))):
        s = opened(hash_)
        for key in keys:
            clear_msg(s.page)
            press(s.page, key)
            assert said(s.page), f"{key} on {hash_} said nothing"


def test_letters_in_the_sidebar_and_toolbar_say_they_do_nothing_there(opener: Opener) -> None:
    page = opener("#people").page
    press(page, "ArrowDown", "Escape")
    assert active(page) == "sidebar"
    clear_msg(page)
    press(page, "x")
    assert msg(page) == "x does nothing in the sidebar · Enter goes to the page"
    press(page, "ArrowRight", "ArrowRight")
    assert active(page) == "toolbar"
    clear_msg(page)
    press(page, "x")
    assert msg(page) == "x does nothing in the toolbar · Esc goes to the table"
