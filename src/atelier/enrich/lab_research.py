"""Lab sites and undergraduate stances researched outside atelier, imported by person id
(``atelier labcrawl --import FILE...``).

A research file (a deep-research answer, possibly wrapped in prose and a ```toml fence) holds
``[[person]]`` blocks: ``id`` (an atelier person id), ``name``, ``lab_url``, ``undergrads``
("welcomes", "has", "had", "none found" or "no"), ``undergrad_quote`` and ``email``. Every
value is untrusted data. Each block is checked before anything is kept:

* the id must name a person (a LAB item) now, directly or through ``former_ids`` /
  ``merged_ids`` (an old id shared by two people is refused); the entry is stored under the
  current id. ``name`` is required and its family name must be one of the parts of the name
  atelier holds for that id, so a block whose id was shifted onto a neighbour is refused;
* ``lab_url`` (``checked_url``): spaces and control characters are refused; ``http://`` is
  upgraded to ``https://`` (the crawler reports a site that does not answer as unreachable);
  it must then be a public https link (``netguard.public_url``) that is not a social site,
  database or university directory (the contacts step's ``_NOT_LABS``) nor a bare shared host
  (its ``_PERSONAL_HOSTS``). A ``/faculty/`` / ``/people/`` / ``/directory/`` page, or one on
  a ``faculty.`` / ``people.`` host, is a directory profile and is refused, unless the address
  names the person (the contacts rules) or is a ``~user`` home page; a member page inside a
  lab's own site (``/quill-group/people/x``) is trimmed to the lab site. A refused link is
  dropped; the stance is kept;
* ``email`` must name the person as atelier holds their name (contacts' ``belongs_to``, or
  their given name) and sit on the institution's domain or the domain of one of their own
  pages (profile, directory, lab link). It is kept apart (``Contacts.research_email``) and
  used only when no page or profile gives an address.

Accepted entries live in ``local/lab_research.json`` (gitignored: which people were
researched reveals the user's interests) and are checked again when read and when applied.
``apply_research`` lays them over the people on every run that touches contacts or lab
crawls: the researched link fills an empty lab link or replaces one found only by search
(``Contacts.lab_status`` ``LAB_FROM_RESEARCH``; the page treats it as unverified until a crawl
names the person on it); a link printed on their own pages is kept, and the researched one is
offered to the crawler as an alternative (``Contacts.research_lab_url``). The stance and quote
become ``Contacts.undergrads`` / ``undergrad_quote``, shown as "AI research says" only when the
crawl and the profile say nothing.
"""

import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from atelier.collectors.faculty import normalized_name
from atelier.enrich.contacts import (
    _EMAIL,
    _PERSONAL_HOSTS,
    _SITE_PREFIXES,
    _excluded,
    _names_home,
    _names_host,
    _names_personal_path,
    _surname,
    belongs_to,
)
from atelier.enrich.labsite import registrable
from atelier.models import (
    LAB_FROM_RESEARCH,
    LAB_FROM_SEARCH,
    LAB_SIGNALS,
    Contacts,
    Opportunity,
    OppType,
    canonical_url,
)
from atelier.netguard import public_url
from atelier.state import STATE_VERSION, atomic_write_json, back_up_corrupt, load_versioned

FILE_NAME = "lab_research.json"
MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_QUOTE = 300
STANCES = {
    "welcomes": "welcomes",
    "has": "has undergrads",
    "had": "past undergrads",
    "no": "not taking",
    "none found": "none found",
}
_FENCE = re.compile(r"```(?:toml)?[ \t]*\r?\n(.*?)\r?\n```", re.DOTALL)
_DIRECTORY = re.compile(
    r"/(?:faculty|people|directory|profiles?|staff|bios?|experts?)/", re.IGNORECASE
)
INSTITUTION_DOMAINS = frozenset({"uchicago.edu", "uchospitals.edu"})
SHOWN = 80  # characters of an untrusted value printed to the terminal
_DIRECTORY_HOSTS = frozenset({"faculty", "people", "directory", "profiles"})
_LAB_WORD = re.compile(r"\b(?:lab|labs|laboratory|group)\b", re.IGNORECASE)
_REPLACEABLE = (None, LAB_FROM_SEARCH, LAB_FROM_RESEARCH)


