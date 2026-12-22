"""Eligibility tags read deterministically from a program's own text.

Tags name class-year limits ("2nd–3rd years", or "preferred: ..." when the page only states a
preference), majors ("neuroscience majors"), mentor rules ("faculty mentor needed", "faculty
mentor submits the application") and citizenship. They are shown next to an item and never
filter or score it: the student decides whether to apply anyway (decided
2026-12-17; ``rank`` never reads ``restrictions``).

The rules are conservative: each sentence is read on its own, and a sentence that negates a
rule adds no limit for it. Class years a sentence excludes ("not open to", "not eligible",
"ineligible", "excluded", "never eligible", "should apply ... instead"), or that directly follow "except",
"other than" or "no", become "not open to: 4th years" (unless another sentence allows
them); a major or a mentor rule in such a sentence ("do not need to be Neuroscience majors",
"mentors are provided", "not required") adds nothing; citizenship that is "not required" reads
"US citizenship not required", "non-US citizens are ineligible" still means US citizens only,
and any other negated citizenship mention adds nothing. Class years and majors in a sentence
that states a preference ("preferred", "prioritizes", "encouraged", "ideal", "strongly
considered") read "preferred: 2nd–3rd years" or "preferred: biology majors"; a negated
preference ("not encouraged", "will not be prioritized") or a "priority deadline" adds nothing.
"Beyond their first year" and "the second or a later year" read as the years after ("2nd–4th
years"); a single class word names a year only after "must be" ("must be a sophomore or junior":
"2nd–3rd years"), never as a rank ("junior faculty", "a senior researcher"); a list of two or
more class words names every year in it ("any Freshman OR Sophomore OR Junior OR Senior":
"1st–4th years") unless it is a rank ("junior and senior researchers").
"""

import re
from dataclasses import replace

from atelier.models import Opportunity

