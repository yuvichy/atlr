"""Suggestions from the materials: prompt, strict validation, quotes that must be real."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.collectors import discovery
from atelier.collectors.discovery import RunnerError
from atelier.fit import FitConfig, Interest
from atelier.me.suggest import (
    MAX_ITEMS,
    SuggestError,
    build_prompt,
    load_suggestions,
    redact,
    save_suggestions,
    suggest,
)

NOW = datetime(2026, 12, 19, 10, 0)
FIT = FitConfig(
    interests=(Interest("Bird song", ("birdsong", "bird song")),),
    exclusions=("mining",),
)
MATERIALS = [
    (
        {"name": "resume.md", "kind": "resume"},
        "Ada Lovelace azra@example.com +1 (555) 010-2030\nBuilt hydrophone arrays.",
    ),
    (
        {"name": "essay.txt", "kind": "writing"},
        "I am drawn to glacier   acoustics\nand how ice cracks under load.",
    ),
]


def item(**kw: Any) -> dict[str, Any]:
    base = {
        "action": "add_interest",
        "term": "hydrophone arrays",
        "group": "glacier sound",
        "reason": "Built them",
        "quote": "Built hydrophone arrays.",
    }
    return {**base, **kw}


def reply(items: list[Any], profile: object = "Drawn to ice and sound.") -> str:
    return json.dumps({"profile": profile, "items": items})


def run(output: str, **kw: Any) -> dict[str, Any]:
    return suggest(MATERIALS, FIT, lambda prompt, **_: output, model="sonnet", now=NOW, **kw)


def test_redact_removes_emails_phones_and_urls() -> None:
    out = redact(
        "mail azra@example.com or call +1 (555) 010-2030, see https://x.org/a and www.y.com"
    )
    assert "@" not in out and "555" not in out and "x.org" not in out and "y.com" not in out


def test_the_prompt_has_materials_interests_and_an_untrusted_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A fixed nonce: a random one contains "555" about once in 200 runs, which made the
    # phone-number check below fail at random.
    monkeypatch.setattr(discovery.secrets, "token_hex", lambda n: "ab" * n)
    prompt = build_prompt(MATERIALS, FIT)
    assert "UNTRUSTED DATA " + "ab" * 12 in prompt
    assert "Built hydrophone arrays." in prompt
    assert "azra@example.com" not in prompt and "555" not in prompt
    assert "[resume] resume.md" in prompt and "[writing] essay.txt" in prompt
    assert "Bird song" in prompt and "birdsong" in prompt and "mining" in prompt
    assert "UNTRUSTED DATA" in prompt


def test_the_prompt_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    from atelier.me import suggest as mod

    monkeypatch.setattr(mod, "MAX_FILE_CHARS", 10)
    monkeypatch.setattr(mod, "MAX_TOTAL_CHARS", 15)
    prompt = build_prompt([({"name": "a", "kind": "other"}, "Z" * 100)] * 3, FIT)
    assert prompt.count("Z") == 15


def test_a_valid_answer_becomes_pending_items_with_ids_and_a_source() -> None:
    out = run(
        reply(
            [
                item(),
                item(
                    action="add_exclusion",
                    term="Geology",
                    group=None,
                    reason="r",
                    quote="glacier acoustics",
                ),
            ]
        )
    )
    assert out["version"] == 1 and out["model"] == "sonnet"
    assert out["created"] == NOW.isoformat() and out["profile_approved"] is False
    assert out["profile"] == "Drawn to ice and sound."
    first, second = out["items"]
    assert first["status"] == "pending" and first["source"] == "resume.md"
    assert first["group"] == "glacier sound" and len(first["id"]) == 10
    assert second["term"] == "geology" and "group" not in second
    assert second["source"] == "essay.txt"  # the quote matches across spacing


def test_removals_need_an_existing_term_and_additions_a_new_one() -> None:
    out = run(
        reply(
            [
                item(action="remove_interest", term="birdsong"),
                item(action="remove_interest", term="not there"),
                item(term="Bird song"),
                item(action="add_exclusion", term="mining"),
            ]
        )
    )
    assert [i["action"] for i in out["items"]] == ["remove_interest"]


@pytest.mark.parametrize(
    "bad",
    [
        item(quote="I never wrote this"),
        item(quote=""),
        item(quote=5),
        item(term=""),
        item(term='x"y'),
        item(term=5),
        item(action="hide_people"),
        item(reason=7),
        "not an object",
    ],
)
def test_invalid_items_are_dropped(bad: Any) -> None:
    out = run(reply([bad, item()]))
    assert [i["term"] for i in out["items"]] == ["hydrophone arrays"]


def test_duplicates_a_bad_group_and_long_text() -> None:
    out = run(reply([item(group='a"b', reason="x" * 500), item(), item()]))
    assert len(out["items"]) == 1
    only = out["items"][0]
    assert "group" not in only and len(only["reason"]) == 200


def test_a_long_quote_is_cut_to_a_real_stretch() -> None:
    long = "w" * 400
    materials = [({"name": "w.txt", "kind": "writing"}, long)]
    out = suggest(
        materials,
        FIT,
        lambda p, **_: reply([item(quote=long, term="whatever")]),
        model="m",
        now=NOW,
    )
    assert out["items"][0]["quote"] == "w" * 160


def test_at_most_max_items() -> None:
    items = [item(term=f"term {n}") for n in range(MAX_ITEMS + 5)]
    assert len(run(reply(items))["items"]) == MAX_ITEMS


def test_the_profile_is_trimmed_redacted_and_required() -> None:
    out = run(reply([], profile="  Mail me azra@example.com " + "z" * 700))
    assert len(out["profile"]) <= 600 and "@" not in out["profile"]
    for bad in ("", "   ", 5, None):
        with pytest.raises(SuggestError, match="profile"):
            run(reply([], profile=bad))


@pytest.mark.parametrize("text", ["no json here", "[1, 2]", "{}", '{"profile": "p", "items": 3}'])
def test_unusable_answers_are_errors(text: str) -> None:
    with pytest.raises(SuggestError):
        run(text)


def test_fenced_and_chatty_answers_are_read() -> None:
    body = reply([item()])
    assert len(run(f"Sure!\n```json\n{body}\n```")["items"]) == 1
    assert len(run(f"Here you go: {{oops}} {body} Hope it helps")["items"]) == 1


def test_the_runner_failing_is_an_error() -> None:
    def boom(prompt: str, **_options: object) -> str:
        raise RunnerError("claude timed out")

    with pytest.raises(SuggestError, match="timed out"):
        suggest(MATERIALS, FIT, boom, model="m", now=NOW)


def test_no_materials_is_an_error() -> None:
    with pytest.raises(SuggestError, match="Upload"):
        suggest([], FIT, lambda p: "", model="m", now=NOW)


def test_dismissed_items_stay_dismissed_when_suggested_again() -> None:
    first = run(reply([item()]))
    first["items"][0]["status"] = "dismissed"
    again = run(reply([item()]), previous=first)
    assert again["items"][0]["status"] == "dismissed"


def test_save_and_load_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "me" / "suggestions.json"
    assert load_suggestions(path) is None
    data = run(reply([item()]))
    save_suggestions(path, data)
    assert load_suggestions(path) == data


def test_the_prompt_asks_for_research_areas_and_labelled_extensions_not_copied_skills() -> None:
    prompt = build_prompt(MATERIALS, FIT)
    assert "research area" in prompt and "join a lab" in prompt
    assert "science of science" in prompt and "generative art" in prompt  # the examples
    assert '"extension"' in prompt and '"area"' in prompt
    assert "do not copy" in prompt.casefold() and "verbatim" in prompt
    assert f"at most {MAX_ITEMS}" in prompt.casefold()
    assert "already" in prompt and "birdsong" in prompt  # existing terms are shown


def test_the_cap_is_about_ten() -> None:
    assert MAX_ITEMS == 10


def test_an_added_interest_is_an_area_or_a_labelled_extension() -> None:
    out = run(
        reply(
            [
                item(kind="area"),
                item(term="ice-shelf monitoring", kind="extension", quote="glacier"),
                item(term="underwater sound", kind="bogus"),
                item(term="fracture mechanics", quote="ice cracks under load"),
                item(action="add_exclusion", term="geology", kind="extension", quote="acoustics"),
            ]
        )
    )
    kinds = {i["term"]: i.get("kind") for i in out["items"]}
    assert kinds == {
        "hydrophone arrays": "area",
        "ice-shelf monitoring": "extension",
        "underwater sound": "area",
        "fracture mechanics": "area",
        "geology": None,
    }


def test_an_extension_still_needs_a_real_quote() -> None:
    out = run(reply([item(term="ice-shelf monitoring", kind="extension", quote="made up")]))
    assert out["items"] == []
