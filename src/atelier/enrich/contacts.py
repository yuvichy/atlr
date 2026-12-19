"""Contacts from people's public pages: email, lab link and title (``atelier contacts`` and the
full run's "enrich: contacts" step).

For each person (LAB item) the profile page (``contact_url``) is read politely through the
shared ``Fetcher`` (robots.txt, spacing, generic User-Agent) and parsed:

* **email**: ``mailto:`` links, plain-text addresses, ``name [at] host [dot] edu`` and
  Cloudflare-protected addresses. An address counts only when its local part matches the
  person's name (``belongs_to``); two different matches mean none. Nothing is ever guessed.
* **lab link**: a link off the profile's own site whose text or address names the person
  together with a lab word ("Example Lab"), a site whose host names them
  (``example-group.uchicago.edu``), a ``~user`` home page or a page on a shared personal-site
  host (``voices.example.edu/aquill``, ``sites.google.com/view/<x>``) naming them, or a
  single generic "Website" / "Personal Webpage" / "Research Group" / "Lab" link (never one to
  another directory page of theirs, ``off_directory``). Social sites, publication databases and
  directories never count. When the
  profile page itself is the lab site, it is the lab link.
* **named lab**: failing all that, the one link whose text is itself a lab's name ("Lantern
  Lab", ``find_named_lab``), marked ``LAB_NAMED_ON_PAGE``: unconfirmed until someone checks it.
* **one lab hop**: no email on the profile but a lab link from it: the lab page is read once
  for an email (same name rule).
* **search fallback**: no lab link found (or no profile page): a DuckDuckGo HTML search (its
  robots.txt allows it) for ``"<name>" lab "University of Chicago"``. A hit is kept only when
  its address names the person and its title or address has a lab word, and it is marked
  ``LAB_FROM_SEARCH`` ("unverified (found by search)"). No email is ever taken from a search
  hit. A bot check on the search stops all searches for the run (one warning).
* **bot-walled profile pages** (a challenge page, HTTP 403/503) are returned so the caller can
  queue them for ``atelier unblock``.

Results are cached in ``data/contacts.json`` by profile URL (or ``name:<key>`` for people
without a page) and re-read after ``[researchers] max_age_days``; at most ``budget`` people
are read per run. A page that fails to load is not cached (it is retried next run).
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from atelier.challenge import challenge_page
from atelier.collectors.faculty import normalized_name
from atelier.collectors.fetch import Fetcher, page_text
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_SEARCH,
    LAB_NAMED_ON_PAGE,
    Contacts,
    Opportunity,
    OppType,
    SourceFailure,
    canonical_url,
    given_name,
)
from atelier.netguard import public_url, safe_url
from atelier.state import (
    STATE_VERSION,
    atomic_write_json,
    back_up_corrupt,
    contacts_from_json,
    load_versioned,
)

__all__ = ["page_text", "public_url"]

LABEL = "Contacts"
CONTACTS_FILE = Path("data") / "contacts.json"
SEARCH_URL = "https://html.duckduckgo.com/html/?q="

# ---- email ----------------------------------------------------------------------------------

# Bounded and anchored (no quadratic scan over a long run of characters without "@").
_LOCAL = r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}"
_EMAIL = re.compile(
    rf"{_LOCAL}@[A-Za-z0-9-]{{1,63}}(?:\.[A-Za-z0-9-]{{1,63}}){{0,8}}\.[A-Za-z]{{2,24}}"
)
_MAX_TEXT = 200_000
_AT = r"\s*[\[\(\{]\s*at\s*[\]\)\}]\s*"
_DOT = r"\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*"
_OBFUSCATED = re.compile(
    rf"({_LOCAL}){_AT}([A-Za-z0-9-]{{1,63}}(?:{_DOT}[A-Za-z0-9-]{{1,63}}){{1,8}})", re.IGNORECASE
)
_CF_PATH = "/cdn-cgi/l/email-protection#"


def _cf_decode(hexed: str) -> str | None:
    """A Cloudflare-protected address: the first byte is the key, XORed into the rest."""
    try:
        data = bytes.fromhex(hexed)
    except ValueError:
        return None
    if len(data) < 2:
        return None
    return "".join(chr(b ^ data[0]) for b in data[1:])


def find_emails(html: str) -> list[str]:
    """Every address on the page, lower case, de-duplicated in order: mailto links and
    Cloudflare-protected ones first, then addresses in the visible text (plain or written as
    ``name [at] host [dot] edu``)."""
    tree = LexborHTMLParser(html)
    found: list[str] = []
    for link in tree.css("a[href]"):
        href = link.attributes.get("href") or ""
        if href.lower().startswith("mailto:"):
            found.append(href[len("mailto:") :].split("?")[0].strip())
        elif _CF_PATH in href:
            found.append(_cf_decode(href.split(_CF_PATH, 1)[1]) or "")
    for node in tree.css("[data-cfemail]"):
        found.append(_cf_decode(node.attributes.get("data-cfemail") or "") or "")
    # Text nodes kept apart: an address in a link must not run into the next word.
    tree.strip_tags(["script", "style", "noscript", "template"], recursive=True)
    body = tree.body
    text = " ".join((body.text(separator=" ") if body is not None else "").split())[:_MAX_TEXT]
    found += _EMAIL.findall(text)
    for local, host in _OBFUSCATED.findall(text):
        found.append(f"{local}@{re.sub(_DOT, '.', host, flags=re.IGNORECASE)}")
    out = [e.lower().rstrip(".") for e in found if _EMAIL.fullmatch(e.rstrip(".")[:400])]
    return list(dict.fromkeys(out))


def belongs_to(email: str, name: str) -> bool:
    """The local part names the person: it contains their first or last name (3+ letters), or
    starts with their first initial, at most two more initials, then the first two letters of
    their last name ("rpwa" for Rowena P. Wallis)."""
    local = re.sub(r"[^a-z]", "", email.split("@")[0].lower())
    tokens = normalized_name(name).split()
    if not local or len(tokens) < 2:
        return False
    first, last = tokens[0], tokens[-1]
    # Surname only: a first name alone attributes other people's mailboxes ("markjones@" on a
    # page about "Meriel Bennett"), and a bare prefix match ("tli" in "tlibrary") is refused too.
    if len(last) >= 3 and last in local:
        return True
    return len(last) >= 2 and re.fullmatch(rf"{first[0]}[a-z]{{0,2}}{last[:2]}", local) is not None


def person_email(html: str, name: str) -> str | None:
    """The person's own address on the page, or None (none, or two different ones; a
    ``uchicago.edu`` address wins over others)."""
    mine = [e for e in find_emails(html) if belongs_to(e, name)]
    if len(mine) > 1:
        mine = [e for e in mine if e.endswith("uchicago.edu")]
    return mine[0] if len(mine) == 1 else None


# ---- lab links ------------------------------------------------------------------------------

# Sites that are never someone's lab: social networks, publication and people databases,
# news and the university's own directories.
_NOT_LABS = (
    "twitter.com",
    "x.com",
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "youtube.com",
    "bsky.app",
    "threads.net",
    "researchgate.net",
    "academia.edu",
    "orcid.org",
    "doi.org",
    "ncbi.nlm.nih.gov",
    "scholar.google.com",
    "wikipedia.org",
    "github.com",
    "news.uchicago.edu",
    "profiles.uchicago.edu",
    "www.uchicago.edu",
    "uchicagomedicine.org",
    "doximity.com",
    "healthgrades.com",
    "openalex.org",
    "duckduckgo.com",
)
_LAB_WORDS = re.compile(
    r"\b(?:lab|labs|laboratory|group|website|web site|homepage|home page|personal page|"
    r"research page|research site)\b",
    re.IGNORECASE,
)
_GENERIC_LABEL = re.compile(
    r"^(?:(?:(?:lab|group|personal|research|professional|faculty)\s+)?"
    r"(?:website|web site|webpage|web page|homepage|home page|site|page)"
    r"|lab|laboratory|research (?:group|lab|laboratory)|lab group)$",
    re.IGNORECASE,
)
# Shared hosts where people keep personal or lab sites under a path (voices.uchicago.edu/<x>,
# sites.google.com/view/<x>): the first path part must name the person.
_PERSONAL_HOSTS = (
    "voices.uchicago.edu",
    "sites.uchicago.edu",
    "home.uchicago.edu",
    "sites.google.com",
)
_SITE_PREFIXES = ("view", "site", "a", "uchicago.edu")


# UChicago division and school sites: a shared "Website" link on every directory page of the
# division, never one person's lab (40 humanities faculty had the Arts & Humanities homepage).
_DIVISION_HOSTS = frozenset(
    {
        "artshumanities.uchicago.edu",
        "humanities.uchicago.edu",
        "physicalsciences.uchicago.edu",
        "psd.uchicago.edu",
        "socialsciences.uchicago.edu",
        "ssd.uchicago.edu",
        "biologicalsciences.uchicago.edu",
        "bsd.uchicago.edu",
        "college.uchicago.edu",
        "graham.uchicago.edu",
        "divinity.uchicago.edu",
    }
)
# A lab word ending a word of a host or path ("quilllab", "roe-lab", "harlow-group",
# "/labs/"), never inside one ("/collaborations", "/syllabus", "groupthink").
_NAMED_LAB = re.compile(r"(?:lab|group)s?(?![a-z])", re.IGNORECASE)
# UChicago department, school and institute sites (the hosts the directories in sources.toml
# are read from, without ".uchicago.edu"): the home page of one is a unit, never someone's lab,
# when only a generic label ("Website") points to it. A lab's own subdomain is not listed.
UNIT_HOSTS = frozenset(
    {
        *(h.removesuffix(".uchicago.edu") for h in _DIVISION_HOSTS),
        *[
            "anesthesia",
            "anthropology",
            "arthistory",
            "astrophysics",
            "benmay",
            "bfi",
            "biochem",
            "cam",
            "careeradvancement",
            "ccrf",
            "ceas",
            "cegu",
            "chemistry",
            "classics",
            "climate",
            "cms",
            "cns",
            "complit",
            "computerscience",
            "creativewriting",
            "cs",
            "datascience",
            "ealc",
            "ecologyandevolution",
            "economics",
            "efi",
            "english",
            "epic",
            "evbio",
            "events",
            "familymedicine",
            "gendersexuality",
            "genes",
            "geosci",
            "graduateannouncements",
            "harris",
            "history",
            "humdev",
            "ibd",
            "imb",
            "isac",
            "jfi",
            "kavlicosmo",
            "law",
            "linguistics",
            "mathematics",
            "medicine",
            "mgcb",
            "microbiology",
            "miurban",
            "mrsec",
            "music",
            "nelc",
            "neubauercollegium",
            "neurobiology",
            "neurology",
            "neuroscience",
            "neurosurgery",
            "oba.bsd",
            "obgyn",
            "ophthalmology",
            "pathology",
            "pediatrics",
            "philosophy",
            "physics",
            "pme",
            "political-science",
            "polsky",
            "psychiatry",
            "psychology",
            "radiology",
            "radonc",
            "rll",
            "salc",
            "slavic",
            "sociology",
            "ssa",
            "stat",
            "study-abroad",
            "surgery",
            "voices",
        ],
    }
)


def _excluded(host: str) -> bool:
    return host.removeprefix("www.") in _DIVISION_HOSTS or any(
        host == h or host.endswith("." + h) for h in _NOT_LABS
    )


def _unit_root(url: str) -> bool:
    """The home page of a UChicago site that does not name a lab (``linguistics.uchicago.edu/``):
    a department or division, not someone's lab, when only a generic label points to it."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    own = host.removesuffix(".uchicago.edu")
    return host.endswith(".uchicago.edu") and parts.path in ("", "/") and own in UNIT_HOSTS


