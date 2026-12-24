"""Static site generator: writes ``data.json`` and ``data.js`` next to the static UI.

The UI (``STATIC_FILES`` in ``site/``) is committed; the data files are
gitignored because they hold the user's personal results. ``data.js`` exists because a page
opened from disk (``file://``) cannot ``fetch`` a JSON file.

Every displayed string has Unicode control (Cc) and format (Cf) characters removed here, so
bidi overrides and zero-width characters never reach the page. ``app.js`` renders with
``textContent`` only and checks link schemes itself.
"""

import json
import os
import shutil
import tempfile
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import asdict, fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from atelier.appointments import add_status_tiebreak, group
from atelier.directory import Directory
from atelier.enrich.facts import fill_facts
from atelier.fields import FieldList, load_fields
from atelier.labname import clean_lab_name
from atelier.me.evidence import add_lab_fit, add_tiebreak
from atelier.me.learn import for_page
from atelier.models import (
    LAB_FROM_RESEARCH,
    LAB_NAMED_ON_PAGE,
    LAB_UNCONFIRMED,
    LAB_VERIFIED,
    Coverage,
    Enrichment,
    Opportunity,
    canonical_url,
)
from atelier.netguard import public_url
from atelier.people_dedupe import namesakes
from atelier.program_dates import program_start
from atelier.reach import ReachConfig, annotate
from atelier.research_contract import SCHEMA
from atelier.search_index import build_blob
from atelier.series import dates_ahead, series_id
from atelier.worth import WorthInput
from atelier.worth import annotate as annotate_worth

STATIC_DIR = Path(__file__).resolve().parents[2] / "site"
# The page's scripts in load order, after ``data.js`` (``theme.js`` runs in the head). Everything the
# Research page adds is a file of its own (``docs/DESIGN.md`` 53); ``app.js`` comes last and calls them.
SCRIPTS = (
    "smart.js",
    "ds.js",
    "when.js",
    "starred.js",
    "calendar.js",
    "research-state.js",
    "labmarks.js",
    "order.js",
    "learned.js",
    "research.js",
    "labpanel.js",
    "compare.js",
    "todo.js",
    "worth.js",
    "app.js",
)
STATIC_FILES = ("index.html", "theme.js", *SCRIPTS, "style.css")
DATA_JS_PREFIX = "window.ATELIER_DATA = "

_WHITESPACE_CONTROLS = {"\n", "\r", "\t", "\x0b", "\x0c"}


def clean_text(text: str) -> str:
    """Drop Cc/Cf characters; line breaks and tabs become a single space."""
    out: list[str] = []
    for ch in text:
        if ch in _WHITESPACE_CONTROLS:
            out.append(" ")
        elif unicodedata.category(ch) not in ("Cc", "Cf"):
            out.append(ch)
    return "".join(out)


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    return value


