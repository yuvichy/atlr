"""How open a program is to a first-year, and what it pays for, from its own words.

Two readings of a program page, each resting on a verbatim sentence:

* ``code_standing``: the 1-5 "open to you" score for a current first-year undergraduate
  (``Standing``). Class years the page states decide it (first-years included: 5; excluded: 1).
  Otherwise a sentence that shuts first-years out ("PhD students only", "for senior security
  professionals", "must have graduated") gives 1; one that strongly favours older students or
  asks for experience a first-year rarely has gives 2; "open to all undergraduates" gives 5
  and "undergraduates are eligible" 4. The most restrictive sentence wins. Nothing stated:
  None (the AI step may read it; else 3, "not stated"). Citizenship is never folded in.
* ``code_perks``: what the program gives regardless of fit (``Perk``): travel (full, partial or
  none), a stipend or pay, housing, API/compute/cloud credits, prizes, fee waivers and
  equipment, each with its amount or provider when the sentence states one.

``validate_standing`` and ``validate_perks`` check what a model claims: the quote must be found
on the page (or, for a reading atlr could not fetch, among the reading's own quotes) and must
say the kind of thing claimed. ``assess`` builds the site's ``Assessment`` of an item from its
reading, or from its catalogue entry when there is no reading. ``text_perks`` reads the perks
the item's own text states (its description, eligibility, cadence and evidence quote); they fill
the kinds the page reading does not decide. The deadline's exact instant is the reading's, else
the one the item's own curated words state (``deadline_time.text_deadline_time``).
"""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import replace
from urllib.parse import urlsplit

from atelier.deadline_time import DeadlineTime, instant_from_iso, text_deadline_time
from atelier.eligibility import _YEAR_TAG
from atelier.models import (
    PERK_KINDS,
    TRAVEL_VALUES,
    Assessment,
    Fact,
    Opportunity,
    PageReading,
    Perk,
    Standing,
)
from atelier.quotes import norm, page_quote

LABELS = {5: "open to first-years", 4: "likely open", 3: "unclear", 2: "long shot", 1: "not open"}
NOT_STATED = "the page does not say whether first-years can apply"
MAX_REASON = 140
QUOTE_LIMIT = 300

# ---- sentences ----------------------------------------------------------------------------


def clip(sentence: str, start: int, end: int, limit: int = QUOTE_LIMIT) -> str:
    """``sentence`` cut to about ``limit`` characters around ``start:end`` at word boundaries
    (always a substring of it)."""
    sentence_len = len(sentence)
    if sentence_len <= limit:
        return sentence.strip()
    room = max(0, (limit - (end - start)) // 2)
    a, b = max(0, start - room), min(sentence_len, end + room)
    if a > 0:
        cut = sentence.find(" ", a)
        a = cut + 1 if 0 <= cut < start else a
    if b < sentence_len:
        cut = sentence.rfind(" ", end, b)
        b = cut if cut > end else b
    return sentence[a:b].strip()


# ---- standing -----------------------------------------------------------------------------

_NEGATED = re.compile(
    r"\b(?:not\s+(?:required|necessary|needed|expected)|no\s+(?:prior\s+)?\w*\s*(?:experience|"
    r"degree)\s+(?:is\s+)?(?:required|necessary|needed)|don'?t\s+need|do\s+not\s+need)\b",
    re.IGNORECASE,
)
_YEARS_WORD = r"(?:\d+|one|two|three|four|five|six|seven|eight|ten)"
_EXPERIENCE = re.compile(
    rf"\b(?:at\s+least|minimum\s+(?:of\s+)?|over|more\s+than)?\s*(?P<n>{_YEARS_WORD})\+?\s+"
    r"years?\s+of\s+(?:\w+\s+){0,3}experience\b",
    re.IGNORECASE,
)
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
_GRAD = r"(?:ph\.?\s?d\.?|doctoral|graduate|postdoc(?:toral)?|master'?s|mba)"
_POSTDOCS = "aimed at postdocs or faculty"
_EARLY_CAREER = "aimed at early-career researchers"
# the early-career and postdoc limits do not shut out a clause that names students too
_STUDENTS = re.compile(r"\bstudents?\b|\bundergrad", re.IGNORECASE)
_EXCLUDES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(rf"\b{_GRAD}\s+(?:students?|candidates?|researchers?)\s+only\b", re.IGNORECASE),
        "only for graduate or PhD students",
    ),
    (
        re.compile(
            rf"\b(?:only\s+(?:open\s+)?(?:to\s+)?|(?:limited|restricted)\s+(?:only\s+)?to\s+"
            rf"(?:current\s+)?|(?:open|available)\s+only\s+to\s+(?:current\s+)?){_GRAD}\s+(?:students?|candidates?|researchers?|"
            r"scholars?|fellows?)\b",
            re.IGNORECASE,
        ),
        "only for graduate or PhD students",
    ),
    (
        re.compile(
            r"\bmust\s+(?:have|hold)\s+(?:already\s+)?(?:completed|earned|obtained|received)?\s*"
            r"(?:a|an|your)?\s*(?:bachelor'?s|undergraduate|ph\.?\s?d\.?|doctoral|master'?s)"
            r"(?:\s+degree)?\b",
            re.IGNORECASE,
        ),
        "requires a finished degree",
    ),
    (
        re.compile(r"\bmust\s+have\s+graduated\b|\brecent\s+graduates?\s+only\b", re.IGNORECASE),
        "requires having graduated",
    ),
    (
        re.compile(
            r"\bsenior\s+(?:\w+\s+)?(?:professionals?|engineers?|researchers?)\b", re.IGNORECASE
        ),
        "aimed at senior professionals",
    ),
    (
        re.compile(r"\b(?:mid|late)[-\s]career\b", re.IGNORECASE),
        "aimed at mid-career professionals",
    ),
    (
        re.compile(
            r"\b(?:(?:rising\s+)?seniors?\s+only|juniors?\s+and\s+seniors?\s+only"
            r"|only\s+(?:open\s+to\s+)?(?:rising\s+)?(?:juniors?|seniors?))\b",
            re.IGNORECASE,
        ),
        "only for juniors or seniors",
    ),
    (
        re.compile(
            # "for faculty-driven research" is about the research, not who applies
            r"\bfor\s+(?:early[-\s]career\s+)?(?:postdoc\w*|faculty|professors)\b(?!-)"
            r"|\bfaculty\s+members?\s+only\b",
            re.IGNORECASE,
        ),
        _POSTDOCS,
    ),
    (
        # "This program is for PhD students and postdocs": a list with no undergraduates in it
        # (one that names them is dropped by ``_OPEN_TOO`` first). Plain "graduate" or master's
        # students are no such list, and it shuts first-years out only in a sentence about who
        # applies when no sentence lets undergraduates in (``code_standing``)
        re.compile(
            r"\bfor\s+(?:ph\.?\s?d\.?|doctoral)\s+(?:students?|candidates?)\s*(?:,|\band\b|\bor\b)\s*"
            r"(?:and\s+)?(?:postdoc\w*|faculty|professors)",
            re.IGNORECASE,
        ),
        "aimed at PhD students and postdocs",
    ),
)
_PHD_LIST = "aimed at PhD students and postdocs"
_UNDERGRAD_TOO = re.compile(
    r"\bundergrad\w*\s+(?:are\s+)?(?:also\s+)?(?:eligible|welcome)|"
    r"\band\s+(?:\w+\s+)?undergrad",
    re.IGNORECASE,
)
# a sentence that lets undergraduates in too: "undergraduates are welcome", "undergraduate and
# graduate students may apply", "a bachelor's degree or currently enrolled in ..."
_OPEN_TOO = re.compile(
    rf"{_UNDERGRAD_TOO.pattern}"
    r"|\bundergrad\w*(?:\s+students)?\s+(?:and|or)\s+(?:\w+\s+)?graduate"
    r"|\bundergrad\w*(?:\s+students)?\s+(?:may|can)\s+(?:also\s+)?apply"
    r"|\bor\s+(?:\w+\s+){0,3}enrolled\b",
    re.IGNORECASE,
)
# "senior" and "mid-career" shut first-years out only in a sentence about who may apply
_APPLICANT_CUE = re.compile(
    r"\bappl(?:y|ies|icants?|ications?)\b|\beligib|\bopen\s+to\b|\bwelcomes?\b"
    r"|\b(?:is|are|intended|designed|meant)\s+for\b|\baimed\s+at\b",
    re.IGNORECASE,
)
_NEEDS_CUE = frozenset({"aimed at senior professionals", "aimed at mid-career professionals"})
_FOR_GRADS = "written for graduate students"
_LONG_SHOTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(?:juniors?|seniors?|third[-\s]years?|fourth[-\s]years?|upper[-\s]?(?:level|"
            r"class(?:men)?|division))\b[^.;]{0,50}\b(?:preferred|priority|preference|"
            r"strongly\s+encouraged)\b"
            r"|\b(?:preference|priority)\s+(?:is\s+given\s+|will\s+be\s+given\s+)?to\s+"
            r"(?:rising\s+)?(?:juniors?|seniors?|graduate)",
            re.IGNORECASE,
        ),
        "favours juniors and seniors",
    ),
    (
        re.compile(
            r"\b(?:advanced|upper[-\s]?(?:level|division|class))\s+undergrad", re.IGNORECASE
        ),
        "aimed at advanced undergraduates",
    ),
    (
        re.compile(
            rf"\b{_GRAD}\s+students?[^.;]{{0,60}}\b(?:exceptional|outstanding|strong|advanced)\s+"
            r"undergrad",
            re.IGNORECASE,
        ),
        "mainly for graduate students; exceptional undergraduates only",
    ),
    (
        re.compile(
            r"\b(?:prior|previous|significant|substantial|demonstrated|extensive)\s+(?:\w+\s+)?"
            r"(?:research\s+)?experience\s+(?:is\s+|are\s+)?(?:required|expected|necessary|"
            r"essential)\b",
            re.IGNORECASE,
        ),
        "asks for prior experience",
    ),
    (
        re.compile(r"\bearly[-\s]career\s+(?:researchers?|professionals?)\b", re.IGNORECASE),
        _EARLY_CAREER,
    ),
    (re.compile(rf"\b{_GRAD}\s+students?\b", re.IGNORECASE), _FOR_GRADS),
)
_OPEN_ALL = re.compile(
    r"\b(?:first[-\s]?years?|freshm[ae]n|1st[-\s]years?)\b[^.;]{0,50}\b(?:are\s+)?(?:eligible|"
    r"welcome|encouraged|invited|may\s+apply|can\s+apply)\b"
    r"|\b(?:open|available)\s+to\s+(?:students|undergraduates)\s+(?:of|in)\s+all\s+"
    r"(?:years|levels|class\s+years)\b",
    re.IGNORECASE,
)
_UNDERGRADS = re.compile(
    r"\b(?:open|available)\s+to\s+(?:all\s+)?(?:current\s+)?(?:undergraduates?|undergraduate\s+"
    r"students|college\s+students)\b"
    r"|\bundergraduates?(?:\s+students)?\s+(?:are|is)\s+eligible\b"
    r"|\bundergraduate\s+students\s+(?:may|can|are\s+invited\s+to)\s+apply\b"
    r"|\b(?:currently\s+enrolled|current)\s+undergraduate(?:s|\s+students)?\b"
    r"|\bfor\s+undergraduate(?:s|\s+students)\b",
    re.IGNORECASE,
)