@dataclass(frozen=True)
class Researched:
    """One person's researched lab: ``lab_url`` (None: none found or dropped), ``signal`` (one
    of ``LAB_SIGNALS``), ``quote`` from the lab's site, ``email`` and the import day."""

    lab_url: str | None
    signal: str
    quote: str | None
    email: str | None
    imported: date


Research = dict[str, Researched]


@dataclass
class Report:
    """What an import kept and refused (ids as given in the file; "?" when there is none)."""

    accepted: int = 0
    urls: int = 0
    no_url: int = 0
    stances: Counter[str] = field(default_factory=Counter)
    rejected: list[tuple[str, str]] = field(default_factory=list)
    url_rejected: list[tuple[str, str]] = field(default_factory=list)
    url_changed: list[tuple[str, str]] = field(default_factory=list)
    email_rejected: list[tuple[str, str]] = field(default_factory=list)
    duplicates: list[tuple[str, str]] = field(default_factory=list)

    def summary(self) -> list[str]:
        """Lines for the terminal: counts first, then every refusal (ids escaped and cut)."""
        counts = f"{self.urls} with a lab link, {self.accepted - self.urls} without"
        lines = [
            f"lab research: {self.accepted} people imported ({counts})",
            "undergrads: " + ", ".join(f"{k} {n}" for k, n in self.stances.most_common()),
        ]
        lines += [f"rejected {shown(k)}: {why}" for k, why in self.rejected]
        lines += [f"lab link dropped {shown(k)}: {why}" for k, why in self.url_rejected]
        lines += [f"lab link {why}: {shown(k)}" for k, why in self.url_changed]
        lines += [f"email dropped {shown(k)}: {why}" for k, why in self.email_rejected]
        lines += [f"same person as {shown(c)}, combined: {shown(k)}" for k, c in self.duplicates]
        return lines


def shown(value: object) -> str:
    """An untrusted value for the terminal: its ``repr`` (control characters escaped), cut."""
    text = value[:SHOWN] if isinstance(value, str) else value
    return repr(text)[: SHOWN + 2]


# ---- reading --------------------------------------------------------------------------------


def _toml(text: str) -> dict[str, object] | None:
    try:
        return tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError):
        return None


def read_blocks(text: str) -> list[object]:
    """The ``[[person]]`` blocks of ``text``: the last fenced block that parses as TOML and
    holds a person list (an answer may quote other snippets), else the whole text. Raises
    ValueError."""
    for body in reversed(_FENCE.findall(text)):
        data = _toml(body)
        if data is not None and isinstance(data.get("person"), list):
            break
    else:
        data = _toml(text)
        if data is None:
            raise ValueError("not valid TOML")
    blocks = data.get("person")
    if not isinstance(blocks, list):
        raise ValueError("expected [[person]] blocks")  # noqa: TRY004
    return blocks


def read_file(path: Path) -> list[object]:
    """``read_blocks`` of the regular file at ``path``; ValueError when it is not a file, over
    the size limit or not UTF-8."""
    if not path.is_file():
        raise ValueError(f"{path.name} is not a file")
    with path.open("rb") as handle:
        raw = handle.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise ValueError(f"{path.name} is too large (over {MAX_IMPORT_BYTES // 1024 // 1024} MB)")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{path.name} is not UTF-8") from None
    return read_blocks(text)


# ---- checks ---------------------------------------------------------------------------------


def _name(item: Opportunity) -> str:
    return item.contact_name or item.title


def _tokens(item: Opportunity) -> set[str]:
    """Every part of the name atelier holds for the person (contact name and title, the part
    in parentheses included: "Quill Lab (Ailsa Quill)")."""
    names = (item.contact_name or "", item.title)
    return {t for n in names for t in normalized_name(re.sub(r"[()]", " ", n)).split()}


