"""``atelier me suggest|rate`` and the served ``/api/me``, end to end over the fake world with a
fake ``claude`` (no model is ever called)."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import TODAY, items_by_title, setup_root, site_data
from test_cli import Recorder, atelier, hooks

from atelier.cli import Hooks, main
from atelier.collectors.discovery import Runner
from atelier.me.materials import Materials
from atelier.me.ratings import SIGNALS
from atelier.pipeline import Paths

FIT = """[fit]
enabled = true
exclusions = ["mineral"]

[fit.interests]
"ML" = ["machine learning"]
"""
SUGGEST = {
    "profile": "Drawn to machine learning.",
    "items": [
        {
            "action": "add_interest",
            "term": "quantum machines",
            "group": "quantum",
            "reason": "r",
            "quote": "I love quantum machines",
        }
    ],
}


def fake_factory(calls: list[tuple[str, str]]) -> Callable[[str, str], Runner]:
    def factory(exe: str, model: str) -> Runner:
        def run(prompt: str, **_options: object) -> str:
            calls.append((exe, model))
            if "You rate" in prompt:
                ids = re.findall(r'"id": "([0-9a-f]{16})"', prompt)
                return json.dumps(
                    [{"id": i, "score": 3, "why": f"{model} sees a fit"} for i in ids]
                )
            return json.dumps(SUGGEST)

        return run

    return factory


@pytest.fixture
def world(tmp_path: Path) -> tuple[Recorder, Path, Hooks, list[tuple[str, str]]]:
    root = tmp_path / "root"
    paths = setup_root(root)
    (root / "local" / "fit.toml").write_text(FIT, encoding="utf-8")
    rec = Recorder()
    calls: list[tuple[str, str]] = []
    h = hooks(rec, tmp_path)
    h.runner_factory = fake_factory(calls)
    assert atelier(rec, tmp_path, root, "run") == 0
    assert paths.state.exists()
    return rec, root, h, calls


def run_me(root: Path, h: Hooks, *args: str) -> int:
    return main(["--root", str(root), "me", *args], hooks=h)


def test_suggest_then_rate_writes_ratings_into_the_site_data(
    world: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    _, root, h, calls = world
    paths = Paths.under(root)
    Materials(paths.me).add("resume.md", "resume", b"I love quantum machines and neurons")
    assert run_me(root, h, "suggest") == 0
    out = capsys.readouterr().out
    assert "Drawn to machine learning." in out and "add_interest: quantum machines" in out
    assert calls and calls[0] == ("/usr/local/bin/claude", "claude-opus-5-6")
    sug = json.loads((paths.me / "suggestions.json").read_text())
    assert sug["items"][0]["status"] == "pending"

    calls.clear()
    assert run_me(root, h, "rate", "--workers", "3", "--calibrate", "5", "--limit", "5") == 0
    assert {m for _, m in calls} == {"claude-opus-5-6"}  # the top model, no calibration
    calls.clear()
    assert run_me(root, h, "rate", "--model", "auto", "--workers", "3", "--calibrate", "5") == 0
    out = capsys.readouterr().out
    assert "rated" in out
    assert {m for _, m in calls} == {"claude-opus-5-6", "claude-sonnet-5-6"}  # calibration
    data = site_data(paths)
    rated = [i for i in data["items"] if i["rating"]]
    assert rated and all(i["rating"]["score"] == 3 for i in rated)
    assert all("rating" in i for i in data["items"])
    assert items_by_title(paths)
    # incremental: nothing to do the second time
    calls.clear()
    assert run_me(root, h, "rate") == 0
    assert "up to date" in capsys.readouterr().out and calls == []


def test_suggest_without_materials_or_claude_is_a_plain_error(
    world: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    _, root, h, _ = world
    assert run_me(root, h, "suggest") == 1
    assert "Upload" in capsys.readouterr().err
    h.which = lambda name: None
    assert run_me(root, h, "rate") == 1
    assert "claude" in capsys.readouterr().err


def test_rate_options_are_bounded() -> None:
    from atelier.cli import build_parser

    parser = build_parser()
    ns = parser.parse_args(["me", "rate", "--model", "haiku", "--workers", "2", "--limit", "5"])
    assert (ns.model, ns.workers, ns.limit, ns.calibrate) == ("haiku", 2, 5, 40)
    assert parser.parse_args(["me", "rate", "--model", "auto"]).model == "auto"
    assert parser.parse_args(["me", "rate"]).model is None  # local/models.toml decides
    assert parser.parse_args(["me", "rate"]).workers == 8
    with pytest.raises(SystemExit):
        parser.parse_args(["me", "rate", "--workers", "0"])
    with pytest.raises(SystemExit):
        parser.parse_args(["me", "rate", "--model", "gpt"])


def test_serve_offers_the_me_service(world: Any, tmp_path: Path) -> None:
    rec, root, h, _ = world
    assert main(["--root", str(root), "serve", "--port", "0"], hooks=h) == 0
    srv = h_served(rec)
    assert srv.me is not None and srv.me.root == root / "local" / "me"
    state = srv.me.state()
    assert state["ratings_summary"]["total"] > 0


def h_served(rec: Recorder) -> Any:
    return rec.served[-1]


def test_apply_through_the_service_regenerates_the_site_and_counts_tiers(
    world: Any, tmp_path: Path
) -> None:
    rec, root, h, _ = world
    main(["--root", str(root), "serve", "--port", "0"], hooks=h)
    svc = rec.served[-1].me
    Materials(svc.root).add("resume.md", "resume", b"I love quantum machines")
    svc.start_suggest()
    svc.wait()
    item_id = svc.state()["suggestions"]["items"][0]["id"]
    out = svc.apply([item_id], "apply")
    assert out["items"][0]["status"] == "applied" and "refresh_error" not in out
    assert sum(out["tiers"].values()) > 0
    assert "quantum machines" in (root / "local" / "fit.toml").read_text()
    fit = site_data(Paths.under(root))["fit"]
    assert any("quantum machines" in i["topics"] for i in fit["interests"])


def test_serve_without_ai_has_no_runner(tmp_path: Path) -> None:
    root = tmp_path / "root"
    setup_root(root)
    rec = Recorder()
    h = hooks(rec, tmp_path)
    assert main(["--root", str(root), "serve", "--port", "0", "--no-ai"], hooks=h) == 0
    assert rec.served[-1].me.runner_for("sonnet") is None


def test_wiring_edge_cases(tmp_path: Path) -> None:
    from datetime import datetime

    from atelier.me.ratings import Busy
    from atelier.me.wiring import build_service
    from atelier.pipeline import run_lock

    paths = Paths.under(tmp_path / "bare")
    svc = build_service(paths, lambda model: None, clock=lambda: datetime(2026, 12, 19, 9))
    assert list(svc.people()) == []  # no state yet
    assert svc.tiers() == {}  # no fit.toml
    paths.lock.parent.mkdir(parents=True)
    with run_lock(paths.lock), pytest.raises(Busy), svc.store.lock():
        pass


PROMPTS: list[str] = []


def evidence_factory(calls: list[tuple[str, str]]) -> Callable[[str, str], Runner]:
    def factory(exe: str, model: str) -> Runner:
        def run(prompt: str, **_options: object) -> str:
            calls.append((exe, model))
            PROMPTS.append(prompt)
            ids = re.findall(r'"id": "([0-9a-f]{16})"', prompt)
            sig = {"value": True, "evidence": "e"}
            why = "Builds fake quantum machines, which connects to your quantum interest."
            return json.dumps(
                [
                    {
                        "id": i,
                        "fit": 4,
                        "why": why,
                        "signals": {k: sig for k in SIGNALS},
                        "ai_role": "builds_ai",
                        "ai_evidence": "quantum machines",
                        "fields": ["Physics"],
                    }
                    for i in ids
                ]
            )

        return run

    return factory


def test_evidence_rates_people_with_summaries_into_the_site_data(
    world: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    _, root, h, _ = world
    calls: list[tuple[str, str]] = []
    h.runner_factory = evidence_factory(calls)
    paths = Paths.under(root)
    (root / "local").mkdir(exist_ok=True)
    (root / "local" / "fit-profile.md").write_text(
        "## Research areas\n- **Quantum machines**: qubits.\n## Not interested\n- geology\n",
        encoding="utf-8",
    )
    (root / "local" / "rating-tiers.md").write_text("TIER-NOTE-PRIVATE", encoding="utf-8")
    assert run_me(root, h, "evidence", "--workers", "2") == 0
    assert any("TIER-NOTE-PRIVATE" in p for p in PROMPTS)
    out = capsys.readouterr().out
    assert "rated" in out and "fit counts" in out and "Quantum machines" not in out
    areas_file = root / "local" / "interest-areas.json"
    assert json.loads(areas_file.read_text())["areas"][0]["name"] == "Quantum machines"
    assert {m for _, m in calls} == {"claude-opus-5-6"}
    items = site_data(paths)["items"]
    rated = [i for i in items if i["evidence"]]
    assert rated and all(i["evidence"]["fit"] == 4 for i in rated)
    assert all(i["profile"]["summary"] for i in rated)
    assert all("evidence" in i for i in items)
    calls.clear()  # incremental
    assert run_me(root, h, "evidence") == 0
    assert "rated 0" in capsys.readouterr().out and calls == []
    areas = json.loads(areas_file.read_text())
    areas["areas"][0]["weight"] = 0.3  # a Settings edit: everyone is rated again
    areas_file.write_text(json.dumps(areas))
    assert run_me(root, h, "evidence") == 0
    assert calls  # the new areas gave a new rubric key
    assert run_me(root, h, "evidence", "--only", "nobody at all") == 0
    h.which = lambda name: None
    assert run_me(root, h, "evidence") == 1


def test_thin_looks_up_people_with_no_summary_and_caches(
    world: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    _, root, h, _ = world
    paths = Paths.under(root)
    assert run_me(root, h, "thin", "--budget", "500") == 0
    out = capsys.readouterr().out
    assert "looked at" in out and "stay unrated" in out
    assert paths.thin.exists()
    assert run_me(root, h, "thin") == 0
    assert "looked at 0" in capsys.readouterr().out


def test_thin_needs_a_run_first_and_reports_a_busy_lock(
    world: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, root, h, _ = world
    paths = Paths.under(root)
    from atelier.pipeline import run_lock

    with run_lock(paths.lock, holder="other"):
        assert run_me(root, h, "thin") == 1
    assert "thin" in capsys.readouterr().err
    paths.state.unlink()
    assert run_me(root, h, "thin") == 1
    assert "run `atelier run` first" in capsys.readouterr().err


def test_thin_prints_warnings_and_names_people_left_unrated(
    world: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from atelier import cli
    from atelier.enrich.thin import ThinReport

    def fake(items: Any, cache: Any, *, warnings: list[str], **kw: Any) -> Any:
        warnings.append("OpenAlex was grumpy")
        return cache, ThinReport(looked_at=1, empty=["Zed Ghost", "Adaline Nobody"])

    monkeypatch.setattr(cli, "enrich_thin", fake)
    _, root, h, _ = world
    assert run_me(root, h, "thin") == 0
    out = capsys.readouterr().out
    assert "warning: OpenAlex was grumpy" in out and "Adaline Nobody, Zed Ghost" in out


def test_evidence_waits_for_the_thin_lookup_then_rates_after_it(
    world: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from dataclasses import replace

    from atelier.enrich.thin import load_cache, thin_people
    from atelier.state import load_state, save_state

    _, root, h, _ = world
    calls: list[tuple[str, str]] = []
    h.runner_factory = evidence_factory(calls)
    paths = Paths.under(root)
    items = load_state(paths.state, today=TODAY, warnings=[])
    # people with no summary but with topics: rateable on their own, yet they wait
    items = [
        replace(i, profile=replace(i.profile, summary=None))
        if i.profile and i.profile.summary
        else i
        for i in items
    ]
    save_state(paths.state, items)
    thin = {i.id for i in thin_people(items)}
    assert thin  # the fake world has people with no summary
    paths.thin.unlink(missing_ok=True)  # nobody has been looked up yet
    PROMPTS.clear()
    assert run_me(root, h, "evidence") == 0
    out = capsys.readouterr().out
    assert f"{len(thin)} people with no summary wait for their lookup" in out
    assert not any(pid in p for p in PROMPTS for pid in thin)  # not rated on nothing
    assert run_me(root, h, "thin") == 0
    assert set(load_cache(paths.thin)) >= thin
    capsys.readouterr()
    assert run_me(root, h, "evidence") == 0
    assert "wait for their lookup" not in capsys.readouterr().out
    assert any(pid in p for p in PROMPTS for pid in thin)  # rated after the lookup
