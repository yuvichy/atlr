"""Guard AI-extracted deadlines: keep `real` only when the quote is on the page."""

import calendar
import re
from dataclasses import replace
from datetime import date

from atelier.models import DeadlineKind, Opportunity


def _normalize(text: str) -> str:
    """Collapse all whitespace runs (incl. NBSP, newlines) and casefold."""
    return " ".join(text.split()).casefold()


def _quote_mentions_date(quote: str, deadline: date) -> bool:
    """True if the (normalized) quote has the day number or the month name/abbreviation."""
    day = re.compile(rf"(?<!\d)0?{deadline.day}(?:st|nd|rd|th)?(?!\d)")
    if day.search(quote):
        return True
    full = calendar.month_name[deadline.month].casefold()
    abbr = calendar.month_abbr[deadline.month].casefold()
    month = re.compile(
        rf"\b(?:{full}|{abbr}|sept)\b" if deadline.month == 9 else rf"\b(?:{full}|{abbr})\b"
    )
    return month.search(quote) is not None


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
