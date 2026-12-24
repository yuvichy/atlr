"""Faculty check for OpenAlex-only people: show people the student could actually email.

OpenAlex lists every author with a UChicago affiliation on a matching paper: graduate
students, postdocs, clinicians, visitors. A person found only through OpenAlex (no directory
match, see ``link_publications``) is shown only when one of these cheap, conservative tests
passes (``check_people``):

1. **listed**: their name is on a collected official UChicago people page. A name that fits
   exactly one person read off such a page (a roster the AI read, a listing) is merged into
   that person instead; a name that fits two or more (ambiguous) is kept as "listed".
2. **affiliation**: OpenAlex's ``last_known_institutions`` includes UChicago AND they have at
   least ``FacultyCheck.min_uchicago_works`` UChicago-affiliated works among the works fetched
   this run, and an OpenAlex h-index of at least ``FacultyCheck.min_h_index`` (the best of
   the person's author ids). This is not proof of faculty status (trainees pass it too), so these people carry
   ``UNVERIFIED_LABEL`` and sort to the bottom; ``FacultyCheck.show_unverified = false`` hides
   them. Such a person whose latest UChicago-affiliated work is older than
   ``FacultyCheck.moved_after_months`` (``author_latest``) is ``MOVED``: OpenAlex's last known
   institution lags a move, so they probably left (a student graduating, a professor going
   elsewhere); they are still shown, labelled so and sorted below the rest.

Everyone else is hidden, never deleted. One kind of hidden person is not silent: an author
with a review field (``review_fields``, default ``AI_FIELDS``) whom OpenAlex places at
UChicago, with enough UChicago works and one dated in the last ``REVIEW_MONTHS`` months, who
fails only the h-index floor (a new assistant professor looks like this, and so does a strong
student). They carry ``NEEDS_REVIEW`` and ``review_queue`` lists the top ``REVIEW_CAP`` of them
as "needs a check" rows for the coverage panel (adding a confirmed person to a roster brings
them in). Everyone hidden is written to ``data/openalex_unmatched.json``
(``save_unmatched``) so a later run or the user can recover them. User state wins over the
check: a hidden person the user tracks (star, status, note, dates, follow-up;
``tracked_ids``) stays visible as "tracked", labelled unverified. A not-for-me alone never
keeps anyone. If the tracking file cannot be read, nobody is hidden that run: everyone who
would be is kept as "kept", labelled unverified, with a warning. If OpenAlex could not say
where an author works this run (a failed lookup), last run's verdict for that id is reused.
"""

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from atelier.collectors.faculty import JUNK_NAME_KEYS, normalized_name
from atelier.collectors.labstaff import is_lab_staff
from atelier.collectors.listings import roster_name_keys
from atelier.collectors.openalex import UCHICAGO_INSTITUTION_IDS, author_urls
from atelier.models import Opportunity, OppType, named_apart_from_mail, only_mail
from atelier.normalize import RECENT_WORKS_CAP
from atelier.profile import FacultyCheck
from atelier.state import STATE_VERSION, atomic_write_json, load_versioned

LISTED = "listed"
AFFILIATION = "affiliation"
TRACKED = "tracked"
MOVED = "moved"  # passed the affiliation test but has no recent UChicago work: probably left
KEPT = "kept"  # the tracking file could not be read: nobody is hidden this run
CHECKS = (LISTED, AFFILIATION, MOVED, TRACKED, KEPT)
UNVERIFIED_LABEL = "unverified: not in a UChicago faculty directory"

NO_NAME = "no usable name"
NOT_VERIFIED = "not on a UChicago people page; OpenAlex affiliation test failed"
LOW_H_INDEX = "OpenAlex h-index below [faculty_check] min_h_index"
HIDDEN_UNVERIFIED = "passed only the OpenAlex affiliation test (show_unverified = false)"
NOT_CHECKED = "carried from an earlier run without a faculty check"
NEEDS_REVIEW = "AI/ML author at UChicago with recent UChicago work; h-index below the floor"

AI_FIELDS = frozenset({"artificial intelligence", "machine learning", "deep learning"})
REVIEW_MONTHS = 24
REVIEW_CAP = 25
REVIEW_NOTE = "AI/ML author with recent UChicago work"


