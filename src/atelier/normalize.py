"""Merge duplicates, apply placeholder deadlines, and compute status."""

from dataclasses import replace
from datetime import date, timedelta

from atelier.models import DeadlineKind, Opportunity, Status

PLACEHOLDER_DAYS = 14


def _merge_pair(base: Opportunity, dup: Opportunity) -> Opportunity:
    urls = tuple(dict.fromkeys((*base.source_urls, *dup.source_urls)))
    deadline, kind = base.deadline, base.deadline_kind
    if deadline is None and dup.deadline is not None:
        deadline, kind = dup.deadline, dup.deadline_kind
    status = Status.DISMISSED if Status.DISMISSED in (base.status, dup.status) else base.status
    return replace(
        base,
        source_urls=urls,
        deadline=deadline,
        deadline_kind=kind,
        first_seen=min(base.first_seen, dup.first_seen),
        last_checked=max(base.last_checked, dup.last_checked),
        score=max(base.score, dup.score),
        status=status,
    )


def merge_duplicates(items: list[Opportunity]) -> list[Opportunity]:
    """Merge items sharing an id, preserving first-occurrence order."""
    merged: dict[str, Opportunity] = {}
    for item in items:
        existing = merged.get(item.id)
        merged[item.id] = item if existing is None else _merge_pair(existing, item)
    return list(merged.values())


def apply_placeholders(items: list[Opportunity], today: date) -> list[Opportunity]:
    """Give undated items a rolling placeholder deadline of today + 14 days."""
    out: list[Opportunity] = []
    for item in items:
        is_undated = item.deadline_kind == DeadlineKind.NONE and item.deadline is None
        if is_undated or item.deadline_kind == DeadlineKind.PLACEHOLDER:
            item = replace(
                item,
                deadline=today + timedelta(days=PLACEHOLDER_DAYS),
                deadline_kind=DeadlineKind.PLACEHOLDER,
            )
        out.append(item)
    return out


def _status_for(item: Opportunity, today: date) -> Status:
    if item.status == Status.DISMISSED:
        return Status.DISMISSED
    if item.deadline_kind == DeadlineKind.PLACEHOLDER:
        return Status.ACTIVE
    if item.deadline is not None and item.deadline < today:
        return Status.PAST
    return Status.ACTIVE


def apply_status(items: list[Opportunity], today: date) -> list[Opportunity]:
    """Recompute status: past only for dated, non-placeholder, elapsed items."""
    return [replace(item, status=_status_for(item, today)) for item in items]
