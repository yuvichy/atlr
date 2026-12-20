"""The interest-areas config: seeding from fit-profile.md, strict loading, the rubric text."""

import json
import stat
from pathlib import Path

import pytest

from atelier.me.areas import (
    MAX_DESCRIPTION,
    MAX_NAME,
    areas_text,
    ensure_areas,
    is_exclusion,
    load_areas,
    seed_from_profile,
    whole_names,
)

PROFILE = """# Notes

## Research areas

- **Topic A**: x, y.
- **Topic B**, near the edge of A:
  - sub-point one;
  - sub-point two.
- **Topic C.**
- Whatever lies close to these.

## Not interested
- Topic Z with no angle on A.
  - a sub-bullet that is ignored

## Kind of work
- building
"""


def test_seed_reads_areas_descriptions_and_avoid_list() -> None:
    got = seed_from_profile(PROFILE)
    names = [a["name"] for a in got["areas"]]
    assert names == [
        "Topic A",
        "Topic B",
        "Topic C",
        "Whatever lies close to these",
    ]
    assert got["areas"][0]["description"] == "x, y."
    assert "sub-point one" in got["areas"][1]["description"]
    assert "sub-point two" in got["areas"][1]["description"]
    assert all(a["weight"] == 1.0 for a in got["areas"])
    assert got["not_interested"] == ["Topic Z with no angle on A."]


REMARKS = [
    "The point of this list: it is only about lab benches, never about topic A.",
    "Note: this list is short on purpose.",
    "Why: none of it has an angle on A.",
    "This means that topic B still counts.",
    "In other words, only what has no angle on A.",
    "Do not miss topic C because of it.",
    "Don\u2019t skip any of it.",
]
TOPICS = [
    "Topic Z with no angle on A.",
    "Wet lab: pipetting, assays",
    "lab work that is only assays, never models",
    "Point processes",
    "Notebook design",
    "the history of rules",
]


@pytest.mark.parametrize("text", REMARKS)
def test_a_remark_on_the_list_is_no_exclusion(text: str) -> None:
    assert not is_exclusion(text)


@pytest.mark.parametrize("text", TOPICS)
def test_a_topic_is_an_exclusion(text: str) -> None:
    assert is_exclusion(text)


def test_remarks_are_not_seeded_and_not_shown_but_stay_stored(tmp_path: Path) -> None:
    remark, topic = REMARKS[0], TOPICS[0]
    text = f"## Research areas\n- **Topic A**: x\n\n## Not interested\n- {topic}\n- {remark}\n"
    assert seed_from_profile(text)["not_interested"] == [topic]
    # a file seeded before keeps the line, so nobody is rated again; the page leaves it out
    stored = {"areas": [], "not_interested": [topic, remark]}
    assert whole_names(stored, _write(tmp_path / "p.md", text))["not_interested"] == [topic]
    assert stored["not_interested"] == [topic, remark] and remark in areas_text(stored)


def test_ensure_seeds_once_privately_then_keeps_user_edits(tmp_path: Path) -> None:
    profile, path = tmp_path / "fit-profile.md", tmp_path / "me" / "areas.json"
    assert ensure_areas(path, profile) is None  # nothing to seed from
    profile.write_text(PROFILE, encoding="utf-8")
    first = ensure_areas(path, profile)
    assert first is not None and len(first["areas"]) == 4
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    raw = json.loads(path.read_text())
    raw["areas"][0]["weight"] = 0.25
    path.write_text(json.dumps(raw))
    again = ensure_areas(path, profile)
    assert again is not None and again["areas"][0]["weight"] == 0.25


def test_an_empty_profile_seeds_nothing(tmp_path: Path) -> None:
    profile = tmp_path / "p.md"
    profile.write_text("# nothing here\n", encoding="utf-8")
    assert ensure_areas(tmp_path / "a.json", profile) is None
    assert not (tmp_path / "a.json").exists()


def test_load_drops_bad_entries_and_damaged_files(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    assert load_areas(path) is None
    path.write_text("{oops", encoding="utf-8")
    assert load_areas(path) is None
    good = {"name": "Topic", "description": "words", "weight": 0.5}
    bad = [
        {"name": "", "description": "", "weight": 0.5},
        {"name": "x", "description": "", "weight": 2},
        {"name": "x", "description": "", "weight": True},
        {"name": "x", "description": 3, "weight": 0.5},
        "nope",
    ]
    path.write_text(
        json.dumps({"version": 1, "areas": [good, *bad], "not_interested": ["a", 3, " "]}),
        encoding="utf-8",
    )
    got = load_areas(path)
    assert got is not None and got["areas"] == [good]
    assert got["not_interested"] == ["a"]
    path.write_text(json.dumps({"version": 1, "areas": [good]}), encoding="utf-8")
    loaded = load_areas(path)
    assert loaded is not None and loaded["not_interested"] == []
    path.write_text(json.dumps({"version": 1, "areas": "x"}), encoding="utf-8")
    assert load_areas(path) is None


def test_areas_text_lists_weights_and_avoid() -> None:
    text = areas_text(
        {
            "areas": [{"name": "Topic", "description": "words", "weight": 0.5}],
            "not_interested": ["tourism"],
        }
    )
    assert "Topic (weight 0.5): words" in text and "Not interested: tourism" in text
    bare = areas_text(
        {"areas": [{"name": "Q", "description": "", "weight": 1.0}], "not_interested": []}
    )
    assert "- Q (weight 1)" in bare and "Not interested" not in bare


def test_seeded_names_and_descriptions_respect_the_loader_caps(tmp_path: Path) -> None:
    long_name, long_desc = "N" * 90, "d" * 500
    text = f"## Research areas\n- **{long_name}**: {long_desc}\n"
    seeded = seed_from_profile(text)
    assert len(seeded["areas"][0]["name"]) == MAX_NAME
    assert len(seeded["areas"][0]["description"]) == MAX_DESCRIPTION
    path = tmp_path / "a.json"
    assert ensure_areas(path, _write(tmp_path / "p.md", text)) is not None  # it loads back


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_the_loader_rejects_over_long_names_and_descriptions(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    ok = {"name": "n" * MAX_NAME, "description": "d" * MAX_DESCRIPTION, "weight": 1}
    too_long_name = {"name": "n" * (MAX_NAME + 1), "description": "", "weight": 1}
    too_long_desc = {"name": "x", "description": "d" * (MAX_DESCRIPTION + 1), "weight": 1}
    path.write_text(json.dumps({"version": 1, "areas": [ok, too_long_name, too_long_desc]}))
    got = load_areas(path)
    assert got is not None and len(got["areas"]) == 1
