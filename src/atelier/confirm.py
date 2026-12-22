"""Confirm deadlines and eligibility by re-reading each opportunity's own page.

``atelier confirm`` fetches the official page of every program (through the polite ``Fetcher``:
robots.txt, spacing, the address guard on every hop) and reads two things from its text:

* the application deadline. Code reads explicit dates after a deadline cue ("Application
  deadline: January 11, 2027", "Apply by Feb 1"). A date is accepted only with the sentence that
  states it, copied from the page. One upcoming date is the deadline; several upcoming dates are
  ambiguous, unless one is the date the item already has (that one is confirmed). A page with
  only past dates, or one that says applications are closed, closes the item.
* who can apply: class years (is a first-year eligible?), citizenship and residency, UChicago-only
  and a minimum GPA, plus the majors and mentor rules ``atelier.eligibility`` reads. Each tag
  keeps the sentence it comes from.

What code cannot decide goes to the AI runner (the ``claude`` CLI on the ``page_reader`` model of
``local/models.toml``, tools disabled), which must answer in strict JSON with a quote for every
claim. A claim whose quote is not on the page
(compared after collapsing whitespace and case), or whose quote does not mention the date or
number it claims, is dropped. Nothing is ever recorded without a verbatim quote.

Readings are cached in ``data/readings.json`` (``load_readings`` / ``save_readings``) and
applied to the items whenever the site is written (``apply_readings``): a confirmed deadline loses
its "?", a different date on the page replaces the old one, a closed program is marked past, and
the tags join the item's ``restrictions`` ("who can apply"). The saved state is never changed.
"""

import contextlib
import json
import re
import sys
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.assess import (
    MAX_REASON,
    assess,
    code_perks,
    code_standing,
    first_year_from,
    merge_perks,
    validate_perks,
    validate_standing,
)
from atelier.challenge import challenge_page
from atelier.collectors.discovery import (
    Runner,
    RunnerError,
    _untrusted_block,
)
from atelier.collectors.fetch import HttpFailure, RobotsDisallowed, page_text
from atelier.collectors.programs import _content_text, _names, quote_names, trusted
from atelier.deadline_time import (
    SEVERAL_TIMES,
    DeadlineTime,
    instant_from_iso,
    read_deadline_time,
    time_in_sentence,
)
from atelier.eligibility import _YEAR_TAG, _year_label, eligibility_tags
from atelier.models import (
    PERK_KINDS,
    PROVENANCES,
    TRAVEL_VALUES,
    Assessment,
    DeadlineKind,
    Fact,
    Opportunity,
    OppType,
    PageReading,
    Perk,
    SourceFailure,
    Standing,
    Status,
    canonical_url,
)
from atelier.netguard import public_url
from atelier.quotes import MAX_QUOTE, on_page, page_quote  # noqa: F401 (re-export)
from atelier.quotes import norm as _norm
from atelier.state import atomic_write_json, back_up_corrupt
from atelier.verify import _quote_mentions_date

READINGS_VERSION = 1
DEFAULT_MAX_AGE = 7  # days a reading is kept before the page is read again
DEFAULT_BUDGET = 150
DEFAULT_WEB_BUDGET = 25  # web-enabled fallback calls per run (slow; quotes cannot be re-checked)
KEEP_PAGE_DAYS = 30  # a page reading this young survives a failed fetch of the page
NOT_NAMED = "page does not name the program"
HUB_NOTE = "date confirmed on a page that does not name the program; its time is not read"
RESEARCH_SUFFIX = "@research"  # readings key of an item's verified deep-research reading
RESEARCH_MAX_AGE = 45  # days an imported deep-research reading is trusted before asking again
MAX_NOTE = 700
MAX_URL = 2000
MAX_SHORT = 80
DEFAULT_MINUTES = 45.0  # the whole run stops after this long
CALL_TIMEOUT = 60.0  # seconds for one AI call
MAX_TEXT = 200_000  # characters of a page that are read; the rest is ignored
MAX_TAG = 80
LOOKBACK = 20  # characters before a sentence boundary that name the word it ends
KINDS = frozenset({"years", "citizenship", "uchicago", "gpa", "major", "mentor"})
MAX_PROMPT_TEXT = 12000
# A catalogue status the curator chose by reading the page: a page's old dates never override it.
CURATED_OPEN = frozenset({"rolling", "upcoming", "next_year"})
_SKIPPED = (OppType.LAB,)

# ---- text ---------------------------------------------------------------------------------


_ABBREV = frozenset(
    [
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
        "st",
        "dr",
        "no",
        "vs",
        "etc",
        "u.s",
        "a.m",
        "p.m",
        "e.g",
        "i.e",
        "approx",
    ]
)
_BOUNDARY = re.compile(r"(?<=[.!?;])\s+(?=[A-Z0-9\"\u201c(])")


def _spans(text: str) -> list[tuple[int, int]]:
    """Sentence spans of ``text`` (a period after a month abbreviation or initial is no end)."""
    spans: list[tuple[int, int]] = []
    start = 0
    for m in _BOUNDARY.finditer(text):
        last = text[max(start, m.start() - LOOKBACK) : m.start()].split()[-1:] or [""]
        word = last[0].rstrip(".").lower()
        if word in _ABBREV or (len(word) == 1 and word.isalpha()):
            continue
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(text)))
    return spans


