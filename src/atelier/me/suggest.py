"""``atelier me suggest``: what the user's materials say about what they are drawn to, as a
short profile and reviewable edits to ``fit.toml`` (interests to add or remove, exclusions to
add). One ``claude`` call (tools disabled) on the extracted text, with email addresses, phone
numbers and URLs removed first. Every suggestion must carry a ``quote`` that really appears in
a material (whitespace and case aside); a suggestion without one is dropped, so the model
cannot invent a taste. Nothing is applied here: the user approves items one by one."""

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any

from atelier.collectors.discovery import Runner, RunnerError, _untrusted_block
from atelier.fit import FitConfig
from atelier.me.files import VERSION, read_json, write_json
from atelier.me.fitedit import ACTIONS, GROUP, TERM
from atelier.me.text import parse_object, redact, squash

MAX_FILE_CHARS = 15_000
MAX_TOTAL_CHARS = 45_000
MAX_ITEMS = 10
KINDS = ("area", "extension")
MAX_PROFILE, MAX_REASON, MAX_QUOTE = 600, 200, 160

ITEM_SCHEMA = f"""{{"action": "add_interest" | "remove_interest" | "add_exclusion",
   "kind": "<for add_interest only: "area" (a research area the materials show) or "extension" (an adjacent area they have not worked in but would likely enjoy)>",
   "term": "<a short topic phrase a researcher's page would use, lower case, at most 60 characters>",
   "group": "<for add_interest: the research area's name, e.g. "Science of science", or the name of an existing interest to add it to>",
   "reason": "<one sentence, at most {MAX_REASON} characters; for an extension, say what it extends>",
   "quote": "<a verbatim stretch of the materials (at most {MAX_QUOTE} characters) that supports it>"}}"""

SCHEMA = f"""Return ONLY one JSON object, with no prose before or after it:
{{"profile": "<what this person is drawn to, in the third person, at most {MAX_PROFILE} characters>",
 "items": [{ITEM_SCHEMA}]}}"""

RULES = f"""You read a student's own materials (a resume, writing they like) and say what they are
drawn to, so a table of University of Chicago researchers and programs can be sorted for them.
The student wants a list of RESEARCH AREAS a student would join a lab in, not a copy of their
resume. Do not copy skills, tools or project names from the materials verbatim ("particle
filters", "computational fluid dynamics"): name the field they belong to ("state estimation and
robot learning", "computational design"). Examples of the grain wanted: science of science /
metascience, LLM agents and multi-agent systems, state estimation and robot learning,
computational design, generative art and creative AI.
- add_interest, kind "area": a research area the materials show real interest or experience in.
  Use the phrase a researcher's page would use as the term, and the area's name as the group.
- add_interest, kind "extension": an adjacent area the student has NOT worked in but that
  extends what they have (a neighbouring field, the same method on a new problem). Be generous
  about breadth: capture everything they might enjoy, not only what they already did. An
  extension is clearly labelled as one and still needs a quote from the materials that it
  grows out of; say in the reason what it extends.
- remove_interest: a term in the interests below that the materials contradict or never support.
- add_exclusion: a topic the materials say they want to avoid.
- Skip anything already covered by the interests or exclusions below: they are already in the
  fit file, so do not suggest them again, or close variants of them.
- Every item needs a verbatim quote from the materials. If you cannot quote it, leave it out.
- At most {MAX_ITEMS} items in all; areas first, then extensions; no padding. Do not search the
  web. Do not suggest anything about people, only topics."""

Suggestions = dict[str, Any]


class SuggestError(ValueError):
    """The suggestion step failed; the message says why, in words for the page."""


def build_prompt(materials: list[tuple[dict[str, Any], str]], fit: FitConfig) -> str:
    parts: list[str] = []
    room = MAX_TOTAL_CHARS
    for entry, text in materials:
        body = redact(text)[: min(MAX_FILE_CHARS, room)]
        room -= len(body)
        parts.append(f"=== [{entry['kind']}] {entry['name']} ===\n{body}")
    interests = "\n".join(f"- {i.label}: {', '.join(i.terms)}" for i in fit.interests)
    return (
        f"{RULES}\n\nCurrent interests (label: terms):\n{interests or '(none)'}\n\n"
        f"Current exclusions: {', '.join(fit.exclusions) or '(none)'}\n\n{SCHEMA}\n\n"
        f"{_untrusted_block(chr(10).join(parts))}"
    )


