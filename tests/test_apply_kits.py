"""The To do page's "Apply" list: every kit in ``local/applications`` parsed into JSON the page
renders with DOM calls only (slug, title, deadline, form link, sections of typed blocks with
inline runs). Nothing here writes prose; it only reshapes the user's own kit text."""

import os
from pathlib import Path
from typing import Any

import pytest

from atelier.apply_kits import MAX_BLOCKS, MAX_KITS, MAX_SECTIONS, list_kits, runs
from atelier.kits import MAX_KIT_BYTES

KIT = """# Brightline Impact: Example Methods course

## At a glance

- **Deadline:** 14 Dec for the groups that begin 3 Jan.
- **Link:** https://brightline.example.org/courses/example-methods.

## Exactly what they ask

**Basic profile**

- Name, email
  - nested *hint* with `code`
1. First ordered
2) Second ordered
- [ ] **Pick a group:** evening
- [x] done thing

### A sub heading

| a | b |
```
raw **not bold** line

second
```
Plain paragraph with https://example.org/x, and [a link](https://example.org/y).

## Submit steps

1. Open https://web.example.org/form.
"""


def put(folder: Path, name: str, text: str = KIT) -> None:
    (folder / name).write_text(text, encoding="utf-8")


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    d = tmp_path / "applications"
    d.mkdir()
    return d


def section(kit: dict[str, Any], title: str) -> dict[str, Any]:
    out: dict[str, Any] = next(s for s in kit["sections"] if s["title"] == title)
    return out


def test_a_kit_gives_slug_title_deadline_and_form(folder: Path) -> None:
    put(folder, "2027-12-20-brightline-example-course.md")
    [kit] = list_kits(folder)
    assert kit["slug"] == "2027-12-20-brightline-example-course"
    assert kit["name"] == "2027-12-20-brightline-example-course.md"
    assert kit["title"] == "Brightline Impact: Example Methods course"
    assert kit["deadline"] == "2027-12-20"
    assert kit["deadline_note"] == "14 Dec for the groups that begin 3 Jan."
    assert kit["form_url"] == "https://web.example.org/form"
    assert [s["title"] for s in kit["sections"]] == [
        "At a glance",
        "Exactly what they ask",
        "Submit steps",
    ]


def test_blocks_carry_kind_level_order_and_check(folder: Path) -> None:
    put(folder, "2027-12-20-a.md")
    blocks = section(list_kits(folder)[0], "Exactly what they ask")["blocks"]
    kinds = [(b["kind"], b["level"]) for b in blocks]
    assert kinds[:3] == [("p", 0), ("li", 0), ("li", 1)]
    assert [b["ordered"] for b in blocks[3:5]] == [True, True]
    assert blocks[5]["checked"] is False and blocks[6]["checked"] is True
    assert "checked" not in blocks[1]
    assert blocks[7] == {"kind": "h", "level": 0, "runs": [{"t": "A sub heading"}]}


def test_inline_marks_become_runs_never_html(folder: Path) -> None:
    put(folder, "2027-12-20-a.md")
    blocks = section(list_kits(folder)[0], "Exactly what they ask")["blocks"]
    assert blocks[2]["runs"] == [
        {"t": "nested "},
        {"t": "hint", "i": True},
        {"t": " with "},
        {"t": "code", "code": True},
    ]
    assert blocks[5]["runs"][0] == {"t": "Pick a group:", "b": True}


def test_code_fences_keep_their_lines_verbatim(folder: Path) -> None:
    put(folder, "2027-12-20-a.md")
    blocks = section(list_kits(folder)[0], "Exactly what they ask")["blocks"]
    pre = [b for b in blocks if b["kind"] == "pre"]
    assert [b["runs"] for b in pre] == [[{"t": "raw **not bold** line"}], [{"t": "second"}]]