def _window(text: str, span: tuple[int, int], a: int, b: int, limit: int = 300) -> str:
    """The sentence ``span`` holding ``text[a:b]``; one longer than ``limit`` is cut to about
    ``limit`` characters around ``a:b`` at word boundaries. Always a substring of ``text``."""
    start, end = span
    if end - start > limit:
        room = max(0, (limit - (b - a)) // 2)
        start = max(start, a - room)
        end = min(end, b + room)
        if start > span[0]:
            cut = text.find(" ", start)
            start = cut + 1 if 0 <= cut < a else start
        if end < span[1]:
            cut = text.rfind(" ", b, end)
            end = cut if cut > b else end
    return text[start:end].strip()


def _trim(quote: str, end: int, tail: int = 40) -> str:
    """``quote`` cut a little after its date (``end`` characters in), at a word boundary."""
    if len(quote) <= end + tail:
        return quote
    cut = quote.find(" ", end + tail)
    return quote[:cut] if cut > 0 else quote


def _sentence_at(
    text: str, a: int, b: int, spans: list[tuple[int, int]], *, start: int | None = None
) -> str:
    """The sentence holding ``text[a:b]``, beginning at ``start`` when that is inside it."""
    span = spans[bisect_right(spans, (a, sys.maxsize)) - 1]  # the spans tile the text
    if start is not None and span[0] < start < span[1]:
        span = (start, span[1])
    return _window(text, span, a, min(b, span[1]))


# ---- dates --------------------------------------------------------------------------------

_MONTHS = {
    name: n
    for n, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sept", "sep"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE_FORMS = re.compile(
    rf"\b(?P<m1>{_MON})\.?\s+(?P<d1>\d{{1,2}})(?!\d)(?:st|nd|rd|th)?(?:,?\s+(?P<y1>20\d\d)\b)?"
    rf"|\b(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m2>{_MON})\b\.?(?:,?\s+(?P<y2>20\d\d)\b)?"
    r"|\b(?P<y3>20\d\d)-(?P<m3>\d\d)-(?P<d3>\d\d)\b"
    r"|\b(?P<m4>\d{1,2})/(?P<d4>\d{1,2})/(?P<y4>20\d\d)\b",
    re.IGNORECASE,
)
MAX_PAST_DAYS = 120  # a page whose only date is older than this does not close the item
MAX_INFERRED_DAYS = 300  # a date without a year more than this far ahead is not trusted


def _find_dates(text: str, today: date) -> list[tuple[int, int, date]]:
    """Every full date in ``text`` as (start, end, day). A date with no year is the next such
    day on or after ``today``, kept only when it is at most ``MAX_INFERRED_DAYS`` ahead."""
    found: list[tuple[int, int, date]] = []
    for m in _DATE_FORMS.finditer(text):
        g = m.groupdict()
        word = g["m1"] or g["m2"]
        if word is not None and word.lower() == "may" and word != "May":
            continue  # the verb
        try:
            if g["y3"]:
                day = date(int(g["y3"]), int(g["m3"]), int(g["d3"]))
            elif g["y4"]:
                day = date(int(g["y4"]), int(g["m4"]), int(g["d4"]))
            else:
                month = _MONTHS[(word or "").lower()]
                dom = int(g["d1"] or g["d2"])
                year = g["y1"] or g["y2"]
                if year:
                    day = date(int(year), month, dom)
                else:
                    day = date(today.year, month, dom)
                    if day < today:
                        day = date(today.year + 1, month, dom)
                    if (day - today).days > MAX_INFERRED_DAYS:
                        continue
        except ValueError:
            continue
        found.append((m.start(), m.end(), day))
    return found


# a loose date (only to step over the first date of a range; ``_find_dates`` reads the end)
_LOOSE_DATE = (
    rf"(?:(?:{_MON})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+20\d\d)?"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_MON})\.?(?:,?\s+20\d\d)?"
    r"|20\d\d-\d\d-\d\d|\d{1,2}/\d{1,2}/20\d\d)"
)
_CUE = re.compile(
    r"\b(?:(?:application|applications|apply|applicants?|submission|submit|nomination)s?"
    r"\b[^.;!?]{0,50}?\b(?:deadline|due|close[sd]?|by|until|before|no\s+later\s+than|received)"
    r"|deadlines?|apply\s+by|due(?:\s+date)?)\b",
    re.IGNORECASE,
)
# the end of an application period or of acceptance: only the date right after the cue counts
_END_CUE = re.compile(
    # "the application period is from <date> to <date>": the cue ends where the end date starts
    # (only when an end date follows the separator at once)
    rf"\bapplications?\s+(?:period|window)\b[^.;!?]{{0,30}}?{_LOOSE_DATE}"
    r"\s*(?:\bto\b|\buntil\b|\btill\b|\bthrough\b|[-\u2013\u2014])"
    rf"(?=\s*{_LOOSE_DATE})"
    # "applications are accepted (on a rolling basis) through <date>": the date right after it
    # ("accepted through the portal" is a channel, and the next date is something else)
    r"|\bapplications?\b[^.;!?]{0,30}?\baccepted\b[^.;!?]{0,30}?\b(?:through|thru|till)\b"
    rf"(?=\s+{_LOOSE_DATE})",
    re.IGNORECASE,
)
_NOT_DEADLINE = re.compile(
    r"\b(?:notif\w*|decisions?|interviews?|recommend\w*|letters?|references?|reports?|begins?"
    r"|starts?|started|held|takes?\s+place|orientation|webinars?|info(?:rmation)?\s+sessions?"
    r"|workshops?|housing|deposit|fees?|tuition|payments?|offers?|runs?|poster|presentations?|travel"
    r"|reimbursement|receipts?|proposals?|investigators?|early|priority|extended|previous|past|last\s+year)\b",
    re.IGNORECASE,
)
# what else makes an end cue no deadline, read from the cue to its date only
_NOT_END = re.compile(
    r"\b(?:opens|opening|starting|beginning|announc\w*|finalists?|results?|selected)\b",
    re.IGNORECASE,
)
_ANY_CUE = re.compile(r"\b(?:deadline|due|apply|applications?|closes?|submit)\b", re.IGNORECASE)
MAX_GAP = 40
CLOSED = re.compile(
    r"\b(?:applications?\s+(?:for\s+[^.;]{0,50}?\s+)?(?:are\s+|is\s+|have\s+|has\s+)?"
    r"(?:now\s+|officially\s+)?(?:closed|ended)"
    r"|no\s+longer\s+(?:accepting|taking)\s+(?:applications|submissions)"
    r"|(?:application|registration)\s+(?:period|window|deadline|cycle)\s+(?:has|have)\s+"
    r"(?:passed|ended|closed)|deadline\s+has\s+(?:now\s+)?passed)\b",
    re.IGNORECASE,
)


class Scan:
    """What code found about the deadline: ``strong`` (day, quote) pairs for explicit
    application-deadline sentences, whether any sentence is a ``maybe`` (a date near a cue that
    code would not trust), and the sentence that says applications are ``closed``."""

    def __init__(self) -> None:
        self.strong: dict[date, str] = {}
        self.maybe = False
        self.closed: str | None = None


def scan_deadlines(text: str, today: date) -> Scan:
    """Read the explicit deadlines in ``text`` (see the module docstring)."""
    scan = Scan()
    spans = _spans(text)
    dates = _find_dates(text, today)
    for cue in _CUE.finditer(text):
        first = bisect_left(dates, (cue.end(),))
        for index in range(first, len(dates)):
            start, end, day = dates[index]
            if start - cue.end() > MAX_GAP:
                break
            if re.search(r"[;!?]", text[cue.end() : start]):
                continue
            around = text[max(0, cue.start() - 40) : end]
            if _NOT_DEADLINE.search(around):
                scan.maybe = True
            else:
                # from the cue on: a heading before it has no sentence end of its own
                quote = _sentence_at(text, cue.start(), end, spans, start=cue.start())
                scan.strong.setdefault(day, _trim(quote, end - cue.start()))
            break
    for cue in _END_CUE.finditer(text):
        index = bisect_left(dates, (cue.end(),))
        if (
            index == len(dates)
            or text[cue.end() : dates[index][0]].strip()  # its date was dropped: not this one
            or _NOT_DEADLINE.search(text[max(0, cue.start() - 40) : dates[index][1]])
            or _NOT_END.search(text[cue.start() : dates[index][1]])
        ):
            scan.maybe = True
        else:
            _, end, day = dates[index]
            quote = _sentence_at(text, cue.start(), end, spans, start=cue.start())
            scan.strong.setdefault(day, _trim(quote, end - cue.start()))
    for start, end, _ in dates:
        sentence = _sentence_at(text, start, end, spans)
        if _ANY_CUE.search(sentence):
            scan.maybe = True
    closed = CLOSED.search(text)
    if closed:
        scan.closed = _sentence_at(text, closed.start(), closed.end(), spans, start=closed.start())
    return scan


# ---- eligibility --------------------------------------------------------------------------

_UCHICAGO_ONLY = re.compile(
    r"\b(?:(?:open|available|limited|restricted)\s+(?:only\s+)?to\s+(?:current\s+)?"
    r"(?:uchicago|university\s+of\s+chicago)\s+(?:undergraduate|college|student)"
    r"|(?:uchicago|university\s+of\s+chicago)\s+(?:undergraduates?|students?)\s+only"
    r"|only\s+(?:uchicago|university\s+of\s+chicago)\s+(?:undergraduate|college|student)"
    r"|must\s+be\s+(?:a\s+)?(?:currently\s+)?enrolled\s+(?:at|in)\s+the\s+"
    r"(?:uchicago|university\s+of\s+chicago))",
    re.IGNORECASE,
)
_GPA = re.compile(
    r"\b(?:(?:minimum|min\.?|at\s+least)\s+(?:cumulative\s+|overall\s+)?GPA\s+(?:of\s+)?"
    r"(?P<a>\d(?:\.\d+)?)"
    r"|GPA\s+(?:of\s+)?(?:at\s+least\s+|above\s+|over\s+)?(?P<b>[34](?:\.\d+)?)\s+or\s+"
    r"(?:higher|above|better|more)"
    r"|(?P<c>\d\.\d+)\s+(?:minimum\s+)?(?:cumulative\s+)?GPA\s+(?:or\s+(?:higher|above)|minimum))",
    re.IGNORECASE,
)
_ALL_YEARS = re.compile(
    r"\b(?:open\s+to\s+(?:all\s+)?(?:current\s+)?(?:uchicago\s+)?undergraduates?"
    r"|all\s+(?:uchicago\s+)?undergraduates?\s+(?:are\s+)?(?:eligible|welcome|encouraged)"
    r"|undergraduates?\s+of\s+all\s+(?:class\s+)?years|(?:any|all)\s+class\s+years?)\b",
    re.IGNORECASE,
)
# "both US citizens and non-US citizens are eligible": open to everyone, not a US-only limit
_BOTH = re.compile(
    r"non-?\s*U\.?S\.?[^.]{0,40}\b(?:are\s+)?(?:eligible|welcome)\b(?![^.]{0,20}\bnot\b)",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"\b(?:not|n't|no|never|except|other\s+than|cannot|ineligible|excluded)\b", re.IGNORECASE
)
_YEARS_TAG_ALL = "1st–4th years"


