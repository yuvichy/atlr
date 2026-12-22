"""A program's own dates, read from a reading's duration text.

``"2 weeks (May 3-14, 2027)"``, ``"10 weeks (4 Jan - 12 Mar 2027)"``, ``"about 8 weeks (Early
April - Late May 2027)"``: the first date range the text names (a later session or summit is
left out). Month names must be capitalised, and a bare "May" needs a day, a year or a range, so
"dates may vary" and "May vary" name no date.

Used twice: ``atelier.reach.program_day`` (which bases count: the day you travel is the first
day) and ``atelier.kind.date_role`` (is the item's date the day it happens, or before it).

``program_start`` is stricter, because dates are counted from it that must not be missed: the first
day only where a record states day, month and year, never a likely one.
"""

import calendar
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    r"|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b\.?"
)
_DAY = r"(?<!\d)\d{1,2}(?:st|nd|rd|th)?(?![\d:])"
_QUALIFIER = r"(?:(?P<q>[Ee]arly|[Mm]id|[Ll]ate)[- ]?)?"
_WEEKDAY = r"(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\.?,?\s+)?"
# "17-19 March", "27 Feb", "May 17", "Early June"; a bare May only before a day, year or range
_TOKEN = re.compile(
    _WEEKDAY
    + _QUALIFIER
    + rf"(?:(?P<d1>{_DAY})(?:\s*[-–]\s*(?P<e1>{_DAY}))?\s+(?P<m1>{_MONTH})"
    + rf"|(?P<m2>{_MONTH})(?:\s+(?P<d2>{_DAY}))?)"
)
_BARE_MAY = re.compile(r"May\.?(?!\s*(?:\d|[-–/]|to\b|through\b|until\b))")
# between the first date and the second: a year, a clock time, then the range word
_GAP = re.compile(
    r",?\s*(?:20\d\d)?,?\s*(?:\d{1,2}(?::\d\d)?\s*[AaPp]\.?[Mm]\.?)?\s*"
    r"(?:-|–|—|\bto\b|\bthrough\b|\bthru\b|\buntil\b)\s*"
)
_END_DAY = re.compile(rf"(?P<d>{_DAY})")
_YEAR = re.compile(r"(?<!['\d])(20\d\d)(?!\d)")
_QUALIFIER_DAYS = {"early": (1, 10, 5), "mid": (11, 20, 15), "late": (21, 31, 25)}
# with no year anywhere: a leap year, so only the month and day matter
_ANY_YEAR = 2028
# a program a little before the date it is judged against still counts as that one
_SLACK = timedelta(days=60)


@dataclass(frozen=True)
class Span:
    start: date
    end: date
    first: date  # the likeliest first day: a month alone is its 15th, "early June" the 5th


@dataclass(frozen=True)
class _Part:
    month: int
    lo: int
    hi: int
    guess: int
    at: int  # where the part ends in the text


def _month(name: str) -> int:
    return _MONTHS.index(name[:3].lower()) + 1


def _day(text: str) -> int:
    return int(re.sub(r"\D", "", text))


def _part(match: re.Match[str]) -> _Part | None:
    """One date or month in the text, or None for an impossible day ("32 Jan", "0 Mar")."""
    name = match.group("m1") or match.group("m2")
    if (
        match.group("m2")
        and not match.group("d2")
        and _BARE_MAY.match(match.string, match.start("m2"))
    ):
        return None
    month = _month(name)
    day_text = match.group("d1") or match.group("d2")
    if day_text:
        day = _day(day_text)
        if not 1 <= day <= 31:
            return None
        return _Part(month, day, day, day, match.end())
    q = (match.group("q") or "").lower()
    lo, hi, guess = _QUALIFIER_DAYS.get(q, (1, 31, 15))
    return _Part(month, lo, hi, guess, match.end())


