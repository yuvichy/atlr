"""Eligibility tags read deterministically from a program's own text.

Tags name class-year limits ("2nd–3rd years", or "preferred: ..." when the page only states a
preference), majors ("neuroscience majors"), mentor rules ("faculty mentor needed", "faculty
mentor submits the application") and citizenship. They are shown next to an item and never
filter or score it: the student decides whether to apply anyway (decided
2026-12-17; ``rank`` never reads ``restrictions``).

The rules are conservative: each sentence is read on its own, and a sentence that negates a
rule ("do not need to be Neuroscience majors", "mentors are provided", "not eligible") adds no
tag for that rule.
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
    r"(?<!high school )\b(?:(?P<rising>rising)\s+)?"
    r"(?P<word>freshmen|sophomores?|juniors?|seniors?)\b",
    re.IGNORECASE,
)
_CLASS_VALUE = {"fresh": 1, "sopho": 2, "junio": 3, "senio": 4}
_INELIGIBLE = re.compile(r"\b(?:not|in)\s*eligible\b", re.IGNORECASE)
_PREFER = re.compile(r"\bprefer", re.IGNORECASE)

_MAJOR_IN = re.compile(
    r"\bmajoring(?P<minor>\s+or\s+minoring)?\s+in\s+(?P<m>[A-Za-z][A-Za-z &]{1,40}?)"
    r"(?=\s*[.,;)]|\s+(?:or|and|who|with|at|to)\b|\s*$)",
    re.IGNORECASE,
)
_CAP_MAJORS = re.compile(r"\b(?P<m>[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+majors\b")
_LEADING = {"the", "all", "any", "open", "for", "only", "to", "and", "or"}
_NO_MAJOR = re.compile(r"\b(?:not|n't|non-majors?|any\s+major)\b", re.IGNORECASE)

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
    r"|\bno\s+(?:faculty\s+)?mentor\b|\bnot\s+(?:need|required)\b",
    re.IGNORECASE,
)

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


def _years(sentence: str) -> set[int]:
    if _INELIGIBLE.search(sentence):
        return set()
    found: set[int] = set()
    for m in _YEARS.finditer(sentence):
        if m["yr"].lower() == "years" or m["after"]:
            found |= {_ORD_VALUE[w.lower()] for w in _ORD_WORD.findall(m["list"])}
    for m in _CLASS.finditer(sentence):
        word = m["word"].lower()
        if m["rising"] or word.endswith("s") or word == "freshmen":
            found.add(_CLASS_VALUE[word[:5]])
    return found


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
    majors: list[str] = []
    submits = needed = False
    citizen: str | None = None
    intl: str | None = None
    for sentence in _SENTENCE.split(" ".join(text.split())):
        found = _years(sentence)
        (preferred if _PREFER.search(sentence) else years).update(found)
        majors += _majors(sentence)
        if not _NO_MENTOR.search(sentence):
            submits = submits or bool(_SUBMITS.search(sentence))
            needed = needed or bool(_NEEDED.search(sentence))
        cit = _CITIZEN.search(sentence)
        if cit and citizen != "US citizens or permanent residents":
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
    tags += majors
    if submits:
        tags.append("faculty mentor submits the application")
    elif needed:
        tags.append("faculty mentor needed")
    tags += [t for t in (citizen, intl) if t]
    return tuple(dict.fromkeys(tags))


def with_eligibility(item: Opportunity, text: str) -> Opportunity:
    """``item`` with the tags of ``text`` first in ``restrictions`` (stated limits kept)."""
    restrictions = tuple(dict.fromkeys((*eligibility_tags(text), *item.restrictions)))
    return item if restrictions == item.restrictions else replace(item, restrictions=restrictions)
