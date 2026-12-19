"""The ratings file: lock-safe merges of rating fields only, and the export for the site."""

import contextlib
import json
import stat
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.me.files import write_json
from atelier.me.ratings import (
    AI_ROLES,
    SIGNALS,
    Busy,
    Damaged,
    DayCount,
    RatingStore,
    about_ai,
    export_evidence,
    export_ratings,
    moved,
    says_no_work,
    says_thin,
)


def rating(score: int = 2, why: str = "w", key: str = "k", model: str = "sonnet") -> dict[str, Any]:
    return {"score": score, "why": why, "key": key, "model": model, "rated": "2026-12-19T10:00:00"}


@contextlib.contextmanager
def free() -> Iterator[None]:
    yield


def store(tmp_path: Path, lock: Any = free, sleeps: list[float] | None = None) -> RatingStore:
    return RatingStore(
        tmp_path / "me" / "ratings.json",
        lock,
        sleep=(sleeps if sleeps is not None else []).append,
        attempts=3,
        clock=lambda: datetime(2026, 12, 19, 10, 15, 30),
    )


def test_an_empty_store(tmp_path: Path) -> None:
    s = store(tmp_path)
    assert s.load() == {
        "version": 1,
        "model": None,
        "profile_key": None,
        "calibration": None,
        "ratings": {},
        "evidence": {},
        "evidence_key": None,
        "facts": {},
        "tried": {},
    }


