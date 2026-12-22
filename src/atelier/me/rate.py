"""``atelier me rate``: one rating per person (3 strong fit, 2 good, 1 weak, 0 not a fit) with a
one-line why, from the user's approved profile and ``fit.toml`` interests (never the raw
resume), by a pool of parallel ``claude`` calls over chunks of ``CHUNK`` people.

* Ratings only order and annotate; nobody is hidden.
* A person is rated again only when their data or the profile changed (``person_key``), or
  their rating was written by another model.
* A named model rates everyone (the default, ``local/models.toml`` ``rate``: the top model).
* ``auto`` mode calibrates first, a cost saver: the reference model (``rate``) and a cheaper
  candidate (``rate_candidate``) rate the same sample; the candidate is used for the rest only
  when it misses at most ``MAX_MISSES`` of the people the reference rates 2 or higher (and the
  reference rated at least ``MIN_HIGH`` that high, or the test proves nothing). Otherwise the
  reference. The reference's sample ratings are kept, and the result is saved with the
  ratings and the pair, so a calibration of another pair is never reused.
* Person text is untrusted: tools are off, the model's JSON is validated, and a why is stripped
  of URLs, emails and phone numbers and cut to 100 characters.
"""

import hashlib
import json
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from atelier.collectors.discovery import (
    Runner,
    RunnerError,
    _parse_json_list,
    _untrusted_block,
)
from atelier.fit import FitConfig
from atelier.me.ratings import Busy, Rating, RatingStore
from atelier.me.text import redact, squash
from atelier.model_config import canonical_model, check_rate_pair
from atelier.models import Opportunity, OppType

RATE_VERSION = 1  # bump when the prompt or scale changes: everyone is rated again
CHUNK = 10
MAX_WHY = 100
MAX_MISSES = 2
MIN_HIGH = 3
HIGH = 2
TIER_ORDER = ("core", "non_tenure_line", "unverified", "elsewhere")

RULES = """You rate how well each entry below fits one student, so a table can be ordered for
them. An entry is either a University of Chicago researcher (kind "lab", or no kind) or an
opportunity such as a program, fellowship or hackathon (kind "opportunity"). Nobody is hidden by your rating; it only orders and
annotates. Be honest and specific rather than generous.

Scale: 3 = strong fit (their current work matches what the student is drawn to), 2 = good fit,
1 = weak or tangential, 0 = not a fit. Judge a researcher by what they work on NOW, not their prestige, and an opportunity by what
it is about and whether its eligibility could include a first-year undergraduate.
"why" is one plain sentence of at most 100 characters naming the overlap (or what is missing).
It must contain no URLs, email addresses or phone numbers. Do not search the web."""

SCHEMA = """Return ONLY a JSON array, with no prose before or after it: one object per entry in
the data block, {"id": "<the entry's id, unchanged>", "score": 0 | 1 | 2 | 3, "why": "<text>"}."""


class RateError(ValueError):
    """A chunk could not be rated; the message says why."""


@dataclass(frozen=True)
class Person:
    """One thing to rate: a researcher (``kind`` "lab") or an opportunity ("opp")."""

    id: str
    data: dict[str, Any]
    kind: str = "lab"


@dataclass
class Report:
    rated: int = 0
    failed_chunks: int = 0
    unsaved: int = 0
    model: str | None = None
    calibration: dict[str, Any] | None = None
    pending: list[str] = field(default_factory=list)


# -- what is rated ------------------------------------------------------------------------------


def _clean(text: str | None) -> str:
    return squash(redact(text or ""))


def _opportunity_of(item: Opportunity) -> Person:
    return Person(
        item.id,
        {
            "id": item.id,
            "kind": "opportunity",
            "title": _clean(item.title),
            "organisation": _clean(item.organisation),
            "type": item.opp_type or item.category or "",
            "fields": list(item.fields),
            "description": _clean(item.description)[:1000],
            "eligibility": _clean(item.eligibility)[:600],
            "deadline": item.deadline.isoformat() if item.deadline else "",
        },
        "opp",
    )


