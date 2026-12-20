"""The Email list page: the starred professors by where each email stands (not emailed, sent,
replied, meeting), with a date sent and a follow-up reminder after the number of days set in
Settings, ``s`` to advance a stage, ``c`` to copy the address, and talking points (verbatim facts
from the data, never drafted text) in the detail panel.

Headless Chromium with its sandbox on, on the file:// site; the clock is pinned to ``CLOCK``.
"""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    iso_days_ago,
    launch,
    open_url,
    patch_items,
    press,
    stored_items,
    v6_items,
    v6_state,
    write_v6,
)

from v6_helpers import ids_of  # isort: skip

pytestmark = pytest.mark.browser

UI_KEY = "atelier.ui.v1"
QUOTE = "We welcome motivated undergraduates to join us."
PAPER = "Scaling laws for sparse coding in cortex"
GRANT = "CAREER: Neural codes for memory"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def _enrich(items: list[dict[str, Any]]) -> None:
    for it in items:
        t = it["title"]
        if t == "Madoc Okafor":
            it["contact_email"] = "madoc@example.edu"
            it["recent_works"] = [PAPER, "A second paper title"]
            it["profile"] = {
                **(it.get("profile") or {}),
                "undergrad_policy": "welcomes",
                "undergrad_quote": QUOTE,
                "undergrad_quote_url": "https://okafor.example.edu/join",
            }
            it["extras"] = {**(it.get("extras") or {}), "grants": [{"title": GRANT}]}
            it["rating"] = {"score": 2, "why": "x", "model": "m", "fit": 3}
        if t == "Ivan Petrov":
            it["recent_works"] = []
            it["profile"] = None
            it["extras"] = None
            it["contact_email"] = None
            it["rating"] = {"score": 3, "why": "x", "model": "m", "fit": 5}
        if t == "Rainier Ortega":
            it["contact_email"] = "rainier@example.edu"
            it["rating"] = {"score": 1, "why": "x", "model": "m", "fit": 3}
            it["profile"] = {**(it.get("profile") or {}), "undergrad_policy": "no"}


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("email-list") / "site"
    write_v6(out)

    patch_items(out, _enrich)
    return out


@pytest.fixture
def open_email(browser: Any, site: Path) -> Iterator[Callable[..., Any]]:
    loaded: list[Any] = []

    def go(state: dict[str, Any] | None = None, ui: dict[str, Any] | None = None, **kw: Any) -> Any:
        init = (
            f"localStorage.setItem({json.dumps(UI_KEY)}, {json.dumps(json.dumps(ui))});"
            if ui
            else None
        )
        page = open_url(
            browser,
            (site / "index.html").as_uri() + "#email",
            state=v6_state() if state is None else state,
            init=init,
            **kw,
        )
        page.page.wait_for_selector("#panel-email .grid tbody tr")
        loaded.append(page)
        return page

    yield go
    for page in loaded:
        assert page.errors == []
        page.context.close()


def headers(page: Any) -> list[str]:
    texts: list[str] = page.locator("#panel-email tr.grp .grp-name").all_inner_texts()
    return texts


def open_cant(page: Any) -> None:
    """List the folded "Can't email yet" people (Enter on the fold row)."""
    page.locator("#panel-email tr[data-key='fold:cant'] td").click()
    press(page, "Enter")


def order(page: Any) -> list[str]:
    texts: list[str] = page.locator("#panel-email td.name").all_inner_texts()
    return [t.strip() for t in texts]


def test_the_page_is_in_the_sidebar_and_lists_only_starred_people(open_email: Any) -> None:
    p = open_email().page
    names = p.locator("#pages .tab .tab-name").all_inner_texts()
    assert "Email list" in names
    # Ivan has no address: he waits under "Can't email yet" (the People audit), folded
    assert set(order(p)) == {"Madoc Okafor", "Rainier Ortega", "Edric Sorensen"}
    assert "Can't email yet" in p.locator("#panel-email tr.fold-row").first.inner_text()
    open_cant(p)
    assert "Ivan Petrov" in order(p)


def test_groups_say_the_stage_once_and_rows_carry_no_stage_word(open_email: Any) -> None:
    p = open_email().page
    assert headers(p) == ["To email", "Sent, waiting for a reply", "Replied"]
    # the status cell holds a date, never the word the header already says
    cells = p.locator("#panel-email td.status").all_inner_texts()
    assert not any(w in c for c in cells for w in ("sent", "replied", "emailed", "meeting"))


