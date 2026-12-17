"""The ``atelier`` command line, with injected fakes (env, opener, launchctl, HOME, server)."""

import argparse
import json
import shutil
import socket
import subprocess
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from pipeline_world import TODAY, FakeRunner, items_by_title, make_env, setup_root, site_data
from research_fixture import PEOPLE as RESEARCH
from research_fixture import write_research

from atelier import cli, pipeline, tls
from atelier.cli import Hooks, main
from atelier.collectors.discovery import Runner, RunnerError, default_runner
from atelier.install import REFRESH_LABEL, SERVE_LABEL
from atelier.model_config import Models
from atelier.pipeline import Env, LastRun, Paths, load_last_run, run_lock, save_last_run
from atelier.server import AtelierServer
from atelier.state import load_dismissed, load_state

KNOWN = """
[[known]]
title = "Quantum Fellowship"

[[known]]
professor = "Azra Example"
kind = "lab"

[[known]]
url = "https://www.uchicago.edu/ml-ra"
"""


class Recorder:
    def __init__(self) -> None:
        self.opened: list[str] = []
        self.envs: list[argparse.Namespace] = []
        self.launchctl_calls: list[list[str]] = []
        self.served: list[AtelierServer] = []
        self.runner = FakeRunner()
        self.today = TODAY
        self.notices: list[tuple[str, str]] = []

    def make_env(self, args: argparse.Namespace) -> Env:
        self.envs.append(args)
        return make_env(runner=self.runner, no_ai=getattr(args, "no_ai", False), today=self.today)

    def notify(self, title: str, message: str) -> None:
        self.notices.append((title, message))

    def opener(self, url: str) -> bool:
        self.opened.append(url)
        return True

    def launchctl(self, args: list[str]) -> int:
        self.launchctl_calls.append(args)
        return 0

    def serve(self, srv: AtelierServer) -> None:
        self.served.append(srv)
        srv.server_close()


@pytest.fixture
def rec() -> Recorder:
    return Recorder()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    setup_root(tmp_path / "root")
    return tmp_path / "root"


def no_model(_exe: str, _model: str) -> Runner:
    """No test may start the real ``claude``: the refresh's rating step fails, as signed out."""

    def run(_prompt: str, **_options: object) -> str:
        raise RunnerError("no model in tests")

    return run


def hooks(rec: Recorder, tmp_path: Path, *, running: bool = False) -> Hooks:
    return Hooks(
        make_env=rec.make_env,
        opener=rec.opener,
        launchctl=rec.launchctl,
        home=tmp_path / "home",
        uid=501,
        which=lambda name: f"/usr/local/bin/{name}",
        serve=rec.serve,
        server_running=lambda _port: running,
        notify=rec.notify,
        runner_factory=no_model,
    )


def atelier(rec: Recorder, tmp_path: Path, root: Path, *args: str, running: bool = False) -> int:
    return main(["--root", str(root), *args], hooks=hooks(rec, tmp_path, running=running))


# ---- run --------------------------------------------------------------------------------------


def test_run_full_then_opens_the_file_when_no_server(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "run") == 0
    paths = Paths.under(root)
    assert rec.opened == [(paths.site / "index.html").resolve().as_uri()]
    out = capsys.readouterr().out
    assert "collect: faculty directories" in out and "write site" in out
    assert "Azra Example" in items_by_title(paths)


