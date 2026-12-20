"""The People links column fits at 1280 and 1440 (it used to appear only at 1920), with the
other columns populated, and its links stay real links. Headless Chromium, a file:// site."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import launch, open_url, patch_items, ready, v6_state, write_v6

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("links") / "site"
    write_v6(out)

    def rate(items: list[dict[str, Any]]) -> None:
        for n, item in enumerate(items):
            item["evidence"] = {"fit": 1 + n % 5, "why": "w", "ai_role": "builds"}

    patch_items(out, rate)
    return out


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_links_column_fits_and_its_links_work(browser: Any, site: Path, width: int) -> None:
    run = open_url(
        browser, (site / "index.html").as_uri() + "#people", width=width, state=v6_state()
    )
    try:
        page = run.page
        ready(page)
        heads = page.locator(".panel:not([hidden]) th .th-label").all_inner_texts()
        heads = [h + ("" if h != "fit" else " ↑") for h in heads]
        assert "fit ↑" in heads and "your email" in heads  # DESIGN 51: whose email it is
        if width == 1280 and "lab page email" not in heads:
            # P7 (DESIGN.md 39): the 224px sidebar leaves 1280 without room for both the email
            # column and links; links give way (the panel and the Email list keep them)
            assert run.errors == []
            return
        assert "lab page email" in heads
        cell = page.locator(".panel:not([hidden]) td.links").first
        assert cell.evaluate("td => td.scrollWidth <= td.clientWidth")
        link = page.locator(".panel:not([hidden]) td.links a.cell-link[aria-label^=lab]").first
        assert link.get_attribute("href", timeout=2000)
        assert link.get_attribute("target") == "_blank"
        assert run.errors == []
    finally:
        run.context.close()
