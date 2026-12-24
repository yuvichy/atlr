"""Vetted "What's relevant for you" digest through the local AI step.

For each profiled professor the precomputed connections, grants and awards become a list of
candidates, each with a short id ("s1" similar professor, "c1" co-author, "t1" talk, "f1"
funding route, "g1" grant, "a1" award), a text and an https URL we already hold. One runner call
per ``batch_size`` people (the Task 10b rules: the sandboxed runner, a nonce-delimited untrusted
block, person ids per batch, at most ``MAX_ITEMS`` answer objects) asks the model to pick at most
``MAX_DIGEST_ITEMS`` candidates per person and write one short line for each. The answer is data
only:

* an item counts only if its candidate id is one of that person's candidates; a URL, when
  given, must be that candidate's URL. Anything else is dropped (counted in one warning). The
  stored URL is always the candidate's own, so the model can never introduce a link.
* text has e-mail addresses and Cc/Cf characters removed and is capped at
  ``MAX_DIGEST_TEXT`` characters (the candidate's text is used when it is empty).

The digest is cached on the person's ``LabProfile`` (``digest``, ``digest_key`` = a stable hash
of the candidate list, ``digest_checked``). It is recomputed when the candidates change or it is
``max_age_days`` old (the profile max-age); people with no candidates get an empty digest
without a call. Only profiled people are digested (one warning counts the others); at most
``budget`` people per run, highest fit first. Prompts carry person ids, names, candidates and the
interest topics only.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from atelier.collectors.discovery import (
    MAX_ITEMS,
    Runner,
    RunnerError,
    _parse_json_list,
    _remove_emails,
    _untrusted_block,
)
from atelier.collectors.profiles import ProfileCache, _display, _url
from atelier.models import (
    DigestItem,
    Enrichment,
    LabProfile,
    Opportunity,
    OppType,
    canonical_url,
)
from atelier.profile import Profile

LABEL = "ai-digest"
MAX_DIGEST_ITEMS = 4
MAX_DIGEST_TEXT = 160
MAX_CANDIDATES = 30
MAX_CANDIDATE_TEXT = 200


@dataclass(frozen=True)
class Candidate:
    id: str
    kind: str
    text: str
    url: str


def _link(item: Opportunity) -> str | None:
    for url in (item.contact_url, *item.source_urls):
        if _url(url) is not None:
            return url
    return None


def _label(item: Opportunity) -> str:
    when = f" ({item.deadline.isoformat()})" if item.deadline else ""
    return f"{item.title}{when}"


def candidates(item: Opportunity, by_id: Mapping[str, Opportunity]) -> tuple[Candidate, ...]:
    """The person's candidates in a fixed order (similar, co-authors, talks, funding routes,
    grants, awards), each with an https URL; ids or URLs we cannot resolve are skipped."""
    extras = item.extras or Enrichment()
    raw: list[tuple[str, str, str, str | None]] = []
    for prefix, kind, ids in (
        ("s", "similar professor", extras.similar),
        ("c", "co-author", extras.collaborators),
        ("t", "talk", extras.talks),
        ("f", "funding route", extras.funding_routes),
    ):
        for other in ids:
            if other in by_id:
                raw.append((prefix, kind, _label(by_id[other]), _link(by_id[other])))
    raw += [("g", "grant", f"{g.source}: {g.title}", g.url) for g in extras.grants]
    raw += [("a", "award", q.text, q.url) for q in extras.awards]
    out: list[Candidate] = []
    numbers: dict[str, int] = {}
    for prefix, kind, text, url in raw:
        shown = _display(_remove_emails(text), MAX_CANDIDATE_TEXT)
        if url is None or _url(url) is None or shown is None:
            continue
        numbers[prefix] = numbers.get(prefix, 0) + 1
        out.append(Candidate(f"{prefix}{numbers[prefix]}", kind, shown, url))
    return tuple(out[:MAX_CANDIDATES])


def _interests(profile: Profile | None) -> list[str]:
    """Interest topics only: include fields and OpenAlex topics."""
    if profile is None:
        return []
    return list(dict.fromkeys(profile.include_fields + profile.openalex_topics))


def candidate_key(cands: Sequence[Candidate]) -> str:
    """Stable hash of the candidate list (ids, kinds, texts and URLs, in order)."""
    body = json.dumps([[c.id, c.kind, c.text, c.url] for c in cands], ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


SCHEMA = """Return ONLY a JSON array, with no prose before or after it: one object per person,
with exactly these keys:
  "person_id": the person's person_id, copied exactly from the data block
  "items": at most 4 objects {"candidate": a candidate id from that person's list,
           "url": that candidate's url, copied exactly, "text": one plain sentence of at most
           160 characters saying why it matters to the student}