# A person's page in a directory ("/people/ann-quill"), not a site of their own.
_DIRECTORY = re.compile(
    r"/(?:faculty|people|directory|profiles?|staff|bios?|experts?)/", re.IGNORECASE
)
_LAB_WORD = re.compile(r"\b(?:lab|labs|laboratory|group)\b", re.IGNORECASE)


def _lab_like(host: str, path: str) -> bool:
    """A host or path prefix that is a lab's own site: a lab or group word in its own host part
    or path (``quill-lab.example.edu``, ``/quill-group/``; never a department host)."""
    labels = [x for x in host.split(".") if x != "www"]
    return bool(_LAB_WORD.search(".".join(labels[:-2]) + path))


def off_directory(url: str) -> str | None:
    """``url`` unless it is a person's page in a directory: then the lab's own site when the page
    lies inside one (``quill-lab.example.edu/people/x``), else None."""
    parts = urlsplit(url)
    directory = _DIRECTORY.search(parts.path + "/")
    if directory is None:
        return url
    prefix = parts.path[: directory.start() + 1]
    if _lab_like((parts.hostname or "").lower(), prefix):
        return f"https://{parts.netloc}{prefix}"
    return None


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def _surname(name: str) -> str | None:
    tokens = normalized_name(name).split()
    return tokens[-1] if len(tokens) >= 2 and len(tokens[-1]) >= 3 else None


