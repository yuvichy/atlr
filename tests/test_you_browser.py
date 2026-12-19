"""The You page (tab 7, DESIGN.md v10) and the fit tiers in the lists, in headless Chromium.

Tiers come from ``fit.toml`` (``atelier.fit``); the page re-applies the same rules to your edits,
so one test seeds the saved state with the file's own lists and checks that every row keeps the
tier Python gave it.
"""

import json
import re
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from site_demo import person
from site_fixtures import PROGRAM_EXTRAS, extras_for, inject
from v6_helpers import (
    Loaded,
    msg,
    open_url,
    press,
    ready,
    stored,
    v6_items,
    write,
)

from atelier.fit import annotate, config_json, load_fit
from atelier.models import Coverage, Opportunity

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]
OFF_TOPIC = "Wren Fieldworth"
FOREST = "Forest carbon fellowship"


def with_extras() -> list[Opportunity]:
    from site_demo import lab_profile

    out = v6_items()
    out.append(
        person(
            OFF_TOPIC,
            "x",
            0.4,
            fields=("tourism studies", "mineral surveys"),
            profile=lab_profile(OFF_TOPIC, "Studies mineral deposits and tourism.", ("geology",)),
        )
    )
    searched = person("Searched Tag", "x", 0.3, fields=("quantum computing", "radiology"))
    out.append(replace(searched, sources=("OpenAlex: quantum computing",)))
    return out


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    from v6_helpers import launch

    yield from launch()


def build(out: Path, *, fit: bool) -> Path:
    items = with_extras()
    kw: dict[str, Any] = {}
    if fit:
        config = load_fit(ROOT / "fit.example.toml")
        items = annotate(items, config)
        kw["fit"] = config_json(config)
    index = write(
        out,
        items,
        coverage=[Coverage("Physics", "https://physics.example.edu/people", "ok", 70, "")],
        **kw,
    )
    inject(out, extras_for(), PROGRAM_EXTRAS)
    return index


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("you") / "site", fit=True)


@pytest.fixture(scope="module")
def plain(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("you-plain") / "site", fit=False)


def load(browser: Any, index: Path, **kw: Any) -> Loaded:
    return open_url(browser, index.as_uri(), **kw)


def payload(index: Path) -> dict[str, Any]:
    text = (index.parent / "data.js").read_text(encoding="utf-8")
    data: dict[str, Any] = json.loads(text.removeprefix("window.ATELIER_DATA = ").rstrip(";\n"))
    return data


def shown_keys(page: Any) -> set[str]:
    keys: list[str] = page.evaluate(
        """() => Array.from(document.querySelectorAll('.panel:not([hidden]) tr[data-nav]'))
           .map(r => r.dataset.key)"""
    )
    return set(keys)


def with_fit(page: Any, fit: str) -> set[str]:
    """The rows left on screen when the toolbar's fit menu is set to ``fit`` and up ('' = any).

    D033: the menu speaks in the fit's own numbers. Nothing on this site is rated, so a row counts
    as the rules place it: a specific match (core) stands at 3, a broad one at 2, an excluded at 1."""
    page.click("#tier")
    page.locator(f'#menu .opt[data-value="{fit}"]').click()
    return shown_keys(page)


def rule_counts(page: Any) -> dict[str, tuple[int, int]]:
    """{tier: (people, programs)} as the page's own rules count them, from You's last section."""
    if page.evaluate("document.body.dataset.tab") != "you":
        open_you(page)
    if page.locator('[data-key="tier-core"]').count() == 0:
        page.locator('[data-key="h-tiers"]').focus()
        press(page, "Enter")
    out = {}
    for tier in ("core", "maybe", "off-topic"):
        text = page.locator(f'[data-key="tier-{tier}"] .opt-tag').inner_text()
        people, programs = (int(w) for w in re.findall(r"\d+", text))
        out[tier] = (people, programs)
    return out


def test_tiers_come_from_the_rules(site: Path) -> None:
    tiers = {i["title"]: i["fit_tier"] for i in payload(site)["items"]}
    assert tiers[OFF_TOPIC] == "off-topic"
    assert "core" in tiers.values()
    assert payload(site)["fit"]["rule"] == "rule-based"
    assert tiers["Searched Tag"] == "maybe"  # a tag only an OpenAlex search put there