_ORD = r"(?:first|second|third|fourth|1st|2nd|3rd|4th)"
_ORD_VALUE = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
}
_ONE = rf"{_ORD}(?:\s*-\s*(?:years?)?)?"
_SEP = r"(?:\s*(?:,|\band\b|\bor\b|&|\bto\b|\bthrough\b|–)\s*(?:(?:and|or)\s+)?)"
_YEARS = re.compile(
    rf"\b(?P<list>{_ONE}(?:{_SEP}{_ONE})*)\s*-?\s*(?P<yr>years?)\b"
    r"(?P<after>(?:\s+(?:uchicago|college|undergraduate|university(?:\s+of\s+chicago)?))*"
    r"\s+(?:students?|undergraduates?|majors?|in\s+the\s+college))?",
    re.IGNORECASE,
)
_ORD_WORD = re.compile(_ORD, re.IGNORECASE)
_CLASS = re.compile(
    r"(?<!high school )\b(?:(?P<grad>graduat(?:ing|ed))\s+)?(?:(?P<rising>rising)\s+)?"
    r"(?P<word>freshmen|sophomores?|juniors?|seniors?)\b",
    re.IGNORECASE,
)
_CLASS_VALUE = {"fresh": 1, "sopho": 2, "junio": 3, "senio": 4}
# "beyond their first year" (2nd–4th), "the second or a later year" (2nd–4th)
_LATER = re.compile(
    rf"\bbeyond\s+(?:their|your|his|her)\s+(?P<past>{_ORD})[\s-]+years?\b"
    rf"|\b(?P<start>{_ORD})(?:[\s-]+years?)?\s+or\s+(?:an?\s+)?later\s+years?\b",
    re.IGNORECASE,
)
# a single class word names a class year only after "must be" ("must be a sophomore or
# junior"); elsewhere it is a rank ("junior faculty", "a senior researcher")
_CLASS_WORD = r"(?:freshman|sophomore|junior|senior)"
_MUST_BE = re.compile(
    rf"\bmust\s+be\s+(?:an?\s+)?(?:current\s+)?(?P<list>{_CLASS_WORD}"
    rf"(?:\s*(?:,|\bor\b|\band\b)\s*(?:an?\s+)?{_CLASS_WORD})*)\b(?!\s+(?:design|faculty|staff"
    r"|researchers?|members?|engineers?|team))",
    re.IGNORECASE,
)
_WORD_VALUE = {"freshman": 1, "sophomore": 2, "junior": 3, "senior": 4}
# two or more class words in a list name class years, singular or not ("a Freshman OR Sophomore
# OR Junior OR Seniors", "sophomore/junior"); "junior and senior researchers" is a rank
_ANY_CLASS = r"(?:freshm[ae]n|sophomores?|juniors?|seniors?)"
_CLASS_LIST = re.compile(
    rf"\b(?P<list>{_ANY_CLASS}(?:\s*(?:,|/|&|\bor\b|\band\b)\s*(?:(?:and|or)\s+)?(?:an?\s+)?"
    rf"{_ANY_CLASS})+)\b(?!\s+(?:design|faculty|staff|researchers?|members?|engineers?|team"
    r"|scientists?|professionals?|leaders?|managers?|investigators?|fellows?))",
    re.IGNORECASE,
)
_EXCLUDES = re.compile(
    r"\b(?:not\s+open\s+to|not\s+eligible|ineligible|excluded|(?:may|can)\s*not\s+apply"
    r"|never\s+(?:be\s+)?(?:eligible|accepted|admitted|considered)"
    # "should apply (to X) instead", never "instead of" ("instead of a transcript")
    r"|should\s+(?:instead\s+apply|apply\b[^.;!?]{0,80}?\binstead(?!\s+of))"
    r")\b",
    re.IGNORECASE,
)
# "except (for)", "other than" and "no" exclude only the class years right after them ("open
# to second and third years, except students on leave" still limits to 2nd–3rd years).
_EXCEPT = re.compile(r"\b(?:except(?:\s+for)?|other\s+than|no)\s+", re.IGNORECASE)
_WAIVED = re.compile(
    r"\b(?:not\s+required|need\s+not|regardless\s+of|do(?:es)?\s+not\s+(?:need|have)\s+to)\b",
    re.IGNORECASE,
)
_PREFER = re.compile(
    r"\b(?:prefer|priorit|encourag|ideal)|\bstrongly\s+considered\b", re.IGNORECASE
)
# A negated preference ("not encouraged", "won't be prioritized", "not ideal") or a priority
# deadline is neither a preference nor a limit, nor is a substitution ("instead of"): such a
# sentence adds no years or majors.
_NOT_PREFER = re.compile(
    r"(?:\bnot|n't|\bnever)\s+(?:be\s+|being\s+)?(?:prefer|priorit|encourag|ideal|strongly)"
    r"|\bpriority\s+(?:deadline|date)s?\b"
    # "instead of a transcript, first-years submit an essay": materials, not who can apply
    r"|\binstead\s+of\b",
    re.IGNORECASE,
)

_MAJOR_IN = re.compile(
    r"\bmajoring(?P<minor>\s+or\s+minoring)?\s+in\s+(?P<m>[A-Za-z][A-Za-z &]{1,40}?)"
    r"(?=\s*[.,;)]|\s+(?:or|and|who|with|at|to)\b|\s*$)",
    re.IGNORECASE,
)
_CAP_MAJORS = re.compile(r"\b(?P<m>[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+majors\b")
_LEADING = {"the", "all", "any", "open", "for", "only", "to", "and", "or"}
_NO_MAJOR = re.compile(
    r"\b(?:not|n't|non-majors?|any\s+major|ineligible|excluded)\b", re.IGNORECASE
)