def _names_host(url: str, surname: str) -> bool:
    """The host's own part (no ``www``, top-level domain or, under a subdomain, the
    institution's domain: ``example-group`` of ``example-group.uchicago.edu``) names them."""
    labels = [x for x in (urlsplit(url).hostname or "").lower().split(".") if x != "www"]
    own = labels[:-2] if len(labels) >= 3 else labels[:-1]
    return surname in _letters("".join(own))


def _names_home(url: str, surname: str) -> bool:
    path = urlsplit(url).path
    return "~" in path and surname in _letters(path)


def _names_personal_path(url: str, surname: str) -> bool:
    """A site on a shared personal-site host whose own first path part names them
    (``voices.example.edu/aquill``, ``sites.google.com/view/lovelace-lab``)."""
    parts = urlsplit(url)
    if (parts.hostname or "").lower() not in _PERSONAL_HOSTS:
        return False
    segments = [x for x in parts.path.split("/") if x]
    while segments and segments[0].lower() in _SITE_PREFIXES:
        segments = segments[1:]
    return bool(segments) and surname in _letters(segments[0])


def find_lab(html: str, page_url: str, name: str) -> str | None:
    """The person's lab (or personal) site linked from their page ``page_url``, or None."""
    surname = _surname(name)
    if surname is None:
        return None
    if _names_host(page_url, surname) and not _excluded(urlsplit(page_url).hostname or ""):
        return page_url
    own = (urlsplit(page_url).hostname or "").lower()
    ranked: list[tuple[int, int, str]] = []
    generic: list[str] = []
    for n, link in enumerate(LexborHTMLParser(html).css("a[href]")):
        try:
            url = urljoin(page_url, (link.attributes.get("href") or "").strip())
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            continue
        if urlsplit(url).scheme not in ("http", "https") or host == own or _excluded(host):
            continue
        text = " ".join(link.text().split())
        labelled = _LAB_WORDS.search(f"{text} {url}") is not None
        if labelled and surname in _letters(text):
            ranked.append((0, n, url))
        elif (
            _names_host(url, surname)
            or _names_home(url, surname)
            or _names_personal_path(url, surname)
        ):
            ranked.append((1, n, url))
        elif _GENERIC_LABEL.fullmatch(text) and not _unit_root(url):
            site = off_directory(url)
            if site is not None:
                generic.append(site)
    if ranked:
        return min(ranked)[2]
    return generic[0] if len(set(generic)) == 1 else None


