"""AISafety.com Data API collector (https://aisafety.com/developers; CC-BY 4.0, attribution
"AISafety.com"). Public, keyless JSON; robots.txt allows ``/api/v1`` (checked 2026-12-19).

Four feeds, each its own source so one failing never drops the others' items:

* ``training``: fellowships, bootcamps and courses (all records);
* ``events``: conferences, hackathons, workshops (all records);
* ``funding``: funds open to individuals (invite-only funds and funds only for organisations
  are left out: the user cannot apply to them);
* ``jobs``: internships only (the feed is mostly full-time roles for experienced people).

Every record becomes an item in category ``ai_safety`` with ``verified = "unverified"`` (an
aggregator, not the official page) and any date as unconfirmed. Copies of catalogued programs
are folded into their catalogue entries by ``atelier.dedupe``; ids are the feed's record ids,
so a renamed record keeps its tracking.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from atelier.models import (
    Coverage,
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    make_id,
    make_opportunity,
)

API = "https://aisafety.com/api/v1"
ATTRIBUTION = "Data from AISafety.com (CC-BY 4.0)"
CATEGORY = "ai_safety"
UNVERIFIED = "unverified"

_TRAINING_TYPES = {
    "Fellowship": "fellowship",
    "Bootcamp": "bootcamp",
    "Course": "course",
    "Immersive workshop": "bootcamp",
}
_EVENT_TYPES = {
    "Conference": "conference_travel",
    "Hackathon": "hackathon",
    "Competition": "competition",
}
_PAID_STIPENDS = {"Stipend included": True, "Expenses covered": True, "No stipend": False}

Mapper = Callable[[dict[str, Any], date], Opportunity | None]


@dataclass(frozen=True)
class Feed:
    endpoint: str
    mapper: Mapper

    @property
    def url(self) -> str:
        return f"{API}/{self.endpoint}"

    @property
    def source(self) -> str:
        return f"AISafety.com {self.endpoint}"


def _date(value: object) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    return date.fromisoformat(value[:10])


def _url(value: object) -> str | None:
    if isinstance(value, str) and urlsplit(value).scheme in ("http", "https"):
        return value
    return None


def _first(value: object) -> str:
    return _text(value[0]) if isinstance(value, list) and value else ""


def _text(value: object) -> str:
    """A feed field as trimmed text; anything not a string is empty, so a feed change never
    saves a dict or a number where the state expects text (it would set the state aside)."""
    return value.strip() if isinstance(value, str) else ""


def _texts(value: object) -> list[str]:
    return [t for t in map(_text, value) if t] if isinstance(value, list) else []


def _base(
    rec: dict[str, Any],
    today: date,
    source: str,
    *,
    type: OppType,
    deadline: date | None,
    opp_type: str,
    open_status: str,
) -> Opportunity:
    item = make_opportunity(
        type=type,
        title=str(rec["name"]).strip(),
        today=today,
        id=make_id(f"aisafety {rec['id']}"),
        source_urls=(str(rec["url"]),),
        deadline=deadline,
        deadline_kind=DeadlineKind.UNCONFIRMED if deadline else DeadlineKind.NONE,
        fields=("AI safety",),
        sources=(source,),
    )
    return replace(
        item,
        category=CATEGORY,
        description=_text(rec.get("description")) or None,
        first_year="unclear",
        verified=UNVERIFIED,
        open_status=open_status,
        opp_type=opp_type,
    )


def _status(rec: dict[str, Any], closed: str = "next_year") -> str:
    if rec.get("notYetOpen"):
        return "upcoming"
    return {"Open": "open", "Closed": closed}.get(_text(rec.get("applicationStatus")), "unknown")


def _training(rec: dict[str, Any], today: date) -> Opportunity | None:
    item = _base(
        rec,
        today,
        "AISafety.com training",
        type=OppType.POSITION,
        deadline=_date(rec.get("applicationsClose")),
        opp_type=_TRAINING_TYPES.get(_first(rec.get("type")), "other"),
        open_status=_status(rec),
    )
    parts = [
        f"Entry bar: {_text(rec.get('entryBar')) or 'not stated'}",
        _text(rec.get("mode")),
        _text(rec.get("timeCommitment")),
        _text(rec.get("location")),
    ]
    length = _text(rec.get("typicalLength"))
    cadence = None
    if rec.get("recurring"):
        cadence = f"recurring (typically {length})" if length else "recurring"
    return replace(
        item,
        paid=_PAID_STIPENDS.get(_text(rec.get("stipend"))),
        eligibility="; ".join(p for p in parts if p),
        cadence=cadence,
    )


def _event(rec: dict[str, Any], today: date) -> Opportunity | None:
    closes = _date(rec.get("applicationsClose"))
    item = _base(
        rec,
        today,
        "AISafety.com events",
        # an application or registration date is a deadline; else the event's own date
        type=OppType.POSITION if closes else OppType.EVENT,
        deadline=closes or _date(rec.get("startDate")),
        opp_type=_EVENT_TYPES.get(_first(rec.get("type")), "other"),
        open_status=_status(rec, closed="closed"),
    )
    where = ", ".join(p for p in (_text(rec.get("mode")), _text(rec.get("location"))) if p)
    host = _text(rec.get("host")) or None
    return replace(item, organisation=host, eligibility=where or None)


def _funding(rec: dict[str, Any], today: date) -> Opportunity | None:
    status = _text(rec.get("applicationStatus"))
    who = _texts(rec.get("whoCanApply"))
    if status.startswith("Invite") or "Individuals" not in who:
        return None
    accepting = _text(rec.get("acceptingApplications"))
    if status == "Applications open":
        open_status = "rolling" if "rolling" in accepting.lower() else "open"
    else:
        open_status = "closed"
    item = _base(
        rec,
        today,
        "AISafety.com funding",
        type=OppType.FUNDING,
        deadline=_date(rec.get("deadline")),
        opp_type="grant",
        open_status=open_status,
    )
    size = _text(rec.get("grantSize"))
    eligibility = f"Who can apply: {', '.join(who)}" + (f"; grants {size}" if size else "")
    return replace(item, paid=True, eligibility=eligibility, cadence=accepting or None)


def _job(rec: dict[str, Any], today: date) -> Opportunity | None:
    if "Internship" not in _text(rec.get("roleType")):
        return None
    item = _base(
        rec,
        today,
        "AISafety.com jobs",
        type=OppType.POSITION,
        deadline=None,
        opp_type="internship",
        open_status="open",
    )
    return replace(
        item,
        organisation=_text(rec.get("organization")) or None,
        description=_text(rec.get("summary")) or item.description,
        eligibility=f"{_text(rec.get('minimumExperience'))}; {_text(rec.get('location'))}".strip(
            "; "
        ),
        paid=True if rec.get("salary") else None,
    )


FEEDS = (
    Feed("training", _training),
    Feed("events", _event),
    Feed("funding", _funding),
    Feed("jobs", _job),
)


def parse_feed(feed: Feed, text: str, today: date) -> list[Opportunity]:
    """The items of one feed's JSON; raises SourceFailure when it is not the expected shape."""
    try:
        raw = json.loads(text)
        records = raw["data"]
        if not isinstance(records, list):
            raise TypeError("data is not a list")
        usable = [r for r in map(_record, records) if _url(r.get("url"))]
        found = [feed.mapper(r, today) for r in usable]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceFailure(f"{feed.source}: unexpected feed shape: {exc}") from exc
    return [i for i in found if i is not None]


def _record(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or "id" not in raw:
        raise TypeError("a record needs an id and a name")
    return raw


def collect_aisafety(
    fetch: Callable[[str, str], str], today: date
) -> tuple[list[Opportunity], list[str], list[Coverage]]:
    """Every feed through ``fetch(source name, url)`` (the polite fetcher): the items, the
    feeds that failed, and a coverage row per feed (with the CC-BY attribution)."""
    items: list[Opportunity] = []
    failed: list[str] = []
    coverage: list[Coverage] = []
    for feed in FEEDS:
        try:
            found = parse_feed(feed, fetch(feed.source, feed.url), today)
        except SourceFailure as exc:
            failed.append(feed.source)
            coverage.append(Coverage(feed.source, feed.url, "failed", 0, f"{exc}. {ATTRIBUTION}"))
            continue
        items += found
        coverage.append(Coverage(feed.source, feed.url, "ok", len(found), ATTRIBUTION))
    return items, failed, coverage
