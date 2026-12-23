"""The directory in every build of the site, and ``atlr directory import`` (invented people)."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import TODAY, make_env, setup_root, site_data
from test_cli import Recorder, atelier
from test_directory import lab, record, who
from test_directory_import import lab as part_lab
from test_directory_import import person as part_person

from atelier import directory, pipeline
from atelier.directory_import import FIXES
from atelier.pipeline import Paths, regenerate_site, run_import_directory, run_lock
from atelier.research_contract import problems
from atelier.state import save_state

FAILED = "Research directory"


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    made = setup_root(tmp_path / "root")
    made.directory.parent.mkdir(exist_ok=True)
    made.state.parent.mkdir(parents=True, exist_ok=True)
    save_state(made.state, [who("Wren Halloway"), record("Lantern Lab")])
    return made


def build(paths: Paths, *items: Any) -> dict[str, Any]:
    env = make_env()
    regenerate_site(paths, list(items), [], today=TODAY, now=env.now)
    return site_data(paths)


def write(paths: Paths, *labs: Any) -> None:
    raw = {"schema": 1, "coverage": None, "labs": list(labs), "people": []}
    paths.directory.write_text(json.dumps(raw))


def test_the_private_files_stay_beside_the_other_private_files(tmp_path: Path) -> None:
    paths = Paths.under(tmp_path)
    assert paths.directory == tmp_path / "private-data" / "directory.json"
    assert paths.lab_ids == tmp_path / "data" / "labs.json"


def test_D001_every_build_lists_labs_and_no_lab_as_a_person(paths: Paths) -> None:
    items = [who("Wren Halloway"), record("Lantern Lab")]
    write(paths, lab("Lantern Lab", "Wren Halloway"))
    data = build(paths, *items)
    assert problems(data) == [] and FAILED not in data["failed"]
    assert [i["title"] for i in data["items"] if i["type"] == "lab"] == ["Wren Halloway"]
    (was,) = data["labs"]
    # a new name: the page still finds what you saved under the old id
    write(paths, lab("Lantern Light Lab", "Wren Halloway", url="https://lanternlab.example.org/"))
    (now,) = build(paths, *items)["labs"]
    assert now["id"] != was["id"] and now["former_ids"] == [was["id"]]


def test_short_lines_reach_the_page_by_any_build_without_an_import(paths: Paths) -> None:
    """Item 28: the light refresh rewrites the site by the same step as here."""
    items = [who("Wren Halloway"), record("Lantern Lab")]
    write(paths, lab("Lantern Lab", "Wren Halloway"))
    (was,) = build(paths, *items)["labs"]
    file = paths.directory.with_name(directory.LINES_NAME)
    file.write_text(json.dumps({"lines": {was["id"]: "Lamps that answer"}}))
    data = build(paths, *items)
    assert [x["line"] for x in data["labs"]] == ["Lamps that answer"] and problems(data) == []
    file.write_text("{")
    data = build(paths, *items)
    assert [x["line"] for x in data["labs"]] == [None] and FAILED not in data["failed"]


def test_a_mark_on_a_lab_is_no_lost_record(paths: Paths) -> None:
    write(paths, lab("Lantern Lab", "Wren Halloway"))
    (one,) = build(paths, who("Wren Halloway"))["labs"]
    paths.tracking.parent.mkdir(exist_ok=True)
    saved = {one["id"]: {"star": True}, "0123456789abcdef": {"star": True}}
    paths.tracking.write_text(json.dumps({"version": 2, "items": saved, "manual": []}))
    orphans = build(paths, who("Wren Halloway"))["orphans"]
    assert set(orphans) == {"0123456789abcdef"}


def test_a_directory_that_cannot_be_used_is_a_failed_step(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(paths, lab("Lantern Lab", "Wren Halloway"))
    build(paths, who("Wren Halloway"))
    kept = paths.lab_ids.read_text()
    twice = lab("Lantern Lab", "Wren Halloway")
    write(paths, twice, twice | {"url": "https://other.example.org/"})
    data = build(paths, who("Wren Halloway"))
    assert FAILED in data["failed"] and data["labs"] == []
    assert any("two labs have one id" in w for w in data["warnings"])
    assert paths.lab_ids.read_text() == kept  # the ids are not forgotten

    def broken(*_a: Any, **_k: Any) -> Any:
        raise directory.DirectoryError("nothing works")

    monkeypatch.setattr(directory, "research", broken)
    data = build(paths, who("Wren Halloway"))
    assert FAILED in data["failed"] and "labs" not in data


def test_a_broken_field_list_is_a_failed_step(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> Any:
        raise ValueError("fields.toml: a field id is used twice")

    monkeypatch.setattr(pipeline, "load_fields", broken)
    data = build(paths, who("Wren Halloway"))
    assert FAILED in data["failed"] and "labs" not in data


# ---- the command -------------------------------------------------------------------------------


@pytest.fixture
def survey(tmp_path: Path) -> Path:
    folder = tmp_path / "survey"
    folder.mkdir()
    part = {
        "generated": "2026-12-20",
        "labs": [part_lab("Lantern Lab", "Wren Halloway"), part_lab("Sea Radio")],
        "people": [part_person("Wren Halloway")],
    }
    (folder / "cs.json").write_text(json.dumps(part))
    return folder


def test_the_import_writes_the_private_file_and_the_site(
    paths: Paths, survey: Path, tmp_path: Path, rec: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    root = paths.sources.parent
    art = tmp_path / "art.json"
    art.write_text(json.dumps([{"name": "Wren Halloway", "medium": ["light"]}]))
    assert atelier(rec, tmp_path, root, "directory", "import", str(survey), "--art", str(art)) == 0
    said = capsys.readouterr().out
    assert "2 lab rows and 1 people read: 1 labs, 1 people" in said and "site written" in said
    data = site_data(paths)
    assert problems(data) == [] and [x["short"] for x in data["labs"]] == ["Lantern Lab"]
    (wren,) = [i for i in data["items"] if i["title"] == "Wren Halloway"]
    assert wren["art_profile"]["medium"] == ["light"] and wren["field_source"] == "directory"
    assert not paths.directory.with_suffix(".new").exists()


@pytest.fixture
def rec() -> Recorder:
    return Recorder()


def test_an_import_that_cannot_be_used_leaves_the_old_file(
    paths: Paths, survey: Path, tmp_path: Path
) -> None:
    write(paths)
    before = paths.directory.read_text()
    fix = '[[lab]]\nname = "Sea Lab"\nrename = "Lantern Lab"\n'
    paths.directory.with_name(FIXES).write_text(fix)
    part = json.loads((survey / "cs.json").read_text())
    part["labs"].append(part_lab("Sea Lab", "Wren Halloway"))
    (survey / "cs.json").write_text(json.dumps(part))
    with pytest.raises(ValueError, match="two labs have one id"):
        run_import_directory(paths, make_env(), survey, [])
    assert paths.directory.read_text() == before
    assert not paths.directory.with_suffix(".new").exists()
    with pytest.raises(ValueError, match=r"no \.json files"):
        run_import_directory(paths, make_env(), tmp_path / "empty", [])


def test_the_command_says_why_it_did_nothing(
    paths: Paths,
    survey: Path,
    tmp_path: Path,
    rec: Recorder,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = paths.sources.parent

    def fails(where: Path) -> str:
        assert atelier(rec, tmp_path, root, "directory", "import", str(where)) != 0
        return capsys.readouterr().err

    assert "no .json files" in fails(tmp_path / "empty")
    with run_lock(paths.lock, holder="run"):
        assert "skipped" in fails(survey)
    paths.state.unlink()
    assert "no results yet" in fails(survey)
    monkeypatch.setattr("atelier.cli._git_ignores", lambda *_: False)
    assert "private and not ignored by git" in fails(survey)


def test_a_lab_record_keeps_its_star_through_a_build(paths: Paths) -> None:
    """The old id of the record leads to the professor, so what you saved on it is theirs."""
    write(paths, lab("Lantern Lab", "Wren Halloway"))
    old = replace(record("Lantern Lab"), id="oldlab")
    (person,) = [i for i in build(paths, who("Wren Halloway"), old)["items"] if i["type"] == "lab"]
    assert person["merged_ids"] == ["oldlab"]


# ---- who is looked up first --------------------------------------------------------------------


def test_the_leaders_the_directory_names_are_looked_up_as_lab_leaders(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``labs.toml`` names a few leaders; the labs of the last build name them all (DESIGN 54, 59)."""
    write(paths, lab("Lantern Lab", "Wren Halloway"))
    items = [who("Wren Halloway"), who("Odile Marchetti")]
    build(paths, *items)
    (one,) = json.loads(paths.lab_ids.read_text())["labs"]
    asked: list[set[str]] = []

    def order(rows: Any, *, marked: Any, fits: Any, leaders: Any) -> Any:
        asked.append(set(leaders))
        return list(rows)

    monkeypatch.setattr(pipeline.person_facts, "lookup_order", order)
    pipeline._look_up_facts(paths, make_env(), items, [], [], budget=0)
    assert asked == [set(one["leaders"])] and one["leaders"]


def test_an_import_never_leaves_less(paths: Paths, survey: Path) -> None:
    """QA of 2026-12-22: a survey in other words gave no labs, and the full directory was replaced."""
    write(paths, *(lab(f"Tide {n} Lab") for n in range(5)))
    kept = paths.directory.read_text()
    env = make_env()
    with pytest.raises(ValueError, match="the survey gives 1 labs and directory.json has 5"):
        run_import_directory(paths, env, survey, [])
    (survey / "cs.json").write_text(
        json.dumps({"labs": [], "people": [part_person("Anwen Quill")]})
    )
    with pytest.raises(ValueError, match="no lab was read"):
        run_import_directory(paths, env, survey, [])
    assert paths.directory.read_text() == kept


def test_one_file_can_be_the_whole_survey(paths: Paths, survey: Path) -> None:
    (survey / "other.json").write_text("not read")
    _, report, _ = run_import_directory(paths, make_env(), survey / "cs.json", [])
    assert report.labs_read == 2
