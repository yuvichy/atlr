"""Core data models for the atelier pipeline."""

import hashlib
from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class DeadlineKind(StrEnum):
    REAL = "real"
    PLACEHOLDER = "placeholder"
    UNCONFIRMED = "unconfirmed"
    NONE = "none"


class OppType(StrEnum):
    LAB = "lab"
    POSITION = "position"
    FUNDING = "funding"
    EVENT = "event"


class Status(StrEnum):
    ACTIVE = "active"
    PAST = "past"
    DISMISSED = "dismissed"


class SourceFailure(Exception):
    """Raised when a data source cannot be fetched or parsed."""


@dataclass(frozen=True)
class Opportunity:
    id: str
    type: OppType
    title: str
    source_urls: tuple[str, ...]
    deadline: date | None
    deadline_kind: DeadlineKind
    evidence_quote: str | None
    fields: tuple[str, ...]
    restrictions: tuple[str, ...]
    paid: bool | None
    score: float
    maybe: bool
    status: Status
    first_seen: date
    last_checked: date
    needs_login: bool
    new: bool
    contact_name: str | None
    contact_url: str | None
    contact_email: str | None
    recent_works: tuple[str, ...]
    why_match: str


def make_id(title: str, type: OppType) -> str:
    """Deterministic, case- and whitespace-insensitive id from title and type."""
    key = f"{type.value}:{' '.join(title.lower().split())}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]
