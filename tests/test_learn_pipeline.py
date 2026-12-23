"""Learning from your marks, from the refresh to the page's data and out of every public file
(invented data; no model is ever called)."""

import json
from pathlib import Path
from typing import Any

import pytest
from learn_world import star
from pipeline_world import NOW, TODAY, make_env, setup_root, site_data
from test_cli import Recorder, hooks
from test_me_learn import LIKED, big, by_number

from atelier.cli import main
from atelier.collectors.discovery import Runner
from atelier.export import export
from atelier.me.files import read_json, write_json
from atelier.me.ratings import Busy
from atelier.me.wiring import build_service
from atelier.pipeline import Paths, regenerate_site, run_full
from atelier.server import readable_state
from atelier.site import build_payload
from atelier.state import load_state

FIT = '[fit]\nenabled = true\n\n[fit.interests]\n"Kites" = ["kite flying"]\n\n[learn]\non = true\n'
SECRET = "you put birdsong above tides"
LEARNED = {
    "version": 1,
    "day": "2026-12-22",
    "failed": 0,
    "tried": [],
    "seen": [],
    "runs": [
        {
            "id": "r1",
            "at": "2026-12-22T09:00:00-05:00",
            "moved": 2,
            "order": {"5": ["lab:b", "lab:a"], "4": []},
            "said": [{"id": "s1", "text": SECRET, "from": ["starred Lab 20"]}],
            "shown": ["lab:a"],
        }
    ],
    "test": None,
}


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    found = setup_root(tmp_path / "root")
    found.fit.write_text(FIT, encoding="utf-8")
    run_full(found, make_env(no_ai=True))
    return found


def model(prompts: list[str]) -> Any:
    def factory(_executable: str, _model: str) -> Runner:
        def run(prompt: str, **_options: object) -> str:
            prompts.append(prompt)
            return by_number(prompt, lambda n: -n)

        return run

    return factory


def refresh(paths: Paths, h: Any, *args: str) -> int:
    root = str(paths.sources.parent)
    return main(["--root", root, "run", "--no-open", "--light", *args], hooks=h)


def marked(tmp_path: Path, **more: Any) -> tuple[Path, dict[str, Any]]:
    """The invented page as a file, and the state read from one with ten starred labs."""
    data, tracking = tmp_path / "data.json", tmp_path / "tracking.json"
    data.write_text(json.dumps(big()), encoding="utf-8")
    state = {"version": 2, "items": star(*LIKED), **more}
    tracking.write_text(json.dumps(state), encoding="utf-8")
    return data, readable_state(tracking)


# ---- the refresh ---------------------------------------------------------------------------------


def test_the_refresh_looks_at_your_marks_last_and_asks_nothing_without_new_ones(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    prompts: list[str] = []
    h = hooks(Recorder(), tmp_path)
    h.runner_factory = model(prompts)
    assert refresh(paths, h) == 0
    assert "your marks: 0 new marks on labs; it learns from 5" in capsys.readouterr().out
    assert prompts == [] and not (paths.me / "learned.json").exists()


@pytest.mark.parametrize("rules", ["on = false", "on = 3", ""])
def test_the_refresh_does_not_look_while_it_is_off(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str], rules: str
) -> None:
    paths.fit.write_text(FIT.replace("on = true", rules), encoding="utf-8")
    assert refresh(paths, hooks(Recorder(), tmp_path)) == 0
    assert "your marks" not in capsys.readouterr().out