def _plain(value: Any) -> Any:
    """JSON-ready copy: enums by value, dates ISO, tuples as lists, dataclasses (the nested
    ``LabProfile``) as objects of their fields."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in fields(value)}
    return value


def extras_json(extras: Enrichment | None) -> dict[str, Any] | None:
    """The payload form of an item's enrichment (null when there is none): grants with ISO end
    dates, quotes and digest items as ``{text, url}``, ``prestige_parts`` as
    ``[component, contribution, value]`` lists. ``state.extras_from_json`` reads it back."""
    if extras is None:
        return None
    out: dict[str, Any] = _plain(extras)
    return out


def _item_json(item: Opportunity) -> dict[str, Any]:
    out: dict[str, Any] = _plain(item)
    # The page reads profile.lab_url directly, so the guard must apply to it here too.
    profile = out.get("profile")
    if isinstance(profile, dict) and profile.get("lab_url") and not public_url(profile["lab_url"]):
        profile["lab_url"] = None
    if isinstance(profile, dict) and profile.get("stub"):
        profile["checked"] = None  # a stub was never checked: no date to show
    if isinstance(profile, dict):
        # an uncited AI claim that someone left UChicago stays in state and the review queue;
        # the public page only learns that the profile needs a look
        profile["needs_review"] = bool(profile.pop("departure_claim", None))
    out["extras"] = extras_json(item.extras)
    out["link_status"] = dict(item.link_status)
    out["lab_url"] = lab_url(item)
    out["lab_name"] = lab_name(item)
    found = item.contacts
    if (
        found is not None
        and found.lab_url
        and found.lab_status is not None
        and _unconfirmed(item)
        and not _given_elsewhere(item, found.lab_url)
        and public_url(found.lab_url)
    ):
        out["link_status"].setdefault(found.lab_url, found.lab_status)
    out["search_blob"] = build_blob(item)
    return out


def _unconfirmed(item: Opportunity) -> bool:
    """The contacts' lab link was found only by web search or by a lab's name on their page, or
    only by lab-site research that no crawl of that link has verified (the site naming the
    person as its lead)."""
    found = item.contacts
    if found is None or found.lab_status not in (*LAB_UNCONFIRMED, LAB_FROM_RESEARCH):
        return False
    return not (
        found.lab_status == LAB_FROM_RESEARCH
        and found.lab_url is not None
        and _crawl_verified(item, found.lab_url)
    )


def _crawl_verified(item: Opportunity, link: str) -> bool:
    """A crawl of ``link`` found the person named there as its lead."""
    crawl = item.lab_crawl
    return (
        crawl is not None
        and crawl.lab_check == "verified"
        and canonical_url(crawl.lab_url) == canonical_url(link)
    )


def _given_elsewhere(item: Opportunity, link: str) -> bool:
    """An unconfirmed ``link`` that needs no warning: a crawl of it verified it, or the AI
    profile gives the same one as theirs."""
    own = item.profile.lab_url if item.profile is not None else None
    return _crawl_verified(item, link) or (
        own is not None and canonical_url(own) == canonical_url(link)
    )


def lab_url(item: Opportunity) -> str | None:
    """The person's lab link for the page: one printed on their own pages (or researched and
    verified by a crawl), else the AI profile's, else one found only by web search, by a lab's
    name on their page or by unverified research (its ``link_status`` then says so, unless a
    crawl of it verified it)."""
    found = item.contacts
    own = found.lab_url if found is not None and not _unconfirmed(item) else None
    profile = item.profile.lab_url if item.profile is not None else None
    searched_link = found.lab_url if found is not None else None
    # Each candidate must pass the same address guard as a fetched page (no loopback, internal
    # or private host, no explicit port); a link that fails it is never shown.
    for link in (own, profile, searched_link):
        if link and public_url(link):
            return link
    return None


def lab_name(item: Opportunity) -> str | None:
    """The lab's clean name, only when it was read from the very link the page shows (a name
    taken from a different link would name someone else's lab); one verified by hand always,
    as written, and never one their page only names (``LAB_NAMED_ON_PAGE``)."""
    found = item.contacts
    if found is not None and found.lab_name_status == LAB_VERIFIED:
        return found.lab_name
    if found is None or not found.lab_url or found.lab_url != lab_url(item):
        return None
    if found.lab_status == LAB_NAMED_ON_PAGE:
        return None
    return clean_lab_name(found.lab_name)


def _coverage_json(row: Coverage) -> dict[str, Any]:
    return asdict(row)


def _sort_key(item: Opportunity) -> tuple[int, float, bool, date, str, str]:
    """Non-core people last (``appointments.group``: appointment elsewhere or part-time, then
    unverified), then topical fit (never ease or eligibility), then date, title and id."""
    return (
        group(item),
        -item.score,
        item.deadline is None,
        item.deadline or date.max,
        item.title,
        item.id,
    )


def _text(value: object) -> int:
    return len(value) if isinstance(value, str) else 0


def _evidence_weight(entry: dict[str, Any]) -> tuple[int, int, str, int]:
    """How concrete a rating's evidence is: a real fit before an "insufficient" answer, then signals
    backed by a quote, then the later day (today's rubric and model). Ratings alike in all of that
    differ only in which of the person's work each copy listed, so the higher fit stands: it saw the
    work that fits, and a fold never lowers anybody (DESIGN 54; a longer sentence decided before, and
    took a professor from 5 to 4)."""
    signals = entry.get("signals")
    backed = (
        sum(1 for s in signals.values() if isinstance(s, dict) and _text(s.get("evidence")))
        if isinstance(signals, dict)
        else 0
    )
    fit = entry.get("fit")
    known = fit if isinstance(fit, int) else -1
    return int(known >= 0), backed, str(entry.get("rated") or "")[:10], known


def _rating_weight(entry: dict[str, Any]) -> tuple[int, int]:
    return 0, _text(entry.get("why"))


def best_copy(
    item: dict[str, Any],
    table: dict[str, dict[str, Any]],
    weight: Callable[[dict[str, Any]], tuple[Any, ...]],
) -> dict[str, Any] | None:
    """The entry in ``table`` for the item: of the entries under its own id, its merged ids
    (duplicate records folded into it, ``people_dedupe``) and former ids, the best-evidenced
    by ``weight`` (its own id wins ties), so a merge never shows a thinner copy's rating."""
    ids = [item["id"], *(item.get("merged_ids") or ()), *(item.get("former_ids") or ())]
    found = [table[i] for i in ids if isinstance(i, str) and i in table]
    return max(found, key=weight) if found else None


_AI_ROLES = {"builds_ai": "builds", "studies_ai": "studies", "uses_ai": "uses", "none": "none"}


def _ai_use(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    """What somebody's work has to do with AI, a fact about them and not about you: "builds", "studies",
    "uses" or "none", with the words it rests on and the model that judged it. None: not judged, or
    the judge could not tell."""
    role = _AI_ROLES.get(str((evidence or {}).get("ai_role")))
    if evidence is None or role is None:
        return None
    judge = evidence.get("model") or "a model"
    return {"role": role, "evidence": evidence.get("ai_evidence") or None, "judged_by": judge}


def _research(payload: dict[str, Any], directory: Directory, fields: FieldList) -> None:
    """The labs, the fields and the facts of the Research page (``atelier.research_contract``).
    ``art_profile``, only on the art professors read: what they make, works with links, what is on
    now and what they teach."""
    payload.update(
        research_schema=SCHEMA,
        home=fields.home,
        partners=list(fields.partners),
        fields=[
            {"id": f.id, "name": f.name, "short": f.short, "said": f.said} for f in fields.fields
        ],
        field_aliases={name: list(ids) for name, ids in fields.old.items()},
        labs=[dict(lab) for lab in directory.labs],
        lab_coverage=directory.coverage,
    )
    for item in payload["items"]:
        facts = directory.people.get(item["id"])
        if facts is not None:
            item.update(facts, ai_use=_ai_use(item["evidence"]))
        if item["id"] in directory.art:
            item["art_profile"] = directory.art[item["id"]]


def build_payload(
    items: list[Opportunity],
    *,
    coverage: list[Coverage],
    failed: list[str],
    needs_check: list[tuple[str, str]],
    warnings: list[str],
    now: datetime,
    health: list[str] | None = None,
    fit: dict[str, Any] | None = None,
    ratings: dict[str, dict[str, Any]] | None = None,
    evidence: dict[str, dict[str, Any]] | None = None,
    orphans: dict[str, dict[str, Any]] | None = None,
    reach: tuple[list[dict[str, Any]], ReachConfig] | None = None,
    directory: Directory | None = None,
    listing_urls: Iterable[str] = (),
    worth: WorthInput | None = None,
    learned: Path | None = None,
) -> dict[str, Any]:
    """With ``directory`` (``atelier.directory.research``, made from these very ``items``) the payload
    also holds what the Research page reads; without it the page draws the People table. Every program carries its ``kind`` (``{verb, noun}``, ``atelier.kind``) and
    ``date_role``; with ``reach`` (the imported rows and the config, ``atelier.reach``) a
    program with something to say also carries ``reach``, and rows that join nothing are
    warnings. ``evidence``: ``{item id: {fit, why, signals}}`` (``export_evidence``); every item carries
    ``evidence`` (that object, or null). ``ratings``: ``{item id: {score, why}}`` (``atelier.me.ratings.export_ratings``); every
    item carries ``rating`` (that object, or null when unrated). ``health``: feed-health items (e.g. pages waiting for `atelier unblock`), shown on the
    Coverage tab apart from failures and warnings and never counted as issues. ``fit``: the
    You page's interests and exclusions (``atelier.fit.config_json``), left out when None.
    Each event carries its ``series``, the id that all its dates share, and each date of one that
    repeats the ``dates`` that are left, and the event's rating (``atelier.series``). With ``worth`` (your
    rules, the facts and your marks) every program also carries ``worth`` (shown or hidden, and the
    reason) and ``worth_facts``, and the payload the counts (``atelier.worth.annotate``).
    ``orphans``: what the Status page can say about saved records that match no item
    (``atelier.orphans.orphan_notes``), left out when empty. ``listing_urls``: the configured
    listing pages, which prove nobody one person (``people_dedupe.namesakes``). ``learned``: the file
    with the order learned from your marks; with a ``directory`` the payload then carries
    ``learned`` (``atelier.me.learn.for_page``), unless there is nothing in it."""
    dates = dates_ahead(items, now.date())
    events = {i.id: found for i in items if (found := series_id(i))}
    payload: dict[str, Any] = {
        "coverage": [
            _coverage_json(c) for c in sorted(coverage, key=lambda c: (c.unit, c.url, c.status))
        ],
        "failed": list(failed),
        "health": list(health or []),
        "items": [_item_json(i) for i in sorted(items, key=_sort_key)],
        "needs_check": [{"name": name, "url": url} for name, url in needs_check],
        "warnings": list(warnings),
    }
    # People's = (DESIGN 50): the rows the dedupe would fold on "you said so", read here by
    # the same name rules, so the page needs no copy of them. Every People row carries the key
    # (an empty list: none), so the page tells this data from data written before it.
    near = namesakes(items, listing_urls=listing_urls)
    for item in payload["items"]:
        if item.get("type") == "lab":
            item["namesakes"] = near.get(item["id"], [])
        elif item["id"] in events:
            item["series"] = events[item["id"]]
        item["rating"] = best_copy(item, ratings or {}, _rating_weight)
        if item["id"] in dates:
            item["dates"] = dates[item["id"]]
            others = {"id": item["id"], "merged_ids": [d["id"] for d in item["dates"]]}
            item["rating"] = item["rating"] or best_copy(others, ratings or {}, _rating_weight)
        item["evidence"] = best_copy(item, evidence or {}, _evidence_weight)
    rows, config = reach if reach is not None else (None, None)
    try:
        annotate(payload["items"], rows, config, payload["warnings"])
    except Exception as exc:  # noqa: BLE001 - a bad reading must never stop the site build
        # the failed step "Getting there", as when its files are broken: kinds and dates only
        for item in payload["items"]:
            item.pop("reach", None)
        payload["failed"].append("Getting there")
        payload["warnings"].append(f"Getting there failed: {type(exc).__name__}: {exc}")
        annotate(payload["items"], None, None, payload["warnings"])
    for item in payload["items"]:
        if item.get("type") != "lab":
            begins = program_start(item, now.date())
            item["starts"] = begins.isoformat() if begins else None
    if worth is not None:
        try:
            payload["worth"] = annotate_worth(payload["items"], worth, now.date())
        except Exception as exc:  # noqa: BLE001 - nor may a judgment that cannot be read
            for item in payload["items"]:  # nothing is hidden
                item.pop("worth", None)
                item.pop("worth_facts", None)
            payload["failed"].append("Worth your time")
            payload["warnings"].append(f"Worth your time failed: {type(exc).__name__}: {exc}")
    add_tiebreak(payload["items"])
    add_status_tiebreak(payload["items"])
    add_lab_fit(payload["items"])
    if directory is not None:
        _research(payload, directory, load_fields())
        order = for_page(learned, payload["labs"]) if learned is not None else None
        if order is not None:
            payload["learned"] = order
    # Last of what writes people and labs (``labs`` must be in): their dated work, and the days.
    fill_facts(payload, now.date())
    if fit is not None:
        payload["fit"] = fit
    if orphans:
        payload["orphans"] = orphans
    cleaned: dict[str, Any] = _clean(payload)
    cleaned["generated_at"] = now.isoformat()
    return cleaned


def data_js(payload: dict[str, Any]) -> str:
    """A script that assigns the payload. ASCII-only JSON (so U+2028/9 are escaped) with every
    ``</`` written as ``<\\/`` so no value can close a script element."""
    body = json.dumps(payload, sort_keys=True, ensure_ascii=True).replace("</", "<\\/")
    return f"{DATA_JS_PREFIX}{body};\n"


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:  # pragma: no cover - cleanup on a failed write
        Path(tmp).unlink(missing_ok=True)
        raise


def write_site(
    items: list[Opportunity],
    *,
    coverage: list[Coverage],
    failed: list[str],
    needs_check: list[tuple[str, str]],
    warnings: list[str],
    out_dir: Path,
    now: datetime,
    health: list[str] | None = None,
    fit: dict[str, Any] | None = None,
    ratings: dict[str, dict[str, Any]] | None = None,
    evidence: dict[str, dict[str, Any]] | None = None,
    orphans: dict[str, dict[str, Any]] | None = None,
    reach: tuple[list[dict[str, Any]], ReachConfig] | None = None,
    directory: Directory | None = None,
    listing_urls: Iterable[str] = (),
    worth: WorthInput | None = None,
    learned: Path | None = None,
) -> Path:
    """Write ``data.json`` and ``data.js`` into ``out_dir`` (copying the static UI there when
    it is not the repo's ``site/``) and return the path of ``index.html``.

    All items are written, whatever their status (active, past, dismissed), stale or maybe;
    the UI decides where each one appears. Each item carries its ``departments`` and deep
    ``profile`` (or null; a ``stub`` profile has ``checked`` null; ``needs_review`` replaces
    an uncited ``departure_claim``, which is never published) and its ``extras`` (prestige,
    grants, connections, digest, freshness; or null, see ``extras_json``) and its ``link_status`` (``{url: status}`` for links the link check
    found broken, wrong-landing or bot-blocked, or "unverified (found by search)" for a lab
    link found only by web search; ``{}`` otherwise), its derived ``lab_url`` (``lab_url``),
    its ``contacts``, ``research_active`` and ``research_evidence``, and its ``search_blob`` (the
    smart-filter index, ``atelier.search_index.build_blob``); ``coverage`` lists every
    unit swept; ``health`` holds feed-health items such as "N pages need a human click".
    Output is deterministic apart
    from ``generated_at``: keys are sorted, items are ordered by ``_sort_key`` and coverage rows
    by unit.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    if out_dir.resolve() != STATIC_DIR.resolve():
        for name in STATIC_FILES:
            shutil.copyfile(STATIC_DIR / name, out_dir / name)
    payload = build_payload(
        items,
        coverage=coverage,
        failed=failed,
        needs_check=needs_check,
        warnings=warnings,
        now=now,
        health=health or [],
        fit=fit,
        ratings=ratings,
        evidence=evidence,
        orphans=orphans,
        reach=reach,
        directory=directory,
        listing_urls=listing_urls,
        worth=worth,
        learned=learned,
    )
    _atomic_write(
        out_dir / "data.json",
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=True) + "\n",
    )
    _atomic_write(out_dir / "data.js", data_js(payload))
    return out_dir / "index.html"