def _experience_years(m: re.Match[str]) -> int:
    word = m["n"].lower()
    return int(word) if word.isdigit() else _NUMBERS.get(word, 8)


def _hit(sentences: Sequence[str], pattern: re.Pattern[str]) -> tuple[str, re.Match[str]] | None:
    for sentence in sentences:
        m = pattern.search(sentence)
        if m and not _NEGATED.search(sentence):
            return sentence, m
    return None


def code_standing(
    sentences: Sequence[str], first_year: str, first_quote: str | None
) -> Standing | None:
    """The standing the page's ``sentences`` state (see the module docstring), given the class
    years reading (``first_year`` "yes"/"no"/"unclear" with its quote); None when nothing is
    stated."""
    if first_year == "yes" and first_quote:
        if _EXPLICIT_YEARS.search(first_quote):
            return Standing(
                5, "first-years are among the eligible class years", first_quote, "code"
            )
        return Standing(
            4, "open to undergraduates, no class year limit stated", first_quote, "code"
        )
    if first_year == "no" and first_quote:
        return Standing(1, "the eligible class years leave out first-years", first_quote, "code")
    open_too = [t for t in sentences if not _OPEN_TOO.search(t)]
    for pattern, reason in _EXCLUDES:
        # "PhD students only ... and exceptional undergraduates" is a long shot, not a no
        pool = open_too
        if reason in _NEEDS_CUE:
            pool = [t for t in open_too if _APPLICANT_CUE.search(t)]
        if reason == _POSTDOCS:  # "for postdocs and students alike"
            pool = [t for t in open_too if not _STUDENTS.search(t)]
        if reason == _PHD_LIST:
            welcome = any(_UNDERGRADS.search(t) or _OPEN_ALL.search(t) for t in sentences)
            pool = [] if welcome else [t for t in open_too if _APPLICANT_CUE.search(t)]
        found = _hit(pool, pattern)
        if found:
            sentence, m = found
            return Standing(1, reason, clip(sentence, m.start(), m.end()), "code")
    found = _hit(sentences, _EXPERIENCE)
    if found:
        sentence, m = found
        years = _experience_years(m)
        if years >= 1:
            score = 1 if years >= 3 else 2
            reason = f"asks for {years}+ years of experience"
            return Standing(score, reason, clip(sentence, m.start(), m.end()), "code")
    for pattern, reason in _LONG_SHOTS:
        # "graduate students and undergraduates are welcome" is no long shot; "graduate
        # students ... exceptional undergraduates" (which names undergraduates) still is
        shots = list(sentences) if "undergrad" in pattern.pattern else open_too
        if reason == _FOR_GRADS:  # "$25/hour for undergraduates / $32.50 for graduate students"
            shots = [t for t in shots if not re.search(r"undergrad", t, re.IGNORECASE)]
        if reason == _EARLY_CAREER:  # "for students and early-career researchers"
            shots = [t for t in shots if not _STUDENTS.search(t)]
        found = _hit(shots, pattern)
        if found:
            sentence, m = found
            return Standing(2, reason, clip(sentence, m.start(), m.end()), "code")
    for pattern, score, reason in (
        (_OPEN_ALL, 5, "explicitly open to first-years or all class years"),
        (_UNDERGRADS, 4, "open to undergraduates, no class year limit stated"),
    ):
        found = _hit(sentences, pattern)
        if found:
            sentence, m = found
            return Standing(score, reason, clip(sentence, m.start(), m.end()), "code")
    return None


def first_year_from(standing: Standing) -> str:
    """The ``first_year`` value a standing implies: 4-5 "yes", 1 "no", else "unclear"."""
    return "yes" if standing.score >= 4 else "no" if standing.score == 1 else "unclear"


# a model's quote must say something about who may apply, in the direction of its score
_STANDING_NEEDS = {
    5: re.compile(
        r"first[-\s]?year|freshm|1st|all\s+(?:undergrad|class|years|levels|students)|any\s+"
        r"(?:year|student|level)|undergrad\w*\s+(?:of|in)\s+all",
        re.IGNORECASE,
    ),
    4: re.compile(r"undergrad|college\s+students|bachelor|students", re.IGNORECASE),
    3: re.compile(r"\w"),
    2: re.compile(
        r"graduate|ph\.?\s?d|junior|senior|experience|advanced|upper|prefer|priority|early|"
        r"industry|professional|background|career|research",
        re.IGNORECASE,
    ),
    1: re.compile(
        r"graduate|ph\.?\s?d|doctoral|professional|degree|junior|senior|experience|postdoc|"
        r"faculty|master|career|not|only|must|exclud",
        re.IGNORECASE,
    ),
}
# a class-year quote that names first-years or every year (not just "undergraduates")
_EXPLICIT_YEARS = re.compile(r"first|freshm|1st|\ball\b|\bany\b|\bevery\b", re.IGNORECASE)
_CLEAN_REASON = re.compile(r"https?://\S+|www\.\S+|\S+@\S+")


def clean_reason(raw: object) -> str | None:
    """A model's one-line reason: no links or emails, whitespace collapsed, at most
    ``MAX_REASON`` characters; None when nothing is left."""
    if not isinstance(raw, str):
        return None
    text = " ".join(_CLEAN_REASON.sub("", raw).split())
    if not text:
        return None
    return text if len(text) <= MAX_REASON else text[: MAX_REASON - 1].rstrip() + "\u2026"


def validate_standing(raw: object, page: str) -> Standing | None:
    """A model's ``{"score", "reason", "quote"}`` when the score is 1-5, the quote is on
    ``page`` and says the kind of thing the score claims; else None."""
    if not isinstance(raw, dict):
        return None
    score = raw.get("score")
    if not isinstance(score, int) or isinstance(score, bool) or not 1 <= score <= 5:
        return None
    quote = page_quote(raw.get("quote"), page)
    reason = clean_reason(raw.get("reason"))
    if quote is None or reason is None or not _STANDING_NEEDS[score].search(quote):
        return None
    return Standing(score, reason, quote, "ai")


# ---- perks --------------------------------------------------------------------------------