def test_save_merges_into_what_is_on_disk(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save({"a": rating(1)}, model="haiku", profile_key="p1")
    s.save({"b": rating(3)}, model="sonnet", profile_key="p1")
    got = s.load()
    assert set(got["ratings"]) == {"a", "b"} and got["model"] == "sonnet"
    assert stat.S_IMODE((tmp_path / "me" / "ratings.json").stat().st_mode) == 0o600


def test_a_concurrent_writers_entries_survive(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save({"a": rating()}, model="m", profile_key="p")
    other = store(tmp_path)
    other.save({"b": rating()}, model="m", profile_key="p")
    s.save({"c": rating()}, model="m", profile_key="p")
    assert set(s.load()["ratings"]) == {"a", "b", "c"}


def test_calibration_is_kept_for_the_same_profile_and_dropped_for_another(tmp_path: Path) -> None:
    s = store(tmp_path)
    cal = {
        "n": 40,
        "reference": "sonnet",
        "candidate": "haiku",
        "candidate_misses": 1,
        "reference_high": 9,
        "chosen": "haiku",
        "date": "2026-12-19",
    }
    s.save({}, model="m", profile_key="p1", calibration=cal)
    s.save({"a": rating()}, model="m", profile_key="p1")
    assert s.load()["calibration"] == cal
    s.save({"b": rating()}, model="m", profile_key="p2")
    got = s.load()
    assert got["calibration"] is None and got["profile_key"] == "p2"
    s.save({}, model="m", profile_key="p2", calibration=cal)
    assert s.load()["calibration"] == cal


def test_a_busy_lock_is_retried_then_raised(tmp_path: Path) -> None:
    calls: list[int] = []

    @contextlib.contextmanager
    def busy() -> Iterator[None]:
        calls.append(1)
        if len(calls) < 3:
            raise Busy("a run is going")
        yield

    sleeps: list[float] = []
    s = store(tmp_path, busy, sleeps)
    s.save({"a": rating()}, model="m", profile_key="p")
    assert len(calls) == 3 and sleeps == [1.0, 1.0]

    @contextlib.contextmanager
    def always() -> Iterator[None]:
        raise Busy("a run is going")
        yield

    with pytest.raises(Busy):
        store(tmp_path, always).save({"b": rating()}, model="m", profile_key="p")


@pytest.mark.parametrize(
    "text", ["", "not json", "[]", '{"version": 9}', '{"version": 1, "facts": [1]}']
)
def test_a_file_that_cannot_be_read_is_kept_aside_and_never_written_over(
    tmp_path: Path, text: str
) -> None:
    s = store(tmp_path)
    s.save({"a": rating()}, model="m", profile_key="p")
    s.check()  # a file that can be read, and none at all, are fine
    s.path.write_text(text)
    assert s.load()["ratings"] == {}  # the page still opens
    with pytest.raises(Damaged, match=r"kept as ratings\.json\.corrupt-2026-12-19-101530"):
        s.save({"b": rating()}, model="m", profile_key="p")
    assert not s.path.exists()
    s.check()
    s.path.write_text(text + " ")
    with pytest.raises(Damaged, match="corrupt-2026-12-19-101530.1"):
        s.check()
    kept = sorted(p for p in s.path.parent.iterdir())
    assert [p.read_text() for p in kept] == [text, text + " "]


def test_a_damaged_file_that_cannot_be_moved_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = store(tmp_path)
    s.path.parent.mkdir()
    s.path.write_text("not json")

    def refuse(*_args: object) -> None:
        raise PermissionError("no")

    monkeypatch.setattr("atelier.me.files.os.replace", refuse)
    with pytest.raises(Damaged, match="could not be moved aside"):
        s.save_facts({})
    assert s.path.read_text() == "not json"


def test_the_days_count_is_kept_and_a_new_day_starts_at_none(tmp_path: Path) -> None:
    s = store(tmp_path)
    day, next_day = date(2026, 12, 19), date(2026, 12, 20)
    count = DayCount(tmp_path / "me" / "asked-today.json", s, 200)
    assert count.take(150, day) == 150
    assert count.take(150, day) == 50 and count.take(1, day) == 0
    count.give_back(30, day)
    assert DayCount(count.path, s, 200).take(99, day) == 30
    count.give_back(5, next_day)  # nothing was taken that day
    assert count.take(500, next_day) == 200
    count.path.write_text("not json")  # nobody knows how many: none left today
    assert count.take(5, next_day) == 0 and count.take(5, date(2026, 12, 21)) == 5


def test_a_count_waits_for_the_run_lock(tmp_path: Path) -> None:
    @contextlib.contextmanager
    def busy() -> Iterator[None]:
        raise Busy("a run")
        yield

    count = DayCount(tmp_path / "me" / "asked-today.json", store(tmp_path, busy), 200)
    with pytest.raises(Busy):
        count.take(1, date(2026, 12, 19))
    count.give_back(1, date(2026, 12, 19))  # stays counted
    assert not count.path.exists()


def test_damaged_entries_are_ignored_on_load(tmp_path: Path) -> None:

    path = tmp_path / "me" / "ratings.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "ratings": {
                    "good": rating(),
                    "badscore": rating(score=9),
                    "nowhy": {"score": 1},
                    "notdict": 5,
                    "boolscore": rating(score=True),
                },
                "calibration": "oops",
            }
        )
    )
    got = store(tmp_path).load()
    assert set(got["ratings"]) == {"good"} and got["calibration"] is None


def test_export_gives_score_and_why_only(tmp_path: Path) -> None:
    s = store(tmp_path)
    assert export_ratings(tmp_path / "me" / "ratings.json") == {}
    s.save({"a": rating(3, "close to your work")}, model="m", profile_key="p")
    assert export_ratings(tmp_path / "me" / "ratings.json") == {
        "a": {"score": 3, "why": "close to your work"}
    }


def test_the_site_payload_carries_rating_on_every_item() -> None:
    from datetime import date, datetime

    from atelier import site
    from atelier.models import OppType, make_opportunity

    a = make_opportunity(type=OppType.LAB, title="A", today=date(2026, 12, 19), contact_name="A")
    b = make_opportunity(type=OppType.EVENT, title="B", today=date(2026, 12, 19))
    rated = {a.id: {"score": 3, "why": "close"}}
    payload = site.build_payload(
        [a, b],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=datetime(2026, 12, 19),
        ratings=rated,
    )
    by_id = {i["id"]: i["rating"] for i in payload["items"]}
    assert by_id == {a.id: {"score": 3, "why": "close"}, b.id: None}
    plain = site.build_payload(
        [a], coverage=[], failed=[], needs_check=[], warnings=[], now=datetime(2026, 12, 19)
    )
    assert plain["items"][0]["rating"] is None


