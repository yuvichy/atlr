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
* BST is London local time and CET/CEST Paris local time; like the US labels, BST or CEST on
  a winter date and CET on a summer one are read as the earlier of the two instants.
* "noon" and "12 PM" are 12:00; "12 AM" is 00:00, the very start of the date; "midnight" is
  read as the start of the date too (the earlier reading), with a note that the end may be
  meant; "end of day" is 23:59, but only with a stated zone.
* "AoE" with no time of day is 23:59 AoE (the end of the date everywhere on Earth) when it
  stands beside the deadline's own date in its sentence ("closes Jan 10, AoE": within ``NEAR``
  characters, no other date, ";" or "." between, and spelled "AoE" or "anywhere on Earth"), or
  when the page's only all-times rule is the whole sentence "All deadlines are AoE". A time the
  page states for the deadline in another zone leaves the date only. No other zone without a
  time is read.
* A zone counts only within ``NEAR`` characters of the clock time.
* Another sentence (an extra quote or a page sentence) is used only when it is about a deadline
  ("due", "deadline", "submit", "applications close" ...; a bare "closes" is not) and names the
  deadline's own date or no date at all.
* A time with no zone, two different times or two different zones keep the date only, with a
  note saying why. Nothing is guessed.

``text_deadline_time`` reads an item's own curated words (its evidence quote, its "Deadline
evidence" note) the same way, one sentence at a time: a sentence counts only when it names the
deadline's own date (in the deadline's year, when it states one), every time it states is nearer
that date than any other, it does not cite a listing or job board (a hub's time may be
another program's, or the hub's guess), and it is not about an opening or an info session
unless it names the deadline too (a sentence that names a session or an event and no close at
all is the session's). Each text is read up to ``TEXT_CAP`` characters.
"""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

DATE_ONLY = "no time of day stated; date only"
# the notes of a page that states several times of day: which one is the deadline's is open
SEVERAL_TIMES = (
    "several times of day stated; date only",
    "several deadline times on the page; date only",
)
NEAR = 40  # characters between a clock time and the zone it is in
AOE_OFFSET = timedelta(hours=-12)
AOE = timezone(AOE_OFFSET, "AoE")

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
_ZONE_NAMES = {**_US_NAMES, "london": "London", "paris": "Paris"}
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
    r"\b(?:opens?|opening|begins?|starts?|starting|webinars?|info(?:rmation)?\s+sessions?|office\s+hours|events?)\b",
    re.IGNORECASE,
)
# a date, with no groups (for lookaheads)
_A_DATE = (
    rf"(?:(?:{_MON})\.?\s+{_DAY}(?:st|nd|rd|th)?\b|{_DAY}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_MON})\b"
    rf"|\d{{4}}-[01]\d-[0-3]\d\b|(?<![\d/])(?:1[0-2]|0?[1-9])/{_DAY}(?![\d]))"
)
# words that state the close: a time in a sentence with an opening or session word counts only
# when one of these comes before it with no opening word between ("Applications open December 1
# and close January 6 at 5 PM"). "Submitted", "received" and "accepted" count only of an
# application ("Applications must be received by", not "those who submitted drafts"); "end"
# not of "end of day"
_CLOSING = re.compile(
    r"\b(?:due|deadlines?|no\s+later\s+than|submit|apply\s+(?:\w+\s+)?by"
    r"|clos(?:e[sd]?|ing)(?!\s+(?:ceremon|reception|remarks|celebration|session|event))"
    r"|end(?:s|ing)?(?!\s+of\b)|shut(?:s|ting)?|last\s+day|cut-?offs?"
    r"|(?:must|should|will|needs?\s+to)\s+be\s+(?:submitted|received|in)"
    r"|(?:applications?|submissions?|materials|nominations?|proposals?|forms?)\s+"
    r"(?:(?:are|is|will\s+be|must\s+be|should\s+be)\s+)?(?:submitted|received|accepted))\b",
    re.IGNORECASE,
)
# "until" and "through" close only before a date or a time ("through Zoom" closes nothing), and
# only when their own clause is not a session's ("Info sessions run through January 6 at 3 PM",
# "Event registration is open until January 6 at noon")
_UNTIL = re.compile(
    rf"\b(?:until|till|through|thru)(?=\s+(?:{_A_DATE}|\d{{1,2}}(?::\d\d)?\s*[ap]\.?\s?m\b"
    r"|\d{1,2}:\d\d|noon|midnight))",
    re.IGNORECASE,
)
# a session, an event or a registration for one: its own until, range or time is no deadline's
_SESSION = re.compile(
    r"\b(?:webinars?|sessions?|events?|workshops?|office\s+hours|series|seminars?|lectures?"
    r"|classes|meetings?|orientations?|registration|open\s+house|ceremon(?:y|ies))\b",
    re.IGNORECASE,
)
_APPLICATION = re.compile(
    r"\b(?:applications?|apply|submissions?|nominations?|proposals?|portal|materials)\b",
    re.IGNORECASE,
)
_CLAUSE_END = re.compile(r"[,;:()\u2013\u2014]|\.\s")
# a program, cohort or session that starts on a date: its start is not the application's
# opening ("Deadline for the cohort starting in June: January 6, 5 PM"); an info session's is
_PROGRAM_START = re.compile(
    r"(?<!info\s)(?<!information\s)\b(?:programs?|programmes?|cohorts?|sessions?|internships?"
    r"|courses?|classes|terms?|semesters?|students?|projects?|fellowships?|positions?"
    r"|placements?|residenc(?:y|ies))\s+(?:(?:that|which|who)\s+)?"
    r"(?:starts?|starting|begins?|beginning)\s+(?:(?:in|on|from)\s+)?"
    rf"(?=(?:{_A_DATE}|(?:{_MON})\b|(?:spring|summer|fall|autumn|winter)\b|\d{{4}}\b))",
    re.IGNORECASE,
)
# a date range ("Applications open November 1 to January 6 at 5 PM", "open between December 1
# and January 6"): after "open" (not "open to") it closes on its second date
_RANGE = re.compile(
    rf"(?:between\s+{_A_DATE},?\s+and|{_A_DATE},?\s*(?:to|through|thru|until|till|[-\u2013\u2014]))"
    rf"\s*(?={_A_DATE})",
    re.IGNORECASE,
)
_OPEN_WORD = re.compile(r"open(?!\s+to\b)", re.IGNORECASE)
_OPEN_UNTIL = re.compile(r"\bopen(?=\s+(?:until|till|through|thru)\b)", re.IGNORECASE)
_BARE_AOE = re.compile(r"\bAoE\b|\b(?i:anywhere\s+on\s+earth)\b")
_AOE_RULE = re.compile(
    r"(?i:all\s+(?:application\s+)?deadlines\s+are)\s+\(?(?:AoE|(?i:anywhere\s+on\s+earth))\)?"
    r"[\s.!]*$"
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
        return _Zone("london", ZoneInfo("Europe/London"), "BST", True)
    return _Zone("paris", ZoneInfo("Europe/Paris"), m["cet"], m["cet"].upper() == "CEST")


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


def _blank_zones(sentence: str) -> str:
    """``sentence`` with its zones blanked out: a UTC offset ("UTC-03:30") is no time of day."""
    blanked = sentence
    for m in _ZONE.finditer(sentence):
        blanked = blanked[: m.start()] + " " * (m.end() - m.start()) + blanked[m.end() :]
    return blanked


def time_in_sentence(sentence: str) -> tuple[list[_Clock], list[_Zone]] | None:
    """The distinct clock times ``sentence`` states and the distinct zones within ``NEAR``
    characters of one of them (None when it states no time)."""
    blanked = _blank_zones(sentence)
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
            name = _ZONE_NAMES[zone.key]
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
        return DeadlineTime(None, sentence, SEVERAL_TIMES[0])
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


def _day_of(m: re.Match[str]) -> tuple[int, int]:
    """(month, day) of a ``_DATES`` match."""
    if m["mon"] or m["mon2"]:
        return _MONTHS[(m["mon"] or m["mon2"]).lower()], int(m["d"] or m["d2"])
    if m["im"]:
        return int(m["im"]), int(m["id"])
    return int(m["nm"]), int(m["nd"])


def _aoe_by_date(day: date, sentence: str) -> bool:
    """Whether ``sentence`` names AoE (spelled "AoE" or "anywhere on Earth"; an "AOE" acronym
    is not read) as the zone of ``day`` itself: no other zone, AoE within ``NEAR`` characters of
    a mention of ``day``, and no other date, ";" or "." between them."""
    if not _only_aoe(sentence):
        return False
    dates = list(_DATES.finditer(sentence))
    for a in _BARE_AOE.finditer(sentence):
        gaps = [(max(a.start() - d.end(), d.start() - a.end(), 0), d) for d in dates]
        if not gaps:
            continue
        gap, d = min(gaps, key=lambda g: g[0])  # the date nearest the AoE is the one it is of
        lo, hi = (d.end(), a.start()) if d.end() <= a.start() else (a.end(), d.start())
        if (
            _day_of(d) == (day.month, day.day)
            and gap <= NEAR
            and not re.search(r"[;.]", sentence[lo:hi])
        ):
            return True
    return False


def _end_of_day_aoe(day: date, text: str) -> DeadlineTime:
    clock = _Clock(23, 59, 0, "11:59 PM", "aoe")
    return _build(day, clock, _Zone("aoe", AOE, "AoE (UTC-12)"), text, None)


def _aoe_rule(page: Sequence[str]) -> str | None:
    """The page's all-times rule when it is the only one and says, in so many words, that all
    deadlines are AoE ("All deadlines are anywhere on Earth"); else None."""
    rules = [s for s in page if (_ALL_TIMES.search(s) or _AOE_RULE.match(s.strip())) and _zones(s)]
    if len(rules) == 1 and _AOE_RULE.match(rules[0].strip()):
        return rules[0]
    return None


def _blank(text: str, pattern: re.Pattern[str]) -> str:
    """``text`` with ``pattern``'s matches blanked out (positions kept)."""
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def _sessions_clause(text: str, at: int) -> bool:
    """Whether the clause that ends at ``at`` names a session (``_SESSION``) and no application:
    its until, range or time is the session's ("Info sessions run through January 6")."""
    cuts = [m.end() for m in _CLAUSE_END.finditer(text, 0, at)]
    clause = text[cuts[-1] if cuts else 0 : at]
    return bool(_SESSION.search(clause)) and not _APPLICATION.search(clause)


def _after_another_date(text: str, at: int, opening: tuple[int, int]) -> bool:
    """Whether the clock time at ``at`` follows a date of its own ("... January 6 at 5 PM"), with
    another date between it and the opening word at ``opening`` ("Applications open
    December 1, final call January 6 at 5 PM") and no session word before it: the time is the
    later date's, not the opening's."""
    dates = [m.span() for m in _DATES.finditer(text, opening[1], at)]
    if len(dates) < 2:
        return False
    last = dates[-1][1]
    return (
        at - last <= NEAR
        and not re.search(r"[;.]", text[last:at])
        and not _SESSION.search(text, 0, at)
    )


def _opening_time(sentence: str) -> bool:
    """Whether ``sentence`` names an opening or a session (``_OPENING``) and a clock time in it
    may be that one's: no closing word (``_CLOSING``, a non-session until or through, a range
    after "open") comes before the time with no opening word between ("Info session January 6
    at 3 PM ET, applications due January 6"), and the time does not follow a later date of its
    own; with no time, whether no closing word is in it at all. A program's or cohort's start
    ("for the cohort starting in June") is no opening. Linear in the sentence (bar a log
    factor)."""
    text = _blank(_blank(sentence, _OPEN_UNTIL), _PROGRAM_START)
    opens = [(o.start(), o.end()) for o in _OPENING.finditer(text)]
    if not opens:
        return False
    times = [t.start() for t in _TIME.finditer(_blank_zones(text))]
    ends = [c.end() for c in _CLOSING.finditer(text)]
    ends += [u.end() for u in _UNTIL.finditer(text) if not _sessions_clause(text, u.start())]
    starts = [a for a, _b in opens]
    for r in _RANGE.finditer(text):
        k = bisect_right(starts, r.start()) - 1  # the last opening word before the range
        if k >= 0 and _OPEN_WORD.match(text, starts[k]) and not _sessions_clause(text, starts[k]):
            ends.append(r.end())
    ends.sort()
    if not times:  # "Applications open January 6 (AoE)": a bare AoE is the opening's
        return not ends
    for at in times:
        k = bisect_right(ends, at) - 1  # the last closing word before the time
        last_open = bisect_right(starts, at) - 1  # the last opening word before the time
        if last_open >= 0 and _after_another_date(text, at, opens[last_open]):
            continue
        if k < 0:
            return True
        j = bisect_left(opens, (ends[k], 0))  # the first opening word after it
        if j < len(opens) and opens[j][1] <= at:
            return True
    return False


def _about(day: date, sentence: str) -> bool:
    """Whether ``sentence`` may give the time of the deadline on ``day``: it is about a deadline
    and names that date or no date at all ("Recommendation letters are due January 20" is not
    about a January 10 deadline)."""
    if not _DEADLINE_CUE.search(sentence):
        return False
    named = {_day_of(m) for m in _DATES.finditer(sentence)}
    return not named or (day.month, day.day) in named


def read_deadline_time(
    day: date, quote: str, page: Sequence[str] = (), *, also: Iterable[str] = ()
) -> DeadlineTime:
    """The instant of the deadline on ``day`` stated by ``quote`` (its verbatim sentence), else
    by one of ``also`` (other verbatim deadline quotes), else by the one deadline sentence of
    ``page`` (the page's sentences) that states a time. Several such sentences that disagree
    leave the date only. A bare AoE beside the date in the quote is 23:59 AoE unless the page
    states the deadline's time in another zone; failing all else, so is a page-wide "All
    deadlines are AoE" rule."""
    told = (quote, *(a for a in also if _about(day, a)))
    for sentence in told:
        found = _from(day, sentence, page)
        if found is not None and found.at is not None and _opening_time(sentence):
            # "Info session January 6 at 3 PM ET, applications due January 6"
            return DeadlineTime(None, None, "the time stated may be an opening's; date only")
        if found is not None:
            return found
    bare = next((s for s in told if _aoe_by_date(day, s) and not _opening_time(s)), None)
    readings: dict[tuple[str | None, str], DeadlineTime] = {}
    for sentence in page:
        if not _about(day, sentence) or _opening_time(sentence):
            continue
        found = _from(day, sentence, page)
        if found is not None:
            readings.setdefault((found.at, found.note.split(";")[0]), found)
    if bare is not None:
        stated = [datetime.fromisoformat(r.at) for r in readings.values() if r.at is not None]
        if any(when.utcoffset() != AOE_OFFSET for when in stated):
            return DeadlineTime(None, bare, "several time zones stated; date only")
        if not readings:
            return _end_of_day_aoe(day, bare)
    if len(readings) == 1:
        return next(iter(readings.values()))
    if len(readings) > 1:
        return DeadlineTime(None, None, SEVERAL_TIMES[1])
    rule = None if any(_zones(s) for s in told) else _aoe_rule(page)
    return _end_of_day_aoe(day, rule) if rule else DeadlineTime(None, None, DATE_ONLY)


# ---- an item's own curated words ------------------------------------------------------------

_EVIDENCE_LEAD = re.compile(r"^\s*deadline\s+evidence\s*(?:\([^)]*\))?\s*:\s*", re.IGNORECASE)
# sentence ends ("... 5:00pm ET.' Next") and ";" clauses; "Jan. 6" is no sentence end
_TEXT_SPLIT = re.compile(r"(?<=[.!?])['\"\u2019\u201d]?\s+(?=['\"\u2018\u201c(]?[A-Z])|\s*;\s*")
# a sentence that cites a listing, a job board or a search: a hub's words, never timed
_HUB_WORDS = re.compile(
    r"\blisting\b|\bjob\s+board\b|\bopportunit(?:y|ies)\s+board\b|\baisafety\.com\b"
    r"|\bsearch\s+(?:snippets?|summary|results?)\b|\bthird[-\s]party\b|\blists\b"
    r"|\blisted\s+(?:on|by|at)\b|\bhandshake\b|\bextern\b|\bper\s+(?:the\s+)?(?:\w+\s+)?board\b",
    re.IGNORECASE,
)
# a sentence about an earlier cycle: "2026 cycle: ...", "last year the deadline was ..."
_PAST_CYCLE = re.compile(
    r"\b(?P<y>20\d\d)\s+(?:cycle|round)\b|\b(?:last|previous|prior|past)\s+(?:year|cycle)",
    re.IGNORECASE,
)
# each text is read up to this many characters (the reading is not instant)
TEXT_CAP = 4000
_YEAR_AFTER = re.compile(r"(?:st|nd|rd|th)?,?\s*(?:(?P<y>\d{4})\b|'(?P<yy>\d\d)\b)")


def _is_day(day: date, sentence: str, m: re.Match[str]) -> bool:
    """Whether the ``_DATES`` match ``m`` in ``sentence`` is ``day`` (in its year, when the
    date states one)."""
    if _day_of(m) != (day.month, day.day):
        return False
    if m["im"]:
        return m.group(0)[:4] == str(day.year)
    if m["nm"] and m.group(0).count("/") == 2:
        tail = m.group(0).rsplit("/", 1)[1]
        return int(tail) % 100 == day.year % 100
    year = _YEAR_AFTER.match(sentence, m.end())
    if year is None:
        return True
    return int(year["y"]) == day.year if year["y"] else int(year["yy"]) == day.year % 100


# a time's own date after it: "5 PM ET on January 6", "11:59 PM, Tuesday, January 6"
_ON_DATE = re.compile(r"\s*,?\s*(?:on\s+)?(?:[A-Z][a-z]+day,?\s+)?")


def _of_day(day: date, sentence: str) -> bool:
    """Whether ``sentence`` names ``day`` and every clock time in it is nearer a mention of
    ``day`` than a mention of any other date (a date right after the time, "5 PM ET on
    January 6", is nearest)."""
    past = _PAST_CYCLE.search(sentence)
    if past and (past["y"] is None or int(past["y"]) < day.year):
        return False
    dates = [(m, _is_day(day, sentence, m)) for m in _DATES.finditer(sentence)]
    if not any(ok for _m, ok in dates):
        return False
    blanked = _blank_zones(sentence)
    for t in _TIME.finditer(blanked):
        gaps = [
            (0 if _ON_DATE.fullmatch(blanked, t.end(), m.start()) else gap, ok)
            for m, ok in dates
            for gap in [max(t.start() - m.end(), m.start() - t.end(), 0)]
        ]
        if not min(gaps, key=lambda g: g[0])[1]:
            return False
    return True


def text_deadline_time(day: date, texts: Iterable[str | None]) -> DeadlineTime | None:
    """The instant an item's own curated ``texts`` (evidence quote, deadline notes) state for
    its deadline on ``day`` (see the module docstring), each sentence read as a deadline quote;
    a date-only reading with its note when a time has no zone or two sentences disagree; None
    when no sentence states a time (or a bare AoE beside the date)."""
    readings: dict[str | None, DeadlineTime] = {}
    for text in texts:
        flat = " ".join((text or "")[:TEXT_CAP].split())
        for sentence in _TEXT_SPLIT.split(_EVIDENCE_LEAD.sub("", flat)):
            sentence = sentence.strip(" '\"\u2018\u2019\u201c\u201d")
            if not sentence or _HUB_WORDS.search(sentence) or not _of_day(day, sentence):
                continue
            if _opening_time(sentence):
                continue  # "Applications open January 6 at 9am ET", an info session's time
            if _SESSION.search(sentence) and not _CLOSING.search(sentence):
                continue  # "with a closing ceremony January 6 at 3 PM ET"
            if time_in_sentence(sentence) is None and not _aoe_by_date(day, sentence):
                continue
            found = read_deadline_time(day, sentence)
            readings.setdefault(found.at, found)
    if len(readings) > 1:
        return DeadlineTime(None, None, "several deadline times in the item's notes; date only")
    return next(iter(readings.values()), None)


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