def name_matches(given: str, item: Opportunity) -> bool:
    """The file's ``name`` has a family name that is one of the person's name parts."""
    tokens = normalized_name(given).split()
    return bool(tokens) and tokens[-1] in _tokens(item)


def _names(item: Opportunity, given: object = None) -> list[str]:
    """The person's name as atelier holds it, plus the file's spelling when it shares their
    family name (a record titled "Quill Lab (Ailsa Quill)" is matched through "Ailsa Quill")."""
    own = _name(item)
    names = [own]
    if isinstance(given, str) and given.strip():
        tokens = normalized_name(given).split()
        if tokens and tokens[-1] in normalized_name(own).split() and given != own:
            names.append(given)
    return names


def _https(url: str) -> str:
    """``url`` with an ``http://`` scheme upgraded to ``https://`` (the crawler reports a
    site that does not answer on https as unreachable, so nothing wrong is kept silently)."""
    return "https://" + url[len("http://") :] if url.lower().startswith("http://") else url


def _lab_like(host: str, path: str) -> bool:
    """A host or path prefix that is a lab's own site: a lab or group word in its own host part
    or path (``quill-lab.example.edu``, ``/quill-group/``; never a department host)."""
    labels = [x for x in host.split(".") if x != "www"]
    return bool(_LAB_WORD.search(".".join(labels[:-2]) + path))


def checked_url(url: str, item: Opportunity, given_name: object = None) -> tuple[str | None, str]:
    """(the link to keep or None, why): http is upgraded to https; a member page inside a lab
    site (``quill-lab.example.edu/People/x.php``) is trimmed to the lab site; a directory,
    department profile, social site or bare shared host is refused. ``why`` is empty when the
    link is kept as given."""
    if any(c.isspace() or unicodedata.category(c)[0] == "C" for c in url.strip()):
        return None, "spaces or control characters in the link"
    fixed = _https(url.strip())
    note = "upgraded to https" if fixed != url.strip() else ""
    if not public_url(fixed, https_only=True):
        return None, "not a public https link"
    parts = urlsplit(fixed)
    host = (parts.hostname or "").lower()
    if _excluded(host):
        return None, "a social site, database or directory"
    surnames = [x for x in (_surname(n) for n in _names(item, given_name)) if x]
    named = any(
        _names_host(fixed, x) or _names_home(fixed, x) or _names_personal_path(fixed, x)
        for x in surnames
    )
    segments = [x for x in parts.path.split("/") if x]
    while segments and segments[0].lower() in _SITE_PREFIXES:
        segments = segments[1:]
    if host in _PERSONAL_HOSTS and not segments:
        return None, "a bare shared host"
    first = host.split(".")[0]
    directory = _DIRECTORY.search(parts.path + "/")
    home = segments[:1] and segments[0].startswith("~")  # a ~user home page: their own site
    if named or home or (directory is None and first not in _DIRECTORY_HOSTS):
        return fixed, note
    prefix = parts.path[: directory.start() + 1] if directory else "/"
    if directory and _lab_like(host, prefix):
        return f"https://{parts.netloc}{prefix}", "trimmed to the lab site"
    return None, "a directory or department profile page"


def email_domains(item: Opportunity, lab_url: str | None) -> set[str]:
    """The domains a researched address may use: the institution's and those of the person's
    own pages (profile, directory listing, lab links)."""
    found = item.contacts
    pages = [item.contact_url, *item.source_urls, lab_url]
    if found is not None:
        pages += [found.lab_url, found.page_url, found.email_url]
    hosts = {(urlsplit(u).hostname or "") for u in pages if u}
    return set(INSTITUTION_DOMAINS) | {registrable(h) for h in hosts if h}


_GIVEN_MIN = 3


def _names_them(email: str, name: str) -> bool:
    """``belongs_to`` (family name, or initial(s) and its start), or the given name (3+)."""
    tokens = normalized_name(name).split()
    local = re.sub(r"[^a-z]", "", email.split("@")[0].lower())
    given = tokens[0] if len(tokens) > 1 else ""
    return belongs_to(email, name) or (len(given) >= _GIVEN_MIN and given in local)


