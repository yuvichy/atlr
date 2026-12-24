"""A local deadline calendar: an RFC 5545 feed for Apple Calendar to subscribe to.

``atelier serve`` answers ``GET /calendar.ics`` with it, and ``atelier calendar --write PATH``
writes the same text for people who would rather import the file. No account is involved: the
feed is read from ``site/data.json`` (the deadlines) and ``local/tracking.json`` (what the user
tracks), and is only served on 127.0.0.1. Marks saved under an earlier id of an item count for it
(``atelier.marks``).

One event per dated item that is

* starred or given an application status (planning, applied, ...) by the user, or
* one of the user's chosen applications (``recommend.toml``), or
* a red ("act this week") recommendation,

and never one the user marked not-for-me or done. Only real or unconfirmed deadlines count; a
rolling placeholder is not a date. Of a program with several rounds it is the next one still open.
A date the user set is an event of its own, beside the program's; so are the entries the user added
by hand. A grant that could pay the trip to a program of the user's own (``worth.grant``, DESIGN 70)
is one too (kind "grant") on the last day to apply for it, until its to-do is ticked (the mark
"grant:<item id>"). While nobody knows when the program starts there is none: a day that may come too
late is worse than no day.
Deadlines more than ``KEEP_PAST_DAYS`` days past are left out, and a feed holds at most
``MAX_EVENTS`` events (the soonest).
Email follow-ups are events too (kind "follow", summary "Follow up: <name>"): one per person
whose status is "emailed" and who is not marked not-for-me, on their own follow-up date
(``follow`` in the tracking record) or, with none, ``FOLLOW_DEFAULT_DAYS`` after the emailed
date. ``follow: "off"`` or any status past "emailed" removes it. The rule is the site's
``followInfo`` (site/app.js, "follow-ups"); the site's days-after setting is a browser
preference the server cannot see, so the default (``FOLLOW_DEFAULT``, 7) is used.
A deadline whose page states the exact time (``assessment.deadline_at``, e.g. 11:59 PM AoE)
gets a timed event at that instant (in UTC, so every calendar shows it in its own zone: AoE
23:59 on Jan 10 is 06:59 on Jan 11 in US Eastern) lasting ``TIMED_MINUTES``; every other
deadline, and every follow-up, is an all-day event on its date.
Each event has a stable UID (a hash of the item id, so a changed date updates the event), the
summary "<program> deadline", and the apply link and stage in the description. What is the user's own
(``reminders.Thing.mine``) has three display alarms, each at 9:00 here: a week before, the day before,
and on the last morning that leaves 3 hours. A recommendation has none, nor an application that is in.
"""

import hashlib
import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from atelier.kit_links import Kit
from atelier.marks import current_marks
from atelier.reminders import (
    ENTRY,
    NOTIFY_HOUR,
    Due,
    Names,
    Thing,
    day_of,
    grant_of,
    last_morning,
    things,
)

CALENDAR_PATH = "/calendar.ics"
KEEP_PAST_DAYS = 30
MAX_EVENTS = 500  # a feed holds at most this many events (the soonest deadlines)
PRODID = "-//research-atelier//deadlines//EN"
ALARM_DAYS = (7, 1, 0)  # before the last morning
TIMED_MINUTES = 15
FOLD_AT = 75  # octets per line, excluding the CRLF (RFC 5545 section 3.1)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")
_MAX_TEXT = 500
FOLLOW_DEFAULT_DAYS = 7  # site/app.js FOLLOW_DEFAULT: a week after "emailed"
_EMAIL = re.compile(
    r"[A-Za-z0-9._+-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"
)


class Event(NamedTuple):
    """One calendar event: the item, its date (with the moment ``at`` when that is stated), the stage,
    the kind: "deadline", "own" (a date the user set), "grant" (the last day to apply for one) or
    "follow", and whether it reminds the user: what is submitted does not."""

    item: dict[str, Any]
    due: date
    stage: str
    kind: str = "deadline"
    at: datetime | None = None
    alarms: bool = True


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


def _why(t: Thing) -> str | None:
    """Why the program is on the calendar (None: it is not), and the stage it is at."""
    if t.sent:
        return t.stage
    if t.item.get("application") and not t.mark.get("app"):
        return str(t.item.get("stage") or "not started")
    if t.application:
        return str(t.mark.get("app") or "working")  # "working": it has a kit
    if t.mark.get("star"):
        return "starred"
    if t.target is not None:
        return "you set a date"
    if t.item.get("rec_level") == "red":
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
        return day_of(rec["follow"])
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


def events(
    items: list[dict[str, Any]],
    state: dict[str, Any] | None,
    today: date,
    names: Names | None = None,
    kits: Iterable[Kit] = (),
) -> list[Event]:
    """Every deadline, date of the user's own and follow-up that belongs on the calendar, by date then
    id. ``names`` and ``kits``: see ``reminders.things``."""
    found: list[Event] = []
    floor = today - timedelta(days=KEEP_PAST_DAYS)
    start = datetime.combine(today, time()).astimezone()
    for t in things(items, state, start, names=names, kits=kits):
        program = t.whose or t  # a grant's event speaks of the program it is for
        stage = _why(program)
        if stage is None or t.off or t.mark.get("done"):
            continue
        item, kind = dict(program.item), "grant" if t.whose else "deadline"
        if t.date is not None and t.date.day >= floor:
            rings = t.mine and not t.sent
            found.append(Event(item, t.date.day, stage, kind, at=t.date.at, alarms=rings))
        if t.target is not None and t.target.day >= floor and not t.sent:
            found.append(Event(item, t.target.day, stage, "own"))
    marks = current_marks(items, state)
    for person in _people(items, state):
        if not isinstance(person.get("id"), str):
            continue
        follow = _follow_date(marks.get(person["id"], {}))
        if follow is not None and follow >= floor:
            found.append(Event(person, follow, "emailed", "follow", alarms=False))
    return sorted(found, key=lambda e: (e.due, e.kind, e.item["id"]))[:MAX_EVENTS]


