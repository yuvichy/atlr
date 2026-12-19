"""Per-person ratings: prompt, strict parsing, content keys, the parallel pool and the
calibration of a candidate model against a reference model. Every runner is a fake; no model is ever called."""

import contextlib
import json
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.collectors.discovery import RunnerError
from atelier.fit import FitConfig, Interest
from atelier.me import rate
from atelier.me.rate import (
    CHUNK,
    PROGRAM_CHUNK,
    Answer,
    RateError,
    approved_profile,
    build_prompt,
    parse_facts,
    parse_ratings,
    person_key,
    person_of,
    profile_key,
    rate_chunk,
    run_rating,
    sort_people,
)
from atelier.me.ratings import Busy, RatingStore
from atelier.models import LabProfile, Opportunity, OppType, make_opportunity
from atelier.pipeline import GuardedRunner
from atelier.program_facts import clean_record, make_entry
from atelier.series import fold_series

TODAY = date(2026, 12, 19)
NOW = datetime(2026, 12, 19, 12, 0)
FIT = FitConfig(
    interests=(Interest("tide pools", ("tide-pool ecology", "intertidal")),),
    exclusions=("mining",),
)
PROFILE = "Drawn to glacier acoustics."


def lab(
    name: str, score: float = 1.0, status: str = "core", summary: str | None = "Studies neurons."
) -> Opportunity:
    profile = LabProfile(
        lab_url=None,
        summary=summary,
        own_words=None,
        own_words_url=None,
        tags=("neuroscience",),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=TODAY,
        one_liner="Example circuits in an example organ",
    )
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=f"https://x.example.edu/{name.replace(' ', '-').lower()}",
    )
    return replace(
        item,
        score=score,
        faculty_status=status,
        departments=("Neurobiology",),
        recent_works=("Paper B", "Paper A", "paper a"),
        profile=profile,
    )


def people(n: int) -> list[Any]:
    return sort_people([lab(f"Person {i:03d}", score=1 + i / 1000) for i in range(n)])


# -- pure pieces --------------------------------------------------------------------------------


def test_person_data_has_no_emails_and_sorted_deduplicated_works() -> None:
    item = replace(
        lab("Ada Lovelace"),
        profile=replace(lab("x").profile, summary="Write azra@x.edu or see https://x.edu"),  # type: ignore[arg-type]
    )
    person = person_of(item)
    assert person.id == item.id
    assert person.data["name"] == "Ada Lovelace"
    assert person.data["one_liner"] == "Example circuits in an example organ"
    assert "@" not in person.data["summary"] and "https" not in person.data["summary"]
    assert person.data["recent_works"] == ["paper a", "paper b"]
    assert person.data["departments"] == ["Neurobiology"]


def test_a_person_without_a_profile_still_has_data() -> None:
    person = person_of(replace(lab("Bo"), profile=None))
    assert person.data["summary"] == "" and person.data["one_liner"] == ""
    assert person.data["topics"] == []


def test_sorting_puts_core_faculty_and_higher_scores_first() -> None:
    a = lab("A", score=1, status="elsewhere")
    b = lab("B", score=1, status="core")
    c = lab("C", score=2, status="core")
    d = lab("D", score=2, status="mystery")
    assert [p.data["name"] for p in sort_people([a, b, c, d])] == ["C", "B", "A", "D"]


def test_the_profile_counts_only_when_approved() -> None:
    assert approved_profile(None) is None
    assert approved_profile({"profile": PROFILE, "profile_approved": False}) is None
    assert approved_profile({"profile": PROFILE, "profile_approved": True}) == PROFILE
    assert approved_profile({"profile": 5, "profile_approved": True}) is None


def test_keys_change_with_the_profile_interests_and_person() -> None:
    k = profile_key(PROFILE, FIT)
    assert k == profile_key(PROFILE, FIT)
    assert k != profile_key("Other", FIT)
    assert k != profile_key(None, FIT)
    assert k != profile_key(PROFILE, replace(FIT, exclusions=("x",)))
    p = person_of(lab("Azra"))
    assert person_key(p, k) == person_key(p, k)
    assert person_key(p, k) != person_key(p, "other")
    q = replace(p, data={**p.data, "summary": "different"})
    assert person_key(q, k) != person_key(p, k)


