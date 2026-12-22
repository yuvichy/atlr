"""P17: what an application asks for, joined from the private writing files (invented data)."""

import json
from pathlib import Path
from typing import Any

import pytest

from atelier.apply_details import (
    as_asked,
    drive_url,
    front_matter,
    listing_first_years,
    load_details,
    past_pieces,
)

DOC_ID = "1AbCdEfGhIjKlMnOpQrStUv"
SLIDES_ID = "1SlIdEsIdEnTiFiErXyZ12"
PDF_ID = "1PdFfIlEiDeNtIfIeR9876"
NOT_YOURS = "1NoTyOuRsIdEnTiFiEr000"
UNSURE = "1UnSuReIdEnTiFiEr11111"
DRAFT = "1DrAfTiDeNtIfIeR222222"

PROMPT = "Why this program? Tell us in 200 words."
PARAPHRASE = "[Paraphrase from the program page] A short statement of goals."


def write_writing(root: Path, *, requirements_jsonl: bool = False) -> Path:
    writing = root / "writing"
    (writing / "docs").mkdir(parents=True)
    reqs = [
        {
            "id": "item-a",
            "first_year_ok": "yes",
            "materials": ["CV", "one essay"],
            "prompts": [
                {"text": PROMPT, "limit": "200 words"},
                {"text": PARAPHRASE, "limit": "not stated"},
                {"limit": "no text"},
            ],
            "recommenders": "1 letter from a teacher",
            "url": "https://demo.example/apply",
            "note": "Invented note.",
        },
        {"id": "item-b", "first_year_ok": "maybe", "materials": None, "prompts": None},
        {"no": "id"},
    ]
    if requirements_jsonl:
        (writing / "application-requirements.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in reqs) + "\n[1]\n"
        )
    else:
        (writing / "application-requirements-all.json").write_text(json.dumps(reqs))
    matches = [
        {
            "opportunity_id": "item-a",
            "prompt": PROMPT,
            "matches": [
                {"piece": DOC_ID, "title": "t", "why_lines": ["a private line"]},
                {"piece": DRAFT, "title": "t", "why_lines": ["dup via draft"]},
                {"piece": NOT_YOURS, "title": "t", "why_lines": []},
                {"piece": "unknown-piece", "title": "t", "why_lines": []},
                {"piece": SLIDES_ID, "title": "t", "why_lines": []},
                {"piece": UNSURE, "title": "t", "why_lines": []},
                {"piece": PDF_ID, "title": "t", "why_lines": []},
            ],
        }
    ]
    (writing / "prompt-matches.jsonl").write_text("".join(json.dumps(m) + "\n" for m in matches))
    pieces: list[Any] = [
        {
            "canonical_id": DOC_ID,
            "drafts": [DRAFT, {"id": "1x" * 6}, 3],
            "title": "Essay one",
            "authorship": "user",
        },
        {
            "canonical_id": NOT_YOURS,
            "drafts": [],
            "title": "Someone else",
            "authorship": "not user",
        },
        {"canonical_id": SLIDES_ID, "title": "A deck", "authorship": "user"},
        {"canonical_id": UNSURE, "title": "Maybe mine", "authorship": "uncertain"},
        {"canonical_id": PDF_ID, "title": "A PDF", "authorship": "user"},
        {"no": "id"},
        "junk",
    ]
    (writing / "catalog.json").write_text(json.dumps({"pieces": pieces}))
    (writing / "docs" / f"{DOC_ID}.md").write_text(
        f'---\ntitle: "Essay one"\nid: "{DOC_ID}"\nmimeType: "application/vnd.google-apps.document"\n'
        f'viewUrl: "https://docs.google.com/document/d/{DOC_ID}/edit?usp=drivesdk&ouid=123"\n---\n\nBody'
    )
    (writing / "docs" / f"{SLIDES_ID}.md").write_text(
        '---\nmimeType: "application/vnd.google-apps.presentation"\n---\n'
    )
    (writing / "docs" / f"{UNSURE}.md").write_text("no front matter\n")
    (writing / "docs" / f"{PDF_ID}.md").write_text(
        "---\nmimeType: application/pdf\nnot a pair\n"
        f"viewUrl: https://drive.google.com/file/d/{PDF_ID}/view?usp=drivesdk&ouid=9&x=1\n---\n"
    )
    return writing


