"""Acceptance check against known.toml. Synthetic entries only (example.edu, fake names)."""

import re
from datetime import date
from pathlib import Path

import pytest

from atelier.check import KnownEntry, check_items, load_known, normalize_title
from atelier.models import OppType, make_opportunity

TODAY = date(2026, 12, 17)


def lab(name: str, url: str | None = None, sources: tuple[str, ...] = ()) -> object:
    return make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=url,
        source_urls=sources,
    )


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "known.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_known_reads_every_kind_of_entry(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
[[known]]
title = "Quantum Summer Fellowship"
url = "https://quantum.example.edu/fellowship/"
kind = "funding"

[[known]]
professor = "Azra Example"
kind = "lab"
note = "met at a talk"
""",
    )
    entries = load_known(path)
    assert entries == [
        KnownEntry(
            title="Quantum Summer Fellowship",
            url="https://quantum.example.edu/fellowship/",
            professor=None,
            kind=OppType.FUNDING,
        ),
        KnownEntry(title=None, url=None, professor="Azra Example", kind=OppType.LAB),
    ]


def test_load_known_empty_file_and_comment_only_file(tmp_path: Path) -> None:
    assert load_known(write(tmp_path, "# nothing yet\n")) == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("known = 3", "array of [[known]] tables"),
        ("known = [1]", "must be a table"),
        ("[[known]]\nkind = 'lab'", "needs a title, url or professor"),
        ("[[known]]\ntitle = ''", "title must be a non-empty string"),
        ("[[known]]\ntitle = 'x'\nkind = 'party'", "unknown kind"),
        ("[[known]]\nurl = 'ftp://x.example.edu/'", "url must be an http(s) URL"),
        ("[[known]]\ntitle = 'x'\ncolour = 'red'", "unknown key"),
        ("[[known]\n", "invalid TOML"),
    ],
)
def test_load_known_rejects_bad_entries(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        load_known(write(tmp_path, text))


def test_load_known_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_known(tmp_path / "absent.toml")


def test_normalize_title_folds_case_accents_and_punctuation() -> None:
    assert normalize_title("  Café—Research:  SUMMER  ") == "cafe research summer"


def test_matches_by_canonical_url_in_source_urls_or_contact_url() -> None:
    program = make_opportunity(
        type=OppType.FUNDING,
        title="Something else entirely",
        today=TODAY,
        source_urls=("https://Quantum.example.edu/fellowship",),
    )
    person = lab("Gerlinde Sample", url="https://cs.example.edu/people/gerlinde/")
    entries = [
        KnownEntry(title=None, url="https://quantum.example.edu/fellowship/#apply"),
        KnownEntry(title=None, url="http://cs.example.edu/people/gerlinde"),
    ]
    results = check_items(entries, [program, person])  # type: ignore[list-item]
    assert [r.found for r in results] == [True, True]
    assert results[0].matched == "Something else entirely"
    assert results[1].matched == "Gerlinde Sample"


def test_matches_by_normalized_title_containment() -> None:
    item = make_opportunity(
        type=OppType.FUNDING, title="The Quantum Summer Fellowship (2027)", today=TODAY
    )
    entries = [
        KnownEntry(title="quantum summer   FELLOWSHIP"),
        KnownEntry(title="Quantum Winter Fellowship"),
    ]
    results = check_items(entries, [item])
    assert [r.found for r in results] == [True, False]


def test_kind_restricts_matches() -> None:
    item = make_opportunity(type=OppType.EVENT, title="Quantum Summer Fellowship", today=TODAY)
    entries = [KnownEntry(title="Quantum Summer Fellowship", kind=OppType.FUNDING)]
    assert not check_items(entries, [item])[0].found


def test_labs_match_by_professor_name() -> None:
    people = [
        lab("Dr. Azra M. Example"),
        lab("Becky Other", url="https://x.example.edu/bob"),
    ]
    program = make_opportunity(type=OppType.FUNDING, title="Azra Example", today=TODAY)
    entries = [
        KnownEntry(professor="azra example", kind=OppType.LAB),
        KnownEntry(professor="Carol Missing"),
        KnownEntry(professor="Azra Example", kind=OppType.FUNDING),
    ]
    results = check_items(entries, [*people, program])  # type: ignore[list-item]
    assert [r.found for r in results] == [True, False, False]


def test_entry_label_prefers_title_then_professor_then_url() -> None:
    assert KnownEntry(title="T", url="https://u.example.edu").label == "T"
    assert KnownEntry(professor="P").label == "P"
    assert KnownEntry(url="https://u.example.edu").label == "https://u.example.edu"


def test_any_status_counts_as_found() -> None:
    from dataclasses import replace

    from atelier.models import Status

    item = replace(
        make_opportunity(type=OppType.FUNDING, title="Old Fellowship", today=TODAY),
        status=Status.DISMISSED,
    )
    assert check_items([KnownEntry(title="Old Fellowship")], [item])[0].found