# Where in a long sentence each kind of fact is stated: its quote is cut around there.
_ANCHORS = {
    "years": re.compile(
        r"\b(?:first|second|third|fourth|1st|2nd|3rd|4th|freshm|sophom|junior|senior|undergrad)",
        re.IGNORECASE,
    ),
    "citizenship": re.compile(r"citizen|permanent\s+resident|international", re.IGNORECASE),
    "gpa": re.compile(r"GPA", re.IGNORECASE),
    "uchicago": re.compile(r"chicago", re.IGNORECASE),
}


def _kind(tag: str) -> str:
    if _YEAR_TAG.match(tag):
        return "years"
    if "citizen" in tag or "international" in tag:
        return "citizenship"
    if tag == "UChicago students only":
        return "uchicago"
    if tag.startswith("min GPA"):
        return "gpa"
    if "mentor" in tag:
        return "mentor"
    return "major"


def _extra_tags(sentence: str) -> list[str]:
    """Tags this module adds to ``eligibility_tags``: UChicago-only, minimum GPA and "open to
    all undergraduates" (every class year)."""
    tags: list[str] = []
    if _UCHICAGO_ONLY.search(sentence) and not _NEGATED.search(sentence):
        tags.append("UChicago students only")
    gpa = _GPA.search(sentence)
    if gpa and not re.search(r"\bno\s+minimum\b|\bnot\s+require", sentence, re.IGNORECASE):
        tags.append(f"min GPA {gpa['a'] or gpa['b'] or gpa['c']}")
    if _ALL_YEARS.search(sentence) and not _NEGATED.search(sentence):
        tags.append(_YEARS_TAG_ALL)
    return tags


def code_facts(text: str) -> list[Fact]:
    """The eligibility stated in ``text``, each tag with the first sentence that gives it.
    A tag that no single sentence gives (it came from combining sentences) is left out. The
    extra tags (UChicago-only, GPA, all undergraduates) join the page's own reading; a second
    class-year reading ("all undergraduates" beside "2nd–3rd years") does not."""
    whole = list(eligibility_tags(text))
    owned: list[tuple[tuple[int, int], list[str]]] = []
    for span in _spans(text):
        sentence = text[span[0] : span[1]]
        extras = _extra_tags(sentence)
        owned.append((span, [*eligibility_tags(sentence), *extras]))
        for tag in extras:
            second_reading = tag == _YEARS_TAG_ALL and any(_kind(w) == "years" for w in whole)
            if tag not in whole and not second_reading:
                whole.append(tag)
    facts: list[Fact] = []
    for tag in whole:
        for span, tags in owned:
            if tag in tags:
                kind = _kind(tag)
                sentence = text[span[0] : span[1]]
                hit = _ANCHORS[kind].search(sentence) if kind in _ANCHORS else None
                anchor = span[0] + (hit.start() if hit else 0)
                quote = _window(text, span, anchor, anchor + 1)
                if _kind(tag) == "major":
                    break  # the major reading is too loose to show as a limit
                if _kind(tag) == "citizenship" and _BOTH.search(quote):
                    tag = "open to international students"
                facts.append(Fact(_kind(tag), tag, quote, "code"))
                break
    return facts


def first_year_of(facts: Iterable[Fact]) -> tuple[str, str | None]:
    """ "yes", "no" or "unclear" for a first-year, with the quote that decides it, from the class
    year tags in ``facts`` ("preferred:" alone decides nothing)."""
    for fact in facts:
        if fact.kind != "years" or fact.tag.startswith("preferred:"):
            continue
        has_first = "1st" in fact.tag or _years_in(fact.tag) == {1}
        if fact.tag.startswith("not open to:"):
            return ("no" if has_first else "yes"), fact.quote
        covered = _years_in(fact.tag)
        return ("yes" if 1 in covered else "no"), fact.quote
    for fact in facts:
        if fact.kind == "years" and fact.tag.startswith("preferred:") and "1st" in fact.tag:
            return "yes", fact.quote
    return "unclear", None


def _years_in(tag: str) -> set[int]:
    nums = [int(n) for n in re.findall(r"([1-4])(?:st|nd|rd|th)", tag)]
    if "–" in tag and len(nums) == 2:
        return set(range(nums[0], nums[1] + 1))
    return set(nums)


# ---- the AI step --------------------------------------------------------------------------

_PERK_WORDS = re.compile(
    r"stipend|travel|housing|lodging|credits|prize|fee waiver|laptop|funded|\$\s?\d",
    re.IGNORECASE,
)
_KEYWORDS = re.compile(
    r"deadline|due\b|apply|applications?|eligib|undergrad|first-year|freshm|citizen|resident|"
    r"international|GPA|class year|open to|closed|stipend|travel|housing|credits|prize|funded",
    re.IGNORECASE,
)

_SCHEMA = """Return ONLY one JSON object, with no prose before or after it:
{"deadline": {"date": "YYYY-MM-DD", "quote": "..."} or null,
 "closed": {"quote": "..."} or null,
 "class_years": {"years": [1, 2, 3, 4], "quote": "..."} or null,
 "citizenship": {"value": "us_citizens" | "us_citizens_or_permanent_residents" | "international_ok",
                 "quote": "..."} or null,
 "uchicago_only": {"quote": "..."} or null,
 "gpa": {"minimum": 3.5, "quote": "..."} or null,
 "deadline_time": {"quote": "..."} or null,
 "first_year_standing": {"score": 1, "reason": "...", "quote": "..."} or null,
 "perks": [{"kind": "travel" | "stipend" | "housing" | "credits" | "prize" | "fee_waiver" |
            "equipment", "value": "full" | "partial" | "none" | null, "amount": "..." or null,
            "provider": "..." or null, "quote": "..."}]}
Rules:
- deadline: the date applications are due for the next or current cycle. Not event dates, start
  dates, notification dates or dates for letters. If the page gives several cycles, take the
  nearest one that has not passed. null when no deadline date is stated.
- closed: only if the text says applications are closed or no longer accepted.
- class_years: which undergraduate class years (1 = first-year) may apply, only if the text says.
- citizenship: only if the text states a citizenship or residency requirement or says
  international students may apply.
- deadline_time: the sentence that states the time of day or time zone of the deadline
  ("11:59 PM AoE", "5 pm ET"), when the text states one.
- first_year_standing: how open the program is to a current FIRST-YEAR undergraduate at a US
  university. 5 = explicitly open to first-years or all undergraduates; 4 = open to
  undergraduates, no class year limit stated; 3 = unclear, or eligible but aimed at older
  students; 2 = strongly favours juniors, seniors or graduate students, or requires experience
  a first-year rarely has; 1 = excludes them (graduate/PhD students only, professionals only,
  a finished degree required). Ignore citizenship here. reason: one short line. Quote the
  sentence about who may apply.
- perks: what the program gives regardless of fit: travel (value full, partial or none),
  stipend or pay, housing, API/compute/cloud credits (provider), prizes, fee waivers,
  equipment. amount and provider only as written in the quote. [] when none are stated.
- Every "quote" must be copied EXACTLY, character for character, from the text: one sentence
  that states the fact. Do not paraphrase. If you cannot quote it, use null for that field.
- Use null for anything the text does not state. Never guess."""


