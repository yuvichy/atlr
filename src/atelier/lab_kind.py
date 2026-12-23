"""What a record of the Research page's labs is: a lab, a group, a center, a journal (DESIGN 60).

"Labs" on the page means labs and research groups. Centers, programs, journals, archives and the like
are listed after them, under a heading of their own. What calls itself a lab is one. Else what something
is comes from the survey when a reader wrote it down, and then from the record's own name. Where the name does not say it, the word is shown
beside the name, never added to it.
"""

import re

# word shown -> how a name says it. In this order: where two fit the same place, the first wins.
_WORDS = {
    "lab": r"(?!fermilab\b|collab)\w*lab(?:s|orator(?:y|ies))?",
    "group": r"\w*groups?",
    "team": r"teams?",
    "studio": r"\w*studios?",
    "center": r"cent(?:er|re)s?",
    "institute": r"institutes?",
    "initiative": r"initiatives?",
    "program": r"program(?:me)?s?",
    "project": r"projects?",
    "journal": r"journals?|review|magazine",
    "network": r"networks?",
    "consortium": r"consorti(?:um|a)|alliance|partnership|council|forum",
    "collaboration": r"collaborat(?:ion|ive)s?",
    "collective": r"collectives?",
    "archive": r"archives?|collections?|library|dataset",
    "residency": r"residenc(?:y|ies)|fellowships?",
    "observatory": r"observator(?:y|ies)",
    "facility": r"facilit(?:y|ies)|core|platform|testbed|office|shop|services?",
    "clinic": r"clinics?",
    "workshop": r"workshops?|retreat|series",
    "division": r"divisions?|departments?|directorate|section|cluster",
    "school": r"school|academy",
    "theater": r"theat(?:er|re)|choir|orchestra",
    "hub": r"hub|engine|accelerator",
}
# What a name can end in that nobody joins as they join a lab: a trial, a cohort, a grant.
_NO_GROUP = re.compile(
    r"\b(?:trials?|cohorts?|stud(?:y|ies)|surveys?|registry|biobank|SPOREs?|grants?|superseed|IRG \d+)$"
    r"|\b(?:SPORE|IRG|MURI)\b",
    re.IGNORECASE,
)
LAB_WORDS = frozenset({"lab", "group", "team", "studio"})

# The survey's own words. One that stands for several things says nothing.
_SAID = {
    **{w: w for w in _WORDS},
    "centre": "center",
    "center or institute": "center",
    "experiment team": "team",
    "funded research team": "team",
    "platform": "facility",
    "office": "facility",
    "fund": "program",
}

_BRACKETS = re.compile(r"\s*[(\[][^)\]]*[)\]]")
_SUBTITLE = re.compile(r":\s.*$|\s+/\s*.*$|\s[–—]\s.*$|\s-\s.*$")
_AT_END = {w: re.compile(rf"\b(?:{rx})$", re.IGNORECASE) for w, rx in _WORDS.items()}
_AT_START = {
    w: re.compile(rf"\b(?:{rx})\s+(?:for|of|on|in|at)\b", re.IGNORECASE) for w, rx in _WORDS.items()
}
_ANYWHERE = {w: re.compile(rf"\b(?:{rx})\b", re.IGNORECASE) for w, rx in _WORDS.items()}
# A name with the word lab in it that is no lab one could join as a student joins one.
_NO_LAB = re.compile(
    r"\bnational (?:\w+ )?laborator(?:y|ies)\b|\b(?:computing resource|training) cent(?:er|re)s?\b",
    re.IGNORECASE,
)
_SOMEBODYS = re.compile(r"\bresearch$", re.IGNORECASE)  # "Quill research (tides)"


# What ends in "group" and is none: people who meet to read or to plan.
_MEETS = re.compile(
    r"\b(?:working|reading|study|discussion|interest|advisory|user|support) groups?$", re.IGNORECASE
)
_GROUP_AT_END = re.compile(r"\b(?:lab|group|laboratory|team)$", re.IGNORECASE)


def _head(name: str) -> str:
    plain = _BRACKETS.sub("", name).strip()
    head = _SUBTITLE.sub("", plain).strip(" ,.") or plain
    first = head.split(",")[0]  # "Tide Group, Materials Division"
    return first if _GROUP_AT_END.search(first) else head


def _in_name(name: str) -> str | None:
    head = _head(name)
    for rules in (_AT_END, _AT_START):
        found = next((w for w, rx in rules.items() if rx.search(head)), None)
        if found:
            return found
    seen = [(m.start(), w) for w, rx in _ANYWHERE.items() if (m := rx.search(name))]
    return max(seen)[1] if seen else None


def calls_itself_a_lab(name: str) -> bool:
    """ "Quill Lab", "FoldLab", "Laboratory for Tides", but not a national laboratory."""
    return bool(_ANYWHERE["lab"].search(name)) and not _NO_LAB.search(name)


def is_lab(name: str, said: str | None = None) -> bool:
    """Whether it stands with the labs as far as its name and a reader tell; not said counts as yes."""
    return lab_kind(name, said)[1] is not False


def is_somebodys(name: str) -> bool:
    """ "Quill research (tides)": named for its work, so it is a group only as somebody's."""
    return bool(_SOMEBODYS.search(_BRACKETS.sub("", name).strip()))


def says_what_it_is(name: str) -> bool:
    """The name itself has a word for a lab, a group, a center or the like."""
    return _in_name(name) is not None


def lab_kind(name: str, said: str | None = None) -> tuple[str | None, bool | None]:
    """``(the word to print beside the name, is it a lab or a research group)``. A name that says what it
    is needs no word beside it. "Quill Impact Lab" is a lab though a reader called it a program: the
    user looks for it among the labs. In any other name a reader who saw no lab is right. The second is None when
    nothing tells; "Quill research" is somebody's group."""
    if _NO_LAB.search(name):
        return None, False
    if _ANYWHERE["lab"].search(name):
        return None, True
    told = _SAID.get((said or "").casefold())
    if told == "lab" and re.search(r"\b(?:group|team)\b", name, re.IGNORECASE):
        return None, not _MEETS.search(_head(name))  # "Quill Group and Institute for Tides"
    word = _in_name(name)
    if (
        (said or "").casefold() == "not a lab"
        or _MEETS.search(_head(name))
        or (told in (None, "lab") and word not in LAB_WORDS and _NO_GROUP.search(_head(name)))
    ):
        return None, False
    beside = None if word else told
    if word == "group" and told in ("project", "facility") and _GROUP_AT_END.search(_head(name)):
        return None, True  # "Tide Dynamics Group": a reader noted what it runs
    if told is not None and told not in LAB_WORDS:
        return beside, False
    if word or told:
        return beside, (word or told) in LAB_WORDS
    return None, True if _SOMEBODYS.search(_BRACKETS.sub("", name).strip()) else None
