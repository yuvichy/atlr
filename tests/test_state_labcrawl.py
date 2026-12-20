"""Reading and writing a lab crawl in the state file."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.models import LabCrawl, OppType, make_opportunity
from atelier.state import (
    lab_crawl_from_json,
    lab_crawl_to_json,
    load_state,
    save_state,
)

TODAY = date(2026, 12, 19)
CRAWL = LabCrawl(
    "https://lab.org/",
    TODAY,
    "ok",
    "has undergrads",
    "Undergraduates Ailsa Leung",
    "https://lab.org/people",
    2,
    1,
    7,
    3,
    ("https://lab.org/",),
    "Lab",
    "About",
    ("a",),
    ("flag",),
    "ai",
    "Smith Lab",
    "verified",
)


def test_round_trip_and_defaults() -> None:
    assert lab_crawl_from_json(lab_crawl_to_json(CRAWL)) == CRAWL
    assert lab_crawl_from_json(None) is None
    minimal = {
        "lab_url": "https://x.org",
        "checked": "2026-12-19",
        "status": "dead",
        "signal": "none found",
    }
    found = lab_crawl_from_json(minimal)
    assert found == LabCrawl("https://x.org", TODAY, "dead", "none found")


def test_pi_lab_check_round_trips() -> None:
    raw = lab_crawl_to_json(CRAWL) | {"lab_check": "pi_lab"}
    found = lab_crawl_from_json(raw)
    assert found is not None and found.lab_check == "pi_lab"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"signal": "maybe"}, ValueError),
        ({"status": "gone"}, ValueError),
        ({"lab_check": "great"}, ValueError),
        ({"members": "7"}, TypeError),
        ({"flags": "x"}, TypeError),
        ({"checked": "yesterday"}, ValueError),
        ({"source_url": "javascript:alert(1)"}, ValueError),
        ({"source_url": "data:text/html,<b>x"}, ValueError),
        ({"lab_url": "file:///etc/passwd"}, ValueError),
    ],
)
def test_malformed_crawls_raise(change: dict[str, object], error: type[Exception]) -> None:
    raw = lab_crawl_to_json(CRAWL) | change
    with pytest.raises(error):
        lab_crawl_from_json(raw)


def test_an_item_keeps_its_crawl_through_the_state_file(tmp_path: Path) -> None:
    item = make_opportunity(type=OppType.LAB, title="Ailsa", today=TODAY)
    path = tmp_path / "state.json"
    save_state(path, [replace(item, lab_crawl=CRAWL)])
    [loaded] = load_state(path, today=TODAY, warnings=[])
    assert loaded.lab_crawl == CRAWL


def test_the_export_says_whether_the_evidence_is_a_quote_or_a_summary() -> None:
    assert lab_crawl_to_json(CRAWL)["evidence_kind"] == "quote"
    built = replace(CRAWL, evidence="Listed under “Undergraduates”: Ailsa Leung")
    raw = lab_crawl_to_json(built)
    assert raw["evidence_kind"] == "summary"
    assert lab_crawl_from_json(raw) == built
    assert replace(CRAWL, evidence=None).evidence_kind == "quote"