def test_runs_parse_bold_italic_code_links_and_bare_urls() -> None:
    assert runs("**a *b* c**") == [
        {"t": "a ", "b": True},
        {"t": "b", "b": True, "i": True},
        {"t": " c", "b": True},
    ]
    assert runs("_x_ and snake_case_name") == [
        {"t": "x", "i": True},
        {"t": " and snake_case_name"},
    ]
    assert runs("see [t](https://e.org/a) or https://e.org/b, ok") == [
        {"t": "see "},
        {"t": "t", "href": "https://e.org/a"},
        {"t": " or "},
        {"t": "https://e.org/b", "href": "https://e.org/b"},
        {"t": ", ok"},
    ]
    assert runs(r"a \* b") == [{"t": "a * b"}]
    assert runs("") == []


def test_only_http_links_become_links() -> None:
    assert runs("[x](javascript:alert(1)) [y](mailto:a@b.c)") == [
        {"t": "[x](javascript:alert(1)) [y](mailto:a@b.c)"}
    ]


def test_a_kit_without_a_date_has_no_deadline_and_sorts_last(folder: Path) -> None:
    put(folder, "undated.md", "# Undated\n")
    put(folder, "2028-01-03-b.md", "# B\n")
    put(folder, "2027-12-20-a.md", "# A\n")
    put(folder, "2026-13-45-bad-date.md", "# Bad\n")
    got = [(k["slug"], k["deadline"]) for k in list_kits(folder)]
    assert got == [
        ("2027-12-20-a", "2027-12-20"),
        ("2028-01-03-b", "2028-01-03"),
        ("2026-13-45-bad-date", None),
        ("undated", None),
    ]


def test_a_kit_without_title_form_or_glance_is_still_listed(folder: Path) -> None:
    put(folder, "2027-12-20-x.md", "## Only section\n\ntext\n")
    [kit] = list_kits(folder)
    assert kit["title"] == "2027-12-20-x"
    assert kit["form_url"] is None and kit["deadline_note"] == ""
    assert kit["sections"][0]["blocks"][0]["runs"] == [{"t": "text"}]


def test_the_glance_link_is_the_form_without_submit_steps(folder: Path) -> None:
    put(
        folder, "2027-12-20-x.md", "# X\n\n## At a glance\n\n- **Link:** https://a.example/apply.\n"
    )
    assert list_kits(folder)[0]["form_url"] == "https://a.example/apply"


def test_readme_hidden_files_and_other_extensions_are_not_kits(folder: Path) -> None:
    put(folder, "README.md")
    put(folder, ".hidden.md")
    put(folder, "notes.txt")
    put(folder, "2027-12-20-real.md")
    assert [k["slug"] for k in list_kits(folder)] == ["2027-12-20-real"]


def test_symlinks_pipes_directories_and_bad_files_are_skipped(folder: Path, tmp_path: Path) -> None:
    (tmp_path / "secret.md").write_text("# secret\n", encoding="utf-8")
    (folder / "2027-12-20-link.md").symlink_to(tmp_path / "secret.md")
    os.mkfifo(folder / "2027-12-20-pipe.md")
    (folder / "2027-12-20-dir.md").mkdir()
    (folder / "2027-12-20-big.md").write_bytes(b"x" * (MAX_KIT_BYTES + 1))
    (folder / "2027-12-20-bad.md").write_bytes(b"# \xff\n")
    put(folder, "2027-12-20-ok.md")
    assert [k["slug"] for k in list_kits(folder)] == ["2027-12-20-ok"]


def test_a_missing_folder_or_a_file_for_a_folder_lists_nothing(tmp_path: Path) -> None:
    assert list_kits(tmp_path / "nope") == []
    f = tmp_path / "applications"
    f.write_text("x", encoding="utf-8")
    assert list_kits(f) == []


def test_control_characters_are_removed_and_long_lines_capped(folder: Path) -> None:
    put(
        folder,
        "2027-12-20-c.md",
        "# T\u202eitle\n\n## S\u200b1\n\n- a\u200bb\n- " + "y" * 5000 + "\n",
    )
    [kit] = list_kits(folder)
    assert kit["title"] == "Title"
    assert kit["sections"][0]["title"] == "S1"
    assert kit["sections"][0]["blocks"][0]["runs"] == [{"t": "ab"}]
    assert len(kit["sections"][0]["blocks"][1]["runs"][0]["t"]) == 2000


