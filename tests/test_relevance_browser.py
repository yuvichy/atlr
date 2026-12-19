"""One relevance order (your rating, else the AI's, else a rule-based guess) and the r key that
corrects it, in headless Chromium against the mocked ``/api/me*`` and ``/api/state`` of
tests/me_api_mock.py (port 8099 only; the live server is never touched).
Screenshots for the visual pass: ``RANK_SHOTS=<dir>``."""

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from me_api_mock import ESSAY, RESUME, MeApi, suggestion, suggestions_doc
from playwright.sync_api import expect
from site_fixtures import PROGRAM_EXTRAS, extras_for, inject
from test_me_ui_browser import FIT_OF, PROGRAM_WHY, RATED, names_on_people, open_me
from v6_helpers import detail, launch, msg, patch_items, press, stored, v6_items, write

from atelier.fit import annotate, config_json, load_fit

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]
SHOTS = os.environ.get("RANK_SHOTS")
OFF = "Person12 SurnameM12"  # made off-topic by the fixture, unrated
ROW = ".panel:not([hidden]) tr:has(td.name:text-is('{}'))"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("rank") / "site"
    config = load_fit(ROOT / "fit.example.toml")
    write(out, annotate(v6_items(), config), fit=config_json(config))
    inject(out, extras_for(), PROGRAM_EXTRAS)

    def rate(items: list[dict[str, Any]]) -> None:
        programs = [i for i in items if i["type"] != "lab"]
        for n, program in enumerate(programs):
            program["evidence"] = {"fit": FIT_OF[3 - n % 4], "why": PROGRAM_WHY}
        for item in items:
            if item["title"] == OFF:
                item.update(fit_tier="off-topic", fit_why="mineral, with no interest matched")
            if item["title"] in RATED:
                score, why = RATED[item["title"]]
                item["evidence"] = {"fit": FIT_OF[score], "why": why}

    patch_items(out, rate)
    return out


def fits(page: Any) -> list[int | None]:
    """The relevance number (1-5, None when blank) of each People row, in order."""
    out: list[int | None] = page.evaluate(
        """() => Array.from(document.querySelectorAll('.panel:not([hidden]) tr[data-nav]'))
             .filter(r => r.querySelector('td.relevance'))
             .map(r => { const t = r.querySelector('td.relevance').textContent.trim();
                         return t ? Number(t) : null; })"""
    )
    return out


def rate_with_key(page: Any, name: str, digit: str, reason: str = "") -> None:
    page.click(ROW.format(name) + " td.name")
    page.keyboard.press("r")
    page.wait_for_selector("#rate-box")
    page.keyboard.press(digit)
    if reason:
        page.keyboard.type(reason)
    page.keyboard.press("Enter")
    page.wait_for_selector("#rate-box", state="detached")


def placed(page: Any, site: Path) -> list[tuple[str, float]]:
    """(name, place) of each People row: its 1 to 5 fit, else its rule tier on that scale."""
    payload = json.loads((site / "data.json").read_text(encoding="utf-8"))
    tier = {i["title"]: i.get("fit_tier") for i in payload["items"]}
    rule = {"core": 3.5, "maybe": 2.5, "off-topic": 1.5}
    got: list[list[str]] = page.evaluate(
        """() => Array.from(document.querySelectorAll('.panel:not([hidden]) tr[data-nav]'))
             .filter(r => r.querySelector('td.relevance') && r.querySelector('td.name'))
             .map(r => [r.querySelector('td.name').textContent,
                        r.querySelector('td.relevance').firstChild?.textContent.trim() || ''])"""
    )
    return [(n, float(f) if f else rule.get(tier.get(n) or "", 0.0)) for n, f in got]


def test_default_order_is_relevance_best_first_and_unrated_rows_follow(
    browser: Any, site: Path
) -> None:
    # was: "unrated rows come after every rated one"; since the People audit an unrated row sits
    # where its rule tier falls on the 1 to 5 scale (core 3.5, maybe 2.5), and the tier is
    # still never drawn; an off-topic guess still sinks to the foot
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        assert "fit" in page.locator("#sort").inner_text()
        got = fits(page)
        rated = [f for f in got if f is not None]
        assert len(rated) == len(RATED) and None in got
        assert rated == sorted(rated, reverse=True)  # best first
        order = [p for n, p in placed(page, site) if n != OFF]
        assert order == sorted(order, reverse=True)
        assert (
            page.locator(".panel:not([hidden]) th.h-fit, .panel:not([hidden]) th.h-rating").count()
            == 0
        )
        assert not run.errors
    finally:
        run.context.close()