def test_the_four_stages_include_meeting(open_email: Any) -> None:
    state = v6_state()
    i = ids_of(v6_items())
    state["items"][i["Edric Sorensen"]].update(
        level="meeting",
        dates={**state["items"][i["Edric Sorensen"]]["dates"], "meeting": iso_days_ago(1)},
    )
    p = open_email(state).page
    assert headers(p) == ["To email", "Sent, waiting for a reply", "Meeting"]


def test_s_advances_a_stage_and_stamps_the_date(open_email: Any) -> None:
    p = open_email().page
    p.locator("#panel-email tr", has=p.locator("td.name:text-is('Madoc Okafor')")).click()
    press(p, "s")
    rec = stored_items(p)[ids_of(v6_items())["Madoc Okafor"]]
    assert rec["level"] == "emailed" and rec["dates"]["emailed"].startswith("2026-")
    assert "Sent, waiting for a reply" in headers(p)
    assert p.locator("#panel-email tr.sel td.name").inner_text().strip() == "Madoc Okafor"
    press(p, "s", "s")
    assert stored_items(p)[ids_of(v6_items())["Madoc Okafor"]]["level"] == "meeting"
    press(p, "s")  # round to not emailed again
    assert stored_items(p)[ids_of(v6_items())["Madoc Okafor"]].get("level", "") == ""


def test_an_old_drafted_status_counts_as_not_emailed_and_s_sends_it(open_email: Any) -> None:
    state = v6_state()
    i = ids_of(v6_items())
    state["items"][i["Madoc Okafor"]].update(
        level="interested", dates={"interested": iso_days_ago(3)}
    )
    p = open_email(state).page
    assert "Madoc Okafor" in order(p)[: order(p).index("Rainier Ortega")]
    p.locator("#panel-email tr", has=p.locator("td.name:text-is('Madoc Okafor')")).click()
    press(p, "s")
    assert stored_items(p)[i["Madoc Okafor"]]["level"] == "emailed"


def test_follow_up_is_due_after_the_days_set_in_settings(open_email: Any) -> None:
    # Rainier was emailed 9 days ago: due on the default 7, not on 14
    p = open_email().page
    row = p.locator("#panel-email tr", has=p.locator("td.name:text-is('Rainier Ortega')"))
    assert "follow up now" in row.locator("td.status").inner_text()
    p2 = open_email(ui={"followDays": 14}).page
    row = p2.locator("#panel-email tr", has=p2.locator("td.name:text-is('Rainier Ortega')"))
    text = row.locator("td.status").inner_text()
    assert "follow up now" not in text and "follow up" in text


def test_the_settings_row_is_the_one_source_for_the_reminder(open_email: Any) -> None:
    p = open_email().page
    press(p, ",")  # Settings
    p.wait_for_selector("#panel-settings tr[data-key='followDays']")
    p.locator("#panel-settings tr[data-key='followDays']").click()
    # the click on the value cell moved 7 -> 10; one Enter more makes 14
    press(p, "Enter")
    assert json.loads(p.evaluate(f"localStorage.getItem('{UI_KEY}')"))["followDays"] == 14
    press(p, "1", "}", "}")  # Email list, a tab of People
    row = p.locator("#panel-email tr", has=p.locator("td.name:text-is('Rainier Ortega')"))
    assert "follow up now" not in row.locator("td.status").inner_text()


def test_c_copies_the_address_with_a_toast(open_email: Any) -> None:
    p = open_email().page
    p.locator("#panel-email tr", has=p.locator("td.name:text-is('Madoc Okafor')")).click()
    press(p, "c")
    assert p.evaluate("window.__copied") == ["okafor@example.edu"]
    assert "Copied" in p.locator("#td-toast.on").inner_text()


def test_c_without_an_address_says_so(open_email: Any) -> None:
    p = open_email().page
    open_cant(p)
    p.locator("#panel-email tr", has=p.locator("td.name:text-is('Ivan Petrov')")).click()
    press(p, "c")
    assert p.evaluate("window.__copied") == []
    assert "no address" in p.locator("#msg").inner_text().lower()


