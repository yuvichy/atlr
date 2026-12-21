"""A local deadline calendar: an RFC 5545 feed for Apple Calendar to subscribe to.

``atelier serve`` answers ``GET /calendar.ics`` with it, and ``atelier calendar --write PATH``
writes the same text for people who would rather import the file. No account is involved: the
feed is read from ``site/data.json`` (the deadlines) and ``local/tracking.json`` (what the user
tracks), and is only served on 127.0.0.1.

One event per dated item that is

* starred or given an application status (planning, applied, ...) by the user, or
* one of the user's chosen applications (``recommend.toml``), or
* a red ("act this week") recommendation,

and never one the user marked not-for-me. Only real or unconfirmed deadlines count; a rolling
placeholder is not a date. Deadlines more than ``KEEP_PAST_DAYS`` days past are left out, and a
feed holds at most ``MAX_EVENTS`` events (the soonest).
Email follow-ups are events too (kind "follow", summary "Follow up: <name>"): one per person
whose status is "emailed" and who is not marked not-for-me, on their own follow-up date
(``follow`` in the tracking record) or, with none, ``FOLLOW_DEFAULT_DAYS`` after the emailed
date. ``follow: "off"`` or any status past "emailed" removes it. The rule is the site's
``followInfo`` (site/app.js, "follow-ups"); the site's days-after setting is a browser
preference the server cannot see, so the default (``FOLLOW_DEFAULT``, 7) is used.
A deadline whose page states the exact time (``assessment.deadline_at``, e.g. 11:59 PM AoE)
gets a timed event at that instant (in UTC, so every calendar shows it in its own zone: AoE
23:59 on Jan 10 is 06:59 on Jan 11 in US Eastern) lasting ``TIMED_MINUTES``, with a third alarm
``TIMED_ALARM_HOURS`` hours before; every other deadline, and every follow-up, is an all-day
event on its date.
Each event has a stable UID (a hash of the item id, so a changed date updates the event), the
summary "<program> deadline", the apply link and stage in the description, and two display
alarms, 7 days and 1 day before.
"""

import hashlib
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from atelier.deadline_time import instant_from_iso

CALENDAR_PATH = "/calendar.ics"
KEEP_PAST_DAYS = 30
MAX_EVENTS = 500  # a feed holds at most this many events (the soonest deadlines)
PRODID = "-//research-atelier//deadlines//EN"
ALARM_DAYS = (7, 1)
TIMED_MINUTES = 15
TIMED_ALARM_HOURS = 3
FOLD_AT = 75  # octets per line, excluding the CRLF (RFC 5545 section 3.1)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")
_DATED = ("real", "unconfirmed")
_MAX_TEXT = 500
FOLLOW_DEFAULT_DAYS = 7  # site/app.js FOLLOW_DEFAULT: a week after "emailed"
_EMAIL = re.compile(
    r"[A-Za-z0-9._+-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"
)


class Event(NamedTuple):
    """One calendar event: the item, its date, the stage, and the kind ("deadline" or "follow")."""

    item: dict[str, Any]
    due: date
    stage: str
    kind: str = "deadline"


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


def deadline_instant(item: dict[str, Any], due: date) -> datetime | None:
    """The exact deadline instant of ``item`` (``assessment.deadline_at``) when it is an aware
    ISO-8601 instant whose own date is the item's deadline ``due``; else None (all-day)."""
    found = item.get("assessment")
    value = found.get("deadline_at") if isinstance(found, dict) else None
    return instant_from_iso(value, due)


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