def test_browser_rules_agree_with_python(browser: Any, site: Path) -> None:
    data = payload(site)
    want = {i["id"]: i["fit_tier"] for i in data["items"] if i.get("fit_tier")}
    fit = data["fit"]
    state = {
        "version": 2,
        "items": {},
        "manual": [],
        "fit": {"interests": fit["interests"], "exclude": fit["exclusions"]},
    }
    run = load(browser, site, state=state)
    try:
        page = run.page
        ready(page)
        for tab, key in (("people", "1"), ("deadlines", "3")):
            press(page, "Escape", key)
            page.wait_for_selector(f"#panel-{tab}:not([hidden]) tr[data-nav]")
            everyone = shown_keys(page) & set(want)
            assert everyone
            got = with_fit(page, "3") & set(want)
            assert got == {k for k in everyone if want[k] == "core"}, tab
            with_fit(page, "")
        # and every other row has the tier Python gave it: the counts agree, people and programs
        kinds = {i["id"]: i["type"] == "lab" for i in data["items"]}
        for tier, (people, programs) in rule_counts(page).items():
            mine = [kinds[k] for k, t in want.items() if t == tier]
            assert (people, programs) == (sum(mine), len(mine) - sum(mine)), tier
        assert not run.errors
    finally:
        run.context.close()


