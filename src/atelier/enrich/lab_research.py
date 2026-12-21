"""Lab sites and undergraduate stances researched outside atelier, imported by person id
(``atelier labcrawl --import FILE...``).

A research file (a deep-research answer, possibly wrapped in prose and a ```toml fence) holds
``[[person]]`` blocks: ``id`` (an atelier person id), ``name``, ``lab_url``, ``undergrads``
("welcomes", "has", "had", "none found" or "no"), ``undergrad_quote`` and ``email``. Every
value is untrusted data. Each block is checked before anything is kept:

* the id must name a person (a LAB item) now, directly or through ``former_ids`` /
  ``merged_ids``; the entry is stored under the current id;
* ``lab_url`` (``checked_url``): ``http://`` is upgraded to ``https://`` (the crawler reports a
  site that does not answer as unreachable); it must then be a public https link
  (``netguard.public_url``) that is not a social site, database or university directory (the
  contacts step's ``_NOT_LABS``) nor a bare shared host (its ``_PERSONAL_HOSTS``). A
  ``/faculty/`` / ``/people/`` / ``/directory/`` page, or one on a ``faculty.`` / ``people.``
  host, is a directory profile and is refused, unless the address names the person (the
  contacts rules) or is a ``~user`` home page; a member page inside a lab's own site
  (``/quill-group/people/x``, ``quarrygroup.../People/x.php``) is trimmed to the lab site. A
  refused link is dropped; the stance is kept;
* ``email`` must plausibly name the person (``plausible_email``: looser than the contacts
  step's ``belongs_to``, which guards a whole page of other people's addresses) on an official
  (``.edu`` / ``.gov`` / ``.ac.xx``) domain; it only fills an empty ``contact_email``.

Accepted entries live in ``local/lab_research.json`` (gitignored: which people were
researched reveals the user's interests). ``apply_research`` lays them over the people on
every run that touches contacts or lab crawls: the researched link becomes the person's lab
link (``Contacts.lab_status`` ``LAB_FROM_RESEARCH``), so ``atelier labcrawl`` reads and
verifies it, and the stance and quote become ``Contacts.undergrads`` / ``undergrad_quote``
(the page's fallback when the crawl and the profile say nothing).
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
)
from atelier.models import (
    LAB_FROM_RESEARCH,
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
_FENCE = re.compile(r"```(?:toml)?[ \t]*\n(.*?)\n```", re.DOTALL)
_DIRECTORY = re.compile(
    r"/(?:faculty|people|directory|profiles?|staff|bios?|experts?)/", re.IGNORECASE
)
_OFFICIAL = re.compile(r"\.(?:edu|gov)$|\.(?:ac|edu)\.[a-z]{2}$")
_DIRECTORY_HOSTS = frozenset({"faculty", "people", "directory", "profiles"})
_LAB_WORD = re.compile(r"lab|group", re.IGNORECASE)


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
        """Lines for the terminal: counts first, then every refusal."""
        counts = f"{self.urls} with a lab link, {self.accepted - self.urls} without"
        lines = [
            f"lab research: {self.accepted} people imported ({counts})",
            "undergrads: " + ", ".join(f"{k} {n}" for k, n in self.stances.most_common()),
        ]
        lines += [f"rejected {k}: {why}" for k, why in self.rejected]
        lines += [f"lab link dropped {k}: {why}" for k, why in self.url_rejected]
        lines += [f"lab link {why}: {k}" for k, why in self.url_changed]
        lines += [f"email dropped {k}: {why}" for k, why in self.email_rejected]
        lines += [f"same person as {cur}, combined: {k}" for k, cur in self.duplicates]
        return lines


# ---- reading --------------------------------------------------------------------------------


def read_blocks(text: str) -> list[object]:
    """The ``[[person]]`` blocks of ``text``: the last fenced block that parses as TOML (an
    answer may quote other snippets before it), else the whole text. Raises ValueError."""
    for body in reversed(_FENCE.findall(text)):
        try:
            data = tomllib.loads(body)
        except tomllib.TOMLDecodeError:
            continue
        break
    else:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"not valid TOML: {exc}") from None
    blocks = data.get("person")
    if not isinstance(blocks, list):
        raise ValueError("expected [[person]] blocks")  # noqa: TRY004
    return blocks


def read_file(path: Path) -> list[object]:
    """``read_blocks`` of the file at ``path``; ValueError when it is over the size limit."""
    if path.stat().st_size > MAX_IMPORT_BYTES:
        raise ValueError(f"{path.name} is too large (over {MAX_IMPORT_BYTES // 1024 // 1024} MB)")
    return read_blocks(path.read_text(encoding="utf-8"))


# ---- checks ---------------------------------------------------------------------------------


def _name(item: Opportunity) -> str:
    return item.contact_name or item.title


def _names(item: Opportunity, given: object = None) -> list[str]:
    """The person's name as atelier holds it, plus the file's spelling when it shares their
    family name (a record titled "Ng Lab (Ann Ng)" is matched through "Ann Ng")."""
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
    or path (``example.edu``, ``/quill-group/``; never just ``oba.bsd...``)."""
    labels = [x for x in host.split(".") if x != "www"]
    return bool(_LAB_WORD.search(".".join(labels[:-2]) + path))


