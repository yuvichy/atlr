from pathlib import Path

import pytest

from atelier.profile import load_profile


def test_load_profile_reads_toml(tmp_path: Path) -> None:
    p = tmp_path / "profile.toml"
    p.write_text(
        'class_year = 3\ncitizenship = "example_status"\npay = "any"\n'
        'include_fields = ["geology", "maps"]\nexclude_fields = ["tourism"]\n'
    )
    prof = load_profile(p)
    assert prof.class_year == 3
    assert prof.citizenship == "example_status"
    assert prof.pay == "any"
    assert prof.include_fields == ("geology", "maps")
    assert prof.exclude_fields == ("tourism",)
    assert prof.openalex_topics == ()


def test_load_profile_reads_openalex_topics(tmp_path: Path) -> None:
    p = tmp_path / "profile.toml"
    p.write_text(
        'class_year = 1\ncitizenship = "x"\npay = "any"\n'
        'openalex_topics = ["sediment transport", "tide prediction"]\n'
    )
    assert load_profile(p).openalex_topics == ("sediment transport", "tide prediction")


@pytest.mark.parametrize("topic", ["ai", "ML", " cs ", "", 3])
def test_openalex_topics_must_be_specific_phrases(tmp_path: Path, topic: object) -> None:
    p = tmp_path / "profile.toml"
    value = f'"{topic}"' if isinstance(topic, str) else str(topic)
    p.write_text(f'class_year = 1\ncitizenship = "x"\npay = "any"\nopenalex_topics = [{value}]\n')
    with pytest.raises(ValueError, match="openalex_topics"):
        load_profile(p)


def test_example_profile_has_specific_openalex_topics() -> None:
    prof = load_profile(Path(__file__).parent.parent / "profile.example.toml")
    assert prof.openalex_topics
    assert not {"ai", "cs", "ml"} & {t.lower() for t in prof.openalex_topics}
    assert prof.class_year == 0 and prof.citizenship == "unspecified"  # neutral placeholders


def test_load_profile_missing_file_raises_clear_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="profile"):
        load_profile(tmp_path / "nope.toml")


def _with(tmp_path: Path, extra: str) -> Path:
    p = tmp_path / "profile.toml"
    p.write_text(f'class_year = 1\ncitizenship = "x"\npay = "any"\n{extra}')
    return p


def test_faculty_check_defaults_and_settings(tmp_path: Path) -> None:
    from atelier.profile import FacultyCheck

    assert load_profile(_with(tmp_path, "")).faculty_check == FacultyCheck(3, True, 5, 18)
    p = _with(
        tmp_path,
        "[faculty_check]\nmin_uchicago_works = 5\nshow_unverified = false\nmin_h_index = 0\n"
        "moved_after_months = 6\n",
    )
    assert load_profile(p).faculty_check == FacultyCheck(5, False, 0, 6)


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("faculty_check = 3\n", "must be a table"),
        ("[faculty_check]\nmin_works = 3\n", "unknown settings: min_works"),
        ("[faculty_check]\nmin_uchicago_works = 0\n", "min_uchicago_works"),
        ("[faculty_check]\nmin_uchicago_works = true\n", "min_uchicago_works"),
        ("[faculty_check]\nmin_uchicago_works = 2.5\n", "min_uchicago_works"),
        ('[faculty_check]\nshow_unverified = "yes"\n', "show_unverified"),
        ("[faculty_check]\nmin_h_index = -1\n", "min_h_index"),
        ("[faculty_check]\nmoved_after_months = -1\n", "moved_after_months"),
        ("[faculty_check]\nmoved_after_months = true\n", "moved_after_months"),
        ("[faculty_check]\nmin_h_index = false\n", "min_h_index"),
    ],
)
def test_faculty_check_rejects_bad_settings(tmp_path: Path, table: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_profile(_with(tmp_path, table))