Pick only candidates that are relevant to the student's interests; [] if none are. Never
invent a candidate, a URL or a fact that is not in the candidate's text."""


def _prompt(
    batch: Sequence[tuple[Opportunity, tuple[Candidate, ...]]], interests: list[str]
) -> str:
    wanted = ""
    if interests:
        wanted = "The student's research interests:\n" + "\n".join(f"- {t}" for t in interests)
        wanted += "\n\n"
    people = [
        {
            "person_id": item.id,
            "name": _remove_emails(item.contact_name or item.title),
            "candidates": [
                {"id": c.id, "kind": c.kind, "text": c.text, "url": c.url} for c in cands
            ],
        }
        for item, cands in batch
    ]
    data = json.dumps(people, indent=1, ensure_ascii=False)
    return (
        "You help a first-year University of Chicago undergraduate decide which professors' "
        "labs to approach. For each person in the data block below, choose from their "
        "candidates only the items that matter most for the student, and say why in one short "
        "sentence. Do not search the web.\n\n"
        f"{wanted}{SCHEMA}\n\n{_untrusted_block(data)}"
    )


@dataclass
class _Counts:
    dropped_items: int = 0
    truncated_people: int = 0


def _items(value: object, cands: tuple[Candidate, ...], counts: _Counts) -> tuple[DigestItem, ...]:
    by_id = {c.id: c for c in cands}
    entries = value if isinstance(value, list) else []
    out: list[DigestItem] = []
    used: set[str] = set()
    for entry in entries:
        obj: dict[str, Any] = entry if isinstance(entry, dict) else {}
        cid = obj.get("candidate")
        cand = by_id.get(cid) if isinstance(cid, str) else None
        url = obj.get("url")
        if (
            cand is None
            or cand.id in used
            or (
                url is not None
                and (_url(url) is None or canonical_url(url) != canonical_url(cand.url))
            )
        ):
            counts.dropped_items += 1
            continue
        used.add(cand.id)
        text = _display(_remove_emails(str(obj.get("text") or "")), MAX_DIGEST_TEXT)
        out.append(DigestItem(text or cand.text[:MAX_DIGEST_TEXT], cand.url))
    if len(out) > MAX_DIGEST_ITEMS:
        counts.truncated_people += 1
    return tuple(out[:MAX_DIGEST_ITEMS])


