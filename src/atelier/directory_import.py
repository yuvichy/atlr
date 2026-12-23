"""``atlr directory import``: the survey of every department, center and lab, folded into one file.

A survey is a folder of JSON files, one per part of the university, each written by reading the
public pages of its units: ``{"generated", "sources": [...], "people": [...], "labs": [...]}``. The
parts overlap on purpose (a center lists labs its departments list too), use their own words for
roles and organizations, and mix a page's words with notes about it. ``collect`` turns them into
``directory.json``, which ``atelier.directory`` reads; the files themselves are never changed.

* **One lab, one row.** Rows of one lab are folded when the organization is the same and either the
  name and a leader agree, or the site and a leader do, or both are named for the one person who
  leads them ("Quill Lab", "Ada Quill Laboratory"). The fullest row leads; the others fill its blanks.
  Two labs of one name with different leaders stay two.
* **What is no lab is left out, and counted:** student groups, graduate workshops, core facilities,
  courses, exhibitions, offices, what has ended, and labs at another university.
* **Only what a page says.** An event without a day is not dated. A sentence about undergraduates
  or how to join is kept only when it is the page's own; its code comes from its words, and words that
  fit no code are left out. ``checked`` is the day the part was read.
* **The finished survey** (``directory.json`` in the folder, or the file itself) has the parts joined
  already, in words of its own ("name", "url", leaders with the id of their entry). Its rows are then the
  only ones read; the parts beside it still say which lists were read. Rows nobody understands stop the
  import (``_understood``): it never replaces a directory with less.
* **By hand:** ``directory-fixes.toml`` beside the output corrects a row, and wins over every part::

      [[lab]]
      name = "Lantern Lab"     # the name and organization it has after the import
      org = "UChicago"
      leader = "Ann Quill"     # only where two labs have that name; or site = "https://..."
      field = "ai"             # any of: field, others, rename, leaders, url, to_org, drop,
      kind = "lab"             # kind: what it is, over what its name and the reader say;
      status = "leader has left"  # status: that, "inactive" or "active";
      merge = ["Lantern Light Lab"]  # merge: other rows of this lab, by name or {name, org, leader, site};
      aka = ["LLL"]            # aka: other names it goes by
      # what somebody read about undergraduates on the lab's page: open, has, had or no with the page's
      # words, or "blank" (read, says nothing); own = false: the words are a reader's, not the page's
      undergrads = {code = "open", quote = "...", url = "https://...", checked = "2026-12-22"}
      how_to_join = {quote = "...", url = "https://...", checked = "2026-12-22"}
      # another organization the survey read into this row gets a row of its own, with the names, pages,
      # people and news that are its own; ``url`` and ``leaders`` of the fix say whose the rest is
      split = [{name = "Lantern Exchange", url = "https://...", leaders = ["Bo Reed"], works_on = "..."}]
      [[not_ours]]             # a lab atlr read off a page that is no lab of ours
      name = "Far Lab"         # and, or instead, its address: site = "https://..."
      [[person]]
      name = "Ann Quill"
      field = "ai"
      same = ["1f0c...", "9ab2..."]  # ids of people in atlr that are one, also with two addresses
"""

import json
import re
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from atelier.fields import MAX_OTHERS, FieldList
from atelier.lab_kind import is_lab, lab_kind
from atelier.leave import leave_of
from atelier.models import canonical_url
from atelier.netguard import public_url
from atelier.person_names import PersonName, fold, names_agree, parse_name
from atelier.profile import DEFAULT_OTHER_INSTITUTIONS
from atelier.research_contract import ART_KINDS, TYPE_WORDS

SCHEMA = 1
FIXES = "directory-fixes.toml"
BY_HAND = "by hand"
SEVERAL, INDEPENDENT = "Several universities", "Independent"

Row = dict[str, Any]

# ---- small readers ------------------------------------------------------------------------------


def _text(value: object) -> str | None:
    return " ".join(value.split()) or None if isinstance(value, str) else None


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _link(value: object) -> str | None:
    link = _text(value)
    return link if link and public_url(link) else None


@lru_cache(maxsize=65536)
def page_key(url: str | None) -> str | None:
    """A link as a key: no scheme, "www." or last slash."""
    try:
        return re.sub(r"^\w+://(?:www\.)?", "", canonical_url(url)).rstrip("/") if url else None
    except ValueError:
        return None


# ---- roles --------------------------------------------------------------------------------------

_ROLES = (
    ("alumni", re.compile(r"\b(?:former|alum\w*|past)\b", re.IGNORECASE)),
    ("staff", re.compile(
        r"\b(?:associate|assistant|deputy|vice|executive|managing|technical|program|project|senior"
        r"|research|operations)\s+(?:\w+\s+)?(?:director|manager)|\b(?:manager|coordinator|contact"
        r"|administrator|ceo|president|officer|liaison)\b", re.IGNORECASE)),
    ("leader", re.compile(
        r"\blead(?:s|er)?\b|\bco-?leads?\b|\bprincipal\s+investigator\b|\bpis?\b|\blab\s+head\b"
        r"|\bdirectors?\b|\bco-?director\b|\bfounder\b|\bco-?founder\b|\bchair\b|^head\b", re.IGNORECASE)),
    ("affiliate", re.compile(
        r"affiliat|scholar|committee|advis|sponsor|\bfaculty\b|\binvestigator\b|\bfellow\b", re.IGNORECASE)),
    ("staff", re.compile(
        r"\bstaff\b|scientist|engineer|technician|analyst|specialist|developer|research\s+professor",
        re.IGNORECASE)),
)  # fmt: skip


def role_of(text: str | None) -> str:
    """The contract's role for a survey's words ("postdoc": member). A deputy or an executive director
    runs a center's office; the director leads it."""
    return next((role for role, rule in _ROLES if text and rule.search(text)), "member")


_NOTE = re.compile(r"\s*\(([^()]*)\)")
_ASIDE = re.compile(
    r"\b(?:guest|artist|student|manager|contact|sponsor|ceo|president|coordinator|executive|deputy"
    r"|associate|assistant|technical|operating|program)\b", re.IGNORECASE)  # fmt: skip


def _leaders(raw: object) -> list[Row]:
    """``[{"name", "role"}]``: names without the notes behind them. Office staff are ``staff``,
    unless nobody else is named."""
    out: list[Row] = []
    for one in _list(raw):
        ref = one.get("id") if isinstance(one, dict) else None
        if isinstance(one, dict):  # the finished survey: a name, a role, the id of their entry
            said, who = _text(one.get("role")), _text(one.get("name"))
            one = f"{who} ({said})" if who and said else who
        text = _text(one)
        if text is None:
            continue
        notes = [n for n in _NOTE.findall(text) if " " in n or _ASIDE.search(n) or n.islower()]
        for n in notes:
            text = text.replace(f"({n})", " ")
        role = "staff" if any(_ASIDE.search(n) for n in notes) else "leader"
        found: Row = {"name": " ".join(text.split()), "role": role}
        out.append(found | ({"ref": ref} if ref else {}))
    if out and all(r["role"] == "staff" for r in out):
        out = [{**r, "role": "leader"} for r in out]
    return out


