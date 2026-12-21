"""Comparing a quote with the page it claims to come from (shared by ``confirm`` and
``assess``)."""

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