def person_email(item: dict[str, Any]) -> str | None:
    """The person's plain email address, if the data has one."""
    email = item.get("contact_email")
    ok = isinstance(email, str) and len(email) <= 254 and _EMAIL.fullmatch(email)
    return str(email) if ok else None


def event_summary(item: dict[str, Any], kind: str = "deadline") -> str:
    """The event summary: "<program> deadline", "<program>: your date", "<program>: apply for
    <grant>", "Follow up: <name>", or the name alone of what the user added."""
    if kind == "follow":
        name = item.get("contact_name") or item.get("title") or "someone"
        return f"Follow up: {str(name)[:_MAX_TEXT]}"
    if kind == "grant":
        return f"{event_title(item)}: apply for {str(grant_of(item).get('name'))[:_MAX_TEXT]}"
    if item.get("type") == ENTRY:
        return event_title(item)
    return event_title(item) + (": your date" if kind == "own" else " deadline")


def event_title(item: dict[str, Any]) -> str:
    """The event summary, without the " deadline" suffix."""
    return str(item.get("title") or "Opportunity")[:_MAX_TEXT]


def event_link(item: dict[str, Any], kind: str = "deadline") -> str | None:
    """The apply link, else the first usable source link (a follow-up: their page; a grant: its
    own)."""
    if kind == "grant":
        return _web_url(grant_of(item).get("url"))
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
    if kind == "grant":
        grant = grant_of(item)
        doubts = "; ".join(str(d) for d in grant.get("doubts") or ())
        amount, covers = grant.get("amount"), grant.get("covers", "trip")
        what = (
            f"{amount} of the {covers}."
            if amount
            else f"a part of the {covers}; how much is not stated."
        )
        pays = f"It {'may pay' if doubts else 'pays'} {what}"
        said = (
            f"For: {event_title(item)}",
            pays,
            f"Not certain: {doubts}." if doubts else None,
            grant.get("by_why"),
            grant.get("conditions"),
        )
        return lines + [str(s)[:_MAX_TEXT] for s in said if s]
    lines.append(f"Stage: {stage[:_MAX_TEXT]}")
    if kind == "own":
        return [*lines, "The date is your own."]
    if item.get("deadline_kind") == "unconfirmed":
        lines.append("The date is not confirmed; check the official page.")
    found = item.get("assessment")
    note = found.get("deadline_note") if isinstance(found, dict) else None
    if isinstance(note, str) and note:
        lines.append(f"Deadline time: {note[:_MAX_TEXT]}")
    return lines


def alarms(ev: Event) -> list[tuple[datetime, str]]:
    """The moments when the event reminds the user, each with how far the deadline is then: 9:00 here
    on a morning a week before, the day before, and the last one that leaves 3 hours. None for what is
    not the user's own, or is submitted."""
    if not ev.alarms:
        return []
    due = Due(ev.due, ev.at)
    last, day = last_morning(due), ev.at.astimezone().date() if ev.at else ev.due
    out = []
    for lead in ALARM_DAYS:
        morning = last - timedelta(days=lead)
        left = (day - morning).days
        words = {0: "today", 1: "tomorrow"}.get(left, f"in {left} days")
        out.append((datetime.combine(morning, time(NOTIFY_HOUR)).astimezone(), words))
    return out


def _trigger(ev: Event, moment: datetime) -> str:
    """A moment for an event with a time; for an all-day one how far from its day's start, so that it
    is 9:00 wherever the Mac is."""
    if ev.at is not None:
        return f"TRIGGER;VALUE=DATE-TIME:{moment.astimezone(UTC):%Y%m%dT%H%M%S}Z"
    hours = (moment.date() - ev.due).days * 24 + NOTIFY_HOUR
    days, rest = divmod(abs(hours), 24)
    return f"TRIGGER:{'-' if hours < 0 else ''}P{f'{days}D' if days else ''}T{rest}H"


def _event(ev: Event, stamp: str) -> list[str]:
    item, due, stage = ev.item, ev.due, ev.stage
    summary = event_summary(item, ev.kind)
    link = event_link(item, ev.kind)
    lines = description_lines(item, stage, link, ev.kind)
    if ev.at is not None:
        start = ev.at.astimezone(UTC)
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
        f"SUMMARY:{escape_text(summary)}",
        f"DESCRIPTION:{escape_text(chr(10).join(lines))}",
        "TRANSP:TRANSPARENT",
    ]
    if link:
        out.append(f"URL:{link}")
    due_words = ", due" if ev.kind == "grant" else ""  # "apply for <grant>, due in 7 days"
    for moment, words in alarms(ev):
        out += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{escape_text(f'{summary}{due_words} {words}')}",
            _trigger(ev, moment),
            "END:VALARM",
        ]
    out.append("END:VEVENT")
    return out


def build_calendar(
    items: list[dict[str, Any]],
    state: dict[str, Any] | None,
    *,
    now: datetime,
    names: Names | None = None,
    kits: Iterable[Kit] = (),
) -> tuple[str, int]:
    """(the feed text with CRLF line ends, number of events); ``now`` is timezone-aware."""
    chosen = events(items, state, now.astimezone().date(), names, kits)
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