_SUBMITS = re.compile(
    r"\bfaculty\b[^.]{0,40}?\b(?:responsible\s+for\s+submitting|submits?|nominates?)\b"
    r"|\bnominat\w*\s+by\s+(?:a\s+|their\s+|your\s+)?(?:faculty|mentor|pi)\b"
    r"|\bfaculty\s+nomination\s+form\b",
    re.IGNORECASE,
)
_NEEDED = re.compile(
    r"\b(?:must|required\s+to|needs?\s+to|should)\s+(?:work|partner)\s+with\s+(?:a\s+)?"
    r"(?:uchicago\s+)?(?:faculty|pi)\b"
    r"|\bletter\s+from\s+(?:your\s+|their\s+|a\s+)?(?:pi|faculty|mentor)"
    r"|\bfaculty\s+(?:mentor|sponsor|recommendation)\b"
    r"|\bfaculty-driven\b",
    re.IGNORECASE,
)
_NO_MENTOR = re.compile(
    r"\bmentors?\s+(?:are|is|will\s+be)\s+(?:provided|assigned)\b"
    r"|\bno\s+(?:faculty\s+)?mentor\b|\bnot\s+(?:need|required)\b|\bexcluded\b|\bineligible\b",
    re.IGNORECASE,
)

_NON_US = re.compile(r"\bnon-?\s*U\.?\s?S\b", re.IGNORECASE)
_CITIZEN = re.compile(
    r"\bU\.?\s?S\.?\s+citizens?(?:hip)?\b(?P<pr>[^.]{0,30}?\bpermanent\s+residen)?",
    re.IGNORECASE,
)
_INTL_NO = re.compile(
    r"\binternational\s+students\b[^.]{0,30}?\b(?:not\s+eligible|ineligible|cannot)\b",
    re.IGNORECASE,
)
_INTL_YES = re.compile(
    r"\bopen\s+to\s+international\s+students\b"
    r"|\binternational\s+students\s+(?:are\s+)?(?:eligible|welcome)\b",
    re.IGNORECASE,
)

_SENTENCE = re.compile(r"(?<=[.!?;])(?<![A-Z]\.)\s+")
_ORDINAL = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th"}


def _year_label(years: set[int]) -> str:
    ordered = sorted(years)
    if len(ordered) > 1 and ordered == list(range(ordered[0], ordered[-1] + 1)):
        return f"{_ORDINAL[ordered[0]]}–{_ORDINAL[ordered[-1]]} years"
    return ", ".join(_ORDINAL[y] for y in ordered) + " years"


def _years(sentence: str, excludes: bool) -> set[int]:
    """Class years ``sentence`` names; "graduating seniors" only when it excludes them
    ("graduating seniors are eligible" adds a group, it does not limit to seniors)."""
    found: set[int] = set()
    for m in _LATER.finditer(sentence):
        start = _ORD_VALUE[m["past"].lower()] + 1 if m["past"] else _ORD_VALUE[m["start"].lower()]
        found |= set(range(start, 5))
    for m in _MUST_BE.finditer(sentence):
        words = re.findall(_CLASS_WORD, m["list"], re.IGNORECASE)
        found |= {_WORD_VALUE[w.lower()] for w in words}
    for m in _CLASS_LIST.finditer(sentence):
        words = re.findall(_ANY_CLASS, m["list"], re.IGNORECASE)
        found |= {_CLASS_VALUE[w.lower()[:5]] for w in words}
    sentence = _LATER.sub(" ", sentence)  # "their first year" is not a first-year limit
    for m in _YEARS.finditer(sentence):
        if m["yr"].lower() == "years" or m["after"]:
            found |= {_ORD_VALUE[w.lower()] for w in _ORD_WORD.findall(m["list"])}
    for m in _CLASS.finditer(sentence):
        word = m["word"].lower()
        if m["grad"] and not excludes:
            continue
        if m["rising"] or word.endswith("s") or word == "freshmen":
            found.add(_CLASS_VALUE[word[:5]])
    return found


