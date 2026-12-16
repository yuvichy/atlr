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
_ORD = r"(?:st|nd|rd|th)?"


def _quote_mentions_date(quote: str, deadline: date) -> bool:
    """True if the normalized quote states this exact day and month.

    Accepts "<month> <day>", "<day> [of] <month>", m/d, d/m, m-d, d-m and ISO.
    A bare day, a bare month, or a different day/month does not count. A year
    attached to the date (right after it, or leading an ISO date) must equal
    the deadline's year; other years in the quote (term, cycle) are ignored.
    """
    day = rf"0?{deadline.day}"
    month = "|".join(re.escape(name) for name in _MONTHS[deadline.month - 1])
    num_month = f"0?{deadline.month}"
    tail = r"(?:(?:,\s*|\s+|[/-])((?:19|20)\d{2})(?!\d))?"
    patterns = (
        rf"\b(?:{month})\b\.?,?\s*(?:the\s+)?{day}{_ORD}(?!\d){tail}",
        rf"(?<!\d){day}{_ORD}\s*(?:of\s+)?,?\s*(?:{month})\b{tail}",
        rf"(?<!\d)(?<!\d[/-]){num_month}[/-]{day}(?!\d){tail}",
        rf"(?<!\d)(?<!\d[/-]){day}[/-]{num_month}(?!\d){tail}",
        rf"(?<!\d)((?:19|20)\d{{2}})-{num_month}-{day}(?!\d)",
    )
    return any(
        m.group(1) in (None, str(deadline.year))
        for pattern in patterns
        for m in re.finditer(pattern, quote)
    )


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
