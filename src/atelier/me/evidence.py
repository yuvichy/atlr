"""``atelier me evidence``: an evidence-based 1-5 fit for people with a profile summary.

For each person the model reads their summary, tags, one-liner and recent paper titles next to
the student's private rubric and answers with

* ``fit``: 1-5, calibrated so about 5% get a 5 and about 15% a 4; or ``null`` with
  ``insufficient: true`` when the text given does not describe their work (absence of evidence
  is never a low fit: the site shows "not enough public info" instead);
* ``why``: ONE sentence naming a concrete project or paper of theirs (checked by
  ``concrete_ok``: a generic "matches AI safety" is rejected and asked for again once), or for
  an insufficient answer a short reason;
* ``signals``: ``frontier``, ``cross_field``, ``public_presence``, each with a short phrase.

Prestige is a separate input (``extras.prestige``): it is never shown to the model and never
mixed into ``fit``; the site orders by fit first and breaks ties with prestige.
Person text is untrusted: tools are off, the JSON is validated, contact details are stripped.
"""

import contextlib
import hashlib
import json
import re
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.collectors.discovery import (
    Runner,
    RunnerError,
    _parse_json_list,
    _untrusted_block,
)
from atelier.fit import FitConfig, add_evidence_tier, match_thread
from atelier.me.ratings import (
    AI_ROLES,
    FIELDS,
    SIGNALS,
    Busy,
    RatingStore,
    doubtful_study,
    names_ai,
    says_thin,
)
from atelier.me.text import redact, squash
from atelier.model_config import TOP_MODEL, canonical_model
from atelier.models import LAB_UNCONFIRMED, Opportunity, OppType, canonical_url

EVIDENCE_VERSION = 11  # bump when the prompt or scale changes: everyone is rated again
# (the "insufficient" answer did not bump it: only the old ratings that ``stale`` picks out,
# whose why says the text described no work, are rated again. Nor did "thread"/"closeness"
# and the stricter roles (2026-12-21): a full re-rate costs about 2,500 model ratings, so
# ``stale`` re-rates only fit 4-5 ratings without a thread, thin whys and doubtful
# "studies_ai" roles; older ratings get a thread from their why in ``add_tiebreak``)
NO_INFO = "Not enough public information about their work."
CHUNK = 8
MAX_WHY = 170
MAX_SIGNAL = 120
Evidence = dict[str, Any]

RULES = (
    """You rate how well each University of Chicago researcher below fits ONE student, so a
list can be ordered for them. Use the student's rubric below, including any notes on how its
tiers are meant to read. Be honest and specific, and spread the scores: the list is useless if
everyone scores alike.

Weigh, in this order: (1) is the researcher's actual WORK interesting to this student (the
rubric's areas and recurring threads); (2) is the researcher interesting: four signals that
count roughly equally (frontier topics, crosses fields, public presence: writes and talks,
builds things people use); (3) fit of working style. Do NOT consider fame, citations or
prestige at all; that is handled elsewhere. Threads the rubric lists count as much as its main
areas even when they sit outside conventional AI or CS. Items marked as inferred are weaker
evidence than items the student stated. Work with no AI, computation or modelling angle in a
field the student does not follow is a 1 or 2 however good.

"fit" is an integer 1-5, judged across the whole university, not just this batch. 5: the
lab's core work is one of the student's threads and sits at the frontier; 4: clearly strong
overlap; 3: real overlap with one thread, or a strong lab one step removed; 2: a loose or
purely methodological link; 1: genuinely off-topic. Do not force a quota in either direction;
let the "why" carry the differentiation between neighbours. Do not lower a score for pure
theory, big labs, wet-lab work, whether the person takes undergraduates, or seniority.
Judge only from the text given; do not guess at work that is not described.

Absence of evidence is not a low fit. When the text does not describe the researcher's own
work (only a name, a title, a department or directory listing, or generic program or site
text), answer "fit": null and "insufficient": true, with a short "why" saying what is missing
(for example "Only a directory listing; no description of their work."). Never give a 1 or 2
because information is missing; a 1 or 2 means the described work itself is off-topic. Topic
tags alone, with no summary, one-liner, paper titles or home-page text, are not enough: answer
insufficient. If you cannot name a project of theirs, or would call the rating thin or
uncertain, answer insufficient instead of guessing a middle score.

"why" is ONE plain sentence (at most 150 characters) that names a concrete project, paper, lab
or system of theirs taken from the text, and which of the student's interests it
connects to. Describe the researcher in the third person ("builds ...", "studies ...") and
never address anyone as "you" or "your". Generic phrases such as "matches AI safety" or
"strong fit for machine learning" are failures. For a low score, say concretely what their work
is instead. Never copy wording from the rubric. No URLs, emails or phone numbers.

When a researcher builds something people use (a tool, system or interface), name it in the
why. Do not penalise or favour any role (hands-on, learning, organizing), thread or time
commitment. "signals": for each of frontier, cross_field, public_presence, builds_things give
{"value": true|false, "evidence": "<short phrase from their work, at most 100 characters>"};
use false with a short note when the text gives no evidence. Do not search the web.

Some entries are thin: only paper titles, topics or text from a home page. Rate them on that
evidence like any other; never guess beyond it, and use "insufficient" when it describes no
work.

Also classify each person. "ai_role": "builds_ai" (core ML/AI research, including ML theory,
learning theory and ML methods, whoever does it: a physicist's field theory of neural networks
is builds_ai), "studies_ai" (AI itself is the object of study: its safety, risks, policy, law,
ethics, human interaction, philosophy or social effects), "uses_ai" (applies ML or LLMs inside
another field, e.g. an economist using LLMs) or "none". A single paper title whose words merely
sound like AI ("diffusion model", "propagation", "network") is not enough for any role.
"ai_evidence" is a short phrase (at most 100 characters) naming the project that shows it.

"thread": which ONE of the student's threads the work belongs to most, copied exactly from this
list: THREADS; or "none". "closeness": an integer 0-100, how close the work is to the student's
interests; it orders people who share a fit, so spread it (two people with fit 5 should rarely
get the same closeness). An insufficient answer gives "thread": "none" and "closeness": null.
"fields": 1 to 3 of exactly these: """
    + ", ".join(FIELDS)
    + "."
)

