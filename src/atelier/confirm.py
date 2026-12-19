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

What code cannot decide goes to the AI runner (the ``claude`` CLI on haiku, tools disabled), which
must answer in strict JSON with a quote for every claim. A claim whose quote is not on the page
(compared after collapsing whitespace and case), or whose quote does not mention the date or
number it claims, is dropped. Nothing is ever recorded without a verbatim quote.

Readings are cached in ``data/readings.json`` (``load_readings`` / ``save_readings``) and
applied to the items whenever the site is written (``apply_readings``): a confirmed deadline loses
its "?", a different date on the page replaces the old one, a closed program is marked past, and
the tags join the item's ``restrictions`` ("who can apply"). The saved state is never changed.
"""

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.collectors.discovery import (
    Runner,
    RunnerError,
    _untrusted_block,
)
from atelier.collectors.fetch import page_text
from atelier.collectors.programs import _content_text, _names
from atelier.eligibility import _YEAR_TAG, _year_label, eligibility_tags
from atelier.models import (
    DeadlineKind,
    Fact,
    Opportunity,
    OppType,
    PageReading,
    SourceFailure,
    Status,
    canonical_url,
)
from atelier.state import atomic_write_json, back_up_corrupt
from atelier.verify import _quote_mentions_date

READINGS_VERSION = 1
DEFAULT_MAX_AGE = 7  # days a reading is kept before the page is read again
DEFAULT_BUDGET = 150
MAX_QUOTE = 400
MAX_PROMPT_TEXT = 12000
# A catalogue status the curator chose by reading the page: a page's old dates never override it.
CURATED_OPEN = frozenset({"rolling", "upcoming", "next_year"})
_SKIPPED = (OppType.LAB,)

# ---- text ---------------------------------------------------------------------------------


def _norm(text: str) -> str:
    """Whitespace collapsed, quotes and dashes straightened, case folded: for comparing quotes."""
    table = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
    return " ".join(
        text.translate(table).replace("\u2013", "-").replace("\u2014", "-").split()
    ).casefold()


def on_page(quote: str, page: str) -> bool:
    """Whether ``quote`` (non-empty) appears in ``page`` as written, ignoring whitespace runs,
    case and curly quotes."""
    q = _norm(quote)
    return bool(q) and q in _norm(page)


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
        last = text[start : m.start()].split()[-1:] or [""]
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
    for span in spans:
        if span[0] <= a < span[1]:
            if start is not None and span[0] < start < span[1]:
                span = (start, span[1])
            return _window(text, span, a, min(b, span[1]))
    return text[a:b]  # pragma: no cover - the spans tile the text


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


_CUE = re.compile(
    r"\b(?:(?:application|applications|apply|applicants?|submission|submit|nomination)s?"
    r"\b[^.;!?]{0,50}?\b(?:deadline|due|close[sd]?|by|until|before|no\s+later\s+than|received)"
    r"|deadlines?|apply\s+by|due(?:\s+date)?)\b",
    re.IGNORECASE,
)
_NOT_DEADLINE = re.compile(
    r"\b(?:notif\w*|decisions?|interviews?|recommend\w*|letters?|references?|reports?|begins?"
    r"|starts?|started|held|takes?\s+place|orientation|webinars?|info(?:rmation)?\s+sessions?"
    r"|workshops?|housing|deposit|offers?|runs?|final|poster|presentations?|travel"
    r"|reimbursement|receipts?|proposals?|investigators?|early|priority|extended|previous|past|last\s+year)\b",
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
        for start, end, day in dates:
            gap = text[cue.end() : start]
            if start < cue.end() or len(gap) > MAX_GAP or re.search(r"[;!?]", gap):
                continue
            around = text[max(0, cue.start() - 40) : end]
            if _NOT_DEADLINE.search(around):
                scan.maybe = True
            else:
                # from the cue on: a heading before it has no sentence end of its own
                quote = _sentence_at(text, cue.start(), end, spans, start=cue.start())
                scan.strong.setdefault(day, _trim(quote, end - cue.start()))
            break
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
_NEGATED = re.compile(r"\b(?:not|n't|no|never|except|other\s+than)\b", re.IGNORECASE)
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

_KEYWORDS = re.compile(
    r"deadline|due\b|apply|applications?|eligib|undergrad|first-year|freshm|citizen|resident|"
    r"international|GPA|class year|open to|closed",
    re.IGNORECASE,
)

_SCHEMA = """Return ONLY one JSON object, with no prose before or after it:
{"deadline": {"date": "YYYY-MM-DD", "quote": "..."} or null,
 "closed": {"quote": "..."} or null,
 "class_years": {"years": [1, 2, 3, 4], "quote": "..."} or null,
 "citizenship": {"value": "us_citizens" | "us_citizens_or_permanent_residents" | "international_ok",
                 "quote": "..."} or null,
 "uchicago_only": {"quote": "..."} or null,
 "gpa": {"minimum": 3.5, "quote": "..."} or null}