def test_details_join_requirements_prompts_and_pieces(tmp_path: Path) -> None:
    writing = write_writing(tmp_path)
    got = load_details(writing, {"item-a": "no", "item-b": "yes"})
    a = got["item-a"]
    assert a["first_year_ok"] == "yes" and a["first_year_listed"] == "no"
    assert a["materials"] == ["CV", "one essay"]
    assert a["recommenders"] == "1 letter from a teacher"
    assert a["url"] == "https://demo.example/apply" and a["note"] == "Invented note."
    first, second = a["prompts"]
    assert first["text"] == PROMPT and first["limit"] == "200 words"
    assert first["paraphrase"] is False and second["paraphrase"] is True
    assert first["question"] == PROMPT and second["question"] == "A short statement of goals."
    assert second["pieces"] == []
    # at most 3, deduplicated (the draft is the same piece), yours only, uncertain marked
    assert first["pieces"] == [
        {"title": "Essay one", "url": f"https://docs.google.com/document/d/{DOC_ID}/edit"},
        {"title": "A deck", "url": f"https://docs.google.com/presentation/d/{SLIDES_ID}/edit"},
        {"title": "Maybe mine", "url": None, "uncertain": True},
    ]
    assert "why_lines" not in json.dumps(got) and "private line" not in json.dumps(got)
    b = got["item-b"]
    assert b["first_year_ok"] == "unclear" and b["first_year_listed"] is None
    assert b["materials"] == [] and b["prompts"] == [] and b["recommenders"] is None
    assert b["url"] is None and b["note"] is None


NOTED = "Say why (paraphrased from the fake page; exact form wording not visible)."


@pytest.mark.parametrize(
    ("text", "question"),
    [
        (PARAPHRASE, "A short statement of goals."),
        ("[Not visible without a fake account] 'a few short answers'", "'a few short answers'"),
        ("[Paraphrase; the form\u2019s exact wording isn\u2019t visible] Say why.", "Say why."),
        (NOTED, "Say why."),
        ("Say why. (paraphrase of the page's guidance; no verbatim prompt given)", "Say why."),
        ("Essay (paraphrased (loosely), not the form's wording): say why", "Essay: say why"),
        ("Essay (goals). The fake page gives no verbatim prompt.", "Essay (goals)."),
        ("Say why. The verbatim prompts are only in the fake form.", "Say why."),
        ("Motivation (the verbatim prompt is behind the login)", "Motivation"),
        ("Say why (exact prompt is only shown inside the portal)", "Say why"),
        ("Paraphrased from the fake page: say why", "say why"),
        # nothing but the note, or the note is part of the sentence: kept whole, and labelled
        ("[Paraphrase]", "[Paraphrase]"),
        ("Goals, paraphrased from the fake page", "Goals, paraphrased from the fake page"),
    ],
)
def test_a_note_that_these_are_not_the_forms_words(text: str, question: str) -> None:
    assert as_asked(text, None) == (question, True)


@pytest.mark.parametrize(
    "text",
    [
        PROMPT,
        # a condition in brackets is the form's own (or a plain label), not a paraphrase
        "[OPTIONAL] \nAnything else?",
        "[Fake Track - Moon only] Which areas interest you?",
        "[Round 9, per fake judge] Which kite flew best?",
        "[If you own no telescope] Explain.",
        "Which kite is yours? (not shown to the judges)",
        "What are you proud of (not visible in your CV)?",
        "What exactly would you bake? A rough idea beats an exact recipe.",
        "Summarize the text (do not paraphrase it).",
        "Paraphrase the text in 100 words: a fake passage.",
        "Retell the story (you may paraphrase it).",
        "How would you paraphrase your thesis for a child?",
        "Give the exact wording of your title only.",
        "Is the exact question not clear to you?",
    ],
)
def test_the_forms_own_words_are_not_called_a_paraphrase(text: str) -> None:
    assert as_asked(text, "not stated; the fake form is behind a login") == (text, False)


def test_a_limit_can_say_it_too() -> None:
    assert as_asked("Say why.", "500 words (question paraphrased)") == ("Say why.", True)
    assert as_asked("Say why.", "none; exact wording not visible") == ("Say why.", True)
    assert as_asked("Say why.", 500) == ("Say why.", False)