def is_openalex_only(item: Opportunity) -> bool:
    """A person known only from OpenAlex: no directory or people-page record. National-lab
    staff (``collectors.labstaff``) are not UChicago faculty and are never checked as such."""
    return (
        item.type is OppType.LAB
        and item.origin == "openalex"
        and not item.in_directory
        and not is_lab_staff(item)
    )


@dataclass(frozen=True)
class Hidden:
    """A person the check did not show, kept so a later run or the user can recover them."""

    id: str
    title: str
    reason: str
    openalex_urls: tuple[str, ...]
    uchicago_works: int
    uchicago_last_known: bool | None  # None: OpenAlex was not asked or did not answer
    fields: tuple[str, ...]
    recent_works: tuple[str, ...]
    merged_ids: tuple[str, ...]
    hidden_on: str


def _hidden(item: Opportunity, reason: str, works: int, last: bool | None, today: date) -> Hidden:
    return Hidden(
        id=item.id,
        title=item.title,
        reason=reason,
        openalex_urls=author_urls(item),
        uchicago_works=works,
        uchicago_last_known=last,
        fields=item.fields,
        recent_works=item.recent_works,
        merged_ids=item.merged_ids,
        hidden_on=today.isoformat(),
    )


def _ids(item: Opportunity) -> set[str]:
    return {item.id, *item.former_ids, *item.merged_ids}


