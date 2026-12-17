"""The one definition of a bot-challenge page, shared by the browser step and the link check."""

from pathlib import Path

import pytest

from atelier.challenge import challenge_page

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    "text",
    [
        "<title>Just a moment...</title>",
        "Attention Required! | Cloudflare",
        "Performing security verification",
        (FIXTURES / "cf_challenge.html").read_text(),
    ],
)
def test_challenge_pages(text: str) -> None:
    assert challenge_page(text)


@pytest.mark.parametrize(
    "text",
    [
        (FIXTURES / "cf_normal_page.html").read_text(),  # loads /cdn-cgi/challenge-platform/
        "<div class='cf-turnstile'></div>",
        "<p>Please wait... request is being verified</p>",
        "",
    ],
)
def test_not_challenge_pages(text: str) -> None:
    assert not challenge_page(text)