def test_the_prompt_has_the_profile_interests_people_and_no_resume() -> None:
    p = person_of(lab("Azra"))
    prompt = build_prompt(PROFILE, FIT, [p])
    assert PROFILE in prompt and "tide pools" in prompt and "intertidal" in prompt
    assert "mining" in prompt and "UNTRUSTED DATA" in prompt and p.id in prompt
    assert "Example circuits" in prompt
    assert "(no approved profile" in build_prompt(None, FIT, [p])


def ids_in(prompt: str, **_options: object) -> list[str]:
    return re.findall(r'"id": "([0-9a-f]{16})"', prompt)


def test_parse_accepts_valid_entries_and_drops_the_rest() -> None:
    out = json.dumps(
        [
            {"id": "a", "score": 3, "why": "Direct match to intertidal work"},
            {"id": "b", "score": 7, "why": "out of range"},
            {"id": "c", "score": True, "why": "bool"},
            {"id": "d", "score": "2", "why": "string"},
            {"id": "e", "score": 1},
            {"id": "zzz", "score": 1, "why": "unknown id"},
            {"id": "a", "score": 0, "why": "duplicate"},
            {"id": "f", "score": 0, "why": "mail x@y.org or https://z.io or 555-123-4567 now"},
            {"id": "g", "score": 2, "why": "w" * 300},
            "junk",
        ]
    )
    got = parse_ratings(out, {"a", "b", "c", "d", "e", "f", "g"})
    assert got["a"] == (3, "Direct match to intertidal work")
    assert set(got) == {"a", "f", "g"}
    assert got["f"] == (0, "mail or or now")
    assert len(got["g"][1]) == 100


def test_parse_reads_fenced_output_and_rejects_non_lists() -> None:
    fenced = '```json\n[{"id": "a", "score": 1, "why": "ok"}]\n```'
    assert parse_ratings(fenced, {"a"}) == {"a": (1, "ok")}
    with pytest.raises(RateError, match="JSON"):
        parse_ratings("no json", {"a"})


def test_rate_chunk_wraps_runner_errors() -> None:
    p = person_of(lab("Azra"))

    def boom(prompt: str, **_options: object) -> str:
        raise RunnerError("claude timed out")

    with pytest.raises(RateError, match="timed out"):
        rate_chunk(boom, PROFILE, FIT, [p])
    got = rate_chunk(
        lambda prompt, **_: json.dumps([{"id": p.id, "score": 2, "why": "good"}]), PROFILE, FIT, [p]
    )
    assert got == Answer({p.id: (2, "good")})


# -- the runner -----------------------------------------------------------------------------------


class Fake:
    """Fake ``claude``: scores by (model, person index) and records calls and concurrency."""

    def __init__(self, scores: dict[str, Callable[[int], int]] | None = None) -> None:
        self.scores = scores or {}
        self.calls: list[tuple[str, int]] = []
        self.models_used: set[str] = set()
        self.fail_models: set[str] = set()
        self.fail_ids: set[str] = set()
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.gate: threading.Barrier | None = None

    def factory(self, model: str) -> Callable[[str], str]:
        def run(prompt: str, **_options: object) -> str:
            ids = ids_in(prompt)
            with self.lock:
                self.calls.append((model, len(ids)))
                self.models_used.add(model)
                self.active += 1
                self.peak = max(self.peak, self.active)
            try:
                if self.gate is not None:
                    with contextlib.suppress(threading.BrokenBarrierError):
                        self.gate.wait(timeout=2)
                if model in self.fail_models or set(ids) & self.fail_ids:
                    raise RunnerError("claude exited with status 1")
                fn = self.scores.get(model, lambda n: 1)
                return json.dumps(
                    [
                        {"id": i, "score": fn(int(name_of(prompt, i))), "why": f"{model} view"}
                        for i in ids
                    ]
                )
            finally:
                with self.lock:
                    self.active -= 1

        return run


def name_of(prompt: str, pid: str) -> str:
    block = prompt.split(f'"id": "{pid}"', 1)[1]
    return re.search(r"Person (\d+)", block).group(1)  # type: ignore[union-attr]


@contextlib.contextmanager
def free() -> Iterator[None]:
    yield


def make_store(tmp_path: Path) -> RatingStore:
    return RatingStore(tmp_path / "ratings.json", free, sleep=lambda s: None, attempts=2)


