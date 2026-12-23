"""A clean lab name from a lab page's title (``Contacts.lab_name``).

Page titles look like "Example Group | University of Chicago". The site shows only the lab's own
name ("Example Group"), and nothing when the title says nothing about the lab: a guess about whose
lab it is would be worse than a blank.
"""

import re
from collections.abc import Collection, Iterable

from atelier.lab_kind import says_what_it_is
from atelier.person_names import fold
from atelier.research_contract import TYPE_WORDS

MAX_NAME = 60
_SEPARATORS = re.compile(r"\s+[|\u2013\u2014\u00b7:]\s+|\s+-\s+|\s*\|\s*")
_GENERIC = re.compile(
    r"^(?:the\s+)?(?:home(?:\s*page)?|welcome|index|main|about|overview|people"
    r"|(?:the\s+)?university\s+of\s+chicago|uchicago|u\s+of\s+c|uchicago\.edu"
    r"|(?:the\s+)?university\s+of\s+chicago\s+\w+\s+\w+)$",
    re.IGNORECASE,
)
_WELCOME = re.compile(r"^welcome\s+to\s+(?:the\s+)?", re.IGNORECASE)


def clean_lab_name(raw: str | None) -> str | None:
    """The lab's own name in a page title, or None: site and university parts ("University of
    Chicago", "Home") are dropped, the first part left is kept; over ``MAX_NAME`` characters is
    a slogan, not a name."""
    if not raw:
        return None
    text = re.sub(r"\s+", " ", raw).strip()
    for part in _SEPARATORS.split(text):
        name = _WELCOME.sub("", part.strip()).strip()
        if name and not _GENERIC.match(name):
            return name if len(name) <= MAX_NAME else None
    return None


# ---- the name a row shows (``Lab.short``) -------------------------------------------------------

