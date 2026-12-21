"""Thread weights (the within-tier order of the user's interests) and the evidence-derived tier."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from atelier.fit import (
    FitConfig,
    Interest,
    add_evidence_tier,
    config_json,
    evidence_tier,
    load_fit,
    thread_weights,
    tier_of,
)
from atelier.models import OppType, make_opportunity

ROOT = Path(__file__).resolve().parents[1]
CONFIG = FitConfig(
    interests=(
        Interest("ML ethics", ("responsible ai",)),
        Interest("climate modeling", ("atmospheric dynamics",)),
        Interest("comp bio", ("bioinformatics",)),
        Interest("robotics", ("slam",)),
    )
)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "fit.toml"
    path.write_text(text, "utf-8")
    return path


# ---- thread weights -------------------------------------------------------------------------


def test_default_weights_follow_the_interest_order() -> None:
    assert thread_weights(CONFIG) == {
        "ML ethics": 1.0,
        "climate modeling": 0.75,
        "comp bio": 0.5,
        "robotics": 0.25,
    }


def test_no_interests_means_no_weights() -> None:
    assert thread_weights(FitConfig()) == {}


def test_explicit_weights_win_and_unlisted_threads_weigh_nothing(tmp_path: Path) -> None:
    text = "[fit.interests]\nA = ['a']\nB = ['b']\nC = ['c']\n[fit.threads]\nB = 1.0\nA = 0.5\n"
    config = load_fit(write(tmp_path, text))
    assert config.threads == (("B", 1.0), ("A", 0.5))
    assert thread_weights(config) == {"B": 1.0, "A": 0.5, "C": 0.0}


def test_a_thread_naming_a_removed_interest_is_ignored(tmp_path: Path) -> None:
    text = "[fit.interests]\nA = ['a']\n[fit.threads]\nGone = 1\nA = 0.5\n"
    assert load_fit(write(tmp_path, text)).threads == (("A", 0.5),)


def test_integer_weights_are_read_as_numbers(tmp_path: Path) -> None:
    config = load_fit(write(tmp_path, "[fit.interests]\nA = ['a']\n[fit.threads]\nA = 1\n"))
    assert thread_weights(config) == {"A": 1.0}


@pytest.mark.parametrize(
    "text",
    [
        "[fit]\nthreads = 3",
        "[fit.interests]\nA = ['a']\n[fit.threads]\nA = 'x'",
        "[fit.interests]\nA = ['a']\n[fit.threads]\nA = true",
        "[fit.interests]\nA = ['a']\n[fit.threads]\nA = 1.5",
        "[fit.interests]\nA = ['a']\n[fit.threads]\nA = -0.1",
    ],
)
def test_bad_threads_are_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValueError):
        load_fit(write(tmp_path, text))


def test_the_payload_publishes_the_weights_in_order() -> None:
    assert config_json(CONFIG)["threads"] == [
        {"name": "ML ethics", "weight": 1.0},
        {"name": "climate modeling", "weight": 0.75},
        {"name": "comp bio", "weight": 0.5},
        {"name": "robotics", "weight": 0.25},
    ]


def test_the_example_file_names_the_robotic_surgery_exclusions() -> None:
    config = load_fit(ROOT / "fit.example.toml")
    for term in ("robotic surgery", "robotic-assisted", "da vinci", "robotic bypass"):
        assert term in config.exclusions


# ---- the tier from an evidence rating --------------------------------------------------------


@pytest.mark.parametrize(
    ("fit", "role", "tier"),
    [
        (5, "none", "core"),
        (4, "uses_ai", "core"),
        (3, "builds_ai", "core"),
        (3, "studies_ai", "maybe"),
        (3, "uses_ai", "maybe"),
        (3, "none", "maybe"),
        (3, "uncertain", "maybe"),
        (2, "builds_ai", "maybe"),
        (2, "uses_ai", "off-topic"),
        (1, "none", "off-topic"),
    ],
)
def test_evidence_tier(fit: int, role: str, tier: str) -> None:
    assert evidence_tier({"fit": fit, "ai_role": role})[0] == tier


def test_a_robotic_surgeon_rated_studies_ai_3_is_not_core() -> None:
    ev = {"fit": 3, "ai_role": "studies_ai", "ai_evidence": "robotic-assisted surgery outcomes"}
    assert evidence_tier(ev)[0] == "maybe"


def test_evidence_tier_says_where_it_came_from() -> None:
    assert evidence_tier({"fit": 4, "ai_role": "builds_ai"}) == ("core", "AI rating: fit 4 of 5")


def test_no_evidence_tier_without_a_fit() -> None:
    assert evidence_tier({"fit": None, "insufficient": True}) is None
    assert evidence_tier(None) is None
    assert evidence_tier({"fit": True}) is None


def item(fit: Any, tier: str = "maybe", role: str = "builds_ai") -> dict[str, Any]:
    ev = None if fit == "-" else {"fit": fit, "ai_role": role, "insufficient": fit is None}
    return {"fit_tier": tier, "fit_why": "rule", "evidence": ev}


def test_add_evidence_tier_overrides_the_keyword_tier_only_when_a_fit_exists() -> None:
    surgeon = item(1, "core", "none")
    strong = item(5, "maybe")
    thin = item(None, "core")
    unrated = item("-", "core")
    add_evidence_tier([surgeon, strong, thin, unrated])
    assert (surgeon["fit_tier"], surgeon["fit_why"]) == ("off-topic", "AI rating: fit 1 of 5")
    assert strong["fit_tier"] == "core"
    assert (thin["fit_tier"], thin["fit_why"]) == ("core", "rule")
    assert unrated["fit_tier"] == "core"


def test_a_robotic_surgeon_is_not_core_under_the_example_rules() -> None:
    shipped = load_fit(ROOT / "fit.example.toml")
    for tags in (("robotic surgery",), ("robotic-assisted surgery", "robotics")):
        item = make_opportunity(
            type=OppType.LAB, title="Dr A", today=date(2026, 12, 21), id="a", fields=tags
        )
        found = tier_of(replace(item, description=None), shipped)
        assert found is not None
        assert found[0] != "core"