def excerpt(text: str, limit: int = MAX_PROMPT_TEXT) -> str:
    """``text`` cut to ``limit`` characters: the whole text when it fits, else the passages
    around the words that matter (deadlines, eligibility), in page order."""
    if len(text) <= limit:
        return text
    spans: list[tuple[int, int]] = []
    for m in _KEYWORDS.finditer(text):
        a, b = max(0, m.start() - 300), min(len(text), m.end() + 300)
        if spans and a <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], b))
        else:
            spans.append((a, b))
    out: list[str] = []
    used = 0
    for a, b in spans:
        if used + (b - a) > limit:
            break
        out.append(text[a:b])
        used += b - a
    return " ... ".join(out) if out else text[:limit]


def ai_prompt(title: str, text: str, today: date) -> str:
    """The title comes from the data, so it sits inside the untrusted block (as a JSON string)."""
    data = f"Opportunity title (JSON string): {json.dumps(title)}\n\n{excerpt(text)}"
    return (
        "You read the web page of an opportunity for University of Chicago undergraduates. "
        f"Today is {today.isoformat()}. Use only the text below; do not browse.\n\n"
        f"{_SCHEMA}\n\n{_untrusted_block(data)}"
    )


def _object(text: str) -> dict[str, Any] | None:
    """The JSON object in the model's text: from the first "{" to the last "}" only."""
    first, last = text.find("{"), text.rfind("}")
    if first < 0 or last < first:
        return None
    try:
        value = json.loads(text[first : last + 1])
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _quote(raw: object, page: str, needs: re.Pattern[str] | None = None) -> str | None:
    """``raw`` (an object's "quote") when it is a short string found on ``page`` that matches
    ``needs`` (the words a quote for this claim must contain)."""
    quote = page_quote(raw, page)
    if quote is None:
        return None
    if needs is not None and not needs.search(quote):
        return None
    return quote


_NEEDS_CHI = re.compile(r"chicago", re.IGNORECASE)
_NEEDS_GPA = re.compile(r"\bGPA\b|grade\s+point", re.IGNORECASE)
_US = re.compile(
    r"\b(?:U\.?\s?S\.?|American)\s+(?:citizens?|nationals?)\b"
    r"|\bcitizens?\s+of\s+the\s+United\s+States",
    re.IGNORECASE,
)
_PR = re.compile(r"\bpermanent\s+residen|\bgreen\s+card", re.IGNORECASE)
_INTL = re.compile(
    r"\binternational\b|\bnon-?\s?U\.?S\b|\bvisas?\b|\bany\s+nationality", re.IGNORECASE
)
# the answer's value -> the label shown and the patterns its quote must all match
_CITIZENSHIP: dict[str, tuple[str, tuple[re.Pattern[str], ...]]] = {
    "us_citizens": ("US citizens", (_US,)),
    "us_citizens_or_permanent_residents": ("US citizens or permanent residents", (_US, _PR)),
    "international_ok": ("open to international students", (_INTL,)),
}


class AiReading:
    """The validated answer of the AI step (every field passed its quote check)."""

    def __init__(self) -> None:
        self.deadline: tuple[date, str] | None = None
        self.closed: str | None = None
        self.facts: list[Fact] = []
        self.time_quote: str | None = None
        self.standing: Standing | None = None
        self.perks: list[Perk] = []


def _obj(value: object, key: str) -> dict[str, Any] | None:
    inner = value.get(key) if isinstance(value, dict) else None
    return inner if isinstance(inner, dict) else None


def validate_ai(answer: dict[str, Any], page: str, today: date) -> AiReading:
    """Keep only the claims of ``answer`` whose quote is on ``page`` (and mentions what it
    claims); everything else is dropped silently."""
    out = AiReading()
    dl = _obj(answer, "deadline")
    if dl is not None:
        quote = _quote(dl.get("quote"), page)
        try:
            when = date.fromisoformat(str(dl.get("date")))
        except ValueError:
            when = None
        # a quote with no year leaves the year to the model: only a date in the coming months
        yearless = not re.search(r"\b20\d\d\b", quote or "")
        near = when is not None and 0 <= (when - today).days <= MAX_INFERRED_DAYS
        if (
            quote
            and when
            and when >= today  # a past date never closes anything: only a CLOSED quote does
            and _quote_mentions_date(_norm(quote), when)
            and (near or not yearless)
            and when in scan_deadlines(quote, today).strong  # the quote states it as a deadline
        ):
            out.deadline = (when, quote)
    closed = _obj(answer, "closed")
    if closed is not None:
        out.closed = _quote(closed.get("quote"), page, CLOSED)
    years = _obj(answer, "class_years")
    if years is not None:
        quote = _quote(years.get("quote"), page)
        raw = years.get("years")
        if (
            quote
            and isinstance(raw, list)
            and raw
            and all(isinstance(y, int) and not isinstance(y, bool) and 1 <= y <= 4 for y in raw)
        ):
            tag = _YEARS_TAG_ALL if set(raw) == {1, 2, 3, 4} else _year_label(set(raw))
            # the quote itself must read as the same class years when code reads it
            read = {*eligibility_tags(quote), *_extra_tags(quote)}
            if tag in read:
                out.facts.append(Fact("years", tag, quote, "ai"))
    cit = _obj(answer, "citizenship")
    if cit is not None:
        quote = _quote(cit.get("quote"), page)
        label, needs = _CITIZENSHIP.get(str(cit.get("value")), ("", ()))
        if quote and label and not _NEGATED.search(quote) and all(n.search(quote) for n in needs):
            out.facts.append(Fact("citizenship", label, quote, "ai"))
    chi = _obj(answer, "uchicago_only")
    if chi is not None:
        quote = _quote(chi.get("quote"), page, _NEEDS_CHI)
        if quote and _UCHICAGO_ONLY.search(quote) and not _NEGATED.search(quote):
            out.facts.append(Fact("uchicago", "UChicago students only", quote, "ai"))
    gpa = _obj(answer, "gpa")
    if gpa is not None:
        minimum = gpa.get("minimum")
        quote = _quote(gpa.get("quote"), page, _NEEDS_GPA)
        if (
            quote
            and isinstance(minimum, (int, float))
            and not isinstance(minimum, bool)
            and 1 <= minimum <= 4.5
            and re.search(rf"(?<![\d.]){re.escape(f'{minimum:g}')}(?!\d)", quote)
        ):
            out.facts.append(Fact("gpa", f"min GPA {minimum:g}", quote, "ai"))
    told = _obj(answer, "deadline_time")
    if told is not None:
        out.time_quote = _quote(told.get("quote"), page)
    out.standing = validate_standing(answer.get("first_year_standing"), page)
    out.perks = validate_perks(answer.get("perks"), page)
    return out


def ask_ai(runner: Runner, title: str, page: str, today: date) -> AiReading | None:
    """The AI's validated reading of ``page``, or None when the runner fails or its answer is
    not a JSON object."""
    try:
        text = runner(ai_prompt(title, page, today))
    except RunnerError:
        return None
    answer = _object(text)
    return validate_ai(answer, page, today) if answer is not None else None


# ---- reading a page -----------------------------------------------------------------------


def time_fields(timed: DeadlineTime | None) -> tuple[str | None, str | None, str | None]:
    """(deadline_at, deadline_text, deadline_note) of a reading, the text and note cut to
    ``MAX_QUOTE`` and ``MAX_NOTE`` (a saved reading over the limits would not load again)."""
    if timed is None:
        return None, None, None
    text = timed.text[:MAX_QUOTE].rstrip() if timed.text else None
    return timed.at, text, timed.note[:MAX_NOTE]


