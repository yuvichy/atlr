"""``atelier.me.about``: the summary of your own words on the You page (invented text)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from atelier.me.about import MAX_TEXT, confirm_about, read_about, sections

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
TEXT = """# A page about kites
A line before any heading.

## 1. Kites they cannot stop drawing
- Do kites think? [S] They built **three** kites. [I] It is the same question as tides.
- Tides as music. [S, added 2026-11-03]

## 2. How they like a harbor
- Likes [S]: `boats`, long walks.
[S]: `rowing`, small crews.
- [S] "a place that ships"

## 3. Nothing here

## 4. Still open [I]
- Which kite first?
"""


def test_each_heading_gives_the_lead_of_its_points() -> None:
    got = sections(TEXT)
    assert [s["title"] for s in got] == [
        "Kites you cannot stop drawing",
        "How you like a harbor",
    ]
    first, second = got[0]["points"], got[1]["points"]
    assert [p["lead"] for p in first] == ["Do kites think?", "Tides as music"]
    assert (
        first[0]["text"]
        == "Do kites think? They built three kites. It is the same question as tides."
    )
    assert [p["lead"] for p in second] == [
        "Likes: boats, long walks.",
        ": rowing, small crews.",
        '"a place that ships"',
    ]


def test_a_very_long_point_is_cut_at_a_word() -> None:
    got = sections("## Likes\n- " + "kite " * 200)[0]["points"][0]["lead"]
    assert len(got) <= MAX_TEXT + 1 and got.endswith("kite…")


def test_confirming_holds_for_the_words_you_saw(tmp_path: Path) -> None:
    root, file = tmp_path / "me", tmp_path / "interests.md"
    assert read_about(root, file) is None  # no summary
    file.write_text("no headings", encoding="utf-8")
    assert read_about(root, file) is None  # nothing to show
    key = _key_of(file)
    with pytest.raises(ValueError, match="nothing to confirm"):
        confirm_about(root, file, key, NOW)
    file.write_text(TEXT, encoding="utf-8")
    doc = read_about(root, file)
    assert doc is not None and doc["confirmed"] is None
    out = confirm_about(root, file, doc["key"], NOW)
    assert out["confirmed"] == NOW.isoformat()
    file.write_text(TEXT.replace("kites think", "kites sing"), encoding="utf-8")
    changed = read_about(root, file)
    assert changed is not None and changed["confirmed"] is None  # new words, asked again
    with pytest.raises(ValueError, match="has changed"):
        confirm_about(root, file, doc["key"], NOW)


def _key_of(file: Path) -> str:
    import hashlib

    return hashlib.sha256(file.read_bytes()).hexdigest()[:16]
