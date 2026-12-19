"""Recall check: the old tag-only lens vs the smart-filter blob matcher on a real data.json.

    uv run python scripts/measure_smart_filters.py SITE_DATA_JSON [--ai CACHE_JSON]

Reads the data file only. Without ``--ai`` the built-in fallback synonyms are the expansion;
with ``--ai`` the local ``claude`` runner expands each interest (cached in CACHE_JSON, which
should be a scratch path, not ``local/``). Prints counts per interest and samples of people
the new matcher finds that the old lens did not. Research script: not part of the package.
"""

import argparse
import json
import re
import sys
from functools import partial
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

from atelier.collectors.discovery import default_runner
from atelier.models import OppType
from atelier.search_index import build_blob, match
from atelier.smart_filters import EXPAND_TIMEOUT, SmartFilters, fallback_terms

INTERESTS = ("ai", "neuroscience")


def as_item(d: dict[str, Any]) -> Any:
    """A duck-typed Opportunity with only the fields build_blob reads."""
    p = d.get("profile")
    prof = None
    if p:
        t = p.get("title")
        prof = NS(
            tags=tuple(p.get("tags") or ()),
            one_liner=p.get("one_liner"),
            summary=p.get("summary"),
            own_words=p.get("own_words"),
            title=NS(text=t["text"]) if t else None,
        )
    x = d.get("extras")
    return NS(
        type=OppType(d["type"]),
        title=d["title"],
        profile=prof,
        fields=tuple(d.get("fields") or ()),
        recent_works=tuple(d.get("recent_works") or ()),
        departments=tuple(d.get("departments") or ()),
        extras=NS(title=x.get("title")) if x else None,
    )


def old_areas(d: dict[str, Any]) -> list[str]:
    """areasOf in site/app.js (v7): profile tags when there are any, else fields."""
    p = d.get("profile")
    tags = p["tags"] if p and p.get("tags") else d.get("fields") or []
    return [t.lower() for t in tags if t]


def old_hit(tag: str, topic: str) -> bool:
    """topicHits in site/app.js (v7)."""
    if tag == topic:
        return True
    return re.search(r"(^|[^a-z0-9])" + re.escape(topic) + r"(s|es)?($|[^a-z0-9])", tag) is not None


def old_lens(d: dict[str, Any], topics: list[str]) -> bool:
    return any(old_hit(tag, t) for t in topics for tag in old_areas(d))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("data", type=Path)
    ap.add_argument("--ai", type=Path, help="expand with the claude runner, caching here")
    args = ap.parse_args()
    data = json.loads(args.data.read_text(encoding="utf-8"))
    people = [i for i in data["items"] if i["type"] == "lab"]
    blobs = {i["id"]: build_blob(as_item(i)) for i in people}
    smart = None
    if args.ai is not None:
        runner = partial(default_runner, executable="claude", timeout=EXPAND_TIMEOUT, tools=())
        smart = SmartFilters(args.ai, runner)
    out: dict[str, Any] = {"people": len(people)}
    for interest in INTERESTS:
        if smart is not None:
            got = smart.expand(interest)
            terms, source = got.terms, got.source
        else:
            terms, source = fallback_terms(interest), "fallback"
        old = {i["id"] for i in people if old_lens(i, [interest])}
        old_expanded = {i["id"] for i in people if old_lens(i, terms)}
        blob_literal = {i["id"] for i in people if match([interest], blobs[i["id"]])}
        new = {i["id"] for i in people if match(terms, blobs[i["id"]])}
        gained = [i for i in people if i["id"] in new - old]
        samples = []
        for i in gained[:: max(1, len(gained) // 10)][:10]:
            hits = match(terms, blobs[i["id"]])
            why = "; ".join(f"{h['term']}: {', '.join(h['where'])}" for h in hits[:3])
            samples.append(f"{i['title']} ({', '.join(i['departments'][:1])}) - {why}")
        out[interest] = {
            "source": source,
            "terms": terms,
            "old_tag_lens_literal": len(old),
            "old_tag_lens_expanded_terms": len(old_expanded),
            "blob_literal": len(blob_literal),
            "blob_expanded": len(new),
            "lost_vs_old": len(old - new),
            "newly_found": len(new - old),
            "samples": samples,
        }
    json.dump(out, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
