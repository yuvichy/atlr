"""Atomic edits of ``fit.toml`` that keep its comments.

The file is edited as text (a TOML round-trip would drop every comment), each edit is checked
by loading the result with ``atelier.fit.load_fit`` (so the page's limits hold), and the file is
replaced once, atomically, keeping its permissions. An edit that would make the file invalid is
refused and the others still apply.
"""

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from atelier.fit import load_fit
from atelier.state import atomic_write_bytes

ACTIONS = ("add_interest", "remove_interest", "add_exclusion")
TERM = re.compile(r"[a-z0-9][a-z0-9 +&'/.-]{0,59}")
GROUP = re.compile(r"[A-Za-z0-9][A-Za-z0-9 +&'/.-]{0,39}")
_KEY = re.compile(
    r"""^[ \t]*("(?:[^"\\\n]|\\.)*"|'[^'\n]*'|[A-Za-z0-9_-]+)[ \t]*=[ \t]*\[""", re.MULTILINE
)
_FIT = re.compile(r"^\[fit\][ \t]*$", re.MULTILINE)
_INTERESTS = re.compile(r"^\[fit\.interests\][ \t]*$", re.MULTILINE)
_HEADER = re.compile(r"^\[", re.MULTILINE)


class FitEditError(ValueError):
    """An edit that cannot be made; the message says why, in words for the page."""


@dataclass(frozen=True)
class Edit:
    action: str
    term: str
    group: str | None = None


@dataclass(frozen=True)
class _Array:
    label: str
    start: int  # index of "["
    end: int  # index of "]"
    strings: tuple[tuple[int, int, str], ...]  # (start, end after the quote, value)


def _scan(text: str, label: str, start: int) -> _Array:
    i, found = start + 1, []
    while i < len(text):
        c = text[i]
        if c in "\"'":
            j = i + 1
            while j < len(text) and text[j] != c:
                j += 2 if c == '"' and text[j] == "\\" else 1
            body = text[i : j + 1]
            try:
                value = json.loads(body) if c == '"' else body[1:-1]
            except ValueError:
                raise FitEditError("fit.toml has a text value that cannot be edited") from None
            found.append((i, j + 1, str(value)))
            i = j + 1
        elif c == "#":
            i = text.find("\n", i) if "\n" in text[i:] else len(text)
        elif c == "]":
            return _Array(label, start, i, tuple(found))
        else:
            i += 1
    raise FitEditError("fit.toml has a list that is never closed")


def _key_label(raw: str) -> str:
    return str(json.loads(raw)) if raw.startswith('"') else raw.strip("'")


def _arrays(text: str, lo: int, hi: int) -> list[_Array]:
    out: list[_Array] = []
    pos = lo
    while (m := _KEY.search(text, pos, hi)) is not None:
        arr = _scan(text, _key_label(m.group(1)), m.end() - 1)
        out.append(arr)
        pos = arr.end + 1
    return out


def _line_end(text: str, index: int) -> int:
    """Index just past the end of the line holding ``index``."""
    nl = text.find("\n", index)
    return len(text) if nl == -1 else nl + 1


def _sections(text: str) -> tuple[int, int, int | None, int]:
    """(``[fit]`` body start, its end, ``[fit.interests]`` body start or None, its end)."""
    fit = _FIT.search(text)
    if fit is None:
        raise FitEditError("fit.toml has no [fit] table")
    interests = _INTERESTS.search(text)
    fit_lo = _line_end(text, fit.start())
    int_lo = None if interests is None else _line_end(text, interests.start())
    fit_hi = len(text) if interests is None else interests.start()
    nxt = _HEADER.search(text, int_lo if int_lo is not None else fit_lo)
    int_hi = len(text) if nxt is None else nxt.start()
    if interests is None and nxt is not None:
        fit_hi = nxt.start()
    return fit_lo, fit_hi, int_lo, int_hi


def _add_to(text: str, arr: _Array, term: str) -> str:
    if arr.strings:
        multiline = "\n" in text[arr.start : arr.end]
        at = arr.strings[-1][1]
        return text[:at] + (f',\n  "{term}"' if multiline else f', "{term}"') + text[at:]
    return text[: arr.start + 1] + f'"{term}"' + text[arr.start + 1 :]


def _insert_line(text: str, at: int, line: str) -> str:
    if at == len(text) and not text.endswith("\n"):
        text += "\n"
        at += 1
    return text[:at] + line + "\n" + text[at:]