def test_r_then_a_digit_sets_your_rating_over_the_ai_and_reorders(browser: Any, site: Path) -> None:
    api = MeApi()
    run = open_me(browser, site, api, tab="people")
    try:
        page = run.page
        before = names_on_people(page)
        assert before.index("Person02 SurnameC02") > before.index("Person01 SurnameB01")  # AI 2 v 4
        rate_with_key(page, "Person02 SurnameC02", "5", "exactly my lab")
        # your rating (1 to 5, the fit's scale since v9) overrides the AI's number for the order
        # and the cell, with a quiet marker
        after = names_on_people(page)
        assert after != before
        assert after.index("Person02 SurnameC02") < after.index("Person01 SurnameB01")
        cell = page.locator(ROW.format("Person02 SurnameC02") + " td.relevance")
        assert cell.get_attribute("aria-label") == "Fit 5 of 5 (your rating)"
        assert cell.locator(".mine-mark").count() == 1
        assert cell.evaluate("el => el.firstChild.textContent") == "5"
        assert "Your rating: 5 of 5" in msg(page)
        # saved in your state, through the normal PUT with its precondition
        mine = [
            rec
            for rec in stored(page)["items"].values()
            if rec.get("mine_fit") == 5 and rec.get("mine_why") == "exactly my lab"
        ]
        assert len(mine) == 1 and mine[0]["mine_at"]
        page.wait_for_timeout(600)  # the page saves 300 ms after the last change
        puts = api.requests("PUT", "/api/state")
        assert puts and any(b'"mine_fit":5' in r["body"].replace(b" ", b"") for r in puts)
        assert all(r["headers"].get("if-match") == '"empty"' for r in puts)  # the precondition
        assert not run.errors
    finally:
        run.context.close()


def test_your_rating_on_an_unrated_row_shows_in_the_cell_with_the_marker(
    browser: Any, site: Path
) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        rate_with_key(page, "Person04 SurnameE04", "4")
        cell = page.locator(ROW.format("Person04 SurnameE04") + " td.relevance")
        assert cell.evaluate("el => el.firstChild.textContent") == "4"
        assert cell.locator(".mine-mark").count() == 1
        assert [r for r in stored(page)["items"].values() if r.get("mine_fit") == 4]
        page.click(ROW.format("Person04 SurnameE04") + " td.name")
        page.keyboard.press("Enter")
        page.wait_for_selector("#detail .d-h:text-is('Why they fit')")
        assert re.search(r"your fit\s*4 of 5", detail(page))
    finally:
        run.context.close()


