"""The lead of a lab in a row is a surname that fits, never "Jr." (``fitName`` in site/research.js).
Headless Chromium runs the function by itself; every name is invented."""

import re
from pathlib import Path

import pytest
from v6_helpers import launch

pytestmark = pytest.mark.browser
SOURCE = Path(__file__).resolve().parents[1] / "site" / "research.js"


def test_the_surname_of_somebody_named_junior_is_their_surname() -> None:
    found = re.search(
        r"  function fitName\(.*?\n  \}\n", SOURCE.read_text(encoding="utf-8"), re.DOTALL
    )
    assert found is not None
    names = [
        ["Aurelius B. Quillmarsh Jr.", 12],
        ["Aurelius B. Quillmarsh, III", 12],
        ["Aurelius B. Quillmarsh Jr.", 40],
        ["Azra Quill", 5],
        ["Azra Quill", 3],
    ]
    for browser in launch():
        page = browser.new_page()
        got = page.evaluate(
            f"(names) => {{ {found.group()} return names.map(([n, room]) => fitName(n, room)); }}",
            names,
        )
    assert got == ["Quillmarsh", "Quillmarsh", "Aurelius B. Quillmarsh Jr.", "Quill", ""]
