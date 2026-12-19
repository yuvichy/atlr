"""The service behind /api/me and ``atelier me``: background jobs, applying suggestions."""

import contextlib
import json
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.collectors.discovery import RunnerError
from atelier.fit import load_fit
from atelier.me.areas import save_interest_weights
from atelier.me.fitedit import Edit  # noqa: F401
from atelier.me.rate import Person
from atelier.me.ratings import Busy
from atelier.me.service import MeError, MeService
from atelier.model_config import Models

NOW = datetime(2026, 12, 19, 10, 0)
FIT_TOML = """[fit]
enabled = true
exclusions = ["mineral"]

[fit.interests]
"tide pools" = ["intertidal"]
"""


@contextlib.contextmanager
def free() -> Iterator[None]:
    yield


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "local" / "me"
        self.fit = tmp_path / "fit.toml"
        self.fit.write_text(FIT_TOML, encoding="utf-8")
        self.people = [
            Person(f"{n:016x}", {"id": f"{n:016x}", "name": f"Person {n}"}) for n in range(12)
        ]
        self.suggest_reply = json.dumps(
            {
                "profile": "Drawn to brains.",
                "items": [
                    {
                        "action": "add_interest",
                        "term": "spiking networks",
                        "group": "tide pools",
                        "reason": "r",
                        "quote": "I built spiking networks",
                    },
                    {
                        "action": "add_exclusion",
                        "term": "geology",
                        "reason": "r",
                        "quote": "no rocks please",
                    },
                ],
            }
        )
        self.rate_fail = False
        self.refreshed = 0
        self.refresh_fails = False
        self.prompts: list[str] = []
        self.runner_missing = False
        self.corrections: list[Any] = []
        self.models_asked: list[str] = []
        self.models = Models()
        self.areas: Path | None = None
        self.summary: Path | None = None

    def runner(self, model: str) -> Any:
        self.models_asked.append(model)
        if self.runner_missing:
            return None

        def run(prompt: str, **_options: object) -> str:
            self.prompts.append(prompt)
            if "rate how well" in prompt or "You rate" in prompt:
                if self.rate_fail:
                    raise RunnerError("claude exited with status 1")
                import re

                ids = re.findall(r'"id": "([0-9a-f]{16})"', prompt)
                return json.dumps([{"id": i, "score": 2, "why": f"{model} ok"} for i in ids])
            return self.suggest_reply

        return run

    def tiers(self) -> dict[str, int]:
        return {"core": 1, "maybe": 2, "off-topic": 3}

    def refresh(self) -> dict[str, int]:
        if self.refresh_fails:
            raise OSError("site folder is read-only")
        self.refreshed += 1
        return {"core": 4, "maybe": 5, "off-topic": 6}

    def service(self) -> MeService:
        return MeService(
            self.root,
            fit_path=self.fit,
            runner_for=self.runner,
            people=lambda: self.people,
            tiers=self.tiers,
            refresh=self.refresh,
            lock=free,
            clock=lambda: NOW,
            workers=2,
            corrections=lambda: self.corrections,
            models=self.models,
            areas_path=self.areas,
            summary_path=self.summary,
        )


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def upload(svc: MeService) -> None:
    svc.materials.add("resume.md", "resume", b"I built spiking networks\nand more")
    svc.materials.add("notes.txt", "writing", b"no rocks please")


