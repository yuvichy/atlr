"""Argonne and Fermilab staff inside the full run (fake world, no network)."""

import json
from pathlib import Path

import httpx
import pytest
from pipeline_world import Web, items_by_title, make_env, make_web, setup_root, site_data

from atelier import pipeline
from atelier.collectors.labstaff import ARGONNE, FERMILAB, staff_source
from atelier.pipeline import Paths, run_full

ANL = f"https://openalex.org/{ARGONNE.institution_id}"
UC = "https://openalex.org/I40347166"


def work(wid: str, day: str, authors: list[tuple[str, str, list[str]]]) -> dict[str, object]:
    return {
        "id": f"https://openalex.org/{wid}",
        "display_name": f"Paper {wid}",
        "publication_date": day,
        "authorships": [
            {
                "author": {"id": f"https://openalex.org/{aid}", "display_name": name},
                "institutions": [{"id": i} for i in insts],
            }
            for name, aid, insts in authors
        ],
    }


STAFF_WORKS = {
    "meta": {"next_cursor": None},
    "results": [
        work(
            "W11", "2026-06-01", [("Ailsa Leung", "A91", [ANL]), ("Azra Example", "A1", [ANL, UC])]
        ),
        work("W12", "2026-07-01", [("Ailsa Leung", "A91", [ANL]), ("Azra Example", "A1", [ANL])]),
    ],
}


class WithStaff(Web):
    status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/works" and ARGONNE.institution_id in str(request.url):
            self.requests.append(str(request.url))
            return httpx.Response(self.status, json=STAFF_WORKS)
        return super().__call__(request)


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


def test_staff_are_collected_merged_and_marked_elsewhere(paths: Paths) -> None:
    run_full(paths, make_env(WithStaff(make_web().pages)))
    items = items_by_title(paths)
    ann = items["Ailsa Leung"]
    assert ann["departments"] == ["Argonne"]
    assert ann["faculty_status"] == "elsewhere"
    assert ann["faculty_note"] == "primary appointment elsewhere: Argonne"
    assert ann["faculty_check"] is None
    data = site_data(paths)
    assert [i["title"] for i in data["items"]].count("Azra Example") == 1  # joint: merged
    assert "Argonne" in items["Azra Example"]["departments"]
    assert staff_source(FERMILAB) not in data["failed"]  # Fermilab answered (no staff)


def test_staff_failure_is_reported_and_isolated(paths: Paths) -> None:
    web = WithStaff(make_web().pages)
    web.status = 500
    run_full(paths, make_env(web))
    data = site_data(paths)
    assert staff_source(ARGONNE) in data["failed"]
    assert "Carol Author" in items_by_title(paths)


def test_rate_limit_skips_staff_without_a_request(paths: Paths) -> None:
    web = WithStaff(make_web().pages)
    web.pages["https://api.openalex.org/works"] = (429, "slow down")
    run_full(paths, make_env(web))
    data = site_data(paths)
    assert not any(ARGONNE.institution_id in r for r in web.requests)
    assert staff_source(ARGONNE) in data["failed"] and staff_source(FERMILAB) in data["failed"]
    assert any("lab staff: skipped after HTTP 429" in w for w in data["warnings"])


def test_staff_collector_crash_is_isolated(paths: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise ValueError("bad")

    monkeypatch.setattr(pipeline, "collect_lab_staff", boom)
    run_full(paths, make_env())
    data = json.loads((paths.site / "data.json").read_text())
    assert staff_source(ARGONNE) in data["failed"] and staff_source(FERMILAB) in data["failed"]
