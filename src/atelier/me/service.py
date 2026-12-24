"""What the site's "Your materials" section and ``atelier me`` share: the uploaded materials, the
suggest and rate background jobs (one of each at a time, each in a thread), and applying
suggestions to ``fit.toml``. Everything outside the folder (the ``claude`` runner, the people to
rate, regenerating the site, the run lock) is injected, so this module is testable with fakes
and never imports the server."""

import contextlib
import json
import secrets
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Any

from atelier.collectors.discovery import Runner, RunnerError
from atelier.fit import load_fit
from atelier.me.about import confirm_about, read_about
from atelier.me.areas import areas_text, ensure_areas, load_areas, whole_names
from atelier.me.corrections import (
    CORRECTIONS_SOURCE,
    Correction,
    build_correction_prompt,
    examples_block,
    lines_for,
    parse_correction_items,
)
from atelier.me.evidence import (
    EvidencePerson,
    count_insufficient,
    distribution,
    load_rubric,
    run_evidence,
    select_people,
)
from atelier.me.fitedit import Edit, apply_edits
from atelier.me.learn import FILE_NAME as LEARNED_FILE
from atelier.me.learn import learn_order, note_unmatched, statements, unmatched
from atelier.me.materials import Materials
from atelier.me.rate import Person, approved_profile, judged_text, programs_due, run_rating
from atelier.me.ratings import Busy, DayCount, RatingStore, moved
from atelier.me.suggest import (
    SuggestError,
    Suggestions,
    carry_dismissed,
    load_suggestions,
    save_suggestions,
    suggest,
)
from atelier.model_config import Models
from atelier.program_facts import clean_record, interests_key, make_entry, text_key

DEFAULT_WORKERS = 8
DEFAULT_CALIBRATE = 40
DAY_LIMIT = 200  # programs the refreshes of one day may ask about
STOP_AFTER = 3  # failed answers in a row, after which a refresh asks no more
RunnerFor = Callable[[str], Runner | None]


class MeError(ValueError):
    """A request that cannot be served; the message says why, in words for the page."""