Rules:
- deadline: the date applications are due for the next or current cycle. Not event dates, start
  dates, notification dates or dates for letters. If the page gives several cycles, take the
  nearest one that has not passed. null when no deadline date is stated.
- closed: only if the text says applications are closed or no longer accepted.
- class_years: which undergraduate class years (1 = first-year) may apply, only if the text says.
- citizenship: only if the text states a citizenship or residency requirement or says
  international students may apply.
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
    return (
        f"You read the web page of the opportunity '{title}' for University of Chicago "
        f"undergraduates. Today is {today.isoformat()}. Use only the text below; do not browse.\n\n"
        f"{_SCHEMA}\n\n{_untrusted_block(excerpt(text))}"
    )


def _object(text: str) -> dict[str, Any] | None:
    decoder = json.JSONDecoder()
    for start in (i for i, c in enumerate(text) if c == "{"):
        try:
            value, _ = decoder.raw_decode(text, start)
        except (ValueError, RecursionError):
            continue
        return value if isinstance(value, dict) else None  # pragma: no cover - "{" is an object
    return None


def _quote(raw: object, page: str, needs: re.Pattern[str] | None = None) -> str | None:
    """``raw`` (an object's "quote") when it is a short string found on ``page`` that matches
    ``needs`` (the words a quote for this claim must contain)."""
    if not isinstance(raw, str):
        return None
    quote = " ".join(raw.split())
    if not quote or len(quote) > MAX_QUOTE or not on_page(quote, page):
        return None
    if needs is not None and not needs.search(quote):
        return None
    return quote


_NEEDS_YEARS = re.compile(
    r"year|freshm|sophom|junior|senior|undergrad|class|student", re.IGNORECASE
)
_NEEDS_CIT = re.compile(r"citizen|resident|international|visa|national|green card", re.IGNORECASE)
_NEEDS_CHI = re.compile(r"chicago", re.IGNORECASE)
_NEEDS_GPA = re.compile(r"gpa|grade point", re.IGNORECASE)


