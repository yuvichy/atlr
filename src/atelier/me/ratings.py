"""``local/me/ratings.json``: one rating (0 to 3, a short why) per person, keyed by the content
the rating was made from, so a rerun only rates what changed. The facts about each program
(``atelier.program_facts``) stand beside its rating, under ``facts``.

Saves go through ``RatingStore.save``: under the run lock (injected, so this module does not
depend on the pipeline), the file is read fresh and only the given people's entries are
replaced, so a second rating process or an interrupted run never loses the other's results.
A busy lock is retried a few times, then ``Busy`` is raised and the caller keeps the results.
A file that is there and cannot be read is never written over: it is moved aside and ``Damaged``
says so."""

import contextlib
import re
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import AbstractContextManager
from datetime import date, datetime
from pathlib import Path
from typing import Any

from atelier.me.files import VERSION, read_json, set_aside, write_json
from atelier.program_facts import merge, valid_entry

Rating = dict[str, Any]
_KEEP: Any = object()
SIGNALS = ("frontier", "cross_field", "public_presence", "builds_things")
# the roles stored on disk (older code drops any entry with another one, so this never grows).
# A role the text does not back (one paper title, or "studies AI" for work where AI is not the
# object of study) is stored as the rater gave it with ``role_unbacked: true`` and exported as
# "uncertain": the site shows no role label but keeps the person under the default "Any AI"
# filter, so an unbacked role never hides anyone.
AI_ROLES = ("builds_ai", "studies_ai", "uses_ai", "none")
UNCERTAIN = "uncertain"
FIELDS = (
    "CS",
    "Statistics/Data Science",
    "Economics/Business",
    "Neuroscience",
    "Physics",
    "Chemistry/Materials",
    "Biology/Medicine",
    "Math",
    "Philosophy/Humanities",
    "Social Science",
    "Policy/Law",
    "Art/Design",
    "Other",
)
# A calibration from before the pair was saved (haiku_misses, sonnet_high) lacks "reference"
# and "candidate", so it is dropped and ``me rate --model auto`` calibrates the current pair.
CALIBRATION_KEYS = (
    "n",
    "reference",
    "candidate",
    "candidate_misses",
    "reference_high",
    "chosen",
    "date",
)

_WHAT = r"(?:works?|research|projects?|papers?|publications?|description|details|information|text)"
# "No"/"no", never "NO": "the NO project" (nitric oxide) is research, not an admission
_NO = r"(?-i:[Nn]o)"
_NO_WORK = re.compile(
    rf"\b{_NO} (?:specific |actual |concrete |research |further )?(?:described |listed |stated )?{_WHAT}\b"
    rf"|\b{_NO} {_WHAT} (?:is |are |was |were )?(?:described|given|listed|stated|provided)\b"
    rf"|\bwithout (?:any )?(?:described |specific )?{_WHAT}\b|\bwithout details\b"
    r"|\b(?:does not|doesn't|do not|don't) describe\b"
    rf"|\b{_NO} description\b"
    r"|\b(?:text|listing|entry|page) (?:gives|names|lists) (?:only|no)\b"
    r"|\b(?:listed|appears) only\b",
    re.IGNORECASE,
)


def says_no_work(why: str) -> bool:
    """True when a why justifies itself by the text describing no work ("a roster entry
    whose page names no project"): absence of evidence, not a judgement of the work."""
    return bool(_NO_WORK.search(why))


_THIN = re.compile(
    r"\bthin,? (?:(?:topic |text |listing |directory )?(?:evidence|text|listing|record"
    r"|description)|uncertain)\b"
    r"|\b(?:details|evidence|text|information) (?:is|are) thin\b"
    r"|\buncertain (?:rating|fit|score|link|match)\b"
    rf"|\b{_NO} (?:specific |concrete |named |described |particular )?projects?\b"
    r"|\bnames no (?:specific |concrete |particular )?(?:projects?|papers?)\b",
    re.IGNORECASE,
)


