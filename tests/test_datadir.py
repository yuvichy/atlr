"""Where the real data lives: ATELIER_DATA, the private-data folder, the root, or the demo."""

from pathlib import Path

import pytest

from atelier.datadir import DATA_ENV, DEMO_DIR, PRIVATE_DIR, DataDir, demo_notice, resolve_data
from atelier.pipeline import Paths

REPO = Path(__file__).resolve().parents[1]


def test_env_variable_wins(tmp_path: Path) -> None:
    (tmp_path / PRIVATE_DIR).mkdir()
    chosen = resolve_data(tmp_path, {DATA_ENV: str(tmp_path / "elsewhere")})
    assert chosen == DataDir(tmp_path / "elsewhere", "env")


def test_env_variable_expands_home(tmp_path: Path) -> None:
    chosen = resolve_data(tmp_path, {DATA_ENV: "~/atlr-data"})
    assert chosen.path == Path.home() / "atlr-data" and chosen.kind == "env"


def test_blank_env_variable_is_ignored(tmp_path: Path) -> None:
    assert resolve_data(tmp_path, {DATA_ENV: "  "}).kind == "root"


def test_private_folder_under_the_root(tmp_path: Path) -> None:
    (tmp_path / PRIVATE_DIR).mkdir()
    (tmp_path / "sources.toml").write_text("")
    assert resolve_data(tmp_path, {}) == DataDir(tmp_path / PRIVATE_DIR, "private")


def test_data_files_in_the_root_itself(tmp_path: Path) -> None:
    (tmp_path / DEMO_DIR).mkdir()
    (tmp_path / "sources.toml").write_text("")
    assert resolve_data(tmp_path, {}) == DataDir(tmp_path, "root")


def test_demo_folder_when_nothing_else(tmp_path: Path) -> None:
    (tmp_path / DEMO_DIR).mkdir()
    chosen = resolve_data(tmp_path, {})
    assert chosen == DataDir(tmp_path / DEMO_DIR, "demo")
    notice = demo_notice(chosen)
    assert notice is not None and DATA_ENV in notice and PRIVATE_DIR in notice


def test_bare_root_without_demo(tmp_path: Path) -> None:
    chosen = resolve_data(tmp_path, {})
    assert chosen == DataDir(tmp_path, "root") and demo_notice(chosen) is None


def test_reads_the_process_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DATA_ENV, str(tmp_path / "mine"))
    assert resolve_data(tmp_path).path == tmp_path / "mine"


def test_paths_take_the_data_files_from_the_data_folder(tmp_path: Path) -> None:
    (tmp_path / PRIVATE_DIR).mkdir()
    paths = Paths.under(tmp_path)
    assert paths.sources == tmp_path / PRIVATE_DIR / "sources.toml"
    assert paths.known == tmp_path / PRIVATE_DIR / "known.toml"
    assert paths.opportunities == tmp_path / PRIVATE_DIR / "opportunities.toml"
    assert paths.state == tmp_path / "data" / "state.json"  # generated data stays in the root


def test_paths_with_an_explicit_data_folder(tmp_path: Path) -> None:
    (tmp_path / PRIVATE_DIR).mkdir()
    paths = Paths.under(tmp_path, data=tmp_path / "x")
    assert paths.sources == tmp_path / "x" / "sources.toml"


def test_the_public_repo_ships_demo_data_and_no_real_data() -> None:
    for name in ("sources.toml", "known.toml", "opportunities.toml"):
        assert (REPO / DEMO_DIR / name).is_file()
        assert not (REPO / name).exists() or not _tracked(REPO / name)


def test_no_real_data_file_is_tracked_at_the_root() -> None:
    # .gitignore does not untrack a file that a merge or rebase brings in: ask git itself
    import subprocess

    real = ["sources.toml", "known.toml", "opportunities.toml", "approvals.toml", "rosters"]
    tracked = subprocess.run(
        ["git", "ls-files", "--", *real], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout
    assert tracked == ""


def _tracked(path: Path) -> bool:
    import subprocess

    result = subprocess.run(
        ["git", "ls-files", "--error-unmatch", path.name],
        cwd=path.parent,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def test_private_data_folder_is_gitignored() -> None:
    import subprocess

    probe = REPO / PRIVATE_DIR / "sources.toml"
    result = subprocess.run(
        ["git", "check-ignore", "-q", str(probe)], cwd=REPO, check=False, capture_output=True
    )
    assert result.returncode == 0, "private-data/ must be gitignored"


def test_the_demo_data_is_valid() -> None:
    from atelier.catalogue import load_catalogue
    from atelier.check import load_known
    from atelier.collectors.public import load_sources

    demo = REPO / DEMO_DIR
    assert {s.name for s in load_sources(demo / "sources.toml")} >= {"Example Physics"}
    assert all(e.label for e in load_known(demo / "known.toml"))
    catalogue = load_catalogue(demo / "opportunities.toml")
    assert catalogue.aisafety_feed and catalogue.talks_feed
    assert all("example.org" in e.url for e in catalogue.entries)


def test_the_private_files_stand_with_the_other_data_files(tmp_path: Path) -> None:
    """They were looked for in ``private-data/private-data/`` once ``private-data/`` existed."""
    names = ("labs", "directory", "reach_rows")
    private = tmp_path / "private-data"
    # nothing yet, or a registry in the root, or the demo: beside the code, in the ignored folder
    for data in (None, tmp_path, tmp_path / "demo"):
        assert {getattr(Paths.under(tmp_path, data), n).parent for n in names} == {private}
    private.mkdir()
    assert {getattr(Paths.under(tmp_path), n).parent for n in names} == {private}
    away = tmp_path / "elsewhere"  # $ATELIER_DATA
    assert {getattr(Paths.under(tmp_path, away), n).parent for n in names} == {away}
