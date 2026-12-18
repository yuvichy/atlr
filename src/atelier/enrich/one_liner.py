"""One line per professor saying WHAT they work on, for the site's table, through the AI step.

The site's People table has one flexible column, "what they work on". The profile summary is
2-3 sentences and usually starts with the person or the lab ("The Redacted Lab studies…"), so a
truncated summary wastes the column on a name the row already shows. This step asks the model
to rewrite each summary as one short line, e.g. "Quantum sensing with nanoscale diamond
defects". The answer is data only and is checked before anything is kept (``check_one_liner``):

* Cc/Cf characters are removed, whitespace collapsed and a final full stop dropped;
* at most ``MAX_ONE_LINER`` characters and at least two words;
* it must not name the person and must not open with a role or a pronoun ("Professor…",
  "Dr.…", "He…"): the row already says who it is. A part of the name (a whole word, any case)
  is refused when it opens the line, is capitalised, is possessive ("Redacted's") or stands
  next to another part of the name or a word like "lab" or "group"; written in lowercase
  inside the line it is an ordinary word ("magnetic field imaging" for Professor Field).

A refused line is stored as None with its key (so it is not asked again until the summary
changes); the site then falls back to its own heuristic over the summary.

The line is cached on the person's ``LabProfile`` (``one_liner``, ``one_liner_key`` = a hash of
the name, the summary and ``RULES_VERSION``): it is regenerated only when the summary (or the
name) changes, or once when the rules above change (bump ``RULES_VERSION`` then). One runner
call per ``batch_size`` people (the Task 10b rules: the sandboxed runner, a nonce-delimited
untrusted block, person ids per batch, at most ``MAX_ITEMS`` answer objects); at most ``budget``
people per run, highest fit first; one failed batch is a warning and the others go on, until
the runner says it is unavailable (``available`` false on ``pipeline.GuardedRunner``, as after
a usage limit): then no further batch is sent and one warning counts the rest. Prompts
carry person ids, names, summaries and topic tags only (no URLs, no personal detail of the
student).
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from atelier.collectors.discovery import (
    MAX_ITEMS,
    Runner,
    RunnerError,
    _parse_json_list,
    _remove_emails,
    _untrusted_block,
)
from atelier.collectors.profiles import ProfileCache, _display
from atelier.models import LabProfile, Opportunity, OppType

LABEL = "ai-one-liners"
MAX_ONE_LINER = 80
# Covers the first run's backlog (about 550 profiled people, 28 batches); later runs ask only
# for new or changed summaries, so the cap rarely binds.
DEFAULT_BUDGET = 600
DEFAULT_BATCH = 20
RULES_VERSION = 2  # bump when check_one_liner or the prompt changes: every line is re-asked
_NAME_CONTEXT = frozenset(
    {"s", "lab", "labs", "laboratory", "group", "team", "center", "centre", "et"}
)
_ROLE = re.compile(
    r"^(?:professor|prof\b|dr\b|assistant\b|associate\b|lecturer|instructor|researcher|"
    r"scientist|postdoc|fellow\b|chair\b|director\b|he\b|she\b|they\b|his\b|her\b|their\b)",
    re.IGNORECASE,
)


def _name_parts(item: Opportunity) -> list[str]:
    name = item.contact_name or item.title
    return [w.casefold() for w in re.findall(r"[^\W\d_]{2,}", name)]


def check_one_liner(value: object, item: Opportunity) -> str | None:
    """The tidied line when it is usable for ``item`` (see the module rules), else None."""
    if not isinstance(value, str):
        return None
    text = _display(value, MAX_ONE_LINER * 4)
    if text is None:
        return None
    text = text.rstrip(". ").strip()
    if len(text) > MAX_ONE_LINER or len(text.split()) < 2 or _ROLE.match(text):
        return None
    if _names_the_person(text, set(_name_parts(item))):
        return None
    return text


def _names_the_person(text: str, parts: set[str]) -> bool:
    """True when a part of the name is used as a name (see the module rules)."""
    words = re.findall(r"[^\W\d_]+", text)
    folded = [w.casefold() for w in words]
    for i, word in enumerate(words):
        if folded[i] not in parts:
            continue
        near = folded[max(i - 1, 0) : i] + folded[i + 1 : i + 2]
        if i == 0 or word[0].isupper() or any(n in parts or n in _NAME_CONTEXT for n in near):
            return True
    return False


def one_liner_key(item: Opportunity, profile: LabProfile) -> str:
    """Stable hash of what the line is written from (the person's name and summary) and of
    the rules it is checked by."""
    body = json.dumps(
        [item.contact_name or item.title, profile.summary, RULES_VERSION], ensure_ascii=False
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


SCHEMA = f"""Return ONLY a JSON array, with no prose before or after it: one object per person,
with exactly these keys:
  "id": the person's id, copied exactly from the data block
  "one_liner": at most {MAX_ONE_LINER} characters saying WHAT the person works on, as a noun
               phrase or a short clause, e.g. "Quantum sensing with nanoscale diamond defects".
               Never include their name, the lab's name, a pronoun or a role ("Professor",
               "Dr."). No full stop at the end. Use only facts in the summary."""


def _prompt(batch: Sequence[tuple[Opportunity, LabProfile]]) -> str:
    people = [
        {
            "id": item.id,
            "name": _remove_emails(item.contact_name or item.title),
            "summary": _remove_emails(profile.summary or ""),
            "topics": list(profile.tags),
        }
        for item, profile in batch
    ]
    data = json.dumps(people, indent=1, ensure_ascii=False)
    return (
        "You write one-line research descriptions of University of Chicago professors for a "
        "table a first-year student scans. For each person in the data block below, rewrite "
        "the summary as one short line. Do not search the web.\n\n"
        f"{SCHEMA}\n\n{_untrusted_block(data)}"
    )


def _batch(
    runner: Runner,
    batch: Sequence[tuple[Opportunity, LabProfile]],
    number: int,
    warnings: list[str],
) -> dict[str, str | None]:
    """Answers by person id: the checked line, or None when it was refused."""
    label = f"{LABEL} batch {number}"
    try:
        output = runner(_prompt(batch))
    except RunnerError as exc:
        warnings.append(f"{label}: AI one-liners failed: {exc}; {len(batch)} people left out")
        return {}
    entries = _parse_json_list(output)
    if entries is None:
        warnings.append(f"{label}: AI output was not a JSON list; {len(batch)} people left out")
        return {}
    if len(entries) > MAX_ITEMS:
        warnings.append(f"{label}: AI returned {len(entries)} objects; truncated to {MAX_ITEMS}")
        entries = entries[:MAX_ITEMS]
    requested = {item.id: item for item, _ in batch}
    found: dict[str, str | None] = {}
    bad = 0
    for entry in entries:
        obj: dict[str, Any] = entry if isinstance(entry, dict) else {}
        key = obj.get("id")
        if not isinstance(key, str) or key not in requested or key in found:
            bad += 1
            continue
        found[key] = check_one_liner(obj.get("one_liner"), requested[key])
    if bad:
        warnings.append(
            f"{label}: {bad} AI objects with an unknown, repeated or missing id dropped"
        )
    refused = sum(1 for v in found.values() if v is None)
    if refused:
        warnings.append(
            f"{label}: {refused} one-liners refused (too long, a name or a role in them); "
            "the site shows its own line"
        )
    missing = len(batch) - len(found)
    if missing:
        warnings.append(f"{label}: {missing} of {len(batch)} people missing from AI output")
    return found


def write_one_liners(
    runner: Runner,
    items: list[Opportunity],
    cache: ProfileCache,
    *,
    budget: int = DEFAULT_BUDGET,
    batch_size: int = DEFAULT_BATCH,
    warnings: list[str],
) -> tuple[list[Opportunity], ProfileCache]:
    """Write missing or outdated one-liners for profiled LAB items with a summary; return the
    items (same order, each profiled one carrying its updated cached profile) and the cache.
    Call after ``profile_people``; ``budget`` 0 only re-attaches what is cached."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    cache = dict(cache)
    labs = [i for i in items if i.type is OppType.LAB]
    due: list[tuple[Opportunity, LabProfile, str]] = []
    seen: set[str] = set()
    for item in labs:
        cached = cache.get(item.id)
        if cached is None or not cached.summary or item.id in seen:
            continue
        seen.add(item.id)
        key = one_liner_key(item, cached)
        if cached.one_liner_key != key:
            due.append((item, cached, key))
    due.sort(key=lambda d: (-d[0].score, d[0].id))
    chosen = due[: max(budget, 0)]
    if len(due) > len(chosen):
        warnings.append(
            f"{LABEL}: {len(due) - len(chosen)} people not yet given a one-liner (budget)"
        )
    keys = {item.id: key for item, _, key in chosen}
    for start in range(0, len(chosen), batch_size):
        if not getattr(runner, "available", True):
            warnings.append(
                f"{LABEL}: AI unavailable; {len(chosen) - start} more people left out "
                "(no further batches sent)"
            )
            break
        batch = [(i, p) for i, p, _ in chosen[start : start + batch_size]]
        found = _batch(runner, batch, start // batch_size + 1, warnings)
        for pid, line in found.items():
            cache[pid] = replace(cache[pid], one_liner=line, one_liner_key=keys[pid])
    out = [
        replace(i, profile=cache[i.id])
        if i.type is OppType.LAB and i.id in cache and i.profile != cache[i.id]
        else i
        for i in items
    ]
    return out, cache