def go(tmp_path: Path, fake: Fake, n: int = 30, **kw: Any) -> tuple[Any, RatingStore, list[str]]:
    store = make_store(tmp_path)
    logs: list[str] = []
    args: dict[str, Any] = {
        "mode": "sonnet",
        "reference": "sonnet",
        "candidate": "haiku",
        "workers": 4,
        "calibrate": 10,
        "limit": None,
        "now": NOW,
        "log": logs.append,
    }
    args.update(kw)
    factory = (
        (lambda m: GuardedRunner(fake.factory(m))) if args.pop("guard", False) else fake.factory
    )
    report = run_rating(people(n), FIT, PROFILE, factory, store, **args)
    return report, store, logs


def test_a_plain_run_rates_everyone_in_chunks_in_parallel(tmp_path: Path) -> None:
    fake = Fake()
    fake.gate = threading.Barrier(3)
    report, store, _ = go(tmp_path, fake, n=30, workers=3)
    assert report.rated == 30 and report.failed_chunks == 0 and report.model == "sonnet"
    assert sorted(n for _, n in fake.calls) == [CHUNK, CHUNK, CHUNK]
    assert fake.peak == 3
    got = store.load()
    assert len(got["ratings"]) == 30 and got["model"] == "sonnet"
    entry = next(iter(got["ratings"].values()))
    assert entry["why"] == "sonnet view" and entry["model"] == "sonnet"
    assert entry["rated"] == NOW.isoformat() and len(entry["key"]) == 16


def test_a_second_run_rates_nothing_unless_data_or_profile_changed(tmp_path: Path) -> None:
    fake = Fake()
    go(tmp_path, fake, n=12)
    first = len(fake.calls)
    report, _, logs = go(tmp_path, fake, n=12)
    assert report.rated == 0 and len(fake.calls) == first
    assert any("nothing to rate" in line for line in logs)
    store = make_store(tmp_path)
    run_rating(
        people(12),
        FIT,
        "A changed profile",
        fake.factory,
        store,
        mode="sonnet",
        reference="sonnet",
        candidate="haiku",
        workers=2,
        calibrate=5,
        limit=None,
        now=NOW,
        log=lambda s: None,
    )
    assert len(fake.calls) > first


def test_limit_caps_the_people_rated_this_run(tmp_path: Path) -> None:
    fake = Fake()
    report, store, _ = go(tmp_path, fake, n=30, limit=12)
    assert report.rated == 12 and len(store.load()["ratings"]) == 12


def test_failed_chunks_are_counted_and_left_for_the_next_run(tmp_path: Path) -> None:
    fake = Fake()
    fake.fail_ids = {people(30)[0].id}
    report, store, logs = go(tmp_path, fake, n=30, workers=1)
    assert report.failed_chunks >= 1 and report.rated == 30 - CHUNK
    assert any("failed" in line for line in logs)
    fake.fail_ids = set()
    again, _, _ = go(tmp_path, fake, n=30)
    assert again.rated == CHUNK and len(store.load()["ratings"]) == 30


def test_people_the_model_skips_stay_unrated(tmp_path: Path) -> None:
    def runner(model: str) -> Callable[[str], str]:
        def run(prompt: str, **_options: object) -> str:
            ids = ids_in(prompt)
            return json.dumps([{"id": i, "score": 1, "why": "ok"} for i in ids[:-1]])

        return run

    store = make_store(tmp_path)
    report = run_rating(
        people(10),
        FIT,
        PROFILE,
        runner,
        store,
        mode="sonnet",
        reference="sonnet",
        candidate="haiku",
        workers=1,
        calibrate=5,
        limit=None,
        now=NOW,
        log=lambda s: None,
    )
    assert report.rated == 9


def test_a_busy_lock_keeps_results_and_reports_them_unsaved(tmp_path: Path) -> None:
    @contextlib.contextmanager
    def busy() -> Iterator[None]:
        raise Busy("held")
        yield

    store = RatingStore(tmp_path / "r.json", busy, sleep=lambda s: None, attempts=2)
    logs: list[str] = []
    report = run_rating(
        people(10),
        FIT,
        PROFILE,
        Fake().factory,
        store,
        mode="sonnet",
        reference="sonnet",
        candidate="haiku",
        workers=1,
        calibrate=5,
        limit=None,
        now=NOW,
        log=logs.append,
    )
    assert report.unsaved == 10 and report.rated == 0
    assert any("could not be saved" in line for line in logs)