# ---- what a page says ---------------------------------------------------------------------------

_UG = r"(?:undergrad\w*|college students?|bachelor\S*|interns?\b|REU\b)"
_CODES = (
    ("no", re.compile(
        r"\b(?:not|no longer|unable to|cannot)\s+(?:\w+\s+){0,3}?(?:accept|tak|recruit|hir|open)\w*"
        r"(?![^.]{0,60}\bvolunteer)|\bno\s+(?:\w+\s+){0,2}(?:openings?|positions?)\b|\bat capacity\b"
        r"|\blab is full\b", re.IGNORECASE)),
    # an invitation, whatever else the sentence says
    ("open", re.compile(
        r"\b(?:we|warmly|always|also)\s+(?:warmly\s+)?(?:welcome|encourage|invite|accept)\w*\b"
        r"|\b(?:looking for|looking to (?:hire|host)|recruiting|seeking|encouraged to|should (?:e-?mail"
        r"|contact)|please (?:e-?mail|contact|send|reach)|open positions?|are (?:accepted|welcome))\b",
        re.IGNORECASE)),
    ("had", re.compile(  # somebody who left, or one day's news that somebody came
        r"\b(?:former|past|previous|alumni)\b[^.]{0,60}" + _UG + r"|" + _UG + r"[^.]{0,40}\balumni\b"
        r"|\bcongrat\w*|\b(?:has )?join(?:s|ed) (?:the|our)\b|\bwelcomes?\s+(?:back|two|three|new|our new"
        r"|under\w+ students? [A-Z])|^\W*(?:\d{1,2}/|\w+,? )\d{4}\s?[:-]", re.IGNORECASE)),
    ("open", re.compile(
        r"\b(?:welcom|encourag|invit|seek|recruit|hiring|appl(?:y|ication)|opportunit|opening|interested"
        r"|contact|e-?mail|join|reach out|volunteer|can work|eligible|enrolled as|open to|enthusias"
        r"|accept|positions?|paid|host)\w*", re.IGNORECASE)),
    ("has", re.compile(
        r"\b(?:works? with|working with|collaborat|mentor|advis|supervis|includ|lists?|listed|team|our lab"
        r"|research|trains?|program)\w*", re.IGNORECASE)),
)  # fmt: skip
_BY_HAND_CODES = {"open": "open", "has": "has", "had": "had", "no": "no", "blank": "–"}
_COURSES = re.compile(
    r"\b(?:major|minor|courses?|teach\w*|thes[ei]s|student organi[sz]ation)\b", re.IGNORECASE
)


def undergrads_code(quote: str) -> str | None:
    """``open``, ``has``, ``had`` or ``no`` for a sentence that names undergraduates; None when it is
    about teaching or says nothing that fits."""
    if not re.search(_UG, quote, re.IGNORECASE):
        return None
    code = next((code for code, rule in _CODES if rule.search(quote)), None)
    return None if code != "no" and _COURSES.search(quote) else code


_OWN_VOICE = re.compile(r"\b(?:we|our|ours|us|you|your|i|my|me|please)\b", re.IGNORECASE)
_TRAILING_LINK = re.compile(r"\s*[(:]?\s*(https?://[^\s)]+)\)?\.?\s*$")


def _said(text: object, url: str | None, day: str) -> Row | None:
    """The page's own sentence with its link."""
    quote = _text(text)
    if quote is None or not url:
        return None
    link = _TRAILING_LINK.search(quote)
    if link is not None and _link(link.group(1)):
        quote, url = quote[: link.start()].rstrip(" :,"), link.group(1)
    return {"quote": quote, "url": url, "checked": day} if quote else None


def _join(row: Row, url: str | None, day: str) -> Row | None:
    """How to join, in the lab's own voice. A reader's note about the page ("Email the PI") is not a
    quotation and is left out."""
    said = _said(row.get("how_to_join"), url, day)
    return said if said and _OWN_VOICE.search(said["quote"]) else None


def _undergrads(row: Row, url: str | None, day: str) -> Row | None:
    said = _said(row.get("undergrads"), url, day)
    code = undergrads_code(said["quote"]) if said else None
    return {"code": code, **said} if said and code else None


_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
_ISO_DAY = re.compile(r"(\d{4}-\d\d-\d\d)(?:\s+to\s+\d{4}-\d\d-\d\d)?:\s*(.+)", re.DOTALL)
_WORD_DAY = re.compile(rf"({_MONTH})\s+(\d{{1,2}}),\s+(\d{{4}}):\s*(.+)", re.DOTALL)
_ABOUT_LEADER = re.compile(r"^(?:leader's|its (?:leader|director)'s)\s+", re.IGNORECASE)


def _day(text: str) -> tuple[str, str] | None:
    """``(day, what)`` of one event, only when it gives the whole day."""
    iso, word = _ISO_DAY.match(text), _WORD_DAY.match(text)
    try:
        if iso is not None:
            return date.fromisoformat(iso.group(1)).isoformat(), iso.group(2)
        if word is not None:
            month = (
                "janfebmaraprmayjunjulaugsepoctnovdec".index(word.group(1)[:3].casefold()) // 3 + 1
            )
            return date(int(word.group(3)), month, int(word.group(2))).isoformat(), word.group(4)
    except ValueError:
        pass
    return None


def _recent(value: object, url: str | None, day: str) -> list[Row]:
    """The dated events of ``value``, newest first; one after ``day`` has not happened yet."""
    out = []
    for part in re.split(rf"[;.]\s+(?=\d{{4}}-\d\d|{_MONTH}\s+\d)", _text(value) or ""):
        found = _day(part)
        if found is None or found[0] > day:
            continue
        when, what = found
        link = _TRAILING_LINK.search(what)
        page = link.group(1) if link is not None and _link(link.group(1)) else url
        what = (what[: link.start()] if link is not None else what).strip().rstrip(".")
        what = _ABOUT_LEADER.sub("", what)
        if what and page:
            out.append({"date": when, "what": what[:1].upper() + what[1:], "url": page})
    return sorted(out, key=lambda e: str(e["date"]), reverse=True)


def _art(value: object, kind: object, evidence: object, url: str | None) -> Row | None:
    if isinstance(value, dict):
        kind, evidence = value.get("kind"), value.get("evidence")
        url = _link(value.get("evidence_url")) or url
    text = _text(evidence)
    if kind not in ART_KINDS or text is None or url is None:
        return None
    return {"kind": kind, "evidence": text, "url": url}


