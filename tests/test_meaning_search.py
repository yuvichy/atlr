"""Search by meaning: the query expansion service (atelier.meaning_search)."""

import json
import stat
from datetime import date
from pathlib import Path

import pytest

from atelier.collectors.discovery import RunnerError
from atelier.meaning_search import (
    MAX_CACHE_BYTES,
    MAX_CACHED,
    MAX_QUERY,
    MAX_WEIGHTED,
    MeaningSearch,
    clean_weighted,
    meaning_prompt,
    normalize_query,
    parse_weighted,
)
from atelier.smart_filters import Busy, RateLimited, SmartFilters

ANSWER = json.dumps(
    {
        "terms": [
            {"term": "circuits", "weight": 0.9},
            {"term": "Sparse Autoencoders", "weight": 1},
            {"term": "probing", "weight": 0.4},
        ]
    }
)


class FakeRunner:
    def __init__(self, answer: str | Exception = ANSWER) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str, **_options: object) -> str:
        self.prompts.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def make(tmp_path: Path, runner: FakeRunner | None, **kw: object) -> MeaningSearch:
    smart = SmartFilters(tmp_path / "smart.json", runner)  # type: ignore[arg-type]
    return MeaningSearch(smart, tmp_path / "search.json", today=lambda: date(2026, 12, 19), **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "out"),
    [
        (
            "  People doing Mechanistic-Interpretability? ",
            "people doing mechanistic interpretability",
        )
    ],
)
def test_query_is_normalised(raw: str, out: str) -> None:
    assert normalize_query(raw) == out


@pytest.mark.parametrize("raw", [None, 5, "", "???", "x" * 400, "a " * (MAX_QUERY)])
def test_bad_queries_are_refused(raw: object) -> None:
    with pytest.raises(ValueError, match="query"):
        normalize_query(raw)


def test_prompt_wraps_the_query_as_untrusted() -> None:
    prompt = meaning_prompt("brain computer interfaces")
    assert "brain computer interfaces" in prompt
    assert "weight" in prompt


@pytest.mark.parametrize(
    "text",
    [ANSWER, f"```json\n{ANSWER}\n```"],
)
def test_parse_accepts_strict_json(text: str) -> None:
    assert parse_weighted(text) is not None


@pytest.mark.parametrize(
    "text",
    ["nope", "[]", '{"terms": 3}', '{"terms": [], "x": 1}', '{"terms": [], "terms": []}', "NaN"],
)
def test_parse_refuses_everything_else(text: str) -> None:
    assert parse_weighted(text) is None


def test_clean_weighted_bounds_and_orders() -> None:
    raw: list[object] = [
        {"term": "Probing", "weight": 0.4},
        {"term": "circuits", "weight": 9},  # clamped to 1
        {"term": "probing", "weight": 1},  # duplicate dropped
        {"term": "x", "weight": 1},  # too short
        {"term": "ok term", "weight": "high"},  # bad weight
        {"term": "ok term", "weight": True},  # bool is not a number
        {"term": "negative", "weight": -1},  # clamped to the floor
        {"term": 5, "weight": 1},
        "junk",
        {"term": "one two three four five six", "weight": 1},
        {"term": "nan weight", "weight": float("nan")},
    ]
    out = clean_weighted(raw, "mechanistic interpretability")
    assert out[0] == {"term": "mechanistic interpretability", "weight": 1.0}
    assert {"term": "circuits", "weight": 1.0} in out
    assert {"term": "probing", "weight": 0.4} in out
    assert [o["term"] for o in out].count("probing") == 1
    assert all(0 < o["weight"] <= 1 for o in out)
    assert [o["term"] for o in out] == [
        "mechanistic interpretability",
        "probing",
        "circuits",
        "negative",
    ]


def test_clean_weighted_caps_the_count() -> None:
    raw = [{"term": f"term {i} x", "weight": 0.5} for i in range(100)]
    assert len(clean_weighted(raw, "q")) == MAX_WEIGHTED


def test_expansion_asks_once_then_caches(tmp_path: Path) -> None:
    runner = FakeRunner()
    ms = make(tmp_path, runner)
    first = ms.expand("Mechanistic interpretability")
    assert first.source == "ai" and not first.cached
    assert first.terms[0] == {"term": "mechanistic interpretability", "weight": 1.0}
    assert {"term": "sparse autoencoders", "weight": 1.0} in first.terms
    again = ms.expand("mechanistic   INTERPRETABILITY!")
    assert again.cached and again.source == "cache" and again.terms == first.terms
    assert len(runner.prompts) == 1
    path = tmp_path / "search.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    data = json.loads(path.read_text())
    assert data["version"] == 1 and "mechanistic interpretability" in data["queries"]
    # a fresh service reads the same file
    assert make(tmp_path, None).expand("mechanistic interpretability").cached


def test_no_runner_means_keyword_search(tmp_path: Path) -> None:
    out = make(tmp_path, None).expand("quantum")
    assert out.source == "fallback" and out.terms == []
    assert out.note == "AI expansion is off"


def test_runner_failure_falls_back_and_is_not_cached(tmp_path: Path) -> None:
    ms = make(tmp_path, FakeRunner(RunnerError("boom")))
    out = ms.expand("quantum")
    assert out.source == "fallback" and "boom" in (out.note or "")
    assert not (tmp_path / "search.json").exists()


@pytest.mark.parametrize(
    "bad", ["nope", '{"terms": []}', '{"terms": [{"term": "x", "weight": 1}]}']
)
def test_unusable_answer_falls_back(tmp_path: Path, bad: str) -> None:
    out = make(tmp_path, FakeRunner(bad)).expand("quantum")
    assert out.source == "fallback" and out.terms == []
    assert out.note == "the AI answer was not a usable term list"