def test_an_off_topic_guess_sinks_but_a_rating_lifts_it(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        names = names_on_people(page)
        assert names.index(OFF) > len(names) - 4  # a guess of 0 sinks to the bottom
        rate_with_key(page, OFF, "3")
        after = placed(page, site)
        at = [n for n, _ in after].index(OFF)
        assert at < names.index(OFF)  # a rating orders it: among the 3s, above every lower row
        assert all(p >= 3 for _, p in after[:at]) and all(p <= 3 for _, p in after[at:])
    finally:
        run.context.close()


def test_the_detail_panel_shows_your_rating_and_the_ais_number(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        rate_with_key(page, "Person02 SurnameC02", "5", "exactly my lab")
        page.click(ROW.format("Person02 SurnameC02") + " td.name")
        page.keyboard.press("Enter")  # the panel is closed until Enter
        page.wait_for_selector("#detail .d-h:text-is('Why they fit')")
        text = detail(page)
        assert re.search(r"AI's fit\s*2 of 5", text)  # the AI's number and why are still there
        assert re.search(r"your fit\s*5 of 5 · core", text) and "exactly my lab" in text
        assert "teach" in text
    finally:
        run.context.close()


def test_delete_clears_it_and_the_ai_rating_is_back(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        rate_with_key(page, "Person02 SurnameC02", "3")
        page.click(ROW.format("Person02 SurnameC02") + " td.name")
        page.keyboard.press("r")
        page.wait_for_selector("#rate-box")
        page.keyboard.press("Delete")
        page.keyboard.press("Enter")
        page.wait_for_selector("#rate-box", state="detached")
        label = page.locator(ROW.format("Person02 SurnameC02") + " td.relevance").get_attribute(
            "aria-label"
        )
        assert label == "Fit 2 of 5"
        assert not [
            r
            for r in stored(page)["items"].values()
            if r.get("mine_fit") is not None or r.get("mine") is not None
        ]
        assert "back" in msg(page)
    finally:
        run.context.close()


def test_escape_without_a_digit_changes_nothing(browser: Any, site: Path) -> None:
    api = MeApi()
    run = open_me(browser, site, api, tab="people")
    try:
        page = run.page
        page.click(ROW.format("Person02 SurnameC02") + " td.name")
        page.keyboard.press("r")
        page.wait_for_selector("#rate-box")
        page.keyboard.type("just a thought")
        page.keyboard.press("Escape")
        page.wait_for_selector("#rate-box", state="detached")
        page.wait_for_timeout(600)
        assert not [r for r in api.requests("PUT", "/api/state") if b"mine" in r["body"]]
        label = page.locator(ROW.format("Person02 SurnameC02") + " td.relevance").get_attribute(
            "aria-label"
        )
        assert label == "Fit 2 of 5"
    finally:
        run.context.close()


def test_the_help_sheet_lists_r(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        page.keyboard.press("?")
        # P2: the line is "Rate | r | the row 1–5 ..."
        expect(page.locator("#help dt:text-is('Rate')")).to_be_visible()
        assert page.locator("#help dt:text-is('Rate') + dd").inner_text() == "r"
        assert "the row 1–5" in page.locator("#help dt:text-is('Rate') ~ dd:not(.k)").inner_text()
    finally:
        run.context.close()


def test_the_deadlines_page_sorts_by_date_by_default_and_offers_other_orders(
    browser: Any, site: Path
) -> None:
    # was: the page defaulted to relevance; Opportunities now opens soonest-first by date
    run = open_me(browser, site, MeApi(), tab="deadlines")
    try:
        page = run.page
        assert "date" in page.locator("#sort").inner_text()
        page.click("#sort")
        assert page.locator("#menu .opt").count() > 1
        page.keyboard.press("Escape")
    finally:
        run.context.close()


def test_new_tab_orders_by_relevance_too(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        if page.locator("#tab-new").is_hidden():
            pytest.skip("the fixture has nothing new")
        page.click("#tab-new")
        page.wait_for_selector(".panel:not([hidden]) .grid tbody tr")
        got = [f for f in fits(page) if f is not None]
        assert got == sorted(got, reverse=True)
    finally:
        run.context.close()


# ---- the You page: suggestions from corrections, labelled extensions -----------------------


def with_extension() -> MeApi:
    doc = suggestions_doc()
    doc["items"].append(
        suggestion(
            "s4", "add_interest", "metascience", group="Science of science", kind="extension"
        )
    )
    doc["items"].append(
        suggestion("s5", "add_interest", "state estimation", group="Robot learning", kind="area")
    )
    return MeApi(materials=[dict(RESUME), dict(ESSAY)], suggestions=doc)


def test_an_extension_is_labelled_and_an_area_is_not(browser: Any, site: Path) -> None:
    run = open_me(browser, site, with_extension())
    try:
        page = run.page
        assert page.locator("[data-id='s4'] .me-ext").inner_text().strip() == "adjacent extension"
        assert page.locator("[data-id='s5'] .me-ext").count() == 0
    finally:
        run.context.close()


def test_suggest_from_corrections_needs_a_correction_then_posts(browser: Any, site: Path) -> None:
    api = with_extension()
    run = open_me(browser, site, api)
    try:
        page = run.page
        row = "[data-act='suggest-corrections']"
        text = page.locator(row).inner_text()
        assert "rate a row with r first" in text
        assert "corrections · rate a row" in text  # a separator, not run-together words
        page.locator(row).click()
        assert "Rate a few rows" in msg(page)
        assert not api.requests("POST", "/api/me/suggest")
        press(page, "Escape", "1")
        page.wait_for_selector(".panel:not([hidden]) tr[data-nav] td.name")
        rate_with_key(page, "Person02 SurnameC02", "3", "exactly my lab")
        press(page, "Escape", "5")
        page.wait_for_selector('.you-col[data-me="ready"]')
        assert "1 row you rated yourself" in page.locator(row).inner_text()
        page.locator(row).click()
        posts = api.requests("POST", "/api/me/suggest")
        assert posts and json.loads(posts[-1]["body"]) == {"from": "corrections"}
        assert not run.errors
    finally:
        run.context.close()


# ---- screenshots (RANK_SHOTS=<dir>) --------------------------------------------------------


@pytest.mark.skipif(not SHOTS, reason="set RANK_SHOTS to a folder to take the screenshots")
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width,height", [(1280, 800), (1440, 900), (1920, 1080)])
def test_take_screenshots(
    browser: Any, site: Path, scheme: str, width: int, height: int
) -> None:  # pragma: no cover - manual helper
    assert SHOTS
    folder = Path(SHOTS)
    folder.mkdir(parents=True, exist_ok=True)
    run = open_me(browser, site, MeApi(), tab="people", width=width, height=height, scheme=scheme)
    try:
        page = run.page
        rate_with_key(page, "Person02 SurnameC02", "3", "exactly my lab")
        page.click(ROW.format("Person02 SurnameC02") + " td.name")
        page.wait_for_selector("#detail .d-h:text-is('Why they fit')")
        page.screenshot(path=str(folder / f"people-{scheme}-{width}.png"))
        press(page, "Escape", "3")
        page.wait_for_selector(".panel:not([hidden]) tr[data-nav]")
        page.screenshot(path=str(folder / f"todo-{scheme}-{width}.png"))
    finally:
        run.context.close()