def test_run_opens_the_local_server_when_it_is_running(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    assert atelier(rec, tmp_path, root, "run", "--port", "9999", running=True) == 0
    assert rec.opened == ["http://127.0.0.1:9999/"]


def test_run_no_open_no_ai_and_budget(rec: Recorder, tmp_path: Path, root: Path) -> None:
    assert atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai", "--profile-budget", "1") == 0
    assert rec.opened == [] and rec.runner.prompts == []
    assert rec.envs[0].no_ai is True


def test_profile_budget_is_passed_through(rec: Recorder, tmp_path: Path, root: Path) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--profile-budget", "1")
    assert rec.runner.kinds().count("profiles") == 1


def test_if_due_runs_light_when_not_due(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    capsys.readouterr()
    rec.today = TODAY + timedelta(days=13)
    rec.runner = FakeRunner()
    assert atelier(rec, tmp_path, root, "run", "--no-open", "--if-due") == 0
    out = capsys.readouterr().out
    assert "not due" in out and "light: re-check program pages" in out
    assert "collect: faculty directories" not in out
    assert rec.runner.prompts == []
    last = load_last_run(Paths.under(root).last_run, today=rec.today, warnings=[])
    assert last is not None and last.full == TODAY and last.light == rec.today


def test_if_due_runs_full_when_due(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = Paths.under(root)
    save_last_run(paths.last_run, LastRun(full=TODAY - timedelta(days=14)))
    assert atelier(rec, tmp_path, root, "run", "--no-open", "--if-due") == 0
    assert "collect: faculty directories" in capsys.readouterr().out


def test_light_flag(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "run", "--no-open", "--light") == 0
    assert "light: re-check program pages" in capsys.readouterr().out


def test_lock_prevents_overlapping_runs(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with run_lock(Paths.under(root).lock):
        assert atelier(rec, tmp_path, root, "run", "--no-open") == 1
        assert atelier(rec, tmp_path, root, "profile") == 1
    err = capsys.readouterr().err
    assert err.count("skipped: another atelier run is in progress") == 2
    assert not (root / "site" / "data.json").exists()
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 0


def test_a_scheduled_run_during_an_unblock_session_says_so(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with run_lock(Paths.under(root).lock, holder="unblock"):
        assert atelier(rec, tmp_path, root, "run", "--no-open") == 1
    assert "skipped: an `atelier unblock` session is open" in capsys.readouterr().err


def test_lock_is_held_during_the_run(rec: Recorder, tmp_path: Path, root: Path) -> None:
    seen: list[int] = []

    def try_second_run(_prompt: str, **_options: object) -> None:
        if not seen:
            seen.append(main(["--root", str(root), "run", "--no-open"], hooks=hooks(rec, tmp_path)))

    rec.runner = FakeRunner(on_call=try_second_run)
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 0
    assert seen == [1]


def test_missing_profile_is_a_clear_error(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / "local" / "profile.toml").unlink()
    assert atelier(rec, tmp_path, root, "run") == 1
    assert "profile.example.toml" in capsys.readouterr().err


def test_bad_sources_file_is_a_clear_error(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / "sources.toml").write_text("source = 3")
    assert atelier(rec, tmp_path, root, "run") == 1
    assert "sources.toml" in capsys.readouterr().err


def test_explicit_paths_override_the_root(rec: Recorder, tmp_path: Path, root: Path) -> None:
    other = tmp_path / "elsewhere"
    args = [
        "--sources",
        str(root / "sources.toml"),
        "--profile",
        str(root / "local" / "profile.toml"),
        "--state",
        str(other / "state.json"),
        "--site",
        str(other / "site"),
    ]
    assert main(["--root", str(root), *args, "run", "--no-open"], hooks=hooks(rec, tmp_path)) == 0
    assert (other / "state.json").exists() and (other / "site" / "data.json").exists()


def test_closes_clients_after_the_run(
    rec: Recorder, tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    envs: list[Env] = []
    original = rec.make_env

    def capture(args: argparse.Namespace) -> Env:
        env = original(args)
        envs.append(env)
        return env

    rec.make_env = capture  # type: ignore[method-assign]
    atelier(rec, tmp_path, root, "run", "--no-open")
    assert envs[0].client.is_closed and envs[0].openalex.is_closed


def test_dry_run_uses_only_fakes(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "run", "--dry-run") == 0
    out = capsys.readouterr().out
    lines = [line.strip() for line in out.splitlines() if line.strip().startswith("step")]
    assert [line.split(": ", 1)[1] for line in lines] == list(pipeline.FULL_STEPS)
    assert "dry run" in out
    assert rec.envs == [] and rec.opened == []
    assert not (root / "site" / "data.json").exists()
    assert not (root / "data" / "state.json").exists()


def test_dry_run_reads_a_registry_with_approvals_and_a_roster(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # a real data folder: robots_override needs approvals.toml beside sources.toml, and a
    # manual roster is a file beside it too; the dry run must carry both to its temp folder
    registry = Path(__file__).parent / "fixtures" / "registry"
    data = tmp_path / "data"
    shutil.copytree(registry, data)
    args = ("--sources", str(data / "sources.toml"), "run", "--dry-run")
    assert atelier(rec, tmp_path, root, *args) == 0
    out = capsys.readouterr().out
    assert "dry run done" in out
    assert rec.envs == [] and rec.opened == []


# ---- profile ----------------------------------------------------------------------------------


def test_profile_backfills_and_regenerates(rec: Recorder, tmp_path: Path, root: Path) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    rec.runner = FakeRunner()
    assert atelier(rec, tmp_path, root, "profile", "--budget", "2") == 0
    assert rec.runner.kinds() == ["profiles", "one-liners", "digest"]
    assert not getattr(rec.envs[-1], "no_ai", False)


def test_profile_without_state_reports_nothing_to_do(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "profile") == 1
    assert "atelier run" in capsys.readouterr().err


# ---- dismiss ----------------------------------------------------------------------------------


def test_dismiss_writes_the_file_updates_state_and_site(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    paths = Paths.under(root)
    item_id = str(items_by_title(paths)["Quantum Fellowship"]["id"])
    assert atelier(rec, tmp_path, root, "dismiss", item_id) == 0
    assert load_dismissed(paths.dismissed, today=TODAY, warnings=[]) == {item_id}
    assert items_by_title(paths)["Quantum Fellowship"]["status"] == "dismissed"
    assert "Quantum Fellowship" in capsys.readouterr().out

    assert atelier(rec, tmp_path, root, "dismiss", "--undo", item_id) == 0
    assert load_dismissed(paths.dismissed, today=TODAY, warnings=[]) == set()
    assert items_by_title(paths)["Quantum Fellowship"]["status"] == "active"
    state = {i.id: i for i in load_state(paths.state, today=TODAY, warnings=[])}
    assert state[item_id].status.value == "active"


def test_dismiss_unknown_id_is_still_recorded(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "dismiss", "0123456789abcdef") == 0
    paths = Paths.under(root)
    assert load_dismissed(paths.dismissed, today=TODAY, warnings=[]) == {"0123456789abcdef"}
    assert "not in the current state" in capsys.readouterr().out
    assert not (root / "site" / "data.json").exists()


def test_dismiss_rejects_malformed_ids(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "dismiss", "../../etc") == 1
    assert "16 hexadecimal" in capsys.readouterr().err


def test_dismiss_during_a_run_defers_the_site_update(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    paths = Paths.under(root)
    item_id = str(items_by_title(paths)["Quantum Fellowship"]["id"])
    with run_lock(paths.lock):
        assert atelier(rec, tmp_path, root, "dismiss", item_id) == 0
    assert load_dismissed(paths.dismissed, today=TODAY, warnings=[]) == {item_id}
    assert items_by_title(paths)["Quantum Fellowship"]["status"] == "active"
    assert "next run" in capsys.readouterr().out


def test_dismiss_reports_a_corrupt_dismissed_file(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    Paths.under(root).dismissed.write_text("{oops")
    assert atelier(rec, tmp_path, root, "dismiss", "0123456789abcdef") == 0
    assert "corrupt" in capsys.readouterr().err


# ---- check ------------------------------------------------------------------------------------


def test_check_reports_a_missing_item_and_exits_non_zero(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    (root / "known.toml").write_text(KNOWN + '\n[[known]]\ntitle = "Imaginary Prize"\n')
    capsys.readouterr()
    assert atelier(rec, tmp_path, root, "check") == 1
    out = capsys.readouterr().out
    assert "MISSING  Imaginary Prize" in out
    assert "found    Quantum Fellowship" in out
    assert "3 of 4 known opportunities found" in out


def test_check_all_found(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    known = tmp_path / "mine.toml"
    known.write_text(KNOWN)
    assert atelier(rec, tmp_path, root, "check", "--known", str(known)) == 0
    assert "3 of 3" in capsys.readouterr().out


def test_check_with_no_entries(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    (root / "known.toml").write_text("# nothing yet\n")
    assert atelier(rec, tmp_path, root, "check") == 0
    assert "no entries" in capsys.readouterr().out


def test_check_reads_the_private_data_folder(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    (root / "known.toml").write_text("# the root copy is ignored once private-data/ exists\n")
    (root / "private-data").mkdir()
    (root / "private-data" / "known.toml").write_text(KNOWN)
    capsys.readouterr()
    assert atelier(rec, tmp_path, root, "check") == 0
    captured = capsys.readouterr()
    assert "3 of 3" in captured.out and "demo data" not in captured.err


def test_without_private_data_the_demo_is_used_and_named(
    rec: Recorder, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bare = tmp_path / "clone"
    (bare / "demo").mkdir(parents=True)
    (bare / "demo" / "known.toml").write_text(KNOWN)
    assert atelier(rec, tmp_path, bare, "check") == 1  # no state yet
    err = capsys.readouterr().err
    assert "invented demo data" in err and "ATELIER_DATA" in err


def test_the_demo_runs_in_a_fresh_clone(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The README's commands, with nothing copied by hand: the demo starts from the example profile."""
    clone = tmp_path / "clone"
    (clone / "demo").mkdir(parents=True)
    (clone / "demo" / "sources.toml").write_bytes((root / "sources.toml").read_bytes())
    profile = clone / "local" / "profile.toml"
    assert atelier(rec, tmp_path, clone, "run", "--no-open") == 0
    assert profile.read_bytes() == (cli.ROOT / "profile.example.toml").read_bytes()
    assert "profile.example.toml" in capsys.readouterr().err
    profile.write_text(profile.read_text().replace("class_year = 0", "class_year = 2"))
    assert atelier(rec, tmp_path, clone, "run", "--no-open") == 0
    assert "class_year = 2" in profile.read_text()  # yours is never written over


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ("no_state", "atelier run"),
        ("no_known", "known list not found"),
        ("bad_known", "invalid TOML"),
    ],
)
def test_check_errors(
    rec: Recorder,
    tmp_path: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    setup: str,
    message: str,
) -> None:
    if setup != "no_state":
        atelier(rec, tmp_path, root, "run", "--no-open")
    if setup == "bad_known":
        (root / "known.toml").write_text("[[known]\n")
    if setup == "no_state":
        (root / "known.toml").write_text(KNOWN)
    assert atelier(rec, tmp_path, root, "check") == 1
    assert message in capsys.readouterr().err


# ---- serve ------------------------------------------------------------------------------------


def test_serve_builds_a_loopback_server(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "serve", "--port", "0") == 0
    srv = rec.served[0]
    assert srv.server_address[0] == "127.0.0.1"
    assert srv.site_dir == root / "site"
    assert srv.store.path == root / "local" / "tracking.json"
    assert srv.store.backups == root / "local" / "backups"
    assert srv.status_path == root / "local" / "status.json"
    assert "http://127.0.0.1:" in capsys.readouterr().out


def test_serve_offers_smart_filters_with_a_bounded_runner(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    from atelier.smart_filters import EXPAND_TIMEOUT

    assert atelier(rec, tmp_path, root, "serve", "--port", "0") == 0
    smart = rec.served[0].smart
    assert smart is not None
    assert smart.path == root / "local" / "smart_filters.json"
    runner: Any = smart.runner
    assert runner.func is default_runner
    assert runner.keywords == {
        "executable": "/usr/local/bin/claude",
        "timeout": EXPAND_TIMEOUT,
        "model": "claude-opus-5-6",
    }
    from atelier.collectors.discovery import DISALLOWED_TOOLS, runner_command

    given = {k: v for k, v in runner.keywords.items() if k != "timeout"}
    argv = runner_command(step="smart filter", **given)
    assert argv == [
        "/usr/local/bin/claude",
        "-p",
        "--output-format",
        "json",
        "--tools",
        "",
        "--disallowedTools",
        ",".join([*DISALLOWED_TOOLS, "WebSearch", "WebFetch"]),
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--restricted",
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--model",
        "claude-opus-5-6",
    ]  # the model changes --model only: no tools, web tools still denied


def test_serve_offers_search_by_meaning_on_the_configured_model(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    assert atelier(rec, tmp_path, root, "serve", "--port", "0") == 0
    meaning = rec.served[0].meaning
    assert meaning is not None
    assert meaning.path == root / "local" / "search_expansions.json"
    assert meaning.smart is rec.served[0].smart  # one service: one call at a time
    runner: Any = meaning.smart.quick_runner
    assert runner.func is default_runner
    assert runner.keywords["model"] == "claude-opus-5-6"
    expand: Any = meaning.smart.runner
    assert expand.keywords["model"] == "claude-opus-5-6"
    assert rec.served[0].me.models == Models()  # type: ignore[union-attr]


def test_serve_without_ai_still_offers_the_fallback(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    assert atelier(rec, tmp_path, root, "serve", "--port", "0", "--no-ai") == 0
    smart = rec.served[0].smart
    assert smart is not None and smart.runner is None


def test_serve_without_claude_on_path_uses_the_fallback(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    h = hooks(rec, tmp_path)
    h.which = lambda _name: None
    assert main(["--root", str(root), "serve", "--port", "0"], hooks=h) == 0
    smart = rec.served[0].smart
    assert smart is not None and smart.runner is None


def test_serve_port_in_use(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert atelier(rec, tmp_path, root, "serve", "--port", str(port)) == 1
    assert "could not listen" in capsys.readouterr().err


def test_serve_until_interrupted_closes_the_server(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from atelier.server import TrackingStore, make_server

    srv = make_server(tmp_path, TrackingStore(tmp_path / "t.json", backups=tmp_path), port=0)

    def interrupted(poll_interval: float = 0.5) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(srv, "serve_forever", interrupted)
    cli.serve_until_interrupted(srv)
    assert srv.socket.fileno() == -1


def test_server_running_detects_a_listener() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert cli.server_running(port)
    assert not cli.server_running(port)


# ---- install / uninstall -----------------------------------------------------------------------


def test_install_and_uninstall_in_a_temporary_home(
    rec: Recorder, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = Path(__file__).resolve().parents[1]
    assert main(["--root", str(repo), "install", "--hour", "7"], hooks=hooks(rec, tmp_path)) == 0
    agents = tmp_path / "home" / "Library" / "LaunchAgents"
    assert sorted(p.name for p in agents.iterdir()) == [
        f"{REFRESH_LABEL}.plist",
        f"{SERVE_LABEL}.plist",
    ]
    refresh = (agents / f"{REFRESH_LABEL}.plist").read_text()
    assert "/usr/local/bin/uv" in refresh and "/usr/local/bin/claude" in refresh
    assert "<integer>7</integer>" in refresh
    assert ["bootstrap", "gui/501", str(agents / f"{SERVE_LABEL}.plist")] in rec.launchctl_calls
    assert main(["--root", str(repo), "uninstall"], hooks=hooks(rec, tmp_path)) == 0
    assert list(agents.iterdir()) == []
    assert "removed" in capsys.readouterr().out


def test_install_no_load_and_explicit_tools(rec: Recorder, tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    args = ["install", "--no-load", "--uv", "/x/uv", "--claude", "/y/claude", "--port", "9000"]
    assert main(["--root", str(repo), *args], hooks=hooks(rec, tmp_path)) == 0
    assert rec.launchctl_calls == []
    agents = tmp_path / "home" / "Library" / "LaunchAgents"
    assert "<string>/x/uv</string>" in (agents / f"{REFRESH_LABEL}.plist").read_text()
    assert "<string>9000</string>" in (agents / f"{SERVE_LABEL}.plist").read_text()
    assert main(["--root", str(repo), "uninstall", "--no-load"], hooks=hooks(rec, tmp_path)) == 0
    assert rec.launchctl_calls == []


@pytest.mark.parametrize("missing", ["uv", "claude"])
def test_install_needs_uv_and_claude(
    rec: Recorder, tmp_path: Path, capsys: pytest.CaptureFixture[str], missing: str
) -> None:
    h = hooks(rec, tmp_path)
    h.which = lambda name: None if name == missing else f"/usr/local/bin/{name}"
    repo = Path(__file__).resolve().parents[1]
    assert main(["--root", str(repo), "install"], hooks=h) == 1
    assert f"could not find `{missing}`" in capsys.readouterr().err
    assert not (tmp_path / "home" / "Library").exists()


@pytest.mark.parametrize(("flag", "value"), [("--hour", "24"), ("--minute", "60")])
def test_install_validates_the_time(rec: Recorder, tmp_path: Path, flag: str, value: str) -> None:
    with pytest.raises(SystemExit):
        main(["install", flag, value], hooks=hooks(rec, tmp_path))


# ---- real defaults (no network, no real launchctl or claude) -----------------------------------


def test_real_env_wires_generic_clients_and_the_sandboxed_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: f"/opt/{name}")
    env = cli.real_env(argparse.Namespace(no_ai=False, claude=None))
    try:
        assert env.client.headers["user-agent"] == "research-atelier/0.1"
        assert env.openalex.headers["user-agent"] == "research-atelier/0.1"
        assert isinstance(env.runner, partial)
        assert env.runner.func is default_runner
        assert env.runner.keywords == {"executable": "/opt/claude"}
        assert env.today == env.now.date()
        assert env.links is not None
        assert env.links.headers["user-agent"] == "research-atelier/0.1"
        assert env.links.follow_redirects is False
    finally:
        env.client.close()
        env.openalex.close()
    explicit = cli.real_env(argparse.Namespace(no_ai=False, claude="/c/claude"))
    assert isinstance(explicit.runner, partial)
    assert explicit.runner.keywords == {"executable": "/c/claude"}
    off = cli.real_env(argparse.Namespace(no_ai=True, claude=None))
    assert off.runner is None


def test_real_env_page_client_trusts_the_bundled_intermediates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """people.cs.uchicago.edu's incomplete chain: page fetches verify with atelier.tls."""
    seen: list[object] = []
    real = httpx.HTTPTransport

    def recording(**kwargs: object) -> httpx.HTTPTransport:
        seen.append(kwargs.get("verify"))
        return real()

    monkeypatch.setattr("atelier.netguard.httpx.HTTPTransport", recording)
    env = cli.real_env(argparse.Namespace(no_ai=True))
    env.client.close()
    # the page client and the OpenAlex client each build a pinned transport
    assert seen and all(v is tls.ssl_context() for v in seen)


def test_real_env_without_claude_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    env = cli.real_env(argparse.Namespace())
    assert isinstance(env.runner, partial) and env.runner.keywords == {"executable": "claude"}


def test_real_launchctl_runs_the_system_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 3)

    monkeypatch.setattr("subprocess.run", fake_run)
    assert cli.run_launchctl(["bootout", "gui/501/x"]) == 3
    assert calls == [["/bin/launchctl", "bootout", "gui/501/x"]]


def test_default_opener_uses_the_browser_module(monkeypatch: pytest.MonkeyPatch) -> None:
    import webbrowser

    opened: list[str] = []

    def fake_open(url: str) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(webbrowser, "open", fake_open)
    assert Hooks().opener("http://127.0.0.1:8765/")
    assert opened == ["http://127.0.0.1:8765/"]


def test_default_hooks_are_the_real_ones() -> None:
    h = Hooks()
    assert h.make_env is cli.real_env
    assert h.launchctl is cli.run_launchctl
    assert h.serve is cli.serve_until_interrupted
    assert h.home == Path.home()


def test_main_without_a_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


def test_console_entry_point_is_declared() -> None:
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert 'atelier = "atelier.cli:main"' in text


def test_site_data_helper(rec: Recorder, tmp_path: Path, root: Path) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    assert site_data(Paths.under(root))["generated_at"]


def test_install_keeps_symlinked_tool_paths(rec: Recorder, tmp_path: Path) -> None:
    """A versioned target (e.g. ~/.local/bin/claude -> .../versions/2.1.345) must not be
    pinned: the plist keeps the stable link so tool updates keep working."""
    target = tmp_path / "versions" / "2.1.345"
    target.parent.mkdir()
    target.write_text("")
    link = tmp_path / "bin" / "claude"
    link.parent.mkdir()
    link.symlink_to(target)
    repo = Path(__file__).resolve().parents[1]
    args = ["install", "--no-load", "--uv", "/x/uv", "--claude", str(link)]
    assert main(["--root", str(repo), *args], hooks=hooks(rec, tmp_path)) == 0
    refresh = (
        tmp_path / "home" / "Library" / "LaunchAgents" / f"{REFRESH_LABEL}.plist"
    ).read_text()
    assert f"<string>{link}</string>" in refresh
    assert "2.1.345" not in refresh


def test_real_env_reads_the_openalex_key_without_printing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    (tmp_path / "local").mkdir()
    key_file = tmp_path / "local" / "openalex_key"
    key_file.write_text("cli-test-key-123\n")
    key_file.chmod(0o644)
    env = cli.real_env(argparse.Namespace(root=str(tmp_path), no_ai=True))
    try:
        assert env.openalex_keyed is True
        assert env.openalex.params["api_key"] == "cli-test-key-123"
        assert len(env.setup_warnings) == 1 and "chmod 600" in env.setup_warnings[0]
    finally:
        env.client.close()
        env.openalex.close()
    err = capsys.readouterr().err
    assert "chmod 600" in err and "cli-test-key-123" not in err
    key_file.unlink()
    plain = cli.real_env(argparse.Namespace(root=str(tmp_path), no_ai=True))
    assert plain.openalex_keyed is False and "api_key" not in plain.openalex.params
    assert plain.setup_warnings == []


# ---- browser ----------------------------------------------------------------------------------


def _env_for(tmp_path: Path, *argv: str) -> Env:
    args = cli.build_parser().parse_args(["--root", str(tmp_path), "run", *argv])
    env = cli.real_env(args)
    env.client.close()
    env.openalex.close()
    return env


def test_browser_step_is_off_without_config(tmp_path: Path) -> None:
    assert _env_for(tmp_path).browser is None
    assert _env_for(tmp_path, "--no-browser").browser is None
    assert _env_for(tmp_path, "--browser").browser is not None


def test_browser_config_file_turns_the_step_on(tmp_path: Path) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "browser.toml").write_text("enabled = true\n")
    assert _env_for(tmp_path).browser is not None
    assert _env_for(tmp_path, "--no-browser").browser is None


def test_browser_flags_are_exclusive(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["run", "--browser", "--no-browser"])


def test_browser_login_command_uses_the_profile_under_root(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    seen: list[tuple[str, Path]] = []
    h = hooks(rec, tmp_path)

    def login(site: str, profile: Path) -> int:
        seen.append((site, profile))
        return 0

    h.browser_login = login
    assert main(["--root", str(root), "browser-login", "handshake"], hooks=h) == 0
    assert seen == [("handshake", root / "local" / "browser-profile")]


def test_default_browser_login_hook_calls_the_real_login(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, Path]] = []

    def login(site: str, profile: Path) -> int:
        calls.append((site, profile))
        return 3

    monkeypatch.setattr(cli, "browser_login", login)
    assert Hooks().browser_login("handshake", tmp_path) == 3
    assert calls == [("handshake", tmp_path)]


QUEUED_SOURCES = """
[[source]]
name = "People"
url = "https://people.edu/"
kind = "lab"
automation = "manual"
fetch = "browser"

[[source]]
name = "H"
url = "https://hs.edu/stu/postings"
kind = "position"
gated = true
automation = "manual"
fetch = "browser"
login = "handshake"
"""


def _queue(root: Path) -> None:
    from atelier.collectors.browser import NeedsHuman, save_queue

    registry = root / "sources.toml"
    registry.write_text(registry.read_text() + QUEUED_SOURCES)
    save_queue(
        root / "local" / "needs_human.json",
        [
            NeedsHuman("https://people.edu/", "people.edu", "bot check", "2026-12-10", 2),
            NeedsHuman(
                "https://hs.edu/stu/postings",
                "hs.edu",
                "needs login",
                "2026-12-11",
                0,
                "H",
                "handshake",
            ),
        ],
    )


def test_unblock_list_json_opens_nothing(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    h = hooks(rec, tmp_path)
    h.unblock = lambda _root, _registry: pytest.fail("must not open a browser")
    assert main(["--root", str(root), "unblock", "--list", "--json"], hooks=h) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert main(["--root", str(root), "unblock", "--list"], hooks=h) == 0
    assert "Nothing needs a human click." in capsys.readouterr().out
    _queue(root)
    assert main(["--root", str(root), "unblock", "--list", "--json"], hooks=h) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [(i["kind"], i["priority"]) for i in listed] == [("login", 0), ("challenge", 2)]
    assert set(listed[0]) == {"url", "host", "kind", "priority"}
    assert main(["--root", str(root), "unblock", "--list"], hooks=h) == 0
    assert "0  login      https://hs.edu/stu/postings" in capsys.readouterr().out


def test_unblock_prints_the_json_summary(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    seen: list[tuple[Path, Path]] = []

    def fake_unblock(where: Path, registry: Path) -> dict[str, int]:
        seen.append((where, registry))
        return {"done": 1, "still_blocked": 0, "timed_out": 1}

    h = hooks(rec, tmp_path)
    h.unblock = fake_unblock
    assert main(["--root", str(root), "unblock"], hooks=h) == 0
    assert seen == [(root, root / "sources.toml")]
    assert json.loads(capsys.readouterr().out) == {"done": 1, "still_blocked": 0, "timed_out": 1}


def test_unblock_with_a_broken_registry_is_an_error(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(_root: Path, _registry: Path) -> dict[str, int]:
        raise ValueError("sources.toml: invalid TOML")

    h = hooks(rec, tmp_path)
    h.unblock = broken
    assert main(["--root", str(root), "unblock"], hooks=h) == 1
    assert "invalid TOML" in capsys.readouterr().err


def test_default_unblock_hook_calls_the_real_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, root: Path
) -> None:
    calls: list[tuple[Path, int]] = []

    def fake(where: Path, sources: list[object], *, today: object) -> dict[str, int]:
        calls.append((where, len(sources)))
        return {"done": 0, "still_blocked": 0, "timed_out": 0}

    monkeypatch.setattr(cli, "unblock", fake)
    assert Hooks().unblock(root, root / "sources.toml")["done"] == 0
    assert calls and calls[0][0] == root and calls[0][1] > 0


def test_run_prints_feed_health_when_pages_wait(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _queue(root)
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 0
    out = capsys.readouterr().out
    assert "feed health: 2 pages need a human click — run `atelier unblock`" in out


def test_ingest_unblock_and_browser_login_wait_for_a_run(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = hooks(rec, tmp_path)
    h.unblock = lambda _root, _registry: pytest.fail("must not open a browser during a run")
    h.browser_login = lambda _site, _profile: pytest.fail("must not open Chrome during a run")
    (root / "local" / "inbox").mkdir(parents=True, exist_ok=True)
    _saved(root / "local" / "inbox", "people.html", "https://people.edu/?page=2")
    with run_lock(Paths.under(root).lock):
        assert main(["--root", str(root), "unblock"], hooks=h) == 1
        assert main(["--root", str(root), "browser-login", "handshake"], hooks=h) == 1
        assert main(["--root", str(root), "ingest"], hooks=h) == 1
        # the read-only queue listing needs no lock
        assert main(["--root", str(root), "unblock", "--list"], hooks=h) == 0
    err = capsys.readouterr().err
    for command in ("unblock", "browser-login", "ingest"):
        assert (
            f"skipped: another atelier run is in progress; try `atelier {command}` again when it "
            "finishes" in err
        )
    assert not Paths.under(root).browser_pages.exists()


# ---- ingest -------------------------------------------------------------------------------------


def _saved(folder: Path, name: str, url: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(
        f'<!-- saved from url=({len(url):04d}){url} -->\n<p>saved</p><a href="{url}">self</a>'
    )


def test_ingest_stores_saved_pages_and_prints_json(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from atelier.collectors.browser import load_pages

    _queue(root)
    inbox = root / "local" / "inbox"
    _saved(inbox, "people.html", "https://people.edu/?page=2")
    _saved(inbox, "other.html", "https://other.edu/")
    assert atelier(rec, tmp_path, root, "ingest", "--json") == 0
    summary = json.loads(capsys.readouterr().out)
    assert [d["source"] for d in summary["ingested"]] == ["People"]
    assert summary["skipped"] == [
        {
            "file": "other.html",
            "reason": "https://other.edu/ is not a page of a browser source in sources.toml",
        }
    ]
    assert summary["remaining"] == ["https://hs.edu/stu/postings"]
    stored = load_pages(root / "local" / "browser-pages.json")
    assert stored["https://people.edu/?page=2"].origin == "saved"


def test_ingest_from_a_folder_prints_a_readable_summary(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _queue(root)
    folder = tmp_path / "saves"
    _saved(folder, "people.html", "https://people.edu/")
    _saved(folder, "bad.html", "https://other.edu/")
    assert atelier(rec, tmp_path, root, "ingest", str(folder)) == 0
    out = capsys.readouterr().out
    assert "ingested  people.html  ->  People (" in out
    assert "skipped   bad.html: https://other.edu/ is not a page" in out
    assert "1 ingested, 1 skipped, 1 page still queued for `atelier unblock`" in out
    assert atelier(rec, tmp_path, root, "ingest", str(tmp_path / "empty")) == 1
    folder2 = tmp_path / "none"
    folder2.mkdir()
    assert atelier(rec, tmp_path, root, "ingest", str(folder2)) == 0
    assert "0 ingested, 0 skipped, 1 page still queued" in capsys.readouterr().out


def test_ingest_errors_are_clear(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import shutil

    shutil.rmtree(root / "local" / "inbox", ignore_errors=True)
    assert atelier(rec, tmp_path, root, "ingest") == 1  # no local/inbox
    assert "is not a folder" in capsys.readouterr().err
    (root / "local" / "inbox").mkdir(parents=True, exist_ok=True)
    (root / "sources.toml").write_text("not toml [")
    assert atelier(rec, tmp_path, root, "ingest") == 1
    assert "invalid TOML" in capsys.readouterr().err


def test_serve_wires_the_inbox_and_its_ingest(rec: Recorder, tmp_path: Path, root: Path) -> None:
    _queue(root)
    assert atelier(rec, tmp_path, root, "serve", "--port", "0") == 0
    srv = rec.served[0]
    assert srv.inbox is not None and srv.inbox.directory == root / "local" / "inbox"
    _saved(root / "local" / "inbox", "people.html", "https://people.edu/?page=2")
    assert srv.inbox.ingest is not None
    summary = srv.inbox.ingest()
    assert [d["source"] for d in summary["ingested"]] == ["People"]
    with run_lock(Paths.under(root).lock):
        busy = srv.inbox.ingest()
    assert busy == {
        "busy": "another atelier run is in progress; run `atelier ingest` when it finishes"
    }


def test_real_env_passes_the_model_for_one_liners(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: f"/opt/{name}")
    env = cli.real_env(argparse.Namespace(no_ai=False, claude=None, model="haiku"))
    try:
        assert isinstance(env.runner, partial)
        assert env.runner.keywords == {"executable": "/opt/claude", "model": "haiku"}
        assert env.one_liner_runner is None and env.one_liner_model is None
    finally:
        env.client.close()
        env.openalex.close()


# ---- one-liners -------------------------------------------------------------------------------


def test_one_liners_fills_the_missing_lines(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    rec.runner = FakeRunner()
    assert atelier(rec, tmp_path, root, "one-liners", "--chunk", "5", "--limit", "9") == 0
    assert "site written" in capsys.readouterr().out
    assert getattr(rec.envs[-1], "no_ai", False) is False


def test_one_liners_with_nothing_to_do_says_so(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open")
    capsys.readouterr()
    rec.runner = FakeRunner()
    assert atelier(rec, tmp_path, root, "one-liners") == 0
    assert "nothing to write" in capsys.readouterr().out
    assert rec.runner.prompts == []


def test_one_liners_without_state(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "one-liners") == 1
    assert "atelier run" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("error", "shown"),
    [(pipeline.LockBusy("another run is going"), "skipped"), (ValueError("no AI"), "no AI")],
)
def test_one_liners_reports_a_busy_lock_and_a_refusal(
    rec: Recorder,
    tmp_path: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    shown: str,
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")

    def refuse(*_a: object, **_k: object) -> None:
        raise error

    monkeypatch.setattr(cli, "run_one_liners", refuse)
    assert atelier(rec, tmp_path, root, "one-liners") == 1
    assert shown in capsys.readouterr().err


# ---- contacts ---------------------------------------------------------------------------------


def test_contacts_reads_pages_and_regenerates(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "contacts") == 1
    assert "atelier run" in capsys.readouterr().err
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    assert atelier(rec, tmp_path, root, "contacts", "--budget", "3") == 0
    assert "site written" in capsys.readouterr().out
    assert Paths.under(root).contacts.exists()


def test_contacts_reports_a_busy_lock_and_a_bad_profile(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    paths = Paths.under(root)
    with run_lock(paths.lock):
        assert atelier(rec, tmp_path, root, "contacts") == 1
    assert "skipped" in capsys.readouterr().err
    paths.profile.write_text(paths.profile.read_text() + "\n[researchers]\nbudget = -1\n")
    assert atelier(rec, tmp_path, root, "contacts") == 1
    assert "budget" in capsys.readouterr().err


def test_facts_looks_people_up_and_regenerates(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "facts") == 1
    assert "atelier run" in capsys.readouterr().err
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    capsys.readouterr()
    assert atelier(rec, tmp_path, root, "facts", "--budget", "1") == 0
    out = capsys.readouterr().out
    assert "Recent work: 1 people looked up" in out and "site written" in out
    paths = Paths.under(root)
    with run_lock(paths.lock):
        assert atelier(rec, tmp_path, root, "facts") == 1
    assert "skipped" in capsys.readouterr().err
    paths.profile.write_text("class_year = 'x'\n")
    assert atelier(rec, tmp_path, root, "facts") == 1
    assert "invalid literal" in capsys.readouterr().err


def test_export_writes_the_last_build_for_another_project(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "export") == 1
    assert "atelier run" in capsys.readouterr().err
    write_research(root / "site")
    (root / "local" / "views.toml").write_text(
        '[[view]]\nname = "Art"\nsee = "everything"\nwhere = { art_software = true }\n'
        '[[view]]\nname = "Bad"\nsee = "nothing"\n'
    )
    marks = {"version": 2, "items": {RESEARCH["artist"]: {"note": "An invented note."}}}
    (root / "local" / "tracking.json").write_text(json.dumps(marks))
    assert atelier(rec, tmp_path, root, "export", "--view", "Art", "--with-mine") == 0
    said = capsys.readouterr()
    assert "view 2 left out" in said.err
    folder = root / "data" / "export"
    assert str(folder / "people.csv") in said.out
    assert "An invented note." in (folder / "mine.csv").read_text()
    assert "An invented note." not in (folder / "people.csv").read_text()
    other = tmp_path / "elsewhere"
    assert atelier(rec, tmp_path, root, "export", "--format", "json", "--out", str(other)) == 0
    assert {f.name for f in other.iterdir()} == {"directory.json", "README.md"}
    capsys.readouterr()
    assert atelier(rec, tmp_path, root, "export", "--interests", str(tmp_path / "no.toml")) == 1
    assert "no.toml is missing" in capsys.readouterr().err
    assert atelier(rec, tmp_path, root, "export", "--view", "Nope") == 1
    assert "no view named 'Nope'" in capsys.readouterr().err


@pytest.mark.parametrize("model", ["--help", "-x", "a b", "", "x;y"])
def test_one_liners_refuses_a_malformed_model(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str], model: str
) -> None:
    with pytest.raises(SystemExit):
        atelier(rec, tmp_path, root, "one-liners", f"--model={model}")
    assert "not a model alias" in capsys.readouterr().err


def test_one_liners_accepts_a_model_alias(rec: Recorder, tmp_path: Path, root: Path) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    rec.runner = FakeRunner()
    assert atelier(rec, tmp_path, root, "one-liners", "--model", "claude-haiku-4-5[1m]") == 0


# ---- labcrawl ---------------------------------------------------------------------------------


def test_labcrawl_command(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "labcrawl") == 1
    assert "atelier run" in capsys.readouterr().err
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    assert atelier(rec, tmp_path, root, "labcrawl", "--budget", "2", "--no-ai") == 0
    assert "site written" in capsys.readouterr().out
    assert rec.envs[-1].model == "claude-opus-5-6"
    paths = Paths.under(root)
    assert paths.labcrawl.exists()
    with run_lock(paths.lock):
        assert atelier(rec, tmp_path, root, "labcrawl") == 1
    assert "skipped" in capsys.readouterr().err


def test_labcrawl_import_command(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    answer = tmp_path / "answer.toml"
    answer.write_text('[[person]]\nid = "nobody"\nundergrads = "has"\n', encoding="utf-8")
    assert atelier(rec, tmp_path, root, "labcrawl", "--import", str(answer)) == 0
    out = capsys.readouterr().out
    assert "lab research: 0 people imported" in out and "rejected 'nobody'" in out
    assert "site written" in out
    assert atelier(rec, tmp_path, root, "labcrawl", "--import", str(tmp_path / "gone.toml")) == 1
    answer.write_text("x = 1", encoding="utf-8")
    assert atelier(rec, tmp_path, root, "labcrawl", "--import", str(answer)) == 1
    assert "answer.toml: expected [[person]] blocks" in capsys.readouterr().err


# ---- refresh health ----------------------------------------------------------------------------


def _refresh(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(
        (root / "local" / "refresh-status.json").read_text(encoding="utf-8")
    )
    return result


def test_run_records_the_outcome(rec: Recorder, tmp_path: Path, root: Path) -> None:
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 0
    data = _refresh(root)
    assert data["current"] is None
    assert data["last"]["ok"] is True and data["last"]["failed_step"] == ""
    assert isinstance(data["last"]["sources_failed"], int)
    assert rec.notices == []


def test_a_crashing_run_records_the_step_and_notifies_once(
    rec: Recorder, tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(paths: Paths, env: Env, *, profile_budget: int) -> Path:
        env.log("write site")
        raise ValueError("disk on fire")

    monkeypatch.setattr(cli, "run_full", boom)
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 1
    last = _refresh(root)["last"]
    assert last["ok"] is False and last["failed_step"] == "write site"
    assert "disk on fire" in last["error"]
    assert len(rec.notices) == 1
    # the next run starts: the earlier failure was announced already
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 1
    assert len(rec.notices) == 2  # a new failure is a new notification
    assert _refresh(root)["last"]["ok"] is False


def test_a_run_after_a_long_gap_notifies_about_the_stale_state(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    old = datetime(2026, 12, 1, 9, 0).astimezone().isoformat()
    (root / "local").mkdir(exist_ok=True)
    (root / "local" / "refresh-status.json").write_text(
        json.dumps({"version": 1, "last": {"finished": old, "ok": True}})
    )
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 0
    assert len(rec.notices) == 1 and "not refreshed" in rec.notices[0][1]


def test_a_busy_lock_is_not_a_failed_refresh(rec: Recorder, tmp_path: Path, root: Path) -> None:
    with run_lock(Paths.under(root).lock):
        assert atelier(rec, tmp_path, root, "run", "--no-open") == 1
    assert not (root / "local" / "refresh-status.json").exists()


def test_health_command(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert atelier(rec, tmp_path, root, "health") == 0
    assert "no refresh recorded yet" in capsys.readouterr().out
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 0
    capsys.readouterr()
    assert atelier(rec, tmp_path, root, "health", "--notify") == 0
    assert "refreshed today" in capsys.readouterr().out and rec.notices == []
    old = datetime(2026, 12, 1, 9, 0).astimezone().isoformat()
    (root / "local" / "refresh-status.json").write_text(
        json.dumps({"version": 1, "last": {"finished": old, "ok": True}})
    )
    assert atelier(rec, tmp_path, root, "health") == 1
    assert rec.notices == []
    assert atelier(rec, tmp_path, root, "health", "--notify") == 1
    assert len(rec.notices) == 1
    assert atelier(rec, tmp_path, root, "health", "--notify") == 1
    assert len(rec.notices) == 1


def test_a_wrong_entry_in_the_catalogue_is_loud(
    rec: Recorder,
    tmp_path: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (root / "opportunities.toml").write_text('[[opportunity]]\nid = "invented-club"\nref = 3\n')
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 1
    streams = capsys.readouterr()
    assert "site written:" in streams.out  # everything else was saved
    assert "problem: invented-club: an undated opportunity needs a cadence" in streams.err
    last = _refresh(root)["last"]
    assert last["ok"] is True and last["problems"][0]["id"] == "invented-club"
    assert len(rec.notices) == 1 and "invented-club" in rec.notices[0][1]

    assert atelier(rec, tmp_path, root, "health") == 1
    first, second = capsys.readouterr().out.splitlines()
    assert first.startswith("problem: invented-club: an undated opportunity needs a cadence")
    assert second.startswith("refreshed today")
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    assert atelier(rec, tmp_path, root, "health") == 1
    assert capsys.readouterr().out.startswith("\033[31mproblem: invented-club")

    (root / "opportunities.toml").write_text("")
    assert atelier(rec, tmp_path, root, "run", "--no-open") == 0
    assert atelier(rec, tmp_path, root, "health") == 0


def test_real_env_builds_the_web_fallback_runner_only_for_confirm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: f"/opt/{name}")
    env = cli.real_env(argparse.Namespace(no_ai=False, claude=None, web=True, web_model="sonnet"))
    try:
        assert isinstance(env.web_runner, partial)
        assert env.web_runner.func is default_runner
        assert env.web_runner.keywords == {
            "executable": "/opt/claude",
            "model": "sonnet",
            "timeout": 240.0,
        }
    finally:
        env.client.close()
        env.openalex.close()
    off = cli.real_env(argparse.Namespace(no_ai=True, web=True, web_model="sonnet"))
    assert off.web_runner is None
    plain = cli.real_env(argparse.Namespace(no_ai=False, claude=None))
    assert plain.web_runner is None


# ---- models (local/models.toml) ----------------------------------------------------------------


def write_models(root: Path, text: str) -> None:
    (root / "local").mkdir(exist_ok=True)
    (root / "local" / "models.toml").write_text(text, encoding="utf-8")


def test_every_ai_command_defaults_to_the_top_model(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    assert rec.envs[-1].model == "claude-opus-5-6"
    atelier(rec, tmp_path, root, "profile", "--budget", "0")
    assert rec.envs[-1].model == "claude-opus-5-6"
    atelier(rec, tmp_path, root, "one-liners", "--limit", "0")
    assert rec.envs[-1].model == "claude-opus-5-6"


def test_models_toml_sets_each_step_and_a_flag_still_wins(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    write_models(
        root,
        'default = "claude-sonnet-5-6"\npipeline = "claude-opus-5-5"\nmeaning = "haiku"\n'
        'smart_filters = "sonnet"\nrate_candidate = "claude-opus-5-5"\n',
    )
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    assert rec.envs[-1].model == "claude-opus-5-5"
    atelier(rec, tmp_path, root, "labcrawl", "--budget", "1", "--no-ai")
    assert rec.envs[-1].model == "claude-sonnet-5-6"
    atelier(rec, tmp_path, root, "one-liners", "--limit", "0", "--model", "claude-opus-5-6")
    assert rec.envs[-1].model == "claude-opus-5-6"
    assert atelier(rec, tmp_path, root, "serve", "--port", "0") == 0
    smart = rec.served[-1].smart
    assert smart is not None
    assert smart.quick_runner.keywords["model"] == "haiku"  # type: ignore[union-attr]
    assert smart.runner.keywords["model"] == "sonnet"  # type: ignore[union-attr]


def test_a_broken_models_toml_does_not_stop_the_refresh_or_the_server(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_models(root, 'meaning = "auto"\n')
    assert atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai") == 0
    err = capsys.readouterr().err
    assert "using the built-in models" in err and "meaning must be a model" in err
    args = rec.envs[-1]
    assert args.models == Models() and args.model == "claude-opus-5-6"
    assert len(args.config_warnings) == 1 and "models.toml" in args.config_warnings[0]
    assert atelier(rec, tmp_path, root, "serve", "--port", "0") == 0
    assert "using the built-in models" in capsys.readouterr().err
    assert rec.served[-1].me.models == Models()  # type: ignore[union-attr]


def test_the_refresh_shows_config_warnings_and_writes_lines_on_their_own_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: f"/opt/{name}")
    ns = argparse.Namespace(
        no_ai=False,
        claude=None,
        model="claude-opus-5-5",
        one_liner_model="claude-sonnet-5-6",
        config_warnings=["models.toml: bad"],
    )
    env = cli.real_env(ns)
    try:
        assert env.setup_warnings[-1] == "models.toml: bad"
        assert isinstance(env.one_liner_runner, partial)
        assert env.one_liner_runner.keywords == {
            "executable": "/opt/claude",
            "model": "claude-sonnet-5-6",
        }
        assert env.one_liner_model == "claude-sonnet-5-6"
    finally:
        env.client.close()
        env.openalex.close()
    off = cli.real_env(argparse.Namespace(no_ai=True, one_liner_model="claude-sonnet-5-6"))
    assert off.one_liner_runner is None and off.one_liner_model is None
    off.client.close()
    off.openalex.close()


def test_one_liners_use_the_one_liner_model_in_every_command(
    rec: Recorder, tmp_path: Path, root: Path
) -> None:
    write_models(root, 'one_liners = "claude-sonnet-5-6"\n')
    atelier(rec, tmp_path, root, "run", "--no-open", "--no-ai")
    assert (rec.envs[-1].model, rec.envs[-1].one_liner_model) == (
        "claude-opus-5-6",
        "claude-sonnet-5-6",
    )
    atelier(rec, tmp_path, root, "profile", "--budget", "0")
    assert rec.envs[-1].one_liner_model == "claude-sonnet-5-6"
    atelier(rec, tmp_path, root, "one-liners", "--limit", "0")
    assert rec.envs[-1].one_liner_model == "claude-sonnet-5-6"
    atelier(rec, tmp_path, root, "one-liners", "--limit", "0", "--model", "haiku")
    assert rec.envs[-1].one_liner_model == "haiku"


def test_a_broken_models_toml_stops_the_command_with_the_reason(
    rec: Recorder, tmp_path: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_models(root, 'page_reader = "--help"\n')
    assert atelier(rec, tmp_path, root, "confirm", "--no-ai") == 1
    assert "page_reader must be a model alias or id" in capsys.readouterr().err
    assert rec.envs == []


@pytest.mark.parametrize("model", ["claude-opus-5-6", "claude-sonnet-5-6", "opus", "haiku"])
def test_model_flags_accept_aliases_and_full_ids(model: str) -> None:
    parser = cli.build_parser()
    for argv in (
        ["one-liners", "--model", model],
        ["confirm", "--model", model, "--web-model", model],
        ["me", "suggest", "--model", model],
        ["me", "evidence", "--model", model],
        ["me", "rate", "--model", model],
    ):
        ns = parser.parse_args(argv)
        assert ns.model == model


# -- atelier me evidence --stale: re-rate only the ratings that went out of date (their text
# changed, or ``stale`` picks them), never the unrated, over test_me_cli's fake world (imported
# lazily: test_me_cli imports this module)


@pytest.fixture
def me_world(tmp_path: Path) -> tuple[Path, Hooks, list[str]]:
    import test_me_cli

    root = tmp_path / "root"
    setup_root(root)
    (root / "local" / "fit.toml").write_text(test_me_cli.FIT, encoding="utf-8")
    rec = Recorder()
    h = hooks(rec, tmp_path)
    h.runner_factory = test_me_cli.evidence_factory([])
    assert atelier(rec, tmp_path, root, "run") == 0
    test_me_cli.PROMPTS.clear()
    return root, h, test_me_cli.PROMPTS


def _me(root: Path, h: Hooks, *args: str) -> int:
    return main(["--root", str(root), "me", "evidence", *args], hooks=h)


def _stale_world(
    me_world: tuple[Path, Hooks, list[str]],
) -> tuple[Path, Hooks, list[str], Path, str, str, str]:
    root, h, prompts = me_world
    assert _me(root, h) == 0
    ratings = Paths.under(root).me / "ratings.json"
    raw = json.loads(ratings.read_text())
    changed, older, gone, *_ = sorted(raw["evidence"])
    raw["evidence"][changed]["key"] = "made from older text"
    del raw["evidence"][older]["thread"]  # a fit-4 rating from before threads
    del raw["evidence"][gone]  # never rated
    ratings.write_text(json.dumps(raw))
    prompts.clear()
    return root, h, prompts, ratings, changed, older, gone


def test_stale_rerates_only_the_out_of_date_ratings(
    me_world: tuple[Path, Hooks, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, h, prompts, ratings, changed, older, gone = _stale_world(me_world)
    capsys.readouterr()
    assert _me(root, h, "--stale") == 0
    assert "rated 2" in capsys.readouterr().out
    sent = " ".join(prompts)
    assert changed in sent and older in sent and gone not in sent
    prompts.clear()
    assert _me(root, h, "--stale") == 0
    assert "nothing stale" in capsys.readouterr().out and prompts == []
    assert _me(root, h) == 0  # the plain command rates the unrated one
    assert gone in json.loads(ratings.read_text())["evidence"]


def test_stale_with_only_rates_just_the_named_stale_people(
    me_world: tuple[Path, Hooks, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, h, prompts, _, changed, older, gone = _stale_world(me_world)
    assert _me(root, h, "--stale", "--only", changed, "--only", gone) == 0
    sent = " ".join(prompts)
    assert changed in sent and older not in sent and gone not in sent
    prompts.clear()
    capsys.readouterr()
    assert _me(root, h, "--stale", "--only", gone) == 0
    assert "nothing stale" in capsys.readouterr().out and prompts == []


def test_stale_with_no_ratings_yet_rates_nobody(
    me_world: tuple[Path, Hooks, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, h, prompts = me_world
    assert _me(root, h, "--stale") == 0
    assert "nothing stale" in capsys.readouterr().out and prompts == []