# A link text that is itself a lab's name: "Lantern Lab", "LUMEN lab site", "Laboratory for X".
# Groups and centres are left out: a link to one is mostly an affiliation or a shared area group
# (12 of 49 checked by hand on 2026-12-22 were the person's own).
_LAB = r"(?:labs?|laborator(?:y|ies))"
_NAMED_TAIL = re.compile(
    rf"^((?P<name>\S.*?)\s+{_LAB}(?:\s*\([^()]{{2,60}}\))?)"
    r"(?:\s+(?:web\s?site|site|web\s?page|home\s?page))?\.?$",
    re.IGNORECASE,
)
_NAMED_HEAD = re.compile(rf"^({_LAB}\s+(?:for|of|on)\s+(?P<name>[^:;|]+?))\.?$", re.IGNORECASE)
_NO_NAME = re.compile(r"[:;|\u201c\u201d\"\u2026?]|\d{4}|\bnational lab", re.IGNORECASE)
_SMALL_WORDS = frozenset({"and", "of", "for", "in", "on", "the", "to", "at", "&", "+", "with", "a"})
_PLAIN_WORDS = frozenset(
    {"our", "my", "research", "lab", "group", "this", "personal", "visit", "go", "working"}
)
_MAX_LAB_NAME = 100


def named_lab(text: str) -> str | None:
    """The lab's name when ``text`` (a link's) is one, written as a name (its longer words
    capitalized) with a word of its own ("Research Lab" has none); else None."""
    if len(text) > _MAX_LAB_NAME:
        return None
    text = re.sub(r"^(?:the|our|my)\s+", "", text, flags=re.IGNORECASE)
    match = _NAMED_HEAD.match(text) or _NAMED_TAIL.match(text)
    if match is None or _NO_NAME.search(text):
        return None
    words = [
        w
        for w in re.sub(r"\([^()]*\)", " ", match["name"]).split()
        if w.lower().strip(",.") not in _SMALL_WORDS
    ]
    if all(w.lower() in _PLAIN_WORDS for w in words):
        return None
    if any(len(w) > 3 and not re.match(r"[\W\d]*[A-Z0-9]", w) for w in words):
        return None
    return match[1]


def find_named_lab(html: str, page_url: str) -> tuple[str, str] | None:
    """(link, name) of the one lab a person's page names in a link of its own content (menus and
    footers left out); None when it names none or several. Nothing here says the lab is theirs:
    48 of 53 such links checked by hand were (2026-12-22), the others a former lab, a funder's
    or a dead page. So it is only ever a candidate (``LAB_NAMED_ON_PAGE``)."""
    own = (urlsplit(page_url).hostname or "").lower()
    found: dict[str, tuple[str, str]] = {}
    for link in LexborHTMLParser(_without_chrome(html)).css("a[href]"):
        name = named_lab(" ".join(link.text().split()))
        if name is None:
            continue
        try:
            url = urljoin(page_url, (link.attributes.get("href") or "").strip())
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            continue
        if urlsplit(url).scheme not in ("http", "https") or host == own or _excluded(host):
            continue
        if not _unit_root(url) and off_directory(url) == url:
            found.setdefault(canonical_url(url), (url, name))
    return next(iter(found.values())) if len(found) == 1 else None


# ---- title and research wording -------------------------------------------------------------

# A whole role word: "Lecturers" and "Instructors" are menu items ("Faculty and Lecturers").
# Emeritus before or after the rank, as directories print it ("Emeritus/Emerita, Professor",
# "Associate Professor, Emeritus").
_EMERITUS = r"Emerit(?:us|a)(?:/Emerit(?:us|a))?"
_ROLE = (
    rf"(?:{_EMERITUS},?\s+)?"
    r"(?:(?:Distinguished Service|Senior|Clinical|Research|Assistant|Associate|Adjunct|Visiting"
    r"|Instructional)"
    rf"\s+){{0,4}}(?:Professor|Lecturer|Instructor)(?!s)\b(?:,?\s+{_EMERITUS})?"
)
# Words that end the field: a unit name, or a page label after the title ("Professor of
# Chemistry Address: ...", "... of Medicine Clinical Interests", "... Contact", "... Websites").
_STOP = (
    r"(?!(?:Committee|Department|Institute|Center|Centre|Section|Program|Office|Address|Phone"
    r"|Contact|Websites?|Email|Fax|Biography|Clinical\s+Interests)\b)"
)
_FIELD = rf"(?:\s+(?:of|in)\s+(?:the\s+)?{_STOP}[A-Z][a-z]+(?:\s+{_STOP}[A-Z][a-z]+){{0,2}})?"
# A title starts at a word, or right after a name it runs into ("Jurek BennettAssociate ...").
_TITLE = re.compile(rf"(?:\b|(?<=[a-z])(?=[A-Z])){_ROLE}{_FIELD}")
_RESEARCH = re.compile(
    r"\b(?:research (?:interests?|focus(?:es)?|areas?|program|summary)|scholarly interests|"
    r"(?:my|his|her|their|our) (?:research|lab|laboratory|group)|"
    r"(?:lab|laboratory|group) (?:studies|focuses|investigates|uses|develops|works)|"
    r"(?:selected|recent) publications)\b",
    re.IGNORECASE,
)