_MONEY = re.compile(
    r"(?:US\s?)?[$\u00a3\u20ac]\s?\d[\d,]*(?:\.\d+)?(?:\s?[kKmM]\b)?"
    r"(?:\s*(?:/|per\s+|an?\s+)(?:hour|hr|week|wk|month|year|summer|day))?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|GBP|EUR)\b"
)
_PROVIDERS = re.compile(
    r"\b(?:AWS|Amazon\s+Web\s+Services|Azure|Microsoft|GCP|Google\s+Cloud|Google|OpenAI|Anthropic|"
    r"Modal|Lambda|RunPod|Together\s+AI|Hugging\s+Face|NVIDIA|Replicate|Vercel|GitHub|"
    r"DigitalOcean|Oracle|IBM)\b"
)
_NOT = re.compile(r"\b(?:not|no|unpaid|n't|cannot|won't|without|volunteer)\b", re.IGNORECASE)
_TRAVEL_NONE = re.compile(
    r"\b(?:travel|transportation|airfare|flights?)\b[^.;]{0,50}\bnot\s+(?:be\s+)?(?:covered|"
    r"provided|reimbursed|paid|funded)\b"
    r"|\bresponsible\s+for\s+(?:their\s+own\s+|your\s+own\s+)?(?:travel|transportation)\b"
    r"|\bno\s+travel\s+(?:support|funding|reimbursements?|subsid\w*|grants?|stipends?|"
    r"assistance)\b",
    re.IGNORECASE,
)
_TRAVEL = re.compile(
    r"\b(?:travel|airfare|flights?|transportation)\b[^.;]{0,60}\b(?:covered|paid\s+for|reimbursed|"
    r"provided|included|funded)\b"
    r"|\b(?:covers?|pays?\s+for|reimburses?|provides?|funds?)\b[^.;]{0,40}\b(?:travel|airfare|"
    r"flights?)\b"
    r"|\bfree\s+(?:travel|flights?)\b|\ball[-\s]expenses?[-\s]paid\b|\bfully[-\s]funded\b"
    r"|\btravel\s+(?:grants?|awards?|stipends?|support|scholarships?|funding|subsid\w+|"
    r"assistance|reimbursements?|bursar\w+)\b",
    re.IGNORECASE,
)
_PARTIAL = re.compile(
    r"\b(?:partial\w*|up\s+to|some|subsid\w+|assistance|may\s+be|limited|contribut\w+|towards?)\b",
    re.IGNORECASE,
)
_FULL = re.compile(r"\b(?:full|fully|all|entire|free)\b", re.IGNORECASE)
_PATTERNS: dict[str, re.Pattern[str]] = {
    "stipend": re.compile(
        r"\bstipends?\b|\bhonorari(?:um|a)\b|\bsalar(?:y|ies)\b|\bpaid\s+(?:position|internship|"
        r"fellowship|role|research)\b|\bcompensat(?:ed|ion)\b|\bwages?\b"
        r"|[$\u00a3\u20ac]\s?\d[\d,]*(?:\.\d\d)?\s*(?:/|per\s+)\s*(?:hour|hr|week|month)\b",
        re.IGNORECASE,
    ),
    "housing": re.compile(
        r"\b(?:housing|accommodations?|lodging|room\s+and\s+board|dorm(?:itory)?\s+rooms?)\b"
        r"[^.;]{0,50}\b(?:provided|covered|included|free|paid|offered|arranged)\b"
        r"|\b(?:free|provided|complimentary|on-campus)\s+(?:housing|accommodations?|lodging)\b"
        r"|\ball[-\s]expenses?[-\s]paid\b",
        re.IGNORECASE,
    ),
    "credits": re.compile(
        r"\b(?:API|compute|cloud|GPU|AWS|Azure|GCP|Google\s+Cloud|OpenAI|Anthropic|Modal|Lambda|"
        r"RunPod|Claude|ChatGPT|inference)\b[^.;]{0,30}\bcredits?\b"
        r"|\bcredits?\b[^.;]{0,20}\b(?:for\s+)?(?:API|compute|cloud|GPU)\b"
        r"|[$\u00a3\u20ac]\s?\d[\d,]*\s?[kK]?\s+(?:in|of|worth\s+of)\s+(?:\w+\s+){0,2}credits\b",
        re.IGNORECASE,
    ),
    "prize": re.compile(
        r"\bprizes?\b|\bcash\s+awards?\b|\bawards?\s+of\s+[$\u00a3\u20ac]|\bprize\s+pool\b"
        r"|\bwinners?\s+(?:will\s+)?(?:receive|get|win)\b",
        re.IGNORECASE,
    ),
    "fee_waiver": re.compile(
        r"\b(?:registration|application|conference|entry|participation|program)\s+fees?\b"
        r"[^.;]{0,30}\b(?:waived|waivers?|covered)\b|\bfee\s+waivers?\b"
        r"|\bfree\s+(?:registration|admission|of\s+charge|to\s+attend|to\s+participate)\b"
        r"|\bno\s+(?:registration\s+|application\s+|participation\s+)?(?:fees?|cost)\b"
        r"|\bat\s+no\s+cost\b",
        re.IGNORECASE,
    ),
    "equipment": re.compile(
        r"\b(?:laptops?|equipment|hardware|devices?)\b[^.;]{0,30}\b(?:provided|loaned|included|"
        r"given|free|supplied)\b|\b(?:free|provided|loaner)\s+(?:laptops?|equipment|hardware)\b",
        re.IGNORECASE,
    ),
}
_NOT_CREDITS = re.compile(
    r"\b(?:course|academic|class|college|transfer)\s+credits?\b|\bcredit\s+hours?\b"
    r"|\bfor\s+credit\b|\bcredit[-\s]bearing\b|\bcredit\s+cards?\b",
    re.IGNORECASE,
)
_MAY_NEGATE = frozenset({"stipend", "housing", "credits", "equipment", "prize"})


def _money(sentence: str) -> str | None:
    m = _MONEY.search(sentence)
    return " ".join(m.group(0).split()) if m else None


def _travel(sentence: str) -> tuple[str, re.Match[str]] | None:
    none = _TRAVEL_NONE.search(sentence)
    if none:
        return "none", none
    m = _TRAVEL.search(sentence)
    if m is None or _NOT.search(m.group(0)):
        return None
    full = _FULL.search(m.group(0)) or re.search(r"covered|paid\s+for|reimbursed", m.group(0))
    partial = _PARTIAL.search(sentence) or not full
    return ("partial" if partial else "full"), m


def code_perks(sentences: Iterable[str]) -> list[Perk]:
    """The perks the page's ``sentences`` state, the first sentence for each kind."""
    found: dict[str, Perk] = {}
    for sentence in sentences:
        if "travel" not in found:
            travel = _travel(sentence)
            if travel is not None:
                value, tm = travel
                quote = clip(sentence, tm.start(), tm.end())
                found["travel"] = Perk("travel", quote, "code", value=value, amount=_money(quote))
        for kind, pattern in _PATTERNS.items():
            if kind in found:
                continue
            m = pattern.search(sentence)
            if m is None:
                continue
            if kind == "credits" and _NOT_CREDITS.search(sentence):
                continue
            if kind in _MAY_NEGATE and _NOT.search(sentence[max(0, m.start() - 30) : m.end()]):
                continue
            quote = clip(sentence, m.start(), m.end())
            provider = None
            if kind == "credits":
                hit = _PROVIDERS.search(quote)
                provider = hit.group(0) if hit else None
            found[kind] = Perk(kind, quote, "code", amount=_money(quote), provider=provider)
    return [found[k] for k in PERK_KINDS if k in found]


_PERK_NEEDS: dict[str, re.Pattern[str]] = {
    "travel": re.compile(r"travel|flight|airfare|transport|expenses", re.IGNORECASE),
    "stipend": re.compile(
        r"stipend|paid|pay|salar|compensat|wage|honorari|[$\u00a3\u20ac]", re.IGNORECASE
    ),
    "housing": re.compile(r"housing|accommodat|lodging|room|dorm|expenses", re.IGNORECASE),
    "credits": re.compile(r"credit|GPU|compute|\bAPI\b|cloud|tokens", re.IGNORECASE),
    "prize": re.compile(r"prize|award|win|[$\u00a3\u20ac]", re.IGNORECASE),
    "fee_waiver": re.compile(r"fee|free|cost|waive|charge", re.IGNORECASE),
    "equipment": re.compile(r"laptop|equipment|hardware|device|kit", re.IGNORECASE),
}


def _in_quote(value: object, quote: str) -> str | None:
    """``value`` when it is a short string that appears in ``quote``; else None."""
    if not isinstance(value, str) or not value.strip() or len(value) > 60:
        return None
    text = " ".join(value.split())
    return text if norm(text) in norm(quote) else None


def validate_perks(raw: object, page: str) -> list[Perk]:
    """A model's list of perks: each needs a known kind, a quote on ``page`` that names the kind
    of thing; an amount or provider is kept only when the quote states it, a travel value only
    when it is "full", "partial" or "none". Later duplicates of a kind are dropped."""
    out: dict[str, Perk] = {}
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        if kind not in PERK_KINDS or kind in out:
            continue
        quote = page_quote(entry.get("quote"), page)
        if quote is None or not _PERK_NEEDS[kind].search(quote):
            continue
        if kind == "credits" and _NOT_CREDITS.search(quote):
            continue
        value = entry.get("value") if kind == "travel" else None
        if kind == "travel" and value not in TRAVEL_VALUES:
            continue
        out[kind] = Perk(
            kind,
            quote,
            "ai",
            value=value if isinstance(value, str) else None,
            amount=_in_quote(entry.get("amount"), quote),
            provider=_in_quote(entry.get("provider"), quote) if kind == "credits" else None,
        )
    return [out[k] for k in PERK_KINDS if k in out]


def merge_perks(code: Sequence[Perk], ai: Sequence[Perk]) -> tuple[Perk, ...]:
    """Code's perks, plus the model's for the kinds code did not find."""
    have = {p.kind for p in code}
    merged = {p.kind: p for p in (*code, *(p for p in ai if p.kind not in have))}
    return tuple(merged[k] for k in PERK_KINDS if k in merged)


def funded(perks: Iterable[Perk]) -> bool:
    """Whether any perk pays for travel, a stipend, housing or credits."""
    return any(p.funds for p in perks)


# ---- perks from the item's own text -------------------------------------------------------
#
# A catalogue entry's description and eligibility are curated summaries ("$5,300 stipend,
# housing, travel"), terser than a program page: a perk is often a bare noun in a list. So a
# travel, housing or stipend noun counts when its segment (a sentence, a ";" clause, a " - "
# bullet or a " · " field) says money is given (``_TEXT_FUNDS``), unless the words around it deny
# or limit it (``_TEXT_NOT_BEFORE`` in its comma piece before it, ``_TEXT_NOT_AFTER`` after it).
# Pay alone is no perk: a salary, a wage or an hourly rate is a job's pay ("Pure job salaries are
# not funded perks"); only a stipend, an honorarium, a paid or funded program, or a program that
# pays a sum is. Travel the text denies reads "none" (``_TRAVEL_NONE``, ``_TEXT_TRAVEL_NONE``);
# a travel grant stated elsewhere in the text beats it. The applicant paying ("their own travel",
# "Students pay for housing", "the student's responsibility") or a fee or tuition that "includes"
# housing denies it; so does a subject right before "travel" ("Fellows travel to Berkeley": a
# verb). A "paid research internship" is a wage. Other kinds (credits, prizes, fee waivers,
# equipment) come from ``code_perks`` on segments that deny nothing, and so do travel and
# housing a segment never names. Each text is read up to ``_TEXT_CAP`` characters.