def test_sections_blocks_and_kits_are_capped(folder: Path) -> None:
    many = "".join(f"## S{n}\n\n- x\n\n" for n in range(MAX_SECTIONS + 5))
    put(folder, "2027-12-20-s.md", "# S\n\n" + many)
    lines = "\n".join(f"- item {n}" for n in range(MAX_BLOCKS + 50))
    put(folder, "2027-12-21-b.md", f"# B\n\n## Big\n\n{lines}\n")
    for n in range(MAX_KITS + 3):
        put(folder, f"2028-02-{n % 28 + 1:02d}-k{n}.md", "# K\n")
    kits = list_kits(folder)
    assert len(kits) == MAX_KITS
    by = {k["slug"]: k for k in kits}
    assert len(by["2027-12-20-s"]["sections"]) == MAX_SECTIONS
    assert len(by["2027-12-21-b"]["sections"][0]["blocks"]) == MAX_BLOCKS


# ---- the exact due time (``- **Due:** <ISO 8601 with offset>``) and the fallback ---------------


def due_of(folder: Path, name: str, glance: str) -> tuple[str | None, bool]:
    put(folder, name, f"# T\n\n## At a glance\n\n{glance}\n")
    [kit] = list_kits(folder)
    return kit["due"], kit["due_exact"]


def test_an_exact_due_line_wins_and_keeps_its_offset(folder: Path) -> None:
    got = due_of(folder, "2027-12-20-a.md", "- **Due:** 2027-12-19T18:00-06:00\n- **Deadline:** x")
    assert got == ("2027-12-19T18:00:00-06:00", True)


def test_due_accepts_z_backticks_and_trailing_words(folder: Path) -> None:
    assert due_of(folder, "2027-12-20-a.md", "- **Due:** `2027-12-20T05:59:00Z` (AoE)") == (
        "2027-12-20T05:59:00+00:00",
        True,
    )


@pytest.mark.parametrize(
    "line",
    ["- **Due:** 2027-12-19", "- **Due:** soon", "- **Due:**", "- **Due:** 2027-12-19T18:00"],
)
def test_a_due_line_without_an_offset_or_unreadable_falls_back(folder: Path, line: str) -> None:
    assert due_of(folder, "2027-12-20-a.md", line) == ("2027-12-20T23:59:00-06:00", False)


def test_without_a_due_line_the_filename_day_ends_at_2359_chicago(folder: Path) -> None:
    assert due_of(folder, "2026-07-01-a.md", "- **Link:** https://a.example/x") == (
        "2026-07-01T23:59:00-05:00",  # daylight time in July
        False,
    )


