"""``local/me/ratings.json``: one rating (0 to 3, a short why) per person, keyed by the content
the rating was made from, so a rerun only rates what changed.

Saves go through ``RatingStore.save``: under the run lock (injected, so this module does not
depend on the pipeline), the file is read fresh and only the given people's entries are
replaced, so a second rating process or an interrupted run never loses the other's results.
A busy lock is retried a few times, then ``Busy`` is raised and the caller keeps the results."""

import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from atelier.me.files import VERSION, read_json, write_json

Rating = dict[str, Any]
_KEEP: Any = object()
SIGNALS = ("frontier", "cross_field", "public_presence", "builds_things")
AI_ROLES = ("builds_ai", "studies_ai", "uses_ai", "none")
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
CALIBRATION_KEYS = ("n", "haiku_misses", "sonnet_high", "chosen", "date")


class Busy(Exception):
    """The run lock is held by another command."""


def _valid(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("score"), int)
        and not isinstance(entry.get("score"), bool)
        and 0 <= entry["score"] <= 3
        and isinstance(entry.get("why"), str)
        and isinstance(entry.get("key"), str)
    )


def _valid_evidence(entry: object) -> bool:
    if not (
        isinstance(entry, dict)
        and isinstance(entry.get("fit"), int)
        and not isinstance(entry.get("fit"), bool)
        and 1 <= entry["fit"] <= 5
        and isinstance(entry.get("why"), str)
        and isinstance(entry.get("key"), str)
        and isinstance(entry.get("signals"), dict)
        and entry.get("ai_role") in AI_ROLES
        and isinstance(entry.get("ai_evidence"), str)
        and isinstance(entry.get("fields"), list)
        and 1 <= len(entry["fields"]) <= 3
        and all(f in FIELDS for f in entry["fields"])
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
    }


class RatingStore:
    def __init__(
        self,
        path: Path,
        lock: Callable[[], AbstractContextManager[None]],
        *,
        sleep: Callable[[float], None] = time.sleep,
        attempts: int = 5,
    ) -> None:
        self.path = path
        self.lock = lock
        self.sleep = sleep
        self.attempts = attempts

    def load(self) -> dict[str, Any]:
        return _normalised(read_json(self.path))

    def save(
        self,
        results: dict[str, Rating],
        *,
        model: str,
        profile_key: str,
        calibration: dict[str, Any] | None = _KEEP,
    ) -> None:
        """Merge ``results`` (person id -> rating) into the file. ``calibration`` replaces the
        saved one when given; otherwise it is kept only while ``profile_key`` is unchanged."""
        for attempt in range(self.attempts):
            try:
                with self.lock():
                    disk = self.load()
                    if calibration is not _KEEP:
                        disk["calibration"] = calibration
                    elif disk["profile_key"] != profile_key:
                        disk["calibration"] = None
                    disk["ratings"].update(results)
                    disk["model"], disk["profile_key"] = model, profile_key
                    write_json(self.path, disk)
                return
            except Busy:
                if attempt == self.attempts - 1:
                    raise
                self.sleep(1.0)

    def save_evidence(self, results: dict[str, Rating], *, model: str, rubric_key: str) -> None:
        """Merge evidence ratings (``{fit, why, signals, key, model, rated}``) into the file,
        under the run lock, leaving the older 0-3 ratings alone."""
        for attempt in range(self.attempts):
            try:
                with self.lock():
                    disk = self.load()
                    disk["evidence"].update(results)
                    disk["evidence_key"] = rubric_key
                    write_json(self.path, disk)
                return
            except Busy:
                if attempt == self.attempts - 1:
                    raise
                self.sleep(1.0)


def export_evidence(path: Path) -> dict[str, dict[str, Any]]:
    """What the site data carries: ``{person id: {fit, why, signals}}``."""
    return {
        pid: {
            "fit": e["fit"],
            "why": e["why"],
            "signals": e["signals"],
            "ai_role": e["ai_role"],
            "ai_evidence": e["ai_evidence"],
            "fields": e["fields"],
        }
        for pid, e in _normalised(read_json(path))["evidence"].items()
    }


def export_ratings(path: Path) -> dict[str, dict[str, Any]]:
    """What the site data carries: ``{person id: {score, why}}``."""
    return {
        pid: {"score": e["score"], "why": e["why"]}
        for pid, e in _normalised(read_json(path))["ratings"].items()
    }