def _sent_day(value: object) -> date | None:
    """The local calendar day of an emailed timestamp (the site's ``localDay``)."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment.astimezone().date() if moment.tzinfo else moment.date()


def _follow_date(rec: dict[str, Any]) -> date | None:
    """When to follow up (the site's ``followInfo``): None for no reminder."""
    if rec.get("level") != "emailed" or rec.get("nfm") or rec.get("follow") == "off":
        return None
    if rec.get("follow"):
        return _day(rec["follow"])
    dates = rec.get("dates")
    sent = _sent_day(dates.get("emailed")) if isinstance(dates, dict) else None
    return sent + timedelta(days=FOLLOW_DEFAULT_DAYS) if sent else None


def _people(items: list[dict[str, Any]], state: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The people you can email: faculty items, then the ones you added by hand."""
    people = [i for i in items if i.get("type") == "lab"]
    for m in (state or {}).get("manual", []):
        if isinstance(m, dict) and m.get("kind") == "person":
            people.append({"id": m.get("id"), "title": m.get("title"), "contact_url": m.get("url")})
    return people


def events(items: list[dict[str, Any]], state: dict[str, Any] | None, today: date) -> list[Event]:
    """Every deadline and follow-up that belongs on the calendar, by date then id."""
    found: list[Event] = []
    floor = today - timedelta(days=KEEP_PAST_DAYS)
    for item in items:
        due = _day(item.get("deadline"))
        if due is None or item.get("deadline_kind") not in _DATED:
            continue
        if due < floor or not isinstance(item.get("id"), str):
            continue
        stage = _why(item, _record(state, item))
        if stage is not None:
            found.append(Event(item, due, stage))
    for person in _people(items, state):
        if not isinstance(person.get("id"), str):
            continue
        follow = _follow_date(_record(state, person))
        if follow is not None and follow >= floor:
            found.append(Event(person, follow, "emailed", "follow"))
    return sorted(found, key=lambda e: (e.due, e.kind, e.item["id"]))[:MAX_EVENTS]


def person_email(item: dict[str, Any]) -> str | None:
    """The person's plain email address, if the data has one."""
    email = item.get("contact_email")
    ok = isinstance(email, str) and len(email) <= 254 and _EMAIL.fullmatch(email)
    return str(email) if ok else None


def event_summary(item: dict[str, Any], kind: str = "deadline") -> str:
    """The event summary: "<program> deadline" or "Follow up: <name>"."""
    if kind == "follow":
        name = item.get("contact_name") or item.get("title") or "someone"
        return f"Follow up: {str(name)[:_MAX_TEXT]}"
    return f"{event_title(item)} deadline"


def event_title(item: dict[str, Any]) -> str:
    """The event summary, without the " deadline" suffix."""
    return str(item.get("title") or "Opportunity")[:_MAX_TEXT]


def event_link(item: dict[str, Any], kind: str = "deadline") -> str | None:
    """The apply link, else the first usable source link (a follow-up: their page)."""
    if kind == "follow":
        return _web_url(item.get("contact_url"))
    link = _web_url(item.get("apply_url"))
    if link is None:
        urls = item.get("source_urls") or []
        link = next((u for u in map(_web_url, urls) if u), None)
    return link


def description_lines(
    item: dict[str, Any], stage: str, link: str | None, kind: str = "deadline"
) -> list[str]:
    """The lines of the event description (shared by the .ics feed and the Google plan)."""
    lines = []
    if kind == "follow":
        email = person_email(item)
        if email:
            lines.append(f"Email: {email}")
        if link:
            lines.append(f"Page: {link}")
        lines.append(f"Status: {stage[:_MAX_TEXT]}")
        return lines
    if link:
        lines.append(f"Apply: {link}")
    lines.append(f"Stage: {stage[:_MAX_TEXT]}")
    if item.get("deadline_kind") == "unconfirmed":
        lines.append("The date is not confirmed; check the official page.")
    found = item.get("assessment")
    note = found.get("deadline_note") if isinstance(found, dict) else None
    if isinstance(note, str) and note:
        lines.append(f"Deadline time: {note[:_MAX_TEXT]}")
    return lines


def _event(ev: Event, stamp: str) -> list[str]:
    item, due, stage = ev.item, ev.due, ev.stage
    title = event_title(item)
    link = event_link(item, ev.kind)
    lines = description_lines(item, stage, link, ev.kind)
    instant = deadline_instant(item, due) if ev.kind == "deadline" else None
    if instant is not None:
        start = instant.astimezone(UTC)
        end = start + timedelta(minutes=TIMED_MINUTES)
        when = [f"DTSTART:{start:%Y%m%dT%H%M%S}Z", f"DTEND:{end:%Y%m%dT%H%M%S}Z"]
    else:
        when = [
            f"DTSTART;VALUE=DATE:{due:%Y%m%d}",
            f"DTEND;VALUE=DATE:{due + timedelta(days=1):%Y%m%d}",
        ]
    out = [
        "BEGIN:VEVENT",
        f"UID:{_uid(item['id'] if ev.kind == 'deadline' else item['id'] + '|' + ev.kind)}",
        f"DTSTAMP:{stamp}",
        *when,
        f"SUMMARY:{escape_text(event_summary(item, ev.kind))}",
        f"DESCRIPTION:{escape_text(chr(10).join(lines))}",
        "TRANSP:TRANSPARENT",
    ]
    if link:
        out.append(f"URL:{link}")
    for days in ALARM_DAYS if ev.kind == "deadline" else ():
        out += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{escape_text(title + f' deadline in {days} day' + ('s' if days > 1 else ''))}",
            f"TRIGGER:-P{days}D",
            "END:VALARM",
        ]
    if instant is not None:
        out += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{escape_text(title + f' deadline in {TIMED_ALARM_HOURS} hours')}",
            f"TRIGGER:-PT{TIMED_ALARM_HOURS}H",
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
    for ev in chosen:
        lines += _event(ev, stamp)
    lines.append("END:VCALENDAR")
    return "".join(fold(line) + "\r\n" for line in lines), len(chosen)
