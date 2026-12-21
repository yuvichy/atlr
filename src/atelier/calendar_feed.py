"""A local deadline calendar: an RFC 5545 feed for Apple Calendar to subscribe to.

``atelier serve`` answers ``GET /calendar.ics`` with it, and ``atelier calendar --write PATH``
writes the same text for people who would rather import the file. No account is involved: the
feed is read from ``site/data.json`` (the deadlines) and ``local/tracking.json`` (what the user
tracks), and is only served on 127.0.0.1.

One all-day event per dated item that is

* starred or given an application status (planning, applied, ...) by the user, or
* one of the user's chosen applications (``recommend.toml``), or
* a red ("act this week") recommendation,

and never one the user marked not-for-me. Only real or unconfirmed deadlines count; a rolling
placeholder is not a date. Deadlines more than ``KEEP_PAST_DAYS`` days past are left out, and a
feed holds at most ``MAX_EVENTS`` events (the soonest).
Each event has a stable UID (a hash of the item id, so a changed date updates the event), the
summary "<program> deadline", the apply link and stage in the description, and two display
alarms, 7 days and 1 day before.
"""

import hashlib
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

CALENDAR_PATH = "/calendar.ics"
KEEP_PAST_DAYS = 30
MAX_EVENTS = 500  # a feed holds at most this many events (the soonest deadlines)
PRODID = "-//research-atelier//deadlines//EN"
ALARM_DAYS = (7, 1)
FOLD_AT = 75  # octets per line, excluding the CRLF (RFC 5545 section 3.1)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")
_DATED = ("real", "unconfirmed")
_MAX_TEXT = 500


def escape_text(text: str) -> str:
    """An RFC 5545 TEXT value: backslash, semicolon and comma escaped, line breaks as ``\\n``,
    other control characters dropped."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(_CONTROL.sub(" ", part) for part in text.split("\n"))
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return text.replace("\n", "\\n")


def fold(line: str) -> str:
    """``line`` folded so that no physical line has more than 75 octets, never inside a
    UTF-8 character; continuation lines start with one space (which counts toward the 75)."""
    out: list[str] = []
    current = ""
    size = 0
    for ch in line:
        width = len(ch.encode("utf-8"))
        if size + width > FOLD_AT:
            out.append(current)
            current, size = " ", 1
        current += ch
        size += width
    out.append(current)
    return "\r\n".join(out)


def _uid(item_id: str) -> str:
    return hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:32] + "@research-atelier.local"


def _web_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    parts = urlsplit(url)
    ok = (
        parts.scheme in ("http", "https")
        and parts.netloc
        and not re.search(r"[\s\x00-\x1f\x7f]", url)
    )
    return url if ok else None


def _day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _record(state: dict[str, Any] | None, item: dict[str, Any]) -> dict[str, Any]:
    items = (state or {}).get("items", {})
    ids = [item.get("id"), *item.get("former_ids", []), *item.get("merged_ids", [])]
    for key in ids:
        if isinstance(key, str) and isinstance(items.get(key), dict):
            rec: dict[str, Any] = items[key]
            return rec
    return {}


def _why(item: dict[str, Any], rec: dict[str, Any]) -> str | None:
    """Why the item is on the calendar (None: it is not), and the stage it is at."""
    if rec.get("nfm"):
        return None
    if rec.get("app"):
        return str(rec["app"])
    if item.get("application"):
        return str(item.get("stage") or "not started")
    if rec.get("star"):
        return "starred"
    if item.get("rec_level") == "red":
        return "recommended, closing soon"
    return None


def events(
    items: list[dict[str, Any]], state: dict[str, Any] | None, today: date
) -> list[tuple[dict[str, Any], date, str]]:
    """(item, deadline, stage) for every item that belongs on the calendar, by date then id."""
    found: list[tuple[dict[str, Any], date, str]] = []
    for item in items:
        due = _day(item.get("deadline"))
        if due is None or item.get("deadline_kind") not in _DATED:
            continue
        if due < today - timedelta(days=KEEP_PAST_DAYS) or not isinstance(item.get("id"), str):
            continue
        stage = _why(item, _record(state, item))
        if stage is not None:
            found.append((item, due, stage))
    return sorted(found, key=lambda e: (e[1], e[0]["id"]))[:MAX_EVENTS]


def event_title(item: dict[str, Any]) -> str:
    """The event summary, without the " deadline" suffix."""
    return str(item.get("title") or "Opportunity")[:_MAX_TEXT]


def event_link(item: dict[str, Any]) -> str | None:
    """The apply link, else the first usable source link."""
    link = _web_url(item.get("apply_url"))
    if link is None:
        urls = item.get("source_urls") or []
        link = next((u for u in map(_web_url, urls) if u), None)
    return link


def description_lines(item: dict[str, Any], stage: str, link: str | None) -> list[str]:
    """The lines of the event description (shared by the .ics feed and the Google plan)."""
    lines = []
    if link:
        lines.append(f"Apply: {link}")
    lines.append(f"Stage: {stage[:_MAX_TEXT]}")
    if item.get("deadline_kind") == "unconfirmed":
        lines.append("The date is not confirmed; check the official page.")
    return lines


def _event(item: dict[str, Any], due: date, stage: str, stamp: str) -> list[str]:
    title = event_title(item)
    link = event_link(item)
    lines = description_lines(item, stage, link)
    out = [
        "BEGIN:VEVENT",
        f"UID:{_uid(item['id'])}",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{due:%Y%m%d}",
        f"DTEND;VALUE=DATE:{due + timedelta(days=1):%Y%m%d}",
        f"SUMMARY:{escape_text(title + ' deadline')}",
        f"DESCRIPTION:{escape_text(chr(10).join(lines))}",
        "TRANSP:TRANSPARENT",
    ]
    if link:
        out.append(f"URL:{link}")
    for days in ALARM_DAYS:
        out += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{escape_text(title + f' deadline in {days} day' + ('s' if days > 1 else ''))}",
            f"TRIGGER:-P{days}D",
            "END:VALARM",
        ]
    out.append("END:VEVENT")
    return out


def build_calendar(
    items: list[dict[str, Any]], state: dict[str, Any] | None, *, now: datetime
) -> tuple[str, int]:
    """(the feed text with CRLF line ends, number of events); ``now`` is timezone-aware."""
    chosen = events(items, state, now.astimezone().date())
    stamp = f"{now.astimezone(UTC):%Y%m%dT%H%M%S}Z"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:atlr deadlines",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
        "X-PUBLISHED-TTL:PT6H",
    ]
    for item, due, stage in chosen:
        lines += _event(item, due, stage, stamp)
    lines.append("END:VCALENDAR")
    return "".join(fold(line) + "\r\n" for line in lines), len(chosen)
