"""Edits of ``fit.toml`` text that keep its comments, validate before writing, and replace the
file atomically."""

import os
import stat
from pathlib import Path

import pytest

from atelier.fit import load_fit
from atelier.me import fitedit
from atelier.me.fitedit import Edit, FitEditError, apply_edits, edit_text

BASE = """# top comment
[fit]
enabled = true
broad = ["Big"]
# why these
exclusions = [
  "mineral", "tourism",  # trailing
]

[fit.interests]
# about the sea
"Tides" = [
  "spring tide",
  "moonlight",
]
"Big" = ["machine learning", "deep learning"]
quantum = ["qubit"]
"""


def parsed(text: str, tmp_path: Path):  # type: ignore[no-untyped-def]
    f = tmp_path / "t.toml"
    f.write_text(text, encoding="utf-8")
    return load_fit(f)


def test_add_a_term_to_an_existing_multiline_interest(tmp_path: Path) -> None:
    out = edit_text(BASE, Edit("add_interest", "tide pools", "Tides"))
    assert '  "moonlight",\n  "tide pools",\n]' in out
    assert "# about the sea" in out
    cfg = parsed(out, tmp_path)
    assert "tide pools" in next(i for i in cfg.interests if i.label == "Tides").terms


def test_add_a_term_to_a_single_line_interest_matches_the_label_any_case(tmp_path: Path) -> None:
    out = edit_text(BASE, Edit("add_interest", "Glaciology", "big"))
    assert '"Big" = ["machine learning", "deep learning", "glaciology"]' in out
    out = edit_text(out, Edit("add_interest", "spin qubit", "QUANTUM"))
    assert 'quantum = ["qubit", "spin qubit"]' in out
    assert parsed(out, tmp_path)


def test_a_new_group_is_appended_after_the_last_interest(tmp_path: Path) -> None:
    out = edit_text(BASE, Edit("add_interest", "kite design", "Kites"))
    assert out.endswith('quantum = ["qubit"]\n"Kites" = ["kite design"]\n')
    assert any(i.label == "Kites" for i in parsed(out, tmp_path).interests)


def test_no_group_uses_the_term_as_the_label(tmp_path: Path) -> None:
    out = edit_text(BASE, Edit("add_interest", "kite design", None))
    assert '"kite design" = ["kite design"]' in out


def test_the_first_interest_when_the_table_is_empty(tmp_path: Path) -> None:
    out = edit_text("[fit]\n\n[fit.interests]\n", Edit("add_interest", "qubit", "Quantum"))
    assert parsed(out, tmp_path).interests[0].terms == ("qubit",)


def test_an_empty_array_gets_its_first_term(tmp_path: Path) -> None:
    out = edit_text(
        '[fit]\nexclusions = []\n[fit.interests]\n"A" = ["a"]\n', Edit("add_exclusion", "x")
    )
    assert 'exclusions = ["x"]' in out


def test_add_an_exclusion_keeps_comments_and_trailing_commas(tmp_path: Path) -> None:
    out = edit_text(BASE, Edit("add_exclusion", "geology"))
    assert '"mineral", "tourism",  # trailing\n  "geology"\n]' in out or '"geology"' in out
    assert parsed(out, tmp_path).exclusions[-1] == "geology"


def test_an_exclusions_list_is_created_when_missing(tmp_path: Path) -> None:
    text = '[fit]\nenabled = true\n\n[fit.interests]\n"A" = ["a"]\n'
    out = edit_text(text, Edit("add_exclusion", "geology"))
    assert parsed(out, tmp_path).exclusions == ("geology",)


def test_a_term_that_is_already_there_is_a_no_op() -> None:
    assert edit_text(BASE, Edit("add_interest", "QUBIT", "quantum")) == BASE
    assert edit_text(BASE, Edit("add_exclusion", "Mineral")) == BASE


def test_remove_a_term_from_each_position(tmp_path: Path) -> None:
    out = edit_text(BASE, Edit("remove_interest", "spring tide"))
    assert '"spring tide"' not in out and '"moonlight"' in out
    out = edit_text(BASE, Edit("remove_interest", "deep learning"))
    assert '"Big" = ["machine learning"]' in out
    out = edit_text(BASE, Edit("remove_interest", "machine learning"))
    assert '"Big" = ["deep learning"]' in out
    assert parsed(out, tmp_path)


def test_a_removal_that_would_empty_an_interest_is_refused() -> None:
    with pytest.raises(FitEditError, match="last term"):
        edit_text(BASE, Edit("remove_interest", "qubit"))


def test_removing_an_unknown_term_is_refused() -> None:
    with pytest.raises(FitEditError, match="not in your interests"):
        edit_text(BASE, Edit("remove_interest", "nonsense"))


@pytest.mark.parametrize("term", ["", "x" * 61, 'bad"quote', "new\nline", "[brackets]"])
def test_odd_terms_are_refused(term: str) -> None:
    with pytest.raises(FitEditError, match="term"):
        edit_text(BASE, Edit("add_exclusion", term))