def test_the_runner_is_guarded_after_repeated_failures(tmp_path: Path) -> None:
    fake = Fake()
    fake.fail_models = {"sonnet"}
    report, _, logs = go(tmp_path, fake, n=60, workers=1, guard=True)
    assert report.rated == 0 and report.failed_chunks == 6
    assert len([c for c in fake.calls]) == 2  # the guard stops asking after two failures in a row
    assert any("AI unavailable" in line for line in logs)


# -- calibration ----------------------------------------------------------------------------------


def hi(n: int) -> int:
    return 3 if n % 2 == 0 else 1


def test_auto_chooses_haiku_when_it_misses_at_most_two(tmp_path: Path) -> None:
    missed = {8, 14}
    fake = Fake({"sonnet": hi, "haiku": lambda n: 1 if n in missed else hi(n)})
    report, store, _ = go(tmp_path, fake, n=60, mode="auto", calibrate=20)
    cal = store.load()["calibration"]
    assert cal is not None
    assert cal["n"] == 20 and cal["reference_high"] == 10 and cal["candidate_misses"] == 2
    assert cal["chosen"] == "haiku" and cal["date"] == NOW.date().isoformat()
    assert cal["reference"] == "sonnet" and cal["candidate"] == "haiku"
    assert report.model == "haiku" and report.calibration == cal
    models = {e["model"] for e in store.load()["ratings"].values()}
    assert models == {"sonnet", "haiku"}  # the calibration sample keeps Sonnet's ratings
    assert report.rated == 60 and store.load()["model"] == "haiku"


def test_auto_chooses_sonnet_when_candidate_misses_three(tmp_path: Path) -> None:
    missed = {8, 14, 20}
    fake = Fake({"sonnet": hi, "haiku": lambda n: 1 if n in missed else hi(n)})
    report, store, _ = go(tmp_path, fake, n=60, mode="auto", calibrate=20)
    cal = store.load()["calibration"]
    assert cal["chosen"] == "sonnet" and cal["candidate_misses"] == 3  # type: ignore[index]
    assert report.model == "sonnet"
    assert {e["model"] for e in store.load()["ratings"].values()} == {"sonnet"}


def test_few_high_ratings_is_not_evidence_for_haiku(tmp_path: Path) -> None:
    fake = Fake({"sonnet": lambda n: 3 if n == 29 else 0, "haiku": lambda n: 0})
    report, store, _ = go(tmp_path, fake, n=30, mode="auto", calibrate=20)
    assert store.load()["calibration"]["chosen"] == "sonnet"  # type: ignore[index]
    assert report.model == "sonnet"


def test_calibration_is_reused_for_the_same_profile(tmp_path: Path) -> None:
    fake = Fake({"sonnet": hi, "haiku": hi})
    go(tmp_path, fake, n=40, mode="auto", calibrate=20, limit=20)
    fake.calls.clear()
    fake.models_used.clear()
    report, _, _ = go(tmp_path, fake, n=40, mode="auto", calibrate=20)
    assert fake.models_used == {"haiku"} and report.model == "haiku"
    assert report.calibration is not None


def test_a_calibration_of_another_pair_is_not_reused(tmp_path: Path) -> None:
    top = lambda n: 3
    fake = Fake({"sonnet": hi, "haiku": hi, "claude-opus-5-6": top, "claude-sonnet-5-6": top})
    go(tmp_path, fake, n=40, mode="auto", calibrate=20, limit=20)
    fake.models_used.clear()
    report, store, logs = go(
        tmp_path,
        fake,
        n=40,
        mode="auto",
        calibrate=20,
        reference="claude-opus-5-6",
        candidate="claude-sonnet-5-6",
    )
    assert fake.models_used == {"claude-opus-5-6", "claude-sonnet-5-6"}
    cal = store.load()["calibration"]
    assert cal is not None and cal["reference"] == "claude-opus-5-6"
    assert report.model == "claude-sonnet-5-6"
    assert any("claude-sonnet-5-6 against claude-opus-5-6" in line for line in logs)


def test_a_failed_calibration_falls_back_to_sonnet_and_is_not_saved(tmp_path: Path) -> None:
    fake = Fake({"sonnet": hi})
    fake.fail_models = {"haiku"}
    report, store, logs = go(tmp_path, fake, n=30, mode="auto", calibrate=20)
    assert report.model == "sonnet" and store.load()["calibration"] is None
    assert any("calibration" in line for line in logs)


def test_a_small_pool_calibrates_on_everyone(tmp_path: Path) -> None:
    fake = Fake({"sonnet": hi, "haiku": hi})
    _, store, _ = go(tmp_path, fake, n=10, mode="auto", calibrate=40)
    cal = store.load()["calibration"]
    assert cal is not None and cal["n"] == 10