# ---- organizations and names --------------------------------------------------------------------

_OTHER = re.compile("|".join(DEFAULT_OTHER_INSTITUTIONS))
_NO_LAB_KINDS = {
    "student group": "student group",
    "research workshop": "graduate workshop",
    "workshop": "graduate workshop",
    "core facility": "core or shared facility",
    "facility": "core or shared facility",
    "teaching facility": "core or shared facility",
    "course": "course",
    "course-based team": "course",
    "directory": "list, not a lab",
    "data resource": "list, not a lab",
}
_UNLED = ("graduate workshop", "core or shared facility")  # left out only when nobody leads them
_NO_LAB_NAMES = (
    ("exhibition, gallery or performance", re.compile(
        r"\b(?:exhibitions?|gallery|galleries|festival|ensemble|radio$|museum of|presents)\b", re.IGNORECASE)),
    ("student group", re.compile(r"\b(?:club|student (?:society|association))\b", re.IGNORECASE)),
    ("office or committee", re.compile(r"^(?:office of|committee on)\b", re.IGNORECASE)),
)  # fmt: skip
# A lab one can no longer join, in the word its row shows.
_PAST = {"leader has left": "leader has left", "inactive": "inactive"}
_ENDED = frozenset({"past", "closed", "ended", "completed"})


def _elsewhere(said: str) -> bool:
    return bool(_OTHER.search(said) or re.search(r"\bUniversity\b|\bCollege\b", said))


def lab_org(text: str | None, url: str | None, fields: FieldList) -> str | None:
    """The organization a lab says it belongs to, never its leader's: home, a partner, "Several
    universities", "Independent", its own name when it stands alone, or None: another university's."""
    said = "" if (text or "").casefold() == "not stated" else text or ""
    if re.search(r"\bmulti-", said, re.IGNORECASE):
        return SEVERAL
    if re.match(r"independent", said, re.IGNORECASE) or "non-profit" in said:
        return INDEPENDENT
    org = fields.org_of(said)
    first = re.split(r",| and ", said)[0]
    if org is not None and (fields.org_of(first) or not _elsewhere(first)):
        return org  # "Tidewater University, edited by UChicago faculty" is Tidewater's
    if not said:
        return fields.org_of_url(url)
    if _elsewhere(said):
        return None
    return re.sub(r"\s*\([^)]*\)", "", said).strip() or None


def _left_out(row: Row, name: str) -> str | None:
    """Why a row is not a lab, or None. What somebody looked at and named (``kind`` by hand) stays."""
    if row.get("kind_by_hand"):
        return None
    if row.get("status") in _ENDED:
        return "ended or closed"
    kind = _NO_LAB_KINDS.get(str(row.get("kind") or ""))
    if kind in _UNLED and _leaders(row.get("leaders")):
        return None  # a professor's facility or workshop is worth finding
    if (
        kind is None
        and "student organization" in f"{row.get('unit')} {row.get('undergrads')}".casefold()
    ):
        kind = "student group"
    return kind or next((why for why, rule in _NO_LAB_NAMES if rule.search(name)), None)


_COMMON_WORDS = frozenset(
    {"the", "of", "for", "and", "at", "in", "on", "a", "research", "uchicago", "university", "chicago",
     *(w.casefold() for w in TYPE_WORDS), "laboratory", "laboratories", "s"}
)  # fmt: skip


@lru_cache(maxsize=65536)
def name_words(name: str) -> tuple[str, ...]:
    """What tells one lab's name from another's: no brackets, type words or "University of Chicago", and
    not the division it stands in ("Tide Group, Materials Division")."""
    name = re.sub(r"\([^)]*\)", " ", name)
    own = name.split(",")[0]
    name = own if re.search(r"\b(?:lab|laboratory|group)\s*$", own, re.IGNORECASE) else name
    plain = re.findall(r"[a-z0-9]+", fold(name))
    return tuple(w for w in plain if w not in _COMMON_WORDS)


def same_person(a: PersonName, b: PersonName) -> bool:
    return names_agree(a, b) is not None


# ---- folding ------------------------------------------------------------------------------------


class _Sets:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i: int, j: int) -> None:
        a, b = sorted((self.find(i), self.find(j)))
        self.parent[b] = a

    def groups(self) -> list[list[int]]:
        out: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            out.setdefault(self.find(i), []).append(i)
        return list(out.values())


def _weight(row: Row) -> tuple[int, int]:
    """How much a row says: facts first, then words."""
    facts = [v for k, v in row.items() if k not in ("part", "checked") and v]
    return len(facts), len(json.dumps(facts, default=str))


def _filled(rows: Sequence[Row], joined: Iterable[str]) -> Row:
    """The fullest row with its blanks filled from the others and the lists ``joined`` united."""
    ranked = sorted(rows, key=_weight, reverse=True)
    out = dict(ranked[0])
    for other in ranked[1:]:
        for key, value in other.items():
            if not out.get(key):
                out[key] = value
    for key in joined:
        out[key] = list(dict.fromkeys(v for r in ranked for v in r[key]))
    return out


def _lab_leaders(row: Row) -> list[PersonName]:
    return [parse_name(r["name"]) for r in row["leaders"] if r["role"] == "leader"]


def _share_leader(a: Row, b: Row) -> bool:
    return any(same_person(x, y) for x in _lab_leaders(a) for y in _lab_leaders(b))


_PROFILE = re.compile(
    r"/(?:faculty|people|profiles?|directory|physicians?|faculty-directory)/[^/]+$", re.IGNORECASE
)
_LIST_PAGE = re.compile(
    r"/(?:people|directory|faculty|members|team|labs|research|leadership|lab-groups|projects?|centers?)$"
    r"|/faculty-research$",
    re.IGNORECASE,
)


def site_key(url: str | None) -> str | None:
    """A lab's own site as a key, or None for a page that lists many. "voices.uchicago.edu/quill-lab" and
    "quill-lab.uchicago.edu" are one site under two addresses."""
    page = page_key(url)
    if page is None or _LIST_PAGE.search(page):
        return None
    voices = re.match(r"voices\.(uchicago\.edu)/([\w-]+)$", page)
    return f"{voices.group(2)}.{voices.group(1)}" if voices else page


def bare(name: str, url: str | None, leader: PersonName) -> bool:
    """The name says only whose lab it is, and no address of its own goes with it: what a reader writes
    down for a professor whose lab they saw no name of."""
    words = set(name_words(name))
    own = {w for w in re.findall(r"[a-z0-9]+", fold(leader.display))} | {leader.surname}
    site = site_key(url)
    if re.search(r"\bstudio\b", name, re.IGNORECASE):
        return False  # an artist's studio stands beside whatever else they lead
    return bool(words) and words <= own and (site is None or bool(_PROFILE.search(site)))


