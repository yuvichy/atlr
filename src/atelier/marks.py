"""Your marks by the id each item has now.

A refresh can give a program another id or fold a copy into it; the item then lists its earlier
ids (``former_ids``, ``merged_ids``). The page moves your marks to the current id when it next
opens. Whoever reads the tracking state before that (the calendar) asks ``current_marks``, which
gives what the page would. The rules stand once in docs/architecture.md, "Marks under old ids";
``followFormerIds`` and ``combineRecords`` in site/app.js and ``currentRecords`` in
app/macos/Logic.swift follow the same ones, and tests/fixtures/mark_cases.json holds the cases that
all three must agree on.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

Mark = dict[str, Any]

LEVELS = ("interested", "emailed", "replied", "meeting")  # lowest first; your own come after
MAX_NOTE = 5000
MAX_IDS = 16  # ids kept in ``moved_from`` and ``same``
_RATING = ("mine_fit", "mine", "mine_why", "mine_at")  # ``mine``: a rating saved before v9
_WORTH = ("worth", "worth_at")
_OWN_FIRST = ("app", "follow", "due", "series")
_SWITCHES = ("nfm", "star", "done")


# What recommend.toml calls a stage, as the page saves it (STAGE_SEED in site/app.js).
_STAGES = {"working": "planning", "submitted": "applied", "result": "decision"}
_STAGES |= {name: name for name in ("planning", "applied", "interview", "decision")}


def stage_of(item: Mapping[str, Any], app: object, kit: Mapping[str, Any] | None = None) -> str:
    """How far the user is with a program: the stage ``app`` they gave it, else the data's. With a
    ``kit`` (its marks) they are on it, and its tick on To do means it went in (``liveStage``)."""
    stage = str(app or _STAGES.get(str(item.get("stage") or "").lower(), ""))
    if kit is not None and stage in ("", "planning"):
        return "applied" if kit.get("done") else "planning"
    return stage


def is_sent(stage: str) -> bool:
    """Submitted, or past that: any stage but "not started" and "working" (``isSent``)."""
    return stage not in ("", "planning")


def _rank(mark: Mapping[str, Any], levels: Sequence[str]) -> int:
    level = mark.get("level")
    return levels.index(level) if level in levels else -1


def _ids(cur: Mapping[str, Any], old: Mapping[str, Any], name: str) -> list[str]:
    return list(dict.fromkeys([*(cur.get(name) or ()), *(old.get(name) or ())]))[:MAX_IDS]


def _later(cur: Mapping[str, Any], old: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    """The record whose word on ``name`` counts: where both say when, the later one's (also one that
    took it back), else the one that says yes."""
    a, b = cur.get(f"{name}_at"), old.get(f"{name}_at")
    if a and b:
        return old if b > a else cur
    return cur if cur.get(name) or (a and not old.get(name)) else old


def _newer(mark: Mark) -> Mark:
    """``mark`` without its dismissal when it was starred later: of the two the newer one counts."""
    star, nfm = mark.get("star_at"), mark.get("nfm_at")
    if mark.get("star") and mark.get("nfm") and star and nfm and star > nfm:
        return {name: value for name, value in mark.items() if name not in ("nfm", "nfm_at")}
    return mark


def _notes(cur: Mapping[str, Any], old: Mapping[str, Any]) -> str | None:
    a, b = cur.get("note"), old.get("note")
    return f"{a}\n{b}"[:MAX_NOTE] if a and b and a != b else a or b


def combine(cur: Mapping[str, Any], old: Mapping[str, Any], levels: Sequence[str] = LEVELS) -> Mark:
    """The one record of an item that has two: ``cur`` under its current id, ``old`` under an
    earlier one. What is empty is left out, as the page saves it."""
    out: Mark = {name: cur.get(name) or old.get(name) for name in _OWN_FIRST}
    out["level"] = (old if _rank(old, levels) > _rank(cur, levels) else cur).get("level")
    for name in _SWITCHES:
        said = _later(cur, old, name)
        out |= {name: said.get(name), f"{name}_at": said.get(f"{name}_at")}
    out["note"] = _notes(cur, old)
    out["dates"] = {**(old.get("dates") or {}), **(cur.get("dates") or {})}
    own = cur.get("mine_fit") is not None or cur.get("mine") is not None or not old.get("mine_at")
    later = str(old.get("worth_at") or "") > str(cur.get("worth_at") or "")
    out |= {name: (cur if own else old).get(name) for name in _RATING}
    out |= {name: (old if later else cur).get(name) for name in _WORTH}
    out |= {name: _ids(cur, old, name) for name in ("moved_from", "same")}
    return _newer(
        {n: v for n, v in out.items() if v or (n == "mine" and v == 0 and v is not False)}
    )


def _give_back(
    marks: dict[str, Mark], own: Mapping[str, Mapping[str, Any]], levels: Sequence[str]
) -> dict[str, Mark]:
    """A copy that was folded into a program and is listed on its own again has the program's
    marks too; after several merges in a row each has what the later ones say, the nearest first.
    Not for people: the page folds two rows of one person by itself, and only it knows."""

    def away(item_id: str) -> list[str]:
        if item_id not in own or own[item_id].get("type") == "lab":
            return []
        return [i for i in marks[item_id].get("moved_from") or () if i in own and i != item_id]

    def without(item_id: str, gone: Iterable[str]) -> Mark:
        mark = {name: value for name, value in marks[item_id].items() if name != "moved_from"}
        left = [i for i in marks[item_id].get("moved_from") or () if i not in gone]
        return {**mark, "moved_from": left} if left else mark

    givers: dict[str, list[str]] = {}
    for item_id in marks:
        for old in away(item_id):
            givers.setdefault(old, []).append(item_id)
    out = {i: without(i, {i, *away(i)}) for i in marks}
    for old, first in givers.items():
        seen, turn = {old}, first
        while turn:
            later: list[str] = []
            for item_id in turn:
                if item_id not in seen:
                    seen.add(item_id)
                    home = without(item_id, marks[item_id]["moved_from"])
                    out[old] = combine(out[old], home, levels) if old in out else home
                    later += givers.get(item_id, [])
            turn = later
    return out


def _aliases(own: Mapping[str, Mapping[str, Any]]) -> dict[str, tuple[str, bool]]:
    """old id -> (the id that has its marks now, whether it was a merged copy's)."""
    out: dict[str, tuple[str, bool]] = {}
    for item_id, item in own.items():
        for name in ("former_ids", "merged_ids"):
            for old in item.get(name) or ():
                if isinstance(old, str) and old not in own:
                    out.setdefault(old, (item_id, name == "merged_ids"))
    return out


def current_marks(
    items: Iterable[Mapping[str, Any]], state: Mapping[str, Any] | None
) -> dict[str, Mark]:
    """The records of the tracking ``state`` by the ids that ``items`` (as in data.json) have now;
    one that belongs to no item stays under its own id. ``state`` is left as it is."""
    state = state or {}
    raw = (state.get("items") or {}).items()
    marks = {i: _newer(dict(r)) for i, r in raw if isinstance(r, dict)}
    own = {i["id"]: i for i in items if isinstance(i.get("id"), str)}
    levels = (*LEVELS, *((state.get("statuses") or {}).get("out") or ()))
    marks = _give_back(marks, own, levels)
    for old, (item_id, merged) in _aliases(own).items():
        mark = marks.pop(old, None)
        if mark is None:
            continue
        if merged:  # not doing on a copy never hides the program
            mark = {n: v for n, v in mark.items() if n not in ("nfm", "nfm_at", "moved_from")} | {
                "moved_from": [*(i for i in mark.get("moved_from") or () if i != item_id), old][
                    -MAX_IDS:
                ]
            }
        if item_id in marks:
            marks[item_id] = combine(marks[item_id], mark, levels)
        elif set(mark) != {"moved_from"}:
            marks[item_id] = mark
    return marks
