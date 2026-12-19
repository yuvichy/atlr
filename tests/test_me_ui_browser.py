"""The You page's "Your materials", suggestions and ratings, and the rating on People
(the /api/me routes), in headless Chromium against a
mocked ``/api/me*`` (tests/me_api_mock.py). Nothing here talks to a real server."""

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from me_api_mock import ESSAY, ORIGIN, RESUME, MeApi, serve, suggestions_doc
from playwright.sync_api import expect
from site_fixtures import PROGRAM_EXTRAS, extras_for, inject
from v6_helpers import Loaded, detail, launch, msg, patch_items, press, v6_items, write

from atelier.fit import annotate, config_json, load_fit

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]
SHOTS = os.environ.get("ME_UI_SHOTS")
PROGRAM_WHY = "Fits the research you describe."
RATED = {
    "Person00 SurnameA00": (
        3,
        "Designs proteins with machine learning; your resume says the same.",
    ),
    "Person01 SurnameB01": (2, "Computational neuroscience, close to your writing sample."),
    "Person02 SurnameC02": (1, "Adjacent field, little overlap with what you wrote."),
    "Person03 SurnameD03": (0, "Accounting-adjacent: nothing in common with your materials."),
}
FIT_OF = {3: 5, 2: 4, 1: 2, 0: 1}  # the old 0-3 score -> the 1-5 fit the table shows


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("me-ui") / "site"
    config = load_fit(ROOT / "fit.example.toml")
    write(out, annotate(v6_items(), config), fit=config_json(config))
    inject(out, extras_for(), PROGRAM_EXTRAS)

    def rate(items: list[dict[str, Any]]) -> None:
        # the AI's rating rides on item.evidence (fit 1 to 5); an unrated item has none
        programs = [i for i in items if i["type"] != "lab"]
        for n, program in enumerate(programs):
            program["evidence"] = {"fit": FIT_OF[3 - n % 4], "why": PROGRAM_WHY}
        for item in items:
            if item["title"] in RATED:
                score, why = RATED[item["title"]]
                item["evidence"] = {"fit": FIT_OF[score], "why": why}

    patch_items(out, rate)
    return out


def open_me(
    browser: Any,
    site: Path,
    api: MeApi,
    *,
    tab: str = "you",
    width: int = 1440,
    height: int = 900,
    scheme: str = "light",
    folds: tuple[str, ...] = ("suggest", "tiers"),
) -> Loaded:
    context = browser.new_context(
        viewport={"width": width, "height": height},
        reduced_motion="reduce",
        color_scheme=scheme,
    )
    # P11: Suggestions and the rule-based order are folded by default; these tests work inside
    # them, so they open as a saved preference would (test_status_you_numbers_browser covers
    # the folds themselves)
    if folds:
        prefs = json.dumps(json.dumps({"followDays": 7, "open": list(folds)}))
        context.add_init_script(f"localStorage.setItem('atelier.ui.v1', {prefs});")
    context.route("**/*", lambda route: serve(site, api, route))
    page = context.new_page()
    page.on("filechooser", lambda chooser: None)  # interception on before any key is pressed
    run = Loaded(page, context)
    page.on(
        "console",
        lambda m: (
            run.errors.append(m.text)
            if m.type == "error" and "Failed to load resource" not in m.text
            else None
        ),
    )
    page.on("pageerror", lambda e: run.errors.append(str(e)))
    page.goto(f"{ORIGIN}/#{tab}")
    page.wait_for_selector(
        '.you-col[data-me="ready"]' if tab == "you" else ".panel:not([hidden]) .grid tbody tr"
    )
    return run


def focus(page: Any, key: str) -> None:
    page.focus(f'[data-row][data-key="{key}"]')


def row_text(page: Any, key: str) -> str:
    text: str = page.locator(f'[data-row][data-key="{key}"]').inner_text()
    return text


