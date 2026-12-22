"""Static site lantern: writes ``data.json`` and ``data.js`` next to the static UI.

The UI (``site/index.html``, ``theme.js``, ``smart.js``, ``ds.js``, ``app.js``, ``style.css``) is committed; the data files are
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
from collections.abc import Callable
from dataclasses import asdict, fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from atelier.appointments import add_status_tiebreak, group
from atelier.labname import clean_lab_name
from atelier.me.evidence import add_lab_fit, add_tiebreak
from atelier.models import (
    LAB_FROM_RESEARCH,
    LAB_FROM_SEARCH,
    Coverage,
    Enrichment,
    Opportunity,
    canonical_url,
)
from atelier.netguard import public_url
from atelier.reach import ReachConfig, annotate
from atelier.search_index import build_blob

STATIC_DIR = Path(__file__).resolve().parents[2] / "site"
STATIC_FILES = ("index.html", "theme.js", "smart.js", "ds.js", "app.js", "style.css")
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
        and public_url(found.lab_url)
    ):
        out["link_status"].setdefault(found.lab_url, found.lab_status)
    out["search_blob"] = build_blob(item)
    return out


def _unconfirmed(item: Opportunity) -> bool:
    """The contacts' lab link was found only by web search, or only by lab-site research that
    no crawl of that link has verified (the site naming the person as its lead)."""
    found = item.contacts
    if found is None or found.lab_status not in (LAB_FROM_SEARCH, LAB_FROM_RESEARCH):
        return False
    crawl = item.lab_crawl
    confirmed = (
        found.lab_status == LAB_FROM_RESEARCH
        and found.lab_url is not None
        and crawl is not None
        and crawl.lab_check == "verified"
        and canonical_url(crawl.lab_url) == canonical_url(found.lab_url)
    )
    return not confirmed


def lab_url(item: Opportunity) -> str | None:
    """The person's lab link for the page: one printed on their own pages (or researched and
    verified by a crawl), else the AI profile's, else one found only by web search or
    unverified research (its ``link_status`` then says so)."""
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
    taken from a different link would name someone else's lab)."""
    found = item.contacts
    if found is None or not found.lab_url or found.lab_url != lab_url(item):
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


def _evidence_weight(entry: dict[str, Any]) -> tuple[int, int, int]:
    """How concrete a rating's evidence is: a real fit before an "insufficient" answer, then
    signals backed by a quote, then words of why."""
    signals = entry.get("signals")
    backed = (
        sum(1 for s in signals.values() if isinstance(s, dict) and _text(s.get("evidence")))
        if isinstance(signals, dict)
        else 0
    )
    scored = 1 if isinstance(entry.get("fit"), int) else 0
    return scored, backed, _text(entry.get("why")) + _text(entry.get("ai_evidence"))


def _rating_weight(entry: dict[str, Any]) -> tuple[int, int]:
    return 0, _text(entry.get("why"))


def best_copy(
    item: dict[str, Any],
    table: dict[str, dict[str, Any]],
    weight: Callable[[dict[str, Any]], tuple[int, ...]],
) -> dict[str, Any] | None:
    """The entry in ``table`` for the item: of the entries under its own id, its merged ids
    (duplicate records folded into it, ``people_dedupe``) and former ids, the best-evidenced
    by ``weight`` (its own id wins ties), so a merge never shows a thinner copy's rating."""
    ids = [item["id"], *(item.get("merged_ids") or ()), *(item.get("former_ids") or ())]
    found = [table[i] for i in ids if isinstance(i, str) and i in table]
    return max(found, key=weight) if found else None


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
) -> dict[str, Any]:
    """Every program carries its ``kind`` (``{verb, noun}``, ``atelier.kind``) and
    ``date_role``; with ``reach`` (the imported rows and the config, ``atelier.reach``) a
    program with something to say also carries ``reach``, and rows that join nothing are
    warnings. ``evidence``: ``{item id: {fit, why, signals}}`` (``export_evidence``); every item carries
    ``evidence`` (that object, or null). ``ratings``: ``{item id: {score, why}}`` (``atelier.me.ratings.export_ratings``); every
    item carries ``rating`` (that object, or null when unrated). ``health``: feed-health items (e.g. pages waiting for `atelier unblock`), shown on the
    Coverage tab apart from failures and warnings and never counted as issues. ``fit``: the
    You page's interests and exclusions (``atelier.fit.config_json``), left out when None.
    ``orphans``: what the Status page can say about saved records that match no item
    (``atelier.orphans.orphan_notes``), left out when empty."""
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
    for item in payload["items"]:
        item["rating"] = best_copy(item, ratings or {}, _rating_weight)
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
    add_tiebreak(payload["items"])
    add_status_tiebreak(payload["items"])
    add_lab_fit(payload["items"])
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
    )
    _atomic_write(
        out_dir / "data.json",
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=True) + "\n",
    )
    _atomic_write(out_dir / "data.js", data_js(payload))
    return out_dir / "index.html"
