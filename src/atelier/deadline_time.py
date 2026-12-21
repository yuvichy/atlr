"""The exact instant of a deadline, read from the program's own words.

A page that says "Applications are due January 10, 2027, 11:59 PM AoE" means a moment, not a
day: 23:59 at UTC-12, which is 06:59 on January 11 in US Eastern time. ``read_deadline_time``
reads the time of day and the time zone from the deadline's own sentence (or, failing that,
from another deadline sentence on the page, or a page-wide "All times are Eastern Time") and
returns an ISO-8601 instant with its UTC offset, the verbatim sentence it came from and a note
of what was assumed. Rules:

* AoE ("Anywhere on Earth") is UTC-12. UTC/GMT take an optional offset ("UTC+1", "UTC-03:30");
  an offset of 24 hours or more is no zone.
* ET/CT/MT/PT, their S/D forms (EST, PDT ...) and "Eastern/Central/Mountain/Pacific Time" are
  the local time of New York, Chicago, Denver and Los Angeles on that date, so the offset
  follows daylight saving time. A label that disagrees with the date (EDT in January, EST in
  July) is read as the EARLIER of the two instants, with a note: early is safe, late misses the
  deadline. "Hartford, CT" (a capitalised word, a comma, then CT or MT) is a place, not a zone.
* BST is London local time and CET/CEST Paris local time.
* "noon" and "12 PM" are 12:00; "12 AM" is 00:00, the very start of the date; "midnight" is
  read as the start of the date too (the earlier reading), with a note that the end may be
  meant; "end of day" is 23:59, but only with a stated zone.
* "AoE" with no time of day ("closes Jan 10, AoE", or a page-wide "All deadlines are anywhere
  on Earth") is 23:59 AoE: AoE means the end of the date everywhere on Earth. No other zone
  without a time is read.
* A zone counts only within ``NEAR`` characters of the clock time.
* Another sentence (an extra quote or a page sentence) is used only when it is about a deadline
  ("due", "deadline", "submit", "applications close" ...; a bare "closes" is not) and names the
  deadline's own date or no date at all.
* A time with no zone, two different times or two different zones keep the date only, with a
  note saying why. Nothing is guessed.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

DATE_ONLY = "no time of day stated; date only"
NEAR = 40  # characters between a clock time and the zone it is in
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
    r"\b(?:deadlines?|due|submit\w*|submissions?|no\s+later\s+than|received)\b"
    r"|\bapplications?\b[^.;]{0,40}\bclos(?:e[sd]?|ing)\b"
    r"|\bclos(?:e[sd]?|ing)\b[^.;]{0,40}\bapplications?\b",
    re.IGNORECASE,
)
_MONTHS = {
    m: n
    for n, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for m in names
}
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DAY = r"(?:[12]\d|3[01]|0?[1-9])"
_DATES = re.compile(
    rf"\b(?P<mon>{_MON})\.?\s+(?P<d>{_DAY})(?:st|nd|rd|th)?\b"
    rf"|\b(?P<d2>{_DAY})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon2>{_MON})\b"
    r"|\b\d{4}-(?P<im>[01]\d)-(?P<id>[0-3]\d)\b"
    rf"|(?<![\d/])(?P<nm>1[0-2]|0?[1-9])/(?P<nd>{_DAY})(?:/\d{{2,4}})?(?![\d/])",
    re.IGNORECASE,
)
_PLACE = re.compile(r"\b[A-Z][a-z]+,\s*$")  # "Hartford, " before CT or MT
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
        return _Clock(0, 0, 0, "midnight", "midnight")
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


def _zone(m: re.Match[str]) -> _Zone | None:
    if m["aoe"]:
        return _Zone("aoe", AOE, "AoE (UTC-12)")
    if m["utc"]:
        if m["sign"] is None:
            return _Zone("utc", UTC, m["utc"])
        sign = -1 if m["sign"] in "-\u2212" else 1
        delta = timedelta(hours=int(m["oh"]), minutes=int(m["om"] or 0))
        if delta >= timedelta(hours=24):  # no such offset (timezone() would refuse it)
            return None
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


def _zones(sentence: str) -> list[tuple[re.Match[str], _Zone]]:
    """The zones ``sentence`` names, with their matches: not an impossible UTC offset, not the
    state after a city ("Hartford, CT")."""
    out: list[tuple[re.Match[str], _Zone]] = []
    for m in _ZONE.finditer(sentence):
        z = _zone(m)
        place = m["us"] in ("C", "M") and not m["sd"] and _PLACE.search(sentence[: m.start()])
        if z is not None and not place:
            out.append((m, z))
    return out


def time_in_sentence(sentence: str) -> tuple[list[_Clock], list[_Zone]] | None:
    """The distinct clock times ``sentence`` states and the distinct zones within ``NEAR``
    characters of one of them (None when it states no time)."""
    blanked = sentence
    for m in _ZONE.finditer(sentence):  # a UTC offset ("UTC-03:30") is no time of day
        blanked = blanked[: m.start()] + " " * (m.end() - m.start()) + blanked[m.end() :]
    clocks: dict[tuple[int, int, int], _Clock] = {}
    spans: list[tuple[int, int]] = []
    for m in _TIME.finditer(blanked):
        c = _clock(m)
        clocks.setdefault((c.hour, c.minute, c.second), c)
        spans.append(m.span())
    if not clocks:
        return None
    zones: dict[str, _Zone] = {}
    for m, z in _zones(sentence):
        gap = min(max(a - m.end(), m.start() - b, 0) for a, b in spans)
        if gap <= NEAR:
            zones.setdefault(z.key, z)
    return list(clocks.values()), list(zones.values())


def _pretty(day: date) -> str:
    return f"{day:%b} {day.day}"


def _build(day: date, clock: _Clock, zone: _Zone, text: str, extra: str | None) -> DeadlineTime:
    when = datetime(day.year, day.month, day.day, clock.hour, clock.minute, clock.second)
    aware: datetime = when.replace(tzinfo=zone.tz)
    notes = [f"{clock.label} {zone.label}, as stated"]
    if clock.note == "midnight":
        notes = [
            (
                f"\u201cmidnight\u201d {zone.label} read as the start of {_pretty(day)} (the "
                "earlier reading); it may mean the end of the day"
            )
        ]
    elif clock.note == "start":
        notes.append(f"12:00 AM is the very start of {_pretty(day)}")
    elif clock.note == "end of day":
        notes = [f"\u201cend of day\u201d {zone.label} read as 11:59 PM"]
    elif clock.note == "aoe":
        notes = ["AoE with no time of day read as 11:59 PM AoE, the end of the day everywhere"]
    if zone.dst is not None and isinstance(zone.tz, ZoneInfo):
        actual = bool(aware.dst())
        if actual != zone.dst:
            name = _US_NAMES.get(zone.key, "")
            local = aware.utcoffset() or timedelta(0)
            # the label's own offset: an hour ahead of local for daylight, behind for standard
            labelled = local + timedelta(hours=1 if zone.dst else -1)
            as_written = when.replace(tzinfo=timezone(labelled))
            which = f"local {name} time"
            if as_written < aware:
                aware, which = as_written, f"{zone.label} as written"
            notes.append(
                f"{zone.label} is stated on a date when {name} time is "
                f"{'daylight' if actual else 'standard'} time; read as the earlier of the two "
                f"({which})"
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
        page_zones = {z.key: (z, s) for s in page if _ALL_TIMES.search(s) for _m, z in _zones(s)}
        if len(page_zones) == 1:
            zone, where = next(iter(page_zones.values()))
            zones = [zone]
            extra = f"time zone from \u201c{where.strip()}\u201d"
    if not zones:
        return DeadlineTime(
            None, sentence, f"time {clock.label} stated with no time zone; date only"
        )
    return _build(day, clock, zones[0], sentence, extra)


def _only_aoe(sentence: str) -> bool:
    """Whether ``sentence`` names AoE and no other time zone."""
    return {z.key for _m, z in _zones(sentence)} == {"aoe"}


def _bare_aoe(day: date, sentences: Iterable[str], page: Sequence[str]) -> DeadlineTime | None:
    """23:59 AoE on ``day`` when a deadline sentence (one of ``sentences``) names AoE alone, or
    the page's only all-times rule is AoE (None otherwise)."""
    found = next((s for s in sentences if _only_aoe(s)), None)
    if found is None:
        rules = [s for s in page if _ALL_TIMES.search(s) and _zones(s)]
        if len(rules) != 1 or not _only_aoe(rules[0]):
            return None
        found = rules[0]
    clock = _Clock(23, 59, 0, "11:59 PM", "aoe")
    return _build(day, clock, _Zone("aoe", AOE, "AoE (UTC-12)"), found, None)