LONG_NAME = 26  # letters; a longer name with its own acronym goes by it
_ACRONYM_BEFORE = re.compile(
    rf"\(([A-Z][\w&+.\u2019'-]{{1,11}})\)\s+(?=(?:{'|'.join(TYPE_WORDS)}|Laboratory)$)",
    re.IGNORECASE,
)
_BRACKETS = re.compile(r"\s*[(\[][^)\]]*[)\]]")
_ACRONYM = re.compile(r"\(([^()\s]{2,12})\)\s*$")
_LABORATORY = re.compile(r"\blaborator(?:y|ies)\b", re.IGNORECASE)
_SUBTITLE = re.compile(r"\s*/\s+.*$|\s+/\s*.*$|:\s.*$|\s[\u2013\u2014]\s.*$|\s-\s.*$")
_AT_PLACE = re.compile(
    r",?\s+(?:at|of)\s+(?:the\s+)?(?:University\s+of\s+Chicago|UChicago)\b.*$|\s+at\s+\S+$",
    re.IGNORECASE,
)
_SMALL_WORDS = frozenset(
    {"a", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"}
)


def _type_at_end(name: str) -> bool:
    return name.casefold().endswith(tuple(w.casefold() for w in TYPE_WORDS))


def _cased(name: str) -> str:
    """A name written all in capitals or all in small letters, written normally; one word in
    capitals beside others is an acronym and stays."""
    words = name.split()
    letters = "".join(c for c in name if c.isalpha())
    kinds = {w.casefold() for w in TYPE_WORDS}
    plain = [w for w in words if w.casefold() not in kinds]
    if len(plain) < 2 and not letters.islower():
        return name  # "TIDE LAB": the one word is an acronym
    if letters.isupper() and len(plain) == len(words):
        return name  # "NSF TIDES": capitals and no word for what it is, so these are its letters
    if not (letters.isupper() or letters.islower()):
        return name
    return " ".join(
        w.casefold() if n and w.casefold() in _SMALL_WORDS else w[:1].upper() + w[1:].casefold()
        for n, w in enumerate(words)
    )


def _letters_of(letters: str, name: str) -> bool:
    """Whether ``letters`` are made of the name's own first letters or capitals, in order: "(CTM)" of
    "Center for Tides and Markets", not the agency behind a project's name."""
    own = iter("".join(re.findall(r"\b\w|[A-Z]", name)).casefold())
    return all(c.casefold() in own for c in re.sub(r"Lab$", "", letters) if c.isupper())


def short_name(name: str, others: Collection[str] = ()) -> str:
    """The name of a lab in a row: its own words and nothing added (DESIGN 60). What it is stands
    apart from it (``lab_kind``). "Laboratory" is written "Lab"; a leading "The", the words in
    brackets, a subtitle and "at the University of Chicago" are dropped; a name over ``LONG_NAME``
    letters goes by the acronym it gives itself, when the letters are its own. What stands before a dash
    or a slash is the name only when it says what it is: "Tide Hall - Harbor Grant" is not Tide Hall. No
    lab goes by the name of an organization (``others``). The panel shows the lab's own spelling."""
    known = {o.casefold() for o in others}
    text = " ".join(name.split())
    before = _ACRONYM_BEFORE.search(text)
    if before is not None:  # "Example Human + AI (EHAL) Lab": people know it by the letters
        kind = _LABORATORY.sub("Lab", text[before.end() :])
        return f"{before.group(1)} {kind.title() if kind in ('lab', 'group') else kind}"
    tail = _ACRONYM.search(text)
    text = _BRACKETS.sub("", text).strip() or text.strip("()[] ")
    text = re.sub(r"^the\s+", "", text, flags=re.IGNORECASE)
    cut = _SUBTITLE.sub("", text)
    colon = text.startswith(f"{cut}:")
    if (colon or says_what_it_is(cut)) and cut.casefold() not in known:
        text = cut
    head = text.split(",")[0]
    text = head if _type_at_end(head) else text  # "Tide Group, Materials Division"
    here = _AT_PLACE.sub("", text)
    # "Tide Telescope at UChicago" is our part of it; the telescope is not ours
    text = here if here and (says_what_it_is(here) and here.casefold() not in known) else text
    text = _cased(_LABORATORY.sub("Lab", text)).strip(" ,.")
    text = re.sub(r"\b(?:(?:research )?(?:lab|group)|LAB|GROUP)$", lambda m: m[0].title(), text)
    letters = tail.group(1) if tail is not None else ""
    own = _letters_of(letters, _BRACKETS.sub("", name)) and letters.casefold() not in known
    if own and len(text) > LONG_NAME and sum(c.isupper() for c in letters) > 1:
        ending = _type_of(text)
        return letters if _type_at_end(letters) or not ending else f"{letters} {ending}"
    return text


def longer_name(name: str) -> str:
    """The name of a lab whose short one another lab has too: everything but the words in brackets."""
    return _BRACKETS.sub("", " ".join(name.split())).strip(" ,.") or name


def _type_of(text: str) -> str:
    """The type word of the name's own that goes with its letters: the one it ends in, else the one it
    starts with ("Center for Tides and Markets (CTM)" is "CTM Center"), else ""."""
    ends = [w for w in TYPE_WORDS if text.casefold().endswith(w.casefold())]
    first = text.split()[0].casefold()
    return (
        max(ends, key=len) if ends else next((w for w in TYPE_WORDS if w.casefold() == first), "")
    )


# ---- the other names of a lab (``Lab.other_names``) ---------------------------------------------

_IN_BRACKETS = re.compile(r"[(\[]([^()\[\]]*)[)\]]")
_HOME_FIRST = re.compile(r"^(?:the )?(?:(?:university of chicago|u ?chicago) )?(?=\S)")
_LAB_SPELLED = re.compile(r"\blaborator(?:y|(ies))\b")
_AT_SIGN = re.compile(r"\s@\s.*$")  # "Lamp Lab @ UChicago"
_FORMERLY = re.compile(r"^(?:site )?formerly (?:the )?", re.IGNORECASE)


def name_key(name: str) -> str:
    """A name as a search reads it (``plainName`` in research.js, the same rule): no accents, case or
    punctuation, "&" is "and", "Laboratory" is "Lab", and neither "The" nor the university in front or
    "@ UChicago" behind."""
    plain = _AT_SIGN.sub("", fold(name)).replace("&", " and ")
    plain = re.sub(r"['\u2019]s\b|['\u2019]", "", plain)
    plain = " ".join(re.findall(r"[^\W_]+", plain))
    return _HOME_FIRST.sub("", _LAB_SPELLED.sub(lambda m: "labs" if m[1] else "lab", plain))


def _readings(name: str) -> list[str]:
    """What a search takes for the name: all of it, it without the words in brackets, and those."""
    return [name, longer_name(name), *_IN_BRACKETS.findall(name)]


def _is_a_name(inner: str, outer: str) -> bool:
    """Whether the words in brackets behind ``outer`` are a name too: they say what they are, are one
    word, or spell out its letters ("GLOW Lab (Great Lamps of the World)"). A subject is none."""
    if not inner or inner[0].islower() or inner.casefold().startswith("uchicago"):
        return False
    letters = [w for w in outer.split() if sum(c.isupper() for c in w) > 1]
    spelled = any(w[0] == inner[0] for w in letters)
    return spelled or len(inner.split()) == 1 or says_what_it_is(inner)


def other_names(
    said: Iterable[str], own: Iterable[str], *, people: Iterable[str], taken: Collection[str]
) -> list[str]:
    """What else a lab goes by, each name once, without those a search already reads in its ``own``. The
    survey's names carry its reader's notes in brackets; only what is a name itself is kept of those.
    ``people``: who leads it, whose name is not the lab's. ``taken``: other labs and organizations (as
    ``name_key``), which in brackets say where it belongs."""
    seen = {name_key(r) for name in own for r in _readings(name)}
    persons = {w for p in people for w in name_key(p).split()}
    out = []
    for raw in said:
        outer = _AT_SIGN.sub("", _BRACKETS.sub("", " ".join(raw.split())).strip(" ,."))
        inner = [_FORMERLY.sub("", i.strip()) for i in _IN_BRACKETS.findall(raw)]
        inner = [i for i in inner if _is_a_name(i, outer) and name_key(i) not in taken]
        for name in (outer, *inner):
            key = name_key(name)
            if key and key not in seen and not set(key.split()) <= persons:
                seen.add(key)
                out.append(name)
    return out