_TRAINEE_TITLE = (
    r"(?:postdoctoral (?:scholar|fellow|researcher)|ph\.?d\.? (?:student|candidate)|"
    r"graduate student|research (?:associate|scientist)|associate fellow|teaching fellow|"
    r"visiting scholar)"
)
# What may follow a trainee title: the end, punctuation, a field ("in the Humanities") or a
# page label ("Email:"), never more title words ("Graduate Student Affairs Director").
_AFTER_TITLE = (
    r"(?=\s*(?:$|[,.;|(\n\u00b7\u2022\u2013\u2014-]|(?:in|Email|Address|Phone|Website)\b))"
)


def _own_trainee_title(text: str, name: str) -> str | None:
    """The person's own trainee title: a whole title (the allowlist, nothing after it but
    punctuation or the end) written right after their name, never one found elsewhere."""
    words = name.replace(".", " ").split()
    if len(words) < 2:
        return None
    full = r"\s+".join(re.escape(w) for w in words)
    found = re.search(
        rf"(?<!\w){full}\W{{1,4}}({_TRAINEE_TITLE}){_AFTER_TITLE}",
        text,
        re.IGNORECASE,
    )
    return found.group(1) if found else None


# How far from the person's name their own title is looked for.
_NEAR_NAME = 200
# What may stand between a name and its title: at most a few words, each capitalized (a named
# chair: "Ailsa L. and Leofric B. Example Professor") or a joining word or pronoun, never a
# phrase about something else ("wins award, congratulated by Professor ...").
_ADJACENT_WORDS = 6
_JOINING_WORDS = frozenset(
    {"and", "of", "the", "in", "she", "her", "hers", "he", "him", "his", "they", "them", "their"}
)
_WORD = re.compile(r"[^\W\d_][\w'’.-]*")
# Words between a name and a farther title that make it someone else's title ("Jurek Bennett
# wins award, congratulated by Professor Emeritus Becky Roe", "works with Becky Roe, Professor").
_OTHER_PERSON = re.compile(
    r"\b(?:by|with|from|under|says|said|congratulat\w*|award(?:s|ed)?|wins?|won|welcomes?"
    r"|students?|mentors?|advisors?|colleagues?|manager)\b"
)


def _adjacent(gap: str) -> bool:
    words = _WORD.findall(gap)
    return len(words) <= _ADJACENT_WORDS and all(
        w[0].isupper() or w.lower().rstrip(".") in _JOINING_WORDS for w in words
    )


def _mentions(text: str, name: str) -> list[re.Match[str]]:
    words = name.replace(".", " ").split()
    if len(words) < 2:
        return []
    full = r"\s+".join(re.escape(w) for w in words)
    # the name may run into the title ("Jurek BennettAssociate Professor"): no lower-case letter
    return list(re.finditer(rf"(?<!\w){full}(?-i:(?![a-z]))", text, re.IGNORECASE))


def _next_to_name(text: str, mentions: list[re.Match[str]]) -> str | None:
    """A title right after a mention of the name (a few capitalized words away at most),
    else a farther one within ``_NEAR_NAME`` characters with nothing between that points to
    another person, else one right before the name (a title the name runs into: "...
    Professor of Political Science Jurek Bennett")."""
    after = [(m, _TITLE.search(text, m.end(), m.end() + _NEAR_NAME)) for m in mentions]
    for mention, match in after:
        if match and _adjacent(text[mention.end() : match.start()]):
            return match.group(0)
    for mention, match in after:  # farther on ("Office: ... Interests: ... Professor")
        if match and not _OTHER_PERSON.search(text[mention.end() : match.start()]):
            return match.group(0)
    for mention in mentions:
        start = max(0, mention.start() - _NEAR_NAME)
        before = [
            m
            for m in _TITLE.finditer(text, start, mention.end())
            if m.start() < mention.start()
            and (m.end() >= mention.start() or _adjacent(text[m.end() : mention.start()]))
        ]
        if before:
            return before[-1].group(0)
    return None


def find_title(text: str, name: str | None = None) -> str | None:
    """The person's academic title in ``text`` ("Associate Professor of Medicine"), or None.
    With ``name``, a trainee title written right after that name ("Postdoctoral Scholar")
    comes first (a student or postdoc's page also names their professors), then a title
    next to the name (a few capitalized words away at most). A page that names the person
    with no title next to it gives None (another title there is someone else's); without
    ``name``, or on a page that never names them, the first title on the page."""
    mentions = _mentions(text, name) if name else []
    if name:
        own = _own_trainee_title(text, name) or _next_to_name(text, mentions)
        if own:
            return _without_name(own, name)
        if mentions:
            return None
    match = _TITLE.search(text)
    return _without_name(match.group(0), name) if match else None