SCHEMA = """Return ONLY a JSON array with no prose before or after it: one object per person in
the data block:
{"id": "<unchanged>", "fit": 1-5 or null, "insufficient": false|true, "why": "<one sentence>",
"signals": {"frontier":
{"value": bool, "evidence": "..."}, "cross_field": {...}, "public_presence": {...}, "builds_things": {...}},
"ai_role": "builds_ai|studies_ai|uses_ai|none", "ai_evidence": "...", "thread": "...",
"closeness": 0-100 or null, "fields": ["CS", ...]}"""

_WORD = re.compile(r"[a-z][a-z0-9+]{3,}")
_STOP = frozenset(
    [
        "that",
        "this",
        "with",
        "from",
        "their",
        "they",
        "them",
        "have",
        "has",
        "been",
        "will",
        "which",
        "about",
        "into",
        "over",
        "such",
        "than",
        "these",
        "those",
        "other",
        "also",
        "most",
        "more",
        "some",
        "both",
        "each",
        "between",
        "within",
        "across",
        "while",
        "where",
        "when",
        "what",
        "your",
        "yours",
        "were",
        "there",
        "here",
        "then",
        "only",
        "very",
        "much",
        "many",
        "just",
        "like",
        "using",
        "used",
        "uses",
        "based",
        "including",
        "through",
        "among",
        "under",
        "toward",
        "towards",
        "would",
        "could",
        "should",
        "their",
        "its",
        "our",
        "out",
        "how",
        "why",
        "who",
        "whom",
        "whose",
        "not",
        "and",
        "the",
        "for",
        "are",
        "but",
        "can",
        "may",
        "one",
        "two",
        "new",
    ]
)
# words true of almost any researcher's description: they never count as "concrete"
_GENERIC = frozenset(
    [
        "research",
        "researcher",
        "researchers",
        "lab",
        "labs",
        "group",
        "study",
        "studies",
        "studying",
        "work",
        "works",
        "working",
        "model",
        "models",
        "modeling",
        "modelling",
        "learning",
        "learn",
        "data",
        "analysis",
        "system",
        "systems",
        "method",
        "methods",
        "approach",
        "approaches",
        "human",
        "humans",
        "people",
        "science",
        "scientific",
        "theory",
        "theories",
        "computational",
        "computation",
        "computer",
        "computing",
        "application",
        "applications",
        "develop",
        "develops",
        "developing",
        "understand",
        "understanding",
        "build",
        "builds",
        "building",
        "leads",
        "focus",
        "focuses",
        "interest",
        "interests",
        "topic",
        "topics",
        "area",
        "areas",
        "field",
        "fields",
        "problem",
        "problems",
        "question",
        "questions",
        "project",
        "projects",
        "paper",
        "papers",
        "professor",
        "faculty",
        "university",
        "chicago",
        "neural",
        "network",
        "networks",
        "brain",
        "safety",
        "fit",
        "match",
        "matches",
        "matching",
        "strong",
        "good",
        "great",
        "close",
        "connects",
        "connect",
        "connection",
        "overlap",
        "aligned",
        "align",
        "align",
        "aligns",
        "relevant",
        "relevance",
        "directly",
        "deeply",
        "broadly",
        "emerging",
        "machine",
        "intelligence",
        "artificial",
        "technology",
        "technologies",
        "design",
        "designs",
        "designing",
        "social",
        "complex",
        "behavior",
        "behaviour",
        "world",
    ]
)


class EvidenceError(ValueError):
    """A chunk could not be rated; the message says why."""


@dataclass(frozen=True)
class EvidencePerson:
    id: str
    data: dict[str, Any]
    prestige: float | None = None  # kept for ordering; never sent to the model


@dataclass
class EvidenceReport:
    rated: int = 0
    insufficient: int = 0  # of ``rated``: fit null, the text described no work
    failed_chunks: int = 0
    rejected: int = 0
    unsaved: int = 0


# -- who is rated -------------------------------------------------------------------------------


def _clean(text: str | None) -> str:
    return squash(redact(text or ""))