class AiReading:
    """The validated answer of the AI step (every field passed its quote check)."""

    def __init__(self) -> None:
        self.deadline: tuple[date, str] | None = None
        self.closed: str | None = None
        self.facts: list[Fact] = []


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
        if quote and when and _quote_mentions_date(_norm(quote), when) and (near or not yearless):
            out.deadline = (when, quote)
    closed = _obj(answer, "closed")
    if closed is not None:
        out.closed = _quote(closed.get("quote"), page, CLOSED)
    years = _obj(answer, "class_years")
    if years is not None:
        quote = _quote(years.get("quote"), page, _NEEDS_YEARS)
        raw = years.get("years")
        if (
            quote
            and isinstance(raw, list)
            and raw
            and all(isinstance(y, int) and not isinstance(y, bool) and 1 <= y <= 4 for y in raw)
        ):
            tag = _YEARS_TAG_ALL if set(raw) == {1, 2, 3, 4} else _year_label(set(raw))
            out.facts.append(Fact("years", tag, quote, "ai"))
    cit = _obj(answer, "citizenship")
    if cit is not None:
        tags = {
            "us_citizens": "US citizens",
            "us_citizens_or_permanent_residents": "US citizens or permanent residents",
            "international_ok": "open to international students",
        }
        quote = _quote(cit.get("quote"), page, _NEEDS_CIT)
        label = tags.get(str(cit.get("value")))
        if quote and label:
            out.facts.append(Fact("citizenship", label, quote, "ai"))
    chi = _obj(answer, "uchicago_only")
    if chi is not None:
        quote = _quote(chi.get("quote"), page, _NEEDS_CHI)
        if quote:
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
            and f"{minimum:g}" in quote
        ):
            out.facts.append(Fact("gpa", f"min GPA {minimum:g}", quote, "ai"))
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
    if not named:
        scan = scan_deadlines(text, today)
        if current is not None and current in scan.strong:
            return PageReading(today, url, current, scan.strong[current], "code")
        return PageReading(today, url)
    scan = scan_deadlines(text, today)
    facts = code_facts(text)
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
    closed = scan.closed
    if runner is not None and (need_deadline or need_facts) and _KEYWORDS.search(text):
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
    )


# ---- applying readings --------------------------------------------------------------------


def _merge_restrictions(item: Opportunity, facts: tuple[Fact, ...]) -> tuple[str, ...]:
    tags = tuple(f.tag for f in facts)
    kept = item.restrictions
    if any(_YEAR_TAG.match(t) for t in tags):
        kept = tuple(r for r in kept if not _YEAR_TAG.match(r))
    return tuple(dict.fromkeys((*tags, *kept)))


def apply_reading(item: Opportunity, reading: PageReading, today: date) -> Opportunity:
    """``item`` as its page reading shows it (see the module docstring); ``reading`` is kept on
    the item for the site's details."""
    out = replace(
        item,
        reading=reading,
        restrictions=_merge_restrictions(item, reading.facts),
    )
    curated = item.open_status in CURATED_OPEN
    when, quote = reading.deadline, reading.deadline_quote
    if when is not None and quote and when >= today:
        out = replace(
            out,
            deadline=when,
            deadline_kind=DeadlineKind.REAL,
            evidence_quote=quote,
            status=Status.ACTIVE if out.status is Status.PAST else out.status,
            verified=reading.checked.isoformat() if out.verified else out.verified,
        )
    elif (
        not curated
        and out.status is not Status.DISMISSED
        and (reading.closed_quote or (when is not None and quote))
    ):
        past = when is not None and quote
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
    items: list[Opportunity], readings: dict[str, PageReading], today: date
) -> list[Opportunity]:
    """``items`` with the cached reading of each applied (``apply_reading``)."""
    return [apply_reading(i, readings[i.id], today) if i.id in readings else i for i in items]


# ---- the step -----------------------------------------------------------------------------


