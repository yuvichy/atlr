"""A person cross-listed in two directories is one row after a full run (fake world)."""

import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from pipeline_world import AZRA_URL, TODAY, make_env, make_web, setup_root, site_data
from test_pipeline_contacts import AZRA_PAGE, BECKY_PAGE, BECKY_URL, World

from atelier import pipeline
from atelier.models import Contacts, Opportunity, OppType, Status, make_id, make_opportunity
from atelier.pipeline import PEOPLE_DEDUPE_UNIT, Paths, run_full
from atelier.state import load_state, save_state

PHYS_AZRA = "https://phys.example.edu/people/azra"
PHYS_PAGE = (
    '<html><body><div class="card"><a href="/people/azra">'
    '<span class="name">Azra Q. Example</span></a></div></body></html>'
)


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


def world() -> World:
    web = World(make_web().pages)
    web.pages[AZRA_URL] = (200, AZRA_PAGE)
    web.pages[BECKY_URL] = (200, BECKY_PAGE)
    web.pages["https://phys.example.edu/people/"] = (200, PHYS_PAGE)
    web.pages[PHYS_AZRA] = (200, AZRA_PAGE)  # the same email on both profile pages
    return web


def test_cross_listed_person_is_one_row_with_both_departments(paths: Paths) -> None:
    run_full(paths, make_env(web=world()))
    people = [i for i in site_data(paths)["items"] if i["title"].startswith("Azra")]
    assert len(people) == 1
    azra = people[0]
    assert set(azra["departments"]) == {"CS", "Physics"}
    other = make_id("Azra Q. Example", key_url=PHYS_AZRA)
    assert other in azra["merged_ids"] or other == azra["id"]
    assert (
        len(
            [
                i
                for i in load_state(paths.state, today=TODAY, warnings=[])
                if i.title.startswith("Azra")
            ]
        )
        == 1
    )
    report = json.loads(paths.people_dedupe.read_text())
    assert report["merged"] and report["merged"][0]["survivor"] == azra["id"]
    row = next(c for c in site_data(paths)["coverage"] if c["unit"] == PEOPLE_DEDUPE_UNIT)
    assert row["status"] == "ok" and row["people"] == 1


def test_no_row_and_empty_report_without_duplicates(paths: Paths) -> None:
    run_full(paths, make_env(web=World(make_web().pages)))
    assert json.loads(paths.people_dedupe.read_text()) == {
        "ambiguous": [],
        "date": TODAY.isoformat(),
        "merged": [],
        "version": 1,
    }
    assert PEOPLE_DEDUPE_UNIT not in {c["unit"] for c in site_data(paths)["coverage"]}


def test_a_crashing_dedupe_is_isolated(paths: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "dedupe_people", boom)
    monkeypatch.setattr(pipeline, "save_report", boom)
    run_full(paths, make_env(web=world()))
    data = site_data(paths)
    assert "People dedupe" in data["failed"] and "People dedupe report" in data["failed"]
    assert len([i for i in data["items"] if i["title"].startswith("Azra")]) == 2


def _run(paths: Paths, items: list[Opportunity]) -> pipeline._Run:
    run = pipeline._Run(
        paths=paths,
        env=make_env(web=world()),
        sources=[],
        profile=None,  # type: ignore[arg-type]
        ai=None,  # type: ignore[arg-type]
        fetcher=None,  # type: ignore[arg-type]
    )
    run.items = items
    return run


def _ann(pid: str, **kw: object) -> Opportunity:
    item = make_opportunity(
        id=pid,
        type=OppType.LAB,
        title="Ailsa Leung",
        today=TODAY,
        source_urls=("https://pme.example.edu/ann",),
        contact_url="https://pme.example.edu/ann",
    )
    return replace(item, in_directory=True, **kw)  # type: ignore[arg-type]