class MeService:
    def __init__(
        self,
        root: Path,
        *,
        fit_path: Path,
        runner_for: RunnerFor,
        people: Callable[[], Sequence[Person]],
        tiers: Callable[[], dict[str, int]],
        refresh: Callable[[], dict[str, int]],
        lock: Callable[[], AbstractContextManager[None]],
        clock: Callable[[], datetime] = datetime.now,
        workers: int = DEFAULT_WORKERS,
        calibrate: int = DEFAULT_CALIBRATE,
        corrections: Callable[[], list[Correction]] = list,
        evidence_people: Callable[[], Sequence[EvidencePerson]] = list,
        evidence_waiting: Callable[[], int] = lambda: 0,
        rubric_files: Sequence[Path] = (),
        areas_path: Path | None = None,
        summary_path: Path | None = None,
        models: Models | None = None,
    ) -> None:
        self.summary_path = summary_path
        self.models = models or Models()
        self.areas_path = areas_path
        self.evidence_people = evidence_people
        self.evidence_waiting = evidence_waiting
        self.rubric_files = tuple(rubric_files)
        self.root = root
        self.fit_path = fit_path
        self.runner_for = runner_for
        self.people = people
        self.tiers = tiers
        self.refresh = refresh
        self.clock = clock
        self.workers = workers
        self.calibrate = calibrate
        self.corrections = corrections
        self.materials = Materials(root, clock=clock)
        self.store = RatingStore(root / "ratings.json", lock, clock=clock)
        self.token = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._fit_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._jobs: dict[str, dict[str, Any]] = {
            "suggest": {"running": False, "error": None},
            "rate": {"running": False, "error": None, "message": None},
        }

    # -- reading --

    @property
    def _suggestions_path(self) -> Path:
        return self.root / "suggestions.json"

    def state(self) -> dict[str, Any]:
        ratings = self.store.load()
        ids = {p.id for p in self.people()}
        with self._lock:
            jobs = {name: dict(job) for name, job in self._jobs.items()}
        return {
            "token": self.token,
            "materials": self.materials.listing(),
            "suggestions": load_suggestions(self._suggestions_path),
            "about": read_about(self.root, self.summary_path) if self.summary_path else None,
            "areas": self._areas(),
            "moved": moved(ratings, ids),
            "ratings_summary": {
                "rated": len(ids & ratings["ratings"].keys()),
                "total": len(ids),
                "model": ratings["model"],
                "running": jobs["rate"]["running"],
                "calibration": ratings["calibration"],
            },
            "jobs": jobs,
        }

    def _areas(self) -> dict[str, Any] | None:
        """The interest areas the ratings use, as Settings lists them (None: no file yet)."""
        found = load_areas(self.areas_path) if self.areas_path else None
        if found is None or self.areas_path is None:
            return None
        found = whole_names(found, self.areas_path.with_name("fit-profile.md"))
        return {k: found[k] for k in ("areas", "not_interested")}

    def confirm(self, key: str) -> dict[str, Any]:
        """Your word that the summary the page showed (``key``) is right."""
        if self.summary_path is None:
            raise MeError("there is no summary to confirm")
        return confirm_about(self.root, self.summary_path, key, self.clock())

    # -- jobs --

    def _start(self, name: str, work: Callable[[], str | None]) -> bool:
        with self._lock:
            if self._jobs[name]["running"]:
                return False
            self._jobs[name].update(running=True, error=None)
            if name == "rate":
                self._jobs[name]["message"] = "starting"

        def run() -> None:
            error: str | None = None
            message: str | None = None
            try:
                message = work()
            except (MeError, SuggestError, ValueError, OSError) as exc:
                error = str(exc)
            except Exception as exc:  # noqa: BLE001 - a job must always end
                error = f"unexpected: {type(exc).__name__}"
            with self._lock:
                self._jobs[name].update(running=False, error=error)
                if name == "rate" and message is not None:
                    self._jobs[name]["message"] = message

        thread = threading.Thread(target=run, daemon=True)
        self._threads.append(thread)
        thread.start()
        return True

    def wait(self) -> None:
        """Block until every started job has ended (tests and the CLI)."""
        for thread in self._threads:
            thread.join(30)

    def _runner(self, model: str) -> Runner:
        runner = self.runner_for(model)
        if runner is None:
            raise MeError("the claude CLI was not found (or the AI step is off)")
        return runner

    def start_suggest(self, *, from_corrections: bool = False) -> bool:
        return self._start(
            "suggest", self._suggest_corrections if from_corrections else self._suggest
        )

    def suggest_now(self, model: str | None = None) -> Suggestions:
        """Run the suggestion step here and now (the CLI; the site uses ``start_suggest``) with
        ``model``, else the configured ``suggest`` model."""
        model = model or self.models.suggest
        fit = load_fit(self.fit_path)
        out = suggest(
            self.materials.texts(),
            fit,
            self._runner(model) if self.materials.listing() else (lambda _prompt, **_options: ""),
            model=model,
            now=self.clock(),
        )
        with self._fit_lock:  # the user may have acted while the model was thinking
            previous = load_suggestions(self._suggestions_path)
            carry_dismissed(out["items"], previous)
            kept = [
                i
                for i in (previous or {}).get("items", [])
                if i.get("source") == CORRECTIONS_SOURCE and i.get("status") == "pending"
            ]
            ids = {i["id"] for i in out["items"]}
            out["items"] += [i for i in kept if i["id"] not in ids]
            save_suggestions(self._suggestions_path, out)
        return out

    def _suggest_corrections(self) -> None:
        """Pending profile edits from your rating corrections, added to the suggestions (an
        edit already there, dismissed or not, is not added again). Nothing is applied."""
        fit = load_fit(self.fit_path)
        people = {p.id: p for p in self.people()}
        lines = lines_for(self.corrections(), people, self.store.load()["ratings"])
        if not lines:
            raise MeError("Correct a few ratings first (r on a row), then ask for edits")
        try:
            output = self._runner(self.models.suggest)(
                build_correction_prompt(lines, fit), step="interests from corrections"
            )
        except RunnerError as exc:
            raise SuggestError(f"the AI step failed: {exc}") from None
        found = parse_correction_items(output, lines, fit)
        with self._fit_lock:
            sug = load_suggestions(self._suggestions_path) or {
                "version": 1,
                "created": self.clock().isoformat(),
                "model": self.models.suggest,
                "profile": "",
                "profile_approved": False,
                "items": [],
            }
            have = {i["id"] for i in sug["items"]}
            sug["items"] += [i for i in found if i["id"] not in have]
            save_suggestions(self._suggestions_path, sug)

    def _suggest(self) -> None:
        self.suggest_now()

    def start_rate(self) -> bool:
        return self._start("rate", self._rate)

    def _progress(self, line: str) -> None:
        with self._lock:
            self._jobs["rate"]["message"] = line

    def _rate(self) -> str:
        return self.rate_now()

    def rate_now(
        self,
        *,
        mode: str | None = None,
        workers: int | None = None,
        calibrate: int | None = None,
        limit: int | None = None,
        log: Callable[[str], None] | None = None,
        new_programs: bool = False,
    ) -> str:
        """Rate here and now (the CLI; the site uses ``start_rate``); a one-line result.
        ``mode``: a model, ``auto`` (calibrate ``rate_candidate`` against ``rate``), or None
        for the configured ``rate`` model. ``new_programs`` is what a refresh does: only the
        programs whose facts are missing or out of date, at most ``limit`` a day however many
        refreshes there are, and no further call after ``STOP_AFTER`` failed ones in a row.
        Nothing is asked while the ratings file cannot be read, or, for a refresh, while another
        command holds the run lock."""
        fit = load_fit(self.fit_path)
        self.store.check()
        people = list(self.people())
        count: DayCount | None = None
        today = self.clock().date()
        workers = workers or self.workers
        if new_programs:
            people = programs_due(people, self.store.load(), fit, today)
            if not people:
                return "no new programs"
        self._runner(self.models.rate)
        if new_programs:
            count = DayCount(self.root / "asked-today.json", self.store, limit or DAY_LIMIT)
            limit = count.take(len(people), today)
            if not limit:
                return f"{count.limit} programs were asked about today, as many as a day allows"
            workers = min(workers, STOP_AFTER)  # so few calls are under way when it stops
        profile = approved_profile(load_suggestions(self._suggestions_path))
        examples = examples_block(
            self.corrections(), {p.id: p for p in self.people()}, self.store.load()["ratings"]
        )
        report = run_rating(
            people,
            fit,
            profile,
            self._runner,
            self.store,
            mode=mode or self.models.rate,
            reference=self.models.rate,
            candidate=self.models.rate_candidate,
            workers=workers,
            calibrate=calibrate or self.calibrate,
            limit=limit,
            now=self.clock(),
            log=log or self._progress,
            examples=examples,
            stop_after=STOP_AFTER if new_programs else None,
        )
        if count is not None and limit is not None:
            count.give_back(limit - report.sent, today)
        if report.model is None:
            return "everything is up to date"
        with contextlib.suppress(
            Busy, OSError, ValueError
        ):  # ratings are saved; the next refresh carries them
            self.refresh()
        text = f"rated {report.rated} with {report.model}"
        if report.failed_chunks:
            text += f"; {report.failed_chunks} chunks failed (run again to retry)"
        if report.unsaved:
            text += f"; {report.unsaved} could not be saved"
        return text

    def learned_words(self) -> dict[str, Any]:
        """What was learned from your marks, in words: ``{"said": {order id: [statement]}}``, and the
        labs you named that there are none of (``unmatched``)."""
        path = self.root / LEARNED_FILE
        return {"said": statements(path), "unmatched": unmatched(path)}

    def learn_now(self, data: Path, state: Mapping[str, Any]) -> str:
        """Learn the order of labs of equal fit from your marks (``atelier.me.learn``): what a
        refresh does last. ``data`` is the page's data as it was just written, ``state`` your
        marks (``atelier.server.readable_state``). A one-line result."""
        payload = json.loads(data.read_text(encoding="utf-8"))
        model = self.models.rate
        areas = load_areas(self.areas_path) if self.areas_path else None
        about = [
            approved_profile(load_suggestions(self._suggestions_path)),
            areas_text(areas) if areas else None,
        ]
        fit = load_fit(self.fit_path)
        path = self.root / LEARNED_FILE
        noted = note_unmatched(path, payload=payload, state=state, fit=fit, store=self.store)
        found = learn_order(
            path,
            payload=payload,
            state=state,
            fit=fit,
            about="\n\n".join(a for a in about if a),
            make_runner=lambda: self._runner(model),
            model=model,
            store=self.store,
            now=self.clock().astimezone(),
        )
        if found.changed or noted:
            with contextlib.suppress(Busy, OSError, ValueError):  # the next refresh carries it
                self.refresh()
        return found.text

    def import_facts(self, files: Sequence[Path], log: Callable[[str], None]) -> str:
        """Save the judged facts in ``files`` (each a JSON list of records as
        ``program_facts.facts_schema`` describes them, or ``{"programs": [...]}``) for the
        programs that exist now, and write the site; a one-line result. A record replaces the
        facts its program had; one with no usable fact changes nothing. ``log`` gets a line for
        every record or fact that was not used."""
        self.store.check()
        fit = load_fit(self.fit_path)
        labels = interests_key(i.label for i in fit.interests)
        programs = [p for p in self.people() if p.kind == "opp"]
        by_id = {a: p for p in programs for a in p.aliases}
        by_id.update({p.id: p for p in programs})
        entries: dict[str, dict[str, Any]] = {}
        gone = 0
        for path in files:
            raw = json.loads(path.read_text(encoding="utf-8"))
            records = raw.get("programs") if isinstance(raw, dict) else raw
            if not isinstance(records, list):
                raise MeError(f"{path.name}: expected a JSON list of records")
            for n, record in enumerate(records, 1):
                pid = record.get("id") if isinstance(record, dict) else None
                person = by_id.get(pid) if isinstance(pid, str) else None
                if person is None:
                    gone += 1
                    log(f"{path.name} record {n}: no open program has the id {pid!r}")
                    continue
                problems: list[str] = []
                facts = clean_record(record, problems)
                for problem in problems:
                    log(f"{path.name} {pid}: {problem}")
                if any(v is not None for v in facts.values()):
                    entries[person.id] = make_entry(
                        facts,
                        key=text_key(judged_text(person)),
                        interests=labels,
                        on=self.clock().date(),
                        by="pages",
                    )
        self.store.save_facts(entries)
        with contextlib.suppress(Busy, OSError, ValueError):  # the next refresh carries them
            self.refresh()
        judged = self.store.load()["facts"]
        left = sum(1 for p in programs if p.id not in judged)
        return (
            f"facts of {len(entries)} programs saved; {gone} records match no open program; "
            f"{left} programs have none yet"
        )

    def evidence_now(
        self,
        *,
        model: str | None = None,
        workers: int | None = None,
        limit: int | None = None,
        only: Sequence[str] = (),
        log: Callable[[str], None] | None = None,
    ) -> str:
        """Evidence-rate (fit 1-5, a concrete why, three signals) the people who have a profile
        summary, here and now (the CLI); a one-line result. The private rubric files are read
        here and go only to the claude CLI."""
        self.store.check()
        model = model or self.models.evidence
        fit = load_fit(self.fit_path)
        runner = self._runner(model)
        rubric = load_rubric(self.rubric_files, fit)
        if self.areas_path is not None:
            config = ensure_areas(
                self.areas_path, self.rubric_files[0] if self.rubric_files else Path()
            )
            if config is not None:
                rubric = (
                    f"{areas_text(config)}\n(If these weighted areas and the notes below "
                    f"disagree, the weighted areas win.)\n\n{rubric}"
                )
        report = run_evidence(
            select_people(self.evidence_people(), only),
            rubric,
            fit,
            runner,
            self.store,
            workers=workers or self.workers,
            limit=limit,
            now=self.clock(),
            log=log or self._progress,
            model=model,
        )
        with contextlib.suppress(OSError, ValueError):
            self.refresh()
        saved = self.store.load()["evidence"]
        counts = distribution(saved)
        text = f"rated {report.rated} with {model}; fit counts " + ", ".join(
            f"{k}: {v}" for k, v in counts.items()
        )
        text += f"; not enough public info: {count_insufficient(saved)}"
        pending = self.evidence_waiting()
        if pending:
            text += (
                f"; {pending} people with no summary wait for their lookup "
                "(`atelier me thin`) before they are rated"
            )
        if report.failed_chunks:
            text += f"; {report.failed_chunks} chunks failed (run again to retry)"
        if report.rejected:
            text += f"; {report.rejected} had no concrete why (run again to retry)"
        if report.unsaved:
            text += f"; {report.unsaved} could not be saved"
        return text

    # -- suggestions --

    def apply(self, ids: list[str], action: str) -> dict[str, Any]:
        """Apply or dismiss the pending suggestions in ``ids``. Applying edits ``fit.toml``
        (atomically), approves the profile, regenerates the site and returns the new tier
        counts; an edit that is refused stays pending and is listed in ``errors``."""
        if action not in ("apply", "dismiss"):
            raise MeError("action must be apply or dismiss")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise MeError("ids must be a list of suggestion ids")
        with self._fit_lock:
            sug = load_suggestions(self._suggestions_path)
            if sug is None:
                raise MeError("there are no suggestions yet")
            chosen = [i for i in sug["items"] if i["id"] in ids and i["status"] == "pending"]
            errors: list[dict[str, str]] = []
            applied = 0
            if action == "dismiss":
                for item in chosen:
                    item["status"] = "dismissed"
            else:
                edits = [Edit(i["action"], i["term"], i.get("group")) for i in chosen]
                for item, result in zip(chosen, apply_edits(self.fit_path, edits), strict=True):
                    if result is None:
                        item["status"] = "applied"
                        applied += 1
                    else:
                        errors.append({"id": item["id"], "error": result})
                sug["profile_approved"] = True
            save_suggestions(self._suggestions_path, sug)
        out = dict(sug)
        out["errors"] = errors
        try:
            out["tiers"] = self.refresh() if applied else self.tiers()
        except (OSError, ValueError) as exc:
            out["refresh_error"] = f"the site was not regenerated: {exc}"
            out["tiers"] = self.tiers()
        return out
