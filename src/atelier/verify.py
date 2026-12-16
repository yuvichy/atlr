"""Guard AI-extracted deadlines: keep `real` only when the quote is on the page."""

import re
from dataclasses import replace
from datetime import date

from atelier.models import DeadlineKind, Opportunity


def _normalize(text: str) -> str:
    """Collapse all whitespace runs (incl. NBSP, newlines) and casefold."""
    return " ".join(text.split()).casefold()


_MONTHS = (
    ("january", "jan"),
    ("february", "feb"),
    ("march", "mar"),
    ("april", "apr"),
    ("may",),
    ("june", "jun"),
    ("july", "jul"),
    ("august", "aug"),
    ("september", "sept", "sep"),
    ("october", "oct"),
    ("november", "nov"),
    ("december", "dec"),
)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_ORD = r"(?:st|nd|rd|th)?"


def _quote_mentions_date(quote: str, deadline: date) -> bool:
    """True if the normalized quote states this exact day and month (and year, if any).

    Accepts "<month> <day>", "<day> [of] <month>", m/d, d/m, m-d, d-m and ISO.
    A bare day, a bare month, or a different day/month does not count.
    """
    years = _YEAR.findall(quote)
    if any(int(y) != deadline.year for y in years):
        return False
    day = rf"0?{deadline.day}"
    month = "|".join(re.escape(name) for name in _MONTHS[deadline.month - 1])
    num_month = f"0?{deadline.month}"
    patterns = (
        rf"\b(?:{month})\b\.?,?\s*(?:the\s+)?{day}{_ORD}(?!\d)",
        rf"(?<!\d){day}{_ORD}\s*(?:of\s+)?,?\s*(?:{month})\b",
        rf"(?<!\d){num_month}[/-]{day}(?!\d)",
        rf"(?<!\d){day}[/-]{num_month}(?!\d)",
    )
    return any(re.search(p, quote) for p in patterns)


def verify_deadline(item: Opportunity, page_text: str) -> Opportunity:
    """Downgrade a `real` deadline to `unconfirmed` unless its evidence checks out.

    The date is always kept for display; only `deadline_kind` may change.
    Non-`real` items are returned unchanged.
    """
    if item.deadline_kind is not DeadlineKind.REAL:
        return item
    quote = _normalize(item.evidence_quote or "")
    verified = (
        item.deadline is not None
        and quote != ""
        and quote in _normalize(page_text)
        and _quote_mentions_date(quote, item.deadline)
    )
    if verified:
        return item
    return replace(item, deadline_kind=DeadlineKind.UNCONFIRMED)
