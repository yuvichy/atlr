"""``local/refresh-status.json``: how the last ``atelier run`` ended, and the health line the
site sidebar shows from it (``GET /api/status`` carries it as ``refresh``).

Shape (version 1)::

    {"version": 1,
     "last": {"started": ISO, "finished": ISO, "ok": true, "failed_step": "", "error": "",
              "sources_failed": 0, "needs_human": 0,
              "problems": [{"id": "<entry id>", "reason": "<what is wrong with it>"}]} | null,
     "current": {"started": ISO, "step": "Collect"} | null,
     "notified": "<key of the last problem a notification was sent for>" | null}

A run writes ``current`` when it takes the lock, moves ``step`` as the pipeline logs steps, and
replaces it with ``last`` when it ends. A ``current`` that is older than ``RUNNING_HOURS`` and
was never finished means the process died: that is a failed run ("interrupted"). ``problems`` is
what the run could not use of a file you write (an entry of ``opportunities.toml``): the refresh
itself went well, so ``ok`` stays true, but it is said until a run finds nothing wrong. The file is
written atomically and read leniently (anything unreadable counts as "no record yet").
"""

import json
import subprocess
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from atelier.catalogue import Problem
from atelier.models import Coverage
from atelier.state import atomic_write_json

VERSION = 1
REFRESH_FILE = "refresh-status.json"
STALE_HOURS = 36
RUNNING_HOURS = 6
RUN_HOUR = 9
RUN_MINUTE = 0

Notifier = Callable[[str, str], None]
_spawn = subprocess.run  # tests replace it: no test may raise a real notification


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": VERSION, "last": None, "current": None, "notified": None}
    if not isinstance(data, dict) or data.get("version") != VERSION:
        return {"version": VERSION, "last": None, "current": None, "notified": None}
    return {
        "version": VERSION,
        "last": data["last"] if isinstance(data.get("last"), dict) else None,
        "current": data["current"] if isinstance(data.get("current"), dict) else None,
        "notified": data["notified"] if isinstance(data.get("notified"), str) else None,
    }


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, data)


EMPTY_DIRECTORY = "faculty list read empty"
_EMPTY_SUFFIX = f" ({EMPTY_DIRECTORY})"


def failed_sources(
    failed: Iterable[str], coverage: Iterable[Coverage], directories: Collection[str]
) -> list[str]:
    """The sources a run should report as failed: ``failed`` (in order) plus every faculty
    directory (a name in ``directories``) whose coverage row is "empty". A faculty list that
    yields nobody is a broken read (a JavaScript list, a changed layout), never a quiet "ok";
    other empty rows (an event calendar with nothing upcoming) are fine. Each source once, also
    when the list is fed its own output (``source_of`` reads the name back)."""
    out = list(dict.fromkeys(failed))
    seen = {source_of(f) for f in out}
    for row in coverage:
        if row.status == "empty" and row.unit in directories and row.unit not in seen:
            out.append(f"{row.unit}{_EMPTY_SUFFIX}")
            seen.add(row.unit)
    return out


def source_of(failed: str) -> str:
    """The source name behind a ``failed_sources`` entry (the empty-list note dropped), so
    the list can be fed back in and matched against source names."""
    return failed.removesuffix(_EMPTY_SUFFIX)


def _when(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        out = datetime.fromisoformat(value)
    except ValueError:
        return None
    return out if out.tzinfo else None


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _str(value: object) -> str:
    return value[:300] if isinstance(value, str) else ""


@dataclass
class RunTracker:
    """What the running command reports: the step it is in and the counts at the end."""

    path: Path
    now: Callable[[], datetime]
    started: datetime
    step: str = ""
    sources_failed: int = 0
    needs_human: int = 0
    problems: list[Problem] = field(default_factory=list)

    def set_step(self, step: str) -> None:
        self.step = step
        data = _load(self.path)
        data["current"] = {"started": self.started.isoformat(), "step": step}
        _write(self.path, data)


@contextmanager
def tracked_run(
    path: Path, now: Callable[[], datetime], notify: Notifier | None = None
) -> Iterator[RunTracker]:
    """Record the start, and on the way out the outcome (any exception is a failed run and is
    re-raised); a failed run sends one notification."""
    tracker = RunTracker(path, now, now())
    data = _load(path)
    data["current"] = {"started": tracker.started.isoformat(), "step": ""}
    _write(path, data)
    error = ""
    try:
        yield tracker
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        _finish(path, tracker, error, notify)


def _finish(path: Path, tracker: RunTracker, error: str, notify: Notifier | None) -> None:
    ended = tracker.now()
    data = _load(path)
    data["current"] = None
    data["last"] = {
        "started": tracker.started.isoformat(),
        "finished": ended.isoformat(),
        "ok": not error,
        "failed_step": tracker.step if error else "",
        "error": error[:300],
        "sources_failed": tracker.sources_failed,
        "needs_human": tracker.needs_human,
        "problems": [{"id": p.id, "reason": p.reason[:300]} for p in tracker.problems],
    }
    _write(path, data)
    if (error or tracker.problems) and notify is not None:
        notify_once(path, ended, notify)


def _clock(t: datetime) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d}{'am' if t.hour < 12 else 'pm'}"


def _day(t: datetime, now: datetime) -> str:
    gap = (now.date() - t.date()).days
    if gap == 0:
        return "today"
    if gap == 1:
        return "yesterday"
    return f"{t:%b} {t.day}"