def apart(a: str | None, b: str | None) -> bool:
    """Two addresses that contradict each other: neither is the other's, or a page below it."""
    x, y = site_key(a), site_key(b)
    return bool(x and y) and not (
        x == y or f"{x}/".startswith(f"{y}/") or f"{y}/".startswith(f"{x}/")
    )


def one_leaders_lab(
    a: tuple[str, str | None], b: tuple[str, str | None], leader: PersonName
) -> bool:
    """Two ``(name, address)`` of the lab of ``leader``, who alone leads both: one site, or both carry the
    surname and only one says more ("Quill Research Group", "Quill Tide Lab"), or one says nothing but
    whose it is (``bare``), and no address says otherwise. A lab and a center are two."""
    if apart(a[1], b[1]):
        return False
    if not is_lab(a[0]) or not is_lab(b[0]):
        return False
    if site_key(a[1]) and site_key(a[1]) == site_key(b[1]):
        return True
    if lab_kind(a[0])[1] and lab_kind(b[0])[1] and (bare(*a, leader) or bare(*b, leader)):
        return True  # the caller sees to it that the leader has no third lab this could be
    x, y = set(name_words(a[0])), set(name_words(b[0]))
    return leader.surname in x & y and (x <= y or y <= x)


def _eponym(row: Row) -> bool:
    """The lab is named for the one person who leads it, and for nothing else."""
    led = _lab_leaders(row)
    if len(led) != 1:
        return False
    own = {w for w in re.findall(r"[a-z0-9]+", fold(led[0].display))} | {led[0].surname}
    words = set(name_words(row["name"]))
    return bool(words) and words <= own


def _same_lab(a: Row, b: Row, crowded: Iterable[str]) -> bool:
    page = page_key(a["url"])
    one_site = page is not None and page == page_key(b["url"]) and page not in crowded
    if a["org"] != b["org"]:  # one part knew better whose it is (``_fold_labs`` takes that word)
        return one_site and name_words(a["name"]) == name_words(b["name"])
    shared = _share_leader(a, b)
    either = shared or not _lab_leaders(a) or not _lab_leaders(b)
    words = name_words(a["name"])
    alike = is_lab(a["name"], a["kind"]) == is_lab(b["name"], b["kind"])
    if words == name_words(b["name"]) and (alike or shared):
        # "Center for Tide Pool Finance" is one center also when a page names its last director
        own_name = len(words) > 1 and not _eponym(a) and not _eponym(b)
        if either or one_site or (own_name and (page is None or b["url"] is None)):
            return True
    if (one_site and shared) or (shared and _eponym(a) and _eponym(b)):
        return True
    one, two = _lab_leaders(a), _lab_leaders(b)
    alone = shared and len(one) == len(two) == 1
    return alone and one_leaders_lab((a["name"], a["url"]), (b["name"], b["url"]), one[0])


def _two_names(rows: Sequence[Row]) -> bool:
    """Two rows of one part with one site are one lab under two names: the site is a lab's own, the same
    people lead both, and both are labs or neither is. Two labs of one building share a site too."""
    if len(rows) != 2 or site_key(rows[0]["url"]) is None:
        return False
    a, b = rows
    one, two = _lab_leaders(a), _lab_leaders(b)
    same = len(one) == len(two) > 0 and all(any(same_person(x, y) for y in two) for x in one)
    return same and is_lab(a["name"], a["kind"]) == is_lab(b["name"], b["kind"])


def _fold_labs(rows: list[Row], home: str) -> list[Row]:
    """One row per lab. A site that several labs of one part give is nobody's own. Where the parts
    disagree on the organization, the one that does not say ``home`` looked: home is what a part
    writes by habit."""
    held: dict[tuple[str, str | None], list[Row]] = {}
    for row in rows:
        held.setdefault((row["part"], page_key(row["url"])), []).append(row)
    crowded = {
        page
        for (_, page), these in held.items()
        if page and len(these) > 1 and not _two_names(these)
    }
    buckets: dict[object, list[int]] = {}
    for i, row in enumerate(rows):
        keys: set[object] = {name_words(row["name"]), page_key(row["url"])}
        keys |= {p.surname for p in _lab_leaders(row)}
        for key in keys - {None, "", ()}:
            buckets.setdefault(key, []).append(i)
    sets = _Sets(len(rows))
    for bucket in buckets.values():
        for n, i in enumerate(bucket):
            for j in bucket[n + 1 :]:
                if sets.find(i) != sets.find(j) and _same_lab(rows[i], rows[j], crowded):
                    sets.join(i, j)
    out = []
    for group in sets.groups():
        members = [rows[i] for i in group]
        lab = _filled(members, ("units", "sources", "parts"))
        lab["org"] = next((r["org"] for r in members if r["org"] != home), home)
        names = dict.fromkeys(n for r in members for n in (r["name"], *r["aka"]))
        lab["aka"] = [n for n in names if n != lab["name"]]
        lab["leaders"] = _people_once(
            p for r in sorted(members, key=_weight, reverse=True) for p in r["leaders"]
        )
        out.append(lab)
    return out


def _people_once(people: Iterable[Row]) -> list[Row]:
    """Each name once; the first role given to it stands."""
    out: list[Row] = []
    names: list[PersonName] = []
    for one in people:
        name = parse_name(one["name"])
        if not any(same_person(name, n) or n.display == name.display for n in names):
            names.append(name)
            out.append(dict(one))
    return out


def _same_row(a: Row, b: Row) -> bool:
    """Two parts' rows are one person: the name agrees and a page, an address or a unit does; an
    uncommon name written alike needs no more, a common one the same middle initials too. One part never lists a person twice."""
    agree = names_agree(a["_name"], b["_name"])
    if agree is None or a["part"] == b["part"]:
        return False
    if set(a["pages"]) & set(b["pages"]):
        return True
    if agree != "same":
        return False
    if a["_name"].common:  # "James Quill" and "James T. Quill" of one school can be two professors
        return bool(set(a["units"]) & set(b["units"])) and a["_name"].middles == b["_name"].middles
    return True


def _fold_people(rows: list[Row]) -> list[Row]:
    buckets: dict[str, list[int]] = {}
    for i, row in enumerate(rows):
        buckets.setdefault(row["_name"].surname, []).append(i)
    sets = _Sets(len(rows))
    for bucket in buckets.values():
        for n, i in enumerate(bucket):
            for j in bucket[n + 1 :]:
                if _same_row(rows[i], rows[j]):
                    sets.join(i, j)
    groups = []
    for group in sets.groups():
        names = [rows[i]["_name"] for i in group]
        clash = any(names_agree(x, y) in (None, "middle") for x in names for y in names)
        groups += (
            [[i] for i in group] if clash else [group]
        )  # joined through a third row: two people
    out = []
    for group in groups:
        members = [rows[i] for i in group]
        one = _filled(members, ("units", "pages", "ids", "sources"))
        # a post at home wins over a page that files them under another place
        home = max((r for r in members if r["post"]), key=_weight, default=one)
        one = {**one, **{k: home[k] for k in ("org", "title", "post", "elsewhere", "status")}}
        one["labs"] = [tie for r in members for tie in r["labs"]]
        out.append(one)
    return out


