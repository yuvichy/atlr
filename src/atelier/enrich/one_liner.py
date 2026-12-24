"""One line per professor saying what they are working on now, for the site's table (AI step).

The site's People table has one flexible column, "what they work on". The profile summary is
2-3 sentences and usually starts with the person or the lab ("The Vantreck Lab studies…"), so a
truncated summary wastes the column on a name the row already shows. This step asks the model
to write one short line about what the person is doing now, from their recent works, lab-page
words and summary, e.g. "Diamond defects as nanoscale quantum sensors". The answer is data
only and is checked before anything is kept (``judge_one_liner``):

* Cc/Cf characters are removed, whitespace collapsed and a final full stop dropped;
* at most ``MAX_ONE_LINER`` characters and at least two words;
* it must not name the person and must not open with a role or a pronoun ("Professor…",
  "Dr.…", "He…"): the row already says who it is. A part of the name (a whole word, any case)
  is refused when it opens the line, is capitalised, is possessive ("vantreck's") or stands
  next to another part of the name or a word like "lab" or "group"; written in lowercase
  inside the line it is an ordinary word ("magnetic field imaging" for Professor Field);
* it must not open with an obvious verb ("Works on", "Studies", "Researches", "Focuses on",
  "Is interested in"…: the column implies them), must not use hype words or carry contact, link, phone or
  application details, and must name something beyond the
  person's fields, departments and topic tags (a line of only those words and generic ones
  like "research" restates what the row already shows).

An empty answer means the data had nothing specific: it is stored as None with its key, never
filled with a generic line. A refused line is asked again once in the same batch, with the
reason (if that retry fails, they get no key and are asked next run); refused again, it is
stored as None with its key too (so it is not asked again until
the inputs change). Either way an old line that still passes the rules is kept instead of None. The site shows nothing for such a person rather than a generic line.

The line is cached on the person's ``LabProfile`` (``one_liner``, ``one_liner_key`` = a hash of
the name, the summary, the lab-page words, the sorted recent works if any and
``RULES_VERSION``): it is
regenerated only when those change, or once when the rules above change (bump
``RULES_VERSION`` then). One runner call per ``batch_size`` people (the Task 10b rules: the
sandboxed runner, a nonce-delimited untrusted block, person ids per batch, at most ``MAX_ITEMS`` answer objects); at most ``budget``
people per run, highest fit first; one failed batch is a warning and the others go on, until
the runner says it is unavailable (``available`` false on ``pipeline.GuardedRunner``, as after
a usage limit): then no further batch is sent and one warning counts the rest. Prompts
carry person ids, names, departments, fields, topic tags, summaries, lab-page words and recent
work titles only (no URLs, no personal detail of the student). Grants are not available yet
at this step (enrichment runs after it).
"""

import hashlib
import json
import re
from collections.abc import Callable, Sequence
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
from atelier.model_config import canonical_model
from atelier.models import LabProfile, Opportunity, OppType

LABEL = "ai-one-liners"
MAX_ONE_LINER = 80
# Covers the first run's backlog (about 550 profiled people, 28 batches); later runs ask only
# for new or changed summaries, so the cap rarely binds.
DEFAULT_BUDGET = 600
DEFAULT_BATCH = 20
RULES_VERSION = 4  # bump when check_one_liner or the prompt changes: every line is re-asked
_NAME_CONTEXT = frozenset(
    {"s", "lab", "labs", "laboratory", "group", "team", "center", "centre", "et"}
)
_ROLE = re.compile(
    r"^(?:professor|prof\b|dr\b|assistant\b|associate\b|lecturer|instructor|researcher|"
    r"scientist|postdoc|fellow\b|chair\b|director\b|he\b|she\b|they\b|his\b|her\b|their\b)",
    re.IGNORECASE,
)