def timed_from_quote(reading: PageReading, *, named: bool) -> PageReading:
    """``reading`` with the instant its own deadline quote states, when it is a page reading
    saved before instants were read (a deadline and its quote but no deadline note) of a page
    known to name the program (``named``). A hub page's reading (one that does not name the
    program, marked with ``HUB_NOTE`` since) is never timed: its time may be another program's.
    Any other reading is returned as is."""
    if (
        not named
        or reading.provenance != "page"
        or reading.deadline is None
        or not reading.deadline_quote
        or reading.deadline_note is not None
    ):
        return reading
    with contextlib.suppress(ValueError):  # an odd time never costs the reading its date
        timed = read_deadline_time(reading.deadline, reading.deadline_quote)
        at, text, note = time_fields(timed)
        return replace(reading, deadline_at=at, deadline_text=text, deadline_note=note)
    return reading


def read_text(
    title: str,
    text: str,
    url: str,
    today: date,
    *,
    current: date | None = None,
    runner: Runner | None = None,
    named: bool = True,
) -> PageReading:
    """The reading of one page's ``text``: code first, then the AI for what code left open
    (a deadline it could not settle, class years it did not find). A page that does not name the
    program (``named`` false: a hub, a listing) can only confirm the date the item already has;
    nothing else on it is taken to be about this program."""
    text = text[:MAX_TEXT]
    if not named:
        scan = scan_deadlines(text, today)
        if current is not None and current in scan.strong:
            return PageReading(
                today, url, current, scan.strong[current], "code", deadline_note=HUB_NOTE
            )
        return PageReading(today, url)
    scan = scan_deadlines(text, today)
    facts = code_facts(text)
    sentences = [text[a:b].strip() for a, b in _spans(text)]
    perks = code_perks(sentences)
    upcoming = {d: q for d, q in scan.strong.items() if d >= today}
    deadline: date | None = None
    quote: str | None = None
    by: str | None = None
    if current in upcoming:
        deadline, quote, by = current, upcoming[current], "code"
    elif len(upcoming) == 1:
        (deadline, quote), by = next(iter(upcoming.items())), "code"
    need_deadline = deadline is None and (len(upcoming) > 1 or scan.maybe or not scan.strong)
    kinds = {f.kind for f in facts}
    need_facts = "years" not in kinds
    need_perks = not perks and _PERK_WORDS.search(text) is not None
    closed = scan.closed
    ai: AiReading | None = None
    if (
        runner is not None
        and (need_deadline or need_facts or need_perks)
        and _KEYWORDS.search(text)
    ):
        ai = ask_ai(runner, title, text, today)
        if ai is not None:
            if deadline is None and ai.deadline is not None:
                deadline, quote, by = ai.deadline[0], ai.deadline[1], "ai"
            closed = closed or ai.closed
            facts += [f for f in ai.facts if f.kind not in kinds]
    if deadline is None and scan.strong and not upcoming:  # only past dates
        latest = max(scan.strong)
        if (today - latest).days <= MAX_PAST_DAYS:  # an old date is a past cycle, not news
            deadline, quote, by = latest, scan.strong[latest], "code"
    if deadline is not None and deadline >= today:
        closed = None  # the page shows an open cycle
    first, first_quote = first_year_of(facts)
    standing = code_standing(sentences, first, first_quote) or (ai.standing if ai else None)
    if standing is not None and standing.quote:
        first, first_quote = first_year_from(standing), standing.quote
    timed: DeadlineTime | None = None
    if deadline is not None and quote:
        also = (ai.time_quote,) if ai is not None and ai.time_quote else ()
        with contextlib.suppress(ValueError):  # an odd time never costs the reading its date
            timed = read_deadline_time(deadline, quote, sentences, also=also)
    at, at_text, at_note = time_fields(timed)
    return PageReading(
        today,
        url,
        deadline,
        quote,
        by if quote else None,
        closed,
        first,
        first_quote,
        tuple(facts),
        deadline_at=at,
        deadline_text=at_text,
        deadline_note=at_note,
        standing=standing,
        perks=merge_perks(perks, ai.perks if ai else ()),
    )


# ---- applying readings --------------------------------------------------------------------


def _merge_restrictions(item: Opportunity, facts: tuple[Fact, ...]) -> tuple[str, ...]:
    curated_years = any(_YEAR_TAG.match(r) for r in item.restrictions)
    # a class-year tag the AI read never replaces (or sits beside) the item's own
    tags = tuple(f.tag for f in facts if not (curated_years and f.kind == "years" and f.by == "ai"))
    kept = item.restrictions
    if any(_YEAR_TAG.match(t) for t in tags):
        kept = tuple(r for r in kept if not _YEAR_TAG.match(r))
    return tuple(dict.fromkeys((*tags, *kept)))


def apply_reading(item: Opportunity, reading: PageReading, today: date) -> Opportunity:
    """``item`` as its page reading shows it (see the module docstring); ``reading`` is kept on
    the item for the site's details. A reading of a page atlr could not read changes nothing, and
    neither does a reading atlr could not check on the page (web-enabled or deep research) for
    an item whose deadline is curated or page-confirmed: it is attached for display only."""
    checked = reading.provenance == "page"  # atlr found the quote on the page itself
    curated = item.open_status in CURATED_OPEN
    if reading.unreadable is not None or (
        not checked and (curated or item.deadline_kind is DeadlineKind.REAL)
    ):
        return replace(item, reading=reading)
    out = replace(
        item,
        reading=reading,
        restrictions=_merge_restrictions(item, reading.facts),
    )
    when, quote = reading.deadline, reading.deadline_quote
    if when is not None and quote and when >= today:
        out = replace(
            out,
            deadline=when,
            deadline_kind=DeadlineKind.REAL if checked else DeadlineKind.UNCONFIRMED,
            evidence_quote=quote,
            status=Status.ACTIVE if out.status is Status.PAST else out.status,
            verified=reading.checked.isoformat() if out.verified and checked else out.verified,
        )
    elif (
        not curated
        and out.status is not Status.DISMISSED
        and (reading.closed_quote or (when is not None and quote and reading.deadline_by == "code"))
    ):
        past = when is not None and quote and reading.deadline_by == "code"
        out = replace(
            out,
            deadline=when if past else out.deadline,
            deadline_kind=DeadlineKind.REAL if past else out.deadline_kind,
            evidence_quote=quote if past else reading.closed_quote,
            open_status="closed",
            status=Status.PAST,
        )
    return out


def apply_readings(
    items: list[Opportunity],
    readings: dict[str, PageReading],
    today: date,
    *,
    max_age: int = DEFAULT_MAX_AGE,
) -> list[Opportunity]:
    """``items`` with the cached reading of each applied (``apply_reading``), when the reading is
    no older than ``max_age`` days and was read from a page the item still lists."""
    out: list[Opportunity] = []
    shared = _shared_pages(items)
    for item in items:
        reading = readings.get(item.id)
        pages = {*item.source_urls, item.apply_url}
        if reading is not None and fresh(reading, today, max_age) and reading.url in pages:
            reading = timed_from_quote(reading, named=_named_reading(item, reading, shared))
            item = apply_reading(item, reading, today)
        else:
            reading = None
        if item.type in _SKIPPED:
            out.append(item)
            continue
        research = readings.get(research_key(item.id))
        if research is not None and not (
            research.provenance == "deep research"
            and fresh(research, today, max_age)
            and research.url in pages
        ):
            research = None
        out.append(with_research(assessed(item, reading), research))
    return out


def _still_held(
    key: str, reading: PageReading, items: Mapping[str, Opportunity], today: date
) -> bool:
    """Whether a confirm run keeps the reading saved under ``key``: one of an item that still
    exists; a verified deep-research one only while fresh and of a page the item lists."""
    item = items.get(key.removesuffix(RESEARCH_SUFFIX))
    if item is None:
        return False
    if not key.endswith(RESEARCH_SUFFIX):
        return True
    return fresh(reading, today, RESEARCH_MAX_AGE) and reading.url in {
        *item.source_urls,
        item.apply_url,
    }


def research_key(item_id: str) -> str:
    """The readings key of the verified deep-research reading of the item ``item_id``
    (``atelier confirm --import-research FILE --verified``), kept beside its page reading."""
    return f"{item_id}{RESEARCH_SUFFIX}"