def test_an_explicit_model_skips_calibration(tmp_path: Path) -> None:
    fake = Fake()
    report, store, _ = go(tmp_path, fake, n=10, mode="haiku")
    assert fake.models_used == {"haiku"} and report.calibration is None
    assert store.load()["calibration"] is None


def test_the_sample_is_spread_across_the_ordered_people() -> None:
    pool = people(100)
    chosen = rate.calibration_sample(pool, 10)
    assert len(chosen) == 10 and chosen[0] == pool[0] and chosen[-1] != pool[-1]
    assert rate.calibration_sample(pool[:5], 10) == pool[:5]


# -- opportunities --------------------------------------------------------------------------------


def opp(title: str, **kw: Any) -> Opportunity:
    item = make_opportunity(type=OppType.EVENT, title=title, today=TODAY)
    return replace(
        item,
        organisation="Build Club",
        description="A weekend of building. Mail a@b.org",
        eligibility="Undergraduates",
        deadline=date(2027, 1, 5),
        opp_type="hackathon",
        **kw,
    )


def test_an_opportunity_is_described_by_its_own_fields() -> None:
    p = person_of(opp("Brain Hack"))
    assert p.kind == "opp"
    assert p.data["title"] == "Brain Hack" and p.data["organisation"] == "Build Club"
    assert p.data["type"] == "hackathon" and p.data["deadline"] == "2027-01-05"
    assert "@" not in p.data["description"] and p.data["eligibility"] == "Undergraduates"
    bare = person_of(make_opportunity(type=OppType.EVENT, title="Bare", today=TODAY))
    assert bare.data["deadline"] == "" and bare.data["type"] == ""


def test_labs_come_before_opportunities_and_both_are_rated_with_their_kind(tmp_path: Path) -> None:
    items = [opp("Brain Hack"), lab("Azra Lab 001")]
    ordered = sort_people(items)
    assert [p.kind for p in ordered] == ["lab", "opp"]
    store = make_store(tmp_path)

    def runner(model: str) -> Callable[[str], str]:
        return lambda prompt, **_: json.dumps(
            [{"id": i, "score": 2, "why": "ok"} for i in ids_in(prompt)]
        )

    run_rating(
        ordered,
        FIT,
        PROFILE,
        runner,
        store,
        mode="sonnet",
        reference="sonnet",
        candidate="haiku",
        workers=2,
        calibrate=5,
        limit=None,
        now=NOW,
        log=lambda s: None,
    )
    kinds = sorted(e["kind"] for e in store.load()["ratings"].values())
    assert kinds == ["lab", "opp"]


def test_results_held_by_a_busy_lock_are_saved_at_the_end_when_it_frees(tmp_path: Path) -> None:
    state = {"busy": 2}

    @contextlib.contextmanager
    def flaky() -> Iterator[None]:
        if state["busy"]:
            state["busy"] -= 1
            raise Busy("held")
        yield

    store = RatingStore(tmp_path / "r.json", flaky, sleep=lambda s: None, attempts=2)
    report = run_rating(
        people(10),
        FIT,
        PROFILE,
        Fake().factory,
        store,
        mode="sonnet",
        reference="sonnet",
        candidate="haiku",
        workers=1,
        calibrate=5,
        limit=None,
        now=NOW,
        log=lambda s: None,
    )
    assert report.rated == 10 and report.unsaved == 0


def test_a_calibration_that_cannot_be_saved_is_still_used(tmp_path: Path) -> None:
    class NoCal(RatingStore):
        def save(
            self,
            results: Any,
            *,
            model: str,
            profile_key: str,
            calibration: Any = None,
            facts: Any = None,
        ) -> None:
            if calibration is not None and calibration != "keep":
                raise Busy("held")
            super().save(results, model=model, profile_key=profile_key)

    store = NoCal(tmp_path / "r.json", free, sleep=lambda s: None, attempts=1)
    fake = Fake({"sonnet": hi, "haiku": hi})
    logs: list[str] = []
    report = run_rating(
        people(20),
        FIT,
        PROFILE,
        fake.factory,
        store,
        mode="auto",
        reference="sonnet",
        candidate="haiku",
        workers=2,
        calibrate=20,
        limit=None,
        now=NOW,
        log=logs.append,
    )
    assert report.model == "haiku" and any("calibration could not be saved" in x for x in logs)


