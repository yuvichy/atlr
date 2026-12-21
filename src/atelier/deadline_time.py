"""The exact instant of a deadline, read from the program's own words.

A page that says "Applications are due January 10, 2027, 11:59 PM AoE" means a moment, not a
day: 23:59 at UTC-12, which is 06:59 on January 11 in US Eastern time. ``read_deadline_time``
reads the time of day and the time zone from the deadline's own sentence (or, failing that,
from another deadline sentence on the page, or a page-wide "All times are Eastern Time") and
returns an ISO-8601 instant with its UTC offset, the verbatim sentence it came from and a note
of what was assumed. Rules:

* AoE ("Anywhere on Earth") is UTC-12. UTC/GMT take an optional offset ("UTC+1", "UTC-03:30").
* ET/CT/MT/PT, their S/D forms (EST, PDT ...) and "Eastern/Central/Mountain/Pacific Time" are
  the local time of New York, Chicago, Denver and Los Angeles on that date, so the offset
  follows daylight saving time. A standard-time label on a summer date (or the reverse) is read
  as local time, with a note: pages often write "EST" all year.
* BST is London local time and CET/CEST Paris local time.
* "noon" and "12 PM" are 12:00; "12 AM" is 00:00, the very start of the date; "midnight" is
  read as the end of the date (23:59), with a note to submit a day early in case the start was
  meant; "end of day" is 23:59, but only with a stated zone.
* A time with no zone, two different times or two different zones keep the date only, with a
  note saying why. Nothing is guessed.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

DATE_ONLY = "no time of day stated; date only"
AOE = timezone(timedelta(hours=-12), "AoE")

_TIME = re.compile(
    r"(?<![\d:.])(?P<h>1[0-2]|0?[1-9])(?:[:.](?P<m>[0-5]\d)(?::(?P<s>[0-5]\d))?)?\s*"
    r"(?P<ap>[aApP])\.?\s?[mM]\b\.?"
    r"|(?<![\d:.])(?P<H>[01]?\d|2[0-3]):(?P<M>[0-5]\d)(?::(?P<S>[0-5]\d))?(?![\d:])"
    r"(?!\s*[aApP]\.?\s?[mM]\b)"
    r"|\b(?P<noon>(?i:noon|midday))\b"
    r"|\b(?P<midnight>(?i:midnight))\b"
    r"|\b(?P<eod>(?i:end\s+of\s+(?:the\s+)?(?:business\s+)?day)|EOD)\b"
)
_ZONE = re.compile(
    r"\b(?P<aoe>AoE|AOE|(?i:anywhere\s+on\s+earth))\b"
    r"|\b(?P<utc>UTC|GMT)(?:\s?(?P<sign>[+\-\u2212])\s?(?P<oh>\d{1,2})(?::?(?P<om>[0-5]\d))?)?"
    r"(?![\w+\-\u2212])"
    r"|\b(?P<us>[ECMP])(?P<sd>[SD])?T\b"
    r"|\b(?P<word>(?i:eastern|central|mountain|pacific))"
    r"(?:\s+(?P<wsd>(?i:standard|daylight)))?(?:\s+(?i:saving))?\s+(?i:time)\b"
    r"|\b(?P<bst>BST)\b|\b(?P<cet>CES?T)\b"
)
_US_ZONES = {
    "E": "America/New_York",
    "C": "America/Chicago",
    "M": "America/Denver",
    "P": "America/Los_Angeles",
}
_US_NAMES = {"E": "Eastern", "C": "Central", "M": "Mountain", "P": "Pacific"}
_DEADLINE_CUE = re.compile(
    r"\b(?:deadlines?|due|close[sd]?|closing|submit\w*|submissions?|no\s+later\s+than|received)\b",
    re.IGNORECASE,
)
_OPENING = re.compile(
    r"\b(?:opens?|opening|begins?|starts?|webinar|info(?:rmation)?\s+session|event)\b",
    re.IGNORECASE,
)
_ALL_TIMES = re.compile(
    r"\b(?:all\s+(?:times|deadlines)|times\s+(?:are|listed|shown|given)"
    r"|deadlines?\s+(?:are|is)\s+(?:at|in))\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DeadlineTime:
    """``at``: the ISO-8601 instant with offset (None: date only); ``text``: the verbatim
    sentence the time came from; ``note``: what was assumed, or why there is no instant."""

    at: str | None
    text: str | None
    note: str


@dataclass(frozen=True)
class _Clock:
    hour: int
    minute: int
    second: int
    label: str
    note: str | None = None


@dataclass(frozen=True)
class _Zone:
    key: str
    tz: tzinfo
    label: str
    dst: bool | None = None  # what the label claims: True daylight, False standard, None either


def _clock(m: re.Match[str]) -> _Clock:
    if m["noon"]:
        return _Clock(12, 0, 0, "12:00 PM")
    if m["midnight"]:
        return _Clock(23, 59, 0, "midnight", "midnight")
    if m["eod"]:
        return _Clock(23, 59, 0, "end of day", "end of day")
    if m["h"]:
        hour, minute, second = int(m["h"]), int(m["m"] or 0), int(m["s"] or 0)
        pm = m["ap"].lower() == "p"
        label = f"{hour}:{minute:02d} {'PM' if pm else 'AM'}"
        if hour == 12:
            hour = 12 if pm else 0
        elif pm:
            hour += 12
        return _Clock(hour, minute, second, label, "start" if hour == 0 and not pm else None)
    hour, minute, second = int(m["H"]), int(m["M"]), int(m["S"] or 0)
    return _Clock(hour, minute, second, f"{hour:02d}:{minute:02d}")


def _zone(m: re.Match[str]) -> _Zone:
    if m["aoe"]:
        return _Zone("aoe", AOE, "AoE (UTC-12)")
    if m["utc"]:
        if m["sign"] is None:
            return _Zone("utc", UTC, m["utc"])
        sign = -1 if m["sign"] in "-\u2212" else 1
        delta = timedelta(hours=int(m["oh"]), minutes=int(m["om"] or 0))
        return _Zone(f"utc{sign}{delta}", timezone(sign * delta), f"UTC{m['sign']}{m['oh']}")
    if m["us"] or m["word"]:
        letter = m["us"] or m["word"][0].upper()
        flag = m["sd"] or (m["wsd"] or "")[:1].upper() or None
        dst = None if flag is None else flag == "D"
        label = m["us"] and m[0] or m[0]
        return _Zone(letter, ZoneInfo(_US_ZONES[letter]), label, dst)
    if m["bst"]:
        return _Zone("london", ZoneInfo("Europe/London"), "BST")
    return _Zone("paris", ZoneInfo("Europe/Paris"), m["cet"])


def time_in_sentence(sentence: str) -> tuple[list[_Clock], list[_Zone]] | None:
    """The distinct clock times and zones ``sentence`` states (None when it states no time)."""
    zones: dict[str, _Zone] = {}
    blanked = sentence
    for m in _ZONE.finditer(sentence):
        z = _zone(m)
        zones.setdefault(z.key, z)
        # a UTC offset ("UTC-03:30") is no time of day
        blanked = blanked[: m.start()] + " " * (m.end() - m.start()) + blanked[m.end() :]
    clocks: dict[tuple[int, int, int], _Clock] = {}
    for m in _TIME.finditer(blanked):
        c = _clock(m)
        clocks.setdefault((c.hour, c.minute, c.second), c)
    if not clocks:
        return None
    return list(clocks.values()), list(zones.values())


def _pretty(day: date) -> str:
    return f"{day:%b} {day.day}"


def _build(day: date, clock: _Clock, zone: _Zone, text: str, extra: str | None) -> DeadlineTime:
    when = datetime(day.year, day.month, day.day, clock.hour, clock.minute, clock.second)
    aware = when.replace(tzinfo=zone.tz)
    notes = [f"{clock.label} {zone.label}, as stated"]
    if clock.note == "midnight":
        notes = [
            (
                f"\u201cmidnight\u201d {zone.label} read as the end of {_pretty(day)}; it could "
                "mean the start of the day, so submit a day early to be safe"
            )
        ]
    elif clock.note == "start":
        notes.append(f"12:00 AM is the very start of {_pretty(day)}")
    elif clock.note == "end of day":
        notes = [f"\u201cend of day\u201d {zone.label} read as 11:59 PM"]
    if zone.dst is not None and isinstance(zone.tz, ZoneInfo):
        actual = bool(aware.dst())
        if actual != zone.dst:
            name = _US_NAMES.get(zone.key, "")
            notes.append(
                f"{zone.label} is stated on a date when {name} time is "
                f"{'daylight' if actual else 'standard'} time; read as local {name} time"
            )
    if extra:
        notes.append(extra)
    return DeadlineTime(aware.isoformat(timespec="seconds"), text, "; ".join(notes))


def _from(day: date, sentence: str, page: Sequence[str]) -> DeadlineTime | None:
    """The reading of one sentence that states a time (None when it states none)."""
    found = time_in_sentence(sentence)
    if found is None:
        return None
    clocks, zones = found
    if len(clocks) > 1:
        return DeadlineTime(None, sentence, "several times of day stated; date only")
    if len(zones) > 1:
        return DeadlineTime(None, sentence, "several time zones stated; date only")
    clock = clocks[0]
    extra: str | None = None
    if not zones:
        page_zones = {
            z.key: (z, s)
            for s in page
            if _ALL_TIMES.search(s)
            for m in _ZONE.finditer(s)
            for z in (_zone(m),)
        }
        if len(page_zones) == 1:
            zone, where = next(iter(page_zones.values()))
            zones = [zone]
            extra = f"time zone from \u201c{where.strip()}\u201d"
    if not zones:
        return DeadlineTime(
            None, sentence, f"time {clock.label} stated with no time zone; date only"
        )
    return _build(day, clock, zones[0], sentence, extra)


def read_deadline_time(
    day: date, quote: str, page: Sequence[str] = (), *, also: Iterable[str] = ()
) -> DeadlineTime:
    """The instant of the deadline on ``day`` stated by ``quote`` (its verbatim sentence), else
    by one of ``also`` (other verbatim deadline quotes), else by the one deadline sentence of
    ``page`` (the page's sentences) that states a time. Several such sentences that disagree
    leave the date only."""
    for sentence in (quote, *also):
        found = _from(day, sentence, page)
        if found is not None:
            return found
    readings: dict[tuple[str | None, str], DeadlineTime] = {}
    for sentence in page:
        if not _DEADLINE_CUE.search(sentence) or (
            _OPENING.search(sentence) and not re.search(r"\b(?:due|deadline|close)", sentence)
        ):
            continue
        found = _from(day, sentence, page)
        if found is not None:
            readings.setdefault((found.at, found.note.split(";")[0]), found)
    if len(readings) == 1:
        return next(iter(readings.values()))
    if len(readings) > 1:
        return DeadlineTime(None, None, "several deadline times on the page; date only")
    return DeadlineTime(None, None, DATE_ONLY)


def instant_from_iso(value: object, day: date | None) -> datetime | None:
    """``value`` as an aware instant when it is an ISO-8601 string with an offset whose own wall
    date is ``day`` (the stated deadline date; None: any date); else None."""
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    if when.tzinfo is None or when.utcoffset() is None:
        return None
    if day is not None and when.date() != day:
        return None
    return when