def _without_name(title: str, name: str | None) -> str:
    """The title without the person's name that a field ran into ("... of Political Science
    Azra" before "Azra J. Quill is ...")."""
    names = {w.lower() for w in (name or "").replace(".", " ").split()}
    words = title.split(" ")
    while len(words) > 1 and words[-1].lower() in names:
        words.pop()
    return " ".join(words)


# Page chrome that lists roles of other people ("Faculty and Lecturers", "Emeriti").
_CHROME = "nav, footer, [role=navigation], [role=contentinfo]"


def _without_chrome(html: str) -> str:
    """The page without menus, footers and site headers (a header holding the page's h1,
    such as an article header with the person's name and title, stays)."""
    tree = LexborHTMLParser(html)
    for node in tree.css(_CHROME):
        node.decompose()
    for node in tree.css("header, [role=banner]"):
        if not node.css("h1"):
            node.decompose()
    return tree.html or ""


def find_page_title(html: str, name: str | None = None) -> str | None:
    """``find_title`` over the page's own content (menus, footers and site headers left
    out); the whole page when that finds nothing."""
    return find_title(page_text(_without_chrome(html))[:_MAX_TEXT], name) or find_title(
        page_text(html)[:_MAX_TEXT], name
    )


def research_text(text: str) -> bool:
    """The page describes research (not just a "Research" menu item)."""
    return _RESEARCH.search(text) is not None


# ---- search ---------------------------------------------------------------------------------

_SEARCH_BLOCK = re.compile(r"bots use DuckDuckGo|anomaly-modal|Please complete the following")


def is_blocked(html: str) -> bool:
    """A bot check rather than the page (a Cloudflare challenge or DuckDuckGo's)."""
    return challenge_page(html[:5000]) or _SEARCH_BLOCK.search(html) is not None


def _result_url(href: str) -> str:
    parts = urlsplit(urljoin("https://duckduckgo.com/", href))
    if parts.path == "/l/":
        return parse_qs(parts.query).get("uddg", [""])[0]
    return parts.geturl()


def parse_search(html: str, name: str) -> str | None:
    """The first result whose address names the person and whose title or address has a lab
    word (never a social site or directory), or None."""
    surname = _surname(name)
    if surname is None:
        return None
    for link in LexborHTMLParser(html).css("a.result__a"):
        url = _result_url(link.attributes.get("href") or "")
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or _excluded(host):
            continue
        title = " ".join(link.text().split())
        if surname in _letters(host + parts.path) and _LAB_WORDS.search(f"{title} {url}"):
            return url
    return None


def _display_name(raw: str) -> str:
    """The person's name for a search: degrees after a comma and parentheses dropped."""
    return " ".join(re.sub(r"\([^)]*\)", " ", raw.split(",")[0]).split())


# ---- cache ----------------------------------------------------------------------------------