# ---- one part -----------------------------------------------------------------------------------


@dataclass
class SurveyReport:
    """What the import did, for the command's own words."""

    labs_read: int = 0
    people_read: int = 0
    left_out: Counter[str] = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)
    gone: list[Row] = field(default_factory=list)  # each row left out, and why

    def summary(self, labs: int, people: int) -> list[str]:
        out = [
            f"{self.labs_read} lab rows and {self.people_read} people read: {labs} labs, {people} people"
        ]
        out += [f"left out, {why}: {n}" for why, n in self.left_out.most_common()]
        return out + self.notes


def _field_ids(value: object, fields: FieldList) -> list[str]:
    ids = {f.name: f.id for f in fields.fields}
    return list(dict.fromkeys(ids[v] for v in _list(value) if v in ids))[: 1 + MAX_OTHERS]


_NO_UNIT = re.compile(r"^(?:center|student organi[sz]ation|other)$|\baffiliate$", re.IGNORECASE)


def _units(*values: object, fields: FieldList) -> list[str]:
    """Department names without "Department of", a donor's name before it and a reader's note."""
    names = [_text(part) for v in values for part in (_text(v) or "").split(";")]
    note = re.compile(r"^home department: | \(section not stated\)$")
    plain = [
        re.sub(r"^(?:[\w.' ]+ )?Department of (?:the )?", "", note.sub("", n)) for n in names if n
    ]
    return list(dict.fromkeys(n for n in plain if not _NO_UNIT.search(n)))


def _lab(raw: Row, part: str, day: str, fields: FieldList, report: SurveyReport) -> Row | None:
    name = _text(raw.get("lab_name"))
    if name is None:
        return None
    report.labs_read += 1
    why = _left_out(raw, name)
    url, evidence = _link(raw.get("lab_url")), _link(raw.get("evidence_url"))
    said_org = _text(raw.get("org"))
    org = lab_org(said_org, url, fields)
    if (_text(raw.get("unit")) or "").casefold().startswith("independent practice"):
        org = INDEPENDENT  # an artist's own studio beside the post
    page = url or evidence
    if why is None and org is None:
        why = (
            "at another university"
            if said_org and said_org != "not stated"
            else "nobody says where"
        )
    if why is None and page is None:
        why = "no page"
    if why is not None:
        report.left_out[why] += 1
        report.gone.append({"name": name, "url": url, "why": why})
        return None
    said = (
        _link(raw.get("undergrads_url")) or _link(raw.get("undergrads_source")) or evidence or page
    )
    works = _text(raw.get("works_on"))
    kind = (
        _text(raw.get("kind") or raw.get("type")) or ""
    ).casefold() or None  # as the reader wrote it
    pages = [_link(u) for u in _list(raw.get("pages"))]
    return {
        "name": name,
        "aka": [n for x in _list(raw.get("aka")) if (n := _text(x)) and n != name],
        "past": _PAST.get(str(raw.get("status"))),
        "org": org,
        "url": url,
        "kind": kind,
        "units": _units(raw.get("unit"), *_list(raw.get("all_units")), fields=fields),
        "fields": _field_ids(raw.get("fields"), fields),
        "works_on": works,
        "leaders": _leaders(raw.get("leaders")),
        "recent": _recent(raw.get("recent"), page, day),
        "undergrads": _undergrads(raw, said, day),
        "how_to_join": _join(raw, evidence or page, day),
        "art_software": _art(
            raw.get("art_software"), raw.get("art_software_kind"), works, evidence or page
        ),
        "sources": list(
            dict.fromkeys(u for u in (url, evidence, _link(raw.get("members_page")), *pages) if u)
        ),
        "checked": day,
        "part": part,
        "parts": [part],
    }


_LEADS = re.compile(r"(?:co-?)?leads?|leader|lab head|pi", re.IGNORECASE)


def _ties(raw: Row) -> list[Row]:
    """The labs a person row names: its own, then the ones in the parts' own extra lists."""
    ties = [
        {"name": raw.get("lab_name"), "url": raw.get("lab_url"), "role": raw.get("role_in_lab")}
    ]
    for key in ("other_labs", "all_labs", "also_leads", "other_groups"):
        for one in _list(raw.get(key)):
            if isinstance(one, str):
                one = {"name": one, "role": "leads" if key == "also_leads" else None}
            if isinstance(one, dict):
                ties.append(
                    {
                        "name": one.get("lab_name") or one.get("name") or one.get("lab"),
                        "url": one.get("lab_url") or one.get("url"),
                        "role": one.get("role_in_lab") or one.get("role"),
                    }
                )
    return [
        {
            "name": n,
            "url": _link(t["url"]),
            "role": role_of(_text(t["role"])),
            "leads": bool(_LEADS.fullmatch(_text(t["role"]) or "")),
        }
        for t in ties
        if (n := _text(t["name"]))
    ]


def _person(raw: Row, part: str, day: str, fields: FieldList) -> Row | None:
    name = _text(raw.get("name"))
    parsed = parse_name(name or "")
    if name is None or not parsed.key:
        return None
    title, status = _text(raw.get("title")), _text(raw.get("status"))
    said = _text(raw.get("org"))
    org = fields.org_of(said)
    if (
        said
        and org == fields.home
        and not re.match(rf"{re.escape(fields.home)}\b", said, re.IGNORECASE)
    ):
        org = None  # "Tide Hospital / UChicago": the first name is the employer
    evidence = _link(raw.get("evidence_url"))
    links = [raw.get("profile_url"), raw.get("homepage"), *_list(raw.get("pages"))]
    pages = list(dict.fromkeys(page_key(_link(u)) for u in links))
    units = _units(raw.get("unit"), *_list(raw.get("all_units")), fields=fields)
    others = [fields.org_of(u) for u in (*units, *(_text(o) for o in _list(raw.get("joint"))))]
    ids = [raw.get("atlr_id"), *_list(raw.get("atlr_ids"))]
    return {
        "name": name,
        "title": title,
        "org": org,
        # somebody who left for a partner stands there, without a post that was read
        "joint": [
            o
            for o in dict.fromkeys((*others, *([org] if status == "left" else [])))
            if o and o != fields.home and (o != org or status == "left")
        ],
        # their title there was read: being named on a page is not a post
        "post": bool(org and title and status != "left"),
        "elsewhere": bool(said and org is None) or status == "left",
        "status": status,
        "leave": leave_of(status),
        "units": units,
        "fields": _field_ids(raw.get("fields"), fields),
        "works_on": _text(raw.get("works_on")),
        "art_software": _art(raw.get("art_software"), None, None, evidence),
        "undergrads": _undergrads(raw, _link(raw.get("undergrads_url")) or evidence, day),
        "page": _link(raw.get("profile_url")) or evidence,
        "pages": [p for p in pages if p],
        "ids": [i for i in ids if isinstance(i, str)],
        "aka": [n for x in _list(raw.get("aka")) if (n := _text(x)) and n != name],
        "refs": [raw["id"]] if raw.get("id") else [],
        "labs": _ties(raw),
        "sources": [evidence] if evidence else [],
        "checked": day,
        "part": part,
        "_name": parsed,
    }