def email_problem(email: str, item: Opportunity, lab_url: str | None) -> str | None:
    """Why ``email`` cannot be kept for the person, or None when it can. Only atelier's own
    name for them counts, never the file's."""
    if not _EMAIL.fullmatch(email):
        return "not an email address"
    if not _names_them(email, _name(item)):
        return "not their address"
    if registrable(email.rsplit("@", 1)[1]) not in email_domains(item, lab_url):
        return "not at their institution or lab"
    return None


def _clean(text: str) -> str:
    """One line of printable text: control and format characters dropped, spaces collapsed."""
    kept = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    return " ".join(kept.split())[:MAX_QUOTE]


def _people(items: Iterable[Opportunity]) -> tuple[dict[str, Opportunity], set[str]]:
    """Every person by id, and by a former or merged id that only they hold (current ids win),
    plus the old ids two or more people hold (those name nobody)."""
    people = [i for i in items if i.type is OppType.LAB]
    holders: dict[str, set[str]] = {}
    for i in people:
        for old in (*i.former_ids, *i.merged_ids):
            holders.setdefault(old, set()).add(i.id)
    current = {i.id: i for i in people}
    shared = {k for k, v in holders.items() if len(v) > 1 and k not in current}
    out = {old: current[next(iter(v))] for old, v in holders.items() if len(v) == 1}
    out.update(current)
    return out, shared


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def validate(
    blocks: Iterable[object], items: Iterable[Opportunity], today: date
) -> tuple[Research, Report]:
    """The accepted entries by current person id, and the report."""
    people, shared = _people(items)
    out: Research = {}
    report = Report()
    for raw in blocks:
        if not isinstance(raw, dict):
            report.rejected.append(("?", "not a [[person]] table"))
            continue
        key = raw.get("id")
        label = key if isinstance(key, str) else "?"
        item = people.get(key) if isinstance(key, str) else None
        if item is None:
            why = "old id names more than one person" if key in shared else "unknown person id"
            report.rejected.append((label, why))
            continue
        stance = raw.get("undergrads")
        signal = STANCES.get(stance) if isinstance(stance, str) else None
        if signal is None:
            report.rejected.append((label, f"unknown undergrads value {shown(stance)}"))
            continue
        name = _text(raw.get("name"))
        if name is None:
            report.rejected.append((label, "name missing"))
            continue
        if not name_matches(name, item):
            report.rejected.append((label, "name does not match id"))
            continue
        given = _text(raw.get("lab_url"))
        url: str | None = None
        if raw.get("lab_url") is not None and not isinstance(raw.get("lab_url"), str):
            report.url_rejected.append((label, "lab_url is not text"))
        elif given is None:
            report.no_url += 1
        else:
            url, why = checked_url(given, item, raw.get("name"))
            if url is None:
                report.url_rejected.append((label, why))
            elif why:
                report.url_changed.append((label, why))
        email = _text(raw.get("email"))
        if email is not None and (bad := email_problem(email, item, url)) is not None:
            report.email_rejected.append((label, bad))
            email = None
        quote = _text(raw.get("undergrad_quote"))
        entry = Researched(
            url, signal, _clean(quote) or None if quote else None, email and email.lower(), today
        )
        if item.id in out:
            report.duplicates.append((label, item.id))
            entry = combine(out[item.id], entry)
        out[item.id] = entry
    report.accepted = len(out)
    report.urls = sum(1 for v in out.values() if v.lab_url)
    report.stances = Counter(v.signal for v in out.values())
    return out, report


def combine(first: Researched, second: Researched) -> Researched:
    """Two blocks for one person (an old and a current id): the one with a lab link (the first
    when both or neither have one) whole, so the link, stance and quote all come from one
    block; the other's email fills a missing one."""
    whole = second if second.lab_url and not first.lab_url else first
    other = first if whole is second else second
    return replace(whole, email=whole.email or other.email)


# ---- the file -------------------------------------------------------------------------------


