"""Comparing a quote with the page it claims to come from (shared by ``confirm`` and
``assess``), and telling a page's words from a survey reader's."""

import re

MAX_QUOTE = 400


def norm(text: str) -> str:
    """Whitespace collapsed, quotes and dashes straightened, case folded: for comparing quotes."""
    table = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
    return " ".join(
        text.translate(table).replace("\u2013", "-").replace("\u2014", "-").split()
    ).casefold()


def on_page(quote: str, page: str) -> bool:
    """Whether ``quote`` (non-empty) appears in ``page`` as written, ignoring whitespace runs,
    case and curly quotes."""
    q = norm(quote)
    return bool(q) and q in norm(page)


def page_quote(raw: object, page: str) -> str | None:
    """``raw`` with its whitespace collapsed when it is a non-empty string of at most
    ``MAX_QUOTE`` characters found on ``page``; else None."""
    if not isinstance(raw, str):
        return None
    quote = " ".join(raw.split())
    if not quote or len(quote) > MAX_QUOTE or not on_page(quote, page):
        return None
    return quote


# ---- whose words a survey's sentence is (ledger D030, D028) --------------------------------------
#
# A survey reader copied the page's sentence where there was one, and wrote a line of their own where
# there was none ("Listed in the 2025 database: paid yes"); the file does not say which. Quotation marks
# are a promise that the words stand on the page, so only what a page alone can say gets them: a lab that
# speaks of itself ("we", "our", "my"). Everything else is shown plainly, with the same link.

_FIRST_PERSON = re.compile(r"\b(?:[Ww]e|[Oo]urs?|[Uu]s|I|[Mm]y|[Mm]e)\b")
_INNER = re.compile(r"[\"\u201c][^\"\u201c\u201d]*[\"\u201d]")
_READER = re.compile(
    r"(?:listed|student organi[sz]ation)\b|(?:the\s+)?(?:19|20)\d\d\s"
    r"|(?:the|its|their|his|her)\s+(?:[\w-]+\s+){0,3}(?:page|site|website|list|form|database)\b",
    re.IGNORECASE,
)
_NOTE = re.compile(
    r"\s*\((?![^()]*\bhidden\b)(?=[^()]*(?:\b(?:listed|reported|undated|paraphrased?|abstract)\b|\bnot in the\b"
    r"|\bsee (?:\w+_\w+|https?:|the \w+ page)"
    r"|\b(?:on|says|from) (?:the|its) (?:\w+ ){0,2}(?:page|site)\b|\bthe same page\b))[^()]*\)",
    re.IGNORECASE,
)
_AFTER_THE_END = re.compile(r"(?<=[.!?\"\u201d)])(?<!\w\))\s*\([^()@]*[^()@.!?]\)$")
_ALL_QUOTED = re.compile(r"[\"\u201c]([^\"\u201c\u201d]+)[\"\u201d]\.?")


def without_notes(text: str) -> str:
    """``text`` without what a reader added in brackets: "(listed under Students)", or a name behind the
    last full stop. A page's own brackets stay."""
    return _AFTER_THE_END.sub("", _NOTE.sub("", text).rstrip()).strip()


def survey_words(text: str) -> tuple[str, bool]:
    """``(words, own)``: a survey's sentence without its reader's notes, and whether it is surely the
    page's own. A quotation inside a reader's sentence keeps its own marks."""
    words = without_notes(text) or text
    marked = _ALL_QUOTED.fullmatch(words)
    if marked is not None:  # the reader's own quotation marks round the whole of it
        return marked[1], True
    own = not _READER.match(words) and bool(_FIRST_PERSON.search(_INNER.sub("", words)))
    return words, own
