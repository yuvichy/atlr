"""install/uninstall against a temporary HOME only; launchctl is a fake that records calls."""

import plistlib
from pathlib import Path

import pytest

from atelier.install import (
    APP_LABEL,
    REFRESH_LABEL,
    SERVE_LABEL,
    InstallConfig,
    install,
    planned_files,
    render,
    search_path,
    uninstall,
)


class FakeLaunchctl:
    def __init__(self, fail: set[str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail or set()

    def __call__(self, args: list[str]) -> int:
        self.calls.append(args)
        return 1 if args[0] in self.fail else 0


@pytest.fixture
def config(tmp_path: Path) -> InstallConfig:
    repo = tmp_path / "repo with space & <odd>"
    (repo / "scripts").mkdir(parents=True)
    root = Path(__file__).resolve().parents[1]
    for name in ("com.atelier.refresh.plist.template", "com.atelier.serve.plist.template"):
        (repo / "scripts" / name).write_text((root / "scripts" / name).read_text())
    home = tmp_path / "home"
    home.mkdir()
    return InstallConfig(
        repo=repo,
        uv=Path("/opt/tools/bin/uv"),
        claude=Path("/opt/claude/bin/claude"),
        home=home,
        port=8765,
        hour=9,
        minute=30,
    )


def load(path: Path) -> dict[str, object]:
    data = plistlib.loads(path.read_bytes())
    assert isinstance(data, dict)
    return data


def test_render_escapes_xml() -> None:
    assert (
        render("<string>{{A}}</string>", {"A": "a & <b>"}) == "<string>a &amp; &lt;b&gt;</string>"
    )


def test_render_refuses_unknown_placeholders() -> None:
    with pytest.raises(KeyError, match="B"):
        render("{{A}} {{B}}", {"A": "x"})


def test_search_path_puts_tool_dirs_first_without_duplicates(config: InstallConfig) -> None:
    path = search_path(config).split(":")
    assert path[:2] == ["/opt/claude/bin", "/opt/tools/bin"]
    assert "/usr/bin" in path and len(path) == len(set(path))


def test_planned_files(config: InstallConfig) -> None:
    files = dict(planned_files(config))
    agents = config.home / "Library" / "LaunchAgents"
    assert set(files) == {
        agents / f"{REFRESH_LABEL}.plist",
        agents / f"{SERVE_LABEL}.plist",
        config.home / "Desktop" / "Research Atelier.webloc",
    }


def test_install_writes_valid_plists_with_absolute_paths(
    config: InstallConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    launchctl = FakeLaunchctl()
    install(config, launchctl=launchctl, uid=501)
    agents = config.home / "Library" / "LaunchAgents"

    refresh = load(agents / f"{REFRESH_LABEL}.plist")
    assert refresh["Label"] == REFRESH_LABEL
    assert refresh["ProgramArguments"] == [
        "/opt/tools/bin/uv",
        "run",
        "--frozen",
        "--project",
        str(config.repo),
        "atelier",
        "run",
        "--no-open",
        "--if-due",
        "--claude",
        "/opt/claude/bin/claude",
    ]
    assert refresh["StartCalendarInterval"] == {"Hour": 9, "Minute": 30}
    assert refresh["WorkingDirectory"] == str(config.repo)
    assert refresh["StandardOutPath"] == str(config.repo / "local" / "logs" / "refresh.log")
    env = refresh["EnvironmentVariables"]
    assert isinstance(env, dict) and env["PATH"] == search_path(config)
    assert "RunAtLoad" not in refresh

    serve = load(agents / f"{SERVE_LABEL}.plist")
    assert serve["ProgramArguments"] == [
        "/opt/tools/bin/uv",
        "run",
        "--frozen",
        "--project",
        str(config.repo),
        "atelier",
        "serve",
        "--port",
        "8765",
    ]
    assert serve["RunAtLoad"] is True and serve["KeepAlive"] is True
    assert serve["StandardErrorPath"] == str(config.repo / "local" / "logs" / "serve.log")

    shortcut = load(config.home / "Desktop" / "Research Atelier.webloc")
    assert shortcut == {"URL": "http://127.0.0.1:8765/"}
    assert (config.repo / "local" / "logs").is_dir()

    assert launchctl.calls == [
        ["bootout", f"gui/501/{REFRESH_LABEL}"],
        ["bootstrap", "gui/501", str(agents / f"{REFRESH_LABEL}.plist")],
        ["bootout", f"gui/501/{SERVE_LABEL}"],
        ["bootstrap", "gui/501", str(agents / f"{SERVE_LABEL}.plist")],
    ]
    out = capsys.readouterr().out
    for path in planned_files(config):
        assert f"wrote {path[0]}" in out
    assert f"loaded {SERVE_LABEL}" in out
    assert "http://127.0.0.1:8765/" in out


def test_install_without_loading(config: InstallConfig, capsys: pytest.CaptureFixture[str]) -> None:
    install(config, launchctl=None, uid=501)
    assert "not loaded" in capsys.readouterr().out


def test_install_reports_a_failed_bootstrap(
    config: InstallConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    assert install(config, launchctl=FakeLaunchctl(fail={"bootstrap"}), uid=501) == 1
    assert "could not load" in capsys.readouterr().out


def test_uninstall_removes_only_our_files(
    config: InstallConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    install(config, launchctl=None, uid=501)
    other = config.home / "Library" / "LaunchAgents" / "com.other.plist"
    other.write_text("x")
    # the Mac app's own job, which opens it in the menu bar at login (app/macos/Logic.swift)
    app = other.with_name(f"{APP_LABEL}.plist")
    app.write_bytes(plistlib.dumps({"Label": APP_LABEL, "RunAtLoad": True}))
    launchctl = FakeLaunchctl(fail={"bootout"})
    uninstall(config.home, launchctl=launchctl, uid=501)
    agents = config.home / "Library" / "LaunchAgents"
    assert sorted(p.name for p in agents.iterdir()) == ["com.other.plist"]
    assert not (config.home / "Desktop" / "Research Atelier.webloc").exists()
    assert launchctl.calls == [
        ["bootout", f"gui/501/{REFRESH_LABEL}"],
        ["bootout", f"gui/501/{SERVE_LABEL}"],
        ["bootout", f"gui/501/{APP_LABEL}"],
    ]
    out = capsys.readouterr().out
    assert f"removed {agents / f'{SERVE_LABEL}.plist'}" in out
    assert "Research Atelier.webloc" in out


def test_uninstall_leaves_foreign_files_with_our_names(
    config: InstallConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    agents = config.home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (agents / f"{SERVE_LABEL}.plist").write_bytes(plistlib.dumps({"Label": "com.someone.else"}))
    (agents / f"{REFRESH_LABEL}.plist").write_text("not a plist")
    desktop = config.home / "Desktop"
    desktop.mkdir()
    (desktop / "Research Atelier.webloc").write_bytes(
        plistlib.dumps({"URL": "https://example.org/"})
    )
    uninstall(config.home, launchctl=None, uid=501)
    assert (agents / f"{SERVE_LABEL}.plist").exists()
    assert (agents / f"{REFRESH_LABEL}.plist").exists()
    assert (desktop / "Research Atelier.webloc").exists()
    assert capsys.readouterr().out.count("left in place") == 3


def test_uninstall_with_nothing_installed(
    config: InstallConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    uninstall(config.home, launchctl=None, uid=501)
    assert "nothing to remove" in capsys.readouterr().out