_TEXT_SEGMENT = re.compile(
    r"(?<=[.!?;])\s+|(?<=[.!?]['\"\u2019\u201d])\s+|\s*;\s*|\s+[-\u2013\u2014\u2022\u00b7|]\s+|\s*\|\s*|\s*\u00b7\s*"
)
_TEXT_PIECE = re.compile(r",\s+")
# each text is read up to this many characters: the reading is linear in it, not instant
_TEXT_CAP = 4000
_NEAR_NOUN = 160
# "travel support", "travel allowance": some help with travel, not all of it
_TEXT_SOME = re.compile(r"^\s*(?:support|allowance|grants?|awards?|stipends?)\b", re.IGNORECASE)
_TEXT_FUNDS = re.compile(
    r"stipend|honorari|[$\u00a3\u20ac]\s?\d|\bpa(?:y|ys|ying|id)\b|\bplus\b|\bfree\b|\bcover\w*"
    r"|\bprovided?\b|\bprovides\b|\binclud\w*|\breimburs\w*|\bfunded\b|\boffer\w*"
    r"|\breceiv\w*|\bgives?\b|\bper\s+diem\b",
    re.IGNORECASE,
)
# words that say money is given only when they stand beside the noun, in its comma piece
# ("travel grants", "housing allowance"), not anywhere in the segment ("Support the
# front desk by booking ... travel")
_TEXT_FUNDS_NEAR = re.compile(
    r"\b(?:allowances?|funding|subsid\w*|support|grants?|awards?|bursar\w*|scholarships?)\b",
    re.IGNORECASE,
)
_TEXT_NOUNS: dict[str, re.Pattern[str]] = {
    "travel": re.compile(
        r"\b(?:travel|airfare|air\s+tickets?|flights?|transportation|transport|round[-\s]trip)\b",
        re.IGNORECASE,
    ),
    "housing": re.compile(
        r"\b(?:housing|lodging|accommodations?|dorm(?:itory)?(?:\s+rooms?)?|room\s+and\s+board"
        r"|hotel(?:\s+rooms?)?|(?:single|double|shared|furnished)\s+rooms?)\b",
        re.IGNORECASE,
    ),
    "stipend": re.compile(
        # a travel or housing stipend is travel or housing; a paid internship, job or program
        # is a wage ("Pure job salaries are not funded perks")
        r"(?<!travel\s)(?<!housing\s)(?<!relocation\s)(?<!meal\s)\bstipends?\b"
        r"|\bhonorari(?:um|a)\b"
        # ("paid for by the fellowship" pays for something else)
        r"|\b(?<![-\w])(?:paid|funded)(?!\s+(?:for\s+)?by\b)\s+(?:[\w-]+\s+){0,3}(?:fellowships?|research"
        # "paid research experience" and "a paid research internship" (a wage) are no stipend
        r"(?!\s+experience)(?![/\w-]*(?:,?\s+[\w-]+){0,3}\s+(?:internships?|positions?|jobs?|roles?"
        r"|assistant\w*|work|employment|opportunit\w*)\b)"
        r"|residenc(?:y|ies)|placements?|seminars?|schools?)\b"
        r"|\bpa(?:ys|ying)\s+(?:a\s+|an\s+|about\s+|approximately\s+|up\s+to\s+|from\s+)?"
        r"[$\u00a3\u20ac]\s?\d",
        re.IGNORECASE,
    ),
}
_PAYER = r"(?:students?|participants?|fellows?|applicants?|attendees?|interns?|scholars?|you|they)"
# just before the noun in its comma piece: "no travel", "no airfare", "not eligible
# for the stipend", "optional support to travel", "self-funded"
_TEXT_NOT_BEFORE = re.compile(
    r"\b(?:not|no|never|nothing|without|unable|cannot|optional|self|may|might|could|own"
    r"|possibl[ey]"
    r"|responsib\w*)\b|n't\b|\bout\s+of\s+pocket\b"
    # travel that is a duty: "The job involves travel to harbors"
    r"|\b(?:involv\w*|requir\w*|entails?)\s+(?:some\s+|frequent\s+|occasional\s+)?$"
    # the applicant pays ("Students pay for housing and travel", "Students will need to cover
    # their own airfare"), or travels: a subject right before the noun makes it a verb
    # ("Fellows travel to Berkeley")
    rf"|\b{_PAYER}\s+(?:(?:must|will|should|are\s+expected\s+to|(?:will\s+)?(?:need|have)\s+to)"
    r"\s+)?(?:pay|cover|fund)\w*\b"
    rf"|\b{_PAYER}\s+(?:(?:must|will|should|may|can)\s+)?$",
    re.IGNORECASE,
)
# after the noun in its comma piece: "are not covered", "only for graduate fellows", ": none"
_TEXT_NOT_AFTER = re.compile(
    r"\b(?:not|never|unable|cannot|only|optional|none|own|responsib\w*|inferred)\b|n't\b"
    r"|\bout\s+of\s+pocket\b|\bself[-\s](?:paid|funded|financed)\b"
    # someone else pays: "Travel is paid by the team", "paid by participants"
    rf"|\bpaid\s+(?:for\s+)?by\s+(?:the\s+|each\s+|your\s+|their\s+)?(?:teams?|{_PAYER})\b"
    r"(?!\s+(?:program|programme|fund|foundation|initiative|office)\b)",
    re.IGNORECASE,
)
# a denial that governs a whole list ("no fee, lodging or travel help listed", "not
# flights, boats or meals", "Airfare, housing and meals not covered"): no item in it
# is given, unless a giving word stands right before it ("and free housing, travel not
# mentioned"); a list item never spans a giving word ("Housing provided, flights not covered")
# or a clause's conjunction ("not airfare or hotels, so travel is partial")
_LIST_WORD = (
    r"(?:(?!(?:provided|covered|included|paid|funded|free|offered|reimbursed|given|and|or"
    r"|so|but|which|that|while|because|though|although|yet|then)\b)"
    r"[\w$-]+)"
)
_LIST_ITEM = rf"(?:{_LIST_WORD}\s+){{0,2}}{_LIST_WORD}"
_LIST_SEP = r"(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or|&)\s+)"
_LIST_DENIED = re.compile(
    # (at most nine items: the reading stays linear in the text)
    rf"\b(?:no|not)\s+{_LIST_ITEM}(?:{_LIST_SEP}{_LIST_ITEM}){{1,8}}"
    rf"|{_LIST_ITEM}(?:{_LIST_SEP}{_LIST_ITEM}){{0,8}}\s+(?:(?:is|are|was|were)\s+)?(?:\w+\s+)?"
    r"(?:not|never)\s+(?:been\s+|be\s+)?(?:\w+\s+)?(?:covered|provided|included|paid|funded"
    r"|stated|mentioned|verified|offered|reimbursed|itemi[sz]ed|listed|given)\b",
    re.IGNORECASE,
)
_GIVEN_RIGHT_BEFORE = re.compile(
    r"\b(?:free|paid|funded|subsidi[sz]ed|complimentary|covered)\s+(?:[\w-]+\s+)?$", re.IGNORECASE
)
# a fee, tuition, cost or charge the applicant pays that "includes" or "covers" housing: the fee
# is the subject ("The program fee covers housing", "Tuition is $4,000, which includes
# housing", "The $5,000 cost includes housing"), or the perk is "included in" or "covered by"
# it ("Housing is included in the program fee"), or the applicant pays it ("paid by
# participants"); a fee that is one of the things paid for ("Tuition, housing and travel are
# covered") is no such fee, and nor is one there is none of ("No program fee")
_FEE = r"(?:fees?|tuition|costs?|charges?|price)"
# a fee or a ticket to attend (not an air, plane, flight, train or bus ticket: that is travel)
# that includes the perk: "a standard ticket of EUR 310-350 included lodging"
_FEE_COVERING = (
    r"(?:fees?|tuition|costs?|charges?|price"
    r"|(?<!air\s)(?<!plane\s)(?<!flight\s)(?<!train\s)(?<!bus\s)tickets?)"
)
_CASH = r"[$\u00a3\u20ac]\s?\d"
_COVERS = r"[^.;]{0,40}?\b(?:includ\w*|cover\w*)"
_TEXT_FEE_COVERS = re.compile(
    rf"\b{_FEE}(?:\s+(?:is|of|are|costs?|runs?)\s+(?:about\s+|approximately\s+|around\s+)?"
    r"[$\u00a3\u20ac]\s?[\d,.]+(?:\s+\w+)?)?(?:,?\s*which)?\s+(?:includes?|covers?)\b"
    r"|\b(?:includ\w*|cover\w*)\s+(?:in|by|with)\s+(?:the\s+|your\s+|their\s+|a\s+|an\s+)?"
    rf"(?:[$\u00a3\u20ac]\s?[\d,.]+\s+)?(?:[\w-]+\s+){{0,2}}?{_FEE}\b(?!-)"
    # "paid by participants", not "paid by the Scholars Program" or "by the scholarship"
    rf"|\bpaid\s+(?:for\s+)?by\s+(?:the\s+|each\s+)?{_PAYER}\b"
    r"(?!\s+(?:program|programme|fund|foundation|initiative|office)\b)"
    # an amount the applicant pays that includes the perk: "Fee: $500 (includes housing)", "A
    # $1,000 deposit covers housing", "Participants pay $3,000, which covers housing", "The
    # program is $4,500 and includes housing"
    rf"|\b(?:{_FEE_COVERING}|deposits?)\b[^.;$\u00a3\u20ac]{{0,20}}{_CASH}{_COVERS}"
    rf"|{_CASH}[\d,.]*\s+(?:\w+\s+)?(?:{_FEE_COVERING}|deposits?)\b{_COVERS}"
    rf"|\b{_PAYER}\s+(?:must\s+|will\s+)?pay\s+(?:about\s+|approximately\s+)?{_CASH}{_COVERS}"
    r"|\b(?:program|programme|course|school|camp|session|trip|it)\s+(?:is|costs?)\s+"
    rf"(?:about\s+|approximately\s+|around\s+)?{_CASH}{_COVERS}",
    re.IGNORECASE,
)
# what something costs ("The program costs $4,000 and includes housing"): a fee unless a funder's
# word (``_TEXT_STRONG``) says the cost is paid ("Travel that costs $2,000 is covered by the
# grant")
_TEXT_COSTS = re.compile(
    rf"^[^,;]*?\b(?:costs?|runs?)\s+(?:about\s+|approximately\s+|around\s+)?{_CASH}",
    re.IGNORECASE,
)
_PRICE_LEAD = (
    r"(?:about\s+|approximately\s+|around\s+|roughly\s+|an\s+estimated\s+|estimated\s+at\s+)?"
)
# the price of housing or travel, not help with it: "Housing is $1,200 per month", "Room and
# board: $2,400", "Airfare is approximately $800", "Students contribute $1,500 toward housing",
# "Dorm rooms are $45/night": a cost unless a funder's word (``_TEXT_STRONG``) is in the segment
_PRICE_AFTER = re.compile(
    r"^\s*(?:\([^)]*\)\s*)?(?:(?:that|which)\s+)?(?::|[-\u2013\u2014]|is|are|costs?|runs?"
    r"|at|will\s+(?:cost|run|be)|(?:is|are)\s+priced\s+at|fees?(?:\s+(?:is|of))?\s*:?)\s*"
    rf"{_PRICE_LEAD}{_CASH}",
    re.IGNORECASE,
)
_PRICE_BEFORE = re.compile(
    rf"(?:contribut\w*|charg\w*|\b{_PAYER}\s+(?:must\s+|will\s+)?pay\w*)\s+{_PRICE_LEAD}"
    rf"(?:an?\s+)?{_CASH}[\d,.]*(?:\s+\w+)?\s+(?:toward|towards|for)\s+(?:the\s+|their\s+"
    r"|your\s+)?$",
    re.IGNORECASE,
)
# housing or travel on top of a fee: "a fee ($1,800-2,300 plus housing)"
_FEE_PLUS = re.compile(
    rf"\b{_FEE}\b[^,;.$\u00a3\u20ac]{{0,30}}{_CASH}[\d,.\s\u2013-]*plus\s+$", re.IGNORECASE
)
# an amount right before the noun that is no help's ("$800 round-trip", not "$500 travel grant")
_CASH_BEFORE = re.compile(
    rf"\b(?:is|are|costs?|runs?|about|approximately|around|roughly|at)\s+{_CASH}[\d,.]*\s+$",
    re.IGNORECASE,
)
_HELP_AFTER = re.compile(
    r"^\s*(?:support|allowances?|grants?|awards?|stipends?|funding|reimburs\w*|subsid\w*"
    r"|bursar\w*|scholarships?)\b",
    re.IGNORECASE,
)
# a fee the applicant pays, stated anywhere in the item ("Tuition: $4,500", "$4,500 tuition",
# "Students pay tuition"): housing or travel the item gives only "included" or "provided" may
# be what that fee buys, so it counts only with a funder's word (``_TEXT_STRONG``)
_PAID_FEE = re.compile(
    rf"\b(?P<f1>{_FEE})\s*:?\s*(?:is\s+|of\s+|are\s+)?(?:about\s+|approximately\s+)?"
    r"(?P<c1>[$\u00a3\u20ac]\s?[\d,.]+)"
    r"|(?P<c2>[$\u00a3\u20ac]\s?[\d,.]+)\s+(?:\w+\s+)?"
    rf"(?P<f2>{_FEE})\b"
    rf"|\b{_PAYER}\s+(?:must\s+|will\s+)?pay\s+(?:the\s+|a\s+|an\s+)?(?:[\w-]+\s+)?"
    rf"(?P<f3>{_FEE})\b",
    re.IGNORECASE,
)
# a fee that buys no housing or travel: to apply, to register, a ticket, a lab, a deposit, an
# extra, or the price of the housing or travel itself ("$1,200 housing fee")
_SMALL_FEE = re.compile(
    r"\b(?:application|applying|registration|register|ticket|lab|laboratory|deposit|excursions?"
    r"|late|admission|processing|activit(?:y|ies)|materials?|parking|submission|entry|transcript"
    r"|membership|optional|refundable|housing|lodging|room|dorm|travel|meals?|board|airfare"
    r"|visa|insurance)\W*$",
    re.IGNORECASE,
)


