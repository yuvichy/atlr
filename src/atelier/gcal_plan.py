"""A change set for syncing the deadline calendar into Google Calendar.

atlr cannot call Google. Claude can, through the claude.ai Google Calendar connector, so atlr
produces a precise, idempotent plan and Claude applies it:

1. ``atelier calendar --gcal-plan`` prints ``{"calendar", "create", "update", "delete"}`` as JSON.
2. Claude creates, updates and deletes events with the connector.
3. Claude writes ``applied.json`` and runs ``atelier calendar --gcal-record applied.json``.

The events are exactly the ones in the .ics feed (``calendar_feed.events``), with the same
title, link and stage, and nothing more: a timed deadline (``dateTime`` in UTC) when the page
states its exact time, else an all-day event (follow-ups are always all-day). Each has a stable
key, ``atlr-`` plus a hash of the item id and the kind ("deadline", "own", "follow" or "grant"); it
is stored in
the Google event's
``extendedProperties.private.atlrKey`` so a later sync finds the event again. The date is not
in the key: a moved deadline updates the event. Follow-up reminders for people you have emailed
are events of kind "follow" (summary "Follow up: <name>").

``local/gcal-sync.json`` is the ledger of what was last pushed: key -> google event id and a
hash of the event body. A key missing from the ledger is created, a changed hash updated, and a
ledger key no longer wanted deleted.

Applied file::

    {"applied": [{"key": "atlr-...", "google_event_id": "...", "hash": "<from the plan>"}],
     "deleted": ["atlr-..."]}
"""

import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from atelier.calendar_feed import (
    TIMED_MINUTES,
    Event,
    alarms,
    description_lines,
    event_link,
    event_summary,
    events,
)
from atelier.kit_links import Kit
from atelier.reminders import Names
from atelier.state import atomic_write_json

CALENDAR_NAME = "atlr"
LEDGER_VERSION = 1
TIME_ZONE = "America/Chicago"  # all-day events carry no time; the zone is stated for clarity


def event_key(item_id: str, kind: str = "deadline") -> str:
    """The stable key of an item's event; it survives a change of date."""
    digest = hashlib.sha256(f"{item_id}|{kind}".encode()).hexdigest()
    return f"atlr-{digest[:20]}"


def _body(ev: Event, key: str) -> dict[str, Any]:
    item, due = ev.item, ev.due
    start_of = ev.at or datetime.combine(due, time()).astimezone()
    # Google takes minutes before the start, so none on the morning of an all-day event itself
    early = (round((start_of - moment).total_seconds() / 60) for moment, _ in alarms(ev))
    popups = [{"method": "popup", "minutes": m} for m in early if m >= 0]
    lines = description_lines(item, ev.stage, event_link(item, ev.kind), ev.kind)
    if ev.at is not None:  # the exact moment, in UTC: Google shows it in the user's zone
        start = ev.at.astimezone(UTC)
        end = start + timedelta(minutes=TIMED_MINUTES)
        when = {
            "start": {"dateTime": start.isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": end.isoformat(), "timeZone": "UTC"},
        }
    else:
        when = {
            "start": {"date": due.isoformat(), "timeZone": TIME_ZONE},
            "end": {"date": (due + timedelta(days=1)).isoformat(), "timeZone": TIME_ZONE},
        }
    return {
        "summary": event_summary(item, ev.kind),
        "description": "\n".join(lines),
        **when,
        "transparency": "transparent",
        "reminders": {"useDefault": False, "overrides": popups},
        "extendedProperties": {"private": {"atlrKey": key}},
    }


def _hash(body: dict[str, Any]) -> str:
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def read_ledger(path: Path) -> dict[str, dict[str, str]]:
    """key -> {google_event_id, hash}; none yet is empty. ValueError for a damaged file."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("events") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        raise ValueError(f"{path} is not a sync ledger")  # noqa: TRY004
    return entries


def build_plan(
    items: list[dict[str, Any]],
    state: dict[str, Any] | None,
    ledger: dict[str, dict[str, str]],
    today: date,
    names: Names | None = None,
    kits: Iterable[Kit] = (),
) -> dict[str, Any]:
    """The create/update/delete lists that bring Google Calendar in line with the feed."""
    create: list[dict[str, Any]] = []
    update: list[dict[str, Any]] = []
    wanted: set[str] = set()
    for ev in events(items, state, today, names, kits):
        key = event_key(ev.item["id"], ev.kind)
        body = _body(ev, key)
        entry: dict[str, Any] = {"key": key, "hash": _hash(body), "event": body}
        wanted.add(key)
        known = ledger.get(key)
        if known is None:
            create.append(entry)
        elif known.get("hash") != entry["hash"]:
            update.append({**entry, "google_event_id": known.get("google_event_id")})
    delete = [
        {"key": key, "google_event_id": ledger[key].get("google_event_id")}
        for key in sorted(set(ledger) - wanted)
    ]
    return {"calendar": CALENDAR_NAME, "create": create, "update": update, "delete": delete}


def record_applied(path: Path, applied_file: Path) -> tuple[int, int]:
    """Fold an applied file into the ledger; (events recorded, events removed).
    ValueError for a malformed file, OSError when a file cannot be read or written."""
    data = json.loads(applied_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the applied file is not an object")  # noqa: TRY004
    done = data.get("applied", [])
    gone = data.get("deleted", [])
    if not isinstance(done, list) or not isinstance(gone, list):
        raise ValueError("'applied' and 'deleted' must be lists")  # noqa: TRY004
    ledger = read_ledger(path)
    for entry in done:
        if not (
            isinstance(entry, dict)
            and all(
                isinstance(entry.get(f), str) and entry[f]
                for f in ("key", "google_event_id", "hash")
            )
        ):
            raise ValueError("each applied entry needs key, google_event_id and hash")
    if not all(isinstance(k, str) for k in gone):
        raise ValueError("'deleted' must be a list of keys")
    for entry in done:
        ledger[entry["key"]] = {"google_event_id": entry["google_event_id"], "hash": entry["hash"]}
    for key in gone:
        ledger.pop(key, None)
    atomic_write_json(path, {"version": LEDGER_VERSION, "events": ledger})
    return len(done), len(gone)