def _page_urls(item: Opportunity, listing: set[str], blocked: frozenset[str]) -> list[str]:
    urls: list[str] = []
    for url in (*item.source_urls, item.apply_url):
        if not url or url in urls:
            continue
        try:
            host = (urlsplit(url).hostname or "").lower()
            if canonical_url(url) in listing:
                continue
        except ValueError:
            continue
        if any(host == b or host.endswith(f".{b}") for b in blocked):
            continue
        urls.append(url)
    return urls[:2]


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
        and (i.id not in readings or readings[i.id].checked <= today - timedelta(days=max_age))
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
    budget: int = DEFAULT_BUDGET,
    max_age: int = DEFAULT_MAX_AGE,
    only: str | None = None,
    warnings: list[str],
    log: Callable[[str], None] = lambda _m: None,
    checkpoint: Callable[[dict[str, PageReading]], None] | None = None,
    checkpoint_every: int = 10,
) -> dict[str, PageReading]:
    """``readings`` plus a fresh reading of each due item's own page (at most ``budget``
    items). ``fetch`` returns a page's HTML (and raises ``SourceFailure`` for a page it must not
    or cannot read). The first page that names the item and gives a deadline or an eligibility
    fact is the reading; items off-topic for their page are skipped. ``checkpoint`` gets the
    readings so far after every ``checkpoint_every`` new ones (an interruption loses little)."""
    listing = {canonical_url(u) for u in listing_urls}
    out = dict(readings)
    failed = 0
    due = due_for_reading(items, readings, today, max_age=max_age, only=only)
    for item in due[:budget]:
        best: PageReading | None = None
        for url in _page_urls(item, listing, blocked_hosts):
            try:
                html = fetch(url)
            except SourceFailure:
                failed += 1
                continue
            named = _names(item, html)
            if not named and item.origin != "catalogue":
                continue
            text = _content_text(html) or page_text(html)
            reading = read_text(
                item.title, text, url, today, current=item.deadline, runner=runner, named=named
            )
            if best is None or _richer(reading) > _richer(best):
                best = reading
            if reading.deadline is not None and reading.facts:
                break
        if best is not None:
            out[item.id] = best
            log(f"read {item.title[:60]}")
            if checkpoint is not None and (len(out) - len(readings)) % checkpoint_every == 0:
                checkpoint(out)
    if failed:
        warnings.append(f"Page re-read: {failed} page{'s' if failed > 1 else ''} could not be read")
    if len(due) > budget:
        warnings.append(f"Page re-read: {len(due) - budget} items not read (budget)")
    return out


def _richer(r: PageReading) -> tuple[int, int]:
    return (1 if r.deadline is not None else 0, len(r.facts))


# ---- cache file ---------------------------------------------------------------------------


def _fact_json(f: Fact) -> dict[str, str]:
    return {"kind": f.kind, "tag": f.tag, "quote": f.quote, "by": f.by}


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
    }


def _opt(raw: dict[str, Any], key: str) -> str | None:
    value = raw[key]
    if value is not None and not isinstance(value, str):
        raise TypeError(f"{key} is not a string")
    return value


def reading_from_json(raw: object) -> PageReading:
    """Strict reader (raises KeyError, ValueError or TypeError on malformed data)."""
    if not isinstance(raw, dict):
        raise TypeError("reading is not an object")
    deadline = _opt(raw, "deadline")
    facts = raw["facts"]
    if not isinstance(facts, list) or not isinstance(raw["url"], str):
        raise TypeError("reading facts or url malformed")
    if raw["first_year"] not in ("yes", "no", "unclear"):
        raise ValueError("first_year")
    return PageReading(
        date.fromisoformat(str(raw["checked"])),
        raw["url"],
        date.fromisoformat(deadline) if deadline else None,
        _opt(raw, "deadline_quote"),
        _opt(raw, "deadline_by"),
        _opt(raw, "closed_quote"),
        raw["first_year"],
        _opt(raw, "first_year_quote"),
        tuple(Fact(str(f["kind"]), str(f["tag"]), str(f["quote"]), str(f["by"])) for f in facts),
    )


def load_readings(path: Path, *, today: date, warnings: list[str]) -> dict[str, PageReading]:
    """The cached readings; empty when missing, and a corrupt file is moved aside (warning)."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != READINGS_VERSION:
            raise ValueError("unsupported readings file shape or version")
        entries = data["readings"]
        if not isinstance(entries, dict):
            raise TypeError("readings is not an object")
        return {str(k): reading_from_json(v) for k, v in entries.items()}
    except (OSError, ValueError, KeyError, TypeError):
        back_up_corrupt(path, today, warnings)
        return {}


def save_readings(path: Path, readings: dict[str, PageReading]) -> None:
    atomic_write_json(
        path,
        {
            "version": READINGS_VERSION,
            "readings": {k: reading_to_json(v) for k, v in sorted(readings.items())},
        },
    )