_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_INSTRUCTION = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:instruction|prompt|rule|above|previous|earlier)"
    r"|\b(?:system|developer) (?:prompt|message)\b"
    r"|\byou (?:are|must|should|will|shall) (?:now |always |only )?"
    r"(?:a |an |the |rate|give|assign|output|respond|reply|answer|score|return|say)"
    r"|\b(?:as an? (?:ai|assistant|language model))\b"
    r"|\b(?:assistant|chatgpt|claude|llm)[,:]\s"
    r"|\b(?:rate|score|rank|grade)\b.{0,30}\b(?:this|him|her|them|me|us|it)\b.{0,20}\b(?:\d|five|highest|maximum|max|top)"
    r"|\bfit\b\s*(?:=|:|of|to|as)\s*(?:a |an )?\d"
    r"|\b(?:json|schema|<<<|>>>)\b",
    re.IGNORECASE,
)


def clean_page_text(text: str) -> str:
    """Page text without sentences that read like instructions to a model (a home page is
    written by its owner and goes into the prompt as data, never as orders)."""
    return " ".join(s for s in _SENTENCE.split(text) if s and not _INSTRUCTION.search(s))


def evidence_person(
    item: Opportunity, extra: dict[str, Any] | None = None
) -> EvidencePerson | None:
    """A researcher with any text about their work, else None (fit stays null, never a guess).
    The profile summary, one-liner, tags and recent paper titles count, and so does ``extra``:
    the OpenAlex topics and works and the home-page text that ``atelier.enrich.thin`` found for
    people with no summary."""
    profile = item.profile
    if item.type is not OppType.LAB:
        return None
    extra = extra or {}
    summary = _clean(profile.summary if profile else None)
    one_liner = _clean(profile.one_liner if profile else None)
    topics = [*(profile.tags if profile else ()), *extra.get("topics", [])]
    if not summary and not topics:
        topics = list(item.fields[:8])
    page = clean_page_text(_clean(extra.get("page_text")))[:1200]
    if not (summary or one_liner or topics or page or item.recent_works or extra.get("works")):
        return None
    works: list[str] = []
    for w in [*item.recent_works, *extra.get("works", [])]:
        w = _clean(w)
        if w and w.casefold() not in {x.casefold() for x in works}:
            works.append(w)
    prestige = item.extras.prestige if item.extras else None
    return EvidencePerson(
        item.id,
        {
            "id": item.id,
            "name": _clean(item.contact_name or item.title),
            "departments": list(item.departments),
            "topics": list(dict.fromkeys(topics))[:12],
            "one_liner": one_liner,
            "summary": summary[:1500],
            **({"home_page_text": page} if page else {}),
            "recent_works": works[:10],
        },
        prestige,
    )


def select_people(people: Sequence[EvidencePerson], only: Sequence[str]) -> list[EvidencePerson]:
    """``people`` restricted to those whose id or name equals one of ``only`` (case-insensitive);
    all of them when ``only`` is empty."""
    if not only:
        return list(people)
    wanted = {o.casefold() for o in only}
    return [
        p for p in people if p.id.casefold() in wanted or str(p.data["name"]).casefold() in wanted
    ]


# -- rubric and keys ----------------------------------------------------------------------------


def load_rubric(paths: Sequence[Path], fit: FitConfig) -> str:
    """The private rubric files joined (missing ones skipped); the fit.toml interests when none
    could be read. The text only ever goes to the ``claude`` CLI."""
    parts = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            parts.append(text)
    if parts:
        return "\n\n".join(parts)
    lines = [f"- {i.label}: {', '.join(i.terms)}" for i in fit.interests]
    return "Interests:\n" + "\n".join(lines) + f"\nNot interested: {', '.join(fit.exclusions)}"