def test_a_merged_person_shows_the_best_evidenced_copys_rating() -> None:
    from dataclasses import replace
    from datetime import date, datetime

    from atelier import site
    from atelier.models import OppType, make_opportunity

    a = make_opportunity(type=OppType.LAB, title="A", today=date(2026, 12, 19), contact_name="A")
    a = replace(a, merged_ids=("dup",), former_ids=("old",))
    base = {"ai_role": "none", "ai_evidence": "", "fields": []}
    thin = base | {"fit": 2, "why": "x", "signals": {"frontier": {"value": False, "evidence": ""}}}
    rich = base | {
        "fit": 5,
        "why": "Builds decoding methods for language models.",
        "ai_evidence": "language models",
        "signals": {"frontier": {"value": True, "evidence": "decoding"}, "bad": "no"},
    }
    longer = {
        "fit": 4,
        "why": "A much longer why without any signal quotes at all here.",
        "signals": None,
    }
    payload = site.build_payload(
        [a],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=datetime(2026, 12, 19),
        ratings={"old": {"score": 2, "why": "long why"}, a.id: {"score": 1, "why": "s"}},
        evidence={a.id: thin, "dup": rich, "old": longer},
    )
    item = payload["items"][0]
    assert item["evidence"]["fit"] == 5
    assert item["rating"] == {"score": 2, "why": "long why"}
    assert site.best_copy({"id": "z"}, {"q": thin}, lambda e: (0, 0)) is None
    tie = site.best_copy(
        {"id": "z", "merged_ids": ["q"]}, {"z": thin, "q": thin | {"fit": 1}}, lambda e: (0, 0)
    )
    assert tie is not None and tie["fit"] == 2  # own id wins a tie


# -- whys that only say the text describes no work -------------------------------------------------


@pytest.mark.parametrize(
    "why",
    [
        "Only a roster line in the Example Arts Division; the page names no project.",
        "A name on the Example Policy Institute affiliate list, without any described project.",
        "Filed under a policy institute; no research is stated.",
        "Historian; the text lists only the field of history with no described project.",
        "Teaching-track instructor with no research description or lab.",
        "The listing gives no information about their research.",
        "The page does not describe their research.",
        "Economist without details of current work.",
        "Tagged psychology; no specific projects are listed.",
        "Assistant instructional professor; the text gives only a title and department.",
    ],
)
def test_whys_that_only_cite_missing_text_are_spotted(why: str) -> None:
    assert says_no_work(why)


@pytest.mark.parametrize(
    "why",
    [
        "Coordination chemistry and teaching-lab group with no described AI component.",
        "Co-leads the Example-9 neutrino detector; experimental physics with no AI angle.",
        "Her Braided Reasoning paper probes how people reason with AI.",
    ],
)
def test_whys_about_real_work_are_not(why: str) -> None:
    assert not says_no_work(why)


def _ev(fit: int | None, why: str, **kw: Any) -> dict[str, Any]:
    sig = {"value": False, "evidence": ""}
    return {"fit": fit, "why": why, "key": "k", "ai_role": "none", "ai_evidence": "",
            "fields": ["CS"], "signals": dict.fromkeys(SIGNALS, sig), **kw}  # fmt: skip