def test_D155_the_state_carries_your_summary_and_the_areas_ratings_use(world: World) -> None:
    before = world.service().state()
    assert before["about"] is None and before["areas"] is None and before["moved"] is None
    with pytest.raises(MeError, match="no summary"):
        world.service().confirm("k")
    world.areas = world.root.parent / "interest-areas.json"
    world.summary = world.root / "summaries" / "interests.md"
    assert world.service().state()["areas"] is None  # no file yet
    world.summary.parent.mkdir(parents=True)
    world.summary.write_text("## Likes\n- kites [S] and tides\n", encoding="utf-8")
    save_interest_weights(world.areas, [{"name": "Kites", "weight": 1}], ["ledgers"])
    out = world.service().state()
    assert out["areas"]["areas"][0]["name"] == "Kites"
    # a name an older seed cut off at its cap is shown whole, from your own line; stored as it is
    line = "Whatever lies close to these: kites that cross over into another sport"
    world.areas.with_name("fit-profile.md").write_text(f"## Research areas\n- {line}.\n- Kites\n")
    save_interest_weights(world.areas, [{"name": line[:60], "weight": 1}], ["ledgers"])
    (area,) = world.service().state()["areas"]["areas"]
    assert (area["name"], area["said"]) == (line[:60], line)
    # and so is what an area covers (D183), but never a text you shortened yourself
    long_ = "wind over rivers, " * 14 + "and the banks they keep"
    world.areas.with_name("fit-profile.md").write_text(
        f"## Research areas\n- **Kites**: {long_[:126]}\n  - {long_[126:]}\n"
    )
    cut = long_[:200].rsplit(" ", 1)[0].rstrip(",")
    for kept, shown in ((cut, long_), (long_[:200].strip(), long_), ("wind over", "wind over")):
        area = {"name": "Kites", "weight": 1, "description": kept}
        save_interest_weights(world.areas, [area], ["ledgers"])
        (got,) = world.service().state()["areas"]["areas"]
        assert (got["description"], got["about"]) == (kept, shown)
    # a remark on the list that an older seed kept is no exclusion
    avoid = ["ledgers", "The point of this list: do not leave out tides."]
    save_interest_weights(world.areas, [{"name": "Kites", "weight": 1}], avoid)
    out = world.service().state()
    assert out["areas"]["areas"][0]["said"] == "Kites"
    assert out["areas"]["not_interested"] == ["ledgers"]
    assert out["about"]["sections"] == [
        {"title": "Likes", "points": [{"lead": "kites", "text": "kites and tides"}]}
    ]
    assert world.service().confirm(out["about"]["key"])["confirmed"] == NOW.isoformat()


def test_state_before_anything(world: World) -> None:
    out = world.service().state()
    assert out["materials"] == [] and out["suggestions"] is None
    assert out["ratings_summary"] == {
        "rated": 0,
        "total": 12,
        "model": None,
        "running": False,
        "calibration": None,
    }
    assert out["jobs"] == {
        "suggest": {"running": False, "error": None},
        "rate": {"running": False, "error": None, "message": None},
    }
    assert len(out["token"]) > 20


def test_suggest_runs_in_the_background_and_saves(world: World) -> None:
    svc = world.service()
    upload(svc)
    assert svc.start_suggest() is True
    svc.wait()
    out = svc.state()
    assert out["jobs"]["suggest"] == {"running": False, "error": None}
    sug = out["suggestions"]
    assert sug["profile"] == "Drawn to brains." and [i["status"] for i in sug["items"]] == [
        "pending",
        "pending",
    ]
    assert (world.root / "suggestions.json").exists()


def test_suggest_without_materials_or_claude_reports_an_error(world: World) -> None:
    svc = world.service()
    svc.start_suggest()
    svc.wait()
    assert "Upload" in svc.state()["jobs"]["suggest"]["error"]
    upload(svc)
    world.runner_missing = True
    svc.start_suggest()
    svc.wait()
    assert "claude" in svc.state()["jobs"]["suggest"]["error"]


def test_a_bad_fit_file_is_a_job_error(world: World) -> None:
    svc = world.service()
    upload(svc)
    world.fit.write_text("[fit\nbroken", encoding="utf-8")
    svc.start_suggest()
    svc.wait()
    assert "fit.toml" in svc.state()["jobs"]["suggest"]["error"]


def test_a_second_start_while_running_does_not_start_another(world: World) -> None:
    svc = world.service()
    upload(svc)
    gate = threading.Event()
    inner = world.runner

    def slow(model: str) -> Any:
        run = inner(model)

        def go(prompt: str, **_options: object) -> str:
            gate.wait(2)
            return str(run(prompt))

        return go

    svc.runner_for = slow
    assert svc.start_suggest() is True
    assert svc.start_suggest() is False
    assert svc.state()["jobs"]["suggest"]["running"] is True
    gate.set()
    svc.wait()


def test_an_unexpected_failure_still_ends_the_job(world: World) -> None:
    svc = world.service()
    upload(svc)

    def boom(model: str) -> Any:
        raise KeyError("bug")

    svc.runner_for = boom
    svc.start_suggest()
    svc.wait()
    job = svc.state()["jobs"]["suggest"]
    assert job["running"] is False and "unexpected" in job["error"]


def test_apply_edits_fit_toml_marks_items_and_returns_tiers(world: World) -> None:
    svc = world.service()
    upload(svc)
    svc.start_suggest()
    svc.wait()
    ids = [i["id"] for i in svc.state()["suggestions"]["items"]]
    out = svc.apply(ids[:1], "apply")
    assert out["tiers"] == {"core": 4, "maybe": 5, "off-topic": 6} and world.refreshed == 1
    assert [i["status"] for i in out["items"]] == ["applied", "pending"]
    assert out["profile_approved"] is True and out["errors"] == []
    cfg = load_fit(world.fit)
    assert "spiking networks" in cfg.interests[0].terms and "geology" not in cfg.exclusions
    out = svc.apply(ids[1:], "dismiss")
    assert [i["status"] for i in out["items"]] == ["applied", "dismissed"]
    assert out["tiers"] == {"core": 1, "maybe": 2, "off-topic": 3} and world.refreshed == 1


