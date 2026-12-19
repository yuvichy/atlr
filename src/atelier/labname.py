"""A clean lab name from a lab page's title (``Contacts.lab_name``).

Page titles look like "Example Group | University of Chicago". The site shows only the lab's own
name ("Example Group"), and nothing when the title says nothing about the lab: a guess about whose
lab it is would be worse than a blank.
"""

import re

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