def _pretty_day(day: date) -> str:
    return f"{day:%b} {day.day}, {day.year}"


def with_research(item: Opportunity, research: PageReading | None) -> Opportunity:
    """``item`` (already assessed) with what its verified deep-research reading adds, which is
    never more than the deadline's instant and a note. The item's date, its kind, its reading
    and its facts are never changed. When the research read the date the item shows, its
    instant fills in a missing ``deadline_at`` (a page's own instant wins, a page that states
    several times is never timed, and the item's own note is kept before it); when it read
    another date (or the item has none), the note says what the official page says."""
    found = item.assessment
    if research is None or research.deadline is None or found is None:
        return item
    if research.deadline != item.deadline:
        note = f"the official page says {_pretty_day(research.deadline)} (deep research)"
        joined = f"{found.deadline_note}; {note}" if found.deadline_note else note
        return replace(item, assessment=replace(found, deadline_note=joined))
    if (
        found.deadline_at is not None
        or instant_from_iso(research.deadline_at, item.deadline) is None
        or _untimable(found.deadline_note or "")
        or not _keeps_clock(found.deadline_note or "", research.deadline_at)
    ):
        return item
    note = f"{research.deadline_note}; from a deep-research reading of the official page"
    if found.deadline_note:
        note = f"{found.deadline_note}; {note}"
    return replace(
        item,
        assessment=replace(
            found,
            deadline_at=research.deadline_at,
            deadline_text=research.deadline_text,
            deadline_note=note,
        ),
    )


_ZONELESS = re.compile(r"\btime (.+?) stated with no time zone")


def _keeps_clock(note: str, at: str | None) -> bool:
    """Whether the instant ``at`` keeps the clock time the page states with no zone, as its
    note says ("time 5:00 PM stated with no time zone"): research may give the zone, never
    another time ("midnight", which may mean either end of the day, is never matched). True
    when the note states no such time."""
    m = _ZONELESS.search(note)
    if m is None:
        return True
    found = time_in_sentence(m[1])
    when = instant_from_iso(at, None)
    if found is None or len(found[0]) != 1 or when is None:
        return False
    clock = found[0][0]
    return clock.note != "midnight" and (when.hour, when.minute, when.second) == (
        clock.hour,
        clock.minute,
        clock.second,
    )


def _untimable(note: str) -> bool:
    """Whether a page reading's note says no instant may be given to the deadline: the page
    states several times or zones (which one is this program's is open), or it is a hub page
    that does not name the program (its time may be another program's)."""
    return note.startswith((*SEVERAL_TIMES, HUB_NOTE)) or (
        note.startswith("several ") and "date only" in note
    )


def _shared_pages(items: Iterable[Opportunity]) -> frozenset[str]:
    """The pages (``canonical_url``) more than one item lists (as a source or its apply link):
    hub pages. A trailing slash, http, the host's case or a fragment never hides a shared page."""
    seen: set[str] = set()
    shared: set[str] = set()
    for item in items:
        for url in {_page_key(u) for u in (*item.source_urls, item.apply_url) if u}:
            (shared if url in seen else seen).add(url)
    return frozenset(shared)


_INDEX_PAGE = re.compile(r"/(?:index|default)\.(?:html?|php|aspx?)$", re.IGNORECASE)


def _page_key(url: str) -> str:
    """The page ``url`` is, for telling hub pages: ``canonical_url`` with no leading "www.",
    no query (tracking or not: two items on one path are taken to share it) and no index file
    name; the URL as is when it is malformed."""
    with contextlib.suppress(ValueError):
        parts = urlsplit(canonical_url(url))
        host = parts.netloc.removeprefix("www.")
        return f"https://{host}{_INDEX_PAGE.sub('', parts.path).rstrip('/')}"
    return url


def _site_home(url: str) -> bool:
    """Whether ``url`` is a site's home page (no path, or only an index file), or is
    malformed: never one program's own page."""
    with contextlib.suppress(ValueError):
        return _INDEX_PAGE.sub("", urlsplit(url).path) in ("", "/")
    return True


def _named_reading(item: Opportunity, reading: PageReading, shared: frozenset[str]) -> bool:
    """Whether ``reading`` is known to come from a page that names ``item``: any non-catalogue
    item's (a page that does not name one is never read for it), one that holds more than a
    confirmed date (a hub page's reading holds nothing else), or one of a curated page no other
    item lists, that is not a site's home page and whose deadline quote names the program (the
    program's own page). A reading marked ``HUB_NOTE`` is never timed whatever this says
    (``timed_from_quote``)."""
    return (
        item.origin != "catalogue"
        or bool(reading.facts or reading.first_year_quote or reading.standing or reading.perks)
        or (
            _page_key(reading.url) not in shared
            and not _site_home(reading.url)
            and quote_names(item, reading.deadline_quote or "")
        )
    )


def fresh(reading: PageReading, today: date, max_age: int) -> bool:
    """Whether ``reading`` is young enough to use: ``max_age`` days, or ``RESEARCH_MAX_AGE``
    for an imported deep-research reading (asking a person again is costly)."""
    age = RESEARCH_MAX_AGE if reading.provenance == "deep research" else max_age
    return reading.checked >= today - timedelta(days=age)


def assessed(item: Opportunity, reading: PageReading | None) -> Opportunity:
    """``item`` with its ``Assessment`` (``atelier.assess``) and a ``first_year`` that agrees
    with the score: 4-5 "yes", 1 "no", else "unclear" (an item that had none and scores 3 keeps
    none). A low score from a reading atlr could not check on the page (web-enabled or deep
    research) never makes it "no", so such a reading cannot hide an item."""
    found: Assessment = assess(item, reading)
    score = found.open_score
    first = "yes" if score >= 4 else "no" if score == 1 else "unclear"
    unchecked = reading is not None and reading.provenance != "page"
    if first == "no" and unchecked and found.open_by != "catalogue":
        first = "unclear"
    if item.first_year is None and first == "unclear":
        return replace(item, assessment=found)
    return replace(item, assessment=found, first_year=first)


# ---- the step -----------------------------------------------------------------------------

Fallback = Callable[[Opportunity, str], PageReading | None]
"""Reads an item atlr could not fetch (the item, the page that failed); None when it cannot."""


def _hosts_of(urls: Iterable[str]) -> frozenset[str]:
    found: set[str] = set()
    for url in urls:
        with contextlib.suppress(ValueError):  # a malformed URL is never read anyway
            found.add((urlsplit(url).hostname or "").lower())
    return frozenset(h for h in found if h)


def _page_urls(
    item: Opportunity,
    listing: set[str],
    blocked: frozenset[str],
    source_hosts: frozenset[str],
    curated: Mapping[str, tuple[str, ...]],
) -> list[str]:
    """Up to two pages of ``item`` that may be read. A catalogue item is read only at the pages
    its curated entry lists (``curated``: the entry's url, also_urls and a page-found apply_url),
    and only on the hosts of those pages: the URLs a merge folded into it from listings, feeds
    or mail are never fetched. Any other item is read at its own pages on ``trusted`` hosts only
    (uchicago.edu or a registry host; a shared publishing host such as docs.google.com is not
    trusted because a curated apply_url uses it). A page is plain https, not a listing and not on
    a blocked host."""
    candidates: tuple[str | None, ...]
    if item.id in curated:
        candidates, hosts = curated[item.id], _hosts_of(curated[item.id])
    else:
        candidates, hosts = (*item.source_urls, item.apply_url), source_hosts
    urls: list[str] = []
    for url in candidates:
        if not url or url in urls:
            continue
        try:
            host = (urlsplit(url).hostname or "").lower()
            if not trusted(url, hosts) or canonical_url(url) in listing:
                continue
        except ValueError:
            continue
        if any(host == b or host.endswith(f".{b}") for b in blocked):
            continue
        urls.append(url)
    return urls[:2]