def test_apply_reports_refused_edits_and_leaves_them_pending(world: World) -> None:
    svc = world.service()
    upload(svc)
    world.suggest_reply = json.dumps(
        {
            "profile": "p",
            "items": [
                {
                    "action": "remove_interest",
                    "term": "intertidal",
                    "reason": "r",
                    "quote": "no rocks please",
                }
            ],
        }
    )
    svc.start_suggest()
    svc.wait()
    item_id = svc.state()["suggestions"]["items"][0]["id"]
    out = svc.apply([item_id], "apply")
    assert out["items"][0]["status"] == "pending"
    assert out["errors"][0]["id"] == item_id and "last term" in out["errors"][0]["error"]
    assert world.refreshed == 0


def test_apply_with_no_ids_only_approves_the_profile(world: World) -> None:
    svc = world.service()
    upload(svc)
    svc.start_suggest()
    svc.wait()
    out = svc.apply([], "apply")
    assert out["profile_approved"] is True and world.refreshed == 0


def test_apply_input_errors(world: World) -> None:
    svc = world.service()
    with pytest.raises(MeError, match="no suggestions"):
        svc.apply([], "apply")
    upload(svc)
    svc.start_suggest()
    svc.wait()
    with pytest.raises(MeError, match="apply or dismiss"):
        svc.apply([], "explode")
    with pytest.raises(MeError, match="ids"):
        svc.apply("nope", "apply")  # type: ignore[arg-type]
    out = svc.apply(["unknown-id"], "dismiss")
    assert all(i["status"] == "pending" for i in out["items"])


def test_a_failing_refresh_is_not_fatal(world: World) -> None:
    svc = world.service()
    upload(svc)
    svc.start_suggest()
    svc.wait()
    world.refresh_fails = True
    ids = [i["id"] for i in svc.state()["suggestions"]["items"]]
    out = svc.apply(ids[:1], "apply")
    assert out["items"][0]["status"] == "applied"
    assert out["tiers"] == {"core": 1, "maybe": 2, "off-topic": 3}
    assert "site" in out["refresh_error"]


def test_rate_runs_calibrates_saves_and_refreshes(world: World) -> None:
    svc = world.service()
    assert svc.start_rate() is True
    svc.wait()
    out = svc.state()
    assert out["jobs"]["rate"]["error"] is None
    summary = out["ratings_summary"]
    assert summary["rated"] == 12 and summary["total"] == 12 and summary["running"] is False
    assert summary["model"] == "claude-opus-5-6"  # the configured top model, no calibration
    assert set(world.models_asked) == {"claude-opus-5-6"}
    assert world.refreshed == 1
    assert "rated 12" in out["jobs"]["rate"]["message"]
    # nothing changed: the second run is a no-op and says so
    svc.start_rate()
    svc.wait()
    assert "up to date" in svc.state()["jobs"]["rate"]["message"]


def test_rate_failures_are_reported(world: World) -> None:
    svc = world.service()
    world.rate_fail = True
    svc.start_rate()
    svc.wait()
    msg = svc.state()["jobs"]["rate"]["message"]
    assert "failed" in msg
    world.runner_missing = True
    svc.start_rate()
    svc.wait()
    assert "claude" in svc.state()["jobs"]["rate"]["error"]


def test_the_approved_profile_reaches_the_rating_prompt_not_the_resume(world: World) -> None:
    svc = world.service()
    upload(svc)
    svc.start_suggest()
    svc.wait()
    svc.apply([], "apply")
    svc.start_rate()
    svc.wait()
    rate_prompts = [p for p in world.prompts if "You rate" in p]
    assert rate_prompts and all("Drawn to brains." in p for p in rate_prompts)
    assert not any("I built spiking networks" in p for p in rate_prompts)


def test_a_busy_lock_surfaces_as_busy_from_the_lock_factory(world: World) -> None:
    @contextlib.contextmanager
    def busy() -> Iterator[None]:
        raise Busy("held")
        yield

    svc = world.service()
    svc.store.lock = busy
    svc.store.attempts = 1
    svc.start_rate()
    svc.wait()
    assert "could not be saved" in svc.state()["jobs"]["rate"]["message"]


