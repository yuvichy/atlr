"""One-key corrections: your rating beats the AI's, reaches the next rate run as examples, and
is summarised into pending (never applied) profile edits."""

import json
from pathlib import Path
from typing import Any

import pytest
from test_me_service import World, upload

from atelier.collectors.discovery import RunnerError
from atelier.fit import FitConfig, Interest
from atelier.me.corrections import (
    CORRECTIONS_SOURCE,
    MAX_EXAMPLES,
    Correction,
    build_correction_prompt,
    examples_block,
    parse_correction_items,
    read_corrections,
)
from atelier.me.rate import Person, build_prompt
from atelier.me.suggest import SuggestError
from atelier.model_config import Models

FIT = FitConfig(interests=(Interest("tides", ("moonlight",)),), exclusions=("mineral",))
PEOPLE = {
    "a" * 16: Person("a" * 16, {"id": "a" * 16, "name": "Azra Lab", "topics": ["metascience"]}),
    "b" * 16: Person("b" * 16, {"id": "b" * 16, "title": "Bo Opp", "kind": "opportunity"}),
}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def tracking(tmp_path: Path, items: dict[str, Any]) -> Path:
    path = tmp_path / "tracking.json"
    path.write_text(json.dumps({"version": 2, "items": items}), encoding="utf-8")
    return path


def test_read_corrections_takes_valid_ratings_newest_first(tmp_path: Path) -> None:
    path = tracking(
        tmp_path,
        {
            "x1": {"mine": 3, "mine_why": " my  field ", "mine_at": "2026-12-19T09:00:00Z"},
            "x2": {"mine": 0, "mine_at": "2026-12-19T10:00:00Z"},
            "x3": {"star": True},
            "x4": {"mine": 9},
            "x5": {"mine": True},
            "x6": {"mine": 1, "mine_why": 7},
            "x7": "junk",
        },
    )
    got = read_corrections(path)
    # v9: corrections are on the fit's 1 to 5 scale; an old 0 to 3 rating maps to 1, 2, 4, 5
    assert [(c.id, c.score, c.why) for c in got] == [("x2", 1, ""), ("x1", 5, "my field")]
    assert got[0].at == "2026-12-19T10:00:00Z"


def test_a_1_to_5_rating_wins_over_an_old_one_and_bad_ones_are_skipped(tmp_path: Path) -> None:
    path = tracking(
        tmp_path,
        {
            "y1": {"mine_fit": 3, "mine": 0, "mine_at": "2026-12-19T09:00:00Z"},
            "y2": {"mine_fit": 6},
            "y3": {"mine_fit": False},
            "y4": {"mine": 1},
        },
    )
    assert [(c.id, c.score) for c in read_corrections(path)] == [("y1", 3), ("y4", 2)]


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"items": []}', '{"items": {"a": 1}}'])
def test_unreadable_tracking_means_no_corrections(tmp_path: Path, text: str) -> None:
    path = tmp_path / "t.json"
    assert read_corrections(path) == []
    path.write_text(text, encoding="utf-8")
    assert read_corrections(path) == []


def test_examples_name_the_person_the_score_the_ai_score_and_the_reason() -> None:
    cs = [Correction("a" * 16, 5, "it is my exact field", "t2"), Correction("b" * 16, 1, "", "t1")]
    out = examples_block(cs, PEOPLE, {"a" * 16: {"score": 1}})
    assert '"Azra Lab"' in out and "rated 5 of 5" in out and "the AI said 1 of 3" in out
    assert "it is my exact field" in out
    assert '"Bo Opp"' in out and "rated 1 of 5" in out and "no reason" in out
    assert out.index("Azra Lab") < out.index("Bo Opp")


def test_examples_skip_unknown_people_redact_and_cap() -> None:
    assert examples_block([], PEOPLE, {}) == ""
    assert examples_block([Correction("z" * 16, 2, "x", "t")], PEOPLE, {}) == ""
    c = Correction("a" * 16, 2, "mail me@example.com see https://x.org", "t")
    out = examples_block([c], PEOPLE, {})
    assert "@" not in out and "x.org" not in out
    many = {f"{n:016x}": Person(f"{n:016x}", {"name": f"P{n}"}) for n in range(MAX_EXAMPLES + 5)}
    cs = [Correction(pid, 2, "r", "t") for pid in many]
    assert examples_block(cs, many, {}).count("\n- ") + 1 == MAX_EXAMPLES


def test_the_rating_prompt_carries_the_examples_only_when_there_are_some() -> None:
    chunk = list(PEOPLE.values())
    assert "corrected" not in build_prompt(None, FIT, chunk)
    out = build_prompt(None, FIT, chunk, examples='- "Azra" rated 3')
    assert "corrected" in out and '- "Azra" rated 3' in out


def test_corrections_reach_the_rate_run_as_examples(world: World) -> None:
    pid = world.people[0].id
    world.corrections = [Correction(pid, 3, "exactly my area", "2026-12-19T10:00:00Z")]
    svc = world.service()
    svc.start_rate()
    svc.wait()
    prompts = [p for p in world.prompts if "You rate" in p]
    assert prompts and all("exactly my area" in p and "rated 3" in p for p in prompts)


# -- suggested profile edits --------------------------------------------------------------