def test_a_merge_contradicted_by_contacts_is_split_again(paths: Paths) -> None:
    a, b = _ann("a", contact_email="al@uchicago.edu"), _ann("b", contact_email="al@uchicago.edu")
    run = _run(paths, [a, b])
    pipeline._dedupe_people(run, [])
    assert [i.id for i in run.items] == ["a"]
    # the contacts step then reads a different address from the survivor's page
    run.items = [replace(run.items[0], contacts=Contacts(email="ailsa@elsewhere.edu"))]
    pipeline._dedupe_people(run, [], last=True)
    assert [i.id for i in run.items] == ["a", "b"]
    assert run.items[0].contacts is not None
    assert json.loads(paths.people_dedupe.read_text())["merged"] == []
    assert PEOPLE_DEDUPE_UNIT in {c.unit for c in run.coverage}  # the pair is reported
    # the pass after carry-over never redoes a merge the contacts step undid
    items = pipeline._dedupe_carried(run, run.items, [])
    assert [i.id for i in items] == ["a", "b"]
    assert [c.unit for c in run.coverage].count(PEOPLE_DEDUPE_UNIT) == 1


def test_a_rekeyed_survivor_keeps_its_id_through_former_ids(paths: Paths) -> None:
    a, b = _ann("a", contact_email="al@uchicago.edu"), _ann("b", contact_email="al@uchicago.edu")
    last_run = replace(b, id="new-b", former_ids=("b",))
    run = _run(paths, [a, b])
    pipeline._dedupe_people(run, [last_run])
    assert [i.id for i in run.items] == ["b"]


def test_a_carried_openalex_copy_folds_into_the_directory_record(paths: Paths) -> None:
    """Regression: dedupe ran before carry-over, so when this run's OpenAlex step failed
    (HTTP 429), last run's OpenAlex copy of a directory person was carried in after the
    dedupe and became a second row (a fake "2 professors" lab on the site). The copy shares
    the person's own lab site; after the run there is one row: the directory record read this
    run survives (its fresh data wins) and lists the copy's id in ``merged_ids`` (stars saved
    under it follow)."""
    copy = replace(
        make_opportunity(
            id="oa-azra",
            type=OppType.LAB,
            title="Azra Q. Example",
            today=TODAY,
            source_urls=("https://openalex.org/A9",),
            sources=("OpenAlex: quantum computing",),
            origin="openalex",
        ),
        faculty_check="listed",
        faculty_status="unverified",
        contacts=Contacts(lab_url="https://azra-lab.example.org/"),
        last_checked=TODAY - timedelta(days=7),  # read last run
    )
    save_state(paths.state, [copy])
    web = world()
    web.pages["https://api.openalex.org/works"] = (429, "slow down")
    run_full(paths, make_env(web=web))
    data = site_data(paths)
    assert "OpenAlex: quantum computing" in data["failed"]
    people = [i for i in data["items"] if i["title"].startswith("Azra")]
    assert len(people) == 1
    azra = people[0]
    assert azra["id"] != "oa-azra" and "oa-azra" in azra["merged_ids"]
    assert azra["faculty_status"] != "unverified"
    assert "CS" in azra["departments"] and azra["in_directory"]
    state = [
        i for i in load_state(paths.state, today=TODAY, warnings=[]) if i.title.startswith("Azra")
    ]
    assert [i.id for i in state] == [azra["id"]]
    report = json.loads(paths.people_dedupe.read_text())
    assert any("oa-azra" in m["ids"] for m in report["merged"])
    rows = [c for c in data["coverage"] if c["unit"] == PEOPLE_DEDUPE_UNIT]
    assert len(rows) == 1 and rows[0]["people"] >= 1


def test_the_fold_reads_the_users_dismissed_ids(paths: Paths) -> None:
    """A copy dismissed under its own id (it also has an unrelated former id) never hides the
    person: the pass after carry-over knows which ids the user dismissed."""
    a = _ann("a", contact_email="al@uchicago.edu")
    b = _ann("b", contact_email="al@uchicago.edu", former_ids=("b-old",), status=Status.DISMISSED)
    run = _run(paths, [a, b])
    previous = [a, replace(b, former_ids=())]
    assert pipeline._dedupe_carried(run, [a, b], previous)[0].status is Status.DISMISSED
    run.dismissed = {"b"}
    items = pipeline._dedupe_carried(run, [a, b], previous)
    assert [(i.id, i.status) for i in items] == [("a", Status.ACTIVE)]