def _about(day: date, sentence: str) -> bool:
    """Whether ``sentence`` may give the time of the deadline on ``day``: it is about a deadline
    and names that date or no date at all ("Recommendation letters are due January 20" is not
    about a January 10 deadline)."""
    if not _DEADLINE_CUE.search(sentence):
        return False
    named: set[tuple[int, int]] = set()
    for m in _DATES.finditer(sentence):
        if m["mon"] or m["mon2"]:
            month = _MONTHS[(m["mon"] or m["mon2"]).lower()]
            named.add((month, int(m["d"] or m["d2"])))
        elif m["im"]:
            named.add((int(m["im"]), int(m["id"])))
        else:
            named.add((int(m["nm"]), int(m["nd"])))
    return not named or (day.month, day.day) in named


def read_deadline_time(
    day: date, quote: str, page: Sequence[str] = (), *, also: Iterable[str] = ()
) -> DeadlineTime:
    """The instant of the deadline on ``day`` stated by ``quote`` (its verbatim sentence), else
    by one of ``also`` (other verbatim deadline quotes), else by the one deadline sentence of
    ``page`` (the page's sentences) that states a time. Several such sentences that disagree
    leave the date only."""
    told = (quote, *(a for a in also if _about(day, a)))
    for sentence in told:
        found = _from(day, sentence, page)
        if found is not None:
            return found
    readings: dict[tuple[str | None, str], DeadlineTime] = {}
    for sentence in page:
        if not _about(day, sentence) or (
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
    return _bare_aoe(day, told, page) or DeadlineTime(None, None, DATE_ONLY)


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
