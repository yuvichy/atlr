"""NIH RePORTER people in the full run: additive, labelled, never a reason to drop anything."""

import json
from dataclasses import replace
from pathlib import Path

import httpx
from pipeline_world import items_by_title, make_env, setup_root, site_data

from atelier.collectors.reporter import SOURCE
from atelier.pipeline import run_full

FIXTURE = (Path(__file__).parent / "fixtures" / "reporter_projects.json").read_text()


def _client(status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status)
        return httpx.Response(200, json=json.loads(FIXTURE))

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_reporter_people_are_added_and_labelled(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "root")
    env = replace(make_env(), reporter=_client())
    run_full(paths, env)
    items = items_by_title(paths)
    exemplar = items["Isidore Q. Exemplar"]
    assert exemplar["sources"] == [SOURCE]
    assert exemplar["departments"] == ["Nutrition"]
    coverage = {c["unit"]: c for c in site_data(paths)["coverage"]}
    assert coverage[SOURCE]["status"] == "ok"
    assert "Nutrition 1" in coverage[SOURCE]["note"]
    assert any(t != "Isidore Q. Exemplar" for t in items)  # the directories' people stay


def test_reporter_failure_is_one_failed_source(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "root")
    env = replace(make_env(), reporter=_client(503))
    run_full(paths, env)
    coverage = {c["unit"]: c for c in site_data(paths)["coverage"]}
    assert coverage[SOURCE]["status"] == "failed"
    assert "Isidore Q. Exemplar" not in items_by_title(paths)


def test_reporter_empty_answer_is_reported_empty(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "root")
    empty = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"meta": {"total": 0}, "results": []})
        )
    )
    run_full(paths, replace(make_env(), reporter=empty))
    coverage = {c["unit"]: c for c in site_data(paths)["coverage"]}
    assert coverage[SOURCE]["status"] == "empty"