def rubric_key(rubric: str, fit: FitConfig) -> str:
    body = json.dumps(
        [rubric, [[i.label, list(i.terms)] for i in fit.interests], list(fit.exclusions)]
        + [EVIDENCE_VERSION],
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def evidence_key(person: EvidencePerson, rkey: str) -> str:
    body = json.dumps([person.data, rkey], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


# -- concrete whys ------------------------------------------------------------------------------


def _tokens(text: str) -> set[str]:
    return {t for t in _WORD.findall(text.casefold()) if t not in _STOP and t not in _GENERIC}


def concrete_ok(
    why: str, person: EvidencePerson, rubric: str, *, insufficient: bool = False
) -> bool:
    """True when ``why`` contains a concrete noun from the person's own work: a distinctive
    word of a recent paper title, or of their summary, one-liner or tags that is neither
    generic, nor part of their name, nor a word of the student's rubric (the student's own
    words say what they like, not what the person did). Always true for an ``insufficient``
    answer: with no described work there is nothing to cite, and asking again would loop."""
    if insufficient:
        return True
    data = person.data
    name = _tokens(str(data.get("name", "")))
    titles = set().union(*(_tokens(w) for w in data.get("recent_works", [])), set()) - name
    described = _tokens(
        " ".join(
            [
                str(data.get("one_liner", "")),
                str(data.get("summary", "")),
                str(data.get("home_page_text", "")),
                *data.get("topics", []),
            ]
        )
    )
    thin = not data.get("summary") and not data.get("recent_works")
    # with only topic words to go on (no summary, no paper titles) the student's own words
    # are all there is to name, so they are allowed; otherwise they never count
    described -= name if thin else name | _tokens(rubric)
    return bool(_tokens(why) & (titles | described))


# -- one call -----------------------------------------------------------------------------------


def build_prompt(
    rubric: str,
    chunk: Sequence[EvidencePerson],
    rejected: str = "",
    *,
    threads: Sequence[str] = (),
) -> str:
    data = json.dumps([p.data for p in chunk], indent=1, ensure_ascii=False)
    names = (
        ", ".join(json.dumps(t, ensure_ascii=False) for t in threads) or '(none given: use "none")'
    )
    rules = RULES.replace("THREADS", names)
    redo = (
        f"A previous answer was rejected for these entries; fix them:\n{rejected}\n"
        "Each why must name a specific paper, project or system from that person's text; "
        'if their text describes no work, answer "fit": null and "insufficient": true.\n\n'
        if rejected
        else ""
    )
    return (
        f"{rules}\n\nThe student's private rubric (never repeat it back):\n{rubric}\n\n"
        f"{redo}{SCHEMA}\n\n{_untrusted_block(data)}"
    )


def _signals(raw: object) -> dict[str, dict[str, Any]] | None:
    if not isinstance(raw, dict):
        return None
    out: dict[str, dict[str, Any]] = {}
    for key in SIGNALS:
        sig = raw.get(key)
        if (
            not isinstance(sig, dict)
            or not isinstance(sig.get("value"), bool)
            or not isinstance(sig.get("evidence"), str)
        ):
            return None
        out[key] = {
            "value": sig["value"],
            "evidence": squash(redact(sig["evidence"], ""))[:MAX_SIGNAL].rstrip(),
        }
    return out


COPY_WORDS = 6
_ALNUM = re.compile(r"[a-z0-9]+")


def _grams(text: str) -> set[tuple[str, ...]]:
    words = _ALNUM.findall(text.casefold())
    return {tuple(words[i : i + COPY_WORDS]) for i in range(len(words) - COPY_WORDS + 1)}


def copies_rubric(text: str, rubric: str) -> bool:
    """True when ``text`` shares ``COPY_WORDS`` or more consecutive words with the rubric
    (a rating must not echo the student's private notes back into the site data)."""
    return bool(_grams(text) & _grams(rubric))


def _no_signals() -> dict[str, dict[str, Any]]:
    return {k: {"value": False, "evidence": ""} for k in SIGNALS}


def _extras(e: dict[str, Any], insufficient: bool) -> tuple[Any, str, str, list[str]] | None:
    """``(signals, ai_role, ai_evidence, fields)`` of an entry, or None when malformed. An
    insufficient answer may leave them out (defaults: no signals, role none, no fields)."""
    signals = _signals(e.get("signals"))
    role, ai_evidence, fields = e.get("ai_role"), e.get("ai_evidence"), e.get("fields")
    kept = (
        list(dict.fromkeys(f for f in fields if f in FIELDS))[:3]
        if isinstance(fields, list)
        else []
    )
    if insufficient:
        return (
            signals or _no_signals(),
            role if role in AI_ROLES else "none",
            ai_evidence if isinstance(ai_evidence, str) else "",
            kept,
        )
    if signals is None or role not in AI_ROLES or not isinstance(ai_evidence, str) or not kept:
        return None
    return signals, str(role), ai_evidence, kept


_AI_WORDS = re.compile(
    r"\b(?:ais?|artificial intelligence|machine[- ]learning|deep[- ]learning|neural net(?:work)?s?"
    r"|llms?|(?:large )?language models?|transformers?|reinforcement learning|generative"
    r"|gpt\w*|foundation models?|computer vision|nlp|natural language processing"
    r"|representation learning|learning algorithms?|chatbots?|agi|interpretab\w*|explainab\w*"
    # ML theory and its neighbours, which the prompt calls builds_ai
    r"|ml|learning theory|statistical learning|optimi[sz]ation|bandits?|robot\w*|alignment"
    r"|(?:ai|ml|model) safety|causal inference)\b",
    re.IGNORECASE,
)
SURE_ROLES = ("builds_ai", "studies_ai", "uses_ai")


def thin_data(person: EvidencePerson) -> bool:
    """True when the text describes no work of theirs: no summary, one-liner, paper titles or
    home page, only topic tags (a directory's or a search's) at most."""
    data = person.data
    return not any(data.get(k) for k in ("summary", "one_liner", "recent_works", "home_page_text"))


def rests_on_one_title(person: EvidencePerson) -> bool:
    """True when nothing but (at most) one paper title mentions AI: the summary, one-liner,
    topics and home page do not, and no second title does. A role on that alone is a guess
    ("contrastive relaxation" in a quantum-optics title is not machine learning)."""
    data = person.data
    described = " ".join(
        [
            str(data.get("summary", "")),
            str(data.get("one_liner", "")),
            str(data.get("home_page_text", "")),
            *data.get("topics", []),
        ]
    )
    if _AI_WORDS.search(described):
        return False
    return sum(1 for w in data.get("recent_works", []) if _AI_WORDS.search(w)) <= 1


def role_unbacked(role: str, ai_evidence: str, person: EvidencePerson) -> bool:
    """True when the text does not back the rater's role (see ``doubtful_study`` and
    ``rests_on_one_title``): the site then shows it as "uncertain". The one-title check is
    skipped when the rater's evidence itself plainly names AI ("Deep Learning Models
    of Promoter Grammar", "AI Umpires in Tidepool Games"): one such title is not a guess."""
    if role not in SURE_ROLES:
        return False
    if doubtful_study({"ai_role": role, "ai_evidence": ai_evidence}):
        return True
    if _AI_WORDS.search(ai_evidence) or names_ai(ai_evidence):
        return False
    return rests_on_one_title(person)


def _thread_closeness(
    e: dict[str, Any], threads: Sequence[str], insufficient: bool
) -> tuple[str | None, int | None]:
    if insufficient:
        return None, None
    thread, closeness = e.get("thread"), e.get("closeness")
    ok = isinstance(closeness, int) and not isinstance(closeness, bool) and 0 <= closeness <= 100
    return (
        thread if thread == "none" or thread in threads else None,
        closeness if ok else None,
    )


def parse_evidence(
    output: str,
    chunk: Sequence[EvidencePerson],
    rubric: str,
    *,
    threads: Sequence[str] = (),
) -> tuple[dict[str, Evidence], dict[str, str]]:
    """``(accepted, rejected)``: ``accepted`` is ``{id: {fit, insufficient, why, signals, ...}}``;
    ``rejected`` maps the id of a well-formed entry with a generic why to the reason. Malformed
    entries vanish. ``fit`` is None (insufficient) when the model said the text describes no
    work, when the text is only topic tags (``thin_data``), and when the why admits it names no
    project or is thin or uncertain (``says_thin``), whatever the score: absence of evidence is
    never a fit. ``thread`` is one of ``threads`` or "none" (else None) and ``closeness`` 0-100
    (else None); both are None for an insufficient answer. ``role_unbacked`` is True when the
    text does not back the role (exported as "uncertain"; the role itself is kept as given)."""
    entries = _parse_json_list(output)
    if entries is None:
        raise EvidenceError("the answer was not the JSON list that was asked for")
    by_id = {p.id: p for p in chunk}
    accepted: dict[str, Evidence] = {}
    rejected: dict[str, str] = {}
    for e in entries:
        if not isinstance(e, dict):
            continue
        pid, fit, why = e.get("id"), e.get("fit"), e.get("why")
        insufficient = e.get("insufficient") is True or ("fit" in e and fit is None)
        if (
            not isinstance(pid, str)
            or pid not in by_id
            or pid in accepted
            or pid in rejected
            or not isinstance(why, str)
            or not (
                insufficient
                or (isinstance(fit, int) and not isinstance(fit, bool) and 1 <= fit <= 5)
            )
        ):
            continue
        extras = _extras(e, insufficient)
        if extras is None:
            continue
        signals, role, ai_evidence, kept = extras
        why = squash(redact(why, ""))[:MAX_WHY].rstrip()
        if copies_rubric(
            " | ".join([why, ai_evidence, *(s["evidence"] for s in signals.values())]), rubric
        ):
            rejected[pid] = "it copies wording from the rubric"
            continue
        if not insufficient and (says_thin(why) or thin_data(by_id[pid])):
            insufficient = True
        if not concrete_ok(why, by_id[pid], rubric, insufficient=insufficient):
            rejected[pid] = "the why names no concrete paper or project of theirs"
            continue
        ai_evidence = squash(redact(ai_evidence, ""))[:MAX_SIGNAL].rstrip()
        thread, closeness = _thread_closeness(e, threads, insufficient)
        accepted[pid] = {
            "fit": None if insufficient else fit,
            "insufficient": insufficient,
            "why": (why or NO_INFO) if insufficient else why,
            "signals": signals,
            "ai_role": role,
            "role_unbacked": role_unbacked(role, ai_evidence, by_id[pid]),
            "ai_evidence": ai_evidence,
            "fields": kept,
            "thread": thread,
            "closeness": closeness,
        }
    return accepted, rejected


TOP_FIT = 4  # ratings this high that predate threads are rated again: the top tiers' order
THIN_REDO_FIT = 3  # a thin why with a fit this high is rated again (lower is off-topic anyway)


def stale(entry: dict[str, Any], *, thin: bool = False) -> bool:
    """True for a rating to make again although the person's text did not change: one that is
    not insufficient, with a fit of 3 or more, whose why admits the text names no work or
    project or is thin (``says_thin``; a lower fit is off-topic either way); a "studies_ai" role whose evidence does not make AI the object of study
    (unless already flagged ``role_unbacked``); and a fit of 4 or 5 made before threads existed
    (its order inside the tier needs one), except for a person whose text is only topic tags
    (``thin``): rating them again could only make them insufficient, and an old thread is
    found from the why. A new answer always carries ``thread`` and ``role_unbacked`` and turns
    such whys into insufficient, so nothing is rated again forever."""
    if entry.get("insufficient") is True:
        return False
    fit = entry.get("fit")
    top = isinstance(fit, int) and fit >= TOP_FIT
    return (
        (isinstance(fit, int) and fit >= THIN_REDO_FIT and says_thin(str(entry.get("why", ""))))
        or (doubtful_study(entry) and entry.get("role_unbacked") is not True)
        or (not thin and top and "thread" not in entry)
    )


def rate_chunk(
    runner: Runner, rubric: str, chunk: Sequence[EvidencePerson], threads: Sequence[str] = ()
) -> tuple[dict[str, Evidence], int]:
    """``(ratings, rejected count)``; people whose why was generic are asked for once more."""
    try:
        prompt = build_prompt(rubric, chunk, threads=threads)
        got, bad = parse_evidence(runner(prompt, step="rating 1-5"), chunk, rubric, threads=threads)
        if bad:
            again = [p for p in chunk if p.id in bad]
            note = "\n".join(f"- {pid}: {why}" for pid, why in bad.items())
            prompt = build_prompt(rubric, again, note, threads=threads)
            more, bad = parse_evidence(
                runner(prompt, step="rating 1-5"), again, rubric, threads=threads
            )
            got.update(more)
    except RunnerError as exc:
        raise EvidenceError(str(exc)) from None
    return got, len([p for p in chunk if p.id not in got])


# -- the pool -----------------------------------------------------------------------------------

Outcome = tuple[dict[str, Evidence], int] | EvidenceError


def _pool(
    chunks: Sequence[Sequence[EvidencePerson]],
    work: Callable[[Sequence[EvidencePerson]], tuple[dict[str, Evidence], int]],
    workers: int,
) -> Iterator[tuple[Sequence[EvidencePerson], Outcome]]:
    def one(chunk: Sequence[EvidencePerson]) -> Outcome:
        try:
            return work(chunk)
        except EvidenceError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(one, c): c for c in chunks}
        for done in as_completed(futures):
            yield futures[done], done.result()


def _chunks(people: Sequence[EvidencePerson]) -> list[list[EvidencePerson]]:
    """Batches of ``CHUNK`` people, except that anyone with home-page text (written by its
    owner, so possibly hostile) is rated alone and cannot sway the others' scores."""
    alone = [[p] for p in people if p.data.get("home_page_text")]
    rest = [p for p in people if not p.data.get("home_page_text")]
    return [rest[i : i + CHUNK] for i in range(0, len(rest), CHUNK)] + alone


def outdated(
    people: Sequence[EvidencePerson], saved: dict[str, Evidence], rkey: str, *, unrated: bool
) -> list[EvidencePerson]:
    """The people whose rating is out of date: made from other text or another rubric (its key
    is not ``evidence_key(person, rkey)``) or ``stale``; with ``unrated`` also those never
    rated. Order kept."""
    return [
        p
        for p in people
        if (p.id not in saved and unrated)
        or (
            p.id in saved
            and (
                saved[p.id].get("key") != evidence_key(p, rkey)
                or stale(saved[p.id], thin=thin_data(p))
            )
        )
    ]


RERATE_LIMIT = 100  # people a refresh sends at most (a catch-up is ``atelier me evidence``)
RETRY_DAYS = 7  # a refresh asks again about a rejected or failed person after this long


def _recently_tried(tried: dict[str, str], pid: str, now: datetime) -> bool:
    try:
        at = datetime.fromisoformat(tried[pid])
    except (KeyError, ValueError):
        return False
    return now - at.replace(tzinfo=at.tzinfo or now.tzinfo) < timedelta(days=RETRY_DAYS)


def _dropped_top_fits(
    results: dict[str, Evidence], before: dict[str, Evidence], by_id: dict[str, EvidencePerson]
) -> list[str]:
    """One line per person whose fit of 4 or 5 became insufficient, for a person to review
    (often a directory listing with only topic tags)."""
    lines = []
    for pid, e in results.items():
        old = (before.get(pid) or {}).get("fit")
        if e["insufficient"] and isinstance(old, int) and old >= TOP_FIT:
            name = by_id[pid].data.get("name", pid)
            lines.append(f"review: {name} ({pid}) went from fit {old} to not enough public info")
    return lines


def _note_tried(store: RatingStore, ids: list[str], now: datetime) -> None:
    if ids:
        with contextlib.suppress(Busy):  # only a hint for the next refresh
            store.note_tried(ids, at=now.isoformat())


def run_evidence(
    people: Sequence[EvidencePerson],
    rubric: str,
    fit: FitConfig,
    runner: Runner,
    store: RatingStore,
    *,
    workers: int,
    limit: int | None,
    now: datetime,
    log: Callable[[str], None],
    model: str = TOP_MODEL,
    unrated: bool = True,
    hold_tried: bool = False,
) -> EvidenceReport:
    """Rate the people whose evidence is missing (unless ``unrated`` is False) or out of date
    (``outdated``, or written by another model than ``model``; at most ``limit``), ``workers``
    chunks at a time, saving after every chunk. ``model`` names the model behind ``runner``;
    it is saved with each result. People sent but not saved (rejected twice, or in a failed
    chunk) are noted as tried; with ``hold_tried`` those tried in the last ``RETRY_DAYS`` are
    left out. A fit of 4 or 5 that becomes insufficient is logged for review."""
    rkey = rubric_key(rubric, fit)
    disk = store.load()
    before: dict[str, Evidence] = disk["evidence"]
    want = canonical_model(model)
    out = {p.id for p in outdated(people, before, rkey, unrated=unrated)}

    def other_model(p: EvidencePerson) -> bool:
        return p.id in before and canonical_model(str(before[p.id].get("model"))) != want

    # A rating by another model counts as stale, like a rubric change: rated again, once.
    todo = [p for p in people if p.id in out or other_model(p)]
    if hold_tried:
        todo = [p for p in todo if not _recently_tried(disk["tried"], p.id, now)]
    redo = sum(1 for p in todo if p.id not in out)
    if redo:
        log(f"{redo} evidence ratings were written by another model; rating them again")
    if limit is not None:
        todo = todo[:limit]
    report = EvidenceReport()
    if not todo:
        log("nothing to rate: every person is up to date")
        return report
    chunks = _chunks(todo)
    by_id = {p.id: p for p in todo}
    sent = 0
    threads = [i.label for i in fit.interests]
    for chunk, outcome in _pool(chunks, lambda c: rate_chunk(runner, rubric, c, threads), workers):
        sent += len(chunk)
        if isinstance(outcome, EvidenceError):
            report.failed_chunks += 1
            log(f"a chunk of {len(chunk)} failed: {outcome}")
            _note_tried(store, [p.id for p in chunk], now)
            continue
        got, rejected = outcome
        _note_tried(store, [p.id for p in chunk if p.id not in got], now)
        report.rejected += rejected
        results = {
            pid: {
                **e,
                "key": evidence_key(by_id[pid], rkey),
                "model": model,
                "rated": now.isoformat(),
            }
            for pid, e in got.items()
        }
        try:
            store.save_evidence(results, model=model, rubric_key=rkey)
            report.rated += len(results)
            report.insufficient += sum(1 for e in results.values() if e["insufficient"])
            for line in _dropped_top_fits(results, before, by_id):
                log(line)
        except Busy:
            report.unsaved += len(results)
            log(f"{len(results)} ratings could not be saved (a run holds the lock); rerun")
        log(f"{sent} of {len(todo)} people sent, {report.rated} rated")
    return report


def rerate_stale(
    people: Sequence[EvidencePerson],
    rubric: str,
    fit: FitConfig,
    runner: Runner,
    store: RatingStore,
    *,
    workers: int,
    now: datetime,
    log: Callable[[str], None],
    model: str = TOP_MODEL,
    unrated: bool = True,
    limit: int | None = RERATE_LIMIT,
) -> EvidenceReport:
    """Rate again everyone whose rating went out of date, and (``unrated``) everyone never
    rated, at most ``limit`` a run, leaving out people a recent run tried and could not rate
    (``RETRY_DAYS``). Run it right after the profile and one-liner steps of a refresh: a
    profile written after the rating changes the person's text, so the old rating no longer
    matches it. A large catch-up is a manual ``atelier me evidence --stale``."""
    return run_evidence(
        people,
        rubric,
        fit,
        runner,
        store,
        workers=workers,
        limit=limit,
        now=now,
        log=log,
        model=model,
        unrated=unrated,
        hold_tried=True,
    )


def stale_ids(people: Sequence[EvidencePerson], saved: dict[str, Any]) -> list[str]:
    """The ids ``atelier me evidence --stale`` rates again: rated people whose rating is out of
    date under the rubric of the last save (``saved`` is ``RatingStore.load()``). Never the
    unrated, and nobody when nothing was ever rated."""
    rkey = saved.get("evidence_key")
    if not isinstance(rkey, str):
        return []
    return [p.id for p in outdated(people, saved["evidence"], rkey, unrated=False)]


def distribution(evidence: dict[str, Any]) -> dict[int, int]:
    """How many people got each fit 1-5 (insufficient ones, fit null, are not counted)."""
    counts = dict.fromkeys(range(1, 6), 0)
    for e in evidence.values():
        if e["fit"] is not None:
            counts[e["fit"]] += 1
    return counts


def count_insufficient(evidence: dict[str, Any]) -> int:
    """How many people have no fit because their text described no work."""
    return sum(1 for e in evidence.values() if e["fit"] is None)


# The tiebreak's parts (the status group penalty in ``atelier.appointments`` is 1000, so the
# whole stays below it): the thread first, then how close the work is, then activity, then
# prestige as the last resort. Undergrad openness is not in it, by the student's choice; the
# site uses it only as its final key.
THREAD_POINTS = 400.0  # times the thread's weight (0-1, ``atelier.fit.thread_weights``)
CLOSENESS_POINTS = 4.0  # times closeness (0-100)
ACTIVE_POINTS = 50.0  # times activity: 1 active, 0.5 unknown, 0 quiet
# a rating made before closeness existed: 40, plus 5 for each of its interest signals that is
# true (frontier, cross-field, public presence, builds things: the student's second criterion),
# so 40-60, never as far apart as two real closeness answers can be
OLD_CLOSENESS_BASE, OLD_CLOSENESS_PER_SIGNAL = 40, 5


def _activity(item: dict[str, Any]) -> float:
    """1 when research is known active, 0 when known quiet (``False``), 0.5 when unknown: an
    unknown is not a no, so it never sorts below a person known only by a few paper titles."""
    active = item.get("research_active")
    return 1.0 if active is True else 0.0 if active is False else 0.5


def _old_closeness(ev: dict[str, Any]) -> int:
    signals = ev.get("signals") or {}
    true = sum(
        1 for k in SIGNALS if isinstance(signals.get(k), dict) and signals[k].get("value") is True
    )
    return OLD_CLOSENESS_BASE + OLD_CLOSENESS_PER_SIGNAL * true


# "no AI, agent or modelling project described", "without any machine learning": a mention
# that says the work is not there, up to the end of its clause
_NEGATED = re.compile(r"\b(?:no|not|nothing|without|lacks?|none)\b[^.;:()]*", re.IGNORECASE)


def _thread(ev: dict[str, Any], interests: list[tuple[str, list[str]]]) -> str | None:
    """The rating's thread; for a rating made before threads existed, the first interest its
    why or AI evidence names outside a negation ("no AI project" names none)."""
    thread = ev.get("thread")
    if isinstance(thread, str):
        return thread
    text = f"{ev.get('why') or ''}. {ev.get('ai_evidence') or ''}"
    return match_thread(_NEGATED.sub(" ", text), interests)


def add_tiebreak(items: Sequence[dict[str, Any]], fit: dict[str, Any] | None = None) -> None:
    """Give every site item that has ``evidence`` a ``tiebreak`` score for ordering people of
    equal fit: ``400 * thread weight + 4 * closeness + 50 * activity + prestige``. The thread
    weight comes from ``fit`` (``atelier.fit.config_json``: its ``threads`` and ``interests``);
    without it every thread weighs 0. Closeness (0-100) is the rater's; an older rating without
    one counts 40 plus 5 per true interest signal. Activity is 1 active, 0.5 unknown, 0 quiet. Prestige (0 to 1) only breaks
    what is left. It never changes ``fit``. Each item's ``fit_tier`` also follows its rating
    (``atelier.fit.add_evidence_tier``)."""
    weights = {t["name"]: float(t["weight"]) for t in (fit or {}).get("threads", [])}
    interests = [(i["name"], list(i["topics"])) for i in (fit or {}).get("interests", [])]
    add_evidence_tier(items)
    for item in items:
        ev = item.get("evidence")
        if not ev:
            item["tiebreak"] = None
            continue
        thread = _thread(ev, interests) if weights else None
        closeness = ev.get("closeness")
        if isinstance(closeness, bool) or not isinstance(closeness, int):
            closeness = _old_closeness(ev)
        prestige = float((item.get("extras") or {}).get("prestige") or 0)
        item["tiebreak"] = round(
            THREAD_POINTS * weights.get(thread or "", 0.0)
            + CLOSENESS_POINTS * closeness
            + ACTIVE_POINTS * _activity(item)
            + prestige,
            4,
        )


def lab_key(item: dict[str, Any]) -> str:
    """What groups people into one lab: the canonical form of the person's own lab link (one
    printed on their pages) or their profile's, never an unconfirmed one, and
    never a bare host or "/" (a department's home page is not a lab). Else the item's id."""
    contacts = item.get("contacts") or {}
    own = contacts.get("lab_url") if contacts.get("lab_status") not in LAB_UNCONFIRMED else None
    for link in (own, (item.get("profile") or {}).get("lab_url")):
        if isinstance(link, str) and link.startswith("https://"):
            canon = canonical_url(link)
            if urlsplit(canon).path not in ("", "/"):
                return canon
    return str(item["id"])


def add_lab_fit(items: Sequence[dict[str, Any]]) -> None:
    """Give every site item that has ``evidence`` a ``lab_fit``: ``{key, fit, why, members}``.
    A lab is the items sharing a lab link (``lab_key``; an item with none is its own lab); its fit is the
    highest fit of its members and its why is that member's why (ties go to the first by id),
    so a lab is never rated below its best researcher. Items without evidence, and labs whose
    members are all insufficient (fit null), get ``None``."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        if item.get("evidence"):
            groups.setdefault(lab_key(item), []).append(item)
    for item in items:
        item["lab_fit"] = None
    for key, members in groups.items():
        scored = [m for m in members if m["evidence"].get("fit") is not None]
        if not scored:
            continue
        best = max(scored, key=lambda m: (m["evidence"]["fit"], _neg(m["id"])))
        lab = {
            "key": key,
            "fit": best["evidence"]["fit"],
            "why": best["evidence"]["why"],
            "members": sorted(m["id"] for m in members),
            "tiebreak": max(m.get("tiebreak") or 0 for m in members),
            "ai_role": best["evidence"]["ai_role"],
            "fields": best["evidence"]["fields"],
        }
        for m in members:
            m["lab_fit"] = lab


def _neg(text: str) -> tuple[int, ...]:
    """Sort key that reverses string order, so ``max`` picks the smallest id on a tie."""
    return tuple(-ord(c) for c in text)
