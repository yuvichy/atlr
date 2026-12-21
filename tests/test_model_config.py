"""``local/models.toml``: which claude model each AI step uses."""

from pathlib import Path

import pytest

from atelier.model_config import (
    MODELS_FILE,
    SECOND_MODEL,
    STEPS,
    TOP_MODEL,
    Models,
    canonical_model,
    is_model_name,
    load_models,
)

ROOT = Path(__file__).resolve().parent.parent


def test_defaults_are_the_top_model_everywhere_but_the_second_rater() -> None:
    models = Models()
    assert TOP_MODEL == "claude-opus-5-6" and SECOND_MODEL == "claude-sonnet-5-6"
    for step in STEPS:
        expected = SECOND_MODEL if step == "rate_candidate" else TOP_MODEL
        assert getattr(models, step) == expected, step
    assert models.rate != models.rate_candidate  # the calibration pair stays two models


def test_a_missing_file_means_the_defaults(tmp_path: Path) -> None:
    assert load_models(tmp_path / "models.toml") == Models()
    assert MODELS_FILE == Path("local") / "models.toml"


def test_default_fills_every_step_not_named(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        'default = "claude-sonnet-5-6"\nmeaning = "haiku"\nrate_candidate = "claude-opus-5-5"\n',
        encoding="utf-8",
    )
    models = load_models(path)
    assert models.meaning == "haiku"
    assert models.rate_candidate == "claude-opus-5-5"
    assert models.page_reader == models.evidence == models.pipeline == "claude-sonnet-5-6"


@pytest.mark.parametrize(
    ("text", "rate", "candidate"),
    [
        ('default = "sonnet"', "sonnet", TOP_MODEL),
        ('default = "opus"', "opus", SECOND_MODEL),
        ('rate = "sonnet"', "sonnet", TOP_MODEL),
        ('default = "claude-sonnet-5-6"', "claude-sonnet-5-6", TOP_MODEL),
        ('default = "haiku"', "haiku", SECOND_MODEL),
    ],
)
def test_rate_candidate_never_inherits_default_and_stays_a_second_model(
    tmp_path: Path, text: str, rate: str, candidate: str
) -> None:
    path = tmp_path / "models.toml"
    path.write_text(text + "\n", encoding="utf-8")
    models = load_models(path)
    assert models.rate == rate
    assert models.rate_candidate == candidate
    assert canonical_model(models.rate) != canonical_model(models.rate_candidate)


def test_a_candidate_equal_to_rate_loads_so_other_steps_keep_the_file(tmp_path: Path) -> None:
    # Only ``me rate --model auto`` needs two models; run and serve must not lose the file.
    path = tmp_path / "models.toml"
    path.write_text('default = "sonnet"\nrate_candidate = "claude-sonnet-5-6"\n', encoding="utf-8")
    models = load_models(path)
    assert models.pipeline == models.rate == "sonnet"
    assert models.rate_candidate == "claude-sonnet-5-6"


def test_the_committed_example_is_the_built_in_defaults() -> None:
    assert load_models(ROOT / "models.example.toml") == Models()


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("meaning = [", "invalid TOML"),
        ('speed = "haiku"', "unknown settings: speed"),
        ("meaning = 3", "meaning must be a model alias or id"),
        ('meaning = "--help"', "meaning must be a model alias or id"),
        ('default = "a b"', "default must be a model alias or id"),
        ('meaning = "x:y"', "meaning must be a model alias or id"),
        ('meaning = "auto"', "meaning must be a model alias or id"),
        ('rate = "auto"', "rate must be a model alias or id"),
    ],
)
def test_a_bad_file_is_refused_with_the_reason(tmp_path: Path, text: str, shown: str) -> None:
    path = tmp_path / "models.toml"
    path.write_text(text + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=shown):
        load_models(path)


@pytest.mark.parametrize(
    ("name", "ok"),
    [
        ("haiku", True),
        ("sonnet", True),
        ("opus", True),
        ("claude-opus-5-6", True),
        ("claude-sonnet-5-6", True),
        ("claude-haiku-4-5[1m]", True),
        ("claude-3.5-sonnet", True),
        ("", False),
        ("-x", False),
        ("a b", False),
        ("x;y", False),
        ("x:y", False),  # runner_command refuses ':' too, so it is refused up front
    ],
)
def test_is_model_name(name: str, ok: bool) -> None:
    assert is_model_name(name) is ok


def test_an_unreadable_file_is_refused_with_the_reason(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.mkdir()  # a folder where the file should be: reading raises IsADirectoryError
    with pytest.raises(ValueError, match="could not be read"):
        load_models(path)
    path.rmdir()
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="could not be read"):
        load_models(path)


@pytest.mark.parametrize(
    ("name", "full"),
    [
        ("opus", "claude-opus-5-6"),
        ("sonnet", "claude-sonnet-5-6"),
        ("haiku", "claude-haiku-5-5"),
        ("claude-opus-5-5", "claude-opus-5-5"),
        ("something", "something"),
    ],
)
def test_aliases_compare_as_the_ids_they_resolve_to(name: str, full: str) -> None:
    assert canonical_model(name) == full
