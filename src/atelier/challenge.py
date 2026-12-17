"""What counts as a bot-challenge page: one definition for the browser step
(``collectors/browser.py``) and the link check (``links.py``).

Only strong signals (adversarial review, 2026-12-17): a Cloudflare interstitial title ("Just a
moment...", "Attention Required!", "Performing security verification") or the challenge page's
own ``cf_chl_opt`` configuration object. Cloudflare's ``/cdn-cgi/challenge-platform/`` script and
Turnstile widgets also appear on normal, readable pages, so they are no signal. Response headers
(cf-ray with a 403/503, ``cf-mitigated``) are judged by each caller.
"""

import re

CHALLENGE_TITLE = re.compile(
    r"just a moment|attention required|performing security verification", re.IGNORECASE
)
CHALLENGE_MARK = "cf_chl_opt"


def challenge_page(text: str) -> bool:
    """True when ``text`` (a page title, or the start of a page) shows a challenge."""
    return CHALLENGE_MARK in text or CHALLENGE_TITLE.search(text) is not None
