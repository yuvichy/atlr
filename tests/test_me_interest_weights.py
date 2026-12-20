"""``atelier.me.areas``: the file the Settings page writes and the pipeline reads."""

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atelier.me import areas as iw

AREAS = [
    {"name": "Tide tables", "description": "moonlight", "weight": 1},
    {"name": "neuroscience", "weight": 0},
]
NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


def test_missing_file_is_empty(tmp_path: Path) -> None:
    found = iw.load_interest_weights(tmp_path / iw.FILE_NAME)
    assert found == iw.Interests([], [])
    doc = iw.read_document(tmp_path / iw.FILE_NAME)
    assert doc["areas"] == [] and doc["not_interested"] == [] and doc["updated"] is None
    assert doc["saved"] is False and doc["error"] == ""
    assert doc["limits"]["name"] == iw.MAX_NAME


def test_round_trip_and_documented_shape(tmp_path: Path) -> None:
    path = tmp_path / "sub" / iw.FILE_NAME
    saved = iw.save_interest_weights(path, AREAS, ["marketing"], NOW)
    assert saved.areas == [iw.Area("Tide tables", 1.0, "moonlight"), iw.Area("neuroscience", 0.0)]
    assert iw.load_interest_weights(path) == saved
    on_disk = json.loads(path.read_text())
    assert on_disk["not_interested"] == ["marketing"]
    assert on_disk["updated"] == "2026-12-19T18:00:00+00:00"
    assert on_disk["areas"][1] == {"name": "neuroscience", "description": "", "weight": 0.0}
    assert iw.read_document(path)["updated"] == on_disk["updated"]


def test_clock_default_and_rounding(tmp_path: Path) -> None:
    path = tmp_path / iw.FILE_NAME
    iw.save_interest_weights(path, [{"name": "a", "weight": 0.3333}], [])
    assert json.loads(path.read_text())["areas"][0]["weight"] == 0.33
    assert json.loads(path.read_text())["updated"]


def test_text_is_tidied() -> None:
    got = iw.parse_areas([{"name": "  Tide \t tables ", "weight": 1, "description": " a \n b "}])
    assert got == [iw.Area("Tide tables", 1.0, "a b")]


@pytest.mark.parametrize(
    "raw",
    [
        "x",
        {"name": "a"},
        ["x"],
        [{"name": "a"}],
        [{"weight": 1}],
        [{"name": "a", "weight": 1, "extra": 1}],
        [{"name": 3, "weight": 1}],
        [{"name": "", "weight": 1}],
        [{"name": "a\x00b", "weight": 1}],
        [{"name": "x" * (iw.MAX_NAME + 1), "weight": 1}],
        [{"name": "a", "weight": 1, "description": 3}],
        [{"name": "a", "weight": 1, "description": "x" * (iw.MAX_DESCRIPTION + 1)}],
        [{"name": "a", "weight": True}],
        [{"name": "a", "weight": "1"}],
        [{"name": "a", "weight": 1.5}],
        [{"name": "a", "weight": -0.1}],
        [{"name": "A", "weight": 1}, {"name": "a", "weight": 0}],
        [{"name": str(n), "weight": 1} for n in range(iw.MAX_AREAS + 1)],
    ],
)
def test_bad_areas(raw: object) -> None:
    with pytest.raises(iw.InterestWeightsError):
        iw.parse_areas(raw)


@pytest.mark.parametrize(
    "raw",
    ["x", [3], [""], ["a", "A"], [str(n) for n in range(iw.MAX_AVOID + 1)]],
)
def test_bad_avoid(raw: object) -> None:
    with pytest.raises(iw.InterestWeightsError):
        iw.parse_avoid(raw)


def test_save_rejects_before_writing(tmp_path: Path) -> None:
    path = tmp_path / iw.FILE_NAME
    with pytest.raises(iw.InterestWeightsError):
        iw.save_interest_weights(path, AREAS, "nope")
    assert not path.exists()


def test_hand_written_file_without_optional_keys(tmp_path: Path) -> None:
    path = tmp_path / iw.FILE_NAME
    path.write_text('{"areas": [{"name": "a", "weight": 1}]}')
    assert iw.load_interest_weights(path) == iw.Interests([iw.Area("a", 1.0)], [])


@pytest.mark.parametrize("text", ["{", "[]", '{"nope": 1}', '{"areas": [{"name": "a"}]}'])
def test_corrupt_file_raises_for_pipeline_and_is_an_error_on_the_page(
    tmp_path: Path, text: str
) -> None:
    """D059, turned round: the page used to read such a file as "never saved" and offer a
    stand-in, whose first change replaced the real file. It now says what is wrong, and neither
    a save nor the rating step's seed touches the file."""
    path, profile = tmp_path / iw.FILE_NAME, tmp_path / "fit-profile.md"
    path.write_text(text)
    profile.write_text("## Research areas\n- **Kites**: how they fly\n")
    with pytest.raises(iw.InterestWeightsError):
        iw.load_interest_weights(path)
    doc = iw.read_document(path, profile)
    assert doc["areas"] == [] and doc["error"] and doc["saved"] is True
    with pytest.raises(iw.InterestWeightsError, match="not saved"):
        iw.save_interest_weights(path, AREAS, [])
    with contextlib.suppress(iw.InterestWeightsError):  # refused, or only what can be read
        iw.ensure_areas(path, profile)
    assert path.read_text() == text


def test_D059_settings_show_what_the_rater_uses(tmp_path: Path) -> None:
    """D059: one reader. A file seeded from the profile holds topics to avoid that are whole
    clauses; the page refused those and showed other areas at other weights."""
    path, profile = tmp_path / iw.FILE_NAME, tmp_path / "fit-profile.md"
    long = "Bench work that is only assays, with no question of its own and nobody to ask about it"
    profile.write_text(
        f"## Research areas\n- **Kites**: how they fly\n- **Tides**: when\n## Not interested\n- {long}\n"
    )
    before = iw.read_document(path, profile)  # no file yet: the seed the next rating would write
    assert before["saved"] is False and not path.exists()
    used = iw.ensure_areas(path, profile)
    shown = iw.read_document(path, profile)
    assert used is not None and shown["saved"] is True and shown["error"] == ""
    for doc in (before, shown):
        assert doc["areas"] == used["areas"] and doc["not_interested"] == [long]
    # and a change on the page keeps everything else
    shown["areas"][0]["weight"] = 0.33
    iw.save_interest_weights(path, shown["areas"], shown["not_interested"], NOW)
    after = iw.load_areas(path)
    assert after is not None and after["areas"][1:] == used["areas"][1:]
    assert after["areas"][0]["weight"] == 0.33 and after["not_interested"] == [long]


def test_a_file_written_by_hand_needs_no_version_but_never_another_one(tmp_path: Path) -> None:
    path = tmp_path / iw.FILE_NAME
    path.write_text('{"areas": [{"name": "a", "weight": 1}]}')
    doc = iw.read_document(path)
    assert doc["error"] == "" and doc["areas"] == iw.load_areas(path)["areas"]  # type: ignore[index]
    path.write_text('{"version": 9, "areas": [{"name": "a", "weight": 1}]}')
    assert "another version" in iw.read_document(path)["error"]
    assert iw.load_areas(path) is None


def test_non_text_updated_reads_as_never(tmp_path: Path) -> None:
    path = tmp_path / iw.FILE_NAME
    path.write_text('{"version": 1, "areas": [], "updated": 5}')
    assert iw.read_document(path)["updated"] is None