def _recent_page(reading: PageReading, today: date) -> bool:
    """Whether ``reading`` is one atlr read on the page itself less than ``KEEP_PAGE_DAYS`` ago
    (a failed fetch or an unchecked reading does not replace it)."""
    young = reading.checked > today - timedelta(days=KEEP_PAGE_DAYS)
    return reading.provenance == "page" and reading.unreadable is None and young


def _kept(reading: PageReading, today: date, max_age: int) -> bool:
    """Whether ``reading`` is still young enough not to read the page again (counted from the
    last time atlr tried the page, which may be after the reading itself)."""
    age = RESEARCH_MAX_AGE if reading.provenance == "deep research" else max_age
    return (reading.tried or reading.checked) > today - timedelta(days=age)


def due_for_reading(
    items: list[Opportunity],
    readings: dict[str, PageReading],
    today: date,
    *,
    max_age: int = DEFAULT_MAX_AGE,
    only: str | None = None,
) -> list[Opportunity]:
    """The items whose page should be read now: not people, not dismissed, with no reading yet
    or one older than ``max_age`` days (never read first, then the oldest)."""
    wanted = [
        i
        for i in items
        if i.type not in _SKIPPED
        and i.status is not Status.DISMISSED
        and i.source_urls
        and (i.type is not OppType.EVENT or i.origin == "catalogue")
        and (only is None or i.id == only)
        and (i.id not in readings or not _kept(readings[i.id], today, max_age))
    ]
    wanted.sort(
        key=lambda i: (
            i.id in readings,
            readings[i.id].checked if i.id in readings else today,
            i.id,
        )
    )
    return wanted


def confirm_pages(
    items: list[Opportunity],
    readings: dict[str, PageReading],
    fetch: Callable[[str], str],
    runner: Runner | None,
    today: date,
    *,
    listing_urls: Iterable[str] = (),
    blocked_hosts: frozenset[str] = frozenset(),
    source_hosts: frozenset[str] = frozenset(),
    curated: Mapping[str, tuple[str, ...]] | None = None,
    stop: Callable[[], bool] = lambda: False,
    budget: int = DEFAULT_BUDGET,
    max_age: int = DEFAULT_MAX_AGE,
    only: str | None = None,
    warnings: list[str],
    log: Callable[[str], None] = lambda _m: None,
    checkpoint: Callable[[dict[str, PageReading]], None] | None = None,
    checkpoint_every: int = 10,
    fallback: Fallback | None = None,
    web_budget: int = DEFAULT_WEB_BUDGET,
) -> dict[str, PageReading]:
    """``readings`` plus a fresh reading of each due item's own page (at most ``budget``
    items that have a page atlr may read; the others cost nothing). ``fetch`` returns a page's
    HTML (and raises ``SourceFailure`` for a page it must not or cannot read). The first page
    that names the item and gives a deadline or an eligibility fact is the reading; an item
    none of whose pages names it gets a ``NOT_NAMED`` unreadable reading (it changes nothing,
    and the item is not due again until the reading ages). ``checkpoint`` gets the readings so
    far after every ``checkpoint_every`` new ones (an interruption loses little). When no page
    of an item can be read (an error, robots.txt, a bot check or a JavaScript wall), or no page
    names it, a page reading younger than ``KEEP_PAGE_DAYS`` is kept; failing that, for an
    unreadable page ``fallback`` (the web-enabled model call, at most ``web_budget`` times) may
    read it instead; otherwise the item gets an ``unreadable`` reading (listed by
    ``--unreadable``)."""
    if budget < 0 or max_age < 0:
        raise ValueError("budget and max_age cannot be negative")
    listing = {canonical_url(u) for u in listing_urls}
    pages = curated or {}
    by_id = {i.id: i for i in items}
    # no reading of a gone item; an item's verified deep-research reading also goes when it is
    # stale or of a page the item no longer lists (it would never apply)
    readings = {k: v for k, v in readings.items() if _still_held(k, v, by_id, today)}
    out = dict(readings)
    failed = 0
    web_used = 0
    timed_out = False
    due = due_for_reading(items, readings, today, max_age=max_age, only=only)
    # an item with no page atlr may read costs no budget: it would stay due, first in line, and
    # starve every item after it
    todo = [
        (item, urls)
        for item in due
        if (urls := _page_urls(item, listing, blocked_hosts, source_hosts, pages))
    ]
    for item, urls in todo[:budget]:
        if stop():
            timed_out = True
            break
        best: PageReading | None = None
        why: list[str] = []
        off_topic: str | None = None
        for url in urls:
            try:
                html = fetch(url)
            except SourceFailure as exc:
                failed += 1
                why.append(failure_reason(exc))
                continue
            wall = walled(html)
            if wall is not None:
                failed += 1
                why.append(wall)
                continue
            named = _names(item, html)
            if not named and item.origin != "catalogue":
                off_topic = off_topic or url
                continue
            text = _content_text(html) or page_text(html)
            reading = read_text(
                item.title, text, url, today, current=item.deadline, runner=runner, named=named
            )
            if best is None or _richer(reading) > _richer(best):
                best = reading
            if reading.deadline is not None and reading.facts:
                break
        old = readings.get(item.id)
        if best is None and (why or off_topic) and old is not None and _recent_page(old, today):
            # a failed fetch never replaces what atlr itself read lately; marked as tried so
            # the page is not fetched again on every run
            out[item.id] = replace(old, tried=today)
            continue
        if best is None and why:
            if fallback is not None and web_used < web_budget:
                web_used += 1
                best = fallback(item, urls[0])
            if best is None:
                best = PageReading(today, urls[0], unreadable=why[0])
        if best is None and off_topic is not None:
            # recorded so the item ages out of the queue; an unreadable reading changes nothing
            best = PageReading(today, off_topic, unreadable=NOT_NAMED)
        if best is not None:
            out[item.id] = best
            log(f"read {item.title[:60]}")
            if checkpoint is not None and (len(out) - len(readings)) % checkpoint_every == 0:
                checkpoint(out)
    if failed:
        warnings.append(f"Page re-read: {failed} page{'s' if failed > 1 else ''} could not be read")
    if web_used:
        warnings.append(
            f"Page re-read: {web_used} unreadable page{'s' if web_used > 1 else ''} sent to the "
            "web-enabled fallback (its quotes cannot be re-checked)"
        )
    if timed_out:
        warnings.append("Page re-read: stopped at the time limit; run it again to continue")
    if len(todo) > budget:
        warnings.append(f"Page re-read: {len(todo) - budget} items not read (budget)")
    return out


_JS_WALL = re.compile(
    r"enable\s+javascript|javascript\s+(?:is\s+)?(?:required|disabled|must\s+be\s+enabled)"
    r"|requires\s+javascript|turn\s+on\s+javascript",
    re.IGNORECASE,
)


def walled(html: str) -> str | None:
    """Why a fetched page cannot be read ("bot check", "JavaScript wall"), or None."""
    if challenge_page(html[:20_000]):
        return "bot check"
    if len(page_text(html)) < 500 and _JS_WALL.search(html[:200_000]):
        return "JavaScript wall"
    return None


def failure_reason(exc: SourceFailure) -> str:
    """A short label for why a page could not be fetched."""
    if isinstance(exc, HttpFailure):
        return f"HTTP {exc.status}"
    if isinstance(exc, RobotsDisallowed):
        return "robots.txt (disallowed or unreachable)"
    return "unreachable"


def _richer(r: PageReading) -> tuple[int, int]:
    return (1 if r.deadline is not None else 0, len(r.facts))


# ---- cache file ---------------------------------------------------------------------------


def _fact_json(f: Fact) -> dict[str, str]:
    return {"kind": f.kind, "tag": f.tag, "quote": f.quote, "by": f.by}


def _perk_json(p: Perk) -> dict[str, Any]:
    return {
        "kind": p.kind,
        "quote": p.quote,
        "by": p.by,
        "value": p.value,
        "amount": p.amount,
        "provider": p.provider,
    }