def person_of(item: Opportunity) -> Person:
    if item.type is not OppType.LAB:
        return _opportunity_of(item)
    profile = item.profile
    clean = _clean

    works = sorted({squash(w.casefold()) for w in item.recent_works} - {""})
    return Person(
        item.id,
        {
            "id": item.id,
            "name": item.contact_name or item.title,
            "departments": list(item.departments),
            "fields": list(item.fields),
            "topics": list(profile.tags) if profile else [],
            "one_liner": clean(profile.one_liner if profile else None),
            "summary": clean(profile.summary if profile else None)[:1500],
            "recent_works": [clean(w) for w in works][:8],
        },
    )


def sort_people(items: Sequence[Opportunity]) -> list[Person]:
    """Core faculty first, then by topical score, then the opportunities: the order things are
    rated in."""
    rank = {t: n for n, t in enumerate(TIER_ORDER)}
    ordered = sorted(
        items,
        key=lambda i: (
            i.type is not OppType.LAB,
            rank.get(str(i.faculty_status), len(rank)),
            -i.score,
            i.id,
        ),
    )
    return [person_of(i) for i in ordered]


def approved_profile(suggestions: dict[str, Any] | None) -> str | None:
    """The profile text the user approved (applying a suggestion approves it), else None."""
    if suggestions and suggestions.get("profile_approved") is True:
        text = suggestions.get("profile")
        return text if isinstance(text, str) and text else None
    return None


