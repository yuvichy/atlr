"""``atelier confirm``: the step, its cache file and its effect on the written site."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from pipeline_world import TODAY, FakeRunner, Web, make_env, setup_root, site_data

from atelier import cli, pipeline
from atelier.catalogue import entry_id
from atelier.cli import Hooks, main
from atelier.confirm import load_readings, save_readings
from atelier.models import DeadlineKind, OppType, PageReading, make_opportunity
from atelier.pipeline import Paths, run_confirm
from atelier.state import load_state, save_state

PAGE_URL = "https://prog.example.org/fellowship"
PAGE = (
    "<html><body><h1>Summer Fellowship</h1>"
    "<p>Application deadline: January 10, 2027.</p>"
    "<p>Open to first- and second-year students. Applicants must be US citizens.</p>"
    "</body></html>"
)


CATALOGUE = f"""
[[opportunity]]
id = "summer-fellowship"
ref = "test"
name = "Summer Fellowship"
organisation = "Example Org"
category = "fellowship"
kind = "position"
url = "{PAGE_URL}"
description = "A fellowship."
eligibility = "Students."
first_year = "unclear"
status = "open"
track = "stable"
verified = 2026-12-01
deadline = 2027-01-10
deadline_kind = "real"
"""


@pytest.fixture(autouse=True)
def public_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "safe_url", lambda _url, **_kw: True)


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    paths = setup_root(tmp_path / "root")
    thing = replace(
        make_opportunity(
            type=OppType.POSITION,
            title="Summer Fellowship",
            today=TODAY,
            source_urls=(PAGE_URL,),
            deadline=date(2027, 1, 10),
            deadline_kind=DeadlineKind.UNCONFIRMED,
            origin="catalogue",
            id=entry_id("summer-fellowship"),
        ),
        organisation="Example Org",
    )
    save_state(paths.state, [thing])
    paths.opportunities.write_text(CATALOGUE, encoding="utf-8")
    return paths


def served(paths: Paths) -> dict[str, dict[str, object]]:
    return {str(i["title"]): i for i in site_data(paths)["items"]}


def web() -> Web:
    return Web({PAGE_URL: (200, PAGE), "https://prog.example.org/robots.txt": (404, "")})


def test_confirm_writes_readings_and_the_site_shows_the_quote(paths: Paths) -> None:
    run_confirm(paths, make_env(web(), no_ai=True))
    readings = load_readings(paths.readings, today=TODAY, warnings=[])
    assert [r.deadline for r in readings.values()] == [date(2027, 1, 10)]
    shown = served(paths)["Summer Fellowship"]
    assert shown["deadline_kind"] == "real"
    assert shown["evidence_quote"] == "Application deadline: January 10, 2027."
    assert "1st–2nd years" in shown["restrictions"]
    assert "US citizens" in shown["restrictions"]
    reading = shown["reading"]
    assert isinstance(reading, dict)
    assert reading["first_year"] == "yes"
    # the saved state is untouched
    assert load_state(paths.state, today=TODAY, warnings=[])[0].deadline_kind is (
        DeadlineKind.UNCONFIRMED
    )


def test_a_second_run_keeps_young_readings_without_fetching(paths: Paths) -> None:
    run_confirm(paths, make_env(web(), no_ai=True))
    again = web()
    run_confirm(paths, make_env(again, no_ai=True))
    assert again.requests == []


def test_the_ai_settles_what_code_cannot(paths: Paths) -> None:
    page = PAGE.replace("Application deadline: January 10, 2027.", "Submit by the second Friday.")
    prompts: list[str] = []

    def runner(prompt: str, **_options: object) -> str:
        prompts.append(prompt)
        return json.dumps({"class_years": {"years": [3, 4], "quote": "Open to juniors."}})

    page = page.replace("Open to first- and second-year students.", "Open to juniors.")
    pages = Web({PAGE_URL: (200, page), "https://prog.example.org/robots.txt": (404, "")})
    env = make_env(pages)
    env.runner = runner
    run_confirm(paths, env)
    assert len(prompts) == 1
    readings = load_readings(paths.readings, today=TODAY, warnings=[])
    (reading,) = readings.values()
    assert reading.deadline is None
    assert reading.first_year == "no"


def test_a_corrupt_readings_file_does_not_stop_the_site(paths: Paths) -> None:
    paths.readings.write_text("not json")
    log: list[str] = []
    run_confirm(paths, make_env(web(), no_ai=True, log=log))
    assert any("moved to" in line for line in log)
    assert load_readings(paths.readings, today=TODAY, warnings=[])


def test_site_is_written_with_a_broken_readings_cache(paths: Paths) -> None:
    run_confirm(paths, make_env(web(), no_ai=True))
    paths.readings.write_text("{")
    pipeline.regenerate_site(
        paths,
        load_state(paths.state, today=TODAY, warnings=[]),
        [],
        today=TODAY,
        now=make_env().now,
    )
    assert served(paths)["Summer Fellowship"]["deadline_kind"] == "unconfirmed"


# ---- the command --------------------------------------------------------------------------


def run_cli(paths: Paths, tmp_path: Path, *args: str, env_web: Web | None = None) -> int:
    seen: list[object] = []

    def make(a: object) -> pipeline.Env:
        seen.append(a)
        return make_env(env_web or web(), runner=FakeRunner(), no_ai=getattr(a, "no_ai", False))

    hooks = Hooks(
        make_env=make,
        opener=lambda _u: True,
        launchctl=lambda _a: 0,
        home=tmp_path / "home",
        uid=501,
        which=lambda name: f"/usr/local/bin/{name}",
        serve=lambda srv: srv.server_close(),
        server_running=lambda _p: False,
    )
    code = main(["--root", str(paths.state.parent.parent), *args], hooks=hooks)
    run_cli.seen = seen  # type: ignore[attr-defined]
    return code


def test_command_runs_and_defaults_to_the_top_model(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli(paths, tmp_path, "confirm", "--no-ai", "--budget", "5", "--minutes", "5") == 0
    assert "site written" in capsys.readouterr().out
    args = run_cli.seen[0]  # type: ignore[attr-defined]
    assert (args.model, args.budget, args.max_age) == ("claude-opus-5-6", 5, 7)
    assert args.web_model == "claude-opus-5-6"
    assert paths.readings.exists()


def test_command_without_state(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths.state.unlink()
    assert run_cli(paths, tmp_path, "confirm") == 1
    assert "atelier run" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("error", "shown"),
    [(pipeline.LockBusy("another run is going"), "skipped"), (ValueError("bad"), "bad")],
)
def test_command_reports_a_busy_lock_and_a_refusal(
    paths: Paths,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    shown: str,
) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise error

    monkeypatch.setattr(cli, "run_confirm", refuse)
    assert run_cli(paths, tmp_path, "confirm", "--only", "abc") == 1
    assert shown in capsys.readouterr().err


# ---- review fixes -------------------------------------------------------------------------


def test_pages_are_fetched_with_the_https_only_guard(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, object]] = []

    def guard(_url: str, **kw: object) -> bool:
        seen.append(kw)
        return True

    monkeypatch.setattr(pipeline, "safe_url", guard)
    run_confirm(paths, make_env(web(), no_ai=True))
    assert seen
    assert all(kw == {"https_only": True} for kw in seen)


def test_a_negative_budget_age_or_minutes_is_refused(paths: Paths) -> None:
    for kw in ({"budget": -1}, {"max_age": -1}, {"minutes": 0.0}):
        with pytest.raises(ValueError, match="negative"):
            run_confirm(paths, make_env(web(), no_ai=True), **kw)  # type: ignore[arg-type]


def test_the_run_stops_at_the_time_limit(paths: Paths) -> None:
    env = make_env(web(), no_ai=True)
    ticks = iter(range(0, 10_000, 1_000))
    env.clock = lambda: float(next(ticks))
    log: list[str] = []
    env.log = log.append
    run_confirm(paths, env, minutes=1.0)
    assert any("time limit" in line for line in log)
    assert load_readings(paths.readings, today=TODAY, warnings=[]) == {}


def test_a_busy_lock_stops_the_final_save_and_skips_checkpoints(paths: Paths) -> None:
    with pipeline.run_lock(paths.lock, holder="other"), pytest.raises(pipeline.LockBusy):
        run_confirm(paths, make_env(web(), no_ai=True))


def test_state_is_read_again_under_the_lock_before_the_site_is_written(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = pipeline.confirm_pages

    def concurrent(*args: object, **kwargs: object) -> object:
        out = real(*args, **kwargs)  # type: ignore[arg-type]
        late = make_opportunity(
            type=OppType.POSITION,
            title="Added meanwhile",
            today=TODAY,
            source_urls=("https://prog.example.org/other",),
        )
        save_state(paths.state, [*load_state(paths.state, today=TODAY, warnings=[]), late])
        return out

    monkeypatch.setattr(pipeline, "confirm_pages", concurrent)
    run_confirm(paths, make_env(web(), no_ai=True))
    assert "Added meanwhile" in served(paths)


def test_readings_are_saved_before_the_lock_so_a_busy_lock_loses_none(paths: Paths) -> None:
    with pipeline.run_lock(paths.lock, holder="other"), pytest.raises(pipeline.LockBusy):
        run_confirm(paths, make_env(web(), no_ai=True))
    assert len(load_readings(paths.readings, today=TODAY, warnings=[])) == 1


def test_checkpoints_are_saved_without_the_lock(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def hold_then_checkpoint(*_a: object, **kw: object) -> dict[str, object]:
        with pipeline.run_lock(paths.lock, holder="other"):
            kw["checkpoint"]({})  # type: ignore[operator]
        return {}

    monkeypatch.setattr(pipeline, "confirm_pages", hold_then_checkpoint)
    run_confirm(paths, make_env(web(), no_ai=True))


def test_only_the_curated_pages_of_a_catalogue_item_are_fetched(paths: Paths) -> None:
    absorbed = replace(
        load_state(paths.state, today=TODAY, warnings=[])[0],
        source_urls=(PAGE_URL, "https://attacker.example.net/page"),
    )
    save_state(paths.state, [absorbed])
    pages = web()
    run_confirm(paths, make_env(pages, no_ai=True))
    assert not any("attacker" in r for r in pages.requests)
    assert any(r.startswith(PAGE_URL) for r in pages.requests)


def test_without_a_catalogue_file_items_are_read_at_trusted_hosts_only(paths: Paths) -> None:
    paths.opportunities.unlink()
    pages = web()
    run_confirm(paths, make_env(pages, no_ai=True))
    assert not any(r.startswith(PAGE_URL) for r in pages.requests)


def test_command_rejects_a_non_finite_or_zero_minutes(paths: Paths, tmp_path: Path) -> None:
    for bad in ("nan", "inf", "0", "-3", "soon"):
        with pytest.raises(SystemExit):
            run_cli(paths, tmp_path, "confirm", "--minutes", bad)
    with pytest.raises(ValueError, match="negative"):
        run_confirm(paths, make_env(web(), no_ai=True), minutes=float("inf"))


def test_command_rejects_negative_numbers(paths: Paths, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        run_cli(paths, tmp_path, "confirm", "--budget", "-1")
    with pytest.raises(SystemExit):
        run_cli(paths, tmp_path, "confirm", "--max-age", "x")


def test_confirm_runs_the_claude_cli_with_a_sixty_second_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import argparse
    from functools import partial

    monkeypatch.setattr("shutil.which", lambda name: f"/opt/{name}")
    env = cli.real_env(argparse.Namespace(no_ai=False, claude=None, model="haiku", ai_timeout=60.0))
    try:
        assert isinstance(env.runner, partial)
        assert env.runner.keywords["timeout"] == 60.0
    finally:
        env.client.close()
        env.openalex.close()


# ---- the assessment, the web fallback and the deep-research loop --------------------------

BLOCKED = Web({PAGE_URL: (403, "no"), "https://prog.example.org/robots.txt": (404, "")})
WEB_ANSWER = {
    "official_url": "https://prog.example.org/fellowship",
    "page_read": True,
    "deadline": {"date": "2027-01-10", "quote": "Applications are due January 10, 2027."},
    "deadline_time": {"quote": "The deadline is 5 pm ET."},
    "first_year_standing": {
        "score": 5,
        "reason": "open to first-years",
        "quote": "First-year students are eligible.",
    },
    "perks": [{"kind": "travel", "value": "full", "quote": "Travel is fully covered."}],
}


def test_the_site_shows_the_assessment(paths: Paths) -> None:
    page = PAGE.replace("January 10, 2027.", "January 10, 2027, 11:59 PM AoE.")
    page = page.replace("</body>", "<p>Fellows receive a $5,000 stipend.</p></body>")
    pages = Web({PAGE_URL: (200, page), "https://prog.example.org/robots.txt": (404, "")})
    run_confirm(paths, make_env(pages, no_ai=True))
    shown = served(paths)["Summer Fellowship"]
    found = shown["assessment"]
    assert isinstance(found, dict)
    assert found["deadline_at"] == "2027-01-10T23:59:00-12:00"
    assert found["open_score"] == 5 and found["open_label"] == "open to first-years"
    assert found["citizenship"] == "US citizens"
    assert found["funded"] is True and found["perks"][0]["kind"] == "stipend"
    assert found["provenance"] == "page" and found["confidence"] == "high"
    assert shown["first_year"] == "yes"


def test_an_unreadable_page_goes_to_the_web_fallback(paths: Paths) -> None:
    prompts: list[str] = []

    def web_runner(prompt: str, **options: object) -> str:
        assert options == {"step": "refused program page", "host": "prog.example.org"}
        prompts.append(prompt)
        return json.dumps(WEB_ANSWER)

    env = make_env(BLOCKED, no_ai=True)
    env.web_runner = web_runner
    run_confirm(paths, env, web_budget=3)
    assert len(prompts) == 1 and PAGE_URL in prompts[0]
    (reading,) = load_readings(paths.readings, today=TODAY, warnings=[]).values()
    assert reading.provenance == "web-fetch (Claude)"
    found = served(paths)["Summer Fellowship"]["assessment"]
    assert isinstance(found, dict)
    assert found["confidence"] == "low" and found["deadline_at"] == "2027-01-10T17:00:00-05:00"
    assert served(paths)["Summer Fellowship"]["deadline_kind"] == "unconfirmed"


def test_without_the_fallback_the_page_is_unreadable_and_listed(paths: Paths) -> None:
    run_confirm(paths, make_env(BLOCKED, no_ai=True))
    prompt, count = pipeline.unreadable_report(paths, TODAY)
    assert count == 1
    assert "Summer Fellowship (Example Org)" in prompt and "[[reading]]" in prompt
    found = served(paths)["Summer Fellowship"]["assessment"]
    assert isinstance(found, dict) and found["unreadable"] == "HTTP 403"


def test_a_negative_web_budget_is_refused(paths: Paths) -> None:
    with pytest.raises(ValueError, match="web-budget"):
        run_confirm(paths, make_env(web(), no_ai=True), web_budget=-1)


RESEARCH = """
[[reading]]
id = "{id}"
official_url = "https://prog.example.org/fellowship"
deadline = 2027-01-10
deadline_quote = "Applications are due January 10, 2027."
deadline_time_quote = "Due at 11:59 PM PT."
first_year_score = 5
first_year_reason = "open to first-years"
eligibility_quote = "First-year students are eligible."
"""


def test_import_research_updates_the_readings_and_the_site(paths: Paths, tmp_path: Path) -> None:
    file = tmp_path / "answer.toml"
    file.write_text(RESEARCH.format(id=entry_id("summer-fellowship")), encoding="utf-8")
    key = entry_id("summer-fellowship")
    save_readings(paths.readings, {key: PageReading(TODAY, PAGE_URL, unreadable="HTTP 403")})
    index, added = pipeline.run_import_research(paths, make_env(web(), no_ai=True), file)
    assert added == 1 and index.exists()
    found = served(paths)["Summer Fellowship"]["assessment"]
    assert isinstance(found, dict)
    assert found["provenance"] == "deep research"
    assert found["deadline_at"] == "2027-01-10T23:59:00-08:00"


def test_import_research_merges_under_the_run_lock(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import contextlib
    from collections.abc import Iterator

    held: list[bool] = [False]
    seen: list[bool] = []

    @contextlib.contextmanager
    def lock(_path: Path, *, holder: str = "run") -> Iterator[None]:
        assert not held[0]  # not taken twice (it is not re-entrant)
        held[0] = True
        try:
            yield
        finally:
            held[0] = False

    def save(path: Path, readings: object) -> None:
        seen.append(held[0])
        real_save(path, readings)  # type: ignore[arg-type]

    real_save = pipeline.save_readings
    monkeypatch.setattr(pipeline, "run_lock", lock)
    monkeypatch.setattr(pipeline, "save_readings", save)
    file = tmp_path / "answer.toml"
    file.write_text(RESEARCH.format(id=entry_id("summer-fellowship")), encoding="utf-8")
    pipeline.run_import_research(paths, make_env(web(), no_ai=True), file)
    assert seen == [True]


def test_import_research_refuses_a_huge_file(paths: Paths, tmp_path: Path) -> None:
    file = tmp_path / "huge.toml"
    file.write_text("# " + "x" * (2 * 1024 * 1024), encoding="utf-8")
    with pytest.raises(ValueError, match="too large"):
        pipeline.run_import_research(paths, make_env(web(), no_ai=True), file)


def test_command_unreadable_and_import(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli(paths, tmp_path, "confirm", "--unreadable") == 0
    assert "no unreadable programs" in capsys.readouterr().out
    assert run_cli(paths, tmp_path, "confirm", "--no-ai", "--no-web", env_web=BLOCKED) == 0
    args = run_cli.seen[0]  # type: ignore[attr-defined]
    assert (args.web, args.web_budget, args.web_model) == (False, 25, "claude-opus-5-6")
    capsys.readouterr()
    assert run_cli(paths, tmp_path, "confirm", "--unreadable") == 0
    out = capsys.readouterr()
    assert "[[reading]]" in out.out and "1 unreadable" in out.err
    file = tmp_path / "a.toml"
    file.write_text(RESEARCH.format(id=entry_id("summer-fellowship")), encoding="utf-8")
    assert run_cli(paths, tmp_path, "confirm", "--import-research", str(file)) == 0
    assert "1 readings imported" in capsys.readouterr().out
    assert run_cli(paths, tmp_path, "confirm", "--import-research", str(tmp_path / "x")) == 1
    file.write_text("bad = [", encoding="utf-8")
    assert run_cli(paths, tmp_path, "confirm", "--import-research", str(file)) == 1
    assert "not valid TOML" in capsys.readouterr().err


def test_import_research_logs_skipped_blocks(paths: Paths, tmp_path: Path) -> None:
    file = tmp_path / "answer.toml"
    file.write_text('[[reading]]\nid = "nobody"\n', encoding="utf-8")
    log: list[str] = []
    _, added = pipeline.run_import_research(paths, make_env(web(), no_ai=True, log=log), file)
    assert added == 0
    assert "warning: Deep research: 1 block skipped" in log


def test_a_verified_import_times_a_read_item_without_touching_its_reading(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = entry_id("summer-fellowship")
    page = PageReading(
        TODAY,
        PAGE_URL,
        date(2027, 1, 10),
        "Application deadline: January 10, 2027.",
        "code",
        deadline_note="no time of day stated; date only",
    )
    save_readings(paths.readings, {key: page})
    file = tmp_path / "verified.toml"
    file.write_text(RESEARCH.format(id=key), encoding="utf-8")
    # the plain import leaves a read item alone
    _, added = pipeline.run_import_research(paths, make_env(web(), no_ai=True), file)
    assert added == 0
    index, added = pipeline.run_import_research(
        paths, make_env(web(), no_ai=True), file, verified=True
    )
    assert added == 1 and index.exists()
    saved = load_readings(paths.readings, today=TODAY, warnings=[])
    assert saved[key] == page and saved[f"{key}@research"].provenance == "deep research"
    found = served(paths)["Summer Fellowship"]["assessment"]
    assert isinstance(found, dict)
    assert found["deadline_at"] == "2027-01-10T23:59:00-08:00"
    assert found["provenance"] == "page"
    assert served(paths)["Summer Fellowship"]["deadline"] == "2027-01-10"
    assert run_cli(paths, tmp_path, "confirm", "--import-research", str(file), "--verified") == 0
    assert "deep research: 1 verified readings imported" in capsys.readouterr().out
    assert run_cli(paths, tmp_path, "confirm", "--verified") == 1
    assert "--verified needs --import-research" in capsys.readouterr().err


def test_an_import_during_a_confirm_run_is_not_overwritten(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = entry_id("summer-fellowship")
    research = PageReading(TODAY, PAGE_URL, provenance="deep research")
    real = pipeline.confirm_pages

    def import_meanwhile(*args: object, **kwargs: object) -> object:
        saved = load_readings(paths.readings, today=TODAY, warnings=[])
        save_readings(paths.readings, {**saved, f"{key}@research": research})
        kwargs["checkpoint"]({})  # type: ignore[operator]
        assert load_readings(paths.readings, today=TODAY, warnings=[]) == {
            f"{key}@research": research
        }
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline, "confirm_pages", import_meanwhile)
    run_confirm(paths, make_env(web(), no_ai=True))
    saved = load_readings(paths.readings, today=TODAY, warnings=[])
    assert saved[f"{key}@research"] == research and saved[key].provenance == "page"


def test_readings_are_merged_and_saved_under_the_readings_lock(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    import contextlib
    from collections.abc import Iterator

    held: list[bool] = [False]
    seen: list[bool] = []

    @contextlib.contextmanager
    def lock(_paths: Paths) -> Iterator[None]:
        held[0] = True
        try:
            yield
        finally:
            held[0] = False

    def save(path: Path, readings: object) -> None:
        seen.append(held[0])
        real_save(path, readings)  # type: ignore[arg-type]

    real_save = pipeline.save_readings
    monkeypatch.setattr(pipeline, "readings_lock", lock)
    monkeypatch.setattr(pipeline, "save_readings", save)
    run_confirm(paths, make_env(web(), no_ai=True))
    assert seen and all(seen)


def test_the_readings_lock_waits_for_its_holder(paths: Paths) -> None:
    import fcntl
    import os
    import threading

    order: list[str] = []
    with pipeline.readings_lock(paths):
        fd = os.open(paths.lock.with_suffix(".readings.lock"), os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)

        def other() -> None:
            with pipeline.readings_lock(paths):
                order.append("other")

        thread = threading.Thread(target=other)
        thread.start()
        order.append("first")
    thread.join(5)
    assert order == ["first", "other"]


def test_command_refuses_unreadable_with_verified(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli(paths, tmp_path, "confirm", "--unreadable", "--verified") == 1
    assert "--verified" in capsys.readouterr().err