def test_the_fallback_survives_a_machine_without_the_time_zone_database(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zoneinfo

    def missing(key: str) -> Any:
        raise zoneinfo.ZoneInfoNotFoundError(key)

    monkeypatch.setattr("atelier.apply_kits.ZoneInfo", missing)
    assert due_of(folder, "2027-12-20-a.md", "- **Link:** x") == (
        "2027-12-20T23:59:00-06:00",
        False,
    )


def test_no_date_and_no_due_line_means_no_due(folder: Path) -> None:
    assert due_of(folder, "undated.md", "- **Link:** x") == (None, False)


def test_kits_are_ordered_by_their_due_instant(folder: Path) -> None:
    put(
        folder,
        "2027-12-20-late-name.md",
        "# A\n\n## At a glance\n\n- **Due:** 2027-12-19T08:00-06:00\n",
    )
    put(folder, "2027-12-19-early-name.md", "# B\n")
    put(folder, "undated.md", "# C\n")
    assert [k["slug"] for k in list_kits(folder)] == [
        "2027-12-20-late-name",
        "2027-12-19-early-name",
        "undated",
    ]


# ---- bounds: choose by name before reading, cap the whole response ---------------------------


def test_only_the_first_max_kits_files_by_date_prefix_and_slug_are_read(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import atelier.apply_kits as ak

    read: list[str] = []
    real = ak._read

    def spy(f: Path, name: str) -> str:
        read.append(name)
        return real(f, name)

    monkeypatch.setattr(ak, "_read", spy)
    for n in range(MAX_KITS + 20):
        put(folder, f"2027-03-{n % 28 + 1:02d}-k{n:03d}.md", "# K\n")
    put(folder, "undated.md", "# U\n")
    list_kits(folder)
    assert len(read) == MAX_KITS
    assert "undated.md" not in read
    assert read == sorted(read, key=lambda s: (s[:10], s))


def test_the_response_is_capped_in_total(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import atelier.apply_kits as ak

    monkeypatch.setattr(ak, "MAX_TOTAL_BYTES", 3000)
    body = "# K\n\n## S\n\n" + "- " + "word " * 100 + "\n"
    for n in range(20):
        put(folder, f"2028-01-{n + 1:02d}-k.md", body)
    got = list_kits(folder)
    assert 0 < len(got) < 20
    assert [k["slug"] for k in got] == [f"2028-01-{n + 1:02d}-k" for n in range(len(got))]


# ---- Aim, the Due line's own words, hidden metadata lines, longer deadline text -----------------


def kit_of(folder: Path, glance: str) -> dict[str, Any]:
    put(folder, "2027-12-20-a.md", f"# T\n\n## At a glance\n\n{glance}\n")
    [kit] = list_kits(folder)
    return kit


def test_an_aim_line_is_an_instant_with_an_offset(folder: Path) -> None:
    kit = kit_of(
        folder, "- **Aim:** 2027-12-18T20:30-06:00 (tonight)\n- **Due:** 2027-12-21T05:59-06:00"
    )
    assert kit["aim"] == "2027-12-18T20:30:00-06:00"
    assert kit["due"] == "2027-12-21T05:59:00-06:00"


@pytest.mark.parametrize(
    "line", ["- **Aim:** 2027-12-19", "- **Aim:** later", "- **Aim:**", "- **Link:** x"]
)
def test_a_missing_or_unusable_aim_is_none(folder: Path, line: str) -> None:
    assert kit_of(folder, line)["aim"] is None


def test_the_due_lines_own_words_are_kept_for_the_header(folder: Path) -> None:
    kit = kit_of(
        folder, "- **Due:** 2028-01-08T23:59+00:00 (Lisbon; Lima is 2028-01-29T23:59-05:00)"
    )
    assert kit["due"] == "2028-01-08T23:59:00+00:00"
    assert kit["due_note"] == "(Lisbon; Lima is 2028-01-29T23:59-05:00)"
    assert kit_of(folder, "- **Due:** 2027-12-19T18:00-06:00")["due_note"] == ""
    assert kit_of(folder, "- **Link:** x")["due_note"] == ""


def test_due_and_aim_lines_are_not_shown_or_copied(folder: Path) -> None:
    kit = kit_of(
        folder,
        "- **Deadline:** 14 Dec\n- **Due:** 2027-12-19T18:00-06:00\n- **Aim:** 2027-12-19T12:00-06:00\n- **Link:** https://a.example/x",
    )
    texts = ["".join(r["t"] for r in b["runs"]) for b in kit["sections"][0]["blocks"]]
    assert texts == ["Deadline: 14 Dec", "Link: https://a.example/x"]


def test_a_long_deadline_note_is_cut_at_a_word_with_an_ellipsis(folder: Path) -> None:
    kit = kit_of(folder, "- **Deadline:** " + "word " * 400)
    assert kit["deadline_note"].endswith("word…")
    assert 900 < len(kit["deadline_note"]) <= 1001
    short = kit_of(folder, "- **Deadline:** " + "word " * 100)
    assert short["deadline_note"] == ("word " * 100).strip()