def profile_key(profile: str | None, fit: FitConfig) -> str:
    body = json.dumps(
        [
            profile,
            [[i.label, list(i.terms)] for i in fit.interests],
            list(fit.exclusions),
            RATE_VERSION,
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def person_key(person: Person, pkey: str) -> str:
    body = json.dumps([person.data, pkey], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def calibration_sample(pool: Sequence[Person], n: int) -> list[Person]:
    """``n`` people spread evenly over the ordered ``pool`` (all of it when smaller)."""
    if len(pool) <= n:
        return list(pool)
    step = len(pool) / n
    return [pool[int(i * step)] for i in range(n)]


# -- one call -----------------------------------------------------------------------------------


def build_prompt(
    profile: str | None, fit: FitConfig, chunk: Sequence[Person], examples: str = ""
) -> str:
    interests = "\n".join(f"- {i.label}: {', '.join(i.terms)}" for i in fit.interests)
    about = profile or "(no approved profile yet: judge from the interests only)"
    data = json.dumps([p.data for p in chunk], indent=1, ensure_ascii=False)
    corrected = (
        "The student has corrected earlier ratings. Learn from these (their rating is the truth):\n"
        f"{examples}\n\n"
        if examples
        else ""
    )
    return (
        f"{RULES}\n\nWhat the student is drawn to:\n{about}\n\n"
        f"Their interests (label: terms):\n{interests or '(none)'}\n"
        f"Topics they want to avoid: {', '.join(fit.exclusions) or '(none)'}\n\n"
        f"{corrected}{SCHEMA}\n\n{_untrusted_block(data)}"
    )


def parse_ratings(output: str, wanted: set[str]) -> dict[str, tuple[int, str]]:
    """``{id: (score, why)}`` for the valid entries of the model's JSON list."""
    entries = _parse_json_list(output)
    if entries is None:
        raise RateError("the answer was not the JSON list that was asked for")
    found: dict[str, tuple[int, str]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        pid, score, why = entry.get("id"), entry.get("score"), entry.get("why")
        if (
            not isinstance(pid, str)
            or pid not in wanted
            or pid in found
            or isinstance(score, bool)
            or not isinstance(score, int)
            or not 0 <= score <= 3
            or not isinstance(why, str)
        ):
            continue
        found[pid] = (score, squash(redact(why, ""))[:MAX_WHY].rstrip())
    return found


def rate_chunk(
    runner: Runner,
    profile: str | None,
    fit: FitConfig,
    chunk: Sequence[Person],
    examples: str = "",
) -> dict[str, tuple[int, str]]:
    try:
        output = runner(build_prompt(profile, fit, chunk, examples))
    except RunnerError as exc:
        raise RateError(str(exc)) from None
    return parse_ratings(output, {p.id for p in chunk})


# -- the pool -----------------------------------------------------------------------------------

Outcome = dict[str, tuple[int, str]] | RateError


def _pool(
    tasks: Sequence[tuple[str, Sequence[Person]]],
    work: Callable[[str, Sequence[Person]], dict[str, tuple[int, str]]],
    workers: int,
) -> Iterator[tuple[str, Sequence[Person], Outcome]]:
    def one(model: str, chunk: Sequence[Person]) -> Outcome:
        try:
            return work(model, chunk)
        except RateError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(one, m, c): (m, c) for m, c in tasks}
        for done in as_completed(futures):
            model, chunk = futures[done]
            yield model, chunk, done.result()


def _chunks(people: Sequence[Person]) -> list[Sequence[Person]]:
    return [people[i : i + CHUNK] for i in range(0, len(people), CHUNK)]


def run_rating(
    people: Sequence[Person],
    fit: FitConfig,
    profile: str | None,
    make_runner: Callable[[str], Runner],
    store: RatingStore,
    *,
    mode: str,
    reference: str,
    candidate: str,
    workers: int,
    calibrate: int,
    limit: int | None,
    now: datetime,
    log: Callable[[str], None],
    examples: str = "",
) -> Report:
    """Rate the people whose rating is missing or out of date (at most ``limit``), ``workers``
    chunks at a time, saving after every chunk. ``mode``: a model alias or id, or ``auto``
    (``candidate`` calibrated against ``reference``)."""
    if mode == "auto":
        check_rate_pair(reference, candidate)
    pkey = profile_key(profile, fit)
    saved = store.load()
    pair = (reference, candidate)
    calibration = saved["calibration"] if saved["profile_key"] == pkey else None
    if calibration is not None and not _fits(calibration, pair):
        calibration = None  # another pair, or a choice outside the pair: calibrate again
    # A rating by another model counts as stale (rated again once). Auto accepts either model
    # of the pair, since its calibration may pick either; a named model also accepts the
    # current calibration's choice, so switching modes does not redo that work.
    models = {canonical_model(m) for m in (pair if mode == "auto" else (mode,))}
    if calibration is not None:
        models.add(canonical_model(str(calibration["chosen"])))

    def same_input(p: Person) -> bool:
        return bool(saved["ratings"].get(p.id, {}).get("key") == person_key(p, pkey))

    def by_model(p: Person) -> bool:
        return canonical_model(str(saved["ratings"][p.id].get("model"))) in models

    todo = [p for p in people if not (same_input(p) and by_model(p))]
    redo = sum(1 for p in todo if same_input(p))
    if redo:
        log(f"{redo} ratings were written by another model; rating them again")
    if limit is not None:
        todo = todo[:limit]
    report = Report()
    report.calibration = calibration
    if not todo:
        log("nothing to rate: every person is up to date")
        return report
    runners: dict[str, Runner] = {}
    pending: dict[str, Rating] = {}

    def runner(model: str) -> Runner:
        if model not in runners:  # one per model, so a wrapper's failure count is shared
            runners[model] = make_runner(model)
        return runners[model]

    def work(model: str, chunk: Sequence[Person]) -> dict[str, tuple[int, str]]:
        return rate_chunk(runner(model), profile, fit, chunk, examples)

    def commit(model: str, chunk: Sequence[Person], got: dict[str, tuple[int, str]]) -> None:
        by_id = {p.id: p for p in chunk}
        pending.update(
            {
                pid: {
                    "score": score,
                    "why": why,
                    "key": person_key(by_id[pid], pkey),
                    "model": model,
                    "kind": by_id[pid].kind,
                    "rated": now.isoformat(),
                }
                for pid, (score, why) in got.items()
            }
        )
        try:
            store.save(pending, model=model, profile_key=pkey)
        except Busy:
            log(f"results are held until the run lock is free ({len(pending)} waiting)")
            return
        report.rated += len(pending)
        pending.clear()

    def run_all(model: str, batch: Sequence[Person], total: int) -> None:
        done = 0
        for _, chunk, outcome in _pool([(model, c) for c in _chunks(batch)], work, workers):
            if isinstance(outcome, RateError):
                report.failed_chunks += 1
                log(f"a chunk of {len(chunk)} failed: {outcome}")
                continue
            commit(model, chunk, outcome)
            done += len(chunk)
            log(f"{model}: {done} of {total} people sent, {report.rated} rated")

    model = mode
    if mode == "auto":
        if calibration is not None:
            model = str(calibration["chosen"])
            log(f"using {model} (calibrated {calibration['date']})")
        else:
            model, calibration, todo = _calibrate(
                pair, todo, calibrate, work, commit, workers, store, pkey, now, log, report
            )
            report.calibration = calibration
    report.model = model
    run_all(model, todo, len(todo))
    if pending:
        try:
            store.save(pending, model=model, profile_key=pkey)
            report.rated += len(pending)
        except Busy:
            report.unsaved = len(pending)
            log(f"{len(pending)} ratings could not be saved (a run holds the lock); rerun to redo")
        pending.clear()
    return report


def _fits(calibration: dict[str, Any], pair: tuple[str, str]) -> bool:
    """True when ``calibration`` compared ``pair`` (reference, candidate; aliases count as
    their ids) and chose one of them."""
    want = tuple(canonical_model(m) for m in pair)
    had = (
        canonical_model(str(calibration["reference"])),
        canonical_model(str(calibration["candidate"])),
    )
    return had == want and canonical_model(str(calibration["chosen"])) in want


def _calibrate(
    pair: tuple[str, str],
    todo: list[Person],
    n: int,
    work: Callable[[str, Sequence[Person]], dict[str, tuple[int, str]]],
    commit: Callable[[str, Sequence[Person], dict[str, tuple[int, str]]], None],
    workers: int,
    store: RatingStore,
    pkey: str,
    now: datetime,
    log: Callable[[str], None],
    report: Report,
) -> tuple[str, dict[str, Any] | None, list[Person]]:
    """The candidate and the reference of ``pair`` (reference, candidate) on the same sample.
    Returns ``(model for the rest, calibration or None, the people still to rate)``; the
    reference's sample ratings are saved as they arrive."""
    ref, cand = pair
    sample = calibration_sample(todo, n)
    log(f"calibrating on {len(sample)} people: {cand} against {ref}")
    tasks = [(m, c) for c in _chunks(sample) for m in (cand, ref)]
    results: dict[str, dict[str, tuple[int, str]]] = {cand: {}, ref: {}}
    for model, chunk, outcome in _pool(tasks, work, workers):
        if isinstance(outcome, RateError):
            report.failed_chunks += 1
            log(f"calibration: a {model} chunk of {len(chunk)} failed: {outcome}")
            continue
        results[model].update(outcome)
        if model == ref:
            commit(ref, chunk, outcome)
    both = results[cand].keys() & results[ref].keys()
    rest = [p for p in todo if p.id not in results[ref]]
    if len(both) * 2 < len(sample) or not both:
        log(f"calibration could not compare enough people; using {ref}")
        return ref, None, rest
    high = [pid for pid in both if results[ref][pid][0] >= HIGH]
    misses = sum(1 for pid in high if results[cand][pid][0] < HIGH)
    chosen = cand if len(high) >= MIN_HIGH and misses <= MAX_MISSES else ref
    cal = {
        "n": len(both),
        "reference": ref,
        "candidate": cand,
        "candidate_misses": misses,
        "reference_high": len(high),
        "chosen": chosen,
        "date": now.date().isoformat(),
    }
    try:
        store.save({}, model=ref, profile_key=pkey, calibration=cal)
    except Busy:
        log("the calibration could not be saved (a run holds the lock)")
    log(f"calibration: {cand} missed {misses} of {len(high)} high ratings; using {chosen}")
    return chosen, cal, rest
