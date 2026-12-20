"""Your own email and to-do statuses (``statuses``): validated on the server, and records may use
them in ``level``, ``app`` and ``dates``."""

from typing import Any

import pytest

from atelier.server import validate_state

BASE: dict[str, Any] = {"version": 2, "items": {}, "manual": []}


def good(**extra: Any) -> dict[str, Any]:
    return {**BASE, **extra}


def test_extra_statuses_are_accepted_and_records_may_use_them() -> None:
    state = good(
        statuses={"out": ["coffee chat", "intro-call"], "app": ["waitlisted", "graepraplul 2"]},
        items={
            "a": {"level": "coffee chat", "dates": {"coffee chat": "2026-12-01"}},
            "b": {"app": "waitlisted", "dates": {"waitlisted": "2026-12-02T10:00:00Z"}},
        },
    )
    assert validate_state(state) == state


def test_one_kind_alone_and_none_at_all() -> None:
    assert validate_state(good(statuses={"out": ["x1"]}))["statuses"] == {"out": ["x1"]}
    assert validate_state(good(statuses={})) == good(statuses={})


@pytest.mark.parametrize(
    "statuses",
    [
        [],
        "x",
        {"other": []},
        {"out": "x"},
        {"out": [1]},
        {"out": [""]},
        {"out": [" lead"]},
        {"out": ["Upper"]},
        {"out": ["-dash"]},
        {"out": ["semi;colon"]},
        {"out": ["tab\tname"]},
        {"out": ["x" * 25]},
        {"out": ["a", "a"]},
        {"out": ["emailed"]},
        {"app": ["applied"]},
        {"out": ["decision"]},
        {"app": ["meeting"]},
        {"out": ["constructor"]},
        {"app": ["prototype"]},
        {"out": ["same"], "app": ["same"]},
        {"out": [f"s{n}" for n in range(7)]},
        {"app": [f"s{n}" for n in range(7)]},
    ],
)
def test_bad_statuses_are_refused(statuses: object) -> None:
    with pytest.raises(ValueError):
        validate_state(good(statuses=statuses))


def test_a_record_may_not_use_a_status_that_is_not_declared() -> None:
    with pytest.raises(ValueError, match="unknown status"):
        validate_state(good(items={"a": {"level": "coffee chat"}}))
    with pytest.raises(ValueError, match="unknown application status"):
        validate_state(good(statuses={"out": ["coffee chat"]}, items={"a": {"app": "coffee chat"}}))
    with pytest.raises(ValueError, match="unknown status"):
        validate_state(good(statuses={"app": ["waitlisted"]}, items={"a": {"level": "waitlisted"}}))
    with pytest.raises(ValueError, match="unknown date"):
        validate_state(good(items={"a": {"dates": {"coffee chat": "2026-12-01"}}}))
