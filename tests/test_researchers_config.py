"""The ``[researchers]`` profile table (atelier.profile.Researchers)."""

from pathlib import Path

import pytest

from atelier.profile import Researchers, load_profile


def _with(tmp_path: Path, extra: str) -> Path:
    p = tmp_path / "profile.toml"
    p.write_text(f'class_year = 1\ncitizenship = "x"\npay = "any"\n{extra}')
    return p


def test_defaults(tmp_path: Path) -> None:
    got = load_profile(_with(tmp_path, "")).researchers
    assert got == Researchers()
    assert got.only_active is True
    assert got.min_recent_works == 2 and got.recent_years == 3
    assert got.lab_page_counts and got.grant_counts and got.profile_text_counts
    assert got.search is True and got.budget == 400 and got.max_age_days == 60


def test_settings(tmp_path: Path) -> None:
    text = (
        "[researchers]\nonly_active = false\nmin_recent_works = 1\nrecent_years = 5\n"
        "lab_page_counts = false\ngrant_counts = false\nprofile_text_counts = false\n"
        "search = false\nbudget = 0\nmax_age_days = 7\n"
    )
    assert load_profile(_with(tmp_path, text)).researchers == Researchers(
        only_active=False,
        min_recent_works=1,
        recent_years=5,
        lab_page_counts=False,
        grant_counts=False,
        profile_text_counts=False,
        search=False,
        budget=0,
        max_age_days=7,
    )


@pytest.mark.parametrize(
    "text,message",
    [
        ("researchers = 3\n", "must be a table"),
        ("[researchers]\nnope = 1\n", "unknown settings: nope"),
        ("[researchers]\nonly_active = 1\n", "only_active must be true or false"),
        ("[researchers]\nsearch = 'yes'\n", "search must be true or false"),
        ("[researchers]\nmin_recent_works = 0\n", "min_recent_works must be a whole number"),
        ("[researchers]\nrecent_years = true\n", "recent_years must be a whole number"),
        ("[researchers]\nbudget = -1\n", "budget must be a whole number of at least 0"),
        ("[researchers]\nmax_age_days = 1.5\n", "max_age_days must be a whole number"),
    ],
)
def test_rejects_bad_values(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_profile(_with(tmp_path, text))


def test_example_profile_documents_the_switch() -> None:
    example = Path(__file__).parent.parent / "profile.example.toml"
    assert "[researchers]" in example.read_text()
    assert load_profile(example).researchers.only_active is True
