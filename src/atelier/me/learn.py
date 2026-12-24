"""The order of labs of equal fit, learned from your marks (docs/rating.md, "Learned from your marks").

A refresh calls ``learn_order`` while ``[learn] on = true`` in ``local/fit.toml``. It does nothing until
there are enough new marks on labs (moves in your own order, stars, own ratings, "not doing"). Then one
call, at most one a day, orders the labs of fit 5 and those of fit 4 against each other, with the marks as
examples, and says in at most five statements what they suggest. A fifth of what the marks imply is kept from
the model, and the order is used unless it is worse on that fifth than the order you have or a coin
(``taste.judge``). It breaks ties inside one fit and nothing else: no fit changes, and the labs you placed stay
where they are (``taste.steady``).

``local/me/learned.json`` holds the order in use, the one before it (for undo), the last test and what was
asked. The page's data gets the order and the counts; the statements are said by the private API alone
(``GET /api/me/learned``), because a model that read your reasons may repeat one. What you say about it (undo, a statement edited or deleted) is in the tracking state under
``learned`` (site/learned.js), which only the page writes: ``{"run:<id>": {at}}`` is an order you took
back, ``{"said:<id>": {at, was, text}}`` a statement in your words, or deleted when ``text`` is empty.
"""

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from atelier.collectors.discovery import Runner, RunnerError, _untrusted_block
from atelier.fit import FitConfig
from atelier.me.files import VERSION, read_json, set_aside, write_json
from atelier.me.ratings import RatingStore
from atelier.me.taste import (
    LEVELS,
    MIN_HELD,
    Lab,
    Mark,
    Pair,
    by_fit,
    draw,
    hold_out,
    implied,
    judge,
    listed,
    moved,
    read_labs,
    read_marks,
    sequence,
    steady,
)
from atelier.me.taste import unmatched as names_of_no_lab
from atelier.me.text import parse_object, redact, squash

FILE_NAME = "learned.json"
MIN_SHOWN = 5  # marks the model must have to learn from
MAX_MARKS = 60  # the newest marks it is shown
MAX_LABS = 300  # labs it is asked to order, best first; the others keep today's place
MAX_SAID = 5  # statements
MAX_WORDS = 140  # characters of one
STOP_AFTER = 3  # failed answers in a row, after which only new marks start it again
ALIKE = 0.6  # shared words from which two statements say the same thing
QUOTE = 4  # words in a row that make a statement a quote of something private

RULES = f"""One student keeps a list of university labs they may want to work in. Every lab has a fit from
1 to 5. Many labs have the same fit, and among those the list has no good order. Put the labs of fit 5 in the
order in which this student would most like to work there, best first, and then the labs of fit 4 in the same
way. Compare the labs with each other; do not score them one by one. Judge by what a lab works on now, not by
its prestige.

The student's marks are your examples. "put it right after A and before B" is a place they chose by hand, so
they like it less than A and more than B. A star, or that they would write to it, means that they like it, "put it aside" that they do not want
it, a rating of their own is the truth. The order must follow from the marks and from what the student is drawn
to; where they say nothing, use what a lab has in common with labs they marked.

Also write what the marks suggest about the student's taste, in at most {MAX_SAID} statements of at most
{MAX_WORDS} characters, the most telling first. Speak to the student in plain words that go on after "moved 9
labs:", for example "you put birdsong above traffic models". Each names the marks it rests on, and says nothing
the marks do not show. If they show nothing clear, write none. No links, addresses or numbers of marks in the
words. The student's reasons and what they wrote about themselves are private: Never repeat or quote them, not
even a few words; say what the marked labs have in common in words of your own. Do not search the web."""

SCHEMA = """Return ONLY this JSON object, with no prose before or after it:
{"fit_5": [the numbers "n" of all labs in the list "fit_5", best first],
 "fit_4": [the numbers "n" of all labs in the list "fit_4", best first],
 "learned": [{"says": "<statement>", "marks": ["M1", "M2"]}]}
Every number of a list stands in it exactly once, and no other number."""


