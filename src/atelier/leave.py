"""When somebody is on leave, from the words of a department page or a reader's note (DESIGN 60)."""

import re
from datetime import date
from typing import TypedDict

_LEAVE = re.compile(r"\bon (?:\w+ )?leave\b((?:\([^)]*\)|[^;(])*)", re.IGNORECASE)
_YEARS = re.compile(r"(20\d\d)\s*[-–]\s*(?:20)?(\d\d)\b")
_YEAR = re.compile(r"\b(20\d\d)\b")
_TERM = re.compile(r"\b(autumn|fall|winter|spring|summer)\b", re.IGNORECASE)
_ENDS = {"autumn": (12, 20), "winter": (3, 20), "spring": (6, 15), "summer": (9, 1)}
_STARTS = {"autumn": (9, 20), "winter": (1, 1), "spring": (3, 20), "summer": (6, 15)}


class Leave(TypedDict):
    """``text``: "on leave 2026-27"; ``until``: the last day of it, so it stops being said."""

    text: str
    until: str


def leave_of(status: str | None) -> Leave | None:
    """The leave ``status`` states, or None. One with no year says nothing about this year."""
    m = _LEAVE.search(status or "")
    if m is None:
        return None
    said = m[1]
    span, single = _YEARS.search(said), _YEAR.search(said)
    # one leave, stated once: words after a second "no leave" or a full stop are about something else
    terms = [
        t[1].casefold().replace("fall", "autumn") for t in _TERM.finditer(said.split(" no ")[0])
    ]
    named = " and ".join(dict.fromkeys(terms))
    if re.match(r"\s*until\b", said) and terms and single:
        month, day = _STARTS[terms[0]]
        return {
            "text": f"on leave until {terms[0]} {single[1]}",
            "until": date(int(single[1]), month, day).isoformat(),
        }
    if span is not None:
        first = int(span[1])
        month, day = _ENDS[terms[-1]] if terms else (6, 30)
        year = first if month > 9 else first + 1
        text = f"on leave {named + ' ' if named else ''}{first}-{span[2]}"
        return {"text": text, "until": date(year, month, day).isoformat()}
    if single is not None and terms:
        month, day = _ENDS[terms[-1]]
        return {
            "text": f"on leave {named} {single[1]}",
            "until": date(int(single[1]), month, day).isoformat(),
        }
    return None
