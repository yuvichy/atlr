"""Getting there in the pipeline, the CLI and the server wiring (invented data)."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import TODAY, make_env, setup_root, site_data
from test_cli import Recorder, atelier, hooks
from test_reach_import import reading

from atelier import site as site_module
from atelier.cli import main
from atelier.pipeline import Paths, regenerate_site, run_full
from atelier.reach import ReachConfig, annotate, load_rows
from atelier.reach_import import Gazetteer, import_row
from atelier.site import build_payload
from atelier.state import load_state


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


def reach_row(item_id: str, **kw: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": "demo-row",
        "item_id": item_id,
        "kind": "attend",
        "subtype": "conference",
        "format": "in_person",
        "sites": [{"name": "Springfield", "cc": "US", "lat": 39.8, "lon": -89.65}],
        "sites_all": False,
        "travel": "partial",
        "housing": "unknown",
        "days": 3,
        "duration": "3 days",
        "read": "read",
    }
    row.update(kw)
    return row


def program_id(paths: Paths) -> str:
    items = load_state(paths.state, today=TODAY, warnings=[])
    return next(i.id for i in items if i.type.value != "lab")


def test_the_demo_build_writes_no_reach_and_no_prompts(paths: Paths) -> None:
    run_full(paths, make_env(no_ai=True))
    data = site_data(paths)
    programs = [i for i in data["items"] if i["type"] != "lab"]
    assert programs and all("reach" not in i for i in data["items"])
    assert all(i["kind"]["verb"] in ("apply", "attend", "compete") for i in programs)
    assert all("date_role" in i for i in data["items"])
    assert "prompts" not in json.dumps(data)


def test_imported_rows_reach_the_site(paths: Paths) -> None:
    run_full(paths, make_env(no_ai=True))
    target = program_id(paths)
    paths.reach_rows.parent.mkdir(parents=True, exist_ok=True)
    paths.reach_rows.write_text(
        json.dumps(reach_row(target)) + "\n" + json.dumps(reach_row("nobody", id="lost")) + "\n"
    )
    items = load_state(paths.state, today=TODAY, warnings=[])
    regenerate_site(paths, items, [], today=TODAY, now=make_env().now)
    data = site_data(paths)
    got = next(i for i in data["items"] if i["id"] == target)
    assert got["kind"] == {"verb": "attend", "noun": "conference"}
    # no bases configured: a domestic place is a flight
    assert got["reach"]["word"] == "flight · part-paid" and got["reach"]["length_word"] == "3 d"
    assert any("1 reading rows match no program (lost)" in w for w in data["warnings"])


def test_a_broken_config_is_the_failed_step(paths: Paths) -> None:
    paths.reach_rows.parent.mkdir(parents=True, exist_ok=True)
    paths.reach_rows.write_text(json.dumps(reach_row("x")) + "\n")
    paths.reach_config.write_text("[reach]\norder = 'everything'\n")
    run_full(paths, make_env(no_ai=True))
    data = site_data(paths)
    assert "Getting there" in data["failed"]
    assert all("reach" not in i for i in data["items"])


def test_cli_reach_import(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rec = Recorder()
    root = tmp_path / "root"
    setup_root(root)
    src = tmp_path / "readings.json"
    src.write_text(json.dumps([reading()]))
    gaz = tmp_path / "gaz.json"
    gaz.write_text(json.dumps({"cities": [["Berkeley", "US", "CA", 37.87, -122.27, 120972]]}))
    assert atelier(rec, tmp_path, root, "reach", "import", str(src), "--gazetteer", str(gaz)) == 0
    out = capsys.readouterr().out
    assert "imported 1 readings" in out and "1 with a located place" in out
    rows = (root / "private-data" / "reach.jsonl").read_text().splitlines()
    assert json.loads(rows[0])["sites"][0]["name"] == "Berkeley"
    other = tmp_path / "other.jsonl"
    args = ["reach", "import", str(src), "--gazetteer", str(gaz), "--out", str(other)]
    assert atelier(rec, tmp_path, root, *args) == 0
    assert other.exists()


def test_cli_reach_import_reports_a_missing_gazetteer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "root"
    setup_root(root)
    src = tmp_path / "readings.json"
    src.write_text("[]")
    assert (
        main(["--root", str(root), "reach", "import", str(src)], hooks=hooks(Recorder(), tmp_path))
        == 1
    )
    assert "reach import: FileNotFoundError" in capsys.readouterr().err


def test_serve_reads_the_writing_folder(tmp_path: Path) -> None:
    rec = Recorder()
    root = tmp_path / "root"
    setup_root(root)
    assert main(["--root", str(root), "serve", "--port", "0"], hooks=hooks(rec, tmp_path)) == 0
    assert rec.served[0].writing_dir == root / "local" / "writing"


def test_cli_reach_import_refuses_a_path_git_would_commit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # the repo's own .gitignore keeps the readings out of every commit
    repo_root = Path(__file__).resolve().parent.parent
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "private-data/reach.jsonl"], cwd=repo_root, check=False
    )
    assert ignored.returncode == 0
    # a checkout that does not ignore the output is refused, and nothing is written
    rec = Recorder()
    root = tmp_path / "root"
    setup_root(root)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    src = tmp_path / "readings.json"
    src.write_text(json.dumps([reading()]))
    gaz = tmp_path / "gaz.json"
    gaz.write_text(json.dumps({"cities": [["Berkeley", "US", "CA", 37.87, -122.27, 120972]]}))
    args = ["reach", "import", str(src), "--gazetteer", str(gaz)]
    assert atelier(rec, tmp_path, root, *args) == 1
    assert "not ignored by git" in capsys.readouterr().err
    assert not (root / "private-data").exists()
    # once ignored, the import writes
    (root / ".gitignore").write_text("private-data/\n")
    assert atelier(rec, tmp_path, root, *args) == 0
    assert (root / "private-data" / "reach.jsonl").exists()


def test_a_non_finite_days_never_breaks_the_site(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_full(paths, make_env(no_ai=True))
    target = program_id(paths)
    # Python's json reads NaN, Infinity and 1e999; a reading may carry any of them
    src = tmp_path / "readings.json"
    src.write_text(
        "["
        + ", ".join(
            json.dumps(reading(id=f"r{n}"))[:-1] + f', "duration_days": {bad}}}'
            for n, bad in enumerate(["NaN", "Infinity", "-Infinity", "1e999", "-3", "40000"])
        )
        + "]"
    )
    gaz = Gazetteer([])
    rows = [import_row(r, gaz, "2026-12-22") for r in json.loads(src.read_text())]
    assert [r["days"] for r in rows] == [None] * 6
    # a rows file written by hand (or an older import) is cleaned on load
    paths.reach_rows.parent.mkdir(parents=True, exist_ok=True)
    paths.reach_rows.write_text(
        json.dumps(reach_row(target, days=float("inf"), duration="")) + "\n"
    )
    assert load_rows(paths.reach_rows)[0]["days"] is None
    items = load_state(paths.state, today=TODAY, warnings=[])
    regenerate_site(paths, items, [], today=TODAY, now=make_env().now)
    got = next(i for i in site_data(paths)["items"] if i["id"] == target)
    assert got["reach"]["length_word"] == "–"
    # whatever still breaks the cells is the failed step "Getting there", not a failed build
    calls: list[object] = []

    def flaky(items: list[dict[str, Any]], rows: object, *rest: Any) -> None:
        calls.append(rows)
        if rows is not None:
            raise OverflowError("cannot convert float infinity to integer")
        annotate(items, rows, *rest)

    monkeypatch.setattr(site_module, "annotate", flaky)
    payload = build_payload(
        items,
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=make_env().now,
        reach=([reach_row(target)], ReachConfig()),
    )
    assert calls[1] is None and payload["failed"] == ["Getting there"]
    assert any(w.startswith("Getting there failed: OverflowError") for w in payload["warnings"])
    assert all("reach" not in i and "kind" in i for i in payload["items"])