def test_enter_opens_the_panel_with_verbatim_talking_points(open_email: Any) -> None:
    p = open_email().page
    p.locator("#panel-email tr", has=p.locator("td.name:text-is('Madoc Okafor')")).click()
    press(p, "Enter")
    p.wait_for_selector("#detail:not([hidden])")
    points = p.locator("#detail .talking li").all_inner_texts()
    assert PAPER in points[0]
    assert any(QUOTE in t for t in points)
    assert any(GRANT in t for t in points)
    assert 2 <= len(points) <= 3
    # a facts list, not prose: every point is data, so the section says what they are
    assert "Talking points" in p.locator("#detail").inner_text()


def _points(browser: Any, tmp_path: Path, **facts: Any) -> list[str]:
    """Madoc's talking points with these facts in place of the module's."""

    def change(items: list[dict[str, Any]]) -> None:
        _enrich(items)
        madoc = next(i for i in items if i["title"] == "Madoc Okafor")
        madoc["profile"] |= {"one_liner": "Reads sleep from cortex", "one_liner_key": "k"}
        madoc["profile"]["undergrad_quote"] = facts.pop("quote", None)
        madoc |= facts

    write_v6(tmp_path / "site")
    patch_items(tmp_path / "site", change)
    url = (tmp_path / "site" / "index.html").as_uri() + "#email"
    opened = open_url(browser, url, state=v6_state())
    p = opened.page
    p.locator("#panel-email tr", has=p.locator("td.name:text-is('Madoc Okafor')")).click()
    press(p, "Enter")
    p.wait_for_selector("#detail:not([hidden])")
    points: list[str] = p.locator("#detail .talking li").all_inner_texts()
    assert opened.errors == []
    opened.context.close()
    return points


DATED = [
    {"title": PAPER, "date": "2026-11-04", "url": "https://doi.org/10.1/one"},
    {"title": "Sleep in small cortices", "date": "2026-08-02", "url": "https://doi.org/10.1/two"},
    {"title": "A third", "date": "2026-07-02", "url": "https://doi.org/10.1/three"},
]


def test_D152_facts_to_mention(browser: Any, tmp_path: Path) -> None:
    """Two or three facts from their own data. Five of ten people had one: the row's own line."""
    works = {"recent_works": [], "extras": {"recent_works_dated": DATED}}
    points = _points(browser, tmp_path, **works)
    assert points == [
        f"paper: {PAPER} · Nov 2026 source",
        "paper: Sleep in small cortices · Aug 2026 source",
    ]
    funded = {"recent_works_dated": DATED, "grants": [{"title": GRANT, "url": "https://nsf.gov/1"}]}
    points = _points(browser, tmp_path, extras=funded, quote=QUOTE)
    assert [t.split(":")[0] for t in points] == ["paper", "their page on undergrads", "project"]


def test_the_rows_own_line_stands_in_only_when_there_is_little_else(
    browser: Any, tmp_path: Path
) -> None:
    points = _points(browser, tmp_path, recent_works=[PAPER], extras=None)
    assert points == [f"paper: {PAPER}", "their work: Reads sleep from cortex"]


def test_a_person_with_no_facts_has_no_talking_points_section(open_email: Any) -> None:
    p = open_email().page
    open_cant(p)
    p.locator("#panel-email tr", has=p.locator("td.name:text-is('Ivan Petrov')")).click()
    press(p, "Enter")
    p.wait_for_selector("#detail:not([hidden])")
    assert p.locator("#detail .talking").count() == 0


def test_D040_rows_order_by_relevance_then_undergrad_openness(open_email: Any) -> None:
    state = v6_state()
    i = ids_of(v6_items())
    # everyone not emailed (Ivan, fit 5, has no address: folded); Madoc and Rainier tie at fit 3,
    # Madoc welcomes
    for name in ("Rainier Ortega", "Edric Sorensen"):
        state["items"][i[name]].pop("level", None)
        state["items"][i[name]]["dates"] = {}
    p = open_email(state).page
    assert order(p)[:2] == ["Madoc Okafor", "Rainier Ortega"]


def test_left_from_the_first_cell_goes_to_the_sidebar(open_email: Any) -> None:
    p = open_email().page
    p.locator("#panel-email tr[data-nav]").first.click()
    press(p, "ArrowLeft", "ArrowLeft", "ArrowLeft", "ArrowLeft", "ArrowLeft", "ArrowLeft")
    assert p.evaluate("document.activeElement.id") == "tab-people"  # its page's entry (v17)


