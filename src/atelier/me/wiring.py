"""The real inputs of ``MeService`` (the people to rate, regenerating the site, the run lock)
from the pipeline's files. Kept apart from ``atelier.me.service`` because the pipeline imports
the server, which imports the service."""

import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime

from atelier.fit import annotate, load_fit, tier_counts
from atelier.me.corrections import read_corrections
from atelier.me.rate import Person, sort_people
from atelier.me.ratings import Busy
from atelier.me.service import MeService, RunnerFor
from atelier.models import OppType, Status
from atelier.pipeline import LockBusy, Paths, regenerate_site, run_lock
from atelier.state import load_dismissed, load_state


def rateable(paths: Paths, today: date) -> list[Person]:
    """Everything the site shows that is worth rating: people with a research signal and every
    opportunity still open, minus what the user dismissed."""
    dismissed = load_dismissed(paths.dismissed, today=today, warnings=[])
    items = [
        i
        for i in load_state(paths.state, today=today, warnings=[])
        if i.id not in dismissed
        and i.status is Status.ACTIVE
        and not (i.type is OppType.LAB and i.research_active is False)
    ]
    return sort_people(items)


def build_service(
    paths: Paths,
    runner_for: RunnerFor,
    *,
    clock: Callable[[], datetime] = datetime.now,
    workers: int = 8,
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
    )