def sections(page: Any) -> list[str]:
    out: list[str] = page.eval_on_selector_all(
        ".panel:not([hidden]) .rail-item .rail-label", "els => els.map(e => e.textContent)"
    )
    return out


# ---- the sections ------------------------------------------------------------------------


def test_rail_lists_materials_suggestions_and_ratings(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi())
    try:
        got = sections(run.page)
        # P11: materials first, then suggestions, interests, exclusions and ratings
        assert got[:5] == ["your materials", "suggestions", "interests", "exclusions", "ratings"]
        assert got[-1] == "rule-based order"
        assert "story bank" in got
        assert not run.errors
    finally:
        run.context.close()


def test_j_walks_through_the_new_sections(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi())
    try:
        page = run.page
        page.focus('[data-row][data-key="h-materials"]')
        press(page, "j")
        assert page.evaluate("document.activeElement.dataset.key") == "h-suggest"
        press(page, "j")
        assert page.evaluate("document.activeElement.dataset.key") == "h-interests"
        press(page, "j", "j")
        assert page.evaluate("document.activeElement.dataset.key") == "h-ratings"
        press(page, "k")
        assert page.evaluate("document.activeElement.dataset.key") == "h-exclusions"
    finally:
        run.context.close()


def test_not_server_mode_says_so(browser: Any, site: Path) -> None:
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    context.route(
        "**/*", lambda r: r.continue_() if r.request.url.startswith("file:") else r.abort()
    )
    page = context.new_page()
    try:
        page.goto((site / "index.html").as_uri() + "#you")
        page.wait_for_selector("#y-materials")
        assert "local server" in page.locator("#y-materials").inner_text()
    finally:
        context.close()


# ---- materials: upload, list, remove -----------------------------------------------------


def test_files_are_listed_with_kind_and_size(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(materials=[dict(RESUME), dict(ESSAY)]))
    try:
        page = run.page
        text = page.locator("#y-materials").inner_text()
        assert "resume.pdf" in text and "essay-on-genes.md" in text
        assert "82 KB" in row_text(page, "file-resume.pdf")
        assert "resume" in row_text(page, "file-resume.pdf")
        assert "writing" in row_text(page, "file-essay-on-genes.md")
        assert "2 files" in row_text(page, "h-materials")
    finally:
        run.context.close()


def test_upload_a_resume_with_the_keyboard(browser: Any, site: Path, tmp_path: Path) -> None:
    api = MeApi()
    run = open_me(browser, site, api)
    try:
        page = run.page
        doc = tmp_path / "my cv.md"
        doc.write_text("# Me\nDesigned binders.\n", encoding="utf-8")
        focus(page, "add-resume")
        with page.expect_file_chooser() as chooser:
            press(page, "Enter")
        chooser.value.set_files(str(doc))
        page.wait_for_selector('[data-key="file-my cv.md"]')
        sent = api.requests("POST", "/api/me/materials")[0]
        assert sent["headers"]["x-atelier-kind"] == "resume"
        assert sent["headers"]["x-atelier-token"] == "tok-me-1"
        assert sent["headers"]["x-atelier-filename"] == "my%20cv.md"
        assert sent["headers"]["content-type"] == "application/octet-stream"
        assert sent["body"] == doc.read_bytes()
        assert "resume" in row_text(page, "file-my cv.md")
        assert "my cv.md" in page.locator("#y-materials .up-log").inner_text()
        assert not run.errors
    finally:
        run.context.close()


def test_n_in_materials_adds_a_writing_sample(browser: Any, site: Path, tmp_path: Path) -> None:
    api = MeApi(materials=[dict(RESUME)])
    run = open_me(browser, site, api)
    try:
        page = run.page
        doc = tmp_path / "piece.txt"
        doc.write_text("words", encoding="utf-8")
        focus(page, "file-resume.pdf")
        with page.expect_file_chooser() as chooser:
            press(page, "n")
        chooser.value.set_files(str(doc))
        page.wait_for_selector('[data-key="file-piece.txt"]')
        assert (
            api.requests("POST", "/api/me/materials")[0]["headers"]["x-atelier-kind"] == "writing"
        )
    finally:
        run.context.close()