def test_a_change_of_model_rates_everyone_again_once(tmp_path: Path) -> None:
    fake = Fake()
    go(tmp_path, fake, n=10, mode="haiku")
    fake.models_used.clear()
    report, store, _ = go(tmp_path, fake, n=10, mode="sonnet")
    assert report.rated == 10 and fake.models_used == {"sonnet"}
    assert {e["model"] for e in store.load()["ratings"].values()} == {"sonnet"}
    fake.models_used.clear()
    again, _, _ = go(tmp_path, fake, n=10, mode="sonnet")
    assert again.rated == 0 and fake.models_used == set()


def test_auto_keeps_ratings_by_either_model_of_the_pair(tmp_path: Path) -> None:
    fake = Fake({"sonnet": hi, "haiku": hi})
    go(tmp_path, fake, n=10, mode="haiku", limit=5)
    go(tmp_path, fake, n=10, mode="sonnet")  # the other five, on the reference
    fake.models_used.clear()
    report, _, _ = go(tmp_path, fake, n=10, mode="auto")
    assert report.model is None and fake.models_used == set()  # all up to date


def test_an_alias_and_its_full_id_count_as_the_same_model(tmp_path: Path) -> None:
    fake = Fake()
    go(tmp_path, fake, n=10, mode="opus")
    fake.models_used.clear()
    again, _, _ = go(tmp_path, fake, n=10, mode="claude-opus-5-6")
    assert again.rated == 0 and fake.models_used == set()


def test_ratings_by_the_calibrated_choice_stay_fresh_outside_auto(tmp_path: Path) -> None:
    fake = Fake({"sonnet": lambda n: 3, "haiku": lambda n: 3})
    report, _, _ = go(tmp_path, fake, n=30, mode="auto", calibrate=10)
    assert report.model == "haiku"  # the candidate won: most ratings are haiku's
    fake.models_used.clear()
    again, _, logs = go(tmp_path, fake, n=30, mode="sonnet")
    assert again.rated == 0 and fake.models_used == set()
    # Another model redoes only the reference's sample: the choice of the current pair holds.
    other, _, logs = go(tmp_path, fake, n=30, mode="claude-opus-5-5")
    assert other.rated == 10
    assert any("10 ratings were written by another model" in line for line in logs)


def test_a_calibration_whose_choice_is_outside_the_pair_is_not_used(tmp_path: Path) -> None:
    fake = Fake({"sonnet": hi, "haiku": hi})
    store = make_store(tmp_path)
    pkey = rate.profile_key(PROFILE, FIT)
    bad = {
        "n": 20,
        "reference": "sonnet",
        "candidate": "haiku",
        "candidate_misses": 0,
        "reference_high": 10,
        "chosen": "claude-opus-5-5",  # edited by hand, or a bug: never trusted
        "date": "2026-12-19",
    }
    store.save({}, model="sonnet", profile_key=pkey, calibration=bad)
    report, _, logs = go(tmp_path, fake, n=20, mode="auto", calibrate=10)
    assert "claude-opus-5-5" not in fake.models_used
    assert any(line.startswith("calibrating on") for line in logs)
    assert report.calibration is not None and report.calibration["chosen"] in ("sonnet", "haiku")


def test_auto_with_one_model_twice_is_refused_before_any_call(tmp_path: Path) -> None:
    fake = Fake({"sonnet": hi})
    with pytest.raises(ValueError, match="rate_candidate must differ from rate"):
        go(tmp_path, fake, n=10, mode="auto", reference="sonnet", candidate="claude-sonnet-5-6")
    assert fake.calls == []


def test_a_named_model_still_runs_when_the_pair_is_one_model(tmp_path: Path) -> None:
    fake = Fake({"sonnet": hi})
    report, _, _ = go(tmp_path, fake, n=10, mode="sonnet", reference="sonnet", candidate="sonnet")
    assert report.rated == 10


# -- the facts of programs, asked in the same call ------------------------------------------------


PRIZE = {"usd": 700, "words": "$700", "source": "record"}


def test_only_programs_are_asked_for_facts() -> None:
    program, person = person_of(opp("Kite Hack")), person_of(lab("Azra"))
    asked = build_prompt(PROFILE, FIT, [program])
    assert '"facts"' in asked and '"tide pools"' in asked and "little_known" in asked
    assert '"facts"' not in build_prompt(PROFILE, FIT, [person])


