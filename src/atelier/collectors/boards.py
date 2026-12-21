"""Helpers shared by the job and opportunity board adapters (80,000 Hours, the EA board, MLH)."""

import re
from html import unescape
from urllib.parse import parse_qsl, urlencode, urlsplit

from atelier.models import canonical_url

_TAGS = re.compile(r"<[^>]+>")
_TRACKING = re.compile(
    r"^(utm_.*|ref|ref_src|gh_src|gclid|fbclid|source|lever-source.*)$", re.IGNORECASE
)


def clean_url(url: str) -> str | None:
    """The canonical https form of an http(s) ``url`` with tracking parameters (utm_*, ref,
    gh_src, ...) dropped, so the same page from two boards gets one id. None for anything that
    is not an http(s) URL with a host."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    keep = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)
    ]
    return canonical_url(parts._replace(query=urlencode(keep), fragment="").geturl())


def plain(text: object, limit: int = 240) -> str:
    """HTML or markdown-ish ``text`` as one line of plain text of at most ``limit`` characters
    (cut at a word, with an ellipsis); empty for anything that is not a string."""
    if not isinstance(text, str):
        return ""
    one = " ".join(unescape(_TAGS.sub(" ", text)).replace("*", "").split())
    if len(one) <= limit:
        return one
    return one[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:. ") + "…"