# ---- the finished survey ------------------------------------------------------------------------


def _finished(raw: object) -> bool:
    """The survey with its parts already joined: labs by "name", people with their labs as a list."""
    labs = _list(raw.get("labs")) if isinstance(raw, dict) else []
    return any(isinstance(x, dict) and "name" in x and "lab_name" not in x for x in labs)


_NO_ORG = re.compile(r"^(?:not stated|visiting \w+|None)$")


def _first(value: object) -> object:
    return next(iter(_list(value)), None)


def _told_day(value: object) -> object:
    """A dated event given as ``{"date", "what", "source"}``, as the parts write one."""
    if not isinstance(value, dict):
        return value
    source = _text(value.get("source")) or ""
    return f"{value.get('date')}: {value.get('what')}" + (
        f" ({source})" if _link(source.split(" ")[0]) == source else ""
    )


def _best_art(value: object) -> object:
    return next((a for a in _list(value) if isinstance(a, dict) and a.get("evidence")), None)


def _as_part(raw: Row, quoted: Mapping[str, str]) -> Row:
    """The finished survey in the words of a part. ``quoted``: the page a part took a sentence from,
    which the joined row no longer says."""
    labs = [
        {
            **x,
            "lab_name": x.get("name"),
            "lab_url": x.get("url"),
            "unit": x.get("home_unit"),
            "all_units": x.get("units"),
            "aka": x.get("other_names"),
            "pages": [*_list(x.get("other_urls")), *_list(x.get("evidence_urls"))],
            "evidence_url": _first(x.get("evidence_urls")),
            "undergrads_url": quoted.get(_text(x.get("undergrads")) or ""),
            "recent": _told_day(x.get("recent")),
            "art_software": _best_art(x.get("art_software")),
        }
        for x in _list(raw.get("labs"))
        if isinstance(x, dict)
    ]
    people = [
        {
            **x,
            "unit": x.get("home_unit"),
            "all_units": x.get("units"),
            "org": None if _NO_ORG.search(str(x.get("org"))) else x.get("org"),
            "joint": x.get("joint_with"),
            "aka": x.get("other_names"),
            "profile_url": _first(x.get("profile_urls")),
            "pages": x.get("profile_urls"),
            "evidence_url": _first(x.get("evidence_urls")),
            "undergrads_url": quoted.get(_text(x.get("undergrads")) or ""),
            "art_software": _best_art(x.get("art_software")),
            "other_labs": x.get("labs"),
            # found again by more than a name only
            "atlr_ids": atlr.get("ids")
            if (atlr := x.get("atlr") or {}).get("present") == "yes"
            else [],
        }
        for x in _list(raw.get("people"))
        if isinstance(x, dict)
    ]
    return {"generated": raw.get("built"), "labs": labs, "people": people}


def _quoted(parts: Iterable[object]) -> dict[str, str]:
    """The page each sentence about undergraduates was read on, by the sentence."""
    out: dict[str, str] = {}
    for part in parts:
        for key in ("labs", "people"):
            for row in _list(part.get(key)) if isinstance(part, dict) else ():
                said = _text(row.get("undergrads")) if isinstance(row, dict) else None
                url = (
                    _link(row.get("undergrads_url") or row.get("undergrads_source"))
                    if said
                    else None
                )
                if said and url:
                    out.setdefault(said, url)
    return out


def _understood(name: str, raw: Row) -> None:
    """Stop when the rows of a file are not in words this module knows: read as nothing, they would
    replace a full directory with an emptier one."""
    for what, key in (("labs", "lab_name"), ("people", "name")):
        rows = _list(raw.get(what))
        known = sum(1 for r in rows if isinstance(r, dict) and _text(r.get(key)))
        if 2 * known < len(rows):
            raise ValueError(
                f"{name}: only {known} of {len(rows)} {what} have a name, so its rows are not"
                " understood; nothing was changed"
            )


# ---- the whole ----------------------------------------------------------------------------------


def _known(labs: list[Row], people: list[Row]) -> None:
    """Each leader with what finds their entry again (pages, ids, units, other names): the entry the
    survey points at, else the only one of that name, of several the one that names this lab."""
    by_ref = {ref: p for p in people for ref in p["refs"]}
    by_surname: dict[str, list[Row]] = {}
    for person in people:
        by_surname.setdefault(person["_name"].surname, []).append(person)
    for lab in labs:
        words = {name_words(n) for n in (lab["name"], *lab["aka"])}
        for one in lab["leaders"]:
            if "pages" in one:
                continue  # found before the corrections by hand
            found = [by_ref[ref]] if (ref := one.pop("ref", None)) in by_ref else []
            if not found:
                name = parse_name(one["name"])
                same = [
                    p for p in by_surname.get(name.surname, ()) if same_person(name, p["_name"])
                ]
                theirs = [p for p in same if any(name_words(t["name"]) in words for t in p["labs"])]
                found = same if len(same) == 1 else theirs
            if len(found) == 1:
                one |= {k: found[0][k] for k in ("pages", "ids", "units", "aka", "status")}


