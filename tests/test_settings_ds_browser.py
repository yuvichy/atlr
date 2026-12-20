"""Settings > "Interest areas & weights" (docs/design/site-v6-DESIGN.md, entries 140+).

The weights are saved to a JSON file under local/, which the pipeline reads and git never sees, and
the next refresh rates people again.

Headless Chromium, sandbox on; the real local server with its own local/ directory per test.
"""

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from site_fixtures import PROGRAM_EXTRAS, extras_for, inject
from test_design_system_browser import Opened
from v6_helpers import launch, v6_items, write

from atelier.me.areas import FILE_NAME
from atelier.models import Coverage
from atelier.server import TrackingStore, make_server

INTERESTS = ["Robotics", "Vision", "Machine learning"]

pytestmark = pytest.mark.browser


class Served(NamedTuple):
    url: str
    file: Path


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    site = tmp_path_factory.mktemp("settings-site") / "site"
    fit = {
        "interests": [
            {"id": n.lower().replace(" ", "-"), "name": n, "topics": [n.lower()]} for n in INTERESTS
        ],
        "exclusions": [],
    }
    write(
        site,
        v6_items(),
        coverage=[Coverage("Physics", "https://physics.example.edu/people", "ok", 70, "")],
        fit=fit,
    )
    inject(site, extras_for(), PROGRAM_EXTRAS)
    return site


