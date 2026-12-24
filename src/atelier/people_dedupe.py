"""One row per real person: cross-listed faculty records are folded into one.

The directory sweep joins a person listed on several directories only when their profile
links share a host or their directories' fields overlap, so a professor cross-listed in two
departments (different hosts, different field words), plus the same person's OpenAlex or
roster record, still shows up as several rows. ``dedupe_people`` runs over the finished people
list and folds records of one person together.

Matching (never on a name alone):

* names are parsed by ``atelier.person_names``: credentials, parenthetical notes and " - topic"
  tails dropped, accents folded, a small nickname map ("Nati" -> "Nathan"), middle initials
  compatible when one list fits in the other. Records are compared only when surname and given
  name agree; "J. Bennett" never matches "Joran Bennett", nor "Yori Kobayashi" "Yorin Kobayashi". A listed short
  form of the given name ("Kris" and "Kristopher"), a leading initial ("Y. Quinn Doe" and "Yara
  Quinn Doe") and different middle initials agree only weakly: they need a concrete
  identifier other than a shared work title (two co-authors of one surname share papers). Lab
  rows ("Quill Laboratory (Elspet Quill)", "Bo Sample Lab") are compared under their
  PI's name.
* a *concrete identifier* joins two records of one name: the same email (or the same local part
  on two uchicago.edu addresses, as departments alias one address), the same OpenAlex author,
  the same per-person profile, lab or contact page (a directory's listing page never counts: a
  name-only entry gets it as its source URL; nor does a bare host, except a lab site at the root
  of its own host, "https://jurek-doe.org/", that only records of one name hold, no trainee or
  partner among them, and that is not a department's, institute's or platform's:
  ``_personal_labs``), or a shared work title. A concrete identifier joins common names and
  records in different department families too.
* *context* joins two UChicago records (at least one read off a roster) of an uncommon name
  (``PersonName.common``: "Wenxi Tsai", "Bo Sample" never join on context): one profile path on
  two UChicago hosts, rosters in one department family (``FAMILIES``: CS, Statistics and TTIC;
  Physics, JFI and PME), or an interdisciplinary roster (Neubauer Collegium, DSI) or a
  department-less record (NIH RePORTER, OpenAlex with a UChicago affiliation) listing someone
  on a department roster. Rosters in different families never join on context (except through
  one profile path on hosts known to publish one central directory, ``DIRECTORY_ALIASES``, or
  with a record read off a division's directory), nor do home
  departments in different families without a shared topic, an ambiguous nickname ("Sam" and
  "Samuel") or different middle initials. Shared topics alone never merge two records; they
  are only noted in the report.
* a *conflict* vetoes the merge: emails that do not match (group mailboxes are nobody's own),
  or both records listed on one directory (the same source) unless they carry the same profile
  link (a directory listing the name twice means two people). A group whose members would be
  joined through a third record but conflict with each other is not merged at all; context
  joins two groups only when no member of one conflicts with a member of the other.
* a lab row named only for a surname ("Harlow Lab") folds into the one person of that surname
  in its department family or with its lab page; with several or none it stays a lab row.

Pairs with the same key that are not merged are returned as ``ambiguous`` in the report
(``data/people_ambiguous.json``) so they can be checked by hand. *You said so* is the check by
hand: rows the user said are one person (People's = key, a record's ``same`` set in
``local/tracking.json``, ``said_same``) join after every other rule; a conflict or a clash of
names between the records either side holds still keeps them apart, changes no other join, and
the report says so.

The merged record is the *survivor*: a person's own row over a lab row, then a record read this
run over one carried with last run's data, then the record whose id (or a former id) was in the
previous run (so the person never re-keys), else a directory record, else the first.
Departments, topics, works, source URLs and sources are unioned; the profile and lab crawl come
from the best-evidenced record (most text, a verified lab) and the longest match reason is
kept; contacts, faculty status and check and enrichment come from the freshest record, blanks
filled from the others; a dismissal that reached a member through a re-key stays, and so does
one on every id the user saw when the survivor is new (``_dismissed``); the others'
ids, former ids and merged ids become the
survivor's ``merged_ids``, so stars, notes and statuses saved under them follow (a not-for-me on
a merged id never hides the person: see ``Opportunity.merged_ids``). People's rows show the
cleaned display name; a dash tail becomes a topic. ``Merge.rules`` names the rules that joined
each group.
"""

import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import combinations
from pathlib import Path
from urllib.parse import urlsplit

from atelier.models import (
    LAB_VERIFIED,
    Contacts,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    canonical_url,
    is_mail,
    named_apart_from_mail,
    only_mail,
)
from atelier.normalize import RECENT_WORKS_CAP
from atelier.person_names import (
    PersonName,
    looks_like_name,
    names_agree,
    parse_lab,
    parse_name,
)
from atelier.state import atomic_write_json

MIN_SHARED_FIELDS = 2
# Topics too broad to show two records are one person.
GENERIC_FIELDS = frozenset(
    {
        "machine learning",
        "statistics",
        "physics",
        "mathematics",
        "computer science",
        "data science",
        "artificial intelligence",
        "biology",
        "chemistry",
        "science",
        "engineering",
        "quantum",
    }
)
_UCHICAGO = "uchicago.edu"


@dataclass(frozen=True)
class Merge:
    """People folded into one: their names and ids (input order) and the surviving id."""

    names: tuple[str, ...]
    ids: tuple[str, ...]
    survivor: str
    departments: tuple[str, ...]
    rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ambiguous:
    """Two records with one name key that were not merged, and why."""

    names: tuple[str, str]
    ids: tuple[str, str]
    reason: str


@dataclass(frozen=True)
class PeopleReport:
    merges: tuple[Merge, ...]
    ambiguous: tuple[Ambiguous, ...]

    @property
    def removed(self) -> int:
        """Rows removed from the list by the merges."""
        return sum(len(m.ids) - 1 for m in self.merges)


def person_key(name: str) -> str:
    """The matching key for a person's name: given name (nicknames mapped) and surname
    (``atelier.person_names.parse_name``)."""
    return parse_name(name).key