def test_stored_evidence_validation_of_the_insufficient_shape(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save_evidence(
        {
            "ok": _ev(None, "n", insufficient=True, fields=[]),
            "null_without_flag": _ev(None, "n"),
            "flag_with_fit": _ev(3, "n", insufficient=True),
            "empty_fields_scored": _ev(3, "n", fields=[]),
            "scored": _ev(3, "n", insufficient=False),
        },
        model="m",
        rubric_key="r",
    )
    assert set(s.load()["evidence"]) == {"ok", "scored"}


def test_export_shows_old_low_scores_on_missing_text_as_insufficient(tmp_path: Path) -> None:
    s = store(tmp_path)
    no_work = "Only a roster line in the Example Arts Division; the page names no project."
    s.save_evidence(
        {"old_low": _ev(2, no_work), "old_mid": _ev(3, no_work), "new_low": _ev(1, "Builds X.")},
        model="m",
        rubric_key="r",
    )
    got = export_evidence(tmp_path / "me" / "ratings.json")
    assert got["old_low"]["fit"] is None and got["old_low"]["insufficient"] is True
    assert got["old_mid"]["fit"] == 3 and got["new_low"]["fit"] == 1
    assert not got["new_low"]["insufficient"]


def test_a_scored_copy_beats_an_insufficient_copy_whatever_its_length() -> None:
    from atelier import site

    long_unknown = {"fit": None, "insufficient": True, "why": "word " * 60, "signals": None}
    short_scored = {"fit": 4, "why": "Builds X.", "signals": None}
    got = site.best_copy(
        {"id": "a", "merged_ids": ["b"]},
        {"a": long_unknown, "b": short_scored},
        site._evidence_weight,
    )
    assert got is not None and got["fit"] == 4


def test_a_calibration_from_before_the_model_pair_was_saved_is_dropped(tmp_path: Path) -> None:
    import json

    path = tmp_path / "me" / "ratings.json"
    path.parent.mkdir()
    old = {"n": 40, "haiku_misses": 1, "sonnet_high": 9, "chosen": "haiku", "date": "2026-12-19"}
    path.write_text(json.dumps({"version": 1, "ratings": {}, "calibration": old}))
    assert store(tmp_path).load()["calibration"] is None  # so auto calibrates the new pair


def test_thread_and_closeness_are_validated_and_exported(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save_evidence(
        {
            "new": _ev(5, "Builds X.", thread="tide tables", closeness=90),
            "nulls": _ev(5, "Builds X.", thread=None, closeness=None),
            "old": _ev(4, "Builds X."),
            "bad_thread": _ev(4, "Builds X.", thread=3),
            "bad_closeness": _ev(4, "Builds X.", closeness=101),
            "bool_closeness": _ev(4, "Builds X.", closeness=True),
        },
        model="m",
        rubric_key="r",
    )
    got = export_evidence(tmp_path / "me" / "ratings.json")
    assert set(got) == {"new", "nulls", "old"}
    assert (got["new"]["thread"], got["new"]["closeness"]) == ("tide tables", 90)
    assert (got["old"]["thread"], got["old"]["closeness"]) == (None, None)


def test_export_marks_a_doubtful_studies_ai_role_uncertain(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save_evidence(
        {
            "example-a": _ev(
                3,
                "Gauge theory.",
                ai_role="studies_ai",
                ai_evidence="lattice gauge methods for wide neural network models",
            ),
            "example-b": _ev(
                5,
                "Audits.",
                ai_role="studies_ai",
                ai_evidence="Auditing chatbots for dialect disparities in hiring advice",
            ),
            "unbacked": {**_ev(3, "x", ai_role="builds_ai"), "role_unbacked": True},
        },
        model="m",
        rubric_key="r",
    )
    got = export_evidence(tmp_path / "me" / "ratings.json")
    assert got["example-a"]["ai_role"] == "uncertain"
    assert got["example-b"]["ai_role"] == "studies_ai"
    assert got["unbacked"]["ai_role"] == "uncertain"
    assert "role_unbacked" not in got["unbacked"]


def test_uncertain_is_never_stored_so_older_code_keeps_every_rating() -> None:
    # older code accepts only these four roles and drops any other entry when it rewrites
    assert AI_ROLES == ("builds_ai", "studies_ai", "uses_ai", "none")


def test_a_non_bool_role_unbacked_is_rejected(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save_evidence({"a": {**_ev(3, "x"), "role_unbacked": "yes"}}, model="m", rubric_key="r")
    assert s.load()["evidence"] == {}


def test_D156_a_rating_that_moves_keeps_what_it_was(tmp_path: Path) -> None:
    """D156: a new rating replaced the old one without a trace, so nothing could say who moved."""
    s = store(tmp_path)

    def rate(day: str, **fits: int) -> None:
        s.save_evidence(
            {
                k: {**_ev(n, f"Builds {k}."), "rated": f"2026-12-{day}T10:00:00"}
                for k, n in fits.items()
            },
            model="m",
            rubric_key=day,
        )

    rate("19", up=2, down=5, same=3, gone=1)
    assert moved(s.load(), {"up", "down", "same"}) is None  # a first rating moves nobody
    rate("20", up=5, down=4, same=3, gone=5)
    got = moved(s.load(), {"up", "down", "same"})  # "gone" is no longer listed
    assert got is not None and got["at"] == "2026-12-20T10:00:00" and got["count"] == 2
    assert [(p["id"], p["was"], p["now"]) for p in got["people"]] == [("up", 2, 5), ("down", 5, 4)]
    assert got["people"][0]["why"] == "Builds up."
    rate("21", down=2)  # only the last run that moved anyone
    got = moved(s.load(), {"up", "down", "same"})
    assert got is not None and [p["id"] for p in got["people"]] == ["down"]
    rate("22", down=2)  # rated again, the same: no longer a move
    got = moved(s.load(), {"up", "down", "same"})
    assert got is not None and [p["id"] for p in got["people"]] == ["up"]


def test_a_move_with_a_bad_older_fit_is_not_a_rating(tmp_path: Path) -> None:
    s = store(tmp_path)
    bad = {"a": {**_ev(4, "Builds X."), "was": 9}, "b": {**_ev(4, "Builds X."), "was": True}}
    write_json(s.path, {"version": 1, "evidence": bad})
    assert s.load()["evidence"] == {}


def test_tried_people_are_remembered_and_cleared_by_a_saved_rating(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.note_tried(["a", "b"], at="2026-12-21T00:00:00+00:00")
    assert s.load()["tried"] == {
        "a": "2026-12-21T00:00:00+00:00",
        "b": "2026-12-21T00:00:00+00:00",
    }
    s.save_evidence({"a": _ev(3, "Builds X.")}, model="m", rubric_key="r")
    assert set(s.load()["tried"]) == {"b"}
    raw = json.loads((tmp_path / "me" / "ratings.json").read_text())
    raw["tried"] = {"c": 3, "d": "2026-12-01T00:00:00+00:00"}
    (tmp_path / "me" / "ratings.json").write_text(json.dumps(raw))
    assert s.load()["tried"] == {"d": "2026-12-01T00:00:00+00:00"}


@pytest.mark.parametrize(
    "why",
    [
        "Listed only under economics; the text names no projects: a thin, uncertain rating.",
        "Tagged ornithology; no specific work is listed.",
        "Lists machine learning, though details are thin.",
        "Example Collegium listing only, so rated on thin topic evidence.",
    ],
)
def test_thin_whys_are_spotted(why: str) -> None:
    assert says_thin(why)


@pytest.mark.parametrize(
    "why",
    [
        "Grows thin crystal films for lantern sensors.",
        "Models thin soap films stretched on wire frames.",
        "Leads the NO project on nitric oxide signalling.",
        "Uncertainty bands for snail-migration forecasts.",
        "Indexes uncertain sensor logs from tide gauges.",
    ],
)
def test_thin_research_topics_are_not(why: str) -> None:
    assert not says_thin(why)


@pytest.mark.parametrize(
    "text",
    [
        "Faster AI advances shorten their own runway",
        "Chatbot accuracy on triage vignettes",
        "Voice assistants and how shoppers pick brands",
        "Robot tutors and how children take turns",
        "Adversarial perturbations that shield illustrators' styles at Example Lab",
    ],
)
def test_ai_named_as_a_thing_in_the_world_is_about_ai(text: str) -> None:
    assert about_ai(text)


@pytest.mark.parametrize(
    "text",
    [
        "lattice gauge methods for wide neural network models",
        "Blow-up rates in the diffusion model",
        "Contrastive relaxation in pumped lossy spin chains",
    ],
)
def test_ml_theory_or_another_fields_model_is_not(text: str) -> None:
    assert not about_ai(text)