def _union(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _merge(person: Opportunity, author: Opportunity) -> Opportunity:
    """``author``'s works, fields, sources and URLs join ``person``. The author's own id and
    its older and folded ids become merged ids: carry_over's URL match cannot carry them when
    the person already had a record of its own, so stars and notes saved under them follow
    through the merged ids instead (a not-for-me on them never hides the person)."""
    joined = replace(
        person,
        recent_works=_union([*person.recent_works, *author.recent_works])[:RECENT_WORKS_CAP],
        fields=_union([*person.fields, *author.fields]),
        source_urls=_union([*person.source_urls, *author.source_urls]),
        sources=_union([*person.sources, *author.sources]),
        merged_ids=_union(
            i
            for i in (*person.merged_ids, author.id, *author.former_ids, *author.merged_ids)
            if i != person.id
        ),
    )
    return named_apart_from_mail(joined, (person, author))


def _page_keys(item: Opportunity) -> set[str]:
    keys = {normalized_name(item.contact_name or item.title)}
    if not item.in_directory:  # an AI-titled roster entry: "Lab – Name (Dept)"
        keys |= roster_name_keys(item.title)
    return {k for k in keys if k and k not in JUNK_NAME_KEYS}


def _affiliation(
    item: Opportunity,
    author_works: Mapping[str, Collection[str]],
    institutions: Mapping[str, frozenset[str]],
) -> tuple[int, bool | None]:
    """UChicago works fetched this run, and whether OpenAlex's last known institutions include
    UChicago (None when no author URL of the item was looked up)."""
    urls = author_urls(item)
    works = {w for u in urls for w in author_works.get(u, ())}
    known = [institutions[u] for u in urls if u in institutions]
    if not known:
        return len(works), None
    ours = set(UCHICAGO_INSTITUTION_IDS)
    return len(works), any(ours & insts for insts in known)


def _moved(item: Opportunity, latest: Mapping[str, str], config: FacultyCheck, today: date) -> bool:
    """The person's latest UChicago-affiliated work among those fetched is older than
    ``moved_after_months`` (30.44-day months). No known date never marks anyone."""
    dates = [latest[u] for u in author_urls(item) if u in latest]
    if not config.moved_after_months or not dates:
        return False
    try:
        newest = date.fromisoformat(max(dates)[:10])
    except ValueError:
        return False
    return (today - newest).days > config.moved_after_months * 30.44


def _review(
    item: Opportunity, latest: Mapping[str, str], today: date, fields: Collection[str]
) -> bool:
    """An author in one of ``fields`` (compared case-blind) whose latest UChicago-affiliated
    work is dated within ``REVIEW_MONTHS``."""
    if not {f.casefold() for f in fields} & {f.casefold() for f in item.fields}:
        return False
    dates = [latest[u] for u in author_urls(item) if u in latest]
    try:
        newest = date.fromisoformat(max(dates)[:10]) if dates else None
    except ValueError:
        return False
    return newest is not None and (today - newest).days <= REVIEW_MONTHS * 30.44


def review_queue(hidden: Iterable[Hidden], cap: int = REVIEW_CAP) -> list[tuple[str, str]]:
    """``(label, OpenAlex URL)`` "needs a check" rows for hidden ``NEEDS_REVIEW`` people, most
    UChicago works first (then by name), at most ``cap`` so the panel stays readable."""
    picks = [h for h in hidden if h.reason == NEEDS_REVIEW and h.openalex_urls]
    picks.sort(key=lambda h: (-h.uchicago_works, h.title))
    return [(f"{h.title}: {REVIEW_NOTE}", h.openalex_urls[0]) for h in picks[:cap]]


def needs_institutions(
    items: Iterable[Opportunity],
    author_works: Mapping[str, Collection[str]],
    config: FacultyCheck,
) -> list[str]:
    """The OpenAlex author URLs worth a last-known-institution lookup: those of OpenAlex-only
    people with enough UChicago works to pass the affiliation test (saves requests)."""
    urls: list[str] = []
    for item in items:
        if not is_openalex_only(item):
            continue
        works, _ = _affiliation(item, author_works, {})
        if works >= config.min_uchicago_works:
            urls += author_urls(item)
    return urls


def check_people(
    items: list[Opportunity],
    *,
    author_works: Mapping[str, Collection[str]],
    institutions: Mapping[str, frozenset[str]],
    h_indexes: Mapping[str, int | None],
    author_latest: Mapping[str, str] | None = None,
    config: FacultyCheck,
    tracked: Collection[str] | None,
    previous: Mapping[str, str | None],
    today: date,
    review_fields: Collection[str] = AI_FIELDS,
) -> tuple[list[Opportunity], list[Hidden]]:
    """Run the faculty check (module docstring) over this run's items.

    Returns the items to keep (in order; people merged into a people-page record are gone and
    OpenAlex-only people carry ``faculty_check``) and the hidden people. ``author_works``:
    UChicago work ids per author URL (``collect_labs``); ``institutions``: last known
    institutions per author URL (``author_institutions``; a missing URL is unknown);
    ``previous``: last run's ``faculty_check`` per id, reused when the lookup failed;
    ``tracked``: ids the user tracks (``tracked_ids``; None when the tracking file could not
    be read: nobody is hidden, see ``KEPT``); ``review_fields``: the OpenAlex topics whose
    low-h authors go to review (``NEEDS_REVIEW``) instead of a silent hide; default
    ``AI_FIELDS``, meant to come from the user's config so new interests are covered.
    """
    out = list(items)
    latest = author_latest or {}
    index: dict[str, set[int]] = {}
    for i, item in enumerate(out):
        # a mail that names somebody is no UChicago page: it lists nobody
        if item.type is OppType.LAB and not is_openalex_only(item) and not only_mail(item):
            for key in _page_keys(item):
                index.setdefault(key, set()).add(i)
    gone: set[int] = set()
    hidden: list[Hidden] = []
    for i, item in enumerate(items):
        if not is_openalex_only(item):
            continue
        key = normalized_name(item.title)
        usable = bool(key) and key not in JUNK_NAME_KEYS
        matches = index.get(key, set()) if usable else set()
        if len(matches) == 1:
            (at,) = matches
            out[at] = _merge(out[at], item)
            gone.add(i)
            continue
        works, last = _affiliation(item, author_works, institutions)
        h = max((h_indexes.get(u) or 0 for u in author_urls(item)), default=0)
        if last is None and previous.get(item.id) in (AFFILIATION, MOVED):
            # OpenAlex did not answer this run: last run's verdict (h-index included) stands
            last, h = True, config.min_h_index
        enough = works >= config.min_uchicago_works and h >= config.min_h_index
        check: str | None = None
        if matches:
            check = LISTED
        elif usable and last and enough:
            moved = _moved(item, latest, config, today)
            check = (MOVED if moved else AFFILIATION) if config.show_unverified else None
        if not usable:
            reason = NO_NAME
        elif last and enough:
            reason = HIDDEN_UNVERIFIED
        elif last and works >= config.min_uchicago_works:
            review = _review(item, latest, today, review_fields)
            reason = NEEDS_REVIEW if review else LOW_H_INDEX
        else:
            reason = NOT_VERIFIED
        if check is None:
            check = _keep(item, tracked)
        if check is None:
            hidden.append(_hidden(item, reason, works, last, today))
            gone.add(i)
            continue
        out[i] = replace(item, faculty_check=check)
    return [item for i, item in enumerate(out) if i not in gone], hidden


def _keep(item: Opportunity, tracked: Collection[str] | None) -> str | None:
    """Why a person who fails the check is still shown: tracked, or kept because the
    tracking file could not be read (``tracked`` None); None when they are hidden."""
    if tracked is None:
        return KEPT
    return TRACKED if _ids(item) & set(tracked) else None


def hide_unchecked(
    items: list[Opportunity],
    *,
    config: FacultyCheck,
    tracked: Collection[str] | None,
    today: date,
) -> tuple[list[Opportunity], list[Hidden]]:
    """After ``carry_over``: an OpenAlex-only person carried from an earlier run without a
    faculty check (state written before the check existed, or a run whose OpenAlex topics
    failed), or one that passed only the affiliation test while ``show_unverified`` is off,
    is hidden unless the user tracks them."""
    keep: list[Opportunity] = []
    hidden: list[Hidden] = []
    for item in items:
        stale = item.faculty_check is None or (
            item.faculty_check in (AFFILIATION, MOVED) and not config.show_unverified
        )
        check = _keep(item, tracked)
        if not is_openalex_only(item) or not stale:
            keep.append(item)
        elif check is not None:
            keep.append(replace(item, faculty_check=check))
        else:
            reason = NOT_CHECKED if item.faculty_check is None else HIDDEN_UNVERIFIED
            hidden.append(_hidden(item, reason, 0, None, today))
    return keep, hidden


# ---- user tracking ---------------------------------------------------------------------------

_TRACKING_KEYS = ("level", "app", "note", "dates", "follow", "star", "due")


def tracked_ids(path: Path, warnings: list[str]) -> set[str] | None:
    """Ids the user tracks in ``local/tracking.json`` (saved by ``atelier serve``): a record
    with a star, status, application status, note, date or follow-up. A not-for-me alone does
    not count. A missing file gives no ids; an unreadable one gives None and a warning (the
    faculty check then hides nobody that run, so a tracked person is never lost)."""
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        records = data["items"]
        if not isinstance(records, dict):
            raise TypeError("items is not an object")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warnings.append(
            f"Faculty check: could not read your tracking file ({type(exc).__name__}); "
            "nobody found only through OpenAlex is hidden this run (they are shown at the "
            "bottom as unverified)"
        )
        return None
    return {
        str(i)
        for i, rec in records.items()
        if isinstance(rec, dict) and any(rec.get(k) for k in _TRACKING_KEYS)
    }


# ---- hidden people record ----------------------------------------------------------------------


def load_unmatched(path: Path, *, today: date, warnings: list[str]) -> list[dict[str, Any]]:
    """The saved hidden people (a corrupt file is backed up with a warning: empty)."""
    raw = load_versioned(path, "people", list, today, warnings) or []
    return [p for p in raw if isinstance(p, dict) and isinstance(p.get("id"), str)]


def save_unmatched(
    path: Path,
    hidden: list[Hidden],
    shown: Iterable[Opportunity],
    *,
    today: date,
    warnings: list[str],
) -> None:
    """Write the hidden people: this run's, plus earlier entries that were neither hidden
    again nor shown this run (so a run whose OpenAlex lookup failed loses nothing). A person
    shown again leaves the record."""
    visible = {i for item in shown for i in _ids(item)}
    fresh = {h.id: asdict(h) for h in hidden if h.id not in visible}
    older = [
        p
        for p in load_unmatched(path, today=today, warnings=warnings)
        if p["id"] not in fresh and p["id"] not in visible
    ]
    people = sorted([*fresh.values(), *older], key=lambda p: (str(p.get("title")), p["id"]))
    atomic_write_json(path, {"version": STATE_VERSION, "people": people})