# Obvious openers ("works on", "studies" are implied by the column): the line
# must start with the substance itself.
_OPENER = re.compile(
    # Verb phrases only, never bare stems: "Working memory", "Focused ultrasound", "Interest
    # rate", "Exploration-exploitation" and "Specialized ribosomes" are research topics.
    r"^(?:works?\s+(?:on|in|with|to|at|across|toward)\b|working\s+(?:on|in|with|to)\b|"
    r"studies\s|studying\s+(?:how|whether|why|the|a|an)\b|study\s+(?:of|how|whether|why)\b|"
    r"researches\s|research(?:ing)?\s+(?:on|in|into)\b|research\s+interests?\b|"
    r"focus(?:es|ed|ing)?\s+(?:on|upon)\b|(?:is\s+|are\s+)?interested\s+in\b|"
    r"investigat(?:es|ing)\s|explor(?:es|ing)\s|examin(?:es|ing)\s|"
    r"speciali[sz](?:es|ed|ing)\s+in\b|"
    r"(?:the|this|our|its)\s+(?:lab|group|team|research|work)\b)",
    re.IGNORECASE,
)
_HYPE = re.compile(
    r"\b(?:cutting[- ]edge|groundbreaking|ground-breaking|pioneering|innovative|"
    r"revolutionary|world[- ](?:class|renowned|leading)|state[- ]of[- ]the[- ]art|renowned|"
    r"exciting|fascinating|transformative|"
    r"novel\s+(?:approach|method|technique|way|insight|tool|strateg)\w*)\b",
    re.IGNORECASE,
)
# Contact or application details never belong in the line (the row has its own links).
_CONTACT = re.compile(
    # Phrases, not bare words: "Paid family leave", "Hiring discrimination", "Email spam
    # detection", "How firms apply AI" and "Ethereum.org" are research topics.
    r"@|://|\bwww\.|\b\w+\.[a-z]{2,6}/|"
    r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b|"
    r"\bapply\s+(?:now|by|today|here|online)\b|\bapplications?\s+(?:due|open|close)|"
    r"\be-?mail\s+(?:us|me|them|him|her)\b|\bcontact\s+(?:us|me|them|him|her|the)\b|"
    r"\bhiring\s+(?:students|undergrad\w*|research\s+assistants|RAs)\b|"
    r"\bpaid\s+(?:position|spot|role|internship|opportunit)\w*|\bstipends?\b",
    re.IGNORECASE,
)
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "or",
        "of",
        "the",
        "in",
        "on",
        "for",
        "with",
        "to",
        "from",
        "by",
        "at",
        "as",
        "how",
        "its",
        "into",
        "via",
        "using",
        "across",
        "between",
        "both",
        "through",
        "about",
        "is",
        "are",
        "this",
        "that",
        "these",
        "those",
        "new",
    ]
)
# Words that add nothing to a field or department name: a line made only of these and of the
# person's tags, fields and departments says nothing the row does not already show.
_GENERIC = frozenset(
    [
        "research",
        "work",
        "works",
        "working",
        "study",
        "studies",
        "topic",
        "topics",
        "area",
        "areas",
        "field",
        "fields",
        "various",
        "related",
        "including",
        "aspect",
        "aspects",
        "interest",
        "interests",
        "general",
        "broad",
        "department",
        "committee",
        "institute",
        "school",
        "center",
        "centre",
        "program",
        "programme",
        "member",
        "members",
        "mechanism",
        "mechanisms",
        "model",
        "models",
        "approach",
        "approaches",
        "method",
        "methods",
        "system",
        "systems",
        "understanding",
    ]
)


def _stem(word: str) -> str:
    w = word.casefold().removesuffix("'s").removesuffix("’s")
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


_GENERIC_STEMS = frozenset(_stem(w) for w in _GENERIC)


def _content_words(text: str) -> set[str]:
    words = {_stem(w) for w in re.findall(r"[^\W\d_]+(?:['’]s)?", text)}
    return {w for w in words if len(w) > 1 and w not in _STOP and w not in _GENERIC_STEMS}


def _field_words(item: Opportunity, profile: LabProfile | None) -> set[str]:
    names = [*item.fields, *item.departments, *(profile.tags if profile else ())]
    return _content_words(" ".join(names))


def _name_parts(item: Opportunity) -> list[str]:
    name = item.contact_name or item.title
    return [w.casefold() for w in re.findall(r"[^\W\d_]{2,}", name)]