class BadAnswer(ValueError):
    """The answer is not what was asked for; the message says why. Nothing is used of it."""


@dataclass(frozen=True)
class Example:
    code: str
    data: dict[str, str]
    short: str  # for the You page: "starred Echo Lab"


@dataclass(frozen=True)
class Learned:
    text: str  # one line for the log
    changed: bool = False  # the page must be written again


# -- the file --------------------------------------------------------------------------------------


def _empty() -> dict[str, Any]:
    return {
        "version": VERSION,
        "day": "",  # when a model was last asked
        "failed": 0,  # answers in a row that could not be used
        "tried": [],  # the marks there were at the last of them
        "seen": [],  # the marks an answer was tested with
        "runs": [],  # the order in use, then the one before it
        "test": None,
        "unmatched": [],  # names in ``[learn] liked`` that are no lab
    }


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _is_time(value: object) -> bool:
    try:
        return isinstance(value, str) and bool(datetime.fromisoformat(value))
    except ValueError:
        return False


def _sound_test(test: object) -> bool:
    return test is None or (
        isinstance(test, dict)
        and all(type(test.get(k)) is int for k in ("pairs", "labs", "learned", "today"))
        and type(test.get("used")) is bool
        and _is_time(test.get("at"))
    )


def _sound_run(run: object) -> bool:
    return (
        isinstance(run, dict)
        and isinstance(run.get("id"), str)
        and _is_time(run.get("at"))
        and type(run.get("moved")) is int
        and _strings(run.get("shown"))
        and isinstance(run.get("order"), dict)
        and all(k in map(str, LEVELS) and _strings(v) for k, v in run["order"].items())
        and isinstance(run.get("said"), list)
        and all(
            isinstance(s, dict)
            and all(isinstance(s.get(k), str) for k in ("id", "text"))
            and _strings(s.get("from"))
            for s in run["said"]
        )
    )


def _load(path: Path) -> dict[str, Any] | None:
    """The file's contents, empty when there is no file; None when it cannot be read."""
    raw = read_json(path)
    if raw is None:
        return None if path.exists() else _empty()
    sound = (
        isinstance(raw.get("day"), str)
        and isinstance(raw.get("failed"), int)
        and _strings(raw.get("tried"))
        and _strings(raw.get("seen"))
        and isinstance(raw.get("runs"), list)
        and all(_sound_run(r) for r in raw["runs"])
        and _sound_test(raw.get("test"))
        and _strings(raw.get("unmatched", []))
    )
    return raw if sound else None


def _replace(store: RatingStore, path: Path, was: Mapping[str, Any], now: dict[str, Any]) -> bool:
    """Write ``now`` under the run lock if the file still is what it ``was``; False when another refresh
    wrote it since. ``Busy`` when the lock cannot be had."""
    done = False

    def work() -> None:
        nonlocal done
        if _load(path) == was:
            write_json(path, now)
            done = True

    store.locked(work)
    return done


def _order_of(run: Mapping[str, Any] | None) -> dict[int, list[str]]:
    return {int(k): ids for k, ids in run["order"].items()} if run else {}


