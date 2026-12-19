"""Measure the contacts step and the researchers-only split on real data.

Reads the items of a main checkout's ``data/state.json`` (read only), runs the contacts step
(profile pages, lab hop, search fallback, OpenAlex recent works) with the real polite fetcher,
writes the cache to ``--out`` (default: this worktree's ``data/contacts.json``) and prints the
before/after coverage of core faculty plus samples. Nothing in the main checkout is written.

    uv run python scripts/measure_researchers.py --main ../research-atelier [--budget 2000]
"""

import argparse
import json
import random
import sys
from datetime import date
from pathlib import Path

from atelier.collectors.fetch import Fetcher, make_client
from atelier.collectors.openalex import load_api_key
from atelier.collectors.openalex import make_client as openalex_client
from atelier.enrich.contacts import load_contacts, read_contacts, save_contacts
from atelier.faculty_check import tracked_ids
from atelier.models import LAB_FROM_SEARCH, Opportunity, OppType
from atelier.profile import Researchers
from atelier.researchers import lookup_works, mark_research, researchers_only
from atelier.site import lab_url
from atelier.state import load_state


def _email(item: Opportunity) -> str | None:
    profile = item.profile.email if item.profile is not None else None
    found = item.contacts.email if item.contacts is not None else None
    return item.contact_email or profile or found


def _counts(items: list[Opportunity]) -> dict[str, int]:
    labs = [lab_url(i) for i in items]
    search = sum(
        1
        for i in items
        if i.contacts is not None
        and i.contacts.lab_status == LAB_FROM_SEARCH
        and lab_url(i) == i.contacts.lab_url
    )
    return {
        "people": len(items),
        "email": sum(1 for i in items if _email(i)),
        "lab": sum(1 for lab in labs if lab),
        "lab_from_search": search,
        "page": sum(1 for i in items if i.contact_url),
        "page_read": sum(1 for i in items if i.contacts is not None and i.contacts.page_read),
    }


def _by_unit(items: list[Opportunity], unit: str) -> dict[str, int]:
    return _counts([i for i in items if any(d.startswith(unit) for d in i.departments)])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", type=Path, required=True, help="main checkout (read only)")
    parser.add_argument("--out", type=Path, default=Path("data/contacts.json"))
    parser.add_argument("--budget", type=int, default=2000)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--no-search", action="store_true")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    today = date.today()
    warnings: list[str] = []
    state = load_state(args.main / "data" / "state.json", today=today, warnings=warnings)
    people = [i for i in state if i.type is OppType.LAB and i.faculty_status == "core"]
    config = Researchers(budget=args.budget, search=not args.no_search)
    before = _counts(people)
    units = ("Medicine", "Neuroscience Institute")
    before_units = {u: _by_unit(people, u) for u in units}

    cache = load_contacts(args.out, today=today, warnings=warnings)
    fetcher = Fetcher(make_client(), args.delay)
    # Saved every 25 pages and every 50 OpenAlex lookups: an interrupted run loses little,
    # and a re-run skips what is already fresh in the cache.
    found, cache, blocked = read_contacts(
        fetcher,
        people,
        cache,
        today,
        config=config,
        warnings=warnings,
        checkpoint=lambda partial: save_contacts(args.out, partial),
    )
    save_contacts(args.out, cache)
    key = load_api_key(args.main / "local" / "openalex_key", warnings=warnings)
    with openalex_client(key) as client:
        for start in range(0, len(found), 50):
            chunk = found[start : start + 50]
            cache = lookup_works(client, chunk, cache, config, today, warnings=warnings)
            save_contacts(args.out, cache)
    marked = mark_research(found, cache, config, today)
    tracked = tracked_ids(args.main / "local" / "tracking.json", warnings)
    kept, moved = researchers_only(marked, tracked, config, warnings)

    after = _counts(marked)
    active = {str(v): sum(1 for i in marked if i.research_active is v) for v in (True, False, None)}
    rng = random.Random(args.seed)
    gained = [
        i
        for i, old in zip(marked, people, strict=True)
        if (_email(i) and not _email(old)) or (lab_url(i) and not lab_url(old))
    ]
    samples = [
        {
            "name": i.contact_name or i.title,
            "page": i.contact_url,
            "email": _email(i),
            "lab": lab_url(i),
            "lab_status": i.contacts.lab_status if i.contacts else None,
            "research_active": i.research_active,
            "evidence": list(i.research_evidence),
        }
        for i in rng.sample(gained, min(5, len(gained)))
    ]
    moved_samples = [
        {
            "name": i.contact_name or i.title,
            "page": i.contact_url,
            "title": i.contacts.title if i.contacts else None,
        }
        for i in rng.sample(moved, min(5, len(moved)))
    ]
    report = {
        "date": today.isoformat(),
        "before": before,
        "after": after,
        "before_units": before_units,
        "after_units": {u: _by_unit(marked, u) for u in units},
        "research_active": active,
        "moved_non_research": len(moved),
        "kept": len([i for i in kept if i.type is OppType.LAB]),
        "blocked_pages": blocked,
        "warnings": warnings,
        "samples": samples,
        "moved_samples": moved_samples,
        "unread": [
            i.contact_url
            for i in marked
            if i.contact_url and (i.contacts is None or not i.contacts.page_read)
        ],
    }
    json.dump(report, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
