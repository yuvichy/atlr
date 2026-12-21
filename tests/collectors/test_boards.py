"""Helpers shared by the board adapters."""

import pytest

from atelier.collectors.boards import clean_url, plain


@pytest.mark.parametrize(
    ("url", "clean"),
    [
        (
            "http://Jobs.Example.com/a/?utm_source=x&id=7&ref=y#top",
            "https://jobs.example.com/a?id=7",
        ),
        ("https://x.example/p?gh_src=1", "https://x.example/p"),
        ("javascript:alert(1)", None),
        ("https:///nohost", None),
        ("mailto:a@b.c", None),
    ],
)
def test_clean_url(url: str, clean: str | None) -> None:
    assert clean_url(url) == clean


def test_plain_text() -> None:
    assert plain("<ul><li>One &amp; two</li>\n<li>**three**</li></ul>") == "One & two three"
    assert plain(None) == "" and plain(5) == ""
    assert plain("alpha beta gamma delta", 12) == "alpha beta…"