def says_thin(why: str) -> bool:
    """True when a why admits its own evidence is thin: "a thin, uncertain rating", "the text
    names no specific project". Such a rating is not enough public information, whatever its
    score. ("Atomically thin, layered films", "uncertainty" and "the NO project" are research,
    not admissions.)"""
    return says_no_work(why) or bool(_THIN.search(why))


# words that make AI the object of study (its risks, rules, people, effects), as against work
# that only uses or builds a model
_ABOUT_AI = re.compile(
    r"\b(?:safe\w*|risks?|polic(?:y|ies)|laws?|legal|regulat\w*|govern\w*|ethic\w*|fair\w*"
    r"|bias\w*|disparit\w*|discriminat\w*|human\w*|people|social\w*|societ\w*|interaction\w*"
    r"|hci|trust\w*|audit\w*|interpretab\w*|explain\w*|explanation\w*|align\w*|evaluat\w*"
    r"|benchmark\w*|impacts?|labou?r|workers?|philosoph\w*|minds?|moral\w*|decept\w*|secur\w*"
    r"|privacy|adversarial|harms?|elections?|democra\w*|persua\w*|misinformation|disinformation"
    r"|education\w*|existential|agi|race|accountab\w*|transparen\w*|oversight|cognit\w*"
    r"|users?|adoption|politic\w*|journalis\w*|creativ\w*|culture|slop)\b",
    re.IGNORECASE,
)


# AI named as a thing in the world (what a study of AI is about), as against a model class
_AI_OBJECT = re.compile(
    r"\b(?:ai|artificial intelligence|llms?|(?:large )?language models?|chatbots?|chatgpt"
    r"|gpt\w*|generative|robots?|robotic|(?:voice )?assistants?|algorithm\w*|automat\w*)\b",
    re.IGNORECASE,
)


def names_ai(text: str) -> bool:
    """True when ``text`` names AI as a thing ("AI Umpires", "chatbots", "algorithmic")."""
    return bool(_AI_OBJECT.search(text))


def about_ai(text: str) -> bool:
    """True when ``text`` (an ``ai_evidence`` phrase) can make AI the object of study, as
    "studies_ai" requires: it names AI as a thing in the world ("how Medicare should pay for
    AI", "chatbot performance") or a question about it ("existential risk", "disparities").
    "Lattice gauge methods for wide neural network models" and "blow-up rates in the
    diffusion model" do neither: that is ML theory or another field's model, not a study of AI."""
    return bool(_ABOUT_AI.search(text) or _AI_OBJECT.search(text))


def doubtful_study(entry: dict[str, Any]) -> bool:
    """A "studies_ai" rating whose evidence does not make AI the object of study."""
    evidence = str(entry.get("ai_evidence") or "") or str(entry.get("why") or "")
    return entry.get("ai_role") == "studies_ai" and not about_ai(evidence)


class Busy(Exception):
    """The run lock is held by another command."""


class Damaged(ValueError):
    """The ratings file was there and could not be read. Nothing was written over it."""


SECTIONS = ("ratings", "evidence", "facts", "tried")


def _is_damaged(path: Path) -> bool:
    raw = read_json(path)
    if raw is None:
        return path.exists()
    return any(not isinstance(raw.get(name) or {}, dict) for name in SECTIONS)


def keep_damaged(path: Path, now: datetime) -> str | None:
    """Move a ratings file that cannot be read aside, under a name with the time, and return what
    to tell the user; None when there is no file or it can be read. Call it under the run lock."""
    if not _is_damaged(path):
        return None
    try:
        where = f"it is kept as {set_aside(path, now).name}"
    except OSError as exc:
        where = f"it could not be moved aside ({type(exc).__name__})"
    return (
        f"Ratings: {path.name} could not be read; {where}. Nothing was rated or written. Put a "
        "good copy in its place, or the ratings start again from none."
    )


def _valid(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("score"), int)
        and not isinstance(entry.get("score"), bool)
        and 0 <= entry["score"] <= 3
        and isinstance(entry.get("why"), str)
        and isinstance(entry.get("key"), str)
    )


