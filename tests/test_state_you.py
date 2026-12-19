"""The You page's saved state: ``fit`` (interests and exclusions) and ``stories``."""

from typing import Any

import pytest

from atelier.server import validate_state

BASE: dict[str, Any] = {"version": 2, "items": {}, "manual": []}
FIT = {
    "interests": [{"id": "ai", "name": "AI", "topics": ["alignment"]}],
    "exclude": ["tourism"],
}
STORY = {"id": "story:1", "title": "Robotics club", "text": "I led a team.", "added": "2026-12-19"}


def good(**extra: Any) -> dict[str, Any]:
    return {**BASE, **extra}


def test_fit_and_stories_are_accepted() -> None:
    state = good(fit=FIT, stories=[STORY])
    assert validate_state(state) == state


@pytest.mark.parametrize(
    "fit",
    [
        [],
        {"interests": [], "exclude": [], "other": 1},
        {"interests": "x", "exclude": []},
        {"interests": [], "exclude": "x"},
        {"interests": [], "exclude": [1]},
        {"interests": [], "exclude": ["x" * 61]},
        {"interests": [], "exclude": ["a"] * 41},
        {"interests": [{"id": "a", "name": "", "topics": []}], "exclude": []},
        {"interests": [{"id": "a", "name": "A", "topics": [], "interest": "x"}], "exclude": []},
    ],
)
def test_bad_fit_is_refused(fit: object) -> None:
    with pytest.raises(ValueError):
        validate_state(good(fit=fit))


@pytest.mark.parametrize(
    "stories",
    [
        "x",
        [1],
        [{**STORY, "extra": 1}],
        [{**STORY, "id": "nope"}],
        [{**STORY, "title": ""}],
        [{**STORY, "title": "x" * 121}],
        [{**STORY, "text": "x" * 20001}],
        [{**STORY, "text": 3}],
        [{**STORY, "added": "yesterday"}],
        [STORY, STORY],
        [{**STORY, "id": f"story:{n}"} for n in range(201)],
        [{**STORY, "id": f"story:{n}", "text": "x" * 20000} for n in range(76)],
    ],
)
def test_bad_stories_are_refused(stories: object) -> None:
    with pytest.raises(ValueError):
        validate_state(good(stories=stories))