def _union(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


ROLE_ADDRESSES = frozenset(
    [
        "info",
        "admin",
        "administrator",
        "dept",
        "department",
        "office",
        "contact",
        "help",
        "helpdesk",
        "webmaster",
        "web",
        "staff",
        "mail",
        "support",
        "enquiries",
        "inquiries",
        "general",
        "main",
        "hello",
        "hr",
        "jobs",
        "careers",
        "registrar",
        "students",
        "undergrad",
        "grad",
        "gradadmissions",
        "admissions",
        "faculty",
        "communications",
        "news",
        "events",
        "noreply",
        "no-reply",
    ]
)


def _role_address(email: str) -> bool:
    """A shared address (office, lab or group mailbox), not one person's."""
    local = email.partition("@")[0]
    return local in ROLE_ADDRESSES or local.endswith(("group", "lab"))


def _emails(item: Opportunity) -> set[str]:
    found = {
        item.contact_email,
        item.contacts.email if item.contacts else None,
        item.profile.email if item.profile else None,
    }
    return {
        e.strip().casefold()
        for e in found
        if e and "@" in e and not _role_address(e.strip().casefold())
    }


def _same_email(a: str, b: str) -> bool:
    if a == b:
        return True
    (la, _, da), (lb, _, db) = a.partition("@"), b.partition("@")
    return la == lb and all(d == _UCHICAGO or d.endswith("." + _UCHICAGO) for d in (da, db))


def _canon(url: str | None) -> str | None:
    """``canonical_url``, or None for a missing or malformed URL ("https://[bad]/x" raises in
    ``urlsplit``): one bad carried URL must never stop the whole fold."""
    if not url:
        return None
    try:
        return canonical_url(url)
    except ValueError:
        return None


def _canons(urls: Iterable[str | None]) -> set[str]:
    return {c for u in urls if (c := _canon(u))}


def _lab_urls(item: Opportunity) -> set[str]:
    """The item's own lab pages (a crawl that found the PI's lab or another lab is not one)."""
    urls = {
        item.contacts.lab_url if item.contacts else None,
        item.profile.lab_url if item.profile else None,
    }
    if item.lab_crawl and item.lab_crawl.lab_check not in ("mismatch", "pi_lab"):
        urls.add(item.lab_crawl.lab_url)
    return _canons(urls)


def _host_only(url: str) -> bool:
    return urlsplit(url).path in ("", "/")


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _pages(
    item: Opportunity, listings: Collection[str] = (), personal: Collection[str] = ()
) -> set[str]:
    """The item's own profile, contact and lab pages and OpenAlex author URLs. A directory
    entry without a profile link has the directory's listing page as its source URL, and
    ``listings`` names the configured ones: neither is a page of one person. A bare host
    ("https://cs.uchicago.edu/") is a page of nobody, unless it is a lab site in ``personal``
    (``_personal_labs``: "https://azra-tse.github.io/")."""
    urls: set[str | None] = {item.contact_url}
    for u in item.source_urls:
        if item.contact_url or not item.in_directory or "openalex.org" in u:
            urls.add(u)
    if item.contacts:
        urls.add(item.contacts.page_url)
    keys = _canons(urls) | _lab_urls(item)
    host_only = {k for k in keys if _host_only(k) and k not in personal}
    return keys - set(listings) - host_only


def _titles(item: Opportunity) -> set[str]:
    return {" ".join(w.casefold().split()) for w in item.recent_works}


def _topics(item: Opportunity) -> set[str]:
    return {f.casefold().strip() for f in item.fields} - GENERIC_FIELDS


def _openalex(item: Opportunity) -> set[str]:
    return _canons(u for u in item.source_urls if "openalex.org/a" in u.casefold())


def _profile_paths(item: Opportunity, listings: Collection[str] = ()) -> dict[str, set[str]]:
    """Paths of the item's UChicago profile pages (each with the hosts it was seen on), so one
    profile published under two host names (cs.uchicago.edu and computerscience.uchicago.edu)
    is seen as one page. Only paths of at least two segments count: "/people/" is a listing,
    not a person. Like ``_pages``, a configured listing (``listings``) and a directory entry's
    source URL when it has no profile link (its listing page) are nobody's profile."""
    urls: list[str | None] = [item.contact_url]
    urls += [u for u in item.source_urls if item.contact_url or not item.in_directory]
    if item.contacts:
        urls.append(item.contacts.page_url)
    out: dict[str, set[str]] = {}
    for u in _canons(urls) - set(listings):
        parts = urlsplit(u)
        host = (parts.hostname or "").removeprefix("www.")
        segments = [s for s in parts.path.split("/") if s]
        if (host == _UCHICAGO or host.endswith("." + _UCHICAGO)) and len(segments) >= 2:
            out.setdefault("/".join(segments).casefold(), set()).add(host)
    return out


def _evidence(
    a: Opportunity,
    b: Opportunity,
    listings: Collection[str] = (),
    personal: Collection[str] = (),
    *,
    weak: bool = False,
) -> str | None:
    """The concrete shared identifier that shows two records with agreeing names are one
    person, if any (see the module docstring). Names that agree only ``weak``ly (a nickname,
    a leading initial, different middle initials) never join on a shared work title: that is
    what two co-authors of one surname have in common."""
    if any(_same_email(x, y) for x in _emails(a) for y in _emails(b)):
        return "email"
    if _openalex(a) & _openalex(b):
        return "openalex"
    if _pages(a, listings, personal) & _pages(b, listings, personal):
        return "page"
    if not weak and _titles(a) & _titles(b):
        return "work"
    return None


def _same_topics(a: Opportunity, b: Opportunity) -> bool:
    return len(_topics(a) & _topics(b)) >= MIN_SHARED_FIELDS


def _conflict(a: Opportunity, b: Opportunity) -> str | None:
    ea, eb = _emails(a), _emails(b)
    if ea and eb and not any(_same_email(x, y) for x in ea for y in eb):
        return "different emails"
    if a.in_directory and b.in_directory and set(a.sources) & set(b.sources):
        ua, ub = a.contact_url, b.contact_url
        if not (ua and ub and _canon(ua) == _canon(ub)):
            return "one directory lists the name twice"
    return None


# ---- context: rosters, department families -------------------------------------------------

# Department families: rosters in one family often list the same person (a statistician on the
# CS and Statistics rosters). A unit can be in two families (the Neuroscience Institute is
# neuro and life sciences; the Chicago Quantum Exchange physical and computing). Rosters in no
# family (the Neubauer Collegium, the Data Science Institute) gather people from every field.
_FAMILY_WORDS: dict[str, tuple[str, ...]] = {
    "neuro": ("neuro", "psycholog"),
    "computing": (
        "computer", r"\bttic\b", "statistic", "computational and applied", "mathemat",
        r"\bmpcs\b", "quantum",
    ),
    "physical": (
        "physic", "fermi", "kavli", "franck", "astro", "quantum", "molecular engineering",
        r"\bpme\b", "chemi", "geophysic",
    ),
    "life": (
        "medicin", "genetic", "ben may", "biolog", "microbio", "ecolog", "evolution",
        "patholog", "pediatric", "surg", "anesthes", "radiolog", "radiation", "oncolog",
        "obstetric", "ophthalm", "biochem", "cancer", "nephrolog", "cardiolog", "endocrin",
        "gastro", "rheumat", "infectious", "pulmonary", "hematolog", "organismal",
        "neurobio", "neurosci", "neurolog", "neurosurg",
    ),
    "economics": (
        "econom", "becker friedman", "harris", "public policy", r"\blaw\b", r"\bepic\b",
        "booth", "business",
    ),
    "social": (
        "sociolog", "anthropolog", "human development", "social work", "crown family",
        "political",
    ),
    "humanities": (
        "humanit", "language", "literatur", "english", "philosoph", "histor",
        "classic", r"\bart\b", "cinema", "music", "divinity", "linguist", "creative writing",
        "ancient", "isac", "slavic", "asian", "romance", "theater", "theatre", "religio",
    ),
}  # fmt: skip
FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile("|".join(words), re.IGNORECASE)) for name, words in _FAMILY_WORDS.items()
)
# Rosters that list affiliates (institutes, centers, committees, programs, associates), not a
# home department: a person on one is usually also on their department's roster.
_AFFILIATE = re.compile(
    r"institute|collegium|center|centre|program|committee|affiliat|associate|scholar|members"
    r"|exchange|secondary|roster|research (?:faculty|staff|scientist)|visiting|division"
    r"|\bttic\b|mpcs|instructional|computational and applied",
    re.IGNORECASE,
)
# Sources that are not rosters: their records name no UChicago department.
_NOT_ROSTER = re.compile(r"^(?:openalex|nih reporter|ai-discovery|ccrf)", re.IGNORECASE)
_ROSTER_ORIGINS = frozenset({"directory", "ai"})


