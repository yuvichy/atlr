"""The smart-filter search index and reference matcher (atelier.search_index)."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from site_demo import lab_profile, person, program

from atelier.models import Enrichment, OppType, Quote
from atelier.search_index import (
    LIMITS,
    SOURCES,
    build_blob,
    match,
    normalize,
    variants,
)

VECTORS: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "smart_filter_vectors.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize(("raw", "out"), VECTORS["normalize"])
def test_normalize_vectors(raw: str, out: str) -> None:
    assert normalize(raw) == out


@pytest.mark.parametrize(("term", "forms"), VECTORS["variants"])
def test_variant_vectors(term: str, forms: list[str]) -> None:
    assert variants(term) == forms


@pytest.mark.parametrize("case", VECTORS["match"], ids=lambda c: c["name"])
def test_match_vectors(case: dict[str, Any]) -> None:
    assert match(case["terms"], case["blob"]) == case["hits"]


def test_sources_are_the_documented_order() -> None:
    assert SOURCES == ("tag", "one_liner", "paper", "summary", "lab_page", "title", "department")


def _rich_person() -> Any:
    profile = lab_profile(
        "Azra Example",
        "The Example Lab trains Neural Networks. It studies interpretability.",
        ("Machine Learning", "Statistics"),
        own_words="We build interpretable AI systems.",
        title=Quote("Associate Professor of Computer Science", "https://x.example.edu"),
        one_liner="Mechanistic interpretability of language models",
    )
    return person(
        "Azra Example",
        "cs",
        0.9,
        works=("Sparse autoencoders for LLMs", "Machine learning"),
        departments=("Computer Science", "Data Science Institute"),
        fields=("machine learning", "deep learning"),
        profile=profile,
    )


def test_blob_has_every_source_normalised_and_deduped() -> None:
    blob = build_blob(_rich_person())
    assert blob == {
        "tag": "machine learning | statistics | deep learning",
        "one_liner": "mechanistic interpretability of language models",
        # "Machine learning" is already a tag: the duplicate segment is dropped
        "paper": "sparse autoencoders for llms",
        "summary": "the example lab trains neural networks it studies interpretability",
        "lab_page": "we build interpretable ai systems",
        "title": "associate professor of computer science",
        "department": "computer science | data science institute",
    }


def test_blob_title_falls_back_to_the_enrichment_title() -> None:
    item = replace(
        person("Bo Example", "cs", 0.5),
        extras=Enrichment(title="Professor of Physics"),
    )
    assert build_blob(item) == {"title": "professor of physics", "department": "cs"}


def test_person_name_is_never_in_the_blob() -> None:
    item = person("Field Example", "physics", 0.5, departments=())
    assert build_blob(item) == {}


def test_program_title_is_searched() -> None:
    item = program("Neuroscience summer fellowship", OppType.FUNDING, deadline=date(2027, 3, 1))
    blob = build_blob(item)
    assert blob["title"] == "neuroscience summer fellowship"


def test_empty_segments_are_skipped() -> None:
    profile = lab_profile("Cy Example", "", ("--", "Optics"), own_words=None, one_liner="   ")
    item = person("Cy Example", "physics", 0.5, departments=(), profile=profile, works=("",))
    assert build_blob(item) == {"tag": "optics"}


def test_long_text_is_trimmed_at_a_word_boundary() -> None:
    long_summary = " ".join(["word"] * 1000)
    profile = lab_profile("Di Example", long_summary, (), own_words="x " * 1000)
    item = person("Di Example", "physics", 0.5, departments=(), profile=profile)
    blob = build_blob(item)
    assert len(blob["summary"]) <= LIMITS["summary"]
    assert blob["summary"].endswith("word")
    assert len(blob["lab_page"]) <= LIMITS["lab_page"]
    assert blob["lab_page"].endswith("x")


def test_unbroken_long_text_is_cut_hard() -> None:
    profile = lab_profile("Ed Example", "a" * 5000, ())
    item = person("Ed Example", "physics", 0.5, departments=(), profile=profile)
    assert build_blob(item)["summary"] == "a" * LIMITS["summary"]


def test_only_the_first_papers_are_kept() -> None:
    works = tuple(f"paper number {n}" for n in range(20))
    item = person("Fa Example", "physics", 0.5, departments=(), works=works)
    assert build_blob(item)["paper"].count("|") == LIMITS["papers"] - 1


def test_match_on_a_built_blob_says_where() -> None:
    blob = build_blob(_rich_person())
    hits = match(["AI", "interpretability", "neural network", "LLM", "robotics"], blob)
    assert hits == [
        {"term": "ai", "where": ["lab_page"]},
        {"term": "interpretability", "where": ["one_liner", "summary"]},
        {"term": "neural network", "where": ["summary"]},
        {"term": "llm", "where": ["paper"]},
    ]


def test_a_cut_that_falls_on_a_space_keeps_the_whole_last_word() -> None:
    profile = lab_profile("Gi Example", "a" * LIMITS["summary"] + " tail", ())
    item = person("Gi Example", "physics", 0.5, departments=(), profile=profile)
    assert build_blob(item)["summary"] == "a" * LIMITS["summary"]