def _excepted(sentence: str) -> set[int]:
    """Class years named right after "except", "other than" or "no" ("except first-years")."""
    out: set[int] = set()
    for m in _EXCEPT.finditer(sentence):
        tail = sentence[m.end() :]
        named = _YEARS.match(tail) or _CLASS.match(tail)
        if named:
            out |= _years(named.group(0), True)
    return out


def _majors(sentence: str) -> list[str]:
    if _NO_MAJOR.search(sentence):
        return []
    out: list[str] = []
    for m in _MAJOR_IN.finditer(sentence):
        kind = "majors or minors" if m["minor"] else "majors"
        out.append(f"{' '.join(m['m'].lower().split())} {kind}")
    for m in _CAP_MAJORS.finditer(sentence):
        words = m["m"].split()
        while words and words[0].lower() in _LEADING:
            words.pop(0)
        if words:
            out.append(f"{' '.join(words).lower()} majors")
    return out


def eligibility_tags(text: str) -> tuple[str, ...]:
    """The eligibility tags stated in ``text`` (in a fixed order: years, majors, mentor,
    citizenship; no duplicates)."""
    years: set[int] = set()
    preferred: set[int] = set()
    excluded: set[int] = set()
    majors: list[str] = []
    submits = needed = waived = False
    citizen: str | None = None
    intl: str | None = None
    for sentence in _SENTENCE.split(" ".join(text.split())):
        prefers, excludes = bool(_PREFER.search(sentence)), bool(_EXCLUDES.search(sentence))
        neutral = bool(_NOT_PREFER.search(sentence))
        excepted = _excepted(sentence)
        excluded |= excepted
        found = _years(sentence, excludes) - excepted
        if excludes:
            excluded |= found
        elif not neutral and not _WAIVED.search(sentence):
            (preferred if prefers else years).update(found)
        if not neutral:
            majors += [f"preferred: {m}" if prefers else m for m in _majors(sentence)]
        if not _NO_MENTOR.search(sentence):
            submits = submits or bool(_SUBMITS.search(sentence))
            needed = needed or bool(_NEEDED.search(sentence))
        cit = _CITIZEN.search(sentence)
        if cit and _WAIVED.search(sentence):
            waived = True
        elif cit and excludes and not _NON_US.search(sentence):
            pass  # citizens excluded (an award for others): no limit to show
        elif cit and citizen != "US citizens or permanent residents":
            citizen = "US citizens or permanent residents" if cit["pr"] else "US citizens"
        if _INTL_NO.search(sentence):
            intl = "not open to international students"
        elif intl is None and _INTL_YES.search(sentence):
            intl = "open to international students"
    tags: list[str] = []
    if years:
        tags.append(_year_label(years))
    if preferred - years:
        tags.append("preferred: " + _year_label(preferred - years))
    if excluded - years - preferred:
        tags.append("not open to: " + _year_label(excluded - years - preferred))
    tags += majors
    if submits:
        tags.append("faculty mentor submits the application")
    elif needed:
        tags.append("faculty mentor needed")
    if waived and citizen is None:
        citizen = "US citizenship not required"
    tags += [t for t in (citizen, intl) if t]
    return tuple(dict.fromkeys(tags))


_YEAR_TAG = re.compile(
    r"^(?:(?:preferred|not open to):\s*)?[1-4](?:st|nd|rd|th)(?:(?:–|, )[1-4](?:st|nd|rd|th))*"
    r" years$"
)


def with_eligibility(item: Opportunity, text: str) -> Opportunity:
    """``item`` with the tags of ``text`` first in ``restrictions`` (stated limits kept).

    When ``text`` names class years, its year tags replace the item's older ones (one reading
    of who can apply, the program page's, not a listing's tag beside it)."""
    tags = eligibility_tags(text)
    kept = item.restrictions
    if any(_YEAR_TAG.match(t) for t in tags):
        kept = tuple(r for r in kept if not _YEAR_TAG.match(r))
    restrictions = tuple(dict.fromkeys((*tags, *kept)))
    return item if restrictions == item.restrictions else replace(item, restrictions=restrictions)