def families_of(unit: str) -> frozenset[str]:
    """The department families of a roster or department name (``FAMILIES``)."""
    return frozenset(name for name, rx in FAMILIES if rx.search(unit))


@dataclass(frozen=True)
class _Rec:
    """One record with what matching needs: its parsed ``name``; ``lab``: a lab row (named for
    its PI); ``uchicago``: listed by UChicago (a roster or directory, NIH RePORTER, or OpenAlex
    with a UChicago affiliation or a name on a UChicago page; not lab staff elsewhere);
    ``roster``: read off a roster or directory; ``families``: the department families of its
    rosters; ``explicit``: those of its home departments (rosters that are not affiliate
    lists, and a department named in its title); ``broad``: on rosters, none of them in a
    family (an interdisciplinary list such as the Neubauer Collegium's)."""

    item: Opportunity
    name: PersonName
    lab: bool
    uchicago: bool
    roster: bool
    families: frozenset[str]
    explicit: frozenset[str]
    broad: bool


def _record(item: Opportunity, name: PersonName, lab: bool, hints: tuple[str, ...]) -> _Rec:
    roster = item.origin in _ROSTER_ORIGINS or item.in_directory
    units = [u for u in (*item.sources, *item.departments) if not _NOT_ROSTER.match(u)]
    if not roster:
        units = []
    home = [u for u in units if not _AFFILIATE.search(u)]
    named = [h for h in hints if families_of(h)]
    families = {f for u in (*units, *named) for f in families_of(u)}
    explicit = {f for u in (*home, *named) for f in families_of(u)}
    uchicago = (
        roster
        or item.origin == "reporter"
        or (item.origin == "openalex" and item.faculty_check in ("listed", "affiliation"))
    )
    broad = bool(units) and not families
    return _Rec(item, name, lab, uchicago, roster, frozenset(families), frozenset(explicit), broad)


def _dept_clash(a: Iterable[_Rec], b: Iterable[_Rec]) -> bool:
    """Two records (or groups of records) with home departments in different families, no
    roster family in common and no shared topic: two people."""
    left, right = list(a), list(b)
    if not any(r.explicit for r in left) or not any(r.explicit for r in right):
        return False
    if {f for r in left for f in r.families} & {f for r in right for f in r.families}:
        return False
    return not (
        {t for r in left for t in _topics(r.item)} & {t for r in right for t in _topics(r.item)}
    )


# One profile path on two UChicago hosts may be one entry of a central directory published on
# several department hosts, or just one slug template on two unrelated sites. It joins across
# department families only when the hosts are known to publish one directory (the path starts
# with the platform's prefix and both hosts are on it) or one record was read off a division's
# central directory (``_DIVISION_DIRECTORY``); otherwise it is an ordinary context rule,
# checked after the department families.
PROFILE_PATH = "profile path"
DIRECTORY_ALIASES: dict[str, frozenset[str]] = {
    "directory/": frozenset(
        f"{h}.uchicago.edu"
        for h in (
            "anthropology", "divinity", "ealc", "economics", "harris", "history", "humanities",
            "humdev", "linguistics", "music", "political-science", "psychology", "rll",
            "sociology", "ssa",
        )
    ),
    "people/profile/": frozenset(
        f"{h}.uchicago.edu"
        for h in (
            "astrophysics", "cam", "chemistry", "efi", "geosci", "jamesfranckinstitute", "jfi",
            "kavlicosmo", "mathematics", "physics", "psd", "stat",
        )
    ),
}  # fmt: skip
_DIVISION_DIRECTORY = re.compile(r"division directory", re.IGNORECASE)