def _entry(raw: object) -> Researched:
    if not isinstance(raw, dict):
        raise TypeError("entry is not an object")
    texts = {k: raw.get(k) for k in ("lab_url", "quote", "email")}
    if any(v is not None and not isinstance(v, str) for v in texts.values()):
        raise TypeError("entry field is not text")
    signal = raw.get("signal")
    if signal not in LAB_SIGNALS:
        raise ValueError(f"unknown signal {signal!r}")
    url, quote, email = texts["lab_url"], texts["quote"], texts["email"]
    if url is not None and (
        not public_url(url, https_only=True)
        or any(c.isspace() or unicodedata.category(c)[0] == "C" for c in url)
    ):
        raise ValueError("lab_url is not a public https link")
    if quote is not None and quote != _clean(quote):
        raise ValueError("quote is not one clean line")
    if email is not None and not _EMAIL.fullmatch(email):
        raise ValueError("email is not an address")
    return Researched(url, str(signal), quote, email, date.fromisoformat(raw["imported"]))


def load_research(path: Path, *, today: date, warnings: list[str]) -> Research:
    """The stored entries; missing: empty; corrupt: backed up with a warning, empty."""
    raw = load_versioned(path, "people", dict, today, warnings)
    if not raw:
        return {}
    try:
        return {str(k): _entry(v) for k, v in raw.items()}
    except (KeyError, TypeError, ValueError):
        back_up_corrupt(path, today, warnings)
        return {}


def save_research(path: Path, research: Mapping[str, Researched]) -> None:
    """Atomically write the entries (owner-only, like every atelier cache)."""
    people = {
        k: {**vars(v), "imported": v.imported.isoformat()} for k, v in sorted(research.items())
    }
    atomic_write_json(path, {"version": STATE_VERSION, "people": people})


def merge(old: Mapping[str, Researched], new: Mapping[str, Researched]) -> Research:
    """``old`` with ``new`` on top (the latest research for a person wins)."""
    return {**old, **new}


# ---- applying -------------------------------------------------------------------------------


def _find(
    research: Mapping[str, Researched], item: Opportunity, shared: set[str]
) -> Researched | None:
    for key in (item.id, *item.former_ids, *item.merged_ids):
        if key in research and (key == item.id or key not in shared):
            return research[key]
    return None


def _recheck(found: Researched, item: Opportunity) -> Researched:
    """``found`` with a stored link or email that no longer passes the checks dropped."""
    url = found.lab_url
    if url is not None and checked_url(url, item)[0] != url:
        url = None
    email = found.email
    if email is not None and email_problem(email, item, url) is not None:
        email = None
    return replace(found, lab_url=url, email=email)


def apply_research(
    items: Iterable[Opportunity], research: Mapping[str, Researched]
) -> list[Opportunity]:
    """Each person with their research laid over their contacts: the link fills an empty lab
    link or replaces a search (or earlier research) one, and is always kept as
    ``research_lab_url`` for the crawler; the stance, quote and ``research_email`` are set.
    ``contact_email`` is never touched. Everyone else as given."""
    listed = list(items)
    _, shared = _people(listed)
    out: list[Opportunity] = []
    for item in listed:
        found = _find(research, item, shared) if item.type is OppType.LAB else None
        if found is None:
            out.append(item)
            continue
        found = _recheck(found, item)
        contacts = item.contacts or Contacts()
        link = found.lab_url
        if contacts.lab_status in _REPLACEABLE and link is not None:
            same = contacts.lab_url is not None and canonical_url(
                contacts.lab_url
            ) == canonical_url(link)
            contacts = replace(
                contacts,
                lab_url=link,
                lab_status=LAB_FROM_RESEARCH,
                lab_name=contacts.lab_name if same else None,
            )
        elif contacts.lab_status == LAB_FROM_RESEARCH:
            contacts = replace(contacts, lab_url=None, lab_status=None, lab_name=None)
        contacts = replace(
            contacts,
            research_lab_url=link,
            research_email=found.email,
            undergrads=found.signal,
            undergrad_quote=found.quote,
        )
        out.append(replace(item, contacts=contacts))
    return out