@pytest.fixture
def served(site: Path, tmp_path: Path) -> Iterator[Served]:
    local = tmp_path / "local"
    path = local / FILE_NAME
    srv = make_server(
        site,
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
        weights_path=path,
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield Served(f"http://127.0.0.1:{srv.server_address[1]}/", path)
    srv.shutdown()
    srv.server_close()
    thread.join(5)


@pytest.fixture
def open_settings(browser: Any, served: Served) -> Iterator[Any]:
    opened: list[Opened] = []

    def go(scheme: str = "light", width: int = 1440) -> Opened:
        o = Opened(browser, served.url, "settings", scheme, width)
        opened.append(o)
        o.page.wait_for_selector("#panel-settings tr[data-key^='area']")
        o.page.wait_for_timeout(700)  # late status and kit loads redraw the page once
        return o

    yield go
    for o in opened:
        o.close()


def area_rows(o: Opened) -> list[str]:
    return [
        str(k)
        for k in o.page.eval_on_selector_all(
            "#panel-settings tr[data-key^='area:']", "rows => rows.map(r => r.dataset.key)"
        )
    ]


def value_of(o: Opened, key: str) -> str:
    return o.page.locator(f"#panel-settings tr[data-key='{key}'] .stop").inner_text()


def saved(served: Served) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(served.file.read_text())
    return result


def wait_saved(o: Opened, served: Served) -> dict[str, Any]:
    o.page.wait_for_function("() => document.getElementById('msg').textContent.startsWith('Saved')")
    return saved(served)


def test_section_comes_first_with_the_note_and_seeds_from_smart_filters(
    open_settings: Any, served: Served
) -> None:
    o = open_settings()
    heads = o.page.locator("#panel-settings tr.grp .grp-name").all_inner_texts()
    assert heads[0] == "Interest areas & weights"
    assert "Re-rates on the next refresh" in o.page.locator("#panel-settings").inner_text()
    rows = area_rows(o)
    assert rows == [f"area:{n.lower()}" for n in INTERESTS]
    assert all(value_of(o, k) == "medium" for k in rows)
    assert not served.file.exists()  # nothing is written until you change something


def test_enter_cycles_the_weight_and_saves_it(open_settings: Any, served: Served) -> None:
    o = open_settings()
    first = area_rows(o)[0]
    o.page.focus(f"#panel-settings tr[data-key='{first}'] .stop")
    assert o.cursor() == first
    for word in ("high", "off", "low", "medium"):
        o.key("Enter")
        assert value_of(o, first) == word
    o.key("Enter")
    doc = wait_saved(o, served)
    assert doc["areas"][0]["weight"] == 1.0 and doc["updated"]
    assert [a["weight"] for a in doc["areas"][1:]] == [0.67] * (len(doc["areas"]) - 1)
    assert o.cursor() == first  # the cursor stays on the row you changed


def test_add_rename_and_remove_from_the_keyboard(open_settings: Any, served: Served) -> None:
    o = open_settings()
    before = area_rows(o)
    o.page.focus(f"#panel-settings tr[data-key='{before[0]}'] .stop")
    o.key("n")
    assert o.page.is_visible("#area-dialog")
    o.page.keyboard.type("Quantum biology")
    o.key("Tab")
    o.page.keyboard.type("spin and light")
    o.key("Enter")
    assert not o.page.is_visible("#area-dialog")
    assert o.cursor() == "area:quantum biology"
    assert area_rows(o) == [*before, "area:quantum biology"]
    doc = wait_saved(o, served)
    assert doc["areas"][-1] == {
        "name": "Quantum biology",
        "description": "spin and light",
        "weight": 0.67,
    }
    o.key("e")
    o.page.fill("#area-name", "Quantum life")
    o.key("Enter")
    assert o.cursor() == "area:quantum life"
    assert o.page.locator("#panel-settings tr[data-key='area:quantum life'] .dim").inner_text() == (
        "spin and light"
    )
    o.key("d")
    assert area_rows(o) == before
    assert o.cursor() == before[-1]  # the cursor lands on the neighbour
    o.page.wait_for_timeout(400)  # the queued saves finish in order
    doc = saved(served)
    assert [a["name"].lower() for a in doc["areas"]] == [k.removeprefix("area:") for k in before]


def test_dialog_checks_and_escape(open_settings: Any, served: Served) -> None:
    o = open_settings()
    existing = area_rows(o)[0]
    name = existing.removeprefix("area:")
    o.page.focus(f"#panel-settings tr[data-key='{existing}'] .stop")
    o.key("n")
    o.key("Enter")
    assert "name" in o.page.inner_text("#area-error")
    o.page.fill("#area-name", name.upper())
    o.key("Enter")
    assert "already" in o.page.inner_text("#area-error")
    o.key("Escape")
    assert not o.page.is_visible("#area-dialog")
    assert o.cursor() == existing
    assert not served.file.exists()


def test_not_interested_list_is_edited_and_saved(open_settings: Any, served: Served) -> None:
    o = open_settings()
    o.key(*["ArrowDown"] * (len(area_rows(o)) + 1))  # the cursor starts on the first area
    assert o.cursor() == "area-avoid"
    o.key("Enter")
    o.page.keyboard.type("marketing\nsales\nMarketing")
    o.key("Meta+Enter")
    assert value_of(o, "area-avoid") == "marketing, sales"
    assert wait_saved(o, served)["not_interested"] == ["marketing", "sales"]


def test_saved_file_wins_over_seeding_and_survives_reload(
    open_settings: Any, served: Served
) -> None:
    served.file.parent.mkdir(parents=True)
    served.file.write_text(
        json.dumps(
            {
                "areas": [
                    {"name": "Robotics", "description": "arms", "weight": 1},
                    {"name": "Vision", "weight": 0},
                ],
                "not_interested": ["finance"],
                "updated": "2026-12-19T12:00:00+00:00",
            }
        )
    )
    o = open_settings()
    assert area_rows(o) == ["area:robotics", "area:vision"]
    assert [value_of(o, k) for k in area_rows(o)] == ["high", "off"]
    assert value_of(o, "area-avoid") == "finance"


def test_arrow_keys_reach_every_row_and_the_sidebar(open_settings: Any) -> None:
    o = open_settings()
    first = area_rows(o)[0]
    o.page.focus(f"#panel-settings tr[data-key='{first}'] .stop")
    seen = [o.cursor()]
    for _ in range(len(area_rows(o)) + 3):
        o.key("ArrowDown")
        seen.append(o.cursor())
    assert seen[len(area_rows(o))] == "area-add" and seen[len(area_rows(o)) + 1] == "area-avoid"
    o.key("ArrowLeft")
    assert o.where() == "sidebar"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_dialog_and_rows_are_readable_in_both_schemes(open_settings: Any, scheme: str) -> None:
    o = open_settings(scheme)
    o.key("n")
    box = o.page.locator("#area-form").bounding_box()
    assert box is not None and box["width"] > 300
    weights = o.page.evaluate(
        """() => [...document.querySelectorAll('#panel-settings tr[data-key^="area:"] td')]
              .map(td => getComputedStyle(td).fontWeight)"""
    )
    assert set(weights) <= {"400"}  # bold only on titles
    o.key("Escape")