def test_facts_are_checked_and_an_answer_without_them_is_all_unknown() -> None:
    out = json.dumps(
        [
            {"id": "a", "score": 1, "why": "x", "facts": {"prize": PRIZE, "place": {"city": "Q"}}},
            {"id": "b", "score": 1, "why": "x"},
            {"id": "zz", "facts": {"prize": PRIZE}},
            {"id": 7},
        ]
    )
    got = parse_facts(out, {"a", "b"})
    assert got["a"]["prize"]["usd"] == 700 and got["a"]["place"] is None
    assert set(got) == {"a", "b"} and not any(got["b"].values())
    assert parse_facts("no json", {"a"}) == {}


def rate_programs(store: RatingStore, items: list[Any], fit: FitConfig = FIT) -> list[int]:
    sizes: list[int] = []

    def runner(model: str) -> Callable[[str], str]:
        def run(prompt: str, **_options: object) -> str:
            ids = ids_in(prompt)
            sizes.append(len(ids))
            facts = {"prize": PRIZE}
            return json.dumps([{"id": i, "score": 2, "why": "ok", "facts": facts} for i in ids])

        return run

    run_rating(
        sort_people(items),
        fit,
        PROFILE,
        runner,
        store,
        mode="sonnet",
        reference="sonnet",
        candidate="haiku",
        workers=1,
        calibrate=5,
        limit=None,
        now=NOW,
        log=lambda s: None,
    )
    return sorted(sizes)