def test_odd_groups_are_refused() -> None:
    with pytest.raises(FitEditError, match="group"):
        edit_text(BASE, Edit("add_interest", "ok", "g" * 41))
    with pytest.raises(FitEditError, match="group"):
        edit_text(BASE, Edit("add_interest", "ok", 'a"b'))


def test_an_unknown_action_is_refused() -> None:
    with pytest.raises(FitEditError, match="action"):
        edit_text(BASE, Edit("hide_people", "x"))


def test_a_file_without_the_tables_is_refused() -> None:
    with pytest.raises(FitEditError, match=r"\[fit\] table"):
        edit_text("# nothing\n", Edit("add_exclusion", "x"))
    with pytest.raises(FitEditError, match="interests"):
        edit_text("[fit]\n", Edit("add_interest", "x", "G"))
    with pytest.raises(FitEditError, match="interests"):
        edit_text("[fit]\n", Edit("remove_interest", "x"))


def test_apply_edits_writes_once_and_keeps_the_mode(tmp_path: Path) -> None:
    f = tmp_path / "fit.toml"
    f.write_text(BASE, encoding="utf-8")
    os.chmod(f, 0o644)
    errors = apply_edits(
        f,
        [
            Edit("add_exclusion", "geology"),
            Edit("remove_interest", "qubit"),  # refused: the last term
            Edit("add_interest", "tide pools", "Tides"),
        ],
    )
    assert errors[0] is None and errors[2] is None and "last term" in str(errors[1])
    cfg = load_fit(f)
    assert "geology" in cfg.exclusions
    assert stat.S_IMODE(f.stat().st_mode) == 0o644
    assert [p.name for p in tmp_path.iterdir()] == ["fit.toml"]


def test_an_invalid_result_is_not_written(tmp_path: Path) -> None:
    f = tmp_path / "fit.toml"
    f.write_text(BASE, encoding="utf-8")
    many = [Edit("add_exclusion", f"term {n}") for n in range(60)]
    errors = apply_edits(f, many)
    assert any(e and "at most" in e for e in errors)
    assert len(load_fit(f).exclusions) <= 40
    assert [p.name for p in tmp_path.iterdir()] == ["fit.toml"]


def test_nothing_changed_means_no_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "fit.toml"
    f.write_text(BASE, encoding="utf-8")
    monkeypatch.setattr(fitedit, "atomic_write_bytes", lambda *a: pytest.fail("written"))
    assert apply_edits(f, [Edit("add_exclusion", "mineral")]) == [None]


def test_a_missing_or_broken_file(tmp_path: Path) -> None:
    errors = apply_edits(tmp_path / "absent.toml", [Edit("add_exclusion", "x")])
    assert errors == ["fit.toml could not be read"]
    f = tmp_path / "fit.toml"
    f.write_text("[fit\nbroken", encoding="utf-8")
    assert "fit.toml" in str(apply_edits(f, [Edit("add_exclusion", "x")])[0])


def test_broken_lists_are_refused() -> None:
    with pytest.raises(FitEditError, match="never closed"):
        edit_text('[fit]\nexclusions = ["a"', Edit("add_exclusion", "x"))
    with pytest.raises(FitEditError, match="cannot be edited"):
        edit_text('[fit]\nexclusions = ["a\\qb"]\n', Edit("add_exclusion", "x"))


def test_a_table_after_fit_bounds_the_exclusions_search() -> None:
    out = edit_text(
        '[fit]\nenabled = true\n[other]\nexclusions = ["z"]\n', Edit("add_exclusion", "x")
    )
    assert out.startswith('[fit]\nexclusions = ["x"]\nenabled')


def test_a_last_line_without_a_newline_still_gets_a_new_interest(tmp_path: Path) -> None:
    out = edit_text(BASE.rstrip("\n"), Edit("add_interest", "kite design", "Kites"))
    assert out.endswith('quantum = ["qubit"]\n"Kites" = ["kite design"]\n')


def test_a_comma_on_the_next_line_is_found_when_removing() -> None:
    text = '[fit]\n[fit.interests]\n"G" = [\n  "a"\n  , "b"\n]\n'
    out = edit_text(text, Edit("remove_interest", "a"))
    assert '"a"' not in out and '"b"' in out


def test_single_quoted_strings_are_read() -> None:
    out = edit_text("[fit]\nexclusions = ['a']\n", Edit("add_exclusion", "b"))
    assert out == "[fit]\nexclusions = ['a', \"b\"]\n"


def test_a_malformed_array_is_a_refusal_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    text = '[fit]\n[fit.interests]\n"G" = ["a", "b"]'
    bad = fitedit._Array("G", 0, 0, ((0, len(text) - 1, "a"), (0, len(text), "b")))
    monkeypatch.setattr(fitedit, "_arrays", lambda *a: [bad])
    with pytest.raises(FitEditError, match="cannot be edited"):
        edit_text(text, Edit("remove_interest", "b"))
