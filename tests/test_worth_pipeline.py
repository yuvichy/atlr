"""What is worth your time, from a file of facts and from the refresh to the site (invented data;
no model is ever called)."""

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import NOW, TODAY, make_env, setup_root, site_data
from test_cli import Recorder, hooks

from atelier.cli import Hooks, main
from atelier.collectors.discovery import Runner
from atelier.me.ratings import Busy, export_facts
from atelier.me.wiring import build_service
from atelier.models import Opportunity, OppType, Status, make_opportunity
from atelier.pipeline import Paths, regenerate_site, run_full, run_light, run_lock
from atelier.program_facts import NAMES, clean_record
from atelier.series import series_id
from atelier.site import build_payload
from atelier.state import load_state, save_state
from atelier.worth import WorthInput, annotate, parse_worth

FIT = """[fit]
enabled = true

[fit.interests]
"Kites" = ["kite flying"]

[worth]
on = true
[worth.me]
level = "undergraduate"
"""
PHD = {"levels": ["phd"], "source": "record"}


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    found = setup_root(tmp_path / "root")
    found.fit.write_text(FIT, encoding="utf-8")
    run_full(found, make_env(no_ai=True))
    return found


def programs(paths: Paths) -> dict[str, dict[str, Any]]:
    return {i["id"]: i for i in site_data(paths)["items"] if i["type"] != "lab"}


def open_ids(paths: Paths) -> list[str]:
    return sorted(i for i, p in programs(paths).items() if p["status"] == "active")


def rebuild(paths: Paths) -> dict[str, Any]:
    items = load_state(paths.state, today=TODAY, warnings=[])
    regenerate_site(paths, items, [], today=TODAY, now=NOW)
    return site_data(paths)


def load(paths: Paths, h: Hooks, *files: Path) -> int:
    root = paths.sources.parent
    return main(["--root", str(root), "me", "facts", *map(str, files)], hooks=h)


# -- the command ----------------------------------------------------------------------------------


