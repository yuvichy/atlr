"""Your corrections: the rating you set on a row (``mine`` in the tracking state, 0 to 3, with an
optional short reason) beats the AI's at once in the page. Here they also teach the next run:

* ``examples_block``: the newest corrections as examples for the rating prompt ("the student
  rated X 3 because ..."), so the model learns what you mean;
* ``build_correction_prompt`` / ``parse_correction_items``: one call that reads the corrections
  and proposes edits to the interests and exclusions, as *pending* suggestions the user must
  approve. A suggestion needs a quote from the corrections or the rated item's own words, like
  every suggestion; nothing is ever applied here.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from atelier.collectors.discovery import _untrusted_block
from atelier.fit import FitConfig
from atelier.me.rate import Person
from atelier.me.suggest import ITEM_SCHEMA, MAX_ITEMS, SuggestError, _item
from atelier.me.text import parse_object, redact, squash

CORRECTIONS_SOURCE = "your corrections"
MAX_EXAMPLES = 20
MAX_REASON = 200
MAX_NAME = 80

Line = tuple["Correction", Person, int | None]


@dataclass(frozen=True)
class Correction:
    id: str
    score: int
    why: str
    at: str


def read_corrections(path: Path) -> list[Correction]:
    """The corrections in the tracking file at ``path``, newest first; anything unreadable or
    out of range is skipped (the page and the server validate the same fields)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = raw.get("items") if isinstance(raw, dict) else None
    out: list[Correction] = []
    for pid, rec in items.items() if isinstance(items, dict) else []:
        if not isinstance(rec, dict):
            continue
        score, why, at = rec.get("mine"), rec.get("mine_why", ""), rec.get("mine_at", "")
        if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 3:
            continue
        if not isinstance(why, str) or not isinstance(at, str):
            continue
        out.append(Correction(str(pid), score, squash(redact(why))[:MAX_REASON], at))
    return sorted(out, key=lambda c: (c.at, c.id), reverse=True)


def _name(person: Person) -> str:
    data = person.data
    return squash(redact(str(data.get("name") or data.get("title") or "")))[:MAX_NAME]


def _line(c: Correction, person: Person, ai: int | None) -> str:
    said = f" (the AI said {ai})" if ai is not None else ""
    topics = person.data.get("topics") or person.data.get("fields") or []
    about = f" [{squash(redact(', '.join(map(str, topics))))[: MAX_NAME * 2]}]" if topics else ""
    why = f'because "{squash(redact(c.why))[:MAX_REASON]}"' if c.why else "(no reason given)"
    return f"{json.dumps(_name(person), ensure_ascii=False)}{about}: the student rated {c.score}{said} {why}"


def lines_for(
    corrections: Sequence[Correction],
    people: Mapping[str, Person],
    ai: Mapping[str, Mapping[str, Any]],
) -> list[Line]:
    """The corrections about people we know, newest first, with the AI's score if it has one."""
    out: list[Line] = []
    for c in corrections:
        person = people.get(c.id)
        if person is not None:
            score = ai.get(c.id, {}).get("score")
            out.append((c, person, score if isinstance(score, int) else None))
    return out


def examples_block(
    corrections: Sequence[Correction],
    people: Mapping[str, Person],
    ai: Mapping[str, Mapping[str, Any]],
) -> str:
    """Bullet lines for the rating prompt (at most ``MAX_EXAMPLES``), or ``""``."""
    return "\n".join(
        f"- {_line(c, p, s)}" for c, p, s in lines_for(corrections, people, ai)[:MAX_EXAMPLES]
    )


# -- suggested profile edits ----------------------------------------------------------------

RULES = f"""A student corrected the ratings a program gave their entries (3 strong fit ... 0 not a
fit). Say what the corrections reveal about what they are drawn to or want to avoid, as edits
to the interests and exclusions below, so future ratings and the table order improve.
- add_interest: a research area or topic the corrections favour that is not in the interests
  below (kind "area", or an adjacent "extension"). A topic the student rated high.
- remove_interest: a listed term the corrections contradict.
- add_exclusion: a topic they rated 0 and want to avoid.
- Every item needs a verbatim quote from the correction lines (a reason, or the entry's name or
  topics). If you cannot quote it, leave it out. At most {MAX_ITEMS} items; no padding. Propose
  only what several corrections or one clear reason support."""


def build_correction_prompt(lines: Sequence[Line], fit: FitConfig) -> str:
    interests = "\n".join(f"- {i.label}: {', '.join(i.terms)}" for i in fit.interests)
    body = "\n".join(_line(c, p, s) for c, p, s in lines[: MAX_EXAMPLES * 2])
    return (
        f"{RULES}\n\nCurrent interests (label: terms):\n{interests or '(none)'}\n\n"
        f"Current exclusions: {', '.join(fit.exclusions) or '(none)'}\n\n"
        f'Return ONLY one JSON object: {{"items": [...]}} where each item is\n{ITEM_SCHEMA}\n\n'
        f"{_untrusted_block(body)}"
    )


def parse_correction_items(
    output: str, lines: Sequence[Line], fit: FitConfig
) -> list[dict[str, Any]]:
    """Valid pending items from the model's text; raises SuggestError when it has no list."""
    found = parse_object(output, ("items",))
    if found is None or not isinstance(found.get("items"), list):
        raise SuggestError("the answer was not the JSON that was asked for")
    text = squash(" ".join(_line(c, p, s) for c, p, s in lines)).casefold()
    sources = [(CORRECTIONS_SOURCE, text)]
    items: dict[str, dict[str, Any]] = {}
    for raw in found["items"]:
        item = _item(raw, sources, fit)
        if item is not None and item["id"] not in items and len(items) < MAX_ITEMS:
            items[item["id"]] = item
    return list(items.values())