def _valid_fit(entry: dict[str, Any]) -> bool:
    """A fit of 1-5, or null together with ``insufficient: true`` (the text described no work)."""
    fit = entry.get("fit")
    if entry.get("insufficient") is True:
        return fit is None
    return isinstance(fit, int) and not isinstance(fit, bool) and 1 <= fit <= 5


def _closeness_ok(value: object) -> bool:
    return value is None or (
        isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100
    )


def _was_ok(entry: dict[str, Any]) -> bool:
    """``was`` (the fit before the last move) is absent, null or 1 to 5."""
    was = entry.get("was")
    return was is None or (isinstance(was, int) and not isinstance(was, bool) and 1 <= was <= 5)


def _valid_evidence(entry: object) -> bool:
    if not (
        isinstance(entry, dict)
        and _valid_fit(entry)
        and isinstance(entry.get("why"), str)
        and isinstance(entry.get("key"), str)
        and isinstance(entry.get("signals"), dict)
        and entry.get("ai_role") in AI_ROLES
        and isinstance(entry.get("ai_evidence"), str)
        and isinstance(entry.get("fields"), list)
        and (0 if entry.get("insufficient") is True else 1) <= len(entry["fields"]) <= 3
        and all(f in FIELDS for f in entry["fields"])
        and isinstance(entry.get("thread"), str | None)
        and _closeness_ok(entry.get("closeness"))
        and isinstance(entry.get("role_unbacked", False), bool)
        and _was_ok(entry)
    ):
        return False
    sigs = entry["signals"]
    return all(
        isinstance(sigs.get(k), dict)
        and isinstance(sigs[k].get("value"), bool)
        and isinstance(sigs[k].get("evidence"), str)
        for k in SIGNALS
    )


def _calibration(raw: object) -> dict[str, Any] | None:
    if isinstance(raw, dict) and all(k in raw for k in CALIBRATION_KEYS):
        return {k: raw[k] for k in CALIBRATION_KEYS}
    return None


