"""What you say about the learned order (DESIGN.md 68) in the tracking file: what the server takes, and
that a window which does not know it never erases it."""

import json
from pathlib import Path
from typing import Any

import pytest

from atelier.server import LEARNED_LIMITS, TrackingStore, readable_state, validate_state

AT = "2026-12-23T01:02:03.004Z"
SAID = {"at": AT, "was": "you put birdsong above tides", "text": ""}
LEARNED = {"run:a1": {"at": AT}, "said:b2": SAID}


def state(**more: Any) -> dict[str, Any]:
    return {"version": 2, "items": {"lab:c": {"star": True}}, "manual": [], **more}


def store_at(tmp_path: Path) -> TrackingStore:
    return TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")


def test_it_is_kept_as_it_was_sent() -> None:
    assert validate_state(state(learned=LEARNED)) == state(learned=LEARNED)
    assert validate_state(state(learned={})) == state(learned={})


@pytest.mark.parametrize(
    "learned",
    [
        [],
        None,
        {"other": {"at": AT}},
        {"": {"at": AT}},
        {"run:a": 3},
        {"run:a": {}},
        {"run:a": {"at": "soon"}},
        {"run:a": {"at": AT, "text": "x"}},
        {"said:a": {"at": AT, "was": "x"}},
        {"said:a": {**SAID, "text": "y" * (LEARNED_LIMITS["text"] + 1)}},
        {f"run:{n}": {"at": AT} for n in range(LEARNED_LIMITS["entries"] + 1)},
    ],
)
def test_a_bad_one_is_refused(learned: Any) -> None:
    with pytest.raises(ValueError, match=r"\w"):
        validate_state(state(learned=learned))


def test_a_window_that_does_not_know_it_never_erases_it(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    store.write(state(learned=LEARNED))
    store.write(state(order={}))
    assert store.read() == state(learned=LEARNED, order={})
    store.write(state(learned={}))
    assert store.read() == state(learned={}, order={})


def test_a_damaged_one_is_left_out_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = store_at(tmp_path)
    store.path.parent.mkdir(parents=True)
    for bad, kept in (({"run:a": 3, **LEARNED}, {"learned": LEARNED}), (5, {})):
        store.path.write_text(json.dumps(state(order={}, learned=bad)), encoding="utf-8")
        assert store.read() == state(order={}, **kept) and store.notices == []
        assert "what you said about the learned order could not be read" in capsys.readouterr().err


# ---- for the refresh ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [5, "x", [], {"said:x": 5}, {"said:x": {"at": AT, "text": "no was"}}, {"run:x": {"at": "no"}}],
)
def test_the_refresh_reads_around_a_damaged_word_about_the_order(tmp_path: Path, bad: Any) -> None:
    path = tmp_path / "tracking.json"
    path.write_text(json.dumps(state(learned=bad)), encoding="utf-8")
    assert readable_state(path)["learned"] == {}
    if isinstance(bad, dict):
        path.write_text(json.dumps(state(learned={**bad, **LEARNED})), encoding="utf-8")
        assert readable_state(path)["learned"] == LEARNED


def test_the_refresh_reads_around_every_damaged_part(tmp_path: Path) -> None:
    path = tmp_path / "tracking.json"
    assert readable_state(path) == {"items": {}, "order": {}, "learned": {}}
    move = {"after": ["^"], "at": AT}
    raw = {
        "version": 2,
        "statuses": 3,
        "items": {"a": {"star": True}, "b": 5, "c": {"star": "yes"}, "d": {"level": "emailed"}},
        "order": {"starred": {"a": move, "b": {"after": [], "at": AT}}, "none:all": 7, "": {}},
    }
    path.write_text(json.dumps(raw), encoding="utf-8")
    got = readable_state(path)
    assert set(got["items"]) == {"a", "d"} and got["items"]["a"]["star"] is True
    assert got["order"] == {"starred": {"a": move}}
    path.write_text(json.dumps({"items": [], "order": 3}), encoding="utf-8")
    assert readable_state(path) == {"items": {}, "order": {}, "learned": {}}
    own = {"statuses": {"out": ["waiting"], "app": []}, "items": {"a": {"level": "waiting"}}}
    path.write_text(json.dumps(own), encoding="utf-8")
    assert set(readable_state(path)["items"]) == {"a"}  # a status of your own is no damage


@pytest.mark.parametrize("text", ["{", "[1]", '"x"'])
def test_a_file_that_is_no_state_is_an_error_before_anything_is_asked(
    tmp_path: Path, text: str
) -> None:
    path = tmp_path / "tracking.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=r"\w"):
        readable_state(path)