def test_the_band_counts_the_stages(open_email: Any) -> None:
    p = open_email().page
    # P6: the stage counts sit in the tab row's count slot, so All, Starred and Email list share
    # one table header y
    assert "1 to email" in p.locator("#subtabs #tb-count").inner_text()  # Ivan: no address yet


def _no_emailed(state: dict[str, Any]) -> dict[str, Any]:
    i = ids_of(v6_items())
    for name in ("Rainier Ortega", "Edric Sorensen"):
        state["items"][i[name]].pop("level", None)
        state["items"][i[name]]["dates"] = {}
    return state


def _tied(items: list[dict[str, Any]], **extra: dict[str, Any]) -> None:
    _enrich(items)
    for it in items:
        it.update(extra.get(it["title"], {}))


def _order_with(browser: Any, tmp_path: Path, **extra: dict[str, Any]) -> list[str]:
    """The two of equal fit, Madoc (welcomes undergrads) and Rainier (does not), with more facts."""
    out = tmp_path / "site"
    write_v6(out)
    patch_items(out, lambda items: _tied(items, **extra))
    page = open_url(
        browser, (out / "index.html").as_uri() + "#email", state=_no_emailed(v6_state())
    )
    page.page.wait_for_selector("#panel-email .grid tbody tr")
    got = order(page.page)[:2]
    assert page.errors == []
    page.context.close()
    return got


MAYA, RAFAEL = "Madoc Okafor", "Rainier Ortega"
WELCOMES = {"undergrad_policy": "welcomes", "undergrad_quote": "We welcome undergraduates."}


def _facts(prestige: float, active: bool | None = True, **more: Any) -> dict[str, Any]:
    return {"extras": {"prestige": prestige}, "research_active": active, **more}


def test_D040_who_takes_undergrads_comes_before_prestige(browser: Any, tmp_path: Path) -> None:
    """Equal fits go by who is active, then who takes undergrads, then prestige. The rating's
    tie-break (a mix with prestige in it) and prestige used to come first."""
    famous = {RAFAEL: _facts(0.9, tiebreak=0.9), MAYA: _facts(0.1, tiebreak=0.1)}
    assert _order_with(browser, tmp_path / "a", **famous) == [MAYA, RAFAEL]


def test_D040_who_is_active_comes_before_who_takes_undergrads(browser: Any, tmp_path: Path) -> None:
    for n, away in enumerate((_facts(0.9, False), _facts(0.9, None), _facts(0.9, rank_group=2))):
        got = _order_with(browser, tmp_path / str(n), **{RAFAEL: _facts(0.1), MAYA: away})
        assert got == [RAFAEL, MAYA], away


def test_D040_prestige_orders_what_is_left(browser: Any, tmp_path: Path) -> None:
    both = {
        RAFAEL: _facts(0.8, profile=dict(WELCOMES), tiebreak=0.1),
        MAYA: _facts(0.2, profile=dict(WELCOMES), tiebreak=0.9),
    }
    assert _order_with(browser, tmp_path / "a", **both) == [RAFAEL, MAYA]
    # and the rating's own tie-break after that
    for facts in both.values():
        facts["extras"] = {"prestige": 0.5}
    assert _order_with(browser, tmp_path / "b", **both) == [MAYA, RAFAEL]


def test_a_gated_profile_roster_ranks_above_a_dated_one(browser: Any, tmp_path: Path) -> None:
    out = tmp_path / "site"
    write_v6(out)

    def prof(policy: str) -> dict[str, Any]:
        return {
            "profile": {"undergrad_policy": policy, "undergrad_quote": "Undergraduate RA"},
            "extras": {"prestige": 0.5},
        }

    patch_items(
        out,
        lambda items: _tied(items, **{"Rainier Ortega": prof("has"), "Madoc Okafor": prof("past")}),
    )
    page = open_url(
        browser, (out / "index.html").as_uri() + "#email", state=_no_emailed(v6_state())
    )
    page.page.wait_for_selector("#panel-email .grid tbody tr")
    # Rainier's lab has undergraduates now, Madoc's had them: Rainier first despite the name
    # (Ivan, fit 5, has no address: folded under "Can't email yet")
    assert order(page.page)[:2] == ["Rainier Ortega", "Madoc Okafor"]
    assert page.errors == []
    page.context.close()