def _priced(text: str) -> bool:
    """Whether ``text`` states a fee the applicant pays that may buy housing or travel: tuition
    or a program's fee or cost, not an application, registration, ticket or lab fee, an
    optional extra, a $0 fee, or one paid for by a scholarship (``_FEE_PAID_FOR``)."""
    if _FEE_PAID_FOR.search(text):
        return False
    for m in _PAID_FEE.finditer(text):
        noun = next(g for g in ("f1", "f2", "f3") if m[g])
        if _SMALL_FEE.search(text, max(0, m.start(noun) - 30), m.start(noun)):
            continue
        cash = m["c1"] or m["c2"]
        if cash and not re.search(r"[1-9]", cash):
            continue  # "Registration fee: $0"
        return True
    return False


_FEE_PAID_FOR = re.compile(
    r"\b(?:cover\w*|waive\w*|reimburs\w*|free|scholarships?|fellowships?|stipends?|awards?"
    r"|grants?|paid\s+(?:for\s+)?by)\b",
    re.IGNORECASE,
)
_COVERED_BY = (
    r"covered\s+by\s+(?:the\s+)?(?:program\w*|fellowship|scholarship|grant|award|organi[sz]\w+"
    r"|host|university|school|sponsor\w*)"
)
_TEXT_STRONG = re.compile(
    r"\b(?:free|no[-\s](?:cost|charge)|at\s+no|reimburs\w*|scholarships?|grants?|stipends?|awards?"
    r"|allowances?|bursar\w*|subsid\w*|fully\s+funded|funded\s+by|paid\s+(?:for\s+)?by"
    rf"|{_COVERED_BY})\b",
    re.IGNORECASE,
)
# a cost a funder covers ("Travel that costs $2,000 is fully covered by the grant") is no fee
_FUNDER_COVERS = re.compile(rf"\b{_COVERED_BY}\b", re.IGNORECASE)
# a fee there is none of: "No program fee", "free of charge", "tuition-free"
_NO_FEE = re.compile(
    rf"\b(?:no|free|zero|without|waived)\s+(?:[\w-]+\s+)?{_FEE}\b|\b{_FEE}[-\s]free\b"
    rf"|\b{_FEE}\s+(?:is|are)\s+(?:waived|free)\b",
    re.IGNORECASE,
)
# help one may be given ("may receive a travel stipend", "apply early for travel support"):
# some help with travel, not a denial
_TEXT_MAY_GET = re.compile(
    r"\b(?:(?:may|might|could|can)\s+(?:also\s+)?(?:receive|get|be\s+eligible\s+for"
    r"|qualify\s+for|apply\s+for|request)|apply\s+(?:\w+\s+)?for)"
    r"(?:\s+(?:a|an|some|partial|limited))?\s*$",
    re.IGNORECASE,
)
# help one may apply for elsewhere ("from their home institution", "offered by other
# organizations"), or that only another group may get ("Graduate students may apply for
# travel support"), or that is denied ("cannot apply for travel grants"): no help with travel
_TEXT_DENIED = re.compile(r"\b(?:not|no|never|unable|cannot)\b|n't\b", re.IGNORECASE)
_OUTSIDE_FUNDER = re.compile(
    r"\b(?:home|own|their|your|his|her)\s+(?:institution|universit\w*|school|college|department"
    r"|campus)s?\b|\bother\s+(?:organi[sz]ations?|sources?|funders?)\b|\bexternal\b"
    r"|\belsewhere\b|\boutside\s+(?:sources?|funding|funders?|organi[sz]ations?)\b"
    r"|\bthird[-\s]part\w*\b|\bseparately\b",
    re.IGNORECASE,
)
# a funder named after the noun that is not the program ("travel support from the Halden
# program", "travel grants through their dean's office"); "from the program" is the program's
_FUNDER_AFTER = re.compile(
    r"^[^.;]{0,40}?\b(?:from|through|via|offered\s+by|provided\s+by|by)\s+(?!(?:the\s+|this\s+"
    r"|our\s+)?(?:program\w*|fellowship|scholarship|organi[sz]ers?|conference|institute|summit"
    r"|workshop|school|host|initiative)\b)",
    re.IGNORECASE,
)
# help that is rare or limited, later in the segment ("but it is rarely granted")
_MAY_NOT = re.compile(
    r"\b(?:not|never|rarely|seldom|unlikely|only|limited|cannot|few)\b|n't\b", re.IGNORECASE
)
_UNDERGRAD = re.compile(
    r"\bundergrad\w*|\bfirst[-\s]years?\b|\bfreshm[ae]n\b|\bsophomores?\b|\bjuniors?\b"
    r"|\bseniors?\b|\bcollege\s+students?\b",
    re.IGNORECASE,
)
_OTHER_GROUP = re.compile(
    r"\b(?:graduate|grad|ph\.?\s?d\.?|doctoral|master'?s|postdoc\w*|faculty)\b", re.IGNORECASE
)
# a grant program's travel track ("Small grants ..., with a Travel for Learning track"): some
# help with travel
_TRAVEL_TRACK = re.compile(
    r"^\s+(?:for|grants?|funding|support|awards?)\b[\w\s-]{0,40}?\b(?:track|category|stream"
    r"|strand)\b",
    re.IGNORECASE,
)
_GRANTS = re.compile(r"\b(?:grants?|funding)\b", re.IGNORECASE)
# housing "available" (on site, at a cost) is not housing given
_TEXT_ON_OFFER = re.compile(r"\b(?:available|optional)\b", re.IGNORECASE)
# "a stipend for an unpaid internship": the internship is unpaid, the stipend is not
_UNPAID_ROLE = re.compile(
    r"\bunpaid\s+(?:or\s+low-paid\s+)?(?:[\w-]+\s+){0,2}(?:internships?|research|positions?"
    r"|roles?|work)\b",
    re.IGNORECASE,
)
_TEXT_TRAVEL_NONE = re.compile(
    r"\b(?:travel|transportation|airfare|flights?|accommodation)\b[^.;]{0,50}\bnot\s+"
    r"(?:be\s+)?included\b"
    r"|\b(?:pay|cover)\w*\s+(?:for\s+)?(?:their|your|his|her)\s+own\s+(?:travel|transportation"
    r"|airfare|flights?)\b"
    r"|\bpay\w*\s+(?:for\s+)?(?:the\s+)?(?:travel|transportation|airfare|flights?)\s+(?:yourself"
    r"|themselves|out\s+of\s+pocket)\b"
    r"|\bno\s+(?:\w+\s+){0,2}(?:travel|transportation|airfare|flights?)\b"
    r"(?!\s+(?:is\s+)?(?:required|needed|necessary))"
    # "No airfare listed", "no travel or housing stated": the text does not say, so unknown
    r"(?![^.;]{0,40}\b(?:listed|stated|found|mentioned|specified|noted|given)\b)"
    r"|\bunable\s+to\s+provide\b[^.;]{0,40}\b(?:travel|transportation)\b",
    re.IGNORECASE,
)
_TEXT_FULL = re.compile(
    # "paid membership dues" pays for nothing
    r"\b(?:cover\w*|paid(?!\s+(?:membership|dues|fees?|tuition))|pays?|provided|free|reimbursed|fully|includ\w*)\b|\bround[-\s]trip\b",
    re.IGNORECASE,
)
_TEXT_DENIES = re.compile(
    r"\b(?:not|no|never|unpaid|without|unable|cannot|only|volunteer)\b|n't\b", re.IGNORECASE
)
# a segment that doubts, denies or limits its own claim ("travel/lodging help is unverified",
# "nothing says travel is paid", "formerly reimbursed", "excludes stipends", "except transport",
# "must show booked rooms", "from memory", "(recalled)", "historically", "probably", "past
# editions", "no airfare ... mentioned", "third parties report") claims nothing,
# and a kind it names is claimed by no other segment either (``text_perks``): when in doubt,
# no funding is shown
_TEXT_DOUBT = re.compile(
    r"\b(?:unverified|unconfirmed|not\s+stated|nothing\s+says|from\s+memory|recalled|formerly"
    r"|excludes?"
    r"|except|requires\s+proof\s+of|historic(?:al(?:ly)?)?|probably|reportedly|implies"
    r"|previous(?:ly)?|past\s+(?:editions?|cycles?|years?|cohorts?)|older\s+page)\b"
    r"|\bno\b[^.;]{0,80}\bmentioned\b|\breports?\b",
    re.IGNORECASE,
)
# travel help that is limited ("part of the airfare", "up to EUR 150", "50%", "at most
# $300", "only while funds remain", "for most participants") is never "full"
_TEXT_LIMITED = re.compile(
    r"\b(?:half|capped|caps?|up\s+to|at\s+most|partial\w*|only|most)\b|%", re.IGNORECASE
)