def test_wrong_type_and_big_files_are_refused_before_upload(
    browser: Any, site: Path, tmp_path: Path
) -> None:
    api = MeApi()
    run = open_me(browser, site, api)
    try:
        page = run.page
        bad = tmp_path / "notes.exe"
        bad.write_bytes(b"MZ")
        big = tmp_path / "huge.txt"
        big.write_bytes(b"x" * (10 * 1024 * 1024 + 1))
        focus(page, "add-other")
        with page.expect_file_chooser() as chooser:
            press(page, "Enter")
        chooser.value.set_files([str(bad), str(big)])
        page.wait_for_selector("#y-materials .up-row.error >> nth=1")
        log = page.locator("#y-materials .up-log").inner_text()
        assert "notes.exe" in log and ".pdf" in log
        assert "huge.txt" in log and "10 MB" in log
        assert not api.requests("POST", "/api/me/materials")
    finally:
        run.context.close()


def test_server_refusal_is_shown(browser: Any, site: Path, tmp_path: Path) -> None:
    api = MeApi(refuse="that is not a real PDF")
    run = open_me(browser, site, api)
    try:
        page = run.page
        doc = tmp_path / "fake.pdf"
        doc.write_bytes(b"nope")
        focus(page, "add-resume")
        with page.expect_file_chooser() as chooser:
            press(page, "Enter")
        chooser.value.set_files(str(doc))
        page.wait_for_selector("#y-materials .up-row.error")
        assert "that is not a real PDF" in page.locator("#y-materials .up-log").inner_text()
    finally:
        run.context.close()


def test_remove_asks_twice(browser: Any, site: Path) -> None:
    api = MeApi(materials=[dict(RESUME), dict(ESSAY)])
    run = open_me(browser, site, api)
    try:
        page = run.page
        focus(page, "file-resume.pdf")
        press(page, "d")
        assert "again" in msg(page)
        assert not api.requests("DELETE", "/api/me/materials/resume.pdf")
        press(page, "d")
        page.wait_for_selector('[data-key="file-resume.pdf"]', state="detached")
        assert api.requests("DELETE", "/api/me/materials/resume.pdf")
        assert page.locator('[data-key="file-essay-on-genes.md"]').count() == 1
    finally:
        run.context.close()


def test_remove_button_click(browser: Any, site: Path) -> None:
    api = MeApi(materials=[dict(RESUME)])
    run = open_me(browser, site, api)
    try:
        page = run.page
        page.click('[data-key="file-resume.pdf"] button.copy')
        assert "again" in msg(page)
        page.click('[data-key="file-resume.pdf"] button.copy')
        page.wait_for_selector('[data-key="file-resume.pdf"]', state="detached")
    finally:
        run.context.close()


# ---- suggestions -------------------------------------------------------------------------


def test_suggest_needs_a_file(browser: Any, site: Path) -> None:
    api = MeApi()
    run = open_me(browser, site, api)
    try:
        page = run.page
        assert "add a file first" in row_text(page, "suggest-run")
        focus(page, "suggest-run")
        press(page, "Enter")
        assert not api.requests("POST", "/api/me/suggest")
    finally:
        run.context.close()


def test_suggest_shows_running_then_items_with_quotes(browser: Any, site: Path) -> None:
    api = MeApi(materials=[dict(RESUME)])
    run = open_me(browser, site, api)
    try:
        page = run.page
        focus(page, "suggest-run")
        press(page, "Enter")
        page.wait_for_selector('[data-key="suggest-run"][aria-busy="true"]')
        assert "reading" in row_text(page, "suggest-run")
        assert api.requests("POST", "/api/me/suggest")
        api.finish_suggest()
        page.wait_for_selector('[data-act="suggestion"]')
        first = row_text(page, "sug-s1")
        assert "protein design" in first
        assert "Computational biology" in first
        assert "Your materials point to protein design." in first
        assert "a line about protein design from the file" in first
        assert "resume.pdf" in first
        assert "add interest" in first
        assert "remove interest" in row_text(page, "sug-s2")
        assert "add exclusion" in row_text(page, "sug-s3")
        assert "essay-on-genes.md" in row_text(page, "sug-s2")
        # P11: what you seem drawn to leads Your materials
        assert "drawn to designing things" in page.locator("#y-materials").inner_text()
        assert "3 suggestions from your materials" in row_text(page, "h-suggest")  # P11
        assert not run.errors
    finally:
        run.context.close()