def item(**kw: Any) -> dict[str, Any]:
    base = {
        "action": "add_interest",
        "kind": "area",
        "term": "metascience",
        "group": "Science of science",
        "reason": "You rated metascience people 3 twice.",
        "quote": "exactly my area",
    }
    return {**base, **kw}


def lines() -> list[tuple[Correction, Person, int | None]]:
    c = Correction("a" * 16, 3, "exactly my area", "t")
    return [(c, PEOPLE["a" * 16], 1)]


def test_the_correction_prompt_lists_the_corrections_and_current_terms() -> None:
    out = build_correction_prompt(lines(), FIT)
    assert "Azra Lab" in out and "exactly my area" in out and "the AI said 1" in out
    assert "moonlight" in out and "mineral" in out
    assert "<untrusted" in out.lower() or "untrusted" in out.lower()


def test_correction_items_need_a_quote_from_the_corrections_and_are_pending() -> None:
    raw = json.dumps(
        {
            "items": [
                item(),
                item(term="made up", quote="never said"),
                item(term="metascience", quote="Azra Lab"),  # a name in the lines counts
                item(term="moonlight"),  # already a term
            ]
        }
    )
    got = parse_correction_items(raw, lines(), FIT)
    assert [i["term"] for i in got] == ["metascience"]
    assert got[0]["source"] == CORRECTIONS_SOURCE and got[0]["status"] == "pending"
    assert got[0]["kind"] == "area"


def test_correction_items_reject_non_json_and_non_lists() -> None:
    with pytest.raises(SuggestError):
        parse_correction_items("nope", lines(), FIT)
    with pytest.raises(SuggestError):
        parse_correction_items('{"items": 3}', lines(), FIT)


def corrections_reply() -> str:
    return json.dumps({"items": [item()]})


def test_service_suggests_from_corrections_into_the_pending_list(world: World) -> None:
    world.people[0].data["topics"] = ["metascience"]
    world.corrections = [Correction(world.people[0].id, 3, "exactly my area", "t")]
    world.suggest_reply = corrections_reply()
    world.models = Models(suggest="s-model")
    svc = world.service()
    assert svc.start_suggest(from_corrections=True) is True
    svc.wait()
    state = svc.state()
    assert state["jobs"]["suggest"]["error"] is None
    assert world.models_asked == ["s-model"]
    sug = state["suggestions"]
    assert sug["model"] == "s-model"
    assert sug["profile_approved"] is False and sug["profile"] == ""
    assert [(i["term"], i["source"], i["status"]) for i in sug["items"]] == [
        ("metascience", CORRECTIONS_SOURCE, "pending")
    ]
    # asking again adds nothing new, and a dismissed one stays dismissed
    svc.apply([sug["items"][0]["id"]], "dismiss")
    svc.start_suggest(from_corrections=True)
    svc.wait()
    again = svc.state()["suggestions"]["items"]
    assert [i["status"] for i in again] == ["dismissed"]


def test_nothing_is_applied_to_the_fit_file_by_a_correction(world: World) -> None:
    before = world.fit.read_text(encoding="utf-8")
    world.corrections = [Correction(world.people[0].id, 3, "exactly my area", "t")]
    world.suggest_reply = corrections_reply()
    svc = world.service()
    svc.start_suggest(from_corrections=True)
    svc.wait()
    assert world.fit.read_text(encoding="utf-8") == before


def test_suggest_from_corrections_needs_corrections_and_a_runner(world: World) -> None:
    svc = world.service()
    svc.start_suggest(from_corrections=True)
    svc.wait()
    assert "Correct" in svc.state()["jobs"]["suggest"]["error"]
    world.corrections = [Correction(world.people[0].id, 3, "x", "t")]
    world.runner_missing = True
    svc.start_suggest(from_corrections=True)
    svc.wait()
    assert "claude" in svc.state()["jobs"]["suggest"]["error"]


def test_a_failing_model_is_an_error(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.corrections = [Correction(world.people[0].id, 3, "x", "t")]

    def boom(model: str) -> Any:
        def run(prompt: str, **_options: object) -> str:
            raise RunnerError("claude exited with status 1")

        return run

    monkeypatch.setattr(world, "runner", boom)
    svc = world.service()
    svc.start_suggest(from_corrections=True)
    svc.wait()
    assert "failed" in svc.state()["jobs"]["suggest"]["error"]


def test_a_materials_suggestion_keeps_pending_corrections_items(world: World) -> None:
    world.people[0].data["topics"] = ["metascience"]
    world.corrections = [Correction(world.people[0].id, 3, "exactly my area", "t")]
    world.suggest_reply = corrections_reply()
    svc = world.service()
    svc.start_suggest(from_corrections=True)
    svc.wait()
    upload(svc)
    world.suggest_reply = json.dumps(
        {
            "profile": "Drawn to brains.",
            "items": [
                {
                    "action": "add_exclusion",
                    "term": "geology",
                    "reason": "r",
                    "quote": "no rocks please",
                }
            ],
        }
    )
    svc.start_suggest()
    svc.wait()
    sug = svc.state()["suggestions"]
    assert sug["profile"] == "Drawn to brains."
    assert sorted(i["term"] for i in sug["items"]) == ["geology", "metascience"]
