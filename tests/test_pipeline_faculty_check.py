"""The faculty check inside the full run and the light refresh (fake world, no network)."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from pipeline_world import (
    CAROL_OPENALEX,
    PROFILE_TOML,
    Web,
    items_by_title,
    make_env,
    make_web,
    setup_root,
    site_data,
)

from atelier import pipeline
from atelier.faculty_check import NEEDS_REVIEW, REVIEW_NOTE
from atelier.models import Opportunity, OppType, make_opportunity
from atelier.pipeline import Paths, run_full, run_light
from atelier.state import load_state, save_state


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


def strict(paths: Paths, topics: str = '["quantum computing"]') -> None:
    """The default threshold (3 works): Carol, with one work, fails the affiliation test."""
    text = PROFILE_TOML.replace("min_uchicago_works = 1", "min_uchicago_works = 3")
    text = text.replace('openalex_topics = ["quantum computing"]', f"openalex_topics = {topics}")
    paths.profile.write_text(text, encoding="utf-8")


def unmatched(paths: Paths) -> list[dict[str, object]]:
    people: list[dict[str, object]] = json.loads(paths.openalex_unmatched.read_text())["people"]
    return people


def legacy(name: str, aid: str, source: str = "OpenAlex: photonics") -> Opportunity:
    """An OpenAlex-only person saved by a run before the faculty check existed."""
    return make_opportunity(
        type=OppType.LAB,
        title=name,
        today=date(2026, 12, 1),
        source_urls=(f"https://openalex.org/{aid}",),
        sources=(source,),
        origin="openalex",
    )


def test_unverified_person_is_labelled_and_sorted_last(paths: Paths) -> None:
    run_full(paths, make_env())
    data = site_data(paths)
    titles = [i["title"] for i in data["items"]]
    carol = items_by_title(paths)["Carol Author"]
    assert carol["faculty_check"] == "affiliation"
    assert carol["why_match"].startswith("Unverified: not in a UChicago faculty directory.")
    assert titles[-1] == "Carol Author"
    assert items_by_title(paths)["Azra Example"]["faculty_check"] is None
    assert any(w.startswith("Faculty check: 0 people") for w in data["warnings"])
    assert unmatched(paths) == []


def test_unverified_person_hidden_and_recorded(paths: Paths) -> None:
    strict(paths)
    run_full(paths, make_env())
    assert "Carol Author" not in items_by_title(paths)
    saved = load_state(paths.state, today=date(2026, 12, 17), warnings=[])
    assert "Carol Author" not in {i.title for i in saved}
    (carol,) = unmatched(paths)
    assert carol["title"] == "Carol Author" and carol["openalex_urls"] == [CAROL_OPENALEX]
    assert carol["uchicago_works"] == 1
    assert any(w.startswith("Faculty check: 1 people") for w in site_data(paths)["warnings"])


def test_tracked_person_stays_visible(paths: Paths) -> None:
    strict(paths)
    carol_id = make_opportunity(
        type=OppType.LAB,
        title="Carol Author",
        today=date(2026, 12, 1),
        source_urls=(CAROL_OPENALEX,),
    ).id
    paths.tracking.write_text(json.dumps({"version": 2, "items": {carol_id: {"star": True}}}))
    run_full(paths, make_env())
    assert items_by_title(paths)["Carol Author"]["faculty_check"] == "tracked"


class RateLimitedTopic(Web):
    """Works for "quantum computing"; HTTP 429 for any other topic."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/works" and "photonics" in str(request.url):
            self.requests.append(str(request.url))
            return httpx.Response(429, text="slow down")
        return super().__call__(request)


def test_rate_limit_skips_the_lookup_and_reuses_last_verdicts(paths: Paths) -> None:
    paths.profile.write_text(
        PROFILE_TOML.replace(
            'openalex_topics = ["quantum computing"]',
            'openalex_topics = ["quantum computing", "photonics"]',
        ),
        encoding="utf-8",
    )
    run_full(paths, make_env())  # Carol passes the affiliation test
    web = RateLimitedTopic(make_web().pages)
    run_full(paths, make_env(web))
    assert items_by_title(paths)["Carol Author"]["faculty_check"] == "affiliation"
    # the check's own lookup asks by id; the search for recent work, before it, asks by name
    assert not any("ids.openalex" in r and "last_known" in r for r in web.requests)
    assert any("last known institutions not looked up" in w for w in site_data(paths)["warnings"])


