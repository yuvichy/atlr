"""The real inputs of ``MeService`` (the people to rate, regenerating the site, the run lock)
from the pipeline's files. Kept apart from ``atelier.me.service`` because the pipeline imports
the server, which imports the service."""

import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime

from atelier.enrich.thin import extra_for, waiting
from atelier.enrich.thin import load_cache as load_thin
from atelier.fit import annotate, load_fit, tier_counts
from atelier.me.areas import FILE_NAME
from atelier.me.corrections import read_corrections
from atelier.me.evidence import EvidencePerson, evidence_person
from atelier.me.rate import Person, sort_people
from atelier.me.ratings import Busy
from atelier.me.service import MeService, RunnerFor
from atelier.model_config import Models
from atelier.models import Opportunity, OppType, Status
from atelier.pipeline import LockBusy, Paths, regenerate_site, run_lock
from atelier.series import fold_series
from atelier.state import load_dismissed, load_state


def rateable(paths: Paths, today: date) -> list[Person]:
    """Everything the site shows that is worth rating: people with a research signal and every
    opportunity still open (an event that repeats once: ``atelier.series``), minus what the user
    dismissed."""
    dismissed = load_dismissed(paths.dismissed, today=today, warnings=[])
    items = [
        i
        for i in load_state(paths.state, today=today, warnings=[])
        if i.id not in dismissed
        and i.status is Status.ACTIVE
        and not (i.type is OppType.LAB and i.research_active is False)
    ]
    return sort_people(fold_series(items, today))


def _candidates(paths: Paths, today: date) -> list[Opportunity]:
    dismissed = load_dismissed(paths.dismissed, today=today, warnings=[])
    return [
        i
        for i in load_state(paths.state, today=today, warnings=[])
        if i.id not in dismissed and i.status is Status.ACTIVE
    ]


def evidence_people(paths: Paths, today: date) -> list[EvidencePerson]:
    """Researchers with any text about their work, minus what the user dismissed and minus the
    people with no summary whose lookup (``atelier me thin``) has not been tried yet: they are
    rated after it, on what it found, never first on nothing."""
    thin = load_thin(paths.thin)
    items = _candidates(paths, today)
    pending = {i.id for i in waiting(items, thin)}
    found = (evidence_person(i, extra_for(thin, i)) for i in items if i.id not in pending)
    return sorted((p for p in found if p), key=lambda p: p.id)


def evidence_waiting(paths: Paths, today: date) -> int:
    """How many people ``evidence_people`` leaves out until their lookup has been tried."""
    return len(waiting(_candidates(paths, today), load_thin(paths.thin)))


def build_service(
    paths: Paths,
    runner_for: RunnerFor,
    *,
    clock: Callable[[], datetime] = datetime.now,
    workers: int = 8,
    models: Models | None = None,
) -> MeService:
    cache: tuple[tuple[int, int], list[Person]] | None = None

    def stamp() -> tuple[int, int]:
        try:
            info = os.stat(paths.state)
        except OSError:
            return (0, 0)
        return (info.st_mtime_ns, info.st_size)

    def people() -> Sequence[Person]:
        nonlocal cache
        now = stamp()
        if cache is None or cache[0] != now:
            cache = (now, rateable(paths, clock().date()))
        return cache[1]

    def tiers() -> dict[str, int]:
        items = load_state(paths.state, today=clock().date(), warnings=[])
        if not paths.fit.exists():
            return {}
        return tier_counts(annotate(items, load_fit(paths.fit)))

    def refresh() -> dict[str, int]:
        today, now = clock().date(), clock().astimezone()
        with lock():
            items = load_state(paths.state, today=today, warnings=[])
            regenerate_site(paths, items, [], today=today, now=now)
        return tiers()

    @contextmanager
    def lock() -> Iterator[None]:
        try:
            with run_lock(paths.lock, holder="me"):
                yield
        except LockBusy as exc:
            raise Busy(str(exc)) from None

    return MeService(
        paths.me,
        fit_path=paths.fit,
        runner_for=runner_for,
        people=people,
        tiers=tiers,
        refresh=refresh,
        lock=lock,
        clock=clock,
        workers=workers,
        corrections=lambda: read_corrections(paths.tracking),
        evidence_people=lambda: evidence_people(paths, clock().date()),
        evidence_waiting=lambda: evidence_waiting(paths, clock().date()),
        rubric_files=(
            paths.me.parent / "fit-profile.md",
            paths.me / "summaries" / "interests.md",
            paths.me.parent / "rating-tiers.md",  # tier examples and other private guidance
        ),
        areas_path=paths.me.parent / FILE_NAME,
        summary_path=paths.me / "summaries" / "interests.md",
        models=models,
    )