def _path_link(a: _Rec, b: _Rec, listings: Collection[str]) -> tuple[bool, bool]:
    """``(shared, aliased)``: the two records share a UChicago profile path, and the share is
    one central directory's entry (``DIRECTORY_ALIASES``, ``_DIVISION_DIRECTORY``)."""
    pa, pb = _profile_paths(a.item, listings), _profile_paths(b.item, listings)
    shared = pa.keys() & pb.keys()
    if not shared:
        return False, False
    if any(_DIVISION_DIRECTORY.search(s) for r in (a, b) for s in r.item.sources):
        return True, True
    aliased = any(
        path.startswith(prefix) and pa[path] & hosts and pb[path] & hosts
        for path in shared
        for prefix, hosts in DIRECTORY_ALIASES.items()
    )
    return True, aliased


def _context(a: _Rec, b: _Rec, listings: Collection[str] = ()) -> tuple[str | None, str | None]:
    """The context rule that joins two UChicago records of one uncommon name, or why not:
    ``(rule, None)`` or ``(None, reason)``. Rules: "department family" (their rosters share a
    family), "profile path" (one profile path on two UChicago hosts), "affiliate roster" (one
    is on an interdisciplinary roster, or names no department at all: NIH RePORTER, OpenAlex).
    Rosters in different families (an English professor and a Neuroscience Institute member)
    never join on context, except through one central directory's profile path
    (``PROFILE_PATH``)."""
    if not (a.uchicago and b.uchicago and (a.roster or b.roster)):
        return None, None
    agree = names_agree(a.name, b.name)
    if agree == "nickname":
        return None, "ambiguous nickname, no shared identifier"
    if agree == "middle":
        return None, "different middle initials"
    if agree == "initial":
        return None, "leading initial, no shared identifier"
    if a.name.common:
        return None, "common name, no shared identifier"
    path, aliased = _path_link(a, b, listings)
    if aliased:
        return PROFILE_PATH, None
    if _dept_clash([a], [b]):
        return None, "different departments and topics"
    overlap = a.families & b.families
    if a.families and b.families and not overlap:
        return None, "different department families"
    if path:
        return PROFILE_PATH, None
    if overlap:
        return "department family", None
    if not (a.roster and b.roster) or a.broad or b.broad:
        return "affiliate roster", None
    return None, None


def _first[T](values: Iterable[T | None]) -> T | None:
    return next((v for v in values if v is not None), None)


def _contacts(head: Opportunity, rest: list[Opportunity]) -> Contacts | None:
    pool = [c for c in (head.contacts, *(o.contacts for o in rest)) if c is not None]
    if not pool:
        return None
    out = pool[0]
    for other in pool[1:]:
        if not out.email and other.email:
            out = replace(out, email=other.email, email_url=other.email_url)
        if not out.lab_url and other.lab_url:
            out = replace(
                out, lab_url=other.lab_url, lab_status=other.lab_status, lab_name=other.lab_name
            )
        elif not out.lab_name and other.lab_name and _canon(out.lab_url) == _canon(other.lab_url):
            out = replace(out, lab_name=other.lab_name)  # one site, and only one copy has its name
        if not out.page_url and other.page_url:
            out = replace(
                out,
                page_url=other.page_url,
                page_read=other.page_read,
                title=out.title or other.title,
                research_text=out.research_text or other.research_text,
                checked=out.checked or other.checked,
            )
    for hand in (c for c in pool if c.lab_name_status == LAB_VERIFIED):
        out = replace(out, lab_name=hand.lab_name, lab_name_status=LAB_VERIFIED)
        if hand.lab_status == LAB_VERIFIED:
            return replace(out, lab_url=hand.lab_url, lab_status=LAB_VERIFIED)
    return out


def _status(head: Opportunity, rest: list[Opportunity]) -> tuple[str | None, str | None]:
    """The faculty status and its note: the head's, unless it has none or is "unverified" and
    another record knows better (then that record's note goes with it)."""
    donors = [head, *rest]
    best = next((o for o in donors if o.faculty_status not in (None, "unverified")), None)
    if best is None:
        best = head
    note = best.faculty_note or _first(o.faculty_note for o in donors)
    return best.faculty_status, note


def _profile_text(item: Opportunity) -> int:
    p = item.profile
    if p is None:
        return -1
    return len(p.summary or "") + len(p.own_words or "") + 20 * len(p.tags)


def _profile(everyone: list[Opportunity]) -> LabProfile | None:
    """The best-evidenced record's profile. When it has no checked one-liner and another copy has,
    that line comes along: the page would lose it."""
    best = _best(everyone, _profile_text).profile
    if best is None or (best.one_liner and best.one_liner_key):
        return best
    donor = _first(
        o.profile for o in everyone if o.profile and o.profile.one_liner and o.profile.one_liner_key
    )
    if donor is None:
        return best
    return replace(
        best,
        one_liner=donor.one_liner,
        one_liner_key=donor.one_liner_key,
        one_liner_model=donor.one_liner_model,
    )


def _crawl_text(item: Opportunity) -> int:
    c = item.lab_crawl
    if c is None:
        return -1
    return 1000 * (c.lab_check == "verified") + 100 * c.pages + len(c.evidence or "")


def _best(everyone: list[Opportunity], score: Callable[[Opportunity], int]) -> Opportunity:
    """The best-evidenced record by ``score``; the head (first) wins ties."""
    return max(everyone, key=score)


def _dismissed(
    head: Opportunity,
    rest: list[Opportunity],
    previous: Collection[str],
    dismissed: Collection[str],
) -> bool:
    """The folded person stays dismissed: the survivor is; or a member's dismissal reached it
    through a re-key (it has former ids, and one of them is in ``dismissed`` or its own id is
    not); or the survivor is new (its id unknown in ``previous``) and every known member is
    dismissed: the user dismissed the person under the only ids they saw."""
    if head.status is Status.DISMISSED:
        return True
    out = [o for o in rest if o.status is Status.DISMISSED]
    if any(
        o.former_ids and (o.id not in dismissed or any(f in dismissed for f in o.former_ids))
        for o in out
    ):
        return True
    known = [o for o in rest if _known(o, previous)]
    return (
        not _known(head, previous)
        and bool(known)
        and all(o.status is Status.DISMISSED for o in known)
    )