def _has(arr: _Array, term: str) -> bool:
    return any(v.strip().lower() == term for _, _, v in arr.strings)


def _add_exclusion(text: str, term: str) -> str:
    fit_lo, fit_hi, _, _ = _sections(text)
    for arr in _arrays(text, fit_lo, fit_hi):
        if arr.label == "exclusions":
            return text if _has(arr, term) else _add_to(text, arr, term)
    return _insert_line(text, fit_lo, f'exclusions = ["{term}"]')


def _add_interest(text: str, term: str, group: str | None) -> str:
    _, _, int_lo, int_hi = _sections(text)
    if int_lo is None:
        raise FitEditError("fit.toml has no [fit.interests] table")
    label = group or term
    arrays = _arrays(text, int_lo, int_hi)
    for arr in arrays:
        if arr.label.lower() == label.lower():
            return text if _has(arr, term) else _add_to(text, arr, term)
    after = _line_end(text, arrays[-1].end) if arrays else int_lo
    return _insert_line(text, after, f"{json.dumps(label)} = [{json.dumps(term)}]")


def _remove_interest(text: str, term: str) -> str:
    try:
        return _remove(text, term)
    except IndexError:
        raise FitEditError("fit.toml has a list that cannot be edited") from None


def _remove(text: str, term: str) -> str:
    _, _, int_lo, int_hi = _sections(text)
    if int_lo is None:
        raise FitEditError("fit.toml has no [fit.interests] table")
    for arr in _arrays(text, int_lo, int_hi):
        hit = [s for s in arr.strings if s[2].strip().lower() == term]
        if not hit:
            continue
        if len(arr.strings) == 1:
            raise FitEditError(f'"{term}" is the last term of {arr.label}; remove the interest')
        s, e, _ = hit[0]
        nxt = e
        while text[nxt] in " \t\r\n":
            nxt += 1
        if text[nxt] == ",":
            stop = nxt + 1
            while text[stop] in " \t":
                stop += 1
            text = text[:s] + text[stop:]
        else:
            back = s
            while text[back - 1] in " \t\r\n":
                back -= 1
            text = text[: back - 1] + text[e:]  # the comma before the last term
            return text
        ls = text.rfind("\n", 0, s) + 1
        le = _line_end(text, s)
        return text[:ls] + text[le:] if not text[ls:le].strip() else text
    raise FitEditError(f'"{term}" is not in your interests')


def edit_text(text: str, edit: Edit) -> str:
    """``text`` with one edit applied (unchanged when it is already in place). Raises
    FitEditError when the edit is refused."""
    if edit.action not in ACTIONS:
        raise FitEditError(f"unknown action {edit.action!r}")
    term = edit.term.strip().lower()
    if not TERM.fullmatch(term):
        raise FitEditError("a term is 1 to 60 letters, digits, spaces and + & ' / . -")
    if edit.group is not None and not GROUP.fullmatch(edit.group):
        raise FitEditError("a group name is 1 to 40 letters, digits, spaces and + & ' / . -")
    if edit.action == "add_exclusion":
        return _add_exclusion(text, term)
    if edit.action == "add_interest":
        return _add_interest(text, term, edit.group)
    return _remove_interest(text, term)


def _validate(text: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".toml", encoding="utf-8") as tmp:
        tmp.write(text)
        tmp.flush()
        try:
            load_fit(Path(tmp.name))
        except ValueError as exc:
            raise FitEditError(f"fit.toml would be invalid: {exc}") from None


def apply_edits(path: Path, edits: list[Edit]) -> list[str | None]:
    """Apply ``edits`` to the file at ``path``, one result per edit (None: applied, or already
    in place; else the reason it was refused). The file is replaced once, atomically."""
    try:
        text = path.read_text(encoding="utf-8")
        mode = path.stat().st_mode & 0o777
    except (OSError, UnicodeDecodeError):
        return ["fit.toml could not be read"] * len(edits)
    current = text
    results: list[str | None] = []
    for edit in edits:
        try:
            candidate = edit_text(current, edit)
            if candidate != current:
                _validate(candidate)
            current = candidate
            results.append(None)
        except FitEditError as exc:
            results.append(str(exc))
    if current != text:
        atomic_write_bytes(path, current.encode("utf-8"))
        os.chmod(path, mode)
    return results