def _standing_json(s: Standing | None) -> dict[str, Any] | None:
    if s is None:
        return None
    return {"score": s.score, "reason": s.reason, "quote": s.quote, "by": s.by}


def reading_to_json(r: PageReading) -> dict[str, Any]:
    return {
        "checked": r.checked.isoformat(),
        "url": r.url,
        "deadline": r.deadline.isoformat() if r.deadline else None,
        "deadline_quote": r.deadline_quote,
        "deadline_by": r.deadline_by,
        "closed_quote": r.closed_quote,
        "first_year": r.first_year,
        "first_year_quote": r.first_year_quote,
        "facts": [_fact_json(f) for f in r.facts],
        "deadline_at": r.deadline_at,
        "deadline_text": r.deadline_text,
        "deadline_note": r.deadline_note,
        "standing": _standing_json(r.standing),
        "perks": [_perk_json(p) for p in r.perks],
        "provenance": r.provenance,
        "source_url": r.source_url,
        "unreadable": r.unreadable,
        "tried": r.tried.isoformat() if r.tried else None,
    }


def _opt(raw: dict[str, Any], key: str) -> str | None:
    value = raw[key]
    if value is not None and not isinstance(value, str):
        raise TypeError(f"{key} is not a string")
    if value is not None and len(value) > MAX_QUOTE:
        raise ValueError(f"{key} is too long")
    return value


def _fact(raw: object) -> Fact:
    if not isinstance(raw, dict):
        raise TypeError("fact is not an object")
    kind, tag, quote, by = (raw[k] for k in ("kind", "tag", "quote", "by"))
    if kind not in KINDS or by not in ("code", "ai"):
        raise ValueError("unknown fact kind or source")
    if not all(isinstance(v, str) for v in (tag, quote)):
        raise TypeError("fact text is not a string")
    if not 0 < len(tag) <= MAX_TAG or not 0 < len(quote) <= MAX_QUOTE:
        raise ValueError("fact tag or quote has a bad length")
    return Fact(kind, tag, quote, by)


def _text_or_none(raw: dict[str, Any], key: str, limit: int) -> str | None:
    """An optional string field (missing: None) of at most ``limit`` characters."""
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{key} is not a string")
    if not 0 < len(value) <= limit:
        raise ValueError(f"{key} has a bad length")
    return value


def _standing(raw: object) -> Standing | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("standing is not an object")
    score = raw["score"]
    if not isinstance(score, int) or isinstance(score, bool) or not 1 <= score <= 5:
        raise ValueError("standing score")
    if raw["by"] not in ("code", "ai"):
        raise ValueError("standing by")
    reason = _text_or_none(raw, "reason", MAX_REASON)
    if reason is None:
        raise ValueError("standing reason")
    return Standing(score, reason, _text_or_none(raw, "quote", MAX_QUOTE), raw["by"])


def _perk(raw: object) -> Perk:
    if not isinstance(raw, dict):
        raise TypeError("perk is not an object")
    kind, by = raw["kind"], raw["by"]
    if kind not in PERK_KINDS or by not in ("code", "ai"):
        raise ValueError("unknown perk kind or source")
    value = raw.get("value")
    if value is not None and (kind != "travel" or value not in TRAVEL_VALUES):
        raise ValueError("perk value")
    quote = _text_or_none(raw, "quote", MAX_QUOTE)
    if quote is None:
        raise ValueError("perk quote")
    return Perk(
        kind,
        quote,
        by,
        value=value,
        amount=_text_or_none(raw, "amount", MAX_SHORT),
        provider=_text_or_none(raw, "provider", MAX_SHORT),
    )


def reading_from_json(raw: object, today: date | None = None) -> PageReading:
    """Strict reader (raises KeyError, ValueError or TypeError on malformed data)."""
    if not isinstance(raw, dict):
        raise TypeError("reading is not an object")
    deadline = _opt(raw, "deadline")
    facts = raw["facts"]
    if not isinstance(facts, list) or not isinstance(raw["url"], str):
        raise TypeError("reading facts or url malformed")
    if raw["first_year"] not in ("yes", "no", "unclear"):
        raise ValueError("first_year")
    by = _opt(raw, "deadline_by")
    if by not in (None, "code", "ai"):
        raise ValueError("deadline_by")
    checked = date.fromisoformat(str(raw["checked"]))
    if today is not None and checked > today:
        raise ValueError("a reading cannot be from the future")
    at = _text_or_none(raw, "deadline_at", MAX_SHORT)
    if (
        at is not None
        and instant_from_iso(at, date.fromisoformat(deadline) if deadline else None) is None
    ):
        raise ValueError("deadline_at is not an instant on the deadline date")
    tried_raw = raw.get("tried")
    tried = date.fromisoformat(str(tried_raw)) if tried_raw is not None else None
    if tried is not None and (tried < checked or (today is not None and tried > today)):
        raise ValueError("tried is before the reading or in the future")
    provenance = raw.get("provenance", "page")
    if provenance not in PROVENANCES:
        raise ValueError("provenance")
    source = _text_or_none(raw, "source_url", MAX_URL)
    if source is not None and not public_url(source, https_only=True):
        raise ValueError("source_url")
    perks = raw.get("perks", [])
    if not isinstance(perks, list):
        raise TypeError("perks is not a list")
    return PageReading(
        checked,
        raw["url"],
        date.fromisoformat(deadline) if deadline else None,
        _opt(raw, "deadline_quote"),
        by,
        _opt(raw, "closed_quote"),
        raw["first_year"],
        _opt(raw, "first_year_quote"),
        tuple(_fact(f) for f in facts),
        deadline_at=at,
        deadline_text=_text_or_none(raw, "deadline_text", MAX_QUOTE),
        deadline_note=_text_or_none(raw, "deadline_note", MAX_NOTE),
        standing=_standing(raw.get("standing")),
        perks=tuple(_perk(p) for p in perks),
        provenance=provenance,
        source_url=source,
        unreadable=_text_or_none(raw, "unreadable", MAX_SHORT),
        tried=tried,
    )


def load_readings(path: Path, *, today: date, warnings: list[str]) -> dict[str, PageReading]:
    """The cached readings; empty when missing, and a corrupt file is moved aside (warning). An
    entry that fails validation (unknown kind, over-long quote) is dropped alone."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != READINGS_VERSION:
            raise ValueError("unsupported readings file shape or version")
        entries = data["readings"]
        if not isinstance(entries, dict):
            raise TypeError("readings is not an object")
    except (OSError, ValueError, KeyError, TypeError):
        back_up_corrupt(path, today, warnings)
        return {}
    out: dict[str, PageReading] = {}
    dropped = 0
    for key, raw in entries.items():
        try:
            out[str(key)] = reading_from_json(raw, today)
        except (ValueError, KeyError, TypeError):
            dropped += 1
    if dropped:
        warnings.append(f"Page readings: {dropped} invalid entries dropped from {path.name}")
    return out


def merge_readings(
    disk: Mapping[str, PageReading],
    base: Mapping[str, PageReading],
    ours: Mapping[str, PageReading],
) -> dict[str, PageReading]:
    """What to save when a run that loaded ``base`` holds ``ours`` and the file now holds
    ``disk`` (another command, such as a deep-research import, saved meanwhile): what the run
    changed wins, what others changed or added that the run left alone is kept, and a reading
    the run dropped stays dropped unless others saved it anew."""
    out = dict(disk)
    for key, reading in ours.items():
        theirs = disk.get(key)
        if theirs is not None and theirs != base.get(key) and reading == base.get(key):
            continue
        out[key] = reading
    for key, reading in base.items():
        if key not in ours and disk.get(key) == reading:
            del out[key]
    return out


def save_readings(path: Path, readings: dict[str, PageReading]) -> None:
    atomic_write_json(
        path,
        {
            "version": READINGS_VERSION,
            "readings": {k: reading_to_json(v) for k, v in sorted(readings.items())},
        },
    )
