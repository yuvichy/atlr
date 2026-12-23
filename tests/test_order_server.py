"""Your own order of the labs (DESIGN.md 66) in the tracking file: what the server takes, and that a
window which does not know it never erases it. The page's half is tests/test_order_browser.py."""

import json
from pathlib import Path
from typing import Any

import pytest

from atelier import pipeline
from atelier.faculty_check import tracked_ids
from atelier.people_dedupe import said_same
from atelier.server import ORDER_LIMITS, StaleRevision, TrackingStore, validate_state

MOVE = {"after": ["lab:b", "lab:a", "^"], "at": "2026-12-23T01:02:03.004Z"}
ORDER = {"field:ai": {"lab:c": MOVE}, "groups:field": {"art": {"after": ["^"], "at": "2026-12-23"}}}


def state(**more: Any) -> dict[str, Any]:
    return {"version": 2, "items": {"lab:c": {"star": True}}, "manual": [], **more}


def store_at(tmp_path: Path) -> TrackingStore:
    return TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")


def test_an_order_is_kept_as_it_was_sent() -> None:
    assert validate_state(state(order=ORDER)) == state(order=ORDER)
    assert validate_state(state(order={})) == state(order={})


@pytest.mark.parametrize(
    "order",
    [
        [],
        None,
        {"": {}},
        {"x" * 201: {}},
        {"l": []},
        {"l": {"": MOVE}},
        {"l": {"a": []}},
        {"l": {"a": {**MOVE, "by": "me"}}},
        {"l": {"a": {"at": MOVE["at"]}}},
        {"l": {"a": {"after": ["b"]}}},
        {"l": {"a": {"after": ["b"], "at": "soon"}}},
        {"l": {"a": {"after": [], "at": MOVE["at"]}}},
        {"l": {"a": {"after": ["b"] * 6, "at": MOVE["at"]}}},
        {"l": {"a": {"after": [3], "at": MOVE["at"]}}},
        {"l": {"a": {"after": ["__proto__"], "at": MOVE["at"]}}},
        {f"l{n}": {} for n in range(ORDER_LIMITS["lists"] + 1)},
        {"l": {f"lab{n}": MOVE for n in range(ORDER_LIMITS["moves"] + 1)}},
    ],
)
def test_a_bad_order_is_refused(order: Any) -> None:
    with pytest.raises(ValueError, match=r"\w"):
        validate_state(state(order=order))


def test_a_window_that_does_not_know_the_order_never_erases_it(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    store.write(state())  # no order yet: none is made up
    assert store.read() == state()
    rev = store.write(state(order=ORDER))
    older = state(items={"lab:c": {"star": True, "note": "kept"}})
    store.write(older, if_match=rev)
    assert store.read() == {**older, "order": ORDER}
    # a window that knows it takes it back by saying so, and that stays
    store.write(state(order={}))
    store.write(state())
    assert store.read() == state(order={})
    with pytest.raises(StaleRevision):
        store.write(state(order=ORDER), if_match=rev)


def test_the_pipeline_reads_the_marks_and_not_the_order(tmp_path: Path) -> None:
    path = tmp_path / "tracking.json"
    warnings: list[str] = []
    said = []
    for text in (state(), state(order=ORDER)):
        path.write_text(json.dumps(text), encoding="utf-8")
        said.append((pipeline._marks(path), tracked_ids(path, warnings), said_same(path, warnings)))
    assert said[0] == said[1] and said[0][1] == {"lab:c"} and warnings == []


@pytest.mark.parametrize("order", [[], None, {"l": {"a": {"after": [], "at": "soon"}}}])
def test_a_damaged_order_in_the_file_hides_no_star(
    tmp_path: Path, order: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    store = store_at(tmp_path)
    store.path.parent.mkdir(parents=True)
    store.path.write_text(json.dumps(state(order=order)), "utf-8")
    assert store.read() == state()
    assert "left out" in capsys.readouterr().err
    names = {p.name for p in store.path.parent.iterdir()}
    assert names == {"tracking.json", "tracking.last-good.json"}  # nothing moved aside
    store.write(state(order=ORDER))
    assert store.read() == state(order=ORDER)