def test_the_schema_is_printed_with_your_interests(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h, root = hooks(Recorder(), tmp_path), str(paths.sources.parent)
    capsys.readouterr()
    assert main(["--root", root, "me", "facts", "--schema"], hooks=h) == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["required"] == ["id", *NAMES] and '"Kites"' in json.dumps(schema)
    paths.fit.unlink()
    assert main(["--root", root, "me", "facts", "--schema"], hooks=h) == 0
    assert '"Kites"' not in capsys.readouterr().out


def test_judged_facts_are_loaded_for_the_programs_that_exist(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = open_ids(paths)[:2]
    one, two = tmp_path / "1.json", tmp_path / "2.json"
    one.write_text(json.dumps([{"id": first, "who": PHD, "prize": {"usd": 3}}, {"id": "gone"}, 5]))
    two.write_text(json.dumps({"programs": [{"id": second, "who": None}]}))
    capsys.readouterr()
    assert load(paths, hooks(Recorder(), tmp_path), one, two) == 0
    out = capsys.readouterr().out
    assert "facts of 1 programs saved; 2 records match no open program" in out
    assert f"1.json {first}: prize: no source" in out and "has the id 'gone'" in out
    saved = export_facts(paths.me / "ratings.json")
    assert set(saved) == {first} and saved[first]["by"] == "pages"
    data = site_data(paths)
    got = programs(paths)
    assert got[first]["worth"]["show"] is False and got[first]["worth"]["why"] == "PhD level only"
    assert got[first]["worth_facts"]["who"]["levels"] == ["phd"]
    assert got[second]["worth"]["why"] == "not judged yet" and got[second]["worth_facts"] is None
    assert data["worth"]["hidden"] == 1 and data["worth"]["on"] is True


def test_a_file_that_cannot_be_used_is_a_plain_error(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = hooks(Recorder(), tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text('{"facts": 1}')
    assert load(paths, h, bad) == 1
    assert "expected a JSON list" in capsys.readouterr().err
    assert load(paths, h, tmp_path / "missing.json") == 1
    assert load(paths, h) == 1
    assert "name a file" in capsys.readouterr().err


# -- the site -------------------------------------------------------------------------------------


def judge_all_phd(paths: Paths, tmp_path: Path) -> list[str]:
    ids = open_ids(paths)
    file = tmp_path / "all.json"
    file.write_text(json.dumps([{"id": i, "who": PHD} for i in ids]))
    assert load(paths, hooks(Recorder(), tmp_path), file) == 0
    return ids


def test_what_you_starred_or_turned_round_stays(paths: Paths, tmp_path: Path) -> None:
    ids = judge_all_phd(paths, tmp_path)
    marks = {ids[0]: {"star": True}, ids[1]: {"worth": "show", "worth_at": "2031-12-22"}}
    paths.tracking.write_text(json.dumps({"version": 2, "items": {**marks, "x": 3}}))
    rebuild(paths)
    got = programs(paths)
    assert got[ids[0]]["worth"]["by"] == "started" and got[ids[1]]["worth"]["by"] == "you"
    assert [i for i in ids if got[i]["worth"]["show"]] == ids[:2]


@pytest.mark.parametrize("text", ["[]", '{"items": 4}', "not json"])
def test_marks_that_cannot_be_read_hide_nothing(paths: Paths, tmp_path: Path, text: str) -> None:
    judge_all_phd(paths, tmp_path)
    paths.tracking.write_text(text)
    data = rebuild(paths)
    assert "Worth your time" in data["failed"] and "worth" not in data


def test_without_rules_or_with_broken_ones_nothing_is_hidden(paths: Paths, tmp_path: Path) -> None:
    judge_all_phd(paths, tmp_path)
    paths.fit.write_text(FIT + "[worth.wrong]\n")
    data = rebuild(paths)
    assert "worth" not in data and all("worth" not in i for i in data["items"])
    assert "Fit tiers" in data["failed"]


def test_switched_off_the_page_may_offer_the_choice_once_something_is_judged(
    paths: Paths, tmp_path: Path
) -> None:
    """Off, the page opens with everything; it can offer "worth it" only when there are facts."""
    paths.fit.write_text(FIT.replace("on = true", "on = false"))
    data = rebuild(paths)
    assert "worth" not in data and all("worth" not in i for i in data["items"])
    judge_all_phd(paths, tmp_path)
    data = rebuild(paths)
    assert data["worth"]["on"] is False and data["worth"]["hidden"] > 0
    paths.fit.unlink()  # no rules of your own: the neutral ones judge
    assert rebuild(paths)["worth"]["on"] is False


def test_a_judgment_that_cannot_be_read_never_stops_the_site(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge_all_phd(paths, tmp_path)
    broken = {i: {"facts": {"who": {"levels": 4}}} for i in open_ids(paths)[1:]}
    monkeypatch.setattr("atelier.pipeline.export_facts", lambda _path: broken)
    data = rebuild(paths)
    assert "Worth your time" in data["failed"]
    assert any(w.startswith("Worth your time failed: TypeError") for w in data["warnings"])
    assert "worth" not in data and len(data["items"]) > 0
    assert all("worth" not in i and "worth_facts" not in i for i in data["items"])


def test_a_full_run_keeps_the_ratings_and_the_verdicts(paths: Paths, tmp_path: Path) -> None:
    ids = judge_all_phd(paths, tmp_path)
    run_full(paths, make_env(no_ai=True))
    assert programs(paths)[ids[0]]["worth"]["show"] is False
    run_light(paths, make_env(no_ai=True))
    assert programs(paths)[ids[0]]["worth"]["show"] is False


def show(n: int) -> Opportunity:
    item = make_opportunity(
        type=OppType.EVENT,
        title="Paper Boats",
        today=TODAY,
        source_urls=(f"https://events.example.edu/{n}",),
    )
    return replace(item, id=f"{n:016x}", deadline=TODAY + timedelta(days=n))


def test_each_date_of_an_event_stays_an_item_and_they_share_one_judgment() -> None:
    gone = replace(show(1), deadline=TODAY - timedelta(days=1), status=Status.PAST)
    given = WorthInput(
        rules=parse_worth({"me": {"level": "undergraduate"}}),
        facts={f"{3:016x}": {"facts": clean_record({"who": PHD})}},
        marks={
            f"{1:016x}": {"worth": "hide", "worth_at": "2031-12-01"},  # a date that has passed
            "pruned": {"worth": "show", "worth_at": "2031-12-02", "series": series_id(show(2))},
        },
    )
    payload = build_payload(
        [gone, show(2), show(3), show(4)],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=NOW,
        ratings={f"{4:016x}": {"score": 1, "why": "boats"}},
        worth=given,
    )
    by_id = {int(i["id"], 16): i for i in payload["items"]}
    assert set(by_id) == {1, 2, 3, 4} and len({i["series"] for i in by_id.values()}) == 1
    assert "dates" not in by_id[1] and by_id[1]["rating"] is None
    for n in (2, 3, 4):
        assert by_id[n]["deadline"] == str(TODAY + timedelta(days=n))
        assert [int(d["id"], 16) for d in by_id[n]["dates"]] == [2, 3, 4]
        assert by_id[n]["rating"]["why"] == "boats"
        assert by_id[n]["worth"]["rule"]["why"] == "PhD level only"
        assert by_id[n]["worth"]["by"] == "you" and by_id[n]["worth"]["show"]  # the latest word
    assert payload["worth"]["shown"] == 1  # an event counts once
    given.marks["pruned"]["worth"] = ""  # type: ignore[index]
    assert annotate(payload["items"], given, TODAY)["hidden"] == 1  # and taking it back counts


# -- the refresh ----------------------------------------------------------------------------------


def rater(prompts: list[str]) -> Callable[[str, str], Runner]:
    def factory(_exe: str, _model: str) -> Runner:
        def run(prompt: str, **_options: object) -> str:
            prompts.append(prompt)
            ids = re.findall(r'"id": "([0-9a-f]{16})"', prompt)
            answer = [{"id": i, "score": 1, "why": "ok", "facts": {"who": PHD}} for i in ids]
            return json.dumps(answer)

        return run

    return factory


def refresh(paths: Paths, h: Hooks, *args: str) -> int:
    root = str(paths.sources.parent)
    return main(["--root", root, "run", "--no-open", "--light", *args], hooks=h)


def test_the_refresh_rates_new_programs_and_their_facts_in_one_call(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    prompts: list[str] = []
    h = hooks(Recorder(), tmp_path)
    h.runner_factory = rater(prompts)
    assert refresh(paths, h) == 0
    asked = [i for p in prompts for i in re.findall(r'"id": "([0-9a-f]{16})"', p)]
    assert sorted(asked) == open_ids(paths)  # each program once, and no person
    assert "new programs: rated" in capsys.readouterr().out
    assert all(not p["worth"]["show"] for i, p in programs(paths).items() if i in asked)
    assert all(programs(paths)[i]["rating"]["score"] == 1 for i in asked)

    prompts.clear()
    assert refresh(paths, h) == 0
    assert prompts == [] and "no new programs" in capsys.readouterr().out


def test_the_refresh_stands_when_another_command_holds_the_lock(
    paths: Paths,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def busy(*_args: object, **_kw: object) -> None:
        raise Busy("another command is running")

    h = hooks(Recorder(), tmp_path)
    h.runner_factory = rater([])
    monkeypatch.setattr("atelier.me.service.run_rating", busy)
    assert refresh(paths, h) == 0
    assert "new programs: not rated: another command is running" in capsys.readouterr().out


def test_ratings_are_kept_when_the_site_cannot_be_rewritten_now(paths: Paths) -> None:
    def busy() -> None:
        raise Busy("another command is running")

    service = build_service(paths, lambda model: rater([])("claude", model))
    service.refresh = busy
    assert service.rate_now(new_programs=True).startswith("rated ")
    assert export_facts(paths.me / "ratings.json")


def test_a_new_program_alone_is_asked_about_later(paths: Paths, tmp_path: Path) -> None:
    prompts: list[str] = []
    h = hooks(Recorder(), tmp_path)
    h.runner_factory = rater(prompts)
    refresh(paths, h)
    prompts.clear()
    items = load_state(paths.state, today=TODAY, warnings=[])
    save_state(paths.state, [*items, replace(show(9), title="Boat Fair")])
    refresh(paths, h)
    assert len(prompts) == 1 and prompts[0].count('"kind": "opportunity"') == 1


def test_the_refresh_stands_when_nothing_can_be_rated(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = hooks(Recorder(), tmp_path)
    assert refresh(paths, h) == 0  # the model fails
    assert "chunks failed" in capsys.readouterr().out
    h.which = lambda _name: None
    assert refresh(paths, h) == 0
    assert "new programs: not rated: the claude CLI was not found" in capsys.readouterr().out
    assert refresh(paths, h, "--no-ai") == 0
    assert "new programs" not in capsys.readouterr().out
    assert all(p["worth"]["show"] for p in programs(paths).values())


@pytest.mark.parametrize("rules", ["on = false", "on = 3"])
def test_the_refresh_asks_nothing_while_the_rules_are_off_or_broken(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str], rules: str
) -> None:
    prompts: list[str] = []
    h = hooks(Recorder(), tmp_path)
    h.runner_factory = rater(prompts)
    paths.fit.write_text(FIT.replace("on = true", rules), encoding="utf-8")
    assert refresh(paths, h) == 0
    assert prompts == [] and "new programs" not in capsys.readouterr().out
    if rules == "on = false":  # the command does as it is told
        assert main(["--root", str(paths.sources.parent), "me", "rate"], hooks=h) == 0
        assert prompts


def test_the_limit_is_for_the_day_and_not_for_a_refresh(
    paths: Paths,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("atelier.cli.REFRESH_PROGRAMS", 1)
    prompts: list[str] = []
    h = hooks(Recorder(), tmp_path)
    h.runner_factory = rater(prompts)
    assert refresh(paths, h) == 0
    assert refresh(paths, h) == 0
    asked = [i for p in prompts for i in re.findall(r'"id": "([0-9a-f]{16})"', p)]
    assert len(asked) == 1 < len(open_ids(paths))
    assert "1 programs were asked about today, as many as a day allows" in capsys.readouterr().out
    assert [
        i for i, p in programs(paths).items() if not p["worth"]["show"]
    ] == asked  # the rest show


def test_nothing_is_spent_while_another_command_holds_the_lock(paths: Paths) -> None:
    prompts: list[str] = []
    service = build_service(paths, lambda model: rater(prompts)("claude", model))
    service.store.sleep = lambda _s: None
    with run_lock(paths.lock), pytest.raises(Busy):
        service.rate_now(new_programs=True, limit=9)
    assert prompts == []


def test_failed_answers_stop_the_step_and_are_counted_only_once_asked(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    items = load_state(paths.state, today=TODAY, warnings=[])
    save_state(
        paths.state, [*items, *(replace(show(n), title=f"Show {n * 11}") for n in range(1, 90))]
    )
    calls: list[str] = []

    def factory(_exe: str, _model: str) -> Runner:
        def run(prompt: str, **_options: object) -> str:
            calls.append(prompt)
            return '[{"id": "cut'

        return run

    h = hooks(Recorder(), tmp_path)
    h.runner_factory = factory
    assert refresh(paths, h) == 0
    out = capsys.readouterr().out
    assert 3 <= len(calls) <= 5 and "stopped after 3 failed answers in a row" in out
    count = json.loads((paths.me / "asked-today.json").read_text())
    assert count["asked"] == 5 * len(calls)


# -- a damaged ratings file -----------------------------------------------------------------------


def kept_aside(paths: Paths) -> list[str]:
    return [p.read_text() for p in sorted(paths.me.glob("ratings.json.corrupt-20*"))]


def test_a_refresh_keeps_a_damaged_ratings_file_and_says_so(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    judge_all_phd(paths, tmp_path)
    file = paths.me / "ratings.json"
    broken = file.read_text()[:-40]
    file.write_text(broken)
    prompts: list[str] = []
    h = hooks(Recorder(), tmp_path)
    h.runner_factory = rater(prompts)
    capsys.readouterr()
    assert refresh(paths, h) == 0
    assert prompts == [] and not file.exists() and kept_aside(paths) == [broken]
    said = [w for w in site_data(paths)["warnings"] if "ratings.json" in w]
    assert len(said) == 1 and "kept as ratings.json.corrupt-" in said[0]
    assert "could not be read" in capsys.readouterr().out
    assert all(p["worth"]["show"] for p in programs(paths).values())


@pytest.mark.parametrize("command", [["rate"], ["evidence"], ["facts", "FILE"]])
def test_the_commands_keep_a_damaged_ratings_file_too(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    file = paths.me / "ratings.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("{")
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps([{"id": open_ids(paths)[0], "who": PHD}]))
    prompts: list[str] = []
    h = hooks(Recorder(), tmp_path)
    h.runner_factory = rater(prompts)
    args = [str(facts) if a == "FILE" else a for a in command]
    capsys.readouterr()
    assert main(["--root", str(paths.sources.parent), "me", *args], hooks=h) == 1
    assert prompts == [] and not file.exists() and kept_aside(paths) == ["{"]
    assert "could not be read" in capsys.readouterr().err