def _problems(last: dict[str, Any] | None) -> list[str]:
    """What the last run could not use, a line each: "<entry id>: <reason>"."""
    found = last.get("problems") if last else None
    rows = [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []
    lines = [f"{_str(r.get('id'))}: {_str(r.get('reason'))}" for r in rows]
    return [line for line in lines if line != ": "]


def summarize(path: Path, now: datetime) -> dict[str, Any]:
    """The health line: ``state`` (unknown, running, fresh, stale, failed), ``text`` (the quiet
    line), ``detail`` (a sentence for the tooltip and Coverage), ``problems`` (what the last run
    could not use, a line each) and ``key`` (names one problem, so a notification goes out
    once)."""
    problems = _problems(_load(path)["last"])
    out = _summary(path, now) | {"problems": problems}
    if problems and not out["key"]:
        out["key"] = "problem:" + "; ".join(problems)
    return out


def _summary(path: Path, now: datetime) -> dict[str, Any]:
    data = _load(path)
    last, current = data["last"], data["current"]
    finished = _when(last.get("finished")) if last else None
    started = _when(current.get("started")) if current else None
    if started is not None and (finished is None or started > finished):
        age = now - started
        if age <= timedelta(hours=RUNNING_HOURS):
            step = _str(current.get("step")) if current else ""
            tail = f" ({step})" if step else ""
            return _out("running", f"refreshing now{tail}", "A refresh is running.", "")
        step = _str(current.get("step")) if current else ""
        where = f" during {step}" if step else ""
        return _out(
            "failed",
            "last refresh stopped" + where,
            f"The refresh started {_day(started, now)} {_clock(started)} never finished"
            f"{where}. Run `atlr run`.",
            "interrupted:" + started.isoformat(),
        )
    if last is None or finished is None:
        return _out("unknown", "no refresh recorded yet", "", "")
    when = finished.astimezone(now.tzinfo)
    if not last.get("ok"):
        step = _str(last.get("failed_step"))
        where = f" at {step}" if step else ""
        return _out(
            "failed",
            f"last refresh failed{where}",
            f"The refresh of {_day(when, now)} {_clock(when)} failed{where}: "
            f"{_str(last.get('error'))}. See local/logs/refresh.log.",
            "failed:" + finished.isoformat(),
        )
    if now - finished > timedelta(hours=STALE_HOURS):
        days = (now - finished).days
        return _out(
            "stale",
            f"not refreshed for {days} days",
            f"The last good refresh was {_day(when, now)} {_clock(when)}. The daily job "
            "may not be running (Mac off or asleep at 9am?).",
            "stale:" + finished.isoformat(),
        )
    due = now.replace(hour=RUN_HOUR, minute=RUN_MINUTE, second=0, microsecond=0)
    if due <= now:
        due += timedelta(days=1)
    nxt = f"{_clock(due)} {'today' if due.date() == now.date() else 'tomorrow'}"
    if when.date() < now.date() and now.replace(hour=RUN_HOUR, minute=RUN_MINUTE) <= now:
        nxt = "due now"
    text = f"refreshed {_day(when, now)} {_clock(when)} · next {nxt}"
    bits = []
    sf, nh = _int(last.get("sources_failed")), _int(last.get("needs_human"))
    if sf:
        bits.append(f"{sf} source{'s' if sf != 1 else ''} failed")
    if nh:
        bits.append(f"{nh} page{'s' if nh != 1 else ''} need{'s' if nh == 1 else ''} a human click")
    return _out("fresh", text, "; ".join(bits).capitalize() + "." if bits else "", "")


def last_good_start(path: Path) -> datetime | None:
    """When the last refresh that ended well began: a page saved before it has been read."""
    last = _load(path)["last"]
    return _when(last.get("started")) if last and last.get("ok") else None


def _out(state: str, text: str, detail: str, key: str) -> dict[str, Any]:
    return {"state": state, "text": text, "detail": detail, "key": key}


def notify_once(path: Path, now: datetime, notify: Notifier) -> bool:
    """Notify about a failed or stale refresh unless this very problem was already announced;
    True when a notification went out. A new problem (another run, another day) notifies again."""
    summary = summarize(path, now)
    key = summary["key"]
    data = _load(path)
    if not key or data["notified"] == key:
        return False
    said = f"{summary['text']}. {summary['detail']}"
    if key.startswith("problem:"):
        found = summary["problems"]
        grants = [p for p in found if p.startswith("grants.toml")]  # each names its file
        lines = [p.removeprefix("opportunities.toml: ") for p in found if p not in grants]
        parts = [("To fix in opportunities.toml: ", lines), ("To fix in ", grants)]
        said = ". ".join(head + "; ".join(lines) for head, lines in parts if lines)
    notify("atlr: refresh needs a look", said)
    data["notified"] = key
    _write(path, data)
    return True


def osascript_notify(title: str, message: str) -> None:
    """A macOS notification; the text goes in as arguments, never into the script."""
    script = [
        "on run argv",
        "display notification (item 1 of argv) with title (item 2 of argv)",
        "end run",
    ]
    cmd = ["osascript"]
    for line in script:
        cmd += ["-e", line]
    _spawn([*cmd, message, title], check=False, capture_output=True, timeout=15)
