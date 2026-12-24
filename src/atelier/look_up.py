"""The name a person may be looked up by in a model call that has web tools (``collectors.profiles``).

``name_to_look_up`` starts from what a source other than a mail calls the person (``models.given_name``)
and gives a name in plain letters, or None. It leaves out what stands beside a name (degrees, brackets, a
topic after a dash, quotation marks, hidden characters), and takes the leader's name out of a lab's title.

What is left has to read as a name. A title that a model read off a page can be anything, so it needs two to
five words that begin with a capital (particles aside), and none of them may be a word of a department or
a topic. Where people are listed (a directory, OpenAlex, NIH RePORTER) the text is known to be a name:
there it may have one word or seven, be written in any script, and be or hold a short one that is a word
too ("Ai", "To", "In").
"""

import re
import unicodedata

from atelier.lab_records import named_in
from atelier.models import LISTS_PEOPLE, Opportunity, given_name
from atelier.person_names import _BARE, _CREDENTIALS, _LAB_WORD, _NOT_NAME, fold, parse_name

MAX_NAME = 80
_APOSTROPHES = "'’‘ʻʼ`´"
_QUOTES = re.compile(r"[\"“”„«»]|''|``")
_FOOTNOTES = "*†‡§¶"
# Lower-case words within a name ("Ana Maria y Soto", "Omar bin Said", "Mary ter Horst").
_PARTICLES = frozenset(
    [
        "de",
        "van",
        "von",
        "der",
        "den",
        "del",
        "della",
        "la",
        "da",
        "di",
        "du",
        "dos",
        "das",
        "do",
        "e",
        "el",
        "al",
        "bin",
        "bint",
        "ibn",
        "ter",
        "ten",
        "te",
        "zu",
        "zum",
        "zur",
        "af",
        "av",
        "y",
        "i",
        "le",
        "les",
        "los",
        "las",
        "des",
        "het",
        "op",
        "t",
    ]
)
# ... and what may stand before the capital of one ("d'Orkmont", "al-Rashid").
_PREFIX = re.compile(rf"^(?:d|l|al|el|ul|ur|as|ad|ar|t)[{_APOSTROPHES}-]")
# Words of a department or a topic that are somebody's name too.
_SHORT_NAMES = frozenset({"ai", "in", "on", "to", "at", "deep"})
_RESEARCH_GROUP = re.compile(r"\s+Research\s+(?:Group|Lab|Laboratory)\b.*", re.IGNORECASE)


def name_to_look_up(item: Opportunity) -> str | None:
    """The person's name, or None when nothing that may be sent out reads as one."""
    given = given_name(item)
    if given is None:
        return None
    listed = item.in_directory or item.origin in LISTS_PEOPLE
    text = _visible(given)
    if _LAB_WORD.search(text) or not listed:
        led = named_in(text)
        text = led[0].display if led is not None else _RESEARCH_GROUP.sub("", text)
        if _LAB_WORD.search(text):
            return None
    text = " ".join(_bare(w) for w in _without_degrees(_QUOTES.sub("", text)).split())
    name = parse_name(text).display.rstrip(_FOOTNOTES)
    return name if _reads_as_name(name, listed=listed) else None


def _visible(text: str) -> str:
    """``text`` as it is seen: composed letters, no hidden characters, single spaces."""
    whole = unicodedata.normalize("NFC", text)
    return " ".join("".join(c for c in whole if unicodedata.category(c) != "Cf").split())


def _bare(word: str) -> str:
    """A word without the single quotes around it ("'Bobby'")."""
    quoted = len(word) > 2 and word[0] in _APOSTROPHES and word[-1] in _APOSTROPHES
    return word[1:-1] if quoted else word


def _is_degree(word: str) -> bool:
    return fold(word).strip(".") in _CREDENTIALS or sum(c.isupper() for c in word) >= 2


def _without_degrees(text: str) -> str:
    """``text`` up to the degrees: a comma that only degrees follow ("MFA, LLB, QX-Z"), or the first
    word that can be nothing else."""
    head, _, rest = text.partition(",")
    if rest and all(map(_is_degree, rest.replace(",", " ").split())):
        text = head
    words = text.split()
    cut = next((n for n, w in enumerate(words) if n > 1 and fold(w).strip(".") in _BARE), None)
    return " ".join(words[:cut])


def _reads_as_name(text: str, *, listed: bool) -> bool:
    words = text.split()
    fewest, most = (1, 7) if listed else (2, 5)
    return (
        fewest <= len(words) <= most
        and len(text) <= MAX_NAME
        and all(_name_word(w, listed=listed) for w in words)
        and any(fold(w).strip(".") not in _PARTICLES | _NOT_NAME for w in words)
    )


def _name_word(word: str, *, listed: bool) -> bool:
    """A capital or a particle, letters only, no address, no word of a department. ``listed``: any
    script, and the short names."""
    plain = fold(word).strip(".,")
    if plain in _NOT_NAME and not (listed and plain in _SHORT_NAMES):
        return False
    if not all(
        c in f".,{_APOSTROPHES}" or unicodedata.category(c)[0] in "LM" or _is_dash(c) for c in word
    ) or _dot_inside(word):
        return False
    first = _PREFIX.sub("", word).lstrip(_APOSTROPHES)[:1]
    caseless = unicodedata.category(first or " ") == "Lo"
    return first.isupper() or (caseless and listed) or word.strip(_APOSTROPHES) in _PARTICLES


def _dot_inside(word: str) -> bool:
    """A dot within a word that does not stand after an initial ("J.R.R.", "J.-P.", "J.Zork"): the word is
    an address ("evil.example"), not a name."""
    *before, last = word.rstrip(",").removesuffix(".").split(".")
    initials = all(len(p.lstrip("-")) == 1 and p[-1].isupper() for p in before)
    return bool(before) and not (initials and last.lstrip("-")[:1].isupper())


def _is_dash(char: str) -> bool:
    return unicodedata.category(char) == "Pd"