def test_a_failing_refresh_after_rating_is_not_an_error(world: World) -> None:
    world.refresh_fails = True
    svc = world.service()
    svc.start_rate()
    svc.wait()
    job = svc.state()["jobs"]["rate"]
    assert job["error"] is None and "rated 12" in job["message"]


def test_a_dismissal_made_while_suggesting_is_not_lost(world: World) -> None:
    svc = world.service()
    upload(svc)
    svc.suggest_now()
    first_id = svc.state()["suggestions"]["items"][0]["id"]
    inner = world.runner

    def during(model: str) -> Any:
        run = inner(model)

        def go(prompt: str, **_options: object) -> str:
            svc.apply([first_id], "dismiss")  # the user acts while the model thinks
            return str(run(prompt))

        return go

    svc.runner_for = during
    svc.suggest_now()
    items = {i["id"]: i["status"] for i in svc.state()["suggestions"]["items"]}
    assert items[first_id] == "dismissed"


def evidence_service(
    world: World, reply: Any, lock: Any = free, asked: list[str] | None = None
) -> MeService:
    from atelier.me.evidence import EvidencePerson

    people = [
        EvidencePerson(
            f"p{i}",
            {"id": f"p{i}", "name": f"N{i}", "summary": "Builds the Zorblat sampler.",
             "topics": [], "one_liner": "", "recent_works": []},
        )
        for i in range(2)
    ]  # fmt: skip

    def runner(model: str) -> Any:
        if asked is not None:
            asked.append(model)
        return reply

    return MeService(
        world.root,
        fit_path=world.fit,
        runner_for=runner,
        people=lambda: world.people,
        tiers=world.tiers,
        refresh=world.refresh,
        lock=lock,
        clock=lambda: NOW,
        workers=1,
        evidence_people=lambda: people,
        models=world.models,
    )


def test_evidence_reports_failed_chunks_and_generic_whys(world: World) -> None:
    def junk(prompt: str, **_options: object) -> str:
        return "no json"

    text = evidence_service(world, junk).evidence_now()
    assert "2 people" not in text and "1 chunks failed" in text

    sig = {"value": False, "evidence": "e"}

    def generic(prompt: str, **_options: object) -> str:
        return json.dumps(
            [
                {"id": f"p{i}", "fit": 3, "why": "Nice AI match.", "ai_role": "none",
                 "ai_evidence": "", "fields": ["CS"],
                 "signals": {k: sig for k in ("frontier", "cross_field", "public_presence", "builds_things")}}
                for i in range(2)
            ]
        )  # fmt: skip

    assert "2 had no concrete why" in evidence_service(world, generic).evidence_now()


def test_evidence_says_when_results_could_not_be_saved(world: World) -> None:
    from atelier.me.ratings import Busy

    @contextlib.contextmanager
    def busy() -> Iterator[None]:
        raise Busy("held")
        yield  # pragma: no cover

    sig = {"value": False, "evidence": "e"}

    def good(prompt: str, **_options: object) -> str:
        return json.dumps(
            [
                {"id": f"p{i}", "fit": 3, "why": "Builds the Zorblat sampler.", "ai_role": "none",
                 "ai_evidence": "", "fields": ["CS"],
                 "signals": {k: sig for k in ("frontier", "cross_field", "public_presence", "builds_things")}}
                for i in range(2)
            ]
        )  # fmt: skip

    svc = evidence_service(world, good, busy)
    svc.store.sleep = lambda s: None
    assert "2 could not be saved" in svc.evidence_now()


def test_every_step_uses_its_configured_model(world: World) -> None:
    world.models = Models(
        suggest="s-model", rate="r-model", rate_candidate="c-model", evidence="e-model"
    )
    svc = world.service()
    upload(svc)
    svc.suggest_now()
    assert world.models_asked == ["s-model"]
    assert svc.state()["suggestions"]["model"] == "s-model"
    world.models_asked.clear()
    assert "rated 12 with r-model" in svc.rate_now()
    assert set(world.models_asked) == {"r-model"}


def test_auto_calibrates_the_configured_pair(world: World) -> None:
    world.models = Models(rate="r-model", rate_candidate="c-model")
    svc = world.service()
    svc.rate_now(mode="auto", calibrate=5)
    assert set(world.models_asked) == {"r-model", "c-model"}
    cal = svc.state()["ratings_summary"]["calibration"]
    assert (cal["reference"], cal["candidate"]) == ("r-model", "c-model")


def test_evidence_uses_the_configured_model(world: World) -> None:
    world.models = Models(evidence="e-model")
    asked: list[str] = []
    text = evidence_service(world, lambda prompt, **_: "no json", asked=asked).evidence_now()
    assert asked == ["e-model"] and "with e-model" in text
