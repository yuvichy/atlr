"""Your marks follow a program to its new id, with one meaning for the page, the calendar and the
native reminders (docs/architecture.md, "Marks under old ids"). The table of cases is
``tests/fixtures/mark_cases.json``: here it runs through ``atelier.marks`` and the real page, and
app/macos/tests/logic_tests.swift runs it through the app's own code."""

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import write_demo2

from atelier.marks import combine, current_marks
from atelier.server import AtelierServer, TrackingStore, make_server
from atelier.site import data_js

CASES: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "mark_cases.json").read_text(encoding="utf-8")
)["cases"]
V2_KEY = "atelier.status.v2"

every_case = pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])


def _state(case: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"version": 2, "items": case["marks"], "manual": []}
    return {**out, "statuses": case["statuses"]} if "statuses" in case else out


# ---- Python: the calendar -----------------------------------------------------------------------


@every_case
def test_the_calendar_reads_marks_so(case: dict[str, Any]) -> None:
    before = json.dumps(case["marks"])
    assert current_marks(case["items"], _state(case)) == case["want"]
    assert json.dumps(case["marks"]) == before  # nothing of yours is changed


def test_no_state_no_items_and_odd_shapes_are_fine() -> None:
    assert current_marks([], None) == {}
    assert current_marks([{"id": "a"}], {}) == {}
    odd = [{"title": "no id"}, {"id": "a", "former_ids": [5, "old"], "merged_ids": None}]
    state = {"items": {"old": {"star": True}, "junk": "junk"}}
    assert current_marks(odd, state) == {"a": {"star": True}}


def test_a_person_folded_on_the_page_alone_keeps_the_marks_in_one_place() -> None:
    """The page folds two rows of one professor by itself, which data.json does not say: a record
    that came from the folded row stays with the person."""
    people = [{"id": "kim", "type": "lab"}, {"id": "kim-2", "type": "lab"}]
    marks = {"kim": {"level": "emailed", "moved_from": ["kim-2"]}}
    assert current_marks(people, {"items": marks}) == marks


def test_a_rating_of_before_v9_goes_with_its_reason() -> None:
    assert combine({"star": True}, {"mine": 2, "mine_at": "2026-12-01"}) == {
        "star": True,
        "mine": 2,
        "mine_at": "2026-12-01",
    }
    assert combine({"mine": 0}, {"mine": 2, "mine_at": "2026-12-01"}) == {"mine": 0}


# ---- JavaScript: the page -----------------------------------------------------------------------

playwright_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True, chromium_sandbox=True)
        except playwright_api.Error as exc:  # pragma: no cover - depends on the environment
            pytest.skip(f"Chromium unavailable (run `uv run playwright install chromium`): {exc}")
        try:
            yield b
        finally:
            b.close()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[AtelierServer]:
    write_demo2(tmp_path / "site")
    store = TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")
    srv = make_server(tmp_path / "site", store, port=0)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


@pytest.mark.browser
@every_case
def test_the_page_reads_marks_so(browser: Any, server: AtelierServer, case: dict[str, Any]) -> None:
    site = server.site_dir
    payload = json.loads((site / "data.json").read_text(encoding="utf-8"))
    program = next(i for i in payload["items"] if i["type"] == "funding")
    clean = {**program, "former_ids": [], "merged_ids": []}
    payload["items"] = [{**clean, **item} for item in case["items"]]
    (site / "data.js").write_text(data_js(payload), encoding="utf-8")
    server.store.write(_state(case))
    page = browser.new_page()
    try:
        page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
        page.wait_for_function(f"() => localStorage.getItem({json.dumps(V2_KEY)}) !== null")
        kept = json.loads(page.evaluate(f"localStorage.getItem({json.dumps(V2_KEY)})"))
    finally:
        page.close()
    assert kept["items"] == case["want"]