# an aside that doubts only an amount ("(amounts not stated)") leaves the rest of its segment
_ASIDE_AMOUNT = re.compile(r"\b(?:amounts?|sums?|rates?|values?)\b", re.IGNORECASE)


def _undoubted(segment: str) -> tuple[str | None, set[str]]:
    """``segment`` with its doubting asides cut out, or None when it doubts itself (a doubt
    outside an aside, or an aside that doubts neither an amount nor a named kind: "(deep
    research, unverified)"); and the perk kinds its doubts name ("(travel/lodging coverage
    unverified)": travel and housing)."""
    named: set[str] = set()
    whole = False

    def cut(m: re.Match[str]) -> str:
        nonlocal whole
        if not _doubted(m[1]) or _ASIDE_AMOUNT.search(m[1]):
            return m.group(0)
        kinds = {k for k, pattern in _TEXT_NOUNS.items() if pattern.search(m[1])}
        named.update(kinds)
        whole = whole or not kinds
        return ""

    kept = _ASIDE.sub(cut, segment).strip()
    # an amount's aside stays in the text (its comma piece reads it), but doubts nothing else
    bare = _ASIDE.sub(lambda m: "" if _ASIDE_AMOUNT.search(m[1]) else m.group(0), kept)
    if whole or _doubted(bare):
        named.update(k for k, pattern in _TEXT_NOUNS.items() if pattern.search(kept))
        return None, named
    return kept, named


def _doubted(segment: str) -> bool:
    """Whether a segment doubts, denies or limits what it says (``_TEXT_DOUBT``, ``_UNSURE``,
    ``_NOTE_HEDGE``)."""
    return bool(
        _TEXT_DOUBT.search(segment) or _UNSURE.search(segment) or _NOTE_HEDGE.search(segment)
    )


def _segments(texts: Iterable[str | None]) -> list[str]:
    out: list[str] = []
    for text in texts:
        if text:
            flat = " ".join(text[:_TEXT_CAP].split())
            out += [s.strip() for s in _TEXT_SEGMENT.split(flat) if s.strip()]
    return out


class _Segment:
    """One segment, read once: its text with unpaid roles blanked out, its comma pieces'
    bounds, and whether it says money is given."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.blank = _UNPAID_ROLE.sub(lambda u: " " * len(u.group(0)), text)
        commas = list(_TEXT_PIECE.finditer(self.blank))
        self.starts = [0, *(c.end() for c in commas)]
        self.stops = [*(c.start() for c in commas), len(text)]
        self.funds = bool(_TEXT_FUNDS.search(text))
        unfeed = _NO_FEE.sub(" ", text)
        self.strong = bool(_TEXT_STRONG.search(text))
        self.fee = not _FUNDER_COVERS.search(text) and bool(
            _TEXT_FEE_COVERS.search(unfeed) or (_TEXT_COSTS.search(unfeed) and not self.strong)
        )
        self.full = bool(
            _TEXT_FULL.search(text) and not _PARTIAL.search(text) and not _TEXT_LIMITED.search(text)
        )
        self.denied = [
            d.span()
            for d in _LIST_DENIED.finditer(text)
            if not d.group(0).lower().startswith(("no ", "not "))
            or re.search(r"\bor\b", d.group(0))
        ]

    def piece(self, start: int, end: int) -> tuple[str, str]:
        """The text before and after ``[start:end]`` within its comma piece."""
        lo = self.starts[bisect_right(self.starts, start) - 1]
        hi = self.stops[bisect_left(self.stops, end)]
        # the words near the noun decide (a run-on piece is read only near it)
        lo, hi = max(lo, start - _NEAR_NOUN), min(hi, end + _NEAR_NOUN)
        return self.blank[lo:start], self.blank[end:hi]


# travel help with a stated cap or amount: what the text denies is the rest, not the help
_CAPPED = re.compile(
    rf"\bpartial\w*\b|{_CASH}[\d,.]*\s+(?:travel\s+)?(?:stipends?|allowances?|grants?|awards?"
    r"|reimbursements?)\b",
    re.IGNORECASE,
)
# a denial that is another funder's ("applicants whose departments provide no money for travel"): it
# says nothing of the program's own help
_OTHERS_NONE = re.compile(
    r"\b(?:institutions?|universit(?:y|ies)|schools?|colleges?|departments?|employers?)\s+"
    r"(?:\w+\s+)?(?:offer|provide|give|ha(?:s|ve))\w*\s+no\b",
    re.IGNORECASE,
)
# a stipend that pays for housing or travel ("a $3,100 stipend for travel and rooms"): the
# stipend is the help, so travel is partial and housing is not given beside it
_STIPEND_COVERS = re.compile(
    r"\bstipends?\s+(?:(?:is\s+|are\s+)?(?:meant\s+|intended\s+)?to\s+cover|covers?)\b"
    r"[^.;]{0,80}$",
    re.IGNORECASE,
)


_APPLY_SEPARATELY = re.compile(r"\bapply\s+separately\b", re.IGNORECASE)
# a travel denial that names separate grants ("not covered (separate ... grants exist)") is the
# program's own word on travel: another segment's offer is one of those separate grants
_SEPARATE = re.compile(r"\bseparate\b", re.IGNORECASE)


def _noun_perk(kind: str, seg: _Segment, m: re.Match[str]) -> Perk | None:
    """The perk a noun in a funding segment gives, or "none" for travel the text denies; None
    when the words around it deny or limit it without saying travel is not paid for."""
    before, after = seg.piece(m.start(), m.end())
    quote = clip(seg.text, m.start(), m.end())
    piece = before + m.group(0) + after
    by_stipend = kind in ("travel", "housing") and bool(
        _STIPEND_COVERS.search(seg.text, 0, m.start())
    )
    if kind == "travel" and (_TRAVEL_NONE.search(piece) or _TEXT_TRAVEL_NONE.search(piece)):
        if _CAPPED.search(piece) and not _TEXT_NOT_BEFORE.search(before):
            # "a $350 travel grant (costs beyond it are not covered)"
            return Perk("travel", quote, "catalogue", value="partial")
        if _OTHERS_NONE.search(before):
            return None
        return Perk("travel", quote, "catalogue", value="none")
    if by_stipend:
        # "a $3,100 stipend for travel and rooms ...": the stipend is the only money
        return Perk("travel", quote, "catalogue", value="partial") if kind == "travel" else None
    if kind == "travel" and _APPLY_SEPARATELY.search(before):
        return None  # "Students can apply separately to a ... Travel Award": not this program's
    may_get = kind == "travel" and bool(_TEXT_MAY_GET.search(before))
    rest = seg.text[m.end() :]
    if may_get and (
        _TEXT_DENIED.search(before)
        or (_OTHER_GROUP.search(before) and not _UNDERGRAD.search(before))
        or _OUTSIDE_FUNDER.search(seg.text)
        or _FUNDER_AFTER.match(rest)
        or _MAY_NOT.search(rest)
    ):
        return None  # "cannot apply for travel grants", "... from their home institution"
    priced = bool(
        _PRICE_AFTER.match(after)
        or _PRICE_BEFORE.search(before)
        or (_CASH_BEFORE.search(before) and not _HELP_AFTER.match(after))
    )
    if kind in ("housing", "travel") and priced and not seg.strong:
        return None  # "Housing is $1,200 per month"
    if kind in ("housing", "travel") and _FEE_PLUS.search(before):
        return None  # "a fee ($1,800-2,300 plus housing)"
    if any(lo <= m.start() and m.end() <= hi for lo, hi in seg.denied) and not (
        _GIVEN_RIGHT_BEFORE.search(before)
    ):
        return None  # "no fee, lodging or travel help listed"
    some = may_get
    if (_TEXT_NOT_BEFORE.search(before) and not some) or _TEXT_NOT_AFTER.search(after):
        return None
    if kind == "housing" and _TEXT_ON_OFFER.search(after):
        return None
    if seg.fee and kind != "stipend":  # "Tuition is $4,000, which includes housing"
        return None
    track = kind == "travel" and bool(_TRAVEL_TRACK.match(after) and _GRANTS.search(seg.text))
    if not (seg.funds or _TEXT_FUNDS_NEAR.search(piece) or track):
        return None
    if kind == "travel":
        value = "partial" if some or track or not seg.full or _TEXT_SOME.search(after) else "full"
        return Perk("travel", quote, "catalogue", value=value)
    amount = _money(piece) if kind == "stipend" else None
    return Perk(kind, quote, "catalogue", amount=amount)


# a segment that quotes a page verbatim ("'The society will cover lodging.'") is the page's own
# word: a doubt in another segment does not veto it
_QUOTED = re.compile("^['\"\u2018\u201c]")


def text_perks(item: Opportunity) -> tuple[Perk, ...]:
    """The perks the item's own text states (description, eligibility, cadence, evidence quote;
    see above), each with the verbatim segment it rests on and ``by`` "catalogue"."""
    found: dict[str, Perk] = {}
    segments = _segments((item.description, item.eligibility, item.cadence, item.evidence_quote))
    priced = any(_priced(_NO_FEE.sub(" ", s)) for s in segments)

    def bought(perk: Perk, segment: str) -> bool:
        """Whether ``perk`` may be what the item's fee buys ("Tuition: $4,500; housing
        included")."""
        return (
            priced
            and perk.kind in ("housing", "travel")
            and perk.value != "none"
            and not _TEXT_STRONG.search(segment)
        )

    sure: list[str] = []
    unsure: set[str] = set()  # the kinds a doubt names: no segment claims them
    for segment in segments:
        kept, named = _undoubted(segment)
        unsure |= named
        if kept:
            sure.append(kept)
    kept_none: dict[str, Perk] = {}  # travel denials that name separate grants: they win
    fee_travel = False  # a fee that buys travel ("The fee includes ... international flights")
    for segment in sure:
        seg = _Segment(segment)
        fee_travel |= seg.fee and bool(_TEXT_NOUNS["travel"].search(segment))
        read: set[str] = set()  # kinds whose nouns this segment names (and the reader judged)
        for kind, pattern in _TEXT_NOUNS.items():
            for m in pattern.finditer(segment):
                read.add(kind)
                perk = _noun_perk(kind, seg, m)
                doubted = kind in unsure and not _QUOTED.match(segment)
                if perk is not None and (bought(perk, segment) or doubted):
                    perk = None
                if (
                    perk is not None
                    and kind == "travel"
                    and perk.value == "none"
                    and _SEPARATE.search(segment)
                ):
                    kept_none[kind] = perk
                had = found.get(kind)
                if perk is not None and (had is None or (had.value == "none" != perk.value)):
                    found[kind] = perk
        if _TEXT_DENIES.search(segment):
            continue
        for perk in code_perks([segment]):
            if (
                perk.kind not in found
                and perk.kind not in read
                and perk.kind not in unsure
                and perk.kind != "stipend"
                and not bought(perk, segment)
            ):
                limited = perk.value == "full" and _TEXT_LIMITED.search(segment)
                value = "partial" if limited else perk.value
                found[perk.kind] = replace(perk, by="catalogue", value=value)
    found.update(kept_none)
    travel = found.get("travel")
    if fee_travel and travel is not None and travel.value == "none":
        # the fee pays some travel, so another segment's denial of one leg is not "no travel"
        del found["travel"]
    return tuple(found[k] for k in PERK_KINDS if k in found)


