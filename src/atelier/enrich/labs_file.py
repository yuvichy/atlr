"""Labs verified by hand: who leads which lab, and who works in it (``private-data/labs.toml``).

The page reader and the lab crawl miss a lab whose name and address do not name its leader. This
file says so directly, one ``[[person]]`` table per person and lab (a person may have several)::

    [[person]]
    id = "0123456789abcdef"  # the person's id in atlr (a former or merged id also works)
    name = "Anwen Quill"       # required: refuses a row whose id was shifted onto a neighbour
    lab_name = "Lantern Lab"
    lab_url = "https://lantern.example.org/"  # left out when the lab has no site of its own
    role = "leader"          # leader | staff | member | affiliate | alumni
    evidence_url = "https://lantern.example.org/team/"
    checked = 2026-12-22

The file is only ever read. A bad row is left out with a warning that says why; a file that cannot
be read or parsed is not used at all, with a warning, until it is mended: people then keep the
labs they had (``keep_labs``).

Only a ``leader`` row sets the person's own lab (``apply_labs``): its name, and its link with the
status ``LAB_VERIFIED``, which beats a link from their page, a search or research. A row without a
link leaves the collected one. Someone who works in a lab does not lead it, so the other roles
change nothing on the person. ``clear_labs`` takes both back first, so a deleted row takes its
lab with it.
"""

import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path

from atelier.enrich.lab_research import _clean, _people, _text, checked_url, name_matches, shown
from atelier.models import LAB_VERIFIED, Contacts, Opportunity
from atelier.netguard import public_url

FILE_NAME = "labs.toml"
LEADER = "leader"
ROLES = (LEADER, "staff", "member", "affiliate", "alumni")
MAX_NAME = 120


@dataclass(frozen=True)
class LabRow:
    """One person's tie to one lab; ``lab_url`` None: the lab has no site of its own."""

    lab_name: str
    lab_url: str | None
    role: str
    evidence_url: str
    checked: date


Labs = dict[str, tuple[LabRow, ...]]


def _row(raw: dict[str, object], item: Opportunity) -> LabRow:
    """The checked row for ``item``. Raises ValueError with the reason it is refused."""
    name = _text(raw.get("name"))
    if name is None:
        raise ValueError("name missing")
    if not name_matches(name, item):
        raise ValueError("name does not match id")
    lab_name = _clean(_text(raw.get("lab_name")) or "")
    if not lab_name:
        raise ValueError("lab_name missing")
    if len(lab_name) > MAX_NAME:
        raise ValueError(f"lab_name is over {MAX_NAME} characters")
    role = raw.get("role")
    if not isinstance(role, str) or role not in ROLES:
        raise ValueError(f"unknown role {shown(role)}")
    given = raw.get("lab_url")
    if given is not None and not isinstance(given, str):
        raise ValueError("lab_url is not text")
    link = _text(given)
    if link is not None:
        link, why = checked_url(link, item, name)
        if link is None:
            raise ValueError(f"lab_url: {why}")
    evidence = _text(raw.get("evidence_url"))
    if evidence is None or not public_url(evidence):
        raise ValueError("evidence_url missing or not a public link")
    checked = raw.get("checked")
    if not isinstance(checked, date) or isinstance(checked, datetime):
        raise ValueError("checked is not a day (2026-12-22)")  # noqa: TRY004
    return LabRow(lab_name, link, role, evidence, checked)


def load_labs(path: Path, items: Iterable[Opportunity], *, warnings: list[str]) -> Labs | None:
    """The checked rows by current person id, in file order; no file: empty; a file that cannot
    be used: None, with a warning."""
    try:
        blocks = tomllib.loads(path.read_text(encoding="utf-8")).get("person", [])
        if not isinstance(blocks, list):
            raise ValueError("expected [[person]] tables")  # noqa: TRY004
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:  # TOML and UTF-8 errors: ValueError
        warnings.append(f"{FILE_NAME}: not used until it is mended: {exc}")
        return None
    people, shared = _people(items)
    out: Labs = {}
    for raw in blocks:
        key = _text(raw.get("id")) if isinstance(raw, dict) else None
        item = people.get(key) if key is not None else None
        try:
            if not isinstance(raw, dict):
                raise ValueError("not a [[person]] table")  # noqa: TRY004
            if item is None:
                raise ValueError(
                    "old id names more than one person" if key in shared else "unknown person id"
                )
            out[item.id] = (*out.get(item.id, ()), _row(raw, item))
        except ValueError as exc:
            warnings.append(f"{FILE_NAME}: row for {shown(key or '?')} left out: {exc}")
    return out


def clear_labs(items: Iterable[Opportunity]) -> list[Opportunity]:
    """``items`` without the lab names and links an earlier ``apply_labs`` set."""
    out: list[Opportunity] = []
    for item in items:
        found = item.contacts
        if found is not None and found.lab_name_status == LAB_VERIFIED:
            found = replace(found, lab_name=None, lab_name_status=None)
            if found.lab_status == LAB_VERIFIED:
                found = replace(found, lab_url=None, lab_status=None)
            item = replace(item, contacts=found)
        out.append(item)
    return out


def _with_lab(item: Opportunity, name: str | None, link: str | None) -> Opportunity:
    """``item`` with a lab verified by hand; without a link the collected one stays."""
    found = replace(item.contacts or Contacts(), lab_name=name, lab_name_status=LAB_VERIFIED)
    if link:
        found = replace(found, lab_url=link, lab_status=LAB_VERIFIED)
    return replace(item, contacts=found)


def keep_labs(items: Iterable[Opportunity], previous: Iterable[Opportunity]) -> list[Opportunity]:
    """``items`` with the lab names and links an earlier ``apply_labs`` set on ``previous``: for a
    refresh that rebuilt the contacts while the file cannot be used. People are matched by id,
    also a former or merged one."""
    listed = list(items)
    people, _ = _people(listed)
    held: dict[str, Contacts] = {}
    for old in previous:
        now, found = people.get(old.id), old.contacts
        if now is not None and found is not None and found.lab_name_status == LAB_VERIFIED:
            held.setdefault(now.id, found)
    out: list[Opportunity] = []
    for item in listed:
        hand = held.get(item.id)
        if hand is not None:
            link = hand.lab_url if hand.lab_status == LAB_VERIFIED else None
            item = _with_lab(item, hand.lab_name, link)
        out.append(item)
    return out


def apply_labs(items: Iterable[Opportunity], labs: Labs) -> list[Opportunity]:
    """Each leader with their lab laid over their contacts (of several labs they lead, the first
    with a link, else the first); everyone else as given."""
    out: list[Opportunity] = []
    for item in items:
        led = [r for r in labs.get(item.id, ()) if r.role == LEADER]
        if led:
            lab = next((r for r in led if r.lab_url), led[0])
            item = _with_lab(item, lab.lab_name, lab.lab_url)
        out.append(item)
    return out