def _digest_batch(
    runner: Runner,
    batch: Sequence[tuple[Opportunity, tuple[Candidate, ...]]],
    number: int,
    interests: list[str],
    warnings: list[str],
) -> dict[str, tuple[DigestItem, ...]]:
    label = f"{LABEL} batch {number}"
    try:
        output = runner(_prompt(batch, interests), step="relevance digest")
    except RunnerError as exc:
        warnings.append(f"{label}: AI digest failed: {exc}; {len(batch)} people left without one")
        return {}
    entries = _parse_json_list(output)
    if entries is None:
        warnings.append(
            f"{label}: AI output was not a JSON list; {len(batch)} people left without one"
        )
        return {}
    if len(entries) > MAX_ITEMS:
        warnings.append(f"{label}: AI returned {len(entries)} objects; truncated to {MAX_ITEMS}")
        entries = entries[:MAX_ITEMS]
    requested = {item.id: cands for item, cands in batch}
    found: dict[str, tuple[DigestItem, ...]] = {}
    counts = _Counts()
    bad = 0
    for entry in entries:
        obj: dict[str, Any] = entry if isinstance(entry, dict) else {}
        key = obj.get("person_id")
        if (
            not isinstance(key, str)
            or key not in requested
            or key in found
            or not isinstance(obj.get("items"), list)
        ):
            bad += 1
            continue
        found[key] = _items(obj["items"], requested[key], counts)
    if bad:
        warnings.append(
            f"{label}: {bad} AI objects with an unknown, repeated or malformed id dropped"
        )
    if counts.dropped_items:
        warnings.append(
            f"{label}: {counts.dropped_items} digest items dropped (candidate id or URL not "
            "among the candidates, or repeated)"
        )
    if counts.truncated_people:
        warnings.append(
            f"{label}: {counts.truncated_people} people had more than {MAX_DIGEST_ITEMS} items; "
            "truncated"
        )
    missing = len(batch) - len(found)
    if missing:
        warnings.append(f"{label}: {missing} of {len(batch)} people missing from AI output")
    return found


def _fresh(profile: LabProfile, key: str, today: date, max_age_days: int) -> bool:
    checked = profile.digest_checked
    return (
        profile.digest_key == key
        and checked is not None
        and checked <= today
        and (today - checked).days < max_age_days
    )


def digest_people(
    runner: Runner,
    items: list[Opportunity],
    cache: ProfileCache,
    today: date,
    *,
    profile: Profile | None = None,
    budget: int = 60,
    max_age_days: int = 60,
    batch_size: int = 3,
    warnings: list[str],
) -> tuple[list[Opportunity], ProfileCache]:
    """Attach the vetted digest to profiled LAB items; return the items (same order) and the
    updated profile cache. Call after connections, grants and profiles are attached. A digest
    is attached only when its ``digest_key`` matches the current candidates."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    cache = dict(cache)
    by_id = {i.id: i for i in items}
    labs = {i.id: i for i in items if i.type is OppType.LAB}
    cands = {pid: candidates(item, by_id) for pid, item in labs.items()}
    keys = {pid: candidate_key(c) for pid, c in cands.items()}
    unprofiled = sum(1 for pid in labs if pid not in cache)
    if unprofiled:
        warnings.append(f"{LABEL}: {unprofiled} people have no profile yet, so no digest")
    due: list[Opportunity] = []
    for pid, item in labs.items():
        cached = cache.get(pid)
        if cached is None or _fresh(cached, keys[pid], today, max_age_days):
            continue
        if not cands[pid]:
            cache[pid] = replace(cached, digest=(), digest_key=keys[pid], digest_checked=today)
        else:
            due.append(item)
    due.sort(key=lambda i: (-i.score, i.id))
    chosen = due[: max(budget, 0)]
    if len(due) > len(chosen):
        warnings.append(f"{LABEL}: {len(due) - len(chosen)} people not yet digested (budget)")
    interests = _interests(profile)
    for start in range(0, len(chosen), batch_size):
        batch = [(i, cands[i.id]) for i in chosen[start : start + batch_size]]
        found = _digest_batch(runner, batch, start // batch_size + 1, interests, warnings)
        for pid, digest in found.items():
            cache[pid] = replace(
                cache[pid], digest=digest, digest_key=keys[pid], digest_checked=today
            )
    out: list[Opportunity] = []
    for item in items:
        cached = cache.get(item.id)
        if item.id not in labs or cached is None or cached.digest_key != keys[item.id]:
            out.append(item)
            continue
        extras = replace(item.extras or Enrichment(), digest=cached.digest)
        out.append(replace(item, profile=cached, extras=extras))
    return out, cache
