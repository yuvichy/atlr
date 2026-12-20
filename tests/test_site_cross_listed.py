"""A person in several departments: the People row lists them (shortened), and the
detail panel lists every one (headless Chromium on the static site)."""

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import Loaded, launch, open_url, ready, v6_items, write

pytestmark = pytest.mark.browser

WHO = "Madoc Okafor"
DEPTS = ("Physics", "Astronomy and Astrophysics", "Kavli Institute for Cosmological Physics")


@pytest.fixture(scope="module")
def browser() -> Any:
    yield from launch()


def test_row_shows_first_department_and_count_detail_lists_all(
    browser: Any, tmp_path: Path
) -> None:
    """DESIGN 51: whole units, as many as the column holds, then how many more; the cell's name
    and the panel have them all, and at 1920 the cell does too."""
    items = [replace(i, departments=DEPTS) if i.title == WHO else i for i in v6_items()]
    index = write(tmp_path / "site", items)
    loaded: Loaded = open_url(browser, index.as_uri())
    try:
        ready(loaded.page)
        row = loaded.page.locator("#panel-people tbody tr[data-nav]", has_text=WHO)
        cell = row.locator("td.dept")
        assert re.fullmatch(r"Physics(, Astrophysics)? \+[12]", cell.inner_text())
        assert cell.get_attribute("aria-label") == "Physics, Astrophysics, Kavli Cosmology"
        row.locator("td.name").click()
        detail = loaded.page.locator("#detail").inner_text()
        assert " · ".join(DEPTS) in detail
        loaded.page.keyboard.press("Escape")
        loaded.page.set_viewport_size({"width": 1920, "height": 900})
        loaded.page.wait_for_function(
            "() => [...document.querySelectorAll('#panel-people td.dept')]"
            ".some((c) => c.textContent === 'Physics, Astrophysics, Kavli Cosmology')"
        )
        other = loaded.page.locator("#panel-people tbody tr[data-nav] td.dept").all_inner_texts()
        assert other.count("Physics, Astrophysics, Kavli Cosmology") == 1 and "Psychology" in other
        assert loaded.errors == []
    finally:
        loaded.context.close()