def _date(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _year_after(text: str, at: int, stop: int | None = None) -> int | None:
    found = _YEAR.search(text, at, len(text) if stop is None else stop)
    return int(found.group(1)) if found else None


def program_span(text: str | None, near: date | None) -> Span | None:
    """The first date range ``text`` names, or None. A text with no year is placed in the first
    year that starts it no more than two months before ``near`` (the item's deadline)."""
    if not text:
        return None
    start: _Part | None = None
    first_match: re.Match[str] | None = None
    for match in _TOKEN.finditer(text):
        start = _part(match)
        if start is not None:
            first_match = match
            break
    if start is None or first_match is None:
        return None
    end = start
    e1 = first_match.group("e1")
    if e1:
        day = _day(e1)
        end = _Part(start.month, day, day, day, start.at) if 1 <= day <= 31 else start
    else:
        gap = _GAP.match(text, start.at)
        if gap:
            follow = _TOKEN.match(text, gap.end())
            nxt = _part(follow) if follow else None
            if nxt is None and follow is None:
                bare = _END_DAY.match(text, gap.end())
                if bare and 1 <= _day(bare.group("d")) <= 31:
                    day = _day(bare.group("d"))
                    nxt = _Part(start.month, day, day, day, bare.end())
            end = nxt or start
    end_year = _year_after(text, end.at)
    start_year = _year_after(text, start.at, end.at) if end is not start else None
    # "Dec 27 - Jan 5, 2042": the one year belongs to the end, so the start is the year before
    inherited = start_year is None and end_year is not None
    start_year = start_year or end_year
    if start_year is None:
        start_year = _ANY_YEAR
        if near is not None:
            start_year = near.year - 1
            while _date(start_year, start.month, start.lo) < near - _SLACK:
                start_year += 1
    if end_year is None or end_year < start_year:
        end_year = start_year
    lo = _date(start_year, start.month, start.lo)
    hi = _date(end_year, end.month, end.hi)
    if hi < lo:
        if inherited:
            lo = _date(start_year - 1, start.month, start.lo)
        else:
            hi = _date(end_year + 1, end.month, end.hi)
    first = _date(lo.year, start.month, start.guess)
    return Span(lo, hi, first)


# ---- the day a program starts, stated in full -------------------------------------------------

_TO = r"\s*(?:[-–—]|\bto\b|\bthrough\b|\buntil\b)\s*"


def _m(name: str) -> str:
    return rf"(?P<{name}>{_MONTH})"


def _d(name: str) -> str:
    return rf"(?P<{name}>{_DAY})"


def _y(name: str) -> str:
    return rf"(?:,?\s+(?P<{name}>20\d\d))"


# "May 6-9, 2042", "May 28 - June 9, 2042", "Dec 27, 2041 - Jan 5, 2042"
_MONTH_FIRST = (
    rf"{_m('m1')}\s+{_d('d1')}{_y('y1')}?{_TO}{_WEEKDAY}(?:{_m('m2')}\s+)?{_d('d2')}{_y('y2')}?"
)
# "6-9 May 2042", "28 May - 9 June 2042", "27 Dec 2041 - 5 Jan 2042"
_DAY_FIRST = (
    rf"{_d('d3')}(?:\s+{_m('m3')}{_y('y3')}?)?{_TO}{_WEEKDAY}{_d('d4')}\s+{_m('m4')}{_y('y4')}?"
)
_RANGES = re.compile(f"{_MONTH_FIRST}|{_DAY_FIRST}")
_ONE_DAY = re.compile(rf"{_m('m1')}\s+{_d('d1')}{_y('y1')}|{_d('d3')}\s+{_m('m3')}{_y('y3')}")
# words behind which a single day is the day the thing takes place
_IT_IS = re.compile(
    rf"(?:\bWhen:|\b(?:[Ss]tarts?|[Bb]egins?|[Ff]rom|[Oo]n|[Hh]eld))\s+(?:from\s+|on\s+)?{_WEEKDAY}$"
)
# what a date is about when it is not the program's own days, before it in its clause ...
_OTHER = re.compile(
    r"\b(?:appl(?:y|ying|ications?)|deadlines?|due|regist\w+|submi\w+|open(?:s|ed)?|clos\w+"
    r"|between|within|flexible|any ?time|choose|notif\w+|by|before|until|through|last|previous)\b",
    re.IGNORECASE,
)
# ... and what says anywhere in its sentence that nobody has fixed it
_UNSURE = re.compile(
    r"\b(?:not (?:yet )?confirmed|unconfirmed|expected|tentative(?:ly)?|likely|planned|provisional"
    r"|estimated|anticipated|to be confirmed|TBC|inferred|typical(?:ly)?)\b|\be\.g\.",
    re.IGNORECASE,
)
MAX_STATED = 2000  # characters of a description that are read


def _real(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


_STOP = r"(?<!e\.g)\.\s"  # the end of a sentence


def _about_its_days(text: str, match: re.Match[str]) -> bool:
    before, after = text[: match.start()], text[match.end() :]
    clause = re.split(rf"[;(]|{_STOP}", before)[-1]
    sentence = re.split(_STOP, before)[-1] + re.split(rf"\)|{_STOP}", after)[0]
    return not _OTHER.search(clause) and not _UNSURE.search(sentence)


def _stated_ranges(text: str) -> Iterator[tuple[date, date, re.Match[str]]]:
    """Every range with its days, months and year; one without a year has the next one's
    ("2-5 Oct and 14-17 Oct 2042"), and none when no year follows."""
    found = list(_RANGES.finditer(text))
    year: int | None = None
    out = []
    for match in reversed(found):
        g = match.groupdict()
        own = g["y2"] or g["y4"]
        year = int(own) if own else year
        if year is None:
            continue
        first, last = g["m1"] or g["m3"] or g["m4"], g["m2"] or g["m4"] or g["m1"]
        start = _month(first), _day(g["d1"] or g["d3"])
        end = _month(last), _day(g["d2"] or g["d4"])
        stated = g["y1"] or g["y3"]
        begins = int(stated) if stated else year - (start > end)  # "Dec 27 - Jan 5, 2042"
        days = _real(begins, *start), _real(year, *end)
        if days[0] is not None and days[1] is not None:
            out.append((days[0], days[1], match))
    yield from out


def stated_start(
    text: str | None, today: date, *, days: float | None = None, bare: bool = False
) -> date | None:
    """The first day still ahead that ``text`` states in full for the program itself, or None. A
    range counts, and a single day behind a word like "When:" or "on" (``bare``: a text about the
    length, where a day alone will do). Dates of applications, last year's, unconfirmed ones and a
    window much longer than the stay (``days``) do not."""
    said = (text or "")[:MAX_STATED]
    starts = [
        start
        for start, end, match in _stated_ranges(said)
        if _about_its_days(said, match) and (days is None or (end - start).days <= 1.5 * days + 7)
    ]
    ranges = [m.span() for m in _RANGES.finditer(said)]
    for match in _ONE_DAY.finditer(said):
        if any(a <= match.start() < b for a, b in ranges) or not _about_its_days(said, match):
            continue
        if not bare and not _IT_IS.search(said[: match.start()]):
            continue
        g = match.groupdict()
        one = _real(int(g["y1"] or g["y3"]), _month(g["m1"] or g["m3"]), _day(g["d1"] or g["d3"]))
        if one is not None:
            starts.append(one)
    return min((s for s in starts if s >= today), default=None)


# the days of a hackathon as the two lists that atlr reads give them: MLH names the event's, and an
# in-person one on Devpost takes its submissions while it runs
_LISTED = re.compile(r"(?:MLH lists the event on|Submission period:)\s*(.+)", re.IGNORECASE)


def _listed_start(quote: str) -> date | None:
    found = _LISTED.search(quote[:MAX_STATED])  # "APR 11 - 18 2042"; a long period is no event
    return stated_start(found.group(1).title(), date.min, days=0, bare=True) if found else None


# what an entry of the catalogue says about its own date, when that is the day of the event
_EVENT_DATE = re.compile(r"^Event date evidence[^:]*:\s*(.{1,400})", re.DOTALL)


def _evident_start(item: Mapping[str, Any], own: date | None) -> date | None:
    """The entry's own date ``own``, when its evidence names days that begin on it."""
    found = _EVENT_DATE.match(str(item.get("cadence") or ""))
    if found is None or own is None:
        return None
    return own if stated_start(found.group(1).title(), date.min, bare=True) == own else None


def _of_this_cycle(day: date | None, title: str) -> date | None:
    """``day``, unless it is in a year before the first one that the title names: then the record
    speaks of the cycle before."""
    years = [int(y) for y in _YEAR.findall(re.sub(r"(?i)\bclass(?:es)? of \d+", "", title))]
    return None if day is not None and years and day.year < min(years) else day


def program_start(item: Mapping[str, Any], today: date) -> date | None:
    """The day ``item`` (site JSON) itself begins, as far as it is known: what the catalogue states,
    the date of something whose date is the day it happens, the days a list of hackathons gives (also
    when it has begun), the days that the entry's own date rests on, the days its reading's duration names, then those
    in its description. None when nothing states one in full, or when its own deadline
    is later than that day: then one of the two is about something else."""
    if item.get("starts"):
        return date.fromisoformat(str(item["starts"])[:10])
    real = item.get("deadline") and item.get("deadline_kind") == "real"
    date_ = date.fromisoformat(str(item["deadline"])[:10]) if real else None
    if date_ is not None and item.get("date_role") == "happens":
        return date_
    if listed := _listed_start(str(item.get("evidence_quote") or "")):
        return listed
    if evident := _evident_start(item, date_):
        return evident
    reach = item.get("reach") or {}
    found = stated_start(
        str(reach.get("duration") or ""), today, days=reach.get("days"), bare=True
    ) or stated_start(str(item.get("description") or ""), today)
    found = _of_this_cycle(found, str(item.get("title") or ""))
    return None if found is not None and date_ is not None and date_ > found else found