# Version of the title parser. 2: menus, footers and site headers left out, whole role words
# only, a title near the person's name first, page labels end the field. An entry read by an
# older parser (no ``parser`` in the cache: 1) is re-read, and until then only an emeritus
# title from it is trusted (the old parser read "Lecturer" from a "Faculty and Lecturers" menu).
TITLE_PARSER = 2
_LEGACY_PARSER = 1
_TRUSTED_OLD_TITLE = re.compile(r"\bEmerit(?:us|a)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Entry:
    """What is known about one person's pages: their ``contacts``, the day a web search was
    run (None: never), whether the profile page was bot-walled, the OpenAlex count of
    recent works (``works``, None: unknown) with the day it was looked up, and the title
    ``parser`` version that read the page (``TITLE_PARSER``)."""

    contacts: Contacts
    searched: date | None = None
    blocked: bool = False
    works: int | None = None
    works_checked: date | None = None
    parser: int = TITLE_PARSER


ContactCache = dict[str, Entry]


def cache_key(item: Opportunity) -> str | None:
    """The canonical profile URL, else ``name:<normalized name>``; None without either."""
    if item.contact_url:
        return canonical_url(item.contact_url)
    key = normalized_name(item.contact_name or item.title)
    return f"name:{key}" if key else None


def _opt_date(value: object) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("date is not a string")
    return date.fromisoformat(value)


def _entry(raw: object) -> Entry:
    if not isinstance(raw, dict):
        raise TypeError("entry is not an object")
    blocked = raw.get("blocked", False)
    works = raw.get("works")
    if not isinstance(blocked, bool):
        raise TypeError("blocked is not a boolean")
    if works is not None and (isinstance(works, bool) or not isinstance(works, int)):
        raise TypeError("works is not an integer")
    parser = raw.get("parser", _LEGACY_PARSER)
    if isinstance(parser, bool) or not isinstance(parser, int):
        raise TypeError("parser is not an integer")
    return Entry(
        contacts=contacts_from_json(raw.get("contacts", {})) or Contacts(),
        searched=_opt_date(raw.get("searched")),
        blocked=blocked,
        works=works,
        works_checked=_opt_date(raw.get("works_checked")),
        parser=parser,
    )


def load_contacts(path: Path, *, today: date, warnings: list[str]) -> ContactCache:
    """The cache; missing: empty; corrupt: backed up with a warning, empty."""
    raw = load_versioned(path, "people", dict, today, warnings)
    if not raw:
        return {}
    try:
        return {str(k): _entry(v) for k, v in raw.items()}
    except (TypeError, ValueError):
        back_up_corrupt(path, today, warnings)
        return {}


def _plain(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Contacts):
        return {k: _plain(v) for k, v in vars(value).items()}
    return value


def save_contacts(path: Path, cache: ContactCache) -> None:
    people = {k: {f: _plain(v) for f, v in vars(e).items()} for k, e in sorted(cache.items())}
    atomic_write_json(path, {"version": STATE_VERSION, "people": people})


# ---- the step -------------------------------------------------------------------------------


@dataclass
class _Run:
    fetcher: Fetcher
    today: date
    search: bool
    stored: Mapping[str, str] = field(default_factory=dict)
    unread: int = 0
    search_failed: int = 0
    searches: int = 0
    search_blocked: bool = False
    blocked: list[str] = field(default_factory=list)


def _read_page(run: _Run, item: Opportunity, url: str) -> Entry | None:
    """Read the profile page: an entry, a blocked entry, or None when it failed to load."""
    name = item.contact_name or item.title
    try:
        html = run.fetcher.text(LABEL, url, allow=safe_url)
        walled = is_blocked(html)
    except SourceFailure as exc:
        if not re.search(r"HTTP (?:403|429|503)\b", str(exc)):
            run.unread += 1
            return None
        walled = True
    if walled:
        if url not in run.stored:  # not yet read by a human through `atelier unblock`
            run.blocked.append(url)
            return Entry(Contacts(page_url=url, checked=run.today), blocked=True)
        html = run.stored[url]
    email = person_email(html, name)
    lab = find_lab(html, url, name)
    email_url = url if email else None
    hop_ok = lab is not None and public_url(lab, https_only=True)
    if email is None and lab is not None and hop_ok and canonical_url(lab) != canonical_url(url):
        try:
            hop = run.fetcher.text(LABEL, lab, allow=lambda u: safe_url(u, https_only=True))
        except SourceFailure:
            hop = ""
        email = None if is_blocked(hop) else person_email(hop, name)
        email_url = lab if email else None
    text = page_text(html)[:_MAX_TEXT]
    named = find_named_lab(html, url) if lab is None else None
    status = LAB_FROM_PAGE if lab else None
    if named is not None:
        lab, status = named[0], LAB_NAMED_ON_PAGE
    return Entry(
        Contacts(
            email=email,
            email_url=email_url,
            lab_url=lab,
            lab_status=status,
            lab_name=named[1] if named is not None else None,
            page_url=url,
            title=find_page_title(html, name),
            page_read=True,
            research_text=research_text(text),
            checked=run.today,
        )
    )


def _search(run: _Run, called: str, entry: Entry | None) -> Entry | None:
    """``entry`` with a lab link from a web search (marked unverified), when one is found. ``called``:
    what a source other than a mail calls the person (``models.given_name``)."""
    name = _display_name(called)
    run.searches += 1
    url = SEARCH_URL + quote_plus(f'"{name}" lab "University of Chicago"')
    try:
        html = run.fetcher.text(LABEL, url)
    except SourceFailure:
        run.search_failed += 1
        return entry
    if is_blocked(html):
        run.search_blocked = True
        return entry
    base = entry or Entry(Contacts(checked=run.today))
    hit = parse_search(html, name)
    found = base.contacts
    if hit is not None:
        found = replace(found, lab_url=hit, lab_status=LAB_FROM_SEARCH)
    return replace(base, contacts=found, searched=run.today)


def _fresh(entry: Entry | None, today: date, max_age: int) -> bool:
    checked = entry.contacts.checked if entry else None
    return (
        entry is not None
        and not entry.blocked
        and entry.parser >= TITLE_PARSER
        and checked is not None
        and today - checked <= timedelta(days=max_age)
    )


def _untrusted(entry: Entry, title: str | None) -> bool:
    """A title read by an older parser (only an emeritus one is trusted, see above)."""
    return (
        entry.parser < TITLE_PARSER and bool(title) and not _TRUSTED_OLD_TITLE.search(title or "")
    )


def _apply(item: Opportunity, entry: Entry | None) -> Opportunity:
    if entry is None or entry.blocked:
        return item
    found = entry.contacts
    if _untrusted(entry, found.title):
        found = replace(found, title=None)
    return replace(item, contacts=found, contact_email=item.contact_email or found.email)


def distrust_old_titles(items: Iterable[Opportunity], cache: ContactCache) -> list[Opportunity]:
    """``items`` with ``contacts.title`` dropped where the cache entry was read by an older
    title parser (an emeritus title is kept), as ``read_contacts`` does. For runs that
    re-rank saved people without reading contacts (a light run, a profiles run, people
    carried over after a failed roster read): saved state may still hold titles the old
    parser read from page menus ("Lecturer" from "Faculty and Lecturers")."""
    out = []
    for item in items:
        key = cache_key(item) if item.type is OppType.LAB and item.contacts is not None else None
        entry = cache.get(key) if key is not None else None
        if (
            entry is not None
            and item.contacts is not None
            and _untrusted(entry, item.contacts.title)
        ):
            item = replace(item, contacts=replace(item.contacts, title=None))
        out.append(item)
    return out


# A lab link on this many people's records (different surnames) is a shared unit page.
SHARED_LAB_PEOPLE = 3


def _surname_of(item: Opportunity) -> str:
    tokens = normalized_name(item.contact_name or item.title).split()
    return tokens[-1] if tokens else ""


def _named_lab(url: str) -> bool:
    parts = urlsplit(url)
    return _NAMED_LAB.search(f"{parts.hostname or ''}{parts.path}") is not None


def drop_shared_labs(items: list[Opportunity]) -> list[Opportunity]:
    """``items`` with a lab link blanked (with its status and name) when
    ``SHARED_LAB_PEOPLE`` or more people with different surnames have it, unless the link
    names a lab ("quilllab.example.edu/members.php"): a division or department page that
    every directory page links to is nobody's lab."""
    surnames: dict[str, set[str]] = {}
    for item in items:
        lab = item.contacts.lab_url if item.contacts is not None else None
        if item.type is OppType.LAB and lab:
            surnames.setdefault(canonical_url(lab), set()).add(_surname_of(item))
    shared = {
        url
        for url, names in surnames.items()
        if len(names) >= SHARED_LAB_PEOPLE and not _named_lab(url)
    }
    out = []
    for item in items:
        found = item.contacts
        if found and found.lab_url and canonical_url(found.lab_url) in shared:
            item = replace(
                item, contacts=replace(found, lab_url=None, lab_status=None, lab_name=None)
            )
        out.append(item)
    return out


def _visit(run: _Run, item: Opportunity, old: Entry | None) -> Entry | None:
    entry = None if item.contact_url is None else _read_page(run, item, item.contact_url)
    if entry is not None and entry.blocked:
        return replace(old, blocked=True) if old is not None else entry
    readable = item.contact_url is None or entry is not None
    called = given_name(item)  # None: only a mail names them, and its words are not sent out
    if (
        called is not None
        and run.search
        and not run.search_blocked
        and readable
        and (entry is None or entry.contacts.lab_url is None)
    ):
        entry = _search(run, called, entry)
    if entry is not None and old is not None:  # keep the OpenAlex count
        entry = replace(entry, works=old.works, works_checked=old.works_checked)
    return entry


def read_contacts(
    fetcher: Fetcher,
    items: Iterable[Opportunity],
    cache: ContactCache,
    today: date,
    *,
    config: Any,
    warnings: list[str],
    stored: Mapping[str, str] | None = None,
    checkpoint: Callable[[ContactCache], None] | None = None,
    checkpoint_every: int = 25,
) -> tuple[list[Opportunity], ContactCache, list[str]]:
    """People with their ``contacts`` (and ``contact_email`` filled when it was empty), the
    updated cache and the bot-walled profile URLs (for the unblock queue). ``config`` is the
    profile's ``Researchers`` (``search``, ``budget``, ``max_age_days``). ``stored``: pages a
    human opened with ``atelier unblock`` (by URL), used when the live page is still walled.
    ``checkpoint``: called with the cache so far after every ``checkpoint_every`` pages, so
    a long run that is interrupted keeps what it read (the caller saves the final cache)."""
    run = _Run(fetcher, today, search=config.search, stored=stored or {})
    out: list[Opportunity] = []
    new = dict(cache)
    left = visited = 0
    for item in items:
        key = cache_key(item) if item.type is OppType.LAB else None
        if key is None:
            out.append(item)
            continue
        old = new.get(key)
        if _fresh(old, today, config.max_age_days):
            out.append(_apply(item, old))
            continue
        if visited >= config.budget:
            left += 1
            out.append(_apply(item, old))
            continue
        visited += 1
        entry = _visit(run, item, old)
        if entry is not None:
            new[key] = entry
        if entry is None and key.startswith("name:"):
            # unread, and kept by name alone: maybe another person with the same name
            out.append(item)
        else:
            out.append(_apply(item, entry if entry is not None else old))  # unread: what we knew
        if checkpoint is not None and visited % checkpoint_every == 0:
            checkpoint(new)
    _warn(run, left, warnings)
    return drop_shared_labs(out), new, run.blocked


def _warn(run: _Run, left: int, warnings: list[str]) -> None:
    if run.blocked:
        n = len(run.blocked)
        warnings.append(
            f"Contacts: {n} profile page{'s' if n > 1 else ''} hit a bot check (those on "
            "uchicago.edu wait for `atelier unblock`)"
        )
    if run.unread:
        s = "s" if run.unread > 1 else ""
        warnings.append(f"Contacts: {run.unread} profile page{s} could not be read")
    if run.search_blocked:
        warnings.append(
            f"Contacts: the web search for lab links hit a bot check after {run.searches} "
            "searches; no more searches this run"
        )
    if run.search_failed:
        warnings.append(f"Contacts: {run.search_failed} web search failed or was refused")
    if left:
        warnings.append(f"Contacts: per-run budget reached; {left} people left for later runs")