def _attach(labs: list[Row], people: list[Row]) -> None:
    """The people who say which lab they are in, as that lab's ``members``: found by its name (also one
    it has in another part) or its site, and with a leader of that name when several labs share it."""
    by_name: dict[object, list[Row]] = {}
    for lab in labs:
        lab["members"] = []
        for key in {name_words(n) for n in (lab["name"], *lab["aka"])} | {page_key(lab["url"])} - {
            None,
            (),
        }:
            by_name.setdefault(key, []).append(lab)
    for person in people:
        for tie in person["labs"]:
            page = page_key(tie["url"])
            found = by_name.get(page, []) if page else []
            if len(found) != 1:
                named = by_name.get(name_words(tie["name"]), [])
                found = [f for f in named if not found or f in found] or found
            if len(found) != 1:
                continue
            leaders = _lab_leaders(found[0])
            if any(same_person(person["_name"], n) for n in leaders):
                continue
            # "Student lead" and "Portfolio Director" lead a part of a lab that names its leader; nobody
            # leads it beside the ones a hand named
            leads = tie["leads"] and not found[0].get("led_by_hand")
            part = tie["role"] == "leader" and leaders and not leads
            found[0]["members"].append(
                {
                    "name": person["name"],
                    "role": "staff" if part else tie["role"],
                    **{k: person[k] for k in ("pages", "ids", "units", "aka", "status")},
                }
            )
    for lab in labs:
        lab["members"] = _people_once(lab["members"])
        if not _lab_leaders(lab):  # nobody is named as its leader, but somebody says they lead it
            lab["leaders"] += [m for m in lab["members"] if m["role"] == "leader"]
            lab["members"] = [m for m in lab["members"] if m["role"] != "leader"]


def _coverage(sources: Iterable[tuple[Row, str]]) -> Row:
    """Each list once, as the part that read it best left it."""
    rank = {"complete": 2, "partial": 1}
    best: dict[str, Row] = {}
    days = []
    for raw, day in sources:
        url = _link(raw.get("url"))
        key = page_key(url)
        if key is None:
            continue
        days.append(day)
        if key not in best or rank.get(raw["state"], 0) > rank.get(best[key]["state"], 0):
            best[key] = {"url": url, **{k: _text(raw.get(k)) for k in ("unit", "state", "why")}}
    unread = [
        {
            "name": s["unit"] or s["url"],
            "url": s["url"],
            "why": ("read in part: " if s["state"] == "partial" else "")
            + (s["why"] or "no reason given"),
        }
        for s in best.values()
        if s["state"] != "complete"
    ]
    return {"read": len(best) - len(unread), "unread": unread, "checked": max(days, default="")}


_ART_FIELDS = ("group", "what_they_do", "medium", "uses_software", "works", "now", "teaches",
               "works_with_students", "site")  # fmt: skip


def _artists(paths: Iterable[Path], people: list[Row], report: SurveyReport) -> None:
    """The art professors' profiles on their rows: what they make, works with links, what is on now and
    what they teach. A later file of the same person fills what an earlier one left out; a roster of them
    says who is on leave."""
    seen: list[Row] = []
    for path in paths:
        for raw in _list(json.loads(path.read_text(encoding="utf-8"))):
            name = parse_name(raw["name"])
            found = [p for p in people if same_person(name, p["_name"])]
            page = page_key(_link(raw.get("profile_url")))
            found = [p for p in found if page in p["pages"]] or found
            if len(found) != 1:
                report.notes.append(f"{raw['name']}: art profile without one row in the survey")
                continue
            found[0]["leave"] = leave_of(_text(raw.get("status"))) or found[0]["leave"]
            about = {k: raw[k] for k in _ART_FIELDS if raw.get(k)}
            if not about.keys() - {"group", "site"}:
                continue  # a roster line: who they are and whether they are on leave
            about["checked"] = str(
                raw.get("checked") or raw.get("checked_on") or found[0]["checked"]
            )
            found[0]["art"] = {**about, **(found[0].get("art") or {})}
            seen.append(found[0])
            if not found[0]["works_on"]:
                found[0]["works_on"] = _text(raw.get("what_they_do"))


def _hits(rows: list[Row], fix: Row) -> list[Row]:
    """The rows a correction means: by name, and by organization, leader and site where it gives them."""
    leader = parse_name(fix["leader"]) if "leader" in fix else None
    return [
        r
        for r in rows
        if r["name"] == fix.get("name")
        and fix.get("org") in (None, r["org"])
        and ("site" not in fix or page_key(r["url"]) == page_key(fix["site"]))
        and (leader is None or any(same_person(leader, n) for n in _lab_leaders(r)))
    ]


def _one_hit(rows: list[Row], fix: Row, what: str) -> Row:
    hits = _hits(rows, fix)
    if len(hits) != 1:
        raise ValueError(f"{FIXES}: {len(hits)} rows for the {what} {fix.get('name')!r}")
    return hits[0]


def _merge(row: Row, others: Iterable[Row]) -> None:
    """``row`` with everything ``others``, other rows of it, know: blanks filled, lists joined, and their
    names kept, by which marks saved on them are found again."""
    for other in others:
        for key, value in other.items():
            if key in ("units", "sources", "parts", "aka", "pages", "ids", "refs"):
                row[key] = list(dict.fromkeys((*row[key], *value)))
            elif key in ("leaders", "members"):
                row[key] = _people_once((*row[key], *value))
            elif not row.get(key):
                row[key] = value
        row["aka"] = [n for n in dict.fromkeys((*row["aka"], other["name"])) if n != row["name"]]
        if "leaders" in row:
            led = _lab_leaders(row)
            row["members"] = [
                m
                for m in row["members"]
                if not any(same_person(parse_name(m["name"]), n) for n in led)
            ]


def _split(labs: list[Row], fixes: Iterable[Row]) -> None:
    """The rows that are two organizations, taken apart by hand. It comes before anybody is looked up in
    a lab, so the people who name either stand in the right one."""
    for fix in fixes:
        for new in _list(fix.get("split")):
            if not (_text(new.get("name")) and _link(new.get("url"))):
                raise ValueError(f"{FIXES}: a split of {fix['name']!r} needs a url and a name")
            row = _one_hit(labs, fix, "lab")
            row["url"] = fix.get("url", row["url"])
            words, site = name_words(new["name"]), str(page_key(new["url"]))
            row["units"] = [u for u in row["units"] if name_words(u) != words]
            theirs = {
                "aka": [n for n in row["aka"] if name_words(n) == words],
                "sources": [u for u in row["sources"] if f"{page_key(u)}/".startswith(f"{site}/")],
                "recent": [e for e in row["recent"] if new["name"] in e["what"]],
            }
            for key, some in theirs.items():
                row[key] = [v for v in row[key] if v not in some]
            labs.append(
                {
                    **row,
                    **dict.fromkeys(("undergrads", "how_to_join", "art_software", "past")),
                    "name": new["name"],
                    "aka": [n for n in theirs["aka"] if n != new["name"]],
                    "url": new["url"],
                    "sources": list(dict.fromkeys((new["url"], *theirs["sources"]))),
                    "recent": theirs["recent"],
                    "leaders": [{"name": n, "role": "leader"} for n in _list(new.get("leaders"))],
                    "led_by_hand": True,
                    "works_on": new.get("works_on"),
                }
            )