def _short(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    out = redact(squash(value))[:limit].rstrip()
    return out or None


def _item_id(action: str, term: str) -> str:
    return hashlib.sha256(f"{action}\0{term}".encode()).hexdigest()[:10]


def _known(fit: FitConfig) -> tuple[set[str], set[str]]:
    return {t for i in fit.interests for t in i.terms}, set(fit.exclusions)


def _item(raw: object, sources: list[tuple[str, str]], fit: FitConfig) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("action") not in ACTIONS:
        return None
    action = str(raw["action"])
    term = raw.get("term")
    quote = _short(raw.get("quote"), MAX_QUOTE)
    reason = _short(raw.get("reason"), MAX_REASON)
    if not isinstance(term, str) or quote is None or reason is None:
        return None
    term = term.strip().lower()
    if not TERM.fullmatch(term):
        return None
    interests, exclusions = _known(fit)
    present = {
        "add_interest": term in interests,
        "add_exclusion": term in exclusions,
        "remove_interest": term not in interests,
    }[action]
    needle = quote.casefold()
    source = next((name for name, text in sources if needle in text), None)
    if present or source is None:
        return None
    out: dict[str, Any] = {
        "id": _item_id(action, term),
        "action": action,
        "term": term,
        "reason": reason,
        "quote": quote,
        "source": source,
        "status": "pending",
    }
    if action == "add_interest":
        out["kind"] = raw["kind"] if raw.get("kind") in KINDS else "area"
        group = raw.get("group")
        if isinstance(group, str) and GROUP.fullmatch(group.strip()):
            out["group"] = group.strip()
    return out


def parse_suggestions(
    output: str,
    materials: list[tuple[dict[str, Any], str]],
    fit: FitConfig,
) -> tuple[str, list[dict[str, Any]]]:
    """``(profile, items)`` from the model's text; raises SuggestError when it has no usable
    profile or no JSON object."""
    found = parse_object(output, ("profile", "items"))
    if found is None:
        raise SuggestError("the answer was not the JSON that was asked for")
    profile = _short(found.get("profile"), MAX_PROFILE)
    if profile is None:
        raise SuggestError("the answer had no profile")
    raw_items = found.get("items")
    if not isinstance(raw_items, list):
        raise SuggestError("the answer had no list of items")
    sources = [(entry["name"], squash(redact(text)).casefold()) for entry, text in materials]
    items: dict[str, dict[str, Any]] = {}
    for raw in raw_items:
        item = _item(raw, sources, fit)
        if item is not None and item["id"] not in items and len(items) < MAX_ITEMS:
            items[item["id"]] = item
    return profile, list(items.values())


def carry_dismissed(items: list[dict[str, Any]], previous: Suggestions | None) -> None:
    """Mark each of ``items`` dismissed that ``previous`` has dismissed."""
    dismissed = {
        i["id"]
        for i in (previous or {}).get("items", [])
        if isinstance(i, dict) and i.get("status") == "dismissed"
    }
    for item in items:
        if item["id"] in dismissed:
            item["status"] = "dismissed"


def suggest(
    materials: list[tuple[dict[str, Any], str]],
    fit: FitConfig,
    runner: Runner,
    *,
    model: str,
    now: datetime,
    previous: Suggestions | None = None,
) -> Suggestions:
    """The suggestions file content for ``materials`` (name/kind entries with their text).
    Items the user dismissed earlier keep that status when the model offers them again."""
    if not materials:
        raise SuggestError("Upload a resume or a writing sample first")
    try:
        output = runner(build_prompt(materials, fit), step="interests from materials")
    except RunnerError as exc:
        raise SuggestError(f"the AI step failed: {exc}") from None
    profile, items = parse_suggestions(output, materials, fit)
    carry_dismissed(items, previous)
    return {
        "version": VERSION,
        "created": now.isoformat(),
        "model": model,
        "profile": profile,
        "profile_approved": False,
        "items": items,
    }


def load_suggestions(path: Path) -> Suggestions | None:
    return read_json(path)


def save_suggestions(path: Path, data: Suggestions) -> None:
    write_json(path, data)
