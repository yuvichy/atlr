"""Application kits (``local/applications/<kit>.md``) read for the To do page's panel: the
questions with their limits, what is still needed, the real form's link and the overlaps the
README lists. Names are checked so nothing outside the folder can be read."""

import os
from pathlib import Path

import pytest

from atelier.kits import MAX_KIT_BYTES, KitError, load_kit, valid_name

KIT = """# QUILL Spring 2027: first-round form

## At a glance

- **Deadline:** Round 1 closes **Fri 12 Mar 2027, AoE**.
- **Link:** https://quillprogram.example.org/apply. The portal is https://portal.example.org/apply.

## AI-use policy (check first)

The form states: **"Responses must be your own; AI-written answers are not allowed."**

## Exactly what they ask

Copied from the form page on 2027-02-20.

**Basic profile**

- First name, last name, preferred name ("one word is fine")
- "Your age"

**Essays**, which "weigh most". **150–300 words each**.

- **Q1.** "Describe a time a plan of yours fell through." Guidance: what you did.
  - a nested hint, kept as level 1
- **Q2.** "Name a tool you built and why." (max 1,200 characters)
7. **"Name three knots, the hardest one first. \\*"** (paragraph, no limit shown)
- Q4. Describe your plan in `2–4 sentences`, with [a link](https://example.org/x).

## What I need from you

- [ ] **CV as a PDF** with a text layer
- [x] Age 21+ by 1 Sep 2027
- Two referees

## Submit steps

1. Sign in at https://portal.quillprogram.example.org/apply/round-1 and fill the form.
2. Then check https://other.example.org.

## Sources (checked 2027-02-20)

- https://quillprogram.example.org/apply
"""

README = """# Application kits

## Overlaps (shared questions)

| Topic | Asked in | Plan |
| ----- | ---------------- | ---------- |
| **A. Prior coursework** | Program A Q3; QUILL "Coursework"; Program C forms | One list. |
| **B. Background facts** | All five forms | Once. |
| **C. Availability** | Program D (3–7 May); Program E | Calendar. |

## Something else

| a | b |
| - | - |
| QUILL | not an overlap table |
"""


@pytest.fixture
def kits(tmp_path: Path) -> Path:
    d = tmp_path / "applications"
    d.mkdir()
    (d / "2027-03-12-quill-spring-2027.md").write_text(KIT, encoding="utf-8")
    (d / "README.md").write_text(README, encoding="utf-8")
    return d


def test_the_kit_gives_its_title_questions_and_limits(kits: Path) -> None:
    kit = load_kit(kits, "2027-03-12-quill-spring-2027.md")
    assert kit["name"] == "2027-03-12-quill-spring-2027.md"
    assert kit["title"] == "QUILL Spring 2027: first-round form"
    qs = kit["questions"]
    texts = [q["text"] for q in qs]
    assert texts[0] == "Copied from the form page on 2027-02-20."
    assert qs[0]["kind"] == "note"
    assert {"text": "Basic profile", "kind": "head", "limit": "", "level": 0} in qs
    q1 = next(q for q in qs if q["text"].startswith("Q1."))
    assert q1["kind"] == "item" and q1["level"] == 0
    assert '"Describe a time' in q1["text"] and "**" not in q1["text"]
    nested = next(q for q in qs if q["text"].startswith("a nested hint"))
    assert nested["level"] == 1
    head = next(q for q in qs if q["text"].startswith("Essays"))
    assert head["kind"] == "head" and head["limit"] == "150–300 words"
    q2 = next(q for q in qs if q["text"].startswith("Q2."))
    assert q2["limit"] == "max 1,200 characters"
    knots = next(q for q in qs if "three knots" in q["text"])
    assert knots["limit"] == "no limit shown"
    assert "\\" not in knots["text"] and knots["text"].startswith('"Name three')
    q4 = next(q for q in qs if q["text"].startswith("Q4."))
    assert q4["limit"] == "2–4 sentences"
    assert q4["text"] == "Q4. Describe your plan in 2–4 sentences, with a link."


def test_the_kit_lists_what_is_still_needed(kits: Path) -> None:
    kit = load_kit(kits, "2027-03-12-quill-spring-2027.md")
    assert kit["needed"] == [
        {"text": "CV as a PDF with a text layer", "done": False},
        {"text": "Age 21+ by 1 Sep 2027", "done": True},
        {"text": "Two referees", "done": False},
    ]


def test_the_form_link_is_the_first_in_the_submit_steps(kits: Path) -> None:
    kit = load_kit(kits, "2027-03-12-quill-spring-2027.md")
    assert kit["form_url"] == "https://portal.quillprogram.example.org/apply/round-1"


def test_without_submit_steps_the_glance_link_is_the_form(kits: Path) -> None:
    text = KIT.split("## Submit steps")[0]
    (kits / "x.md").write_text(text, encoding="utf-8")
    assert load_kit(kits, "x.md")["form_url"] == "https://quillprogram.example.org/apply"
    (kits / "y.md").write_text("# Y\n\nnothing here\n", encoding="utf-8")
    assert load_kit(kits, "y.md")["form_url"] is None


def test_the_policy_section_is_kept_for_the_panel(kits: Path) -> None:
    kit = load_kit(kits, "2027-03-12-quill-spring-2027.md")
    assert kit["policy"] == [
        'The form states: "Responses must be your own; AI-written answers are not allowed."'
    ]


def test_overlaps_are_the_readme_rows_that_name_this_program(kits: Path) -> None:
    kit = load_kit(kits, "2027-03-12-quill-spring-2027.md")
    assert kit["overlaps"] == [
        {
            "theme": "A. Prior coursework",
            "where": 'Program A Q3; QUILL "Coursework"; Program C forms',
        },
        {"theme": "B. Background facts", "where": "All five forms"},
    ]