def _fold(
    group: list[Opportunity],
    survivor: int,
    previous: Collection[str] = (),
    dismissed_ids: Collection[str] = (),
) -> Opportunity:
    """The group folded into its ``survivor`` (see the module docstring). Contacts, faculty
    status and check and enrichment come from the freshest record first (latest
    ``last_checked``; the head among equals): a record carried over with last run's data
    never overrides what this run read. The dismissal rules are ``_dismissed``'s."""
    head = group[survivor]
    rest = [o for n, o in enumerate(group) if n != survivor]
    everyone = [head, *rest]
    fresh = sorted(everyone, key=lambda o: o.last_checked, reverse=True)
    status, note = _status(fresh[0], fresh[1:])
    dismissed = _dismissed(head, rest, previous, dismissed_ids)
    active = [o.research_active for o in everyone if o.research_active is not None]
    directory = _first(o for o in everyone if o.in_directory)
    ids = _union(i for o in rest for i in (o.id, *o.former_ids, *o.merged_ids))
    crawled = _best(everyone, _crawl_text)
    folded = replace(
        head,
        fields=_union(f for o in everyone for f in o.fields),
        departments=_union(d for o in everyone for d in o.departments),
        source_urls=_union(u for o in everyone for u in o.source_urls),
        sources=_union(s for o in everyone for s in o.sources),
        recent_works=_union(w for o in everyone for w in o.recent_works)[:RECENT_WORKS_CAP],
        merged_ids=_union(i for i in (*head.merged_ids, *ids) if i != head.id),
        contact_url=head.contact_url or _first(o.contact_url for o in rest),
        contact_email=head.contact_email or _first(o.contact_email for o in rest),
        contacts=_contacts(fresh[0], fresh[1:]),
        faculty_status=status,
        faculty_note=note,
        faculty_check=_first(o.faculty_check for o in fresh),
        research_active=(True if True in active else (active[0] if active else None)),
        research_evidence=_union(e for o in everyone for e in o.research_evidence),
        extras=_first(o.extras for o in fresh),
        profile=_profile(everyone),
        lab_crawl=crawled.lab_crawl,
        why_match=max((o.why_match for o in everyone), key=len),
        first_seen=min(o.first_seen for o in everyone),
        last_checked=fresh[0].last_checked,
        stale=all(o.stale for o in everyone),
        status=Status.DISMISSED if dismissed else head.status,
        in_directory=directory is not None,
        origin=head.origin if head.in_directory or directory is None else directory.origin,
    )
    return named_apart_from_mail(folded, everyone)


def _known(item: Opportunity, previous: Collection[str]) -> bool:
    return item.id in previous or any(f in previous for f in item.former_ids)


def _survivor(group: list[_Rec], previous: Collection[str]) -> int:
    """A record another source than a mail made (what a mail names is nobody's own record), then a
    person's own row over a lab row, then a record read this run over one carried with
    last run's data (an older ``last_checked``), then a record known in the previous run by
    its id or a former id (so the person never re-keys), then a directory record, then the
    first."""
    newest = max(r.item.last_checked for r in group)
    return min(
        range(len(group)),
        key=lambda n: (
            only_mail(group[n].item),
            group[n].lab,
            group[n].item.last_checked < newest,
            not _known(group[n].item, previous),
            not group[n].item.in_directory,
            n,
        ),
    )