def test_a_running_suggestion_job_is_picked_up_on_load(browser: Any, site: Path) -> None:
    api = MeApi(materials=[dict(RESUME)], suggest_running=True)
    run = open_me(browser, site, api)
    try:
        run.page.wait_for_selector('[data-key="suggest-run"][aria-busy="true"]')
    finally:
        run.context.close()


def with_suggestions() -> MeApi:
    return MeApi(materials=[dict(RESUME)], suggestions=suggestions_doc())


def test_enter_approves_one_and_the_tier_counts_move(browser: Any, site: Path) -> None:
    api = with_suggestions()
    run = open_me(browser, site, api)
    try:
        page = run.page
        focus(page, "sug-s1")
        press(page, "Enter")
        expect(page.locator('[data-key="sug-s1"]')).to_contain_text("applied")
        body = api.requests("POST", "/api/me/suggestions/apply")[0]["body"]
        assert body == b'{"ids":["s1"],"action":"apply"}'
        after = row_text(page, "tiers-after")
        assert "specific 41" in after and "broad 90" in after and "excluded 12" in after  # D033
        assert "2 suggestions from your materials" in row_text(page, "h-suggest")  # P11
        assert page.evaluate("document.activeElement.dataset.key") == "sug-s1"
    finally:
        run.context.close()


def test_d_dismisses_and_resolved_rows_do_not_act_again(browser: Any, site: Path) -> None:
    api = with_suggestions()
    run = open_me(browser, site, api)
    try:
        page = run.page
        focus(page, "sug-s2")
        press(page, "d")
        expect(page.locator('[data-key="sug-s2"]')).to_contain_text("dismissed")
        assert b'"action":"dismiss"' in api.requests("POST", "/api/me/suggestions/apply")[0]["body"]
        press(page, "Enter")
        assert len(api.requests("POST", "/api/me/suggestions/apply")) == 1
        assert "already" in msg(page)
    finally:
        run.context.close()


def test_approve_all_applies_every_pending_item(browser: Any, site: Path) -> None:
    api = with_suggestions()
    run = open_me(browser, site, api)
    try:
        page = run.page
        focus(page, "sug-s3")
        press(page, "d")
        expect(page.locator('[data-key="sug-s3"]')).to_contain_text("dismissed")
        assert "approve all 2" in row_text(page, "suggest-all")
        focus(page, "suggest-all")
        press(page, "Enter")
        expect(page.locator("[data-act=suggestion].is-applied")).to_have_count(2)
        sent = api.requests("POST", "/api/me/suggestions/apply")[1]["body"]
        assert sent == b'{"ids":["s1","s2"],"action":"apply"}'
        assert "approve all" not in page.locator("#y-suggest").inner_text()
    finally:
        run.context.close()


def test_a_key_approves_all_from_any_suggestion(browser: Any, site: Path) -> None:
    api = with_suggestions()
    run = open_me(browser, site, api)
    try:
        page = run.page
        focus(page, "sug-s2")
        press(page, "a")
        expect(page.locator("[data-act=suggestion].is-applied")).to_have_count(3)
    finally:
        run.context.close()