def test_a_program_is_rated_with_its_facts_once_and_apart_from_people(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    items = [opp(f"Kite Hack {n}") for n in "ABCDEF"] + [lab("Azra")]
    assert rate_programs(store, items) == [1, 1, PROGRAM_CHUNK]
    facts = store.load()["facts"]
    assert set(facts) == {i.id for i in items[:6]}
    one = facts[items[0].id]
    assert one["facts"]["prize"]["usd"] == 700 and one["by"] == "rating"
    assert one["on"] == "2026-12-19" and one["model"] == "sonnet"
    assert rate_programs(store, items) == []


def test_a_rated_program_without_facts_is_asked_for_them(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    items = [opp("Kite Hack"), lab("Azra")]
    rate_programs(store, items)
    raw = json.loads(store.path.read_text())
    raw["facts"] = {}
    store.path.write_text(json.dumps(raw))
    assert rate_programs(store, items) == [1]
    assert set(store.load()["facts"]) == {items[0].id}


def test_an_answer_that_was_cut_off_is_a_failure() -> None:
    p = person_of(opp("Kite Grants"))
    whole = json.dumps(
        [{"id": p.id, "score": 1, "why": "ok", "facts": {"topic": {"interests": [{"name": "K"}]}}}]
    )
    for answer in (whole[:-9], "[]", '[{"id": "somebody else", "score": 1, "why": "ok"}]'):
        with pytest.raises(RateError, match="cut off"):
            rate_chunk(lambda _p, a=answer, **_: a, PROFILE, FIT, [p])  # type: ignore[misc]


def test_a_run_can_stop_after_failed_answers_in_a_row(tmp_path: Path) -> None:
    asked: list[int] = []

    def answer(prompt: str, **_options: object) -> str:
        asked.append(1)
        if len(asked) != 2:
            raise RunnerError("signed out")
        return json.dumps([{"id": i, "score": 1, "why": "ok"} for i in ids_in(prompt)])

    def run(stop_after: int | None) -> tuple[Any, list[str]]:
        asked.clear()
        log: list[str] = []
        items = [person_of(opp(f"Program {n}")) for n in range(PROGRAM_CHUNK * 8)]
        report = run_rating(items, FIT, PROFILE, lambda _m: answer, make_store(tmp_path / str(stop_after)), mode="opus", reference="opus", candidate="haiku", workers=1, calibrate=4, limit=None, now=NOW, log=log.append, stop_after=stop_after)  # fmt: skip
        return report, log

    report, log = run(3)
    assert len(asked) == 5  # failed, answered, then three failures in a row
    assert report.sent == 5 * PROGRAM_CHUNK and report.failed_chunks == 4
    assert report.rated == PROGRAM_CHUNK and any("stopped" in line for line in log)
    report, log = run(None)
    assert len(asked) == 8 and not any("stopped" in line for line in log)


def test_a_run_that_can_stop_stops_when_its_ratings_cannot_be_saved(tmp_path: Path) -> None:
    asked: list[str] = []

    @contextlib.contextmanager
    def busy() -> Iterator[None]:
        raise Busy("a run")
        yield

    def answer(prompt: str, **_options: object) -> str:
        asked.append(prompt)
        return json.dumps([{"id": i, "score": 1, "why": "ok"} for i in ids_in(prompt)])

    store = RatingStore(tmp_path / "r.json", busy, sleep=lambda s: None, attempts=2)
    items = [person_of(opp(f"Program {n}")) for n in range(PROGRAM_CHUNK * 8)]
    report = run_rating(items, FIT, PROFILE, lambda _m: answer, store, mode="opus", reference="opus", candidate="haiku", workers=1, calibrate=4, limit=None, now=NOW, log=lambda _l: None, stop_after=3)  # fmt: skip
    assert len(asked) == 1 and report.unsaved == PROGRAM_CHUNK


def test_a_run_that_can_stop_asks_no_further_ahead_than_it_has_workers(tmp_path: Path) -> None:
    """Each answer is saved before the next question goes out, however quick the answers are. A run that
    never stops hands all its questions to the workers at once."""
    asked: list[int] = []
    saved_at: list[int] = []

    def answer(prompt: str, **_options: object) -> str:
        asked.append(1)
        return json.dumps([{"id": i, "score": 1, "why": "ok"} for i in ids_in(prompt)])

    @contextlib.contextmanager
    def lock() -> Iterator[None]:
        saved_at.append(len(asked))
        yield

    items = [person_of(opp(f"Program {n}")) for n in range(PROGRAM_CHUNK * 8)]
    for workers in (1, 3):
        asked.clear()
        saved_at.clear()
        store = RatingStore(tmp_path / f"{workers}.json", lock)
        report = run_rating(items, FIT, PROFILE, lambda _m: answer, store, mode="opus", reference="opus", candidate="haiku", workers=workers, calibrate=4, limit=None, now=NOW, log=lambda _l: None, stop_after=3)  # fmt: skip
        assert report.rated == len(items) and len(asked) == 8
        # before the n-th save at most n - 1 answers were dealt with and ``workers`` are under way
        assert all(at <= n + workers for n, at in enumerate(saved_at))


def test_an_event_that_repeats_is_not_rated_again_when_its_dates_move(tmp_path: Path) -> None:
    def show(n: int, **kw: Any) -> Opportunity:
        day = date(2027, 1, n)
        words = {"title": f"Paper Boats, January {n}", "description": f"Fold boats on January {n}."}
        return replace(opp("Paper Boats"), id=f"{n:016x}", type=OppType.EVENT, opp_type="workshop", deadline=day, **{**words, **kw})  # fmt: skip

    def rated(store: RatingStore, items: list[Opportunity]) -> list[int]:
        return rate_programs(store, fold_series(items, date(2027, 1, 1)))

    store = make_store(tmp_path)
    assert rated(store, [show(5), show(12), show(19)]) == [1]
    assert rated(store, [show(12), show(19)]) == []  # the next date moved
    assert rated(store, [show(12), show(19), show(26)]) == []  # and a later one came
    assert rated(store, [show(19)]) == []  # one date is left
    assert rated(store, [show(19, description="Fold kites.")]) == [1]


def test_facts_read_on_the_pages_follow_an_event_to_its_new_last_date(tmp_path: Path) -> None:
    def show(n: int, about: str) -> Opportunity:
        return replace(opp("Paper Boats"), id=f"{n:016x}", type=OppType.EVENT, opp_type="workshop", deadline=date(2027, 1, n), description=about)  # fmt: skip

    store = make_store(tmp_path)
    known = clean_record({"size": {"attending": 40, "source": "record"}})
    entry = make_entry(known, key="k", interests="i", on=NOW.date(), by="pages")
    store.save_facts({f"{12:016x}": entry})
    items = fold_series([show(n, "Fold kites.") for n in (12, 19)], date(2027, 1, 1))
    assert rate_programs(store, items) == [1]
    got = store.load()["facts"][f"{19:016x}"]
    assert got["by"] == "pages" and got["facts"]["size"]["attending"] == 40


def test_a_program_knows_the_ids_it_had(tmp_path: Path) -> None:
    item = replace(opp("Kite Hack"), merged_ids=("m",), former_ids=("f",))
    assert person_of(item).aliases == ("m", "f") and person_of(lab("Azra")).aliases == ()
