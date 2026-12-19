"""Coarse fit tiers (core / maybe / off-topic) from the adjustable fit.toml."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from site_demo import lab_profile

from atelier.fit import (
    RULE,
    TIERS,
    FitConfig,
    Interest,
    annotate,
    config_json,
    load_fit,
    tier_counts,
    tier_of,
)
from atelier.models import Opportunity, OppType, make_opportunity

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 19)
CONFIG = FitConfig(
    interests=(
        Interest("Tide tables", ("tide tables", "moonlight")),
        Interest("weaving", ("computational weaving",)),
    ),
    exclusions=("tourism", "mineral"),
)


def rated(item: Opportunity, config: FitConfig = CONFIG) -> tuple[str, str]:
    found = tier_of(item, config)
    assert found is not None
    return found


def person(title: str = "Dr A", tags: tuple[str, ...] = (), description: str = "") -> Opportunity:
    item = make_opportunity(type=OppType.LAB, title=title, today=TODAY, id=title, fields=tags)
    return replace(item, description=description or None)


def test_interest_hit_is_core() -> None:
    tier, why = rated(person(tags=("Tide Tables",)), CONFIG)
    assert tier == "core"
    assert why == "Tide tables: tide tables"


def test_exclusion_without_interest_is_off_topic() -> None:
    tier, why = rated(person(tags=("Tourism studies",)), CONFIG)
    assert tier == "off-topic"
    assert why == "tourism, with no interest matched"


def test_both_is_maybe_and_says_so() -> None:
    tier, why = rated(person(tags=("moonlight",), description="of mineral samples"), CONFIG)
    assert tier == "maybe"
    assert why == "Tide tables, but also mineral"


def test_nothing_matched_is_maybe() -> None:
    assert rated(person(tags=("topology",))) == (
        "maybe",
        "no interest or exclusion matched",
    )


def test_a_passing_mention_in_the_summary_is_only_maybe() -> None:
    item = person("Tourism Smith", tags=())
    assert rated(item) == ("maybe", "no interest or exclusion matched")  # the name never counts
    summary = replace(
        item, profile=lab_profile("Tourism Smith", "Studies computational weaving.", ())
    )
    assert rated(summary) == (
        "maybe",
        "weaving: computational weaving, only in the summary or papers",
    )
    tagged = replace(
        item,
        profile=lab_profile("Tourism Smith", "Studies things.", ("Computational Weaving",)),
    )
    assert rated(tagged)[0] == "core"


def test_an_exclusion_in_the_summary_counts() -> None:
    item = person("A", tags=("moonlight",))
    noisy = replace(item, profile=lab_profile("A", "Also studies mineral samples.", ("moonlight",)))
    assert rated(noisy) == ("maybe", "Tide tables, but also mineral")


BROAD = replace(
    CONFIG,
    interests=(Interest("Sea and sky", ("sailing",)), *CONFIG.interests),
    broad=("sea and sky",),
)


def test_a_broad_interest_alone_is_only_maybe() -> None:
    assert rated(person(tags=("Sailing",)), BROAD) == (
        "maybe",
        "Sea and sky: sailing, a broad topic on its own",
    )


def test_a_broad_interest_with_a_specific_one_is_core() -> None:
    assert rated(person(tags=("sailing", "moonlight")), BROAD)[0] == "core"


def test_a_broad_interest_with_an_exclusion_names_both() -> None:
    assert rated(person(tags=("sailing", "tourism")), BROAD) == (
        "maybe",
        "Sea and sky, but also tourism",
    )


def test_a_broad_interest_in_the_summary_is_a_passing_mention() -> None:
    item = replace(person("A"), profile=lab_profile("A", "Uses sailing.", ()))
    assert rated(item, BROAD)[1].endswith("only in the summary or papers")


def test_whole_words_and_plurals() -> None:
    assert rated(person(tags=("minerals",)))[0] == "off-topic"
    assert rated(person(tags=("mineralogy",)))[0] == "maybe"


def test_disabled_gives_no_tier() -> None:
    assert tier_of(person(tags=("tourism",)), replace(CONFIG, enabled=False)) is None


def test_annotate_and_counts() -> None:
    items = [person("a", ("tide tables",)), person("b", ("tourism",)), person("c")]
    out = annotate(items, CONFIG)
    assert [i.fit_tier for i in out] == ["core", "off-topic", "maybe"]
    assert out[0].fit_why
    assert tier_counts(out) == {"core": 1, "maybe": 1, "off-topic": 1}
    assert annotate(items, replace(CONFIG, enabled=False)) == items


def test_config_json_has_rule_and_terms() -> None:
    out = config_json(CONFIG)
    assert out["rule"] == RULE == "rule-based"
    assert out["tiers"] == list(TIERS)
    assert out["interests"][0] == {
        "id": "tide-tables",
        "name": "Tide tables",
        "topics": ["tide tables", "moonlight"],
    }
    assert out["exclusions"] == ["tourism", "mineral"]
    assert out["broad"] == []


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "fit.toml"
    path.write_text(text, "utf-8")
    return path


def test_load_the_shipped_file() -> None:
    config = load_fit(ROOT / "fit.example.toml")
    assert config.enabled
    assert "ML ethics" in [i.label for i in config.interests]
    assert "mineral" in config.exclusions


def test_load_minimal(tmp_path: Path) -> None:
    config = load_fit(
        write(tmp_path, '[fit]\nexclusions = [" Tourism "]\n[fit.interests]\nX = ["Y"]\n')
    )
    assert config == FitConfig(True, (Interest("X", ("y",)),), ("tourism",))


def test_load_broad(tmp_path: Path) -> None:
    config = load_fit(write(tmp_path, '[fit]\nbroad = ["x"]\n[fit.interests]\nX = ["y"]\n'))
    assert config.broad == ("x",)
    assert "ml and ai" in load_fit(ROOT / "fit.example.toml").broad


def test_load_empty_file_is_defaults(tmp_path: Path) -> None:
    assert load_fit(write(tmp_path, "")) == FitConfig()


@pytest.mark.parametrize(
    "text",
    [
        "[fit",
        "fit = 3",
        "[fit]\nenabled = 1",
        "[fit]\nexclusions = [1]",
        "[fit]\nexclusions = 'x'",
        "[fit.interests]\nX = []",
        "[fit.interests]\nX = [1]",
        "[fit]\ninterests = 4",
        "[fit]\nbroad = ['nope']\n[fit.interests]\nX = ['y']",
        "[fit.interests]\n" + "X" * 41 + " = ['a']",
        "[fit.interests]\nX = [" + ",".join(f"'t{n}'" for n in range(41)) + "]",
        "[fit.interests]\nX = ['" + "t" * 61 + "']",
        "[fit]\nexclusions = [" + ",".join(f"'t{n}'" for n in range(41)) + "]",
        "[fit.interests]\n" + "\n".join(f"I{n} = ['a']" for n in range(31)),
        "[fit.interests]\n\"Tide tables\" = ['a']\n\"Tide-tables\" = ['b']",
    ],
)
def test_load_rejects(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValueError):
        load_fit(write(tmp_path, text))


# ---- search-only tags -----------------------------------------------------------------------

QUANTUM = FitConfig(
    interests=(Interest("quantum", ("quantum computing", "quantum information")),),
    search_tag_support=2,
)


def searched(tag: str, *papers: str, other_source: bool = False) -> Opportunity:
    """A person whose only tag came from an OpenAlex topic search (and maybe a page)."""
    sources = (f"OpenAlex: {tag}", "Physics") if other_source else (f"OpenAlex: {tag}",)
    item = make_opportunity(
        type=OppType.LAB, title="A", today=TODAY, id="A", fields=(tag,), sources=sources
    )
    return replace(item, recent_works=papers)


def test_a_tag_only_a_search_put_there_is_a_passing_mention_without_support() -> None:
    item = searched(
        "Quantum Computing", "Quantum computing and ledgers in hospital billing", "Other"
    )
    assert rated(item, QUANTUM) == (
        "maybe",
        "quantum: quantum computing, only in the summary or papers",
    )


def test_a_search_tag_with_enough_support_is_core() -> None:
    item = searched(
        "Quantum Computing", "On quantum computing hardware", "Quantum computing, again"
    )
    assert rated(item, QUANTUM)[0] == "core"


def test_support_may_be_switched_off() -> None:
    item = searched("Quantum Computing")
    assert rated(item, replace(QUANTUM, search_tag_support=0))[0] == "core"


def test_a_tag_from_a_page_is_never_a_search_tag() -> None:
    item = make_opportunity(
        type=OppType.LAB,
        title="A",
        today=TODAY,
        id="A",
        fields=("quantum computing",),
        sources=("Chicago Quantum Exchange",),
    )
    assert rated(item, QUANTUM)[0] == "core"


def test_the_description_and_one_liner_count_as_support() -> None:
    item = replace(
        searched("Quantum Computing"),
        description="Builds quantum computing hardware.",
        profile=lab_profile("A", "Works on quantum computing theory.", ()),
    )
    assert rated(item, QUANTUM)[0] == "core"


def test_other_tags_keep_their_place_next_to_a_search_tag() -> None:
    item = replace(
        searched("Quantum Computing"), fields=("quantum computing", "quantum information")
    )
    item = replace(item, sources=("OpenAlex: quantum computing", "Chicago Quantum Exchange"))
    assert rated(item, QUANTUM)[0] == "core"


def test_load_and_publish_the_support(tmp_path: Path) -> None:
    config = load_fit(write(tmp_path, "[fit]\nsearch_tag_support = 3\n"))
    assert config.search_tag_support == 3
    assert config_json(config)["search_tag_support"] == 3
    assert load_fit(ROOT / "fit.example.toml").search_tag_support == 2


@pytest.mark.parametrize("value", ["'x'", "-1", "true", "21"])
def test_load_rejects_a_bad_support(tmp_path: Path, value: str) -> None:
    with pytest.raises(ValueError):
        load_fit(write(tmp_path, f"[fit]\nsearch_tag_support = {value}\n"))


# Regression cases for the example fit config: each tuple is invented tags in the shape of a
# person who used to be core by mistake, or of a true match that must stay core.
SHIPPED = load_fit(ROOT / "fit.example.toml")


@pytest.mark.parametrize(
    "tags",
    [
        ("genetics", "genomics"),  # wet-lab geneticist
        ("example biology", "genomics", "cell lineage"),
        ("example medicine", "machine learning", "bioethics", "resource allocation", "ai ethics"),
        ("medical ethics", "ai ethics"),
    ],
)
def test_shipped_config_does_not_call_noise_core(tags: tuple[str, ...]) -> None:
    assert rated(person(tags=tags), SHIPPED)[0] != "core"


@pytest.mark.parametrize(
    "tags",
    [
        ("statistics", "computational biology"),
        ("genomics", "bioinformatics"),
        ("computational genomics",),
        ("computer science", "ai ethics"),
    ],
)
def test_shipped_config_keeps_true_matches_core(tags: tuple[str, ...]) -> None:
    assert rated(person(tags=tags), SHIPPED)[0] == "core"


SHIPPED = load_fit(ROOT / "fit.example.toml")


@pytest.mark.parametrize(
    ("label", "text"),
    [
        ("robotics", "Robot learning and legged locomotion"),
        ("robotics", "Robotic manipulation and motion planning"),
        ("robotics", "SLAM and state estimation for autonomous navigation"),
        ("robotics", "Embodied AI and robotics"),
    ],
)
def test_new_interest_groups_match(label: str, text: str) -> None:
    tier, why = rated(person(tags=(text,)), SHIPPED)
    assert tier == "core"
    assert why.startswith(f"{label}:")


@pytest.mark.parametrize(
    "text",
    [
        "Manipulation of public opinion in politics",
        "Optimization of supply chains",
        "Statistics of baseball",
        "Genomic statistics and visualization of tissue",
        "Art history and the Renaissance",
        "Scientific discovery of new stars",
        "Multi-agent coordination in ant colonies",
        "Design of experiments in agriculture",
        "Estimation of state tax revenue",
        "Graphics of the Middle Ages",
        "Human interaction with the environment",
        "Probability of rain",
    ],
)
def test_new_interest_groups_ignore_noise(text: str) -> None:
    tier, _ = rated(person(tags=(text,)), SHIPPED)
    assert tier != "core"
