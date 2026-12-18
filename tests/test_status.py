"""``local/status.json``: the work report the Status tab shows and the verified deadlines the
Deadlines tab pins. Read leniently: a missing file, bad JSON or a bad section never breaks the
page; each problem is named instead."""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.status import MAX_STATUS_BYTES, load_status

GOOD: dict[str, Any] = {
    "version": 1,
    "updated": "2026-11-06T08:25:00-06:00",
    "needs_you": [
        {"title": "Rope", "text": "buy forty meters."},
        {
            "title": "Paint the boat",
            "text": "two coats, blue.",
            "later": True,
            "optional": True,
            "first_step": "open `paint.txt`.",
        },
    ],
    "did": [{"when": "Nov 4–5", "items": ["Mended the sail.", "Oiled the winch."]}],
    "weak": {"note": "on the workbench", "items": ["The bell."]},
    "setup": [{"label": "Knots", "path": "~/harbor/knots.md"}],
    "details": [{"label": "Log", "path": "~/harbor/log.md"}],
    "deadlines": {
        "recommendation": "Row to the lighthouse first.",
        "aside": "The autumn regatta is over.",
        "verified": [
            {
                "id": "abc123",
                "short": "Lantern Week",
                "date": "2027-03-02",
                "confirmed": True,
                "mentor": "no",
                "note": "Bring a lantern",
            },
            {"id": "def456", "mentor": "yes"},
        ],
    },
}


def write(tmp_path: Path, payload: Any) -> Path:
    path = tmp_path / "status.json"
    text = payload if isinstance(payload, str) else json.dumps(payload)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_good_file_is_read_whole(tmp_path: Path) -> None:
    out = load_status(write(tmp_path, GOOD))
    assert out["state"] == "ok"
    assert out["problems"] == []
    assert out["updated"] == "2026-11-06T08:25:00-06:00"
    assert out["needs_you"][0] == {
        "title": "Rope",
        "text": "buy forty meters.",
        "later": False,
        "optional": False,
        "first_step": "",
    }
    assert out["needs_you"][1]["later"] is True
    assert out["needs_you"][1]["first_step"] == "open `paint.txt`."
    assert out["did"] == GOOD["did"]
    assert out["weak"] == GOOD["weak"]
    assert out["setup"] == GOOD["setup"]
    assert out["details"] == GOOD["details"]
    v = out["deadlines"]["verified"]
    assert v[0] == GOOD["deadlines"]["verified"][0]
    assert v[1] == {
        "id": "def456",
        "short": "",
        "date": "",
        "confirmed": True,
        "mentor": "yes",
        "note": "",
    }
    assert out["deadlines"]["recommendation"] == "Row to the lighthouse first."


def test_a_missing_file_says_so(tmp_path: Path) -> None:
    out = load_status(tmp_path / "status.json")
    assert out["state"] == "missing"
    assert out["needs_you"] == [] and out["deadlines"]["verified"] == []


@pytest.mark.parametrize("text", ["{broken", "[]", '"text"', '{"a": NaN}', '{"a":1,"a":2}'])
def test_unreadable_json_is_invalid_with_a_reason(tmp_path: Path, text: str) -> None:
    out = load_status(write(tmp_path, text))
    assert out["state"] == "invalid"
    assert out["error"]
    assert out["did"] == []


def test_a_newer_version_is_invalid(tmp_path: Path) -> None:
    out = load_status(write(tmp_path, {**GOOD, "version": 2}))
    assert out["state"] == "invalid"
    assert "version" in out["error"]


def test_an_oversized_file_is_not_read(tmp_path: Path) -> None:
    path = write(tmp_path, "x" * (MAX_STATUS_BYTES + 1))
    out = load_status(path)
    assert out["state"] == "invalid"
    assert "too large" in out["error"]


def test_a_symlink_is_not_followed(tmp_path: Path) -> None:
    real = write(tmp_path, GOOD)
    link = tmp_path / "link.json"
    link.symlink_to(real)
    assert load_status(link)["state"] == "invalid"


def test_bad_sections_and_entries_are_dropped_and_named(tmp_path: Path) -> None:
    bad = {
        **GOOD,
        "needs_you": [{"title": "ok", "text": "fine"}, {"title": 3}, "loose text"],
        "did": "not a list",
        "weak": {"items": ["a", 4]},
        "setup": [{"label": "no path"}],
        "deadlines": {
            "verified": [
                {"id": "x", "date": "2027-02-30"},
                {"id": "y", "mentor": "maybe"},
                {"short": "no id"},
            ],
            "recommendation": 5,
        },
        "surprise": True,
    }
    out = load_status(write(tmp_path, bad))
    assert out["state"] == "ok"
    assert [n["title"] for n in out["needs_you"]] == ["ok"]
    assert out["did"] == []
    assert out["weak"]["items"] == ["a"]
    assert out["setup"] == []
    assert out["deadlines"]["verified"] == []
    assert out["deadlines"]["recommendation"] == ""
    joined = " | ".join(out["problems"])
    for word in (
        "needs_you 2",
        "needs_you 3",
        "did",
        "weak",
        "setup 1",
        "verified 1",
        "verified 2",
    ):
        assert word in joined
    assert "recommendation" in joined
    assert "surprise" in joined


def test_text_is_cleaned_and_capped(tmp_path: Path) -> None:
    payload = {
        "version": 1,
        "needs_you": [{"title": "a" + chr(0x202E) + "b", "text": "x" * 5000}],
        "weak": {"items": ["line\nbreak"]},
    }
    out = load_status(write(tmp_path, payload))
    assert out["needs_you"][0]["title"] == "ab"
    assert len(out["needs_you"][0]["text"]) == 2000
    assert out["weak"]["items"] == ["line break"]


def test_long_lists_are_capped(tmp_path: Path) -> None:
    payload = {"version": 1, "weak": {"items": [str(n) for n in range(150)]}}
    out = load_status(write(tmp_path, payload))
    assert len(out["weak"]["items"]) == 100
    assert any("weak" in p and "100" in p for p in out["problems"])


def test_updated_falls_back_to_the_file_time(tmp_path: Path) -> None:
    path = write(tmp_path, {"version": 1})
    stamp = datetime(2026, 12, 18, 9, 30).timestamp()
    os.utime(path, (stamp, stamp))
    out = load_status(path)
    assert out["updated"].startswith("2026-12-18T09:30")


def test_a_bad_updated_value_falls_back_too(tmp_path: Path) -> None:
    out = load_status(write(tmp_path, {"version": 1, "updated": "yesterday"}))
    assert out["updated"][:4].isdigit()
    assert any("updated" in p for p in out["problems"])


def test_wrong_shapes_everywhere_are_named(tmp_path: Path) -> None:
    payload = {"version": 1, "updated": 5, "did": ["x"], "weak": [], "deadlines": []}
    out = load_status(write(tmp_path, payload))
    joined = " | ".join(out["problems"])
    for word in ("updated", "did 1", "weak", "deadlines"):
        assert word in joined
    assert out["did"] == [] and out["deadlines"]["verified"] == []


def test_unknown_section_names_are_cleaned_and_capped_in_problems(tmp_path: Path) -> None:
    payload = {"version": 1, "x" + chr(0x202E) + "y" * 900: 1}
    problems = load_status(write(tmp_path, payload))["problems"]
    assert len(problems) == 1
    assert chr(0x202E) not in problems[0]
    assert problems[0].startswith("x" + "y" * 299 + ": not a known section")