# ---- the site's assessment ----------------------------------------------------------------

_CATALOGUE_STANDING = {
    "yes": Standing(4, "the catalogue entry says first-years can apply", None, "catalogue"),
    "no": Standing(1, "the catalogue entry says first-years cannot apply", None, "catalogue"),
}


def _confidence(reading: PageReading | None) -> str:
    if reading is None or reading.provenance != "page":
        return "low"
    stood = reading.standing is not None and bool(reading.standing.quote)
    if reading.deadline is None and not stood:
        return "low"  # a page that was read but gave no deadline or first-year quote
    bys = {reading.deadline_by, *(f.by for f in reading.facts)}
    bys |= {p.by for p in reading.perks}
    if reading.standing is not None:
        bys.add(reading.standing.by)
    return "medium" if "ai" in bys else "high"


def _citizenship(facts: Iterable[Fact]) -> tuple[str | None, str | None]:
    for fact in facts:
        if fact.kind == "citizenship":
            return fact.tag, fact.quote
    return None, None


def _catalogue_standing(item: Opportunity) -> Standing:
    """A standing from the curated entry (first_year, then its eligibility text; a sentence that
    hedges or doubts itself is left out)."""
    text = item.eligibility or ""
    # a sentence that hedges or doubts itself decides nothing ("Whether a first-year can apply
    # is unclear", "Open to first-years (unverified)"), as in ``_text_standing``
    sentences = [
        s
        for s in re.split(r"(?<=[.;!?])\s+", text)
        if s.strip()
        and not _year_hedged(_aside_doubt(s)[0])
        and not _CLAIM_UNSURE.search(s)
        and _aside_doubt(s)[1] is None
    ]
    read = code_standing(sentences, "unclear", None)
    if read is not None and item.first_year not in ("yes", "no"):
        return Standing(read.score, read.reason, read.quote, "catalogue")
    if item.first_year == "yes" and read is not None and read.score == 5:
        return Standing(5, read.reason, read.quote, "catalogue")
    if item.first_year in _CATALOGUE_STANDING:
        return _CATALOGUE_STANDING[str(item.first_year)]
    return Standing(3, NOT_STATED, None, "catalogue")


# A curated entry's notes say what a page does not say ("first-years not addressed", "the page
# does not mention first-years") or hedge ("usually sophomores and up", "guides suggest
# 2nd/3rd-years", "excludes Class of 2030"): such a sentence decides nothing.
_NOTE_HEDGE = re.compile(
    r"\bnot\s+(?:\w+\s+)?(?:addressed|mentioned|mention|stated|specified|confirmed|verified|clear"
    r"|listed|known)\b|\b(?:does|do|did)(?:n't|\s+not)\s+(?:\w+\s+)?(?:mention|say|state|specify"
    r"|address|name|list)\b|\bnot\s+(?:\w+\s+)?(?:first|1st|freshm)"
    r"|\b(?:unclear|unknown|unverified|exclud\w*|usually|generally|typically|suggests?)\b",
    re.IGNORECASE,
)
# a class-year claim that is a past edition's, some sites', or conditional ("Second-years
# (historic)", "some hosts take first-years", "first-years only if a mentor agrees", "strong
# first-years also considered"): it decides nothing
_YEAR_HEDGE = re.compile(
    r"\bhistoric\b|(?:^|[;:,]\s*)(?:many|some)\s|\bonly\s+if\b|\balso\s+considered\b",
    re.IGNORECASE,
)


def _year_hedged(sentence: str) -> bool:
    """Whether a sentence hedges a class-year claim (``_NOTE_HEDGE``, ``_YEAR_HEDGE``)."""
    return bool(_NOTE_HEDGE.search(sentence) or _YEAR_HEDGE.search(sentence))


_EXCEPTIONAL = re.compile(
    r"\b(?:first[-\s]?years?|freshm[ae]n)\b[^.;]{0,60}\bexceptional\b", re.IGNORECASE
)
# a note that doubts its own class-year limit ("unclear whether a rising sophomore counts"):
# the limit is a stretch, not a "no" (hiding an open program costs more than showing a closed one)
_NOTE_DOUBT = re.compile(
    r"\b(?:ambiguous|ambiguity|unsure|uncertain|may\s+count|rising\s+sophomores?)\b", re.IGNORECASE
)


_ASIDE = re.compile(r"\s*\(([^()]*)\)")
# a sentence unsure of its own claim ("Confirm whether first-years can attend", "possibly
# eligible", "appears open"): never more than unsure (``_text_standing``)
_CLAIM_UNSURE = re.compile(
    r"\bconfirm\s+whether\b|\bpossibly\b|\bappears?\b|\bmay\s+be\s+eligible\b", re.IGNORECASE
)
# a class-year limit stated softly ("aimed at juniors; other years may be considered",
# "historically for third-years"): a long shot, not a "no"
_SOFT_LIMIT = re.compile(
    r"\bmay\s+be\s+considered\b|\bother\s+class\s+years\b|\bhistorically\b|\baimed\s+at\b"
    r"|\btailored\s+to\b",
    re.IGNORECASE,
)


_UNSURE = re.compile(
    r"\b(?:unclear|unknown|unverified|not\s+(?:stated|specified|clear))\b", re.IGNORECASE
)


def _doubts(text: str) -> bool:
    """Whether an aside only doubts ("unsure about first-years"), not states a limit."""
    return bool(_UNSURE.search(text) or _NOTE_DOUBT.search(text))


# what an aside is about: class years, or something else ("stipend amount unclear")
_ASIDE_YEARS = re.compile(
    r"\b(?:first|1st|second|2nd|third|3rd|fourth|4th|freshm\w*|sophomores?|juniors?|seniors?"
    r"|rising|class(?:\s+years?)?|undergrad\w*)\b",
    re.IGNORECASE,
)
_ASIDE_OTHER = re.compile(
    r"\b(?:stipend|amount|pay|salary|wage|deadline|dates?|fund\w*|housing|travel|costs?|fees?"
    r"|location|hours?|duration|award|format|remote|visa)\b",
    re.IGNORECASE,
)