def test_buttons_work_with_the_mouse(browser: Any, site: Path) -> None:
    api = with_suggestions()
    run = open_me(browser, site, api)
    try:
        page = run.page
        page.click('[data-key="sug-s1"] button[data-do="dismiss"]')
        expect(page.locator('[data-key="sug-s1"]')).to_contain_text("dismissed")
        page.click('[data-key="sug-s2"] button[data-do="apply"]')
        expect(page.locator('[data-key="sug-s2"]')).to_contain_text("applied")
    finally:
        run.context.close()


def test_apply_failure_is_said_and_nothing_changes(browser: Any, site: Path) -> None:
    api = with_suggestions()
    run = open_me(browser, site, api)
    try:
        page = run.page
        api.suggestions = None  # the server lost the file: its handler asserts, the route 500s
        page.route(
            "**/api/me/suggestions/apply",
            lambda r: r.fulfill(
                status=409, content_type="application/json", body='{"error":"fit.toml changed"}'
            ),
        )
        focus(page, "sug-s1")
        press(page, "Enter")
        expect(page.locator("#msg")).to_contain_text("fit.toml changed")
        assert "pending" in row_text(page, "sug-s1") or "add interest" in row_text(page, "sug-s1")
    finally:
        run.context.close()


def test_approve_profile_sends_no_ids(browser: Any, site: Path) -> None:
    api = with_suggestions()
    run = open_me(browser, site, api)
    try:
        page = run.page
        assert "approve profile" in row_text(page, "profile-approve")
        focus(page, "profile-approve")
        press(page, "Enter")
        expect(page.locator('[data-key="profile-approve"]')).to_contain_text("profile approved")
        assert (
            api.requests("POST", "/api/me/suggestions/apply")[0]["body"]
            == b'{"ids":[],"action":"apply"}'
        )
    finally:
        run.context.close()


def test_refused_edits_and_failed_jobs_are_said(browser: Any, site: Path) -> None:
    api = with_suggestions()
    api.apply_errors = [{"id": "s1", "error": "already in fit.toml"}]
    api.suggest_error = "claude could not be reached"
    run = open_me(browser, site, api)
    try:
        page = run.page
        assert "claude could not be reached" in page.locator("#y-suggest").inner_text()
        focus(page, "sug-s1")
        press(page, "Enter")
        expect(page.locator("#msg")).to_contain_text("already in fit.toml")
    finally:
        run.context.close()


def test_server_text_is_text_not_markup(browser: Any, site: Path) -> None:
    api = with_suggestions()
    assert api.suggestions is not None
    api.suggestions["items"][0]["term"] = "<img src=x onerror=window.__pwned=1>"
    api.suggestions["profile"] = "<b>bold</b> profile"
    run = open_me(browser, site, api)
    try:
        page = run.page
        assert page.locator("#y-suggest img, #y-suggest .me-profile b").count() == 0
        assert "<img" in row_text(page, "sug-s1")
        assert page.evaluate("window.__pwned") is None
    finally:
        run.context.close()


# ---- ratings -----------------------------------------------------------------------------


def test_rating_summary_and_calibration_in_plain_words(browser: Any, site: Path) -> None:
    api = MeApi()
    api.ratings = {
        "rated": 212,
        "total": 640,
        "model": "claude-sonnet-5-6",
        "running": False,
        "calibration": {
            "n": 40,
            "reference": "claude-opus-5-6",
            "candidate": "claude-sonnet-5-6",
            "candidate_misses": 1,
            "reference_high": 12,
            "chosen": "claude-sonnet-5-6",
            "date": "2026-12-19",
        },
    }
    run = open_me(browser, site, api)
    try:
        page = run.page
        assert "212 of 640" in row_text(page, "rate-summary")
        assert "by claude-sonnet-5-6" in row_text(page, "rate-summary")
        cal = row_text(page, "rate-calibration")
        assert "claude-sonnet-5-6 missed 1 of the 12 people claude-opus-5-6 rated high" in cal
        assert "40 compared" in cal
        assert "so claude-sonnet-5-6 rates everyone" in cal
        assert page.locator("#y-ratings progress").get_attribute("value") == "212"
        assert page.locator("#y-ratings progress").get_attribute("max") == "640"
        assert "30%" not in cal and "33%" in row_text(page, "rate-summary")
    finally:
        run.context.close()