class _Groups:
    """Union-find over a bucket's records, remembering the rule behind each join."""

    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rules: dict[int, set[str]] = {i: set() for i in range(size)}

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i: int, j: int, rule: str) -> None:
        ri, rj = self.find(i), self.find(j)
        low, high = min(ri, rj), max(ri, rj)
        if low != high:
            self.parent[high] = low
            self.rules[low] |= self.rules.pop(high)
        self.rules[low].add(rule)

    def members(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            out.setdefault(self.find(i), []).append(i)
        return out


YOU_SAID = "you said so"
SAID_BUT = "you said one person, but "  # a refused join's reason starts with it


def said_same(path: Path, warnings: list[str]) -> tuple[tuple[str, str], ...]:
    """The pairs of records the user said are one person: every two ids of each record's
    ``same`` set in ``local/tracking.json`` (People's = key, saved by ``atelier serve``), the
    record's own id with them. The set holds the id = was pressed on too, so it says the same
    under whichever id the page moves the record to after a fold. A missing file gives none; an
    unreadable one gives none and a warning (those people stay apart this run)."""
    if not path.exists():
        return ()
    try:
        records = json.loads(path.read_text(encoding="utf-8"))["items"]
        if not isinstance(records, dict):
            raise TypeError("items is not an object")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warnings.append(
            f"People dedupe: could not read your tracking file ({type(exc).__name__}); the "
            "people you said are one person stay apart this run"
        )
        return ()
    return tuple(
        pair
        for key, rec in records.items()
        if isinstance(rec, dict) and isinstance(rec.get("same"), list)
        for pair in combinations(
            dict.fromkeys([str(key), *(i for i in rec["same"] if isinstance(i, str) and i)]), 2
        )
    )


def _ids(item: Opportunity) -> set[str]:
    return {item.id, *item.former_ids, *item.merged_ids}


def _said(a: Opportunity, b: Opportunity, said: Collection[frozenset[str]]) -> bool:
    ids_a, ids_b = _ids(a), _ids(b)
    return any(frozenset((x, y)) in said for x in ids_a for y in ids_b)


def _components(
    bucket: list[_Rec],
    listings: Collection[str],
    apart: Collection[str],
    personal: Collection[str] = (),
    said: Collection[frozenset[str]] = frozenset(),
) -> tuple[list[tuple[list[int], tuple[str, ...]]], list[Ambiguous]]:
    """Groups of positions in ``bucket`` that are one person (with the rules that joined
    them), and the unmerged pairs. Concrete identifiers join first; a group whose members
    conflict is not merged at all. Context rules then join groups of one uncommon name only
    when no member of one conflicts with a member of the other. What the user said (``said``)
    joins last, on the same condition, so a pair that is refused changes no other join."""
    groups = _Groups(len(bucket))
    reasons: dict[tuple[int, int], str] = {}
    weak: list[tuple[int, int, str, bool]] = []
    blocked: dict[tuple[int, int], str] = {}
    told: list[tuple[int, int]] = []
    for i, a in enumerate(bucket):
        for j in range(i + 1, len(bucket)):
            b = bucket[j]
            agree = names_agree(a.name, b.name)
            if agree is None:
                continue
            veto = _conflict(a.item, b.item)
            if a.item.id in apart and b.item.id in apart:
                veto = "split after the contacts step read a different email"
            if _said(a.item, b.item, said):
                told.append((i, j))
            proof = (
                None
                if veto
                else _evidence(a.item, b.item, listings, personal, weak=agree != "same")
            )
            if proof:
                groups.join(i, j, proof)
                continue
            rule, why = (None, None) if veto else _context(a, b, listings)
            if rule:
                bypass = rule == PROFILE_PATH and _path_link(a, b, listings)[1]
                weak.append((i, j, rule, bypass))
            if veto:
                blocked[(i, j)] = veto
            reasons[(i, j)] = (
                veto
                or why
                or (
                    "same name, only topics overlap"
                    if _same_topics(a.item, b.item)
                    else "same name, no corroboration"
                )
            )

    def _names_clash(i: int, j: int) -> str | None:
        # two names that are different people's ("Yan" and "Yang") or carry different middle
        # initials never join through a third record ("Yorin Kobayashi" on both their papers)
        if names_agree(bucket[i].name, bucket[j].name) in (None, "middle"):
            return "different names"
        return None

    split: set[int] = set()
    for members in groups.members().values():
        clash = {
            (i, j): v
            for i in members
            for j in members
            if i < j and (v := _conflict(bucket[i].item, bucket[j].item) or _names_clash(i, j))
        }
        if clash:
            split |= set(members)
            for pair, v in clash.items():
                reasons[pair] = f"{v} (joined through a third record)"
    for i, j, rule, path in weak:
        if i in split or j in split or groups.find(i) == groups.find(j):
            continue
        both = groups.members()
        left, right = both[groups.find(i)], both[groups.find(j)]
        lf = {f for x in left for f in bucket[x].families}
        rf = {f for y in right for f in bucket[y].families}
        if lf and rf and not lf & rf and not path:
            continue  # joined through a department-less record, rosters in different families
        far = not path and _dept_clash([bucket[x] for x in left], [bucket[y] for y in right])
        if not far and all(
            (min(x, y), max(x, y)) not in blocked
            and names_agree(bucket[x].name, bucket[y].name) == "same"
            for x in left
            for y in right
        ):
            groups.join(i, j, rule)
    parts: list[tuple[list[int], set[str]]] = []
    for root, ms in groups.members().items():
        parts += [([m], set()) for m in ms] if set(ms) & split else [(ms, groups.rules[root])]
    refused: set[tuple[int, int]] = set()
    for i, j in told:
        one, two = (next(p for p in parts if n in p[0]) for n in (i, j))
        if one is two:
            continue  # joined already
        why = blocked.get((i, j)) or _names_clash(i, j)
        if why is None:
            between = [(min(x, y), max(x, y)) for x in one[0] for y in two[0]]
            found = (blocked.get(p) or _names_clash(*p) for p in between)
            why = next((f"{w} with a row it is joined to" for w in found if w), None)
        if why:
            refused.add((i, j))
            reasons[(i, j)] = f"{SAID_BUT}{why}"
            continue
        parts = [p for p in parts if p is not one and p is not two]
        parts.append((sorted(one[0] + two[0]), one[1] | two[1] | {YOU_SAID}))
    merged = [(ms, tuple(sorted(rules))) for ms, rules in sorted(parts) if len(ms) > 1]
    joined = {m for ms, _ in merged for m in ms}
    unmerged = [
        Ambiguous(
            (bucket[i].item.title, bucket[j].item.title),
            (bucket[i].item.id, bucket[j].item.id),
            reasons[(i, j)],
        )
        for (i, j) in sorted(reasons)
        if (i, j) in refused or (i not in joined and j not in joined)
    ]
    return merged, unmerged


# Hosts whose root is nobody's lab: the university's and shared platforms' home pages.
PLATFORM_HOSTS = frozenset(
    {
        "uchicago.edu", "github.io", "github.com", "gitlab.com", "google.com",
        "sites.google.com", "scholar.google.com", "linkedin.com", "twitter.com", "x.com",
        "orcid.org", "openalex.org", "researchgate.net", "wordpress.com", "medium.com",
        "substack.com", "academia.edu", "wixsite.com", "squarespace.com", "notion.site",
    }
)  # fmt: skip
# A host whose pages belong to this many different surnames serves many people (a department,
# a division, an institute): its root is not one person's lab site.
SHARED_HOST_SURNAMES = 4
# Statuses of people who hold their PI's or host institution's lab site, not their own: a
# root such a record holds is nobody's personal site.
NOT_OWN_LAB = frozenset({"trainee", "partner"})


def _one_person(recs: list[_Rec]) -> bool:
    """Every record names one person: names agree pairwise (a listed nickname or a leading
    initial counts, different middle initials do not), or a lab row named only for the
    surname ("Roe Lab")."""

    def surname(r: _Rec) -> str:
        lab = parse_lab(r.item.title) if r.lab and not r.name.surname else None
        return lab.surname if lab else r.name.surname

    def fits(a: _Rec, b: _Rec) -> bool:
        if not a.name.given or not b.name.given:
            return bool(surname(a)) and surname(a) == surname(b)
        return names_agree(a.name, b.name) not in (None, "middle")

    return all(fits(a, b) for n, a in enumerate(recs) for b in recs[n + 1 :])


def _personal_labs(recs: Iterable[_Rec], listings: Collection[str]) -> frozenset[str]:
    """Lab sites at the root of their own host ("https://jurek-doe.org/") that identify one
    person: every record holding it names one person (``_one_person``: a PI's site inherited
    by lab members is not personal), no trainee or partner holds it (``NOT_OWN_LAB``), not a
    platform's root (``PLATFORM_HOSTS``), not the host of a configured listing and not a host
    whose pages belong to ``SHARED_HOST_SURNAMES`` or more surnames (a department's or
    institute's site)."""
    surnames: dict[str, set[str]] = {}
    holders: dict[str, list[_Rec]] = {}
    borrowed: set[str] = set()
    for rec in recs:
        item = rec.item
        own = _lab_urls(item)
        for u in own:
            if not _host_only(u):
                continue
            if item.faculty_status in NOT_OWN_LAB:
                borrowed.add(u)
            holders.setdefault(u, []).append(rec)
        urls = {item.contact_url, *item.source_urls}
        if item.contacts:
            urls.add(item.contacts.page_url)
        for u in _canons(urls) | own:
            surnames.setdefault(_host(u), set()).add(rec.name.surname)
    shared = {_host(u) for u in listings} | PLATFORM_HOSTS
    return frozenset(
        u
        for u, held in holders.items()
        if u not in borrowed
        and _host(u) not in shared
        and len(surnames.get(_host(u), ())) < SHARED_HOST_SURNAMES
        and _one_person(held)
    )


def _parse(item: Opportunity) -> _Rec:
    """The record for one person or lab row (``_Rec``)."""
    lab = parse_lab(item.title) if item.contact_name is None else None
    if lab is not None and lab.pi is not None:
        return _record(item, lab.pi, True, lab.hints)
    if lab is not None:
        return _record(item, PersonName(item.title, "", (), ""), True, lab.hints)
    name = parse_name(item.contact_name or item.title)
    return _record(item, name, False, name.notes)


def _bucket_key(rec: _Rec) -> str:
    """Records that may be one person share a bucket: the same surname (given names are
    compared by ``names_agree``: "Y. Quinn Doe" may be "Yara Quinn Doe")."""
    return rec.name.surname


def _clean(item: Opportunity) -> Opportunity:
    """A person's row with its own name cleaned (never the name of a record folded into it, which may
    be a mail's); a dash tail ("Jurek Doe - Example Imaging") is kept as a topic."""
    name = parse_name(item.contact_name or item.title)
    shown = name.display
    if not shown or shown == item.title or not looks_like_name(shown):
        return item
    fields = item.fields if not name.tail else _union((*item.fields, name.tail))
    contact = shown if item.contact_name else None
    return replace(item, title=shown, contact_name=contact, fields=fields)


def _lab_surnames(
    items: list[Opportunity], listings: Collection[str], personal: Collection[str] = ()
) -> tuple[list[Opportunity], list[Merge]]:
    """Fold a lab row named only for a surname ("Harlow Lab") into the one person row of
    that surname in the same department family or with the same lab page. Several such people
    (two Yangs in one family) or none: the lab row stays."""
    recs = [_parse(i) if i.type is OppType.LAB else None for i in items]
    people: dict[str, list[int]] = {}
    for n, r in enumerate(recs):
        if r is not None and not r.lab and r.name.surname and r.uchicago:
            people.setdefault(r.name.surname, []).append(n)
    target: dict[int, list[int]] = {}
    for n, r in enumerate(recs):
        lab = parse_lab(items[n].title) if r is not None and r.lab and not r.name.key else None
        if lab is None or r is None:
            continue
        hits = [
            p
            for p in people.get(lab.surname, [])
            if not _conflict(items[p], r.item)
            and (
                (recs[p].families & r.families)  # type: ignore[union-attr]
                or _pages(items[p], listings, personal) & _pages(r.item, listings, personal)
            )
        ]
        if len(hits) == 1:
            target.setdefault(hits[0], []).append(n)
    gone = {n for ns in target.values() for n in ns}
    merges: list[Merge] = []
    out: list[Opportunity] = []
    for n, item in enumerate(items):
        if n in gone:
            continue
        if n in target:
            group = [item, *(items[m] for m in target[n])]
            item = _fold(group, 0)
            merges.append(
                Merge(
                    tuple(o.title for o in group),
                    tuple(o.id for o in group),
                    item.id,
                    item.departments,
                    ("lab named for the surname",),
                )
            )
        out.append(item)
    return out, merges


def dedupe_people(
    items: list[Opportunity],
    *,
    previous_ids: Collection[str] = (),
    listing_urls: Iterable[str] = (),
    apart: Collection[str] = (),
    dismissed: Collection[str] = (),
    together: Iterable[tuple[str, str]] = (),
) -> tuple[list[Opportunity], PeopleReport]:
    """Fold records of one person into one (see the module docstring). Other items and people
    with an empty name key pass through; records whose ids are in ``apart`` (a merge undone by
    ``split_conflicts``) are never merged with each other; ``dismissed`` are the ids the user
    dismissed (``_dismissed``); ``together`` are pairs of ids the user said are one person
    (``said_same``); a merged person sits where their first record was. People's rows get their
    cleaned display names."""
    listings = _canons(listing_urls)
    said = {frozenset(p) for p in together if len(set(p)) == 2}
    recs: dict[int, _Rec] = {}
    buckets: dict[str, list[tuple[int, _Rec]]] = {}
    for n, item in enumerate(items):
        if item.type is not OppType.LAB:
            continue
        rec = recs[n] = _parse(item)
        if key := _bucket_key(rec):
            buckets.setdefault(key, []).append((n, rec))
    personal = _personal_labs(recs.values(), listings)
    replaced: dict[int, Opportunity] = {}
    gone: set[int] = set()
    merges: list[Merge] = []
    ambiguous: list[Ambiguous] = []
    for bucket in buckets.values():
        if len(bucket) < 2:
            continue
        groups, unmerged = _components([r for _, r in bucket], listings, apart, personal, said)
        ambiguous += unmerged
        for members, rules in groups:
            group = [bucket[m] for m in members]
            pick = _survivor([r for _, r in group], previous_ids)
            folded = _fold([r.item for _, r in group], pick, previous_ids, dismissed)
            replaced[group[0][0]] = folded if group[pick][1].lab else _clean(folded)
            gone |= {n for n, _ in group[1:]}
            merges.append(
                Merge(
                    tuple(r.item.title for _, r in group),
                    tuple(r.item.id for _, r in group),
                    folded.id,
                    folded.departments,
                    rules,
                )
            )
    out = [
        replaced.get(n) or (_clean(item) if n in recs and not recs[n].lab else item)
        for n, item in enumerate(items)
        if n not in gone
    ]
    out, by_surname = _lab_surnames(out, listings, personal)
    return out, PeopleReport(tuple(merges + by_surname), tuple(ambiguous))


def _names_differ(a: Opportunity, b: Opportunity) -> bool:
    x, y = (parse_name(o.contact_name or o.title) for o in (a, b))
    return names_agree(x, y) in (None, "middle")


def fold_known(
    items: Sequence[Opportunity],
    groups: Iterable[Sequence[str]],
    *,
    always: bool = False,
    sure: bool = False,
) -> list[Opportunity]:
    """Fold each group of ids known to be one person, the first of a person's own rows leading (a
    directory record before others). Emails that differ, or one directory listing both, keep the group
    apart, unless ``sure`` (somebody looked: they are one) or ``always``: the first id is the person, and
    the others are records of their lab, whose status and dates are not theirs."""
    at = {i.id: i for i in items}
    out = {i.id: i for i in items}
    for group in groups:
        members = [out[i] for i in dict.fromkeys(group) if i in out]
        if len(members) < 2:
            continue
        if always:
            head, rest = members[0], members[1:]
            rest = [
                replace(o, last_checked=min(o.last_checked, head.last_checked), stale=head.stale)
                for o in rest
            ]
            sources = [s for o in rest for s in o.sources if is_mail(s) or only_mail(head)]
            folded = replace(
                _fold([head, *rest], 0),
                faculty_status=head.faculty_status,
                faculty_note=head.faculty_note,
                # a lab's sources are not the person's, but what a mail said stays marked as such, and
                # so does that something else than a mail knows them
                sources=_union((*head.sources, *sources)),
                departments=head.departments,
            )
            folded = named_apart_from_mail(folded, members)
        else:
            pairs = [(a, b) for n, a in enumerate(members) for b in members[n + 1 :]]
            if not sure and any(_conflict(a, b) or _names_differ(a, b) for a, b in pairs):
                continue
            pick = min(
                range(len(members)),
                key=lambda n: (not members[n].in_directory, only_mail(members[n]), n),
            )
            head = members[pick]
            folded = _fold(members, pick)
        for member in members:
            del out[member.id]
        out[head.id] = folded
    return [out[i] for i in at if i in out]


def namesakes(
    items: Iterable[Opportunity], *, listing_urls: Iterable[str] = ()
) -> dict[str, list[dict[str, str | None]]]:
    """For each People row, the other rows whose names the dedupe reads as one person's
    (``names_agree`` "same", "nickname" or "initial": "Wren M Hollis" and "Wren M. Hollis",
    "Bill Tamsin" and "William L. Tamsin"), so People's = can offer every row a "you said so"
    would fold, not only rows printed alike. Each is ``{"id", "apart"}``: ``apart`` is why the
    dedupe (``_components``, asked with this pair said to be one person) still keeps the two
    apart ("different emails", or a clash with a third record it joins to one of them), or
    None: it folds them. Names with different middle initials are left out: a group holding
    them is never folded."""
    listings = _canons(listing_urls)
    out: dict[str, list[dict[str, str | None]]] = {}
    buckets: dict[str, list[_Rec]] = {}
    recs = [_parse(i) for i in items if i.type is OppType.LAB]
    for rec in recs:
        if key := _bucket_key(rec):
            buckets.setdefault(key, []).append(rec)
    personal = _personal_labs(recs, listings)
    for bucket in buckets.values():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1 :]:
                if names_agree(a.name, b.name) in (None, "middle"):
                    continue
                pair = (a.item.id, b.item.id)
                _, unmerged = _components(bucket, listings, (), personal, {frozenset(pair)})
                apart = next(
                    (
                        u.reason.removeprefix(SAID_BUT)
                        for u in unmerged
                        if u.ids == pair and u.reason.startswith(SAID_BUT)
                    ),
                    None,
                )
                out.setdefault(a.item.id, []).append({"id": b.item.id, "apart": apart})
                out.setdefault(b.item.id, []).append({"id": a.item.id, "apart": apart})
    return out