def test_prompts_are_byte_equal(tmp_path: Path) -> None:
    writing = write_writing(tmp_path)
    got = load_details(writing, {})
    assert [p["text"] for p in got["item-a"]["prompts"]] == [PROMPT, PARAPHRASE]


def test_the_jsonl_requirements_are_the_fallback(tmp_path: Path) -> None:
    writing = write_writing(tmp_path, requirements_jsonl=True)
    assert set(load_details(writing, {})) == {"item-a", "item-b"}


def test_a_programs_own_rule_on_ai_comes_along(tmp_path: Path) -> None:
    """In its words; a reader's paraphrase loses the note that says so and is marked instead."""
    writing = write_writing(tmp_path)
    audit = [
        {"id": "item-a", "ai_rule": "Please write your answers yourself.", "ai_rule_source": "https://demo.example/form"},
        {"id": "item-b", "ai_rule": "The form asks for no AI. (paraphrase)", "ai_rule_source": "javascript:x"},
        {"id": "item-c", "ai_rule": "Say which tool you used.", "ai_rule_source": None},
        {"id": "item-d", "ai_rule": None},
        {"id": 5, "ai_rule": "no id"},
        {"id": "item-e", "ai_rule": "  "},
        "junk",
    ]  # fmt: skip
    (writing / "questions-audit.json").write_text(json.dumps(audit))
    got = load_details(writing, {})
    assert got["item-a"]["ai_rule"] == {
        "text": "Please write your answers yourself.",
        "url": "https://demo.example/form",
        "paraphrase": False,
    }
    assert got["item-b"]["ai_rule"] == {
        "text": "The form asks for no AI.",
        "url": None,
        "paraphrase": True,
    }
    # a rule is worth knowing also where nobody has read what else the form asks
    assert got["item-c"]["ai_rule"]["text"] == "Say which tool you used."
    assert got["item-c"]["prompts"] == [] and got["item-c"]["first_year_ok"] == "unclear"
    assert set(got) == {"item-a", "item-b", "item-c"}
    (writing / "questions-audit.json").write_text("{}")
    assert load_details(writing, {})["item-a"]["ai_rule"] is None


def test_missing_files_give_nothing(tmp_path: Path) -> None:
    assert load_details(tmp_path, {}) == {}
    (tmp_path / "application-requirements-all.json").write_text("{}")
    (tmp_path / "catalog.json").write_text("[]")
    assert load_details(tmp_path, {}) == {}


def test_past_pieces_link_other_files_by_view_url(tmp_path: Path) -> None:
    writing = write_writing(tmp_path)
    catalog = {PDF_ID: {"canonical_id": PDF_ID, "title": "A PDF", "authorship": "user"}}
    got = past_pieces(writing, [{"piece": PDF_ID}], catalog)
    assert got == [{"title": "A PDF", "url": f"https://drive.google.com/file/d/{PDF_ID}/view?x=1"}]


def test_drive_url() -> None:
    sheet = "application/vnd.google-apps.spreadsheet"
    assert drive_url(DOC_ID, sheet, None) == f"https://docs.google.com/spreadsheets/d/{DOC_ID}/edit"
    assert drive_url("../etc", sheet, None) is None
    assert drive_url(DOC_ID, "application/pdf", None) is None
    assert drive_url(DOC_ID, None, "http://insecure.example/x") is None
    assert drive_url(DOC_ID, None, "https://drive.google.com/x?usp=a&ouid=b") == (
        "https://drive.google.com/x"
    )


def test_front_matter(tmp_path: Path) -> None:
    path = tmp_path / "x.md"
    path.write_text("")
    assert front_matter(path) == {}
    path.write_text('---\na: "1"\nb: 2\nc: "\n')
    assert front_matter(path) == {"a": "1", "b": "2", "c": '"'}


def test_listing_first_years(tmp_path: Path) -> None:
    path = tmp_path / "data.json"
    assert listing_first_years(path) == {}
    path.write_text(json.dumps({"items": [{"id": "a", "first_year": "yes"}, {"id": 3}, "x"]}))
    assert listing_first_years(path) == {"a": "yes"}
