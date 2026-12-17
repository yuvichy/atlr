"""Enrichment models (Task 10d) and their persistence: new fields default empty, old files
still load, malformed extras are corrupt state."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from atelier import state
from atelier.models import (
    DigestItem,
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    Quote,
    make_opportunity,
)
from atelier.state import (
    extras_from_json,
    extras_to_json,
    load_state,
    profile_from_json,
    profile_to_json,
    save_state,
)

TODAY = date(2026, 12, 17)


def lab(name: str = "Azra Example") -> Opportunity:
    return make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_url=f"https://cs.example.edu/{name.lower().replace(' ', '-')}",
    )


FULL = Enrichment(
    title="Professor of Examples",
    h_index=42,
    citations=12345,
    grants=(
        Grant("NSF", "Example systems", 500000, date(2028, 6, 30), "https://nsf.example/1"),
        Grant("NIH", "Example cells", None, date(2027, 1, 31), "https://nih.example/2"),
    ),
    grants_checked=True,
    awards=(Quote("Fellow of the Example Society", "https://cs.example.edu/azra"),),
    similar=("s1", "s2"),
    collaborators=("c1",),
    talks=("t1",),
    funding_routes=("f1", "f2"),
    digest=(DigestItem("Works with a similar lab.", "https://cs.example.edu/s1"),),
    prestige=0.625,
    prestige_parts=(("citations", 0.3, "12,345 citations (100th pct)"), ("title", 0.0, "no data")),
)


def profile(**kw: Any) -> LabProfile:
    base = LabProfile(
        lab_url="https://lab.example.edu/",
        summary="Studies example systems.",
        own_words=None,
        own_words_url=None,
        tags=("examples",),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=TODAY,
    )
    return replace(base, **kw)


def test_enrichment_defaults_are_empty() -> None:
    empty = Enrichment()
    assert empty.title is None and empty.h_index is None and empty.citations is None
    assert empty.grants == () and empty.awards == () and empty.digest == ()
    assert empty.similar == empty.collaborators == empty.talks == empty.funding_routes == ()
    assert empty.prestige is None and empty.prestige_parts == ()
    assert empty.grants_checked is False
    assert lab().extras is None


def test_extras_json_round_trip() -> None:
    raw = extras_to_json(FULL)
    assert raw["grants"][0]["end"] == "2028-06-30"
    assert raw["prestige_parts"][0] == ["citations", 0.3, "12,345 citations (100th pct)"]
    assert extras_from_json(json.loads(json.dumps(raw))) == FULL
    assert extras_from_json(None) is None


def test_extras_missing_keys_take_defaults() -> None:
    assert extras_from_json({}) == Enrichment()
    assert extras_from_json({"h_index": 3}) == Enrichment(h_index=3)


@pytest.mark.parametrize(
    "bad",
    [
        "not an object",
        {"title": 5},
        {"h_index": "42"},
        {"h_index": True},
        {"citations": 1.5},
        {"grants": "x"},
        {
            "grants": [
                {"source": "NSF", "title": "t", "amount": "5", "end": "2027-01-01", "url": "u"}
            ]
        },
        {"grants": [{"source": "NSF", "title": "t", "amount": 5, "end": "bad", "url": "u"}]},
        {"grants": [{"source": "NSF", "title": "t", "amount": 5, "end": "2027-01-01"}]},
        {"grants": ["x"]},
        {"awards": [{"text": "t"}]},
        {"awards": [{"text": 1, "url": "u"}]},
        {"similar": "abc"},
        {"similar": [1]},
        {"digest": [{"text": "t", "url": 3}]},
        {"prestige": "high"},
        {"prestige_parts": [["citations", 0.3]]},
        {"prestige_parts": [["citations", "0.3", "x"]]},
        {"prestige_parts": [[1, 0.3, "x"]]},
        {"grants_checked": "yes"},
    ],
)
def test_malformed_extras_raise(bad: object) -> None:
    with pytest.raises((KeyError, ValueError, TypeError)):
        extras_from_json(bad)


def test_prestige_may_be_an_integer_in_json() -> None:
    got = extras_from_json({"prestige": 1, "prestige_parts": [["title", 0, "no data"]]})
    assert got is not None and got.prestige == 1.0
    assert got.prestige_parts == (("title", 0.0, "no data"),)


def test_state_round_trips_extras(tmp_path: Path) -> None:
    rich = replace(lab(), extras=FULL)
    bare = lab("Zach Sample")
    path = tmp_path / "state.json"
    save_state(path, [rich, bare])
    raw = json.loads(path.read_text())["items"]
    assert raw[0]["extras"]["h_index"] == 42 and raw[1]["extras"] is None
    assert load_state(path, today=TODAY, warnings=[]) == [rich, bare]


def test_old_state_without_extras_loads(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    save_state(path, [lab()])
    raw = json.loads(path.read_text())
    del raw["items"][0]["extras"]
    path.write_text(json.dumps(raw))
    warnings: list[str] = []
    (got,) = load_state(path, today=TODAY, warnings=warnings)
    assert got.extras is None and warnings == []


def test_malformed_extras_in_state_is_corrupt(tmp_path: Path) -> None:
    good = state._to_json(replace(lab(), extras=FULL))
    good["extras"]["h_index"] = "lots"
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 1, "items": [good]}))
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


# ---- profile: title, awards, cached digest ------------------------------------------------


def test_profile_new_fields_default_and_round_trip() -> None:
    plain = profile()
    assert plain.title is None and plain.awards == () and plain.digest == ()
    assert plain.digest_key is None and plain.digest_checked is None
    rich = profile(
        title=Quote("Professor of Examples", "https://cs.example.edu/azra"),
        awards=(Quote("Example Prize 2024", "https://lab.example.edu/"),),
        digest=(DigestItem("A talk next week.", "https://events.example.edu/1"),),
        digest_key="abc123",
        digest_checked=date(2026, 12, 1),
    )
    raw = json.loads(json.dumps(profile_to_json(rich)))
    assert raw["title"] == {"text": "Professor of Examples", "url": "https://cs.example.edu/azra"}
    assert profile_from_json(raw) == rich
    assert profile_from_json(json.loads(json.dumps(profile_to_json(plain)))) == plain


def test_old_profile_without_new_fields_loads() -> None:
    raw = profile_to_json(profile())
    for key in ("title", "awards", "digest", "digest_key", "digest_checked", "email"):
        del raw[key]
    assert profile_from_json(raw) == profile()


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "Professor"},
        {"title": {"text": "Professor"}},
        {"awards": "x"},
        {"awards": [{"text": "t", "url": 5}]},
        {"digest": [{"text": "t"}]},
        {"digest_key": 5},
        {"digest_checked": "never"},
    ],
)
def test_malformed_profile_new_fields_raise(bad: dict[str, object]) -> None:
    raw = profile_to_json(profile())
    raw.update(bad)
    with pytest.raises((KeyError, ValueError, TypeError)):
        profile_from_json(raw)