def test_D033_the_fit_menu_speaks_in_the_fits_numbers(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        ready(page)
        everyone = shown_keys(page)
        page.click("#tier")
        menu = page.locator("#menu .opt").all_inner_texts()
        assert [re.sub(r"\s*\d+$", "", m) for m in menu] == [
            "any",
            "5",
            "4 and up",
            "3 and up",
        ]
        assert not re.search(r"core|maybe|off-topic", " ".join(menu))
        press(page, "Escape")
        assert with_fit(page, "5") == with_fit(page, "4") == set()  # nothing here is rated
        core = with_fit(page, "3")
        assert core and core < everyone
        assert "fit: 3 and up" in (page.locator("#tier").text_content() or "")
        assert "fit 3 and up" in page.evaluate(
            "[...document.querySelectorAll('.strip-count, #tb-count')]"
            ".map(n => n.getAttribute('aria-label') || n.textContent).join(' ')"
        )
        press(page, "Escape", "Escape")  # to the table, then the filter off
        assert shown_keys(page) == everyone
        assert not run.errors
    finally:
        run.context.close()


def test_without_fit_toml_there_is_no_fit_ui(browser: Any, plain: Path) -> None:
    run = load(browser, plain)
    try:
        page = run.page
        ready(page)
        assert page.locator("td.relevance").count() == 0
        assert page.locator("#tier").is_hidden()
        press(page, "Escape", "5")
        page.wait_for_selector("#panel-you:not([hidden]) .st-sec")
        # P11: the rule-based order is the page's last section, folded; Enter opens it
        page.locator('[data-key="h-tiers"]').focus()
        press(page, "Enter")
        assert "No fit.toml" in page.locator("#panel-you").inner_text()
    finally:
        run.context.close()


def you(page: Any) -> str:
    text: str = page.locator("#panel-you").inner_text()
    return text


def open_you(page: Any) -> None:
    ready(page)
    press(page, "Escape", "5")
    page.wait_for_selector("#panel-you:not([hidden]) .st-sec")
    press(page, "Enter")  # from the sidebar into the page


def test_you_page_sections_and_counts(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_you(page)
        text = you(page)
        for head in (
            "Rule-based order for unrated rows",  # P11: was "Fit tiers", now last and folded
            "What you might be missing",
            "Interests",
            "Exclusions",
            "Story bank",
        ):
            assert head in text
        assert "rule-based" in text.lower()
        assert "ML ethics" in text and "mineral" in text
        n = len(payload(site)["fit"]["interests"])
        assert page.locator('.st-row[data-act="interest"]').count() == n
        assert page.locator(".rail-item").count() == 8
        assert not run.errors
    finally:
        run.context.close()


def test_D033_a_rule_says_where_its_rows_stand_on_the_fits_scale(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_you(page)
        page.locator('[data-key="h-tiers"]').focus()  # P11: folded at the end of the page
        press(page, "Enter")
        text = page.locator("#y-tiers").inner_text()
        assert "a specific match" in text and "stands between fit 4 and fit 3" in text
        assert "off-topic" not in text and "maybe" not in text  # no second set of names
        page.locator('[data-key="tier-off-topic"]').focus()
        press(page, "Enter")
        assert "stands between fit 2 and fit 1" in page.inner_text("#msg")
        assert page.evaluate("document.body.dataset.tab") == "you"
    finally:
        run.context.close()


def test_missing_lists_core_items_and_a_star_removes_one(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_you(page)
        before = page.locator(".you-item").count()
        assert before > 0
        row = page.locator(".you-item").first
        name = row.locator("b").text_content()
        row.focus()
        press(page, "Enter")
        page.wait_for_selector("#panel-people:not([hidden]), #panel-deadlines:not([hidden])")
        press(page, "x")
        press(page, "Escape", "5")
        page.wait_for_selector("#panel-you:not([hidden]) .st-sec")
        names = page.locator(".you-item b").all_text_contents()
        assert name not in names
    finally:
        run.context.close()


def test_edit_an_interest_retiers_the_lists(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        before = rule_counts(page)
        page.locator('[data-key="interest-new"]').focus()
        press(page, "Enter")
        page.wait_for_selector("#you-dialog:not([hidden])")
        page.fill("#you-name", "ecology")
        page.fill("#you-text", "mineral deposits")
        press(page, "ControlOrMeta+Enter")
        page.wait_for_selector("#you-dialog", state="hidden")
        state = stored(page)
        assert state["fit"]["exclude"][0] == "mineral"
        assert state["fit"]["interests"][-1]["topics"] == ["mineral deposits"]
        assert "reset" not in you(page) and "go back to the lists in fit.toml" in you(page)
        after = rule_counts(page)
        assert after["off-topic"][0] == before["off-topic"][0] - 1  # OFF_TOPIC was excluded ...
        assert after["maybe"][0] == before["maybe"][0] + 1  # ... and now matches both ways
        assert not run.errors
    finally:
        run.context.close()


def test_edit_exclusions_and_reset(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_you(page)
        page.locator('[data-key="exclusions"]').focus()
        press(page, "Enter")
        page.wait_for_selector("#you-dialog:not([hidden])")
        assert page.locator("#you-name-field").is_hidden()
        page.fill("#you-text", "Quantum, tennis")
        press(page, "ControlOrMeta+Enter")
        page.wait_for_selector("#you-dialog", state="hidden")
        assert stored(page)["fit"]["exclude"] == ["quantum", "tennis"]
        page.locator('[data-key="fit-reset"]').focus()
        press(page, "Enter")
        assert "fit" not in (stored(page) or {})
        assert "back to fit.toml" in msg(page)
    finally:
        run.context.close()


def test_story_bank_keeps_only_your_text(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_you(page)
        page.locator('[data-key="story-new"]').focus()
        press(page, "Enter")
        page.wait_for_selector("#you-dialog:not([hidden])")
        page.fill("#you-name", "Robotics club")
        page.fill("#you-text", "I led a team of six.\n<img src=x onerror=alert(1)>")
        press(page, "ControlOrMeta+Enter")
        page.wait_for_selector("#you-dialog", state="hidden")
        saved = stored(page)["stories"]
        assert len(saved) == 1
        assert saved[0]["text"] == "I led a team of six.\n<img src=x onerror=alert(1)>"
        assert saved[0]["id"].startswith("story:")
        assert page.locator("#panel-you img").count() == 0
        assert "Robotics club" in you(page)
        page.locator('[data-act="story"]').focus()
        press(page, "c")
        assert page.evaluate("window.__copied")[0].startswith("I led a team")
        press(page, "Enter")
        page.wait_for_selector("#you-dialog:not([hidden])")
        page.fill("#you-text", "Edited.")
        press(page, "ControlOrMeta+Enter")
        assert stored(page)["stories"][0]["text"] == "Edited."
        page.locator('[data-act="story"]').focus()
        press(page, "Enter")
        page.click("#you-delete")
        assert "stories" not in stored(page)
        press(page, "ControlOrMeta+z")
        assert len(stored(page)["stories"]) == 1
        assert not run.errors and not run.dialogs
    finally:
        run.context.close()


def test_empty_story_and_escape_keeps_a_draft(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_you(page)
        page.locator('[data-key="story-new"]').focus()
        press(page, "Enter")
        page.fill("#you-text", "half written")
        press(page, "ControlOrMeta+Enter")
        assert "title" in page.locator("#you-error").text_content()
        press(page, "Escape")
        page.wait_for_selector("#you-dialog", state="hidden")
        assert "Draft kept" in msg(page)
        press(page, "Enter")
        assert page.input_value("#you-text") == "half written"
    finally:
        run.context.close()


def test_keys_on_you_do_not_act_on_lists(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_you(page)
        press(page, "x", "d", "s", "p")
        assert not (stored(page) or {}).get("items")
        # P11: your materials lead the page, the suggestions follow
        press(page, "j")
        assert page.evaluate("document.activeElement.closest('.st-sec').id") == "y-suggest"
        press(page, "k")
        assert page.evaluate("document.activeElement.closest('.st-sec').id") == "y-materials"
    finally:
        run.context.close()


def test_state_key_is_what_the_server_accepts(site: Path) -> None:
    from atelier.server import validate_state

    fit = payload(site)["fit"]
    state = {
        "version": 2,
        "items": {},
        "manual": [],
        "fit": {"interests": fit["interests"], "exclude": fit["exclusions"]},
        "stories": [
            {"id": "story:a", "title": "t", "text": "x\ny", "added": "2026-12-19T10:00:00.000Z"}
        ],
    }
    assert validate_state(state) == state