def test_calibration_that_chose_the_reference_and_not_yet_calibrated(
    browser: Any, site: Path
) -> None:
    api = MeApi()
    run = open_me(browser, site, api)
    try:
        # D177: "Not calibrated", with two file names, gave nothing to decide: no row until it is
        assert run.page.locator('[data-key="rate-calibration"]').count() == 0
        assert "0 of 40" in row_text(run.page, "rate-summary")
    finally:
        run.context.close()
    api.ratings["calibration"] = {
        "n": 40,
        "reference": "claude-opus-5-6",
        "candidate": "claude-sonnet-5-6",
        "candidate_misses": 4,
        "reference_high": 11,
        "chosen": "claude-opus-5-6",
        "date": "2026-12-19",
    }
    api.ratings["model"] = "claude-opus-5-6"
    run = open_me(browser, site, api)
    try:
        cal = row_text(run.page, "rate-calibration")
        assert "claude-sonnet-5-6 missed 4 of the 11" in cal
        assert "so claude-opus-5-6 rates everyone" in cal
    finally:
        run.context.close()


def test_rate_people_runs_and_polls(browser: Any, site: Path) -> None:
    api = MeApi()
    run = open_me(browser, site, api)
    try:
        page = run.page
        focus(page, "rate-run")
        press(page, "Enter")
        page.wait_for_selector('[data-key="rate-run"][aria-busy="true"]')
        assert api.requests("POST", "/api/me/rate")
        assert "rating" in row_text(page, "rate-run")
        api.ratings.update(rated=25, running=False, model="haiku")
        expect(page.locator('[data-key="rate-summary"]')).to_contain_text("25 of 40", timeout=8000)
        assert "by Haiku" in row_text(page, "rate-summary")  # an alias reads as a name
        assert page.locator('[data-key="rate-run"][aria-busy="true"]').count() == 0
    finally:
        run.context.close()


def test_rating_running_on_load_shows_busy(browser: Any, site: Path) -> None:
    api = MeApi()
    api.ratings["running"] = True
    run = open_me(browser, site, api)
    try:
        run.page.wait_for_selector('[data-key="rate-run"][aria-busy="true"]')
        press(run.page, "Escape")
    finally:
        run.context.close()


def test_a_failed_me_load_is_said(browser: Any, site: Path) -> None:
    api = MeApi()
    run = open_me(browser, site, api)
    try:
        page = run.page
        page.route("**/api/me", lambda r: r.fulfill(status=500, body="{}"))
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.keyboard.press("Escape")
        page.reload()
        page.wait_for_selector("#y-materials")
        expect(page.locator("#y-materials")).to_contain_text("could not")
    finally:
        run.context.close()


# ---- People: the rating column and the why -----------------------------------------------


def names_on_people(page: Any) -> list[str]:
    out: list[str] = page.eval_on_selector_all(
        ".panel:not([hidden]) tr[data-nav] td.name", "els => els.map(e => e.textContent)"
    )
    return out


def test_people_shows_the_ai_relevance_as_a_number_and_blank_when_unrated(
    browser: Any, site: Path
) -> None:
    # was: 0-3 rating dots and a dashed "guess" for unrated rows; both are gone, the cell is the
    # AI's 1 to 5 fit or nothing
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        cells: dict[str, str] = page.evaluate(
            """() => Object.fromEntries(Array.from(
                 document.querySelectorAll('.panel:not([hidden]) tr[data-nav]'))
               .filter(r => r.querySelector('td.name') && r.querySelector('td.relevance'))
               .map(r => [r.querySelector('td.name').textContent,
                          r.querySelector('td.relevance').textContent.trim()]))"""
        )
        for name, (score, _why) in RATED.items():
            assert cells[name] == str(FIT_OF[score]), name
        unrated = [k for k in cells if k not in RATED]
        assert unrated and all(cells[k] == "" for k in unrated)  # blank, never a word or a guess
        assert page.locator(".panel:not([hidden]) .dot, .panel:not([hidden]) td.guess").count() == 0
        label = page.locator(
            "tr:has(td.name:text-is('Person00 SurnameA00')) td.relevance"
        ).get_attribute("aria-label")
        assert label == "Fit 5 of 5"
        assert (
            page.locator(
                "tr:has(td.name:text-is('Person03 SurnameD03')) td.relevance"
            ).get_attribute("aria-label")
            == "Fit 1 of 5"
        )
        assert not run.errors
    finally:
        run.context.close()