def _follow(run: Mapping[str, Any], labs: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """``run`` with the ids that ``labs`` (the page's records) have now."""
    now = {old: lab["id"] for lab in labs for old in lab.get("former_ids") or ()}
    order = {k: list(dict.fromkeys(now.get(i, i) for i in ids)) for k, ids in run["order"].items()}
    return {**run, "order": order}


def for_page(path: Path, labs: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    """What the page's data carries: the order in use and the one before it, and the last test, but no
    word of what was learned (``statements``); None when there is nothing, or the file cannot be read."""
    saved = _load(path)
    if saved is None or not (saved["runs"] or saved["test"] or saved.get("unmatched")):
        return None
    rows = list(labs)
    keep = ("id", "at", "moved", "order")
    runs = [{k: run[k] for k in keep} for run in (_follow(r, rows) for r in saved["runs"])]
    out = {"runs": runs, "test": saved["test"]}
    return {**out, "unmatched": len(saved["unmatched"])} if saved.get("unmatched") else out


def statements(path: Path) -> dict[str, list[dict[str, Any]]]:
    """What the private API says was learned: the statements of each order, by its id."""
    saved = _load(path)
    return {run["id"]: run["said"] for run in saved["runs"]} if saved else {}


def unmatched(path: Path) -> list[str]:
    """The names you gave under ``[learn] liked`` that match no lab, for the private API."""
    return list((_load(path) or {}).get("unmatched", []))


def note_unmatched(
    path: Path,
    *,
    payload: Mapping[str, Any],
    state: Mapping[str, Any],
    fit: FitConfig,
    store: RatingStore,
) -> bool:
    """Keep which of the names under ``[learn] liked`` match no lab, so that Status can say them. True when
    that changed, and the page must be written again."""
    saved = _load(path)
    names = names_of_no_lab(read_labs(payload, state.get("items") or {}), fit.learn.liked)
    if saved is None or names == saved.get("unmatched", []):
        return False
    return _replace(store, path, saved, {**saved, "unmatched": names})


# -- what you said about it --------------------------------------------------------------------------


def _said(state: Mapping[str, Any], kind: str) -> dict[str, Mapping[str, Any]]:
    entries = state.get("learned") or {}
    return {k.removeprefix(kind): v for k, v in entries.items() if k.startswith(kind)}


_LITTLE = """a about above after also always an and any are as at before below better by do does for from has
    have in into is it its labs lab like liked likes more most not of off on only or over prefer preferred prefers put
    rather than that the their them they to under want wants whose with work works you your"""
_SMALL = frozenset(_LITTLE.split())  # words that do not say what a statement is about


def _words(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", text.casefold())) - _SMALL


def alike(one: str, other: str) -> bool:
    """Do two statements speak of the same things, in whatever words between them?"""
    a, b = _words(one), _words(other)
    if not a or not b:
        return squash(one).casefold() == squash(other).casefold()
    return len(a & b) >= ALIKE * len(a | b)


def _plain(text: str) -> list[str]:
    """The words of ``text`` without accents, case or another width of letters."""
    bare = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.findall(r"\w+", bare.casefold())


def _runs(words: Sequence[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def quotes(text: str, private: Iterable[str]) -> bool:
    """Does ``text`` repeat something private: ``QUOTE`` words in a row, or all of a shorter one? One word is
    no quote: a reason like "birds" would forbid every statement about birds."""
    words = _plain(text)
    for one in map(_plain, private):
        n = min(QUOTE, len(one))
        if n > 1 and _runs(words, n) & _runs(one, n):
            return True
    return False


# -- the question --------------------------------------------------------------------------------------


def _clean(text: str, limit: int) -> str:
    return squash(redact(text))[:limit].rstrip()


def _list_words(name: str, labs: Iterable[Lab]) -> str:
    kind, _, what = name.partition(":")
    if kind == "field":
        return next((x.field_name for x in labs if x.field == what and x.field_name), "no field")
    return {"none": "all labs", "starred": "their starred labs"}.get(kind, what)


def examples(
    marks: Sequence[Mark], today: Sequence[Lab], home: str, held: Collection[str]
) -> list[Example]:
    """The marks as the model reads them, the newest first, without those on ``held`` labs, which are
    not named anywhere either."""
    by_id = {lab.id: lab for lab in today}
    out: list[Example] = []
    for m in marks:
        if m.lab in held or len(out) == MAX_MARKS:
            continue
        lab, name = by_id[m.lab], _clean(by_id[m.lab].name, 100)
        did, short = {
            "star": ("starred it", f"starred {name}"),
            "liked": ("said they would write to it", f"you would write to {name}"),
            "not doing": ("put it aside", f"put {name} aside"),
        }.get(m.kind, ("", ""))
        reason = ""
        if m.kind == "rating":
            did = f"rated it {lab.own} of 5" + (f"; its fit was {lab.ai}" if lab.ai else "")
            short, reason = f"rated {name} {lab.own}", _clean(m.why, 200)
        elif m.kind == "move":
            belongs = listed(m.list, home)
            moves = {x.lab: {"after": x.after, "at": x.at} for x in marks if x.list == m.list}
            row = [i for i in sequence([x.id for x in today if belongs(x)], moves) if i not in held]
            if m.lab not in row or len(row) == 1:
                continue
            at = row.index(m.lab)
            near = [
                f"{word} {json.dumps(_clean(by_id[row[n]].name, 100), ensure_ascii=False)}"
                for word, n in (("right after", at - 1), ("before", at + 1))
                if 0 <= n < len(row)
            ]
            did = f"in the list of {_list_words(m.list, today)}, put it " + " and ".join(near)
            short = f"placed {name}"
        code = f"M{len(out) + 1}"
        data = {
            "mark": code,
            "lab": name,
            "field": lab.field_name,
            "works_on": _clean(lab.line, 240),
            "did": did,
        }
        out.append(Example(code, {**data, "reason": reason} if reason else data, short))
    return out


def build_prompt(
    about: str,
    fit: FitConfig,
    rules: Iterable[Mapping[str, Any]],
    shown: Sequence[Example],
    lists: Mapping[int, Sequence[Lab]],
) -> str:
    """The one question. Labs stand in the order of a hash and under numbers of their own, so that the order
    in use does not show. Whatever a page or a model wrote is in the untrusted block, also the statements you
    deleted: a lab's page may have shaped them."""
    interests = "\n".join(f"- {i.label}: {', '.join(i.terms)}" for i in fit.interests)
    yours = [_clean(str(r["text"]), 200) for r in rules if r["text"]]
    wrong = [_clean(str(r["was"]), 200) for r in rules if not r["text"]]
    said = ""
    if yours:
        said += "\nThe student wrote these themselves. They are true, and win over the marks:\n"
        said += "\n".join(f"- {t}" for t in yours) + "\n"
    if wrong:
        said += '\nThe list "wrong" in the data holds statements about the student that they say are wrong.'
        said += " Do not say those or order by them.\n"
    n = 0
    data: dict[str, list[Any]] = {"marks": [x.data for x in shown]}
    if wrong:
        data["wrong"] = wrong
    for level, labs in lists.items():
        rows = data[f"fit_{level}"] = []
        for lab in labs:
            n += 1
            rows.append(
                {
                    "n": n,
                    "lab": _clean(lab.name, 100),
                    "field": lab.field_name,
                    "lead": _clean(", ".join(lab.leads[:3]), 100),
                    "undergraduates": lab.undergrads,
                    "works_on": _clean(lab.line, 240),
                }
            )
    body = "{" + ",\n".join(
        f'"{k}": [\n' + ",\n".join(json.dumps(r, ensure_ascii=False) for r in v) + "]"
        for k, v in data.items()
    )
    return (
        f"{RULES}\n\nWhat the student is drawn to:\n{redact(about) or '(nothing written yet)'}\n\n"
        f"Their interests (label: terms):\n{interests or '(none)'}\n"
        f"Topics they want to avoid: {', '.join(fit.exclusions) or '(none)'}\n{said}\n"
        f"{SCHEMA}\n\n{_untrusted_block(body + '}')}"
    )


# -- the answer ------------------------------------------------------------------------------------------


def _numbers(value: object, first: int, count: int, name: str) -> list[int]:
    if not isinstance(value, list) or not all(type(v) is int for v in value):
        raise BadAnswer(f"{name} is not a list of numbers")
    if sorted(value) != list(range(first, first + count)):
        raise BadAnswer(f"{name} does not hold every lab of the list exactly once")
    return value


def _statement(raw: object, codes: Mapping[str, str]) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.keys() != {"says", "marks"}:
        raise BadAnswer("a statement has other parts than its words and its marks")
    text, marks = raw["says"], raw["marks"]
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_WORDS:
        raise BadAnswer("a statement is empty or too long")
    if redact(text) != text:
        raise BadAnswer("a statement holds an address, a link or a phone number")
    if not _strings(marks) or not marks or len(set(marks)) < len(marks):
        raise BadAnswer("a statement does not name its marks")
    if not codes.keys() >= set(marks):
        raise BadAnswer("a statement names a mark there is none of")
    text = squash(text).rstrip(".")
    sid = hashlib.sha256(text.casefold().encode()).hexdigest()[:12]
    return {"id": sid, "text": text, "from": [codes[m] for m in marks]}


def parse_answer(
    output: str, lists: Mapping[int, Sequence[Lab]], shown: Sequence[Example]
) -> tuple[dict[int, list[str]], list[dict[str, Any]]]:
    """The order (fit -> lab ids) and the statements. Anything that is not exactly what was asked for makes
    the whole answer a ``BadAnswer``."""
    wanted = {*(f"fit_{level}" for level in lists), "learned"}
    raw = parse_object(output, wanted)
    if raw is None or raw.keys() != wanted:
        raise BadAnswer("the answer is not the object that was asked for")
    order: dict[int, list[str]] = {}
    first = 1
    for level, labs in lists.items():
        name = f"fit_{level}"
        numbers = _numbers(raw[name], first, len(labs), name)
        order[level] = [labs[n - first].id for n in numbers]
        first += len(labs)
    said = raw["learned"]
    if not isinstance(said, list) or len(said) > MAX_SAID:
        raise BadAnswer(f"the statements are not a list of at most {MAX_SAID}")
    found = [_statement(s, {x.code: x.short for x in shown}) for s in said]
    if len({s["id"] for s in found}) < len(found):
        raise BadAnswer("a statement is said twice")
    return order, found


# -- one refresh -----------------------------------------------------------------------------------------


def learn_order(
    path: Path,
    *,
    payload: Mapping[str, Any],
    state: Mapping[str, Any],
    fit: FitConfig,
    about: str,
    make_runner: Callable[[], Runner],
    model: str,
    store: RatingStore,
    now: datetime,
) -> Learned:
    """Look at the marks since the last time and, when there are enough, ask once and test the answer.
    ``payload`` is the page's data as this refresh wrote it, ``state`` the tracking state. ``Busy`` when
    another command holds the run lock; then nothing was asked."""
    saved = _load(path)
    today = str(now.date())
    if saved is None:  # a day that cannot be read is a day that is used up

        def aside() -> None:
            set_aside(path, now)
            write_json(path, {**_empty(), "day": today})

        store.locked(aside)
        return Learned(
            f"{path.name} could not be read and was moved aside; nothing was asked", True
        )
    on_disk = saved
    saved = {**saved, "runs": [_follow(r, payload.get("labs") or ()) for r in saved["runs"]]}
    home = str(payload.get("home") or "")
    labs = read_labs(payload, state.get("items") or {})
    marks = read_marks(labs, state, fit.learn.liked)
    keys = {m.key for m in marks}
    new, after = len(keys - set(saved["seen"])), fit.learn.after
    if new < after:
        return Learned(f"{new} new marks on labs; it learns from {after}")
    if saved["day"] == today:
        return Learned("a model was asked today already")
    if saved["failed"] >= STOP_AFTER and len(keys - set(saved["tried"])) < after:
        return Learned(f"{saved['failed']} answers in a row were no use; it waits for new marks")

    undone = _said(state, "run:")
    active = next((r for r in saved["runs"] if r["id"] not in undone), None)
    in_use = _order_of(active)
    on_page = by_fit(labs, in_use)
    held = hold_out(implied(on_page, marks, home), active["shown"] if active else ())
    # what you rated yourself and is held back stands at the AI's fit, as if you had not
    rated = {m.lab for m in marks if m.kind == "rating"} & held
    blind = by_fit([replace(x, fit=x.ai) if x.id in rated else x for x in labs], in_use)
    aside_ids = {m.lab for m in marks if m.kind == "not doing"} - held
    asked = [x for x in blind if x.fit in LEVELS and x.id not in aside_ids][:MAX_LABS]
    lists = {v: sorted((x for x in asked if x.fit == v), key=lambda x: draw(x.id)) for v in LEVELS}
    level = {x.id: x.fit for x in asked if x.fit}
    pairs = [
        p
        for p in implied(on_page, marks, home)
        if p.by in held and p.better in level and level[p.better] == level.get(p.worse)
    ]
    shown = examples(marks, on_page, home, held)
    if len({p.by for p in pairs}) < MIN_HELD or len(shown) < MIN_SHOWN:
        count = len({m.lab for m in marks})
        return Learned(f"{count} labs have marks, too few to test an order; nothing was asked")

    rules = list(_said(state, "said:").values())
    prompt = build_prompt(about, fit, rules, shown, lists)
    runner = make_runner()
    # The day is used up, and the call counts as a failure, before it is made: only a tested answer that
    # is saved takes that back, whatever else happens on the way.
    asked_for = {
        **saved,
        "day": today,
        "failed": saved["failed"] % STOP_AFTER + 1,
        "tried": sorted(keys),
    }
    if not _replace(store, path, on_disk, asked_for):
        return Learned("another refresh asked meanwhile")
    try:
        order, said = parse_answer(runner(prompt, step="learned order"), lists, shown)
    except (RunnerError, BadAnswer) as exc:
        return Learned(f"nothing changed: {exc}")

    # What is tested is the order the page will use. A lab with a held back rating has no place in it (your
    # rating decides its fit); its pairs are tested on the same order made as if you had not rated it.
    fits = {x.id: x.fit for x in labs}
    unrated = steady(order, blind, marks, home)
    for v, ids in order.items():
        ids[:] = [i for i in ids if fits[i] == v]
        for n, lab in enumerate(x for x in on_page if x.fit == v):
            if lab.id not in ids:  # not asked about at this fit: it keeps its number
                ids.insert(n, lab.id)
    order = steady(order, on_page, marks, home)

    def right(p: Pair) -> bool:
        ids = (unrated if p.by in rated else order)[level[p.better]]
        return ids.index(p.better) < ids.index(p.worse)

    place = {x.id: n for n, x in enumerate(asked)}
    test = judge(pairs, right, lambda p: place[p.better] < place[p.worse])
    was = {v: [x.id for x in on_page if x.id in set(ids)] for v, ids in order.items()}
    count = sum(moved(was[v], order[v]) for v in order)
    used = test.passes and count > 0
    saved = {**asked_for, "failed": 0, "tried": [], "seen": sorted(keys)}
    saved["test"] = {**asdict(test), "at": now.isoformat(), "model": model, "used": used}
    del saved["test"]["passes"]
    if used:
        private = [about, *(m.why for m in marks), *(str(r["text"]) for r in rules)]
        kept = [
            s
            for s in said
            if not quotes(s["text"], private)
            and not any(alike(s["text"], str(r[k])) for r in rules for k in ("was", "text") if r[k])
        ]
        run = {
            "id": hashlib.sha256(now.isoformat().encode()).hexdigest()[:12],
            "at": now.isoformat(),
            "moved": count,
            "order": {str(v): ids for v, ids in order.items()},
            "said": kept,
            "shown": sorted({m.lab for m in marks} - held),
        }
        saved["runs"] = [run, *([active] if active else [])]
    if not _replace(store, path, asked_for, saved):
        return Learned("another refresh asked meanwhile; this answer is not used")
    numbers = (
        f"right on {test.learned} of {test.pairs} held back pairs, today's order on {test.today}"
    )
    return Learned(f"{f'moved {count} labs' if used else 'nothing changed'}: {numbers}", True)