def _told(fix: Row, key: str) -> Row:
    """What somebody read on the lab's page, as the row keeps it: also whether the words are the page's."""
    said, code = fix[key], {}
    where = f"{FIXES}: {key} of {fix['name']!r}"
    if key == "undergrads":
        if said.get("code") not in _BY_HAND_CODES:
            raise ValueError(f"{where} has no code open, has, had, no or blank")
        code = {"code": _BY_HAND_CODES[said["code"]]}
    try:
        day = date.fromisoformat(str(said.get("checked"))).isoformat()
    except ValueError as exc:
        raise ValueError(f"{where} needs checked, the day it was read") from exc
    if said.get("code") == "blank":
        return {**code, "quote": None, "url": None, "checked": day}
    quote, url = _text(said.get("quote")), _link(said.get("url"))
    if quote is None or url is None:
        raise ValueError(f"{where} needs a quote and the url of its page")
    return {**code, "quote": quote, "url": url, "checked": day, "own": said.get("own", True)}


def _fix(rows: list[Row], fixes: Iterable[Row], fields: FieldList, what: str) -> list[Row]:
    """The corrections by hand; one that names no row, or two, stops the import: it would be lost."""
    gone: set[int] = set()
    for fix in fixes:
        row = _one_hit(rows, fix, what)
        ids = [i for i in (fix.get("field"), *_list(fix.get("others"))) if i is not None]
        if not set(ids) <= set(fields.ids):
            raise ValueError(f"{FIXES}: unknown field for the {what} {fix['name']!r}")
        if fix.get("status", "active") not in ("active", *_PAST):
            raise ValueError(f"{FIXES}: unknown status for the {what} {fix['name']!r}")
        if fix.get("drop"):
            gone.add(id(row))
        if "same" in fix:  # rows of atlr that are this person, whatever their addresses
            row["ids"] = list(dict.fromkeys((*row["ids"], *fix["same"])))
            row["same"] = fix["same"]
        others = [
            _one_hit(rows, o if isinstance(o, dict) else {"name": o, "org": row["org"]}, what)
            for o in _list(fix.get("merge"))
        ]
        if any(o is row or id(o) in gone for o in others):
            raise ValueError(f"{FIXES}: the {what} {fix['name']!r} is merged with itself")
        _merge(row, others)
        gone |= {id(o) for o in others}
        if ids:
            row["fields"], row["field_source"] = ids[: 1 + MAX_OTHERS], "hand"
        if "leaders" in fix:
            known = {p["name"]: p for p in row["leaders"]}
            row["leaders"] = [
                {**known.get(n, {}), "name": n, "role": "leader"} for n in fix["leaders"]
            ]
        if "status" in fix:
            row["past"] = _PAST.get(fix["status"])
            row["status_by_hand"] = True
        if "kind" in fix:
            row["kind"], row["kind_by_hand"] = fix["kind"], True
        row.update({k: _told(fix, k) for k in ("undergrads", "how_to_join") if k in fix})
        row["aka"] = list(dict.fromkeys((*row["aka"], *_list(fix.get("aka")))))
        if "rename" in fix:
            row["aka"] = list(dict.fromkeys((*row["aka"], row["name"])))
        row["url"] = fix.get("url", row.get("url"))
        if "to_org" in fix:
            row["org"] = lab_org(fix["to_org"], None, fields)
        row["name"] = fix.get("rename", row["name"])
    return [r for r in rows if id(r) not in gone]


def collect(
    parts: Sequence[Path], art: Sequence[Path], fields: FieldList, fixes: Mapping[str, Any]
) -> tuple[Row, SurveyReport]:
    """The survey's ``parts`` (and the ``art`` profiles) as one directory, and what was done. A name
    with a second dot ("cs.author-backup.json") is a copy kept from before a correction: not read."""
    report = SurveyReport()
    labs: list[Row] = []
    people: list[Row] = []
    sources: list[tuple[Row, str]] = []
    read = {
        p: json.loads(p.read_text(encoding="utf-8")) for p in sorted(parts) if "." not in p.stem
    }
    whole = [p for p, raw in read.items() if _finished(raw)]
    if len(whole) > 1:
        raise ValueError(f"{' and '.join(p.name for p in whole)}: two finished surveys")
    # what decides whether a row is read at all is corrected before it is
    hands = {
        (f.get("name"), f.get("site")): {k: f[k] for k in ("kind", "to_org") if k in f}
        for f in _list(fixes.get("lab"))
    }
    for path, raw in read.items():
        if not isinstance(raw, dict) or not isinstance(raw.get("labs"), list):
            if whole:
                report.notes.append(f"{path.name}: not read, it is no part of the survey")
                continue
            raise ValueError(f"{path.name}: no part of a survey (needs its labs)")
        if whole and path not in whole:  # its rows are in the finished survey
            raw = {k: raw.get(k) for k in ("generated", "checked_at", "sources")}
        elif whole:
            raw = _as_part(raw, _quoted(p for p in read.values() if p is not raw))
        _understood(path.name, raw)
        given = raw.get("generated") or raw.get("checked_at")
        day = str(given or date.fromtimestamp(path.stat().st_mtime))
        for x in _list(raw.get("labs")):
            name = _text(x.get("lab_name"))
            hand = hands.get((name, _text(x.get("lab_url")))) or hands.get((name, None)) or {}
            if "kind" in hand:
                x = {**x, "kind": hand["kind"], "kind_by_hand": True}
            x = {**x, "org": hand.get("to_org", x.get("org"))}
            labs += [r] if (r := _lab(x, path.stem, day, fields, report)) else []
        people += [r for x in _list(raw.get("people")) if (r := _person(x, path.stem, day, fields))]
        sources += [(x, day) for x in _list(raw.get("sources"))]
    report.people_read = len(people)
    labs, people = _fold_labs(labs, fields.home), _fold_people(people)
    _artists(art, people, report)
    people = _fix(people, _list(fixes.get("person")), fields, "person")
    _split(labs, _list(fixes.get("lab")))
    _known(labs, people)
    _attach(labs, people)
    labs = _fix(labs, _list(fixes.get("lab")), fields, "lab")
    _known(labs, people)  # a leader named by hand
    for row in (*labs, *people):
        row.pop("part")
        row.setdefault("field_source", "directory")
    for person in people:
        del person["_name"], person["labs"], person["refs"]
    return (
        {
            "schema": SCHEMA,
            "coverage": _coverage(sources),
            "left_out": [
                *report.gone,
                *({"why": BY_HAND, **x} for x in _list(fixes.get("not_ours"))),
            ],
            "labs": sorted(labs, key=lambda r: (r["org"], fold(r["name"]))),
            "people": sorted(people, key=lambda r: (fold(r["name"]), r["units"])),
        },
        report,
    )


def read_fixes(path: Path) -> dict[str, Any]:
    """The corrections by hand, or none. A file that cannot be parsed raises ValueError."""
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