def save_report(
    path: Path, merges: Iterable[Merge], ambiguous: Iterable[Ambiguous], today: date
) -> None:
    """Write ``data/people_dedupe.json``: who was folded together and the same-name pairs that
    were left apart for lack of proof."""
    atomic_write_json(
        path,
        {
            "version": 1,
            "date": today.isoformat(),
            "merged": [
                {
                    "names": list(m.names),
                    "ids": list(m.ids),
                    "survivor": m.survivor,
                    "departments": list(m.departments),
                    "rules": list(m.rules),
                }
                for m in merges
            ],
            "ambiguous": [
                {"names": list(a.names), "ids": list(a.ids), "reason": a.reason} for a in ambiguous
            ],
        },
    )


def split_conflicts(
    items: list[Opportunity], folded: Mapping[str, list[Opportunity]]
) -> tuple[list[Opportunity], set[str]]:
    """Undo merges that later data contradicts. ``folded`` maps a survivor's id to the records
    folded into it. When the email the contacts step read for the survivor matches none of the
    addresses another folded record had, the originals come back; the survivor's own original takes
    the survivor's contacts, research signal and enrichment. Returns the items and the
    survivors' ids that were split."""
    split: set[str] = set()
    out: list[Opportunity] = []
    for item in items:
        originals = folded.get(item.id)
        if originals is None:
            out.append(item)
            continue
        mine = next((o for o in originals if o.id == item.id), None)
        read = {e for e in (item.contacts.email,) if e} if item.contacts else set()
        read = {e.strip().casefold() for e in read}
        # the survivor's own directory address may differ from its page's (an alias): only the
        # other records' addresses can contradict what the survivor's page says
        clash = any(
            (theirs := _emails(o)) and not any(_same_email(r, t) for r in read for t in theirs)
            for o in originals
            if o is not mine and read
        )
        if not clash:
            out.append(item)
            continue
        split.add(item.id)
        out += [
            replace(
                o,
                contacts=item.contacts,
                extras=item.extras,
                profile=item.profile,
                research_active=item.research_active,
                research_evidence=item.research_evidence,
                faculty_check=item.faculty_check or o.faculty_check,
            )
            if o.id == item.id
            else o
            for o in originals
        ]
    return out, split