def judge_one_liner(
    value: object, item: Opportunity, profile: LabProfile | None = None
) -> tuple[str | None, str | None]:
    """``(line, None)`` when the tidied line is usable for ``item`` (see the module rules);
    ``(None, None)`` for an empty answer (the model found nothing specific: no line, no retry);
    ``(None, reason)`` when it is refused, ``reason`` saying why (for the one retry)."""
    if not isinstance(value, str):
        return None, (None if value is None else "not text")
    text = _display(value, MAX_ONE_LINER * 4)
    if text is None:
        return None, None
    text = text.rstrip(". ").strip()
    if not text:
        return None, None
    if len(text) > MAX_ONE_LINER:
        return None, f"longer than {MAX_ONE_LINER} characters"
    if len(text.split()) < 2:
        return None, "a single word says nothing"
    if _ROLE.match(text) or _names_the_person(text, set(_name_parts(item))):
        return None, "names the person or opens with a role or a pronoun"
    if _OPENER.match(text):
        return (
            None,
            'opens with an obvious verb ("Works on", "Studies"...): start with the substance',
        )
    if _CONTACT.search(text):
        return None, "contact, link or application details"
    if _HYPE.search(text):
        return None, "hype words"
    if not _content_words(text) - _field_words(item, profile):
        return None, "only restates the field, department or topic tags"
    return text, None