def test_no_ratings_and_no_tiers_no_column(browser: Any, tmp_path: Path) -> None:
    out = tmp_path / "plain" / "site"
    write(out, v6_items())
    inject(out, extras_for(), PROGRAM_EXTRAS)
    run = open_me(browser, out, MeApi(), tab="people")
    try:
        assert run.page.locator(".panel:not([hidden]) th.h-relevance").count() == 0
        assert run.page.locator(".panel:not([hidden]) td.relevance").count() == 0
    finally:
        run.context.close()


def test_relevance_is_the_default_order_and_hides_nobody(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        assert "fit" in page.locator("#sort").inner_text()
        names = names_on_people(page)
        order = [names.index(n) for n in RATED]  # rated 3, 2, 1, 0
        assert order == sorted(order)
        page.click(".panel:not([hidden]) th.h-relevance")  # again: reversed
        again = names_on_people(page)
        assert sorted(again) == sorted(names)  # nothing hidden
        assert [again.index(n) for n in RATED] == sorted(
            [again.index(n) for n in RATED], reverse=True
        )
        page.click("#sort")
        page.click("#menu .opt:has-text('name')")
        by_name = names_on_people(page)
        assert by_name == sorted(by_name, key=str.lower)
    finally:
        run.context.close()


def test_detail_panel_gives_the_one_line_why(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        page.click("tr:has(td.name:text-is('Person00 SurnameA00')) td.name")
        page.keyboard.press("Enter")  # the panel is closed until Enter (or i / space)
        page.wait_for_selector("#detail .d-h:text-is('Why they fit')")
        text = detail(page)
        assert re.search(r"fit\s+5 of 5", text)
        assert "Designs proteins with machine learning" in text  # the why lives here only
        assert "unrated" not in text and "guess" not in text
        page.click("tr:has(td.name:text-is('Person10 SurnameK10')) td.name")
        assert "Person10 SurnameK10" in detail(page) and " of 5" not in detail(page)
    finally:
        run.context.close()


# ---- screenshots for the independent QA pass (ME_UI_SHOTS=<dir>) -------------------------


@pytest.mark.skipif(not SHOTS, reason="set ME_UI_SHOTS to a folder to take the QA screenshots")
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width,height", [(1280, 800), (1440, 900), (1920, 1080)])
def test_take_screenshots(
    browser: Any, site: Path, scheme: str, width: int, height: int
) -> None:  # pragma: no cover - manual helper
    assert SHOTS
    folder = Path(SHOTS)
    folder.mkdir(parents=True, exist_ok=True)
    api = MeApi(materials=[dict(RESUME), dict(ESSAY)], suggestions=suggestions_doc())
    api.suggestions["items"][1]["status"] = "applied"  # type: ignore[index]
    api.ratings = {
        "rated": 212,
        "total": 640,
        "model": "claude-sonnet-5-6",
        "running": False,
        "calibration": {
            "n": 40,
            "reference": "claude-opus-5-6",
            "candidate": "claude-sonnet-5-6",
            "candidate_misses": 1,
            "reference_high": 12,
            "chosen": "claude-sonnet-5-6",
            "date": "2026-12-19",
        },
    }
    run = open_me(browser, site, api, width=width, height=height, scheme=scheme)
    try:
        page = run.page
        page.wait_for_selector('[data-key="file-resume.pdf"]')
        for name, key in (
            ("materials", "h-materials"),
            ("suggest", "h-suggest"),
            ("ratings", "h-ratings"),
        ):
            page.focus(f'[data-row][data-key="{key}"]')
            page.evaluate(f"document.getElementById('y-{name}').scrollIntoView()")
            page.screenshot(path=str(folder / f"you-{name}-{scheme}-{width}.png"))
        press(page, "Escape", "1")
        page.wait_for_selector(".panel:not([hidden]) td.relevance")
        page.click("tr:has(td.name:text-is('Person00 SurnameA00')) td.name")
        page.wait_for_selector("#detail .d-h:text-is('Why they fit')")
        page.screenshot(path=str(folder / f"people-relevance-{scheme}-{width}.png"))
    finally:
        run.context.close()


def test_opportunities_have_no_relevance_column_but_the_panel_gives_the_why(
    browser: Any, site: Path
) -> None:
    # was: Opportunities showed a rating cell; the page now has no relevance column at all
    run = open_me(browser, site, MeApi(), tab="deadlines")
    try:
        page = run.page
        assert page.locator(".panel:not([hidden]) th.h-relevance").count() == 0
        assert page.locator(".panel:not([hidden]) td.relevance").count() == 0
        before = page.locator(".panel:not([hidden]) tr[data-nav]").count()
        page.locator(".panel:not([hidden]) tr[data-nav] td.program").first.click()
        page.keyboard.press("Enter")
        page.wait_for_selector("#detail .d-h:text-is('Fit')")  # P5: a program's block is "Fit"
        assert PROGRAM_WHY in detail(page)
        assert page.locator(".panel:not([hidden]) tr[data-nav]").count() == before
    finally:
        run.context.close()


def test_sorted_relevance_header_is_not_clipped(browser: Any, site: Path) -> None:
    run = open_me(browser, site, MeApi(), tab="people")
    try:
        page = run.page
        page.click(".panel:not([hidden]) th.h-relevance")
        label = page.locator(".panel:not([hidden]) th.h-relevance .th-label")
        assert label.evaluate("e => e.scrollWidth <= e.clientWidth")
        assert "…" not in label.inner_text()
    finally:
        run.context.close()


def test_profile_is_regular_weight_sans_and_lines_are_capped(browser: Any, site: Path) -> None:
    run = open_me(browser, site, with_suggestions())
    try:
        page = run.page
        css = page.locator(".me-profile").evaluate(
            "e => { const c = getComputedStyle(e); return [c.fontWeight, c.fontFamily]; }"
        )
        assert css[0] == "400" and "Charter" in css[1]
        width = page.locator("#y-ratings .st-hint").evaluate("e => e.getBoundingClientRect().width")
        em = page.locator("#y-ratings .st-hint").evaluate(
            "e => parseFloat(getComputedStyle(e).fontSize)"
        )
        assert width <= 72 * em * 0.62 + 2  # 72ch of the 12px mono face
    finally:
        run.context.close()


def test_polling_pauses_while_the_tab_is_hidden(browser: Any, site: Path) -> None:
    api = MeApi(materials=[dict(RESUME)])
    run = open_me(browser, site, api)
    try:
        page = run.page
        page.evaluate(
            "window.__hide = true; Object.defineProperty(document, 'hidden',"
            " { configurable: true, get: () => window.__hide })"
        )
        focus(page, "suggest-run")
        press(page, "Enter")
        page.wait_for_selector('[data-key="suggest-run"][aria-busy="true"]')
        seen = len(api.requests("GET", "/api/me"))
        page.wait_for_timeout(3500)
        assert len(api.requests("GET", "/api/me")) == seen  # nothing asked while hidden
        page.evaluate(
            "window.__hide = false;"
            " Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });"
            " document.dispatchEvent(new Event('visibilitychange'))"
        )
        page.wait_for_timeout(500)
        assert len(api.requests("GET", "/api/me")) > seen
    finally:
        run.context.close()
