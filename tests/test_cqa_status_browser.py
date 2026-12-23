"""Combined QA (DESIGN 50) on Status, You, Settings, Coverage and New: the ? sheet names the
sections the pages have, Coverage has one home (Settings) and Esc goes back there, one set of
failure words, Esc that clears the fit filter keeps the cursor, Settings' values whole, New's
band uncut at 1440, and the two "not interested" lists point at each other.

Headless Chromium; invented people and programs (the v6 world with fit.example.toml).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_you_browser import ROOT, with_extras
from v6_helpers import Loaded, launch, open_url, press, ready, write

from atelier.fit import annotate, config_json, load_fit
from atelier.models import Coverage

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    config = load_fit(ROOT / "fit.example.toml")
    return write(
        tmp_path_factory.mktemp("cqa-status") / "site",
        annotate(with_extras(), config),
        fit=config_json(config),
        coverage=[Coverage("Physics", "https://physics.example.edu/people", "ok", 70, "")],
        failed=["Fake source one", "Fake source two"],
        warnings=["Fake warning"],
    )


def load(browser: Any, site: Path, hash_: str, width: int = 1440, scheme: str = "light") -> Loaded:
    run = open_url(browser, site.as_uri() + hash_, width=width, color_scheme=scheme)
    if hash_ == "#you":
        run.page.wait_for_selector("#panel-you .rail-label")
    else:
        ready(run.page)
    return run


def sheet_group(page: Any, name: str) -> str:
    text: str = page.evaluate(
        """(name) => Array.from(document.querySelectorAll('#help .help-grp'))
             .find((g) => g.querySelector('.help-h').textContent.trim() === name).textContent""",
        name,
    )
    return text


def test_the_sheet_names_the_sections_the_pages_have(browser: Any, site: Path) -> None:
    """The ? sheet said You's sections were "fit tiers, materials, suggestions, interests, story
    bank" and Status's "needs you, what I did, what is still weak"; the orphan fold and its d
    were not in it."""
    run = load(browser, site, "#you")
    page = run.page
    rail = [t.strip() for t in page.locator("#panel-you .rail-label").all_inner_texts()]
    you = sheet_group(page, "You")
    for label in rail:  # each section is named, on the Sections line or a line of its own
        assert label.lower() in you.lower(), (label, you)
    assert "fit tiers" not in you.lower()
    assert "You’s fit tiers" not in sheet_group(page, "Research")
    status = sheet_group(page, "Status")
    for label in ("needs you", "Data", "Add pages", "Old saved items", "d forgets"):
        assert label in status, (label, status)
    assert run.errors == []
    run.context.close()


def test_esc_from_coverage_goes_back_to_settings(browser: Any, site: Path) -> None:
    run = load(browser, site, "#settings")
    page = run.page
    page.locator('#panel-settings tr[data-key="coverage"] td.stop').click()
    press(page, "Enter")
    page.wait_for_function("() => document.body.dataset.tab === 'coverage'")
    # the sidebar stands on Settings, where the sheet files it
    assert page.evaluate("() => document.querySelector('#tabs .active').id") == "tab-settings"
    press(page, "Escape")
    page.wait_for_function("() => document.body.dataset.tab === 'settings'")
    assert (
        page.evaluate(
            "() => document.activeElement.closest('tr') && document.activeElement.closest('tr').dataset.key"
        )
        == "coverage"
    )
    assert run.errors == []
    run.context.close()


def test_one_set_of_failure_words(browser: Any, site: Path) -> None:
    """Coverage's band said "0 failed" over "Failed sources (12)"; Settings said "41 issues".
    D182: the failed sources are a group of the one table, so the arrows reach them."""
    run = load(browser, site, "#coverage")
    page = run.page
    band = page.inner_text(".tb-count")
    assert "2 failed · 1 warning" in band, band
    heads = page.locator("#panel-coverage tr.grp td").all_inner_texts()
    assert [" ".join(h.split()) for h in heads][:2] == ["Failed2", "Warnings1"], heads
    press(page, "Escape")
    page.wait_for_function("() => document.body.dataset.tab === 'settings'")
    cov = page.inner_text('#panel-settings tr[data-key="coverage"] td.value')
    assert cov == "2 failed · 1 warning", cov
    assert run.errors == []
    run.context.close()


def test_esc_that_clears_the_fit_filter_keeps_the_cursor(browser: Any, site: Path) -> None:
    run = load(browser, site, "#people")
    page = run.page
    page.click("#tier")
    page.locator('#menu .opt[data-value="3"]').click()
    page.locator("#panel-people tbody tr[data-nav] td.name").nth(1).click()
    key = page.evaluate("() => document.querySelector('#panel-people tr.sel').dataset.key")
    press(page, "Escape", "Escape")  # the click opened the details: Esc closes them first (D080)
    assert "Fit filter off" in page.inner_text("#msg")
    assert page.evaluate("() => document.activeElement.closest('#panel-people') !== null")
    assert page.evaluate("() => document.querySelector('#panel-people tr.sel').dataset.key") == key
    assert run.errors == []
    run.context.close()


def test_the_new_band_is_not_cut_at_1440(browser: Any, site: Path) -> None:
    run = load(browser, site, "#new", width=1440)
    page = run.page
    cut = page.evaluate(
        """() => Array.from(document.querySelectorAll('#lens-strip > *'))
              .filter((n) => n.textContent && n.scrollWidth > n.clientWidth + 1)
              .map((n) => n.className + ':' + n.textContent)"""
    )
    assert cut == []
    assert run.errors == []
    run.context.close()


@pytest.mark.parametrize("width", [1280, 1440])
def test_settings_not_interested_points_at_your_exclusions(
    browser: Any, site: Path, tmp_path: Path, width: int
) -> None:
    """Settings said "Not interested in · none" while You › Exclusions listed 9 terms: two
    lists with two jobs, and Settings now says which job it does and where the other is."""
    import threading

    from test_design_system_browser import Opened

    from atelier.me.areas import FILE_NAME
    from atelier.server import TrackingStore, make_server

    local = tmp_path / "local"
    srv = make_server(
        site.parent,
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
        weights_path=local / FILE_NAME,
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    o = Opened(browser, f"http://127.0.0.1:{srv.server_address[1]}/", "settings", "light", width)
    try:
        o.page.wait_for_selector('#panel-settings tr[data-key="area-avoid"]')
        avoid = o.page.inner_text('#panel-settings tr[data-key="area-avoid"]')
        assert "AI rating" in avoid and "You › Exclusions: " in avoid, avoid
        # the explanation row above wraps rather than being cut
        cut = o.page.evaluate(
            """() => Array.from(document.querySelectorAll('#panel-settings tr.wrap td, #panel-settings td.value'))
                  .filter((td) => td.scrollWidth > td.clientWidth + 1).map((td) => td.textContent)"""
        )
        assert cut == []
    finally:
        o.close()
        srv.shutdown()
        srv.server_close()
        thread.join(5)