def _aside_doubt(sentence: str) -> tuple[str, str | None]:
    """``sentence`` with its doubting asides blanked out (same length, so a quote from it maps
    back), and what they doubt: "years" (a class year), "self" (the sentence: "(unverified)"),
    or None (no doubt, or a doubt about something else: "(stipend amount unclear)")."""
    kind: str | None = None
    out = sentence
    for m in _ASIDE.finditer(sentence):
        if not _doubts(m[1]):
            continue
        out = out[: m.start()] + " " * (m.end() - m.start()) + out[m.end() :]
        if _ASIDE_YEARS.search(m[1]):
            kind = "years"
        elif kind is None and not _ASIDE_OTHER.search(m[1]):
            kind = "self"
    return out, kind


def _text_standing(item: Opportunity, reading: PageReading | None) -> Standing | None:
    """A standing from the item's own text, read with the page reader's rules (``code_facts``,
    ``first_year_of`` and ``code_standing``): its eligibility, its description and its
    class-year tags, in that order (a sentence beats a tag read from it, perhaps wrongly).
    A sentence that hedges (``_NOTE_HEDGE``) is left out, and so is a ";" clause admitting
    first-years "only in exceptional cases", which makes a "no" a long shot instead; so does a
    note that doubts its limit (``_NOTE_DOUBT``). An aside that doubts is left out of the
    reading (an aside about something else, "(stipend amount unclear)", changes nothing more);
    one that doubts the sentence or its class years makes a claim the entry doubts a 3 at most
    and a limit it doubts a 2, quoted as written, aside and all. Only a catalogue entry's tags count, and not
    one a page reading put there (``confirm._merge_restrictions``); a tag alone, with no
    sentence, and an AI-found item's own words are never a "no" (a long shot at most). None
    when nothing is stated."""
    from atelier.confirm import code_facts, first_year_of  # confirm imports this module

    texts = [t[:_TEXT_CAP] for t in (item.eligibility, item.description) if t]
    whole: list[str] = []
    # each ";" clause read, with the verbatim clause it stands for and what its aside doubts
    clauses: list[tuple[str, str, str | None]] = []
    for sentence in (s for t in texts for s in re.split(r"(?<=[.!?])\s+", t)):
        core, kind = _aside_doubt(sentence)
        if _year_hedged(core):
            continue
        whole.append(core)
        at = 0
        for part in core.split(";"):
            clauses.append((part, sentence[at : at + len(part)], kind))
            at += len(part) + 1
    split = [c.strip() for c, _o, _k in clauses]
    sentences = [c for c in split if c and not _EXCEPTIONAL.search(c)]
    facts = [f for s in sentences for f in code_facts(s)]
    read_tags = {f.tag for f in reading.facts} if reading is not None else set()
    curated = item.origin == "catalogue"
    tags = [
        Fact("years", r, r, "catalogue")
        for r in item.restrictions
        if curated and _YEAR_TAG.match(r) and r not in read_tags
    ]
    first, first_quote = first_year_of([*facts, *tags])
    read = code_standing(sentences, first, first_quote)
    if read is None:
        return None
    # the quote as written (aside and all), and what the entry's aside doubts of it
    quote, doubt_of = read.quote, None
    for core, verbatim, kind in clauses:
        i = core.find(quote) if quote else -1
        if quote and i >= 0:
            quote, doubt_of = verbatim[i : i + len(quote)].strip(), kind
            if kind is not None and core.rstrip().endswith(read.quote or ""):
                quote = verbatim.strip()  # the aside at its end is part of the claim
            break
    if doubt_of is not None and read.score >= 3:
        reason = "the entry doubts its own statement of the class years"
        return Standing(3, reason, quote, "catalogue")
    said = next(
        (s for t in texts for s in re.split(r"(?<=[.!?])\s+", t) if quote and quote in s), ""
    )
    if read.score > 3 and _CLAIM_UNSURE.search(said):
        return Standing(3, "the entry is unsure whether first-years can apply", quote, "catalogue")
    field = next((t for t in texts if said and said in t), "")
    # a sentence in the same field unsure of the class years ("Class-year limits are not
    # stated", "a current first-year ... possibly eligible") makes a limit a long shot
    unstated = any(
        (_UNSURE.search(core) or _CLAIM_UNSURE.search(core)) and _ASIDE_YEARS.search(core)
        for core in (_aside_doubt(s)[0] for s in re.split(r"(?<=[.!?])\s+", field))
    )
    if read.score == 1 and (_SOFT_LIMIT.search(said) or unstated):
        reason = "the entry's class-year limit is soft or unstated"
        return Standing(2, reason, quote, "catalogue")
    if read.score == 1:
        rare = next((o.strip() for c, o, _k in clauses if _EXCEPTIONAL.search(c)), None)
        if rare is not None:
            return Standing(2, "first-years only in exceptional cases", rare, "catalogue")
        if doubt_of == "years" or any(_NOTE_DOUBT.search(s) for s in whole):
            return Standing(2, "the entry doubts its own class-year limit", quote, "catalogue")
        if doubt_of == "self":
            reason = "the entry marks its own class-year limit unverified"
            return Standing(2, reason, quote, "catalogue")
        if read.quote in {t.quote for t in tags} - {f.quote for f in facts}:
            reason = "a class-year tag leaves out first-years (no sentence says so)"
            return Standing(2, reason, quote, "catalogue")
        if not curated:
            return Standing(2, read.reason, quote, "catalogue")
    return Standing(read.score, read.reason, quote, "catalogue")


def _deadline_note(item: Opportunity, reading: PageReading | None) -> str | None:
    """The note on the deadline's time: the reading's, when it is about the date shown."""
    if reading is None or item.deadline is None or reading.deadline != item.deadline:
        return None
    return reading.deadline_note


def _text_time(item: Opportunity, reading: PageReading | None) -> DeadlineTime | None:
    """The deadline's time as the item's own curated words state it (its evidence quote and
    its notes; ``text_deadline_time``), or None. Only a catalogue entry's evidence quote is
    curated: another item's is a model's, a hub's or a listing's words (its notes are read).
    An evidence quote that is the page reading's own quote is the reader's to time: a hub
    page's quote may give another program's time."""
    if item.deadline is None:
        return None
    read = {reading.deadline_quote, reading.closed_quote} if reading is not None else set()
    own = item.origin == "catalogue" and item.evidence_quote not in read
    quote = item.evidence_quote if own else None
    return text_deadline_time(item.deadline, (quote, item.cadence))


def _timing(
    item: Opportunity, reading: PageReading | None, usable: bool
) -> tuple[str | None, str | None, str | None]:
    """(deadline_at, deadline_text, deadline_note): the time the catalogue gives for the round
    shown, else the ``usable`` reading's instant when it
    read one for the date shown, else the instant the item's own words state, else the
    reading's note on the date (or the item's words' note on why there is no instant)."""
    stated = next((r.at for r in item.rounds if r.at and r.day == item.deadline), None)
    if stated is not None:  # the catalogue names the time of this round
        return stated, None, None
    note = _deadline_note(item, reading) if usable else None
    if (
        usable
        and reading is not None
        and item.deadline is not None  # an instant is only ever of the date the item shows
        and instant_from_iso(reading.deadline_at, item.deadline)
    ):
        return reading.deadline_at, reading.deadline_text, note
    told = _text_time(item, reading)
    if told is not None and told.at is not None:
        return told.at, told.text, told.note
    return None, None, note or (told.note if told is not None else None)


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def _same_site(url: str, page: str) -> bool:
    """Whether ``url`` is on the host of ``page`` (or a subdomain of it, or it of ``url``): a
    model's "official" page elsewhere is never shown as the program's source."""
    a, b = _host(url), _host(page)
    return bool(a and b) and (a == b or a.endswith(f".{b}") or b.endswith(f".{a}"))


def _perks(item: Opportunity, read: tuple[Perk, ...]) -> tuple[Perk, ...]:
    """The page reading's perks, plus the item's own text's for the kinds it does not decide."""
    return merge_perks(read, text_perks(item))


def assess(item: Opportunity, reading: PageReading | None) -> Assessment:
    """The site's assessment of ``item``: from its ``reading`` when there is one that read the
    page (or a web-enabled or deep-research reading), else from its catalogue entry."""
    usable = reading is not None and reading.unreadable is None
    standing = reading.standing if usable and reading is not None else None
    curated = item.first_year in ("yes", "no")
    if standing is not None and curated:
        # no reading (code or model) overrides the curator's yes/no (as with class-year tags)
        standing = standing if first_year_from(standing) == item.first_year else None
    if standing is None:
        standing = _catalogue_standing(item)
    if standing.score == 3 and not curated:
        standing = _text_standing(item, reading) or standing
    citizenship, cit_quote = _citizenship(reading.facts if usable and reading else ())
    perks = _perks(item, reading.perks if usable and reading is not None else ())
    provenance = reading.provenance if usable and reading is not None else "catalogue"
    deadline_at, deadline_text, deadline_note = _timing(item, reading, usable)
    source = None
    if reading is not None and usable:
        own = reading.source_url and _same_site(reading.source_url, reading.url)
        source = reading.source_url if own else reading.url
    return Assessment(
        open_score=standing.score,
        open_label=LABELS[standing.score],
        open_reason=standing.reason,
        open_quote=standing.quote,
        open_by=standing.by,
        provenance=provenance,
        confidence=_confidence(reading if usable else None),
        funded=funded(perks),
        perks=perks,
        deadline_at=deadline_at,
        deadline_text=deadline_text,
        deadline_note=deadline_note,
        citizenship=citizenship,
        citizenship_quote=cit_quote,
        source_url=source,
        unreadable=reading.unreadable if reading is not None else None,
    )