def checked_url(url: str, item: Opportunity, given_name: object = None) -> tuple[str | None, str]:
    """(the link to keep or None, why): http is upgraded to https; a member page inside a lab
    site (``example.edu/People/x.php``) is trimmed to the lab site; a directory,
    department profile, social site or bare shared host is refused. ``why`` is empty when the
    link is kept as given."""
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


_INITIAL_MIN = 2


def plausible_email(email: str, names: Iterable[str]) -> bool:
    """The local part plausibly names the person: it holds the start (4 letters, or the whole
    part when shorter) of one of their name parts (a 2-letter part only at its start or end),
    it is the start of one ("dan" for Daniel), or it is their initials, middle ones included
    ("anc" for Name Redacted)."""
    local = re.sub(r"[^a-z]", "", email.split("@")[0].lower())
    for name in names:
        tokens = [t for t in normalized_name(name).split() if t.isalpha()]
        if len(tokens) < _INITIAL_MIN:
            continue
        words = re.findall(r"[^\W\d_]+", re.sub(r"\([^)]*\)", " ", name).lower())
        if local == "".join(w[0] for w in words if len(w) == 1 or w in tokens):
            return True
        for token in tokens:
            if len(token) == _INITIAL_MIN:
                if local.startswith(token) or local.endswith(token):
                    return True
            elif token[:4] in local or (len(local) >= 3 and token.startswith(local)):
                return True
    return False


def email_problem(email: str, name: str, *more: str) -> str | None:
    """Why ``email`` cannot be kept for ``name``, or None when it can."""
    if not _EMAIL.fullmatch(email):
        return "not an email address"
    if not plausible_email(email, (name, *more)):
        return "not their address"
    if not _OFFICIAL.search(email.lower()):
        return "not an official address"
    return None


def _clean(text: str) -> str:
    """One line of printable text: control and format characters dropped, spaces collapsed."""
    kept = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    return " ".join(kept.split())[:MAX_QUOTE]


def _people(items: Iterable[Opportunity]) -> dict[str, Opportunity]:
    """Every person by id, and by their former and merged ids (current ids win)."""
    people = [i for i in items if i.type is OppType.LAB]
    out = {old: i for i in people for old in (*i.former_ids, *i.merged_ids)}
    out.update({i.id: i for i in people})
    return out


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def validate(
    blocks: Iterable[object], items: Iterable[Opportunity], today: date
) -> tuple[Research, Report]:
    """The accepted entries by current person id, and the report."""
    people = _people(items)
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
            report.rejected.append((label, "unknown person id"))
            continue
        stance = raw.get("undergrads")
        signal = STANCES.get(stance) if isinstance(stance, str) else None
        if signal is None:
            report.rejected.append((label, f"unknown undergrads value {stance!r}"))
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
        names = _names(item, raw.get("name"))
        if email is not None and (bad := email_problem(email, *names)) is not None:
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
    """Two blocks for one person (an old and a current id): the first, with the second's lab
    link, email or stance filling what the first lacks ("none found" lacks a stance)."""
    stance = first if first.signal != "none found" else second
    return replace(
        first,
        lab_url=first.lab_url or second.lab_url,
        signal=stance.signal,
        quote=stance.quote,
        email=first.email or second.email,
    )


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
    url = texts["lab_url"]
    if url is not None and not public_url(url, https_only=True):
        raise ValueError("lab_url is not a public https link")
    return Researched(
        url, str(signal), texts["quote"], texts["email"], date.fromisoformat(raw["imported"])
    )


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


def _find(research: Mapping[str, Researched], item: Opportunity) -> Researched | None:
    for key in (item.id, *item.former_ids, *item.merged_ids):
        if key in research:
            return research[key]
    return None


def apply_research(
    items: Iterable[Opportunity], research: Mapping[str, Researched]
) -> list[Opportunity]:
    """Each person with their researched lab link, stance and quote laid over their contacts
    (an empty ``contact_email`` takes the researched address); everyone else as given."""
    out: list[Opportunity] = []
    for item in items:
        found = _find(research, item) if item.type is OppType.LAB else None
        if found is None:
            out.append(item)
            continue
        contacts = item.contacts or Contacts()
        if found.lab_url is not None:
            same = contacts.lab_url is not None and canonical_url(
                contacts.lab_url
            ) == canonical_url(found.lab_url)
            contacts = replace(
                contacts,
                lab_url=found.lab_url,
                lab_status=LAB_FROM_RESEARCH,
                lab_name=contacts.lab_name if same else None,
            )
        contacts = replace(contacts, undergrads=found.signal, undergrad_quote=found.quote)
        out.append(
            replace(item, contacts=contacts, contact_email=item.contact_email or found.email)
        )
    return out