def test_busy_and_rate_limit_are_shared_with_smart_filters(tmp_path: Path) -> None:
    runner = FakeRunner()
    smart = SmartFilters(tmp_path / "smart.json", runner, rate=(1, 60.0))
    ms = MeaningSearch(smart, tmp_path / "search.json")
    ms.expand("one topic")
    with pytest.raises(RateLimited):
        ms.expand("another topic")
    assert smart._busy.acquire(blocking=False)
    try:
        with pytest.raises(Busy):
            ms.expand("third topic")
    finally:
        smart._busy.release()


def test_corrupt_cache_is_set_aside(tmp_path: Path) -> None:
    (tmp_path / "search.json").write_text("{not json")
    ms = make(tmp_path, FakeRunner())
    assert ms.expand("quantum").source == "ai"
    assert list(tmp_path.glob("search.json.corrupt-*"))
    assert ms.notices


@pytest.mark.parametrize(
    "payload",
    [[], {"version": 2, "queries": {}}, {"version": 1, "queries": []}],
)
def test_wrong_shape_cache_is_set_aside(tmp_path: Path, payload: object) -> None:
    (tmp_path / "search.json").write_text(json.dumps(payload))
    assert make(tmp_path, None).expand("quantum").source == "fallback"
    assert list(tmp_path.glob("search.json.corrupt-*"))


def test_bad_cache_entries_are_skipped(tmp_path: Path) -> None:
    good = {"terms": [["circuits", 0.5], ["bad"], [1, 2], ["x", "y"]], "created": 3, "seq": -1}
    queries = {
        "quantum": good,
        "Not Normal": {"terms": [["a b", 1]]},
        "empty": {"terms": []},
        "odd": 5,
        "none": {"terms": [["bad"]]},
    }
    (tmp_path / "search.json").write_text(json.dumps({"version": 1, "queries": queries}))
    out = make(tmp_path, None).expand("quantum")
    assert out.cached and out.terms == [
        {"term": "quantum", "weight": 1.0},
        {"term": "circuits", "weight": 0.5},
    ]
    assert make(tmp_path, None).expand("odd").source == "fallback"


def test_cache_keeps_the_newest(tmp_path: Path) -> None:
    ms = make(tmp_path, FakeRunner(), max_cached=2)
    for q in ("alpha topic", "beta topic", "gamma topic"):
        ms.expand(q)
    data = json.loads((tmp_path / "search.json").read_text())
    assert sorted(data["queries"]) == ["beta topic", "gamma topic"]


def test_the_quick_runner_shares_the_busy_flag_and_rate_window(tmp_path: Path) -> None:
    main, quick = FakeRunner('{"terms": ["x y"]}'), FakeRunner()
    smart = SmartFilters(tmp_path / "s.json", main, rate=(1, 60.0), quick_runner=quick)  # type: ignore[arg-type]
    ms = MeaningSearch(smart, tmp_path / "m.json")
    assert ms.expand("one topic").source == "ai"
    assert len(quick.prompts) == 1 and not main.prompts
    with pytest.raises(RateLimited):  # the lens runner's calls count in the same window
        smart.expand("lens topic")
    assert smart._busy.acquire(blocking=False)
    smart._busy.release()


def test_a_failing_quick_runner_is_guarded_on_its_own(tmp_path: Path) -> None:
    quick = FakeRunner(RunnerError("claude CLI not found"))
    clock = [0.0]
    smart = SmartFilters(
        tmp_path / "s.json",
        FakeRunner(),  # type: ignore[arg-type]
        quick_runner=quick,  # type: ignore[arg-type]
        clock=lambda: clock[0],
        rate=(50, 60.0),
    )
    ms = MeaningSearch(smart, tmp_path / "m.json")
    assert "not found" in (ms.expand("one topic").note or "")
    assert "unavailable" in (ms.expand("two topic").note or "")
    assert len(quick.prompts) == 1
    clock[0] = 700.0
    ms.expand("three topic")
    assert len(quick.prompts) == 2


def test_the_cache_file_is_read_once_until_it_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ms = make(tmp_path, FakeRunner())
    ms.expand("alpha topic")
    reads = []
    real = Path.read_text

    def counting(self: Path, *a: object, **k: object) -> str:
        reads.append(self.name)
        return real(self, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", counting)
    for _ in range(5):
        assert ms.expand("alpha topic").cached
    assert reads == []
    # another process rewrites the file: it is read again
    data = json.loads(real(tmp_path / "search.json"))
    data["queries"]["beta topic"] = {"terms": [["circuits", 0.5]], "created": "", "seq": 9}
    (tmp_path / "search.json").write_text(json.dumps(data))
    assert ms.expand("beta topic").cached
    assert reads == ["search.json"]


def test_a_huge_cache_file_is_set_aside_unread(tmp_path: Path) -> None:
    (tmp_path / "search.json").write_text(" " * (MAX_CACHE_BYTES + 1))
    assert make(tmp_path, None).expand("quantum").source == "fallback"
    assert list(tmp_path.glob("search.json.corrupt-*"))


def test_the_default_cache_cap_is_500_and_the_least_recently_used_goes(tmp_path: Path) -> None:
    assert MAX_CACHED == 500
    ms = make(tmp_path, FakeRunner(), max_cached=2)
    ms.expand("alpha topic")
    ms.expand("beta topic")
    assert ms.expand("alpha topic").cached  # alpha is now the most recently used
    ms.expand("gamma topic")
    assert sorted(json.loads((tmp_path / "search.json").read_text())["queries"]) == [
        "alpha topic",
        "gamma topic",
    ]