def check_one_liner(
    value: object, item: Opportunity, profile: LabProfile | None = None
) -> str | None:
    """The tidied line when it is usable for ``item`` (see the module rules), else None."""
    return judge_one_liner(value, item, profile)[0]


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
    """Stable hash of what the line is written from (the person's name, summary, lab-page
    words and recent works) and of the rules it is checked by. The model that wrote the line
    is kept apart, in ``one_liner_model``."""
    parts: list[object] = [
        item.contact_name or item.title,
        profile.summary,
        profile.own_words,
        RULES_VERSION,
    ]
    # OpenAlex gives the top works in no stable order (and none at all after a 429), so the
    # key holds a sorted, de-duplicated digest, and nothing when there are none.
    works = sorted({" ".join(w.casefold().split()) for w in item.recent_works} - {""})
    if works:
        parts.append(works)
    body = json.dumps(parts, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


SCHEMA = f"""Return ONLY a JSON array, with no prose before or after it: one object per person,
with exactly these keys:
  "id": the person's id, copied exactly from the data block
  "one_liner": at most {MAX_ONE_LINER} characters (aim for about 80), or "" (see below)."""

RULES = """What a good line says: what the person is doing NOW, as specifically as the data allows.
Prefer, in this order, the recent paper titles ("recent_works"), the projects on their lab
page ("lab_page"), then the summary. Name concrete things: a system, organism, method,
question or finding. Good: "Diamond defects as nanoscale quantum sensors"; "How mice decide
when to stop foraging, from recordings in orbitofrontal cortex"; "Cheaper error correction
for neutral-atom quantum computers".
Rules:
- Start with the substance. Never open with "Works on", "Studies", "Researches", "Focuses
  on", "Is interested in", "Investigates", "Explores", "Specializes in", "Research on",
  "Their research" or the like: the column already means "what they work on".
- Never just restate their field, department or topic tags ("computational neuroscience",
  "neurobiology", "calcium imaging and decision making"): the table shows those already. The
  line must add something more specific than "departments", "fields" and "topics".
- Each person's data describes only that person: never use facts from another entry.
- No emails, links, phone numbers or application, contact or pay details.
- Plain words, no hype ("cutting-edge", "pioneering", "innovative").
- Never include their name, the lab's name, a pronoun or a role ("Professor", "Dr."). No full
  stop at the end. Use only facts in the data block.
- If the data has nothing more specific than the field, return "" for that person. An empty
  line is much better than a generic one."""


def _person(
    item: Opportunity, profile: LabProfile, refused: tuple[str, str] | None = None
) -> dict[str, Any]:
    person: dict[str, Any] = {
        "id": item.id,
        "name": _remove_emails(item.contact_name or item.title),
        "departments": list(item.departments),
        "fields": list(item.fields),
        "topics": list(profile.tags),
        "summary": _remove_emails(profile.summary or ""),
        "lab_page": _remove_emails(profile.own_words or ""),
        "recent_works": [_remove_emails(w) for w in item.recent_works],
    }
    if refused is not None:
        person["refused_line"], person["refused_because"] = refused
    return person


def _prompt(
    batch: Sequence[tuple[Opportunity, LabProfile]],
    refused: dict[str, tuple[str, str]] | None = None,
) -> str:
    refused = refused or {}
    people = [_person(item, profile, refused.get(item.id)) for item, profile in batch]
    data = json.dumps(people, indent=1, ensure_ascii=False)
    retry = (
        '\n\nYour earlier line for each person below was refused; "refused_because" says '
        'why. Write a better one, or "" if the data has nothing specific.'
        if refused
        else ""
    )
    return (
        "You write one-line research descriptions of University of Chicago professors for a "
        "table a first-year student scans. For each person in the data block below, write one "
        f"short line. Do not search the web.\n\n{RULES}{retry}\n\n"
        f"{SCHEMA}\n\n{_untrusted_block(data)}"
    )


Judged = tuple[str | None, str | None, str]  # (line, refusal reason, the answer as given)


def _ask(
    runner: Runner,
    batch: Sequence[tuple[Opportunity, LabProfile]],
    refused: dict[str, tuple[str, str]],
    label: str,
    warnings: list[str],
) -> dict[str, Judged] | None:
    """Judged answers by person id, or None when the call failed or gave no JSON list."""
    try:
        output = runner(_prompt(batch, refused), step="one-liner")
    except RunnerError as exc:
        warnings.append(f"{label}: AI one-liners failed: {exc}; {len(batch)} people left out")
        return None
    entries = _parse_json_list(output)
    if entries is None:
        warnings.append(f"{label}: AI output was not a JSON list; {len(batch)} people left out")
        return None
    if len(entries) > MAX_ITEMS:
        warnings.append(f"{label}: AI returned {len(entries)} objects; truncated to {MAX_ITEMS}")
        entries = entries[:MAX_ITEMS]
    requested = {item.id: (item, profile) for item, profile in batch}
    found: dict[str, Judged] = {}
    bad = 0
    for entry in entries:
        obj: dict[str, Any] = entry if isinstance(entry, dict) else {}
        key = obj.get("id")
        if not isinstance(key, str) or key not in requested or key in found:
            bad += 1
            continue
        raw = obj.get("one_liner")
        line, reason = judge_one_liner(raw, *requested[key])
        given = _display(raw, MAX_ONE_LINER * 4) if isinstance(raw, str) else None
        found[key] = (line, reason, given or "")
    if bad:
        warnings.append(
            f"{label}: {bad} AI objects with an unknown, repeated or missing id dropped"
        )
    return found


def _batch(
    runner: Runner,
    batch: Sequence[tuple[Opportunity, LabProfile]],
    number: int,
    warnings: list[str],
) -> dict[str, str | None]:
    """Answers by person id: the checked line, or None when it was empty or refused. A
    refused line is asked again once, with the reason, while the runner is available."""
    label = f"{LABEL} batch {number}"
    found = _ask(runner, batch, {}, label, warnings)
    if found is None:
        return {}
    missing = len(batch) - len(found)
    refused = {pid: (given, reason) for pid, (_, reason, given) in found.items() if reason}
    if refused:
        again = [(i, p) for i, p in batch if i.id in refused]
        retried = None
        if getattr(runner, "available", True):
            retried = _ask(runner, again, refused, f"{label} retry", warnings)
        if retried is None:
            # The retry failed or could not be sent (a transient fault, e.g. a usage limit):
            # leave these people without a key so the next run asks them again.
            for pid in refused:
                del found[pid]
            warnings.append(
                f"{label}: retry not answered; {len(refused)} people left for the next run"
            )
        else:
            found.update(retried)
    still = sum(1 for _, reason, _ in found.values() if reason)
    if still:
        warnings.append(
            f"{label}: {still} one-liners refused (generic, too long, a name or a role in "
            "them) after one retry; left empty"
        )
    if missing:
        warnings.append(f"{label}: {missing} of {len(batch)} people missing from AI output")
    return {pid: line for pid, (line, _, _) in found.items()}


def _thin_enough(item: Opportunity, minimum: int) -> bool:
    works = {" ".join(w.casefold().split()) for w in item.recent_works} - {""}
    return minimum > 0 and len(works) >= minimum


def _stub(item: Opportunity) -> LabProfile:
    """A placeholder profile for a line written from recent paper titles: flagged ``stub``
    (the real profiler treats it as due and the page says where the line came from) and dated
    by the run that made it (``item.last_checked``), never by a sentinel date."""
    return LabProfile(
        lab_url=None,
        summary=None,
        own_words=None,
        own_words_url=None,
        tags=(),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=item.last_checked,
        stub=True,
    )


def write_one_liners(
    runner: Runner,
    items: list[Opportunity],
    cache: ProfileCache,
    *,
    budget: int = DEFAULT_BUDGET,
    batch_size: int = DEFAULT_BATCH,
    thin_min_works: int = 0,
    warnings: list[str],
    model: str | None = None,
    log: Callable[[str], None] = lambda _line: None,
) -> tuple[list[Opportunity], ProfileCache]:
    """Write missing or outdated one-liners for profiled LAB items with a summary; return the
    items (same order, each profiled one carrying its updated cached profile) and the cache.
    Call after ``profile_people``; ``budget`` 0 only re-attaches what is cached. ``model``
    names the model behind ``runner`` and is saved with each line; a line by another model
    (aliases count as their ids; a line saved before models were recorded counts as another)
    is written again, once: a model whose empty answer kept the old line is not asked again
    (``one_liner_tried``) until the input changes. None (an unnamed model) ignores the
    recorded model."""
    want = canonical_model(model) if model is not None else None
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    cache = dict(cache)
    labs = [i for i in items if i.type is OppType.LAB]
    due: list[tuple[Opportunity, LabProfile, str]] = []
    redo = 0
    seen: set[str] = set()
    for item in labs:
        cached = cache.get(item.id)
        if item.id in seen:
            continue
        if cached is None or not cached.summary:
            if not _thin_enough(item, thin_min_works):
                continue
            cached = cached or _stub(item)
        seen.add(item.id)
        key = one_liner_key(item, cached)
        if cached.one_liner_key != key:
            due.append((item, cached, key))
        elif want is not None and want not in {
            canonical_model(str(cached.one_liner_model)),
            canonical_model(str(cached.one_liner_tried)),
        }:
            due.append((item, cached, key))
            redo += 1
    if redo:
        log(f"{redo} one-liners were written by another model; writing them again")
    due.sort(key=lambda d: (-d[0].score, d[0].id))
    chosen = due[: max(budget, 0)]
    if len(due) > len(chosen):
        warnings.append(
            f"{LABEL}: {len(due) - len(chosen)} people not yet given a one-liner (budget)"
        )
    keys = {item.id: key for item, _, key in chosen}
    for item, profile, _ in chosen:
        cache.setdefault(item.id, profile)
    # An empty or refused answer keeps the old line when it still passes today's rules (a
    # shrunken input should not wipe a good line); otherwise the person gets no line.
    olds = {
        item.id: line
        for item, profile, _ in chosen
        if (line := check_one_liner(profile.one_liner, item, profile)) is not None
    }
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
            # A kept old line keeps the model that wrote it; ``one_liner_tried`` records that
            # this model had its try, so it is not sent again every run.
            wrote = model
            if line is None:
                line = olds.get(pid)
                if line is not None:
                    wrote = cache[pid].one_liner_model
            cache[pid] = replace(
                cache[pid],
                one_liner=line,
                one_liner_key=keys[pid],
                one_liner_model=wrote,
                one_liner_tried=model,
            )
    out = [
        replace(i, profile=cache[i.id])
        if i.type is OppType.LAB and i.id in cache and i.profile != cache[i.id]
        else i
        for i in items
    ]
    return out, cache