def test_carried_people_without_a_check_are_hidden_unless_tracked(paths: Paths) -> None:
    old, kept = legacy("Old Student", "A70"), legacy("Starred Student", "A71")
    save_state(paths.state, [old, kept])
    paths.tracking.write_text(json.dumps({"version": 2, "items": {kept.id: {"note": "hi"}}}))
    # Their topic hits the rate limit this run, so carry_over keeps them (source unavailable).
    paths.profile.write_text(
        PROFILE_TOML.replace(
            'openalex_topics = ["quantum computing"]',
            'openalex_topics = ["quantum computing", "photonics"]',
        ),
        encoding="utf-8",
    )
    run_full(paths, make_env(RateLimitedTopic(make_web().pages)))
    items = items_by_title(paths)
    assert "Old Student" not in items
    assert items["Starred Student"]["faculty_check"] == "tracked"
    # Carol is new and her lookup was skipped after the rate limit: hidden too, recoverable.
    assert [p["title"] for p in unmatched(paths)] == ["Carol Author", "Old Student"]


def test_crashing_check_hides_unchecked_people(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("bad check")

    monkeypatch.setattr(pipeline, "check_people", boom)
    run_full(paths, make_env())
    data = site_data(paths)
    assert "Faculty check" in data["failed"]
    assert "Carol Author" not in items_by_title(paths)
    assert items_by_title(paths)["Azra Example"]["in_directory"] is True


def test_failed_record_write_is_a_failed_step(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    strict(paths)
    monkeypatch.setattr(pipeline, "save_unmatched", boom)
    run_full(paths, make_env())
    assert "OpenAlex hidden people record" in site_data(paths)["failed"]


def test_light_refresh_hides_people_saved_before_the_check(paths: Paths) -> None:
    run_full(paths, make_env())
    state = load_state(paths.state, today=date(2026, 12, 17), warnings=[])
    old = legacy("Old Student", "A70")
    save_state(paths.state, [*state, old])
    run_light(paths, make_env())
    items = items_by_title(paths)
    assert "Old Student" not in items and "Carol Author" in items
    assert [p["title"] for p in unmatched(paths)] == ["Old Student"]
    run_light(paths, make_env())  # nothing left to hide: the record is kept as it is
    assert [p["title"] for p in unmatched(paths)] == ["Old Student"]


def test_affiliation_lookup_asks_only_for_carol(paths: Paths) -> None:
    web = make_web()
    run_full(paths, make_env(web))
    lookups = [r for r in web.requests if "/authors" in r and "last_known_institutions" in r]
    assert len(lookups) == 1 and "A2" in lookups[0] and "A1" not in lookups[0].split("filter")[1]


def test_h_index_floor_hides_a_low_h_author(paths: Paths) -> None:
    paths.profile.write_text(
        PROFILE_TOML.replace("min_h_index = 0", "min_h_index = 15"), encoding="utf-8"
    )
    run_full(paths, make_env())
    assert "Carol Author" not in items_by_title(paths)  # h-index 3 in the fake world
    (carol,) = unmatched(paths)
    assert carol["reason"] == "OpenAlex h-index below [faculty_check] min_h_index"
    assert items_by_title(paths)["Azra Example"]["in_directory"] is True


def low_h_ml(paths: Paths) -> None:
    """Carol (h-index 3, one UChicago work dated 2026-05-01) found under an AI/ML topic, with
    a floor she fails on h-index alone."""
    text = PROFILE_TOML.replace("min_h_index = 0", "min_h_index = 15")
    text = text.replace(
        'openalex_topics = ["quantum computing"]', 'openalex_topics = ["machine learning"]'
    )
    paths.profile.write_text(text, encoding="utf-8")


def test_a_low_h_ai_author_with_recent_work_is_recorded_for_review(paths: Paths) -> None:
    low_h_ml(paths)
    run_full(paths, make_env())
    assert "Carol Author" not in items_by_title(paths)
    (carol,) = unmatched(paths)
    assert carol["reason"] == NEEDS_REVIEW
    assert carol["openalex_urls"] == [CAROL_OPENALEX]


@pytest.mark.xfail(
    strict=True,
    reason="needs P1: pipeline.py must add review_queue(hidden) to needs_check after "
    "check_people/hide_unchecked; remove this mark once wired",
)
def test_a_low_h_ai_author_shows_as_needs_check(paths: Paths) -> None:
    low_h_ml(paths)
    run_full(paths, make_env())
    rows = site_data(paths)["needs_check"]
    assert {"name": f"Carol Author: {REVIEW_NOTE}", "url": CAROL_OPENALEX} in rows