def test_without_a_readme_there_are_no_overlaps(kits: Path) -> None:
    (kits / "README.md").unlink()
    assert load_kit(kits, "2027-03-12-quill-spring-2027.md")["overlaps"] == []


def test_a_symlinked_readme_gives_no_overlaps(kits: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.md"
    outside.write_text(README, encoding="utf-8")
    (kits / "README.md").unlink()
    (kits / "README.md").symlink_to(outside)
    assert load_kit(kits, "2027-03-12-quill-spring-2027.md")["overlaps"] == []


def test_a_kit_without_the_usual_headings_still_shows_its_text(kits: Path) -> None:
    (kits / "odd.md").write_text("# Odd kit\n\n- **Q1.** Why? (250 words)\n", encoding="utf-8")
    kit = load_kit(kits, "odd.md")
    assert kit["title"] == "Odd kit"
    assert kit["questions"] == [
        {"text": "Q1. Why? (250 words)", "kind": "item", "limit": "250 words", "level": 0}
    ]
    assert kit["needed"] == [] and kit["policy"] == []


def test_a_kit_without_a_title_is_named_by_its_file(kits: Path) -> None:
    (kits / "bare.md").write_text("just text\n", encoding="utf-8")
    assert load_kit(kits, "bare.md")["title"] == "bare.md"


@pytest.mark.parametrize(
    "name",
    [
        "",
        "../secret.md",
        "..md",
        "a/../b.md",
        "sub/kit.md",
        "/etc/passwd",
        ".hidden.md",
        "kit.txt",
        "kit.md/",
        "kit\x00.md",
        "kit .md",
        "x" * 200 + ".md",
        "kit..md",
        "C:\\kit.md",
    ],
)
def test_names_that_could_leave_the_folder_are_refused(kits: Path, name: str) -> None:
    assert not valid_name(name)
    with pytest.raises(KitError, match="not a kit name"):
        load_kit(kits, name)


def test_a_missing_kit_says_so(kits: Path) -> None:
    with pytest.raises(KitError, match="no such kit") as info:
        load_kit(kits, "nope.md")
    assert info.value.missing


def test_a_missing_folder_says_so(tmp_path: Path) -> None:
    with pytest.raises(KitError, match="no such kit"):
        load_kit(tmp_path / "absent", "kit.md")


def test_a_symlinked_kit_is_refused(kits: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("# secret\n", encoding="utf-8")
    (kits / "link.md").symlink_to(outside)
    with pytest.raises(KitError, match="not a plain file") as info:
        load_kit(kits, "link.md")
    assert not info.value.missing


def test_a_directory_named_like_a_kit_is_refused(kits: Path) -> None:
    (kits / "dir.md").mkdir()
    with pytest.raises(KitError, match="not a plain file"):
        load_kit(kits, "dir.md")


def test_a_named_pipe_named_like_a_kit_is_refused_without_hanging(kits: Path) -> None:
    """Security review (LOW): opening a FIFO used to block before the regular-file check."""
    os.mkfifo(kits / "pipe.md")
    with pytest.raises(KitError, match="not a plain file"):
        load_kit(kits, "pipe.md")


def test_an_oversized_kit_is_refused(kits: Path) -> None:
    (kits / "big.md").write_bytes(b"x" * (MAX_KIT_BYTES + 1))
    with pytest.raises(KitError, match="too large"):
        load_kit(kits, "big.md")


def test_bad_utf8_is_refused(kits: Path) -> None:
    (kits / "bad.md").write_bytes(b"# \xff\xfe\n")
    with pytest.raises(KitError, match="not UTF-8"):
        load_kit(kits, "bad.md")


def test_control_characters_and_long_lines_are_cleaned(kits: Path) -> None:
    long = "y" * 2000
    (kits / "c.md").write_text(
        f"# T\u202eitle\n\n## Exactly what they ask\n\n- a\u200bb\n- {long}\n", encoding="utf-8"
    )
    kit = load_kit(kits, "c.md")
    assert kit["title"] == "Title"
    assert kit["questions"][0]["text"] == "ab"
    assert len(kit["questions"][1]["text"]) == 600


def test_lists_are_capped(kits: Path) -> None:
    body = "\n".join(f"- item {n}" for n in range(500))
    (kits / "many.md").write_text(
        f"# Many\n\n## What I need from you\n\n{body}\n", encoding="utf-8"
    )
    assert len(load_kit(kits, "many.md")["needed"]) == 200


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="needs O_NOFOLLOW")
def test_the_folder_itself_may_not_be_a_file(tmp_path: Path) -> None:
    f = tmp_path / "applications"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(KitError):
        load_kit(f, "kit.md")


def test_a_hard_linked_kit_is_refused(kits: Path, tmp_path: Path) -> None:
    """Security review (LOW): a second name for a file elsewhere is not a plain kit."""
    outside = tmp_path / "elsewhere.md"
    outside.write_text("# elsewhere\n", encoding="utf-8")
    os.link(outside, kits / "linked.md")
    with pytest.raises(KitError, match="not a plain file"):
        load_kit(kits, "linked.md")


def test_a_kit_owned_by_someone_else_is_refused(
    kits: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: os.stat(kits).st_uid + 1)
    with pytest.raises(KitError, match="not a plain file"):
        load_kit(kits, "2027-03-12-quill-spring-2027.md")


def test_what_is_still_needed_goes_by_either_heading(tmp_path: Path) -> None:
    for heading in ("What I need from you", "Still to do"):
        (tmp_path / "one.md").write_text(f"# One\n\n## {heading}\n\n- [ ] A letter\n", "utf-8")
        assert [n["text"] for n in load_kit(tmp_path, "one.md")["needed"]] == ["A letter"]