def _normalised(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    ratings = raw.get("ratings")
    evidence = raw.get("evidence")
    tried = raw.get("tried")  # {person id: when a re-rate last failed or was rejected}
    facts = raw.get("facts")
    return {
        "evidence": {
            str(pid): entry
            for pid, entry in (evidence.items() if isinstance(evidence, dict) else [])
            if _valid_evidence(entry)
        },
        "evidence_key": raw.get("evidence_key")
        if isinstance(raw.get("evidence_key"), str)
        else None,
        "version": VERSION,
        "model": raw.get("model") if isinstance(raw.get("model"), str) else None,
        "profile_key": raw.get("profile_key") if isinstance(raw.get("profile_key"), str) else None,
        "calibration": _calibration(raw.get("calibration")),
        "ratings": {
            str(pid): entry
            for pid, entry in (ratings.items() if isinstance(ratings, dict) else [])
            if _valid(entry)
        },
        "facts": {
            str(pid): entry
            for pid, entry in (facts.items() if isinstance(facts, dict) else [])
            if valid_entry(entry)
        },
        "tried": {
            str(pid): at
            for pid, at in (tried.items() if isinstance(tried, dict) else [])
            if isinstance(at, str)
        },
    }


def _with_was(old: dict[str, Any], results: dict[str, Rating], field: str) -> dict[str, Rating]:
    """``results`` with ``was`` on every rating whose ``field`` differs from the one it replaces
    (the older value, None for "not enough public info"). A first rating has none, and a rating
    that stayed the same loses the mark of an earlier move."""
    out: dict[str, Rating] = {}
    for pid, entry in results.items():
        before = old.get(pid)
        moved = before is not None and before.get(field) != entry.get(field)
        kept = {k: v for k, v in entry.items() if k != "was"}
        out[pid] = {**kept, "was": before.get(field)} if before and moved else kept
    return out


MOVED_MAX = 200


def moved(store: dict[str, Any], ids: Collection[str]) -> dict[str, Any] | None:
    """Who the last rating run that moved anyone moved, for "what moved" on You: ``{at, count,
    people: [{id, was, now, why}]}`` of 1 to 5 fits, biggest moves first, only people in
    ``ids``. None when nothing has moved since moves are recorded."""
    found = [
        (str(e.get("rated") or ""), pid, e)
        for pid, e in store["evidence"].items()
        if "was" in e and pid in ids
    ]
    if not found:
        return None
    day = max(at for at, _, _ in found)[:10]
    rows = [
        {"id": pid, "was": e["was"], "now": e["fit"], "why": e["why"]}
        for at, pid, e in found
        if at[:10] == day
    ]
    rows.sort(key=lambda r: (-abs((r["now"] or 0) - (r["was"] or 0)), -(r["now"] or 0), r["id"]))
    return {"at": max(at for at, _, _ in found), "count": len(rows), "people": rows[:MOVED_MAX]}


class RatingStore:
    def __init__(
        self,
        path: Path,
        lock: Callable[[], AbstractContextManager[None]],
        *,
        sleep: Callable[[float], None] = time.sleep,
        attempts: int = 5,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.path = path
        self.lock = lock
        self.sleep = sleep
        self.attempts = attempts
        self.clock = clock

    def load(self) -> dict[str, Any]:
        return _normalised(read_json(self.path))

    def locked(self, work: Callable[[], None]) -> None:
        """Do ``work`` under the run lock, retrying while another command holds it."""
        for attempt in range(self.attempts):
            try:
                with self.lock():
                    work()
                return
            except Busy:
                if attempt == self.attempts - 1:
                    raise
                self.sleep(1.0)

    def _keep(self) -> None:
        said = keep_damaged(self.path, self.clock())
        if said is not None:
            raise Damaged(said)

    def check(self) -> None:
        """Before anything is asked of a model: raise ``Damaged`` when the file cannot be read."""
        if _is_damaged(self.path):
            self.locked(self._keep)

    def _change(self, change: Callable[[dict[str, Any]], None]) -> None:
        """Apply ``change`` to the file's contents under the run lock, retrying while busy."""

        def work() -> None:
            self._keep()
            disk = self.load()
            change(disk)
            write_json(self.path, disk)

        self.locked(work)

    def save(
        self,
        results: dict[str, Rating],
        *,
        model: str,
        profile_key: str,
        calibration: dict[str, Any] | None = _KEEP,
        facts: Mapping[str, dict[str, Any]] | None = None,
    ) -> None:
        """Merge ``results`` (person id -> rating) into the file. ``calibration`` replaces the
        saved one when given; otherwise it is kept only while ``profile_key`` is unchanged.
        ``facts`` (program id -> entry) are what the same answers said about programs; what was
        read on a program's pages stands (``program_facts.merge``)."""

        def change(disk: dict[str, Any]) -> None:
            if calibration is not _KEEP:
                disk["calibration"] = calibration
            elif disk["profile_key"] != profile_key:
                disk["calibration"] = None
            disk["ratings"].update(results)
            for pid, entry in (facts or {}).items():
                disk["facts"][pid] = merge(disk["facts"].get(pid), entry)
            disk["model"], disk["profile_key"] = model, profile_key

        self._change(change)

    def save_facts(self, entries: Mapping[str, dict[str, Any]]) -> None:
        """Put judged facts (program id -> entry) in the file, over what was there."""
        self._change(lambda disk: disk["facts"].update(entries))

    def save_evidence(self, results: dict[str, Rating], *, model: str, rubric_key: str) -> None:
        """Merge evidence ratings (``{fit, why, signals, key, model, rated}``) into the file,
        under the run lock, leaving the older 0-3 ratings alone. A saved rating clears its
        person's ``tried`` date and, when the fit changed, keeps the older one as ``was``."""

        def change(disk: dict[str, Any]) -> None:
            disk["evidence"].update(_with_was(disk["evidence"], results, "fit"))
            disk["evidence_key"] = rubric_key
            for pid in results:
                disk["tried"].pop(pid, None)

        self._change(change)

    def note_tried(self, ids: Iterable[str], *, at: str) -> None:
        """Remember that rating ``ids`` was tried ``at`` (ISO time) and gave nothing to save
        (the answer was rejected or the chunk failed), so a refresh does not ask again at once."""
        wanted = list(ids)

        def change(disk: dict[str, Any]) -> None:
            disk["tried"].update(dict.fromkeys(wanted, at))

        self._change(change)


class DayCount:
    """How many programs the refreshes of one day asked a model about, at most ``limit``: a small
    file beside the ratings. They are counted before they are asked, under the run lock, so two
    refreshes, or one that is killed, never ask for more. A file that cannot be read counts as a
    day that is used up."""

    def __init__(self, path: Path, store: RatingStore, limit: int) -> None:
        self.path = path
        self.store = store
        self.limit = limit

    def _asked(self, day: date) -> int:
        raw = read_json(self.path)
        if raw is None:
            return self.limit if self.path.exists() else 0
        asked = raw.get("asked")
        return asked if raw.get("day") == str(day) and isinstance(asked, int) else 0

    def _add(self, n: int, day: date) -> int:
        added = 0

        def work() -> None:
            nonlocal added
            before = self._asked(day)
            after = max(0, min(before + n, max(before, self.limit)))
            added = after - before
            write_json(self.path, {"version": VERSION, "day": str(day), "asked": after})

        self.store.locked(work)
        return added

    def take(self, n: int, day: date) -> int:
        """How many of ``n`` programs may be asked about now; they count as asked. Raises ``Busy``
        while another command holds the run lock."""
        return self._add(n, day)

    def give_back(self, n: int, day: date) -> None:
        """``n`` of them were not asked about after all."""
        with contextlib.suppress(Busy):  # they stay counted: too few asked, never too many
            self._add(-n, day)


def _shown_insufficient(e: dict[str, Any]) -> bool:
    """Insufficient, or an old (pre-``insufficient``) low score whose why only says the text
    described no work: shown as "not enough public info" until it is rated again."""
    if "insufficient" in e:
        return e["insufficient"] is True
    return e["fit"] <= 2 and says_no_work(e["why"])


def export_evidence(path: Path) -> dict[str, dict[str, Any]]:
    """What the site data carries: ``{person id: {fit, insufficient, why, signals, ai_role,
    ai_evidence, fields, thread, closeness, model, rated}}``; ``fit`` is null and ``insufficient`` true when
    there was not enough public information; ``thread`` and ``closeness`` are null for a rating
    made before they existed; a role the text did not back (``role_unbacked``) and a
    "studies_ai" role whose evidence does not make AI the object of study are exported as
    "uncertain"."""
    return {
        pid: {
            "fit": None if _shown_insufficient(e) else e["fit"],
            "insufficient": _shown_insufficient(e),
            "why": e["why"],
            "signals": e["signals"],
            "ai_role": UNCERTAIN
            if e.get("role_unbacked") is True or doubtful_study(e)
            else e["ai_role"],
            "ai_evidence": e["ai_evidence"],
            "fields": e["fields"],
            "thread": e.get("thread"),
            "closeness": e.get("closeness"),
            "model": e.get("model"),
            "rated": e.get("rated"),
        }
        for pid, e in _normalised(read_json(path))["evidence"].items()
    }


def export_facts(path: Path) -> dict[str, dict[str, Any]]:
    """What the site build judges programs by: ``{program id: entry}`` (``program_facts``)."""
    found: dict[str, dict[str, Any]] = _normalised(read_json(path))["facts"]
    return found


def export_ratings(path: Path) -> dict[str, dict[str, Any]]:
    """What the site data carries: ``{person id: {score, why}}``."""
    return {
        pid: {"score": e["score"], "why": e["why"]}
        for pid, e in _normalised(read_json(path))["ratings"].items()
    }
