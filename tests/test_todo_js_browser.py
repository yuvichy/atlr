"""site/todo.js on its own (DESIGN.md 57): a typed date, a kit's questions, one question as a Google
Docs paragraph, and which questions of two applications overlap (ledger D135, D139, D141)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import launch

pytestmark = pytest.mark.browser

TODO_JS = Path(__file__).resolve().parents[1] / "site" / "todo.js"


@pytest.fixture(scope="module")
def page() -> Iterator[Any]:
    for browser in launch():
        page = browser.new_page()
        page.set_content("<p></p>")
        page.evaluate(TODO_JS.read_text(encoding="utf-8"))
        yield page


@pytest.mark.parametrize(
    ("typed", "day"),
    [
        ("today", "2026-12-17"),
        ("Tomorrow", "2026-12-18"),
        ("in 3 days", "2026-12-20"),
        ("+3", "2026-12-20"),
        ("in 2 weeks", "2026-12-31"),
        ("fri", "2026-12-18"),
        ("next thursday", "2026-12-24"),  # today is a Thursday: the next one
        ("Dec 17", "2026-12-17"),
        ("Dec 16", "2027-12-16"),  # gone by: the next one to come
        ("jan 5", "2027-01-05"),
        ("5 January", "2027-01-05"),
        ("Jan 5th, 2028", "2028-01-05"),
        ("sept 9", "2027-09-09"),
        ("1/5", "2027-01-05"),
        ("1/5/2028", "2028-01-05"),
        ("2027-02-03", "2027-02-03"),
        ("feb 30", None),
        ("2027-13-01", None),
        ("13/1", None),
        ("smarch 9", None),
        ("sometime", None),
        ("", None),
    ],
)
def test_D135_a_date_is_read_as_you_type_it(page: Any, typed: str, day: str | None) -> None:
    got = page.evaluate("(t) => AtlrTodo.dayTyped(t, new Date(2026, 11, 17, 12))", typed)
    assert got == day


def _li(text: str, level: int = 0) -> dict[str, Any]:
    return {"kind": "li", "level": level, "runs": [{"t": text}]}


def test_D139_a_kits_questions_are_told_apart_from_its_notes(page: Any) -> None:
    kit = {
        "sections": [
            {"title": "At a glance", "blocks": [_li("Deadline: soon")]},
            {
                "title": "Exactly what they ask",
                "blocks": [
                    {"kind": "p", "level": 0, "runs": [{"t": "I read the form."}]},
                    _li("Why this lab? (max 200 words)"),
                    _li("one page is fine", 1),
                    _li("Your email"),
                ],
            },
            {"title": "How did you hear about this?", "blocks": [_li("a note of mine")]},
        ]
    }
    got = page.evaluate("(k) => AtlrTodo.questions(k)", kit)
    assert [(q["sec"], q["block"], q["text"], q["limit"]) for q in got] == [
        (1, 1, "Why this lab? (max 200 words); one page is fine", "max 200 words"),
        (1, 3, "Your email", ""),
        (2, -1, "How did you hear about this?", ""),
    ]
    assert page.evaluate("() => AtlrTodo.questions(null)") == []


def test_D139_a_guess_is_no_question_and_a_read_form_is(page: Any) -> None:
    for words in (
        "Typical ones, unverified:",
        "The form isn't publicly readable.",
        "It is not readable.",
    ):
        blocks = [{"kind": "p", "level": 0, "runs": [{"t": words}]}, _li("Why us?")]
        kit = {"sections": [{"title": "Exactly what they ask", "blocks": blocks}]}
        assert page.evaluate("(k) => AtlrTodo.questions(k)", kit) == [], words
        assert page.evaluate("(k) => AtlrTodo.guessed(k.sections[0])", kit) is True
    # the same words in a part that lists no questions are no guess at them
    glance = {"title": "At a glance", "blocks": blocks}
    assert page.evaluate("(s) => AtlrTodo.guessed(s)", glance) is False
    read = [
        {"text": "Why us? (50 words)", "limit": "50 words"},
        {"text": "What next?", "limit": "2 pages"},
    ]
    kit = page.evaluate(
        "(r) => ({sections: [{title: 'Questions', blocks: AtlrTodo.askedBlocks(r)}]})", read
    )
    assert [b["runs"][0]["t"] for b in kit["sections"][0]["blocks"]] == [
        "Why us? (50 words)",
        "What next? (2 pages)",
    ]
    got = page.evaluate("(k) => AtlrTodo.questions(k)", kit)
    assert got == [q | {"sec": 0, "block": n} for n, q in enumerate(read)]


@pytest.mark.parametrize(
    ("q", "text"),
    [
        ({"text": "Why?", "limit": "200 words"}, "Why? (200 words)"),
        ({"text": "Why? (200 words)", "limit": "200 words"}, "Why? (200 words)"),
        # the format "question (word limit)", also when the sentence states it
        ({"text": "Why, in 200 words?", "limit": "200 words"}, "Why, in 200 words? (200 words)"),
        ({"text": "Why?", "limit": ""}, "Why? (no limit given)"),
    ],
)
def test_D139_a_question_copies_in_the_agreed_format(page: Any, q: Any, text: str) -> None:
    got = page.evaluate(
        "(q) => { const d = AtlrTodo.questionDoc(q); return {text: d.text, html: d.node.innerHTML}; }",
        q,
    )
    assert got["text"] == text + "\n\n\n"  # three empty lines to write in
    assert got["html"].count("<br>") == 3 and got["html"].count("<p ") == 4
    assert "font-weight: 700" in got["html"].split("Why?")[0]
    assert "color" not in got["html"]


@pytest.mark.parametrize(
    ("a", "b", "theme"),
    [
        ("Why do you want to join?", "What draws you to our summer?", "why this program"),
        ("What are your career goals?", "Describe your long-term plans.", "your goals"),
        (
            "Tell us about a project you led.",
            "What piece of work are you proud of?",
            "a project you did",
        ),
        (
            "Describe your research experience.",
            "What relevant skills do you bring?",
            "your background",
        ),
        ("Tell us about a time you failed.", "Describe an obstacle you met.", "a setback"),
        (
            "Which open dataset would you clean, and which tools would you pick?",
            "Pick an open dataset and the tools for cleaning it.",
            "similar wording",
        ),
        ("Why do you want to join?", "What are your career goals?", ""),
        ("Name one paper you would repeat.", "What is your favourite proof?", ""),
        ("Full name", "First name and last name", ""),  # every form asks: nothing to write
        ("Upload your transcript", "Academic transcript", ""),
    ],
)
def test_D141_two_questions_overlap_or_not(page: Any, a: str, b: str, theme: str) -> None:
    assert page.evaluate("([a, b]) => AtlrTodo.alike(a, b)", [a, b]) == theme
    assert page.evaluate("([a, b]) => AtlrTodo.alike(b, a)", [a, b]) == theme


def test_D141_each_other_application_is_named_once(page: Any) -> None:
    apps = [
        {"key": "a", "name": "Aster", "questions": [{"text": "Why do you want to join?"}]},
        {
            "key": "b",
            "name": "Birch",
            "questions": [{"text": "Why this lab?"}, {"text": "What attracts you to it?"}],
        },
        {"key": "c", "name": "Cedar", "questions": [{"text": "Name a paper."}]},
    ]
    got = page.evaluate("(apps) => AtlrTodo.overlaps('a', apps)", apps)
    assert got == [
        {
            "text": "Why do you want to join?",
            "theme": "why this program",
            "others": [{"key": "b", "name": "Birch", "text": "Why this lab?"}],
        }
    ]
    assert page.evaluate("(apps) => AtlrTodo.overlaps('none', apps)", apps) == []
