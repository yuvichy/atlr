"""Whose words a survey's sentence is (D030, D028): quotation marks only for the page's own. Invented."""

import pytest

from atelier.quotes import survey_words, without_notes


@pytest.mark.parametrize(
    ("text", "words", "own"),
    [
        ("We welcome undergraduates.", "We welcome undergraduates.", True),
        ("I'm looking for divers.", "I'm looking for divers.", True),
        # the reader put marks round the page's sentence
        ('"No places at this time."', "No places at this time.", True),
        # a name behind the last full stop is the reader's
        ("Please write to us. (Anwen Quill)", "Please write to us.", True),
        ("Write to me (a short note is fine).", "Write to me (a short note is fine).", True),
        ("Write to us. (We answer.)", "Write to us. (We answer.)", True),
        ("Write to us! (crew@tide.example.org)", "Write to us! (crew@tide.example.org)", True),
        ("Join us (we often invite people to see what we do).",
         "Join us (we often invite people to see what we do).", True),
        # a reader's lines about the page
        ("Listed in the Pier College's 2025 database: paid yes; volunteers yes.",
         "Listed in the Pier College's 2025 database: paid yes; volunteers yes.", False),
        ("2025 research database (reported by the researchers): \"Our tides\". Positions: paid.",
         "2025 research database: \"Our tides\". Positions: paid.", False),
        ("The team page lists two undergraduates and my own name.",
         "The team page lists two undergraduates and my own name.", False),
        ("Bo Fenn, undergraduate (listed under Students)", "Bo Fenn, undergraduate", False),
        ("Its summer program takes undergraduates (see how_to_join).",
         "Its summer program takes undergraduates.", False),
        # may be the page's, may be the reader's: no promise is made
        ("Undergraduates are welcome.", "Undergraduates are welcome.", False),
        ("The US pier takes undergraduates.", "The US pier takes undergraduates.", False),
        ('Anwen Quill writes "join us" under every tide.',
         'Anwen Quill writes "join us" under every tide.', False),
        ("For places write to (address hidden on the page)",
         "For places write to (address hidden on the page)", False),
        ("(listed under Students)", "(listed under Students)", False),
    ],
)  # fmt: skip
def test_D030_only_the_pages_own_words_are_a_quotation(text: str, words: str, own: bool) -> None:
    assert survey_words(text) == (words, own)


def test_a_reader_s_note_in_brackets_goes() -> None:
    assert without_notes("Office hours on Friday (the same page says she is away)") == (
        "Office hours on Friday"
    )