def test_the_refresh_does_not_look_without_ai(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refresh(paths, hooks(Recorder(), tmp_path), "--no-ai") == 0
    assert "your marks" not in capsys.readouterr().out


def test_the_refresh_stands_when_nothing_can_be_learned(
    paths: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for text in ("{", "[1]"):
        paths.tracking.write_text(text, encoding="utf-8")
        assert refresh(paths, hooks(Recorder(), tmp_path)) == 0
        assert "your marks: nothing learned: " in capsys.readouterr().out


def test_the_refresh_stands_when_something_unexpected_happens(
    paths: Paths,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def boom(*_args: object, **_kw: object) -> None:
        raise RuntimeError("a private word")

    monkeypatch.setattr("atelier.me.service.learn_order", boom)
    assert refresh(paths, hooks(Recorder(), tmp_path)) == 0
    out = capsys.readouterr().out
    assert "your marks: nothing learned: RuntimeError" in out and "a private word" not in out


def test_an_order_is_learned_and_the_page_written_again(paths: Paths, tmp_path: Path) -> None:
    prompts: list[str] = []
    service = build_service(paths, lambda name: model(prompts)("claude", name))
    written: list[bool] = []

    def busy() -> dict[str, int]:
        written.append(True)
        raise Busy("another command is running")  # the next refresh carries it

    service.refresh = busy
    assert service.areas_path is not None
    write_json(
        service.areas_path,
        {
            "version": 1,
            "areas": [{"name": "Songbirds", "description": "how they learn", "weight": 0.9}],
            "not_interested": ["traffic"],
        },
    )
    text = service.learn_now(*marked(tmp_path))
    assert text.startswith("moved 25 labs: ") and len(prompts) == 1 and written == [True]
    assert "- Songbirds (weight 0.9): how they learn\nNot interested: traffic" in prompts[0]
    assert SECRET not in text  # the log has numbers, not your taste
    saved = read_json(paths.me / "learned.json")
    assert saved is not None and saved["test"]["model"] == service.models.rate
    nothing = readable_state(tmp_path / "none.json")
    assert service.learn_now(tmp_path / "data.json", nothing).startswith("0 new")
    assert written == [True]


@pytest.mark.parametrize(
    "bad", [5, "x", {"said:x": 5}, {"said:x": {"at": "2026-12-23", "text": "no was"}}]
)
def test_a_damaged_word_about_the_order_stops_nothing(
    paths: Paths, tmp_path: Path, bad: Any
) -> None:
    prompts: list[str] = []
    service = build_service(paths, lambda name: model(prompts)("claude", name))
    assert service.learn_now(*marked(tmp_path, learned=bad)).startswith("moved 25 labs: ")
    assert len(prompts) == 1


# ---- the page's data -----------------------------------------------------------------------------


def rebuild(paths: Paths) -> dict[str, Any]:
    items = load_state(paths.state, today=TODAY, warnings=[])
    regenerate_site(paths, items, [], today=TODAY, now=NOW)
    return site_data(paths)


def test_the_page_has_the_learned_order_only_while_it_is_on(paths: Paths) -> None:
    assert "learned" not in site_data(paths)  # nothing was learned yet
    write_json(paths.me / "learned.json", LEARNED)
    assert rebuild(paths)["learned"]["runs"][0]["moved"] == 2
    for name in ("data.json", "data.js"):  # the words are the private API's alone
        text = (paths.site / name).read_text(encoding="utf-8")
        assert SECRET not in text and "starred Lab 20" not in text
    run_full(paths, make_env(no_ai=True))
    assert site_data(paths)["learned"]["runs"][0]["id"] == "r1"
    for off in (FIT.replace("true\n", "false\n"), FIT.replace("on = true", "on = 3"), None):
        if off is None:
            paths.fit.unlink()
        else:
            paths.fit.write_text(off, encoding="utf-8")
        assert "learned" not in rebuild(paths)


def test_no_file_for_others_holds_what_was_learned(paths: Paths, tmp_path: Path) -> None:
    write_json(paths.me / "learned.json", LEARNED)
    data = rebuild(paths)
    assert "learned" in data
    files = export(data, tmp_path / "out", with_mine=True, with_contacts=True)
    files += export(data, tmp_path / "json", form="json")
    assert not any(SECRET in f.read_text(encoding="utf-8") for f in files)
    bare = build_payload([], coverage=[], failed=[], needs_check=[], warnings=[], now=NOW)
    assert "learned" not in bare
