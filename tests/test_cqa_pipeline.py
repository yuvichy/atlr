"""Combined QA (DESIGN 50): a light refresh folds people records of one person too.

The People list showed one person twice (an Applied Math row and a Data Science Institute row)
although the current dedupe folds them: the people came from the last full run, made before a
dedupe fix, and a light refresh reused them as they were. Invented people only."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from pipeline_world import make_env, setup_root, site_data

from atelier.models import Opportunity, OppType, make_opportunity
from atelier.pipeline import Paths, run_full, run_light
from atelier.state import load_state, save_state


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


def twin(dept: str, url: str) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB,
        title="Quillon Fakeworth",
        today=date(2026, 12, 1),
        source_urls=(url,),
        contact_url=url,
        contact_email="qfakeworth@uchicago.edu",
        sources=(dept,),
        origin="directory",
    )
    return replace(item, departments=(dept,), in_directory=True)


def test_a_light_refresh_folds_two_records_of_one_person(paths: Paths) -> None:
    run_full(paths, make_env())
    state = load_state(paths.state, today=date(2026, 12, 17), warnings=[])
    a = twin("Fake Applied Mathematics", "https://fakemath.uchicago.edu/people/quillon")
    b = twin("Fake Data Institute", "https://fakedata.uchicago.edu/people/quillon")
    save_state(paths.state, [*state, a, b])
    run_light(paths, make_env())
    titles = [i["title"] for i in site_data(paths)["items"]]
    assert titles.count("Quillon Fakeworth") == 1


def loner(dept: str, url: str) -> Opportunity:
    """A common name with nothing shared but the name: the dedupe keeps the two apart."""
    item = make_opportunity(
        type=OppType.LAB,
        title="Jun Park",
        today=date(2026, 12, 1),
        source_urls=(url,),
        contact_url=url,
        sources=(dept,),
        origin="directory",
    )
    return replace(item, departments=(dept,), in_directory=True)


def _said(paths: Paths, a: Opportunity, b: Opportunity) -> None:
    paths.tracking.parent.mkdir(parents=True, exist_ok=True)
    paths.tracking.write_text(
        json.dumps({"version": 2, "items": {a.id: {"same": [b.id], "star": True}}}),
        encoding="utf-8",
    )


def test_two_rows_you_said_are_one_person_fold_at_the_next_refresh(paths: Paths) -> None:
    """Re-QA (DESIGN 50): one professor stayed two People rows, a star on one; the dedupe can
    never prove a common name is one person, People's = says so, and the next refresh (light or
    full: the same ``together``) folds them, the other id among the survivor's merged ids."""
    run_full(paths, make_env())
    state = load_state(paths.state, today=date(2026, 12, 17), warnings=[])
    a = loner("Fake Computer Science", "https://fakecs.uchicago.edu/people/jun-park")
    b = loner("Fake Collegium", "https://fakecollegium.uchicago.edu/people/jun-park")
    save_state(paths.state, [*state, a, b])
    run_light(paths, make_env())
    rows = [i for i in site_data(paths)["items"] if i["title"] == "Jun Park"]
    assert len(rows) == 2
    # re-QA 2: each row names the other as a row = can join (the dedupe's own reading)
    assert {(r["id"], n["id"], n["apart"]) for r in rows for n in r["namesakes"]} == {
        (a.id, b.id, None),
        (b.id, a.id, None),
    }
    items = site_data(paths)["items"]
    assert all(("namesakes" in i) == (i["type"] == "lab") for i in items)
    _said(paths, a, b)
    run_light(paths, make_env())
    rows = [i for i in site_data(paths)["items"] if i["title"] == "Jun Park"]
    assert len(rows) == 1 and rows[0]["namesakes"] == []
    assert {a.id, b.id} <= {rows[0]["id"], *rows[0].get("merged_ids", [])}
