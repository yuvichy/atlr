"""What your marks say about labs of equal fit, as plain data (no model, no files, no clock).

``read_labs`` reads the labs as the Research page has them, ``read_marks`` your moves in your own
order (site/order.js, DESIGN 66), stars, own ratings and "not doing". ``implied`` turns the marks into
pairs of labs of one fit, the better one first; ``hold_out`` keeps a fifth of them back, whole labs at
a time, and ``judge`` compares two orders on those. ``steady`` fits a new order around the labs you
placed. ``atelier.me.learn`` asks the model and decides (docs/rating.md, "Learned from your marks").

``anchors`` and ``sequence`` are site/order.js in Python; a test runs both on the same lists.
"""

import hashlib
from bisect import bisect_left
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from atelier.labname import name_key
from atelier.me.corrections import LEGACY_FIT

TOP, END = "^", "$"  # the ends of a list in site/order.js
LEVELS = (5, 4)  # the fits whose labs are ordered against each other
NEAR = 3  # rows above and below a placed lab that its place says something about
PAIRS_EACH = 6  # pairs one lab may give, so that one lab never decides
REACH = (
    5  # places one call may move a lab you never marked, or a quarter of its list if that is more
)
HOLD_OUT = 0.2  # the part of the pairs the model is never shown
MIN_HELD = 3  # labs, at least: fewer cannot tell an order from luck
MIXED = {"none:all", "starred"}  # lists that can show people among the labs
GONE = ("leader has left", "inactive")  # ``kind`` of a lab of the past (isGone in research.js)
UNDERGRADS = {
    "open": "welcomes undergraduates",
    "has": "has undergraduates",
    "had": "had undergraduates",
    "no": "takes no undergraduates",
}

Moves = Mapping[str, Mapping[str, Any]]
Order = Mapping[int, Sequence[str]]  # fit -> lab ids, best first


@dataclass(frozen=True)
class Lab:
    id: str
    name: str
    line: str
    field: str  # its main field's id
    field_name: str
    dept: str
    org: str
    leads: tuple[str, ...]  # names
    lead_ids: tuple[str, ...]
    undergrads: str
    fit: int | None  # as the page shows it: yours over the AI's, the best of its leaders
    ai: int | None  # the AI's alone
    own: int | None  # yours alone
    tie: float  # activity and prestige, the page's order inside one fit
    starred: bool  # the lab itself, not only a leader
    old_ids: tuple[str, ...] = ()
    names: frozenset[str] = frozenset()  # it and its leaders, as a search reads them


@dataclass(frozen=True)
class Mark:
    kind: str  # "move", "star", "liked" (named in fit.toml), "rating" or "not doing"
    lab: str
    at: str
    source: str  # the record it is saved on: the lab, or its leader
    list: str = ""  # a move: which list, and what stood before it
    after: tuple[str, ...] = ()
    why: str = ""  # a rating: your reason

    @property
    def key(self) -> str:
        """One thing you did is one mark, on however many labs and records it is saved."""
        return f"{self.kind}|{self.at or self.source}"


@dataclass(frozen=True)
class Pair:
    better: str
    worse: str
    by: str  # the marked lab it comes from


@dataclass(frozen=True)
class Test:
    """How often two orders were right about the pairs that were held back."""

    pairs: int
    labs: int
    learned: int
    today: int
    passes: bool


# -- the page's labs and your marks ----------------------------------------------------------------


def _best(values: Iterable[int | None]) -> int | None:
    return max((v for v in values if v is not None), default=None)


def _own_fit(record: Mapping[str, Any]) -> int | None:
    for name, low, scale in (("mine_fit", 1, (1, 2, 3, 4, 5)), ("mine", 0, LEGACY_FIT)):
        value = record.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value - low < len(scale):
            return scale[value - low]
    return None


def _tie(item: Mapping[str, Any]) -> float:
    """``tieOf`` in app.js."""
    tie = item.get("tiebreak")
    if tie is None:
        tie = (item.get("extras") or {}).get("prestige")
    return -1.0 if tie is None else float(tie)


def read_labs(payload: Mapping[str, Any], saved: Mapping[str, Mapping[str, Any]]) -> list[Lab]:
    """The labs of the page's data that still run (centers and programs are listed apart, and are
    no labs), with your own ratings from ``saved`` (the records of the tracking state)."""
    items = {i["id"]: i for i in payload.get("items") or ()}
    names = {f["id"]: str(f["name"]) for f in payload.get("fields") or ()}
    out = []
    for raw in payload.get("labs") or ():
        if raw.get("program") is True or raw.get("kind") in GONE:
            continue
        leaders = [items[p] for p in raw["leaders"] if p in items]
        ai = {p["id"]: (p.get("evidence") or {}).get("fit") for p in leaders}
        own = {p["id"]: _own_fit(saved.get(p["id"]) or {}) for p in leaders}
        said = raw.get("undergrads") or {}
        out.append(
            Lab(
                id=raw["id"],
                name=str(raw.get("short") or raw["name"]),
                line=str(raw.get("line") or raw.get("works_on") or ""),
                field=str(raw.get("field_main") or ""),
                field_name=names.get(str(raw.get("field_main")), ""),
                dept=str((raw.get("units") or [""])[0]),
                org=str(raw.get("org") or payload.get("home") or ""),
                leads=tuple(str(p["title"]) for p in leaders),
                lead_ids=tuple(p["id"] for p in leaders),
                undergrads=UNDERGRADS.get(str(said.get("code")), "says nothing of undergraduates"),
                fit=_best(own[i] if own[i] is not None else ai[i] for i in ai),
                ai=_best(ai.values()),
                own=_best(own.values()),
                tie=max((_tie(p) for p in leaders), default=-1.0),
                starred=bool((saved.get(raw["id"]) or {}).get("star")),
                old_ids=tuple(raw.get("former_ids") or ()),
                names=frozenset(
                    name_key(str(n))
                    for n in (
                        raw["name"],
                        raw.get("short") or "",
                        *(raw.get("other_names") or ()),
                        *(p["title"] for p in leaders),
                    )
                ),
            )
        )
    return out


_AT = {"star": "star_at", "nfm": "nfm_at"}


def _marked(lab: Lab, kind: str, saved: Mapping[str, Mapping[str, Any]]) -> tuple[str, str] | None:
    """(the record it is on, when) if the lab is marked so: ``marked`` in site/labmarks.js."""
    own = saved.get(lab.id) or {}
    if own.get(kind) or own.get(_AT[kind]):
        return (lab.id, str(own.get(_AT[kind]) or "")) if own.get(kind) else None
    held = [(i, saved[i]) for i in lab.lead_ids if (saved.get(i) or {}).get(kind)]
    if not held or (kind == "nfm" and len(held) < len(lab.lead_ids)):
        return None
    return held[0][0], str(held[0][1].get(_AT[kind]) or "")


def _called(name: str) -> set[str]:
    """What a lab may be called when somebody writes ``name``: "Vale" is also "Vale Lab"."""
    key = name_key(name)
    return {key, f"{key} lab"} if key else set()


def unmatched(labs: Iterable[Lab], liked: Iterable[str]) -> list[str]:
    """The names in ``liked`` that no lab and no leader of one has."""
    known = {n for lab in labs for n in lab.names}
    return [name for name in liked if not _called(name) & known]


def read_marks(
    labs: Sequence[Lab], state: Mapping[str, Any], liked: Iterable[str] = ()
) -> list[Mark]:
    """What you did to ``labs`` in the tracking state, the newest first, then the labs you named as
    ``liked`` (``[learn]`` in fit.toml) that have no star. Headings you moved say nothing about one lab and
    are left out."""
    saved = state.get("items") or {}
    liked = list(liked)
    out = []
    for lab in labs:
        for kind, word in (("star", "star"), ("nfm", "not doing")):
            found = _marked(lab, kind, saved)
            if found:
                out.append(Mark(word, lab.id, found[1], found[0]))
        for who in lab.lead_ids:
            record = saved.get(who) or {}
            if _own_fit(record) is not None:
                why = str(record.get("mine_why") or "")
                out.append(Mark("rating", lab.id, str(record.get("mine_at") or ""), who, why=why))
        named = next((name for name in liked if _called(name) & lab.names), None)
        if named is not None and not _marked(lab, "star", saved):
            out.append(Mark("liked", lab.id, "", name_key(named)))
    now = {old: lab.id for lab in labs for old in (*lab.old_ids, lab.id)}
    for name, moves in (state.get("order") or {}).items():
        for moved, move in moves.items() if not name.startswith("groups:") else ():
            if moved in now:
                after = tuple(now.get(a, a) for a in move["after"])
                out.append(Mark("move", now[moved], str(move["at"]), now[moved], name, after))
    return sorted(out, key=lambda m: (m.at, m.kind, m.lab, m.list), reverse=True)


# -- the page's order --------------------------------------------------------------------------------


def places(labs: Iterable[Lab], order: Order) -> dict[str, float]:
    """Where each lab stands inside its fit under a learned ``order`` (``place`` in
    site/learned.js): a lab the order names stands at its number; one that is new since, or has
    another fit now, comes in where activity and prestige put it among those that are named."""
    labs = list(labs)
    out: dict[str, float] = {}
    for level, ids in order.items():
        here = {lab.id: lab for lab in labs if lab.fit == level}
        listed = [i for i in ids if i in here]
        out.update({i: float(n) for n, i in enumerate(listed)})
        ties = sorted(-here[i].tie for i in listed)
        for i, lab in here.items():
            if i not in out:
                out[i] = bisect_left(ties, -lab.tie) - 0.5
    return out


def by_fit(labs: Iterable[Lab], order: Order) -> list[Lab]:
    """The labs as the page sorts them before your own order: fit, the learned place, activity and
    prestige, name."""
    labs = list(labs)
    place = places(labs, order)
    return sorted(
        labs,
        key=lambda x: (-(x.fit or 0), place.get(x.id, 0.0), -x.tie, x.name.casefold(), x.id),
    )


def anchors(ids: Sequence[str], moves: Moves) -> dict[str, str]:
    """What each moved id of ``ids`` stands right after now (``anchors`` in site/order.js)."""
    here = set(ids)
    on: dict[str, str] = {}

    def free(moved: str, x: str) -> bool:
        if x in (TOP, END):
            return True
        if x not in here:
            return False
        at: str | None = x
        while at is not None:
            if at == moved:
                return False
            at = on.get(at)
        return True

    mine = sorted(i for i in ids if i in moves)
    for moved in sorted(mine, key=lambda i: str(moves[i]["at"]), reverse=True):
        x = next((a for a in moves[moved]["after"] if free(moved, a)), None)
        if x is not None:
            on[moved] = x
    return on


def sequence(ids: Sequence[str], moves: Moves) -> list[str]:
    """``ids``, sorted by fit, in your order (``sequence`` in site/order.js)."""
    on = anchors(ids, moves)
    after: dict[str, list[str]] = {}
    for moved, x in on.items():
        after.setdefault(x, []).append(moved)
    out: list[str] = []

    def put(first: str) -> None:
        todo = [first]
        while todo:
            one = todo.pop()
            out.append(one)
            todo.extend(reversed(after.get(one, [])))

    for one in after.get(TOP, []):
        put(one)
    for one in ids:
        if one not in on:
            put(one)
    for one in reversed(after.get(END, [])):
        put(one)
    return out


def listed(name: str, home: str) -> Callable[[Lab], bool]:
    """Which labs the list ``name`` of the Research page holds (``model`` in site/research.js)."""
    kind, _, what = name.partition(":")
    if kind == "starred":
        return lambda lab: lab.starred
    if kind == "org":
        return lambda lab: lab.org == what
    if kind == "field":
        return lambda lab: lab.org == home and (lab.field or "?") == what
    if kind == "dept":
        return lambda lab: lab.org == home and (lab.dept or "?") == what
    return lambda lab: name == "none:all" and lab.org == home


def _moves_of(marks: Iterable[Mark]) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for m in marks:
        if m.kind == "move":
            out.setdefault(m.list, {})[m.lab] = {"after": m.after, "at": m.at}
    return out


def steady(
    new: Order, today: Sequence[Lab], marks: Iterable[Mark], home: str
) -> dict[int, list[str]]:
    """``new`` as near as it goes without moving a lab you placed, and without moving one you never marked
    further than one call may (``reach``). ``today`` are the labs as the page sorts them now (``by_fit``).

    A placed lab hangs on another one, so it stays where it is, in every list, when that one keeps its
    number in its fit and equally many labs of each list stand before it. So the ones that something hangs on
    never move, and past them only labs change places that are in the same of those lists. A marked lab that
    is in none of them stands wherever the order says, except when something hangs in a list that shows people
    among the labs (``MIXED``): they stand by their number among all labs.

    A lab's own page can ask to be put first, and the test sees only labs you marked. So a lab without a mark
    may pass, or be passed by, at most a quarter of the others without one: no text brings a lab from the lower
    half into the first quarter. The labs you marked are not held down, nor counted in this."""
    marks = list(marks)
    hung: set[str] = set()  # the labs that a placed one stands after
    # lab -> the lists with such labs in which it is not placed itself
    lists: dict[str, set[str]] = {}
    for name, moves in _moves_of(marks).items():
        belongs = listed(name, home)
        members = [lab.id for lab in today if belongs(lab)]
        on = anchors(members, moves)
        roots = set(on.values()) - on.keys() - {TOP, END}
        hung |= roots
        for i in members if roots else ():
            if i not in on:
                lists.setdefault(i, set()).add(name)
    marked = {m.lab for m in marks}
    loose = (
        marked - hung - lists.keys() if not any(MIXED & held for held in lists.values()) else set()
    )
    out: dict[int, list[str]] = {}
    for fit, ids in new.items():
        rank = {i: n for n, i in enumerate(ids)}
        row = [lab.id for lab in today if lab.id in rank]
        rest = _settled([i for i in row if i not in loose], rank, hung, lists, marked)
        out[fit] = _put_in(rest, [i for i in row if i in loose], rank)
    return out


def _put_in(row: Sequence[str], more: Iterable[str], rank: Mapping[str, int]) -> list[str]:
    """``row`` with the labs of ``more`` in it, each below as many of ``row`` as ``rank`` has above it."""
    more = sorted(more, key=rank.__getitem__)
    out: list[str] = []
    for n in range(len(row) + 1):
        out += [i for i in more if sum(rank[x] < rank[i] for x in row) == n]
        out += row[n : n + 1]
    return out


def _settled(
    row: list[str],
    rank: Mapping[str, int],
    hung: Collection[str],
    lists: Mapping[str, Collection[str]],
    marked: Collection[str],
) -> list[str]:
    """``row`` in the order of ``rank`` as far as the ``hung`` labs and the reach of one call allow."""
    plain = [i for i in row if i not in marked]
    began = {
        i: n for n, i in enumerate(plain)
    }  # the number of each lab without a mark, among those
    reach = max(REACH, len(plain) // 4)

    def may_cross(n: int, k: int) -> bool:
        one, other = row[n], row[k]
        if rank[one] < rank[other] or lists.get(one) != lists.get(other):
            return False
        if one in hung or other in hung or not any(i in hung for i in row[n + 1 : k]):
            return False
        first = sum(i not in marked for i in row[:n])
        now = [i for i in (other, *row[n + 1 : k], one) if i not in marked]
        return all(abs(first + m - began[i]) <= reach for m, i in enumerate(now))

    changed = any(i in hung for i in row)
    while changed:  # each change leaves fewer pairs the wrong way round, so it ends
        changed = False
        for n in range(len(row)):
            for k in range(n + 2, len(row)):
                if may_cross(n, k):
                    row[n], row[k], changed = row[k], row[n], True
    out: list[str] = []
    part: list[str] = []
    for i in row:
        if i in hung:
            out += [*_between(part, out, rank, began, reach), i]
            part = []
        else:
            part.append(i)
    return out + _between(part, out, rank, began, reach)


def _between(
    part: Sequence[str],
    before: Sequence[str],
    rank: Mapping[str, int],
    began: Mapping[str, int],
    reach: int,
) -> list[str]:
    """The labs between two hung ones in the order of ``rank``. The ones without a mark (in ``began``) take
    the next number each, the best first, unless one that has waited as long as it may must go now. A lab
    you marked stands below as many of them as the order says."""
    rest = sorted((i for i in part if i in began), key=began.__getitem__)
    first = sum(i in began for i in before)
    order: list[str] = []
    while rest:
        n = first + len(order)
        best = 0
        for k, i in enumerate(rest):
            if began[i] - reach <= n and rank[i] < rank[rest[best]]:
                best = k
            if n + k + 1 > began[i] + reach:
                break  # it cannot wait longer: nothing behind it goes first
        order.append(rest.pop(best))
    return _put_in(order, (i for i in part if i not in began), rank)


def moved(old: Sequence[str], new: Sequence[str]) -> int:
    """The fewest labs one has to move to get from ``old`` to ``new`` (the same labs)."""
    rank = {i: n for n, i in enumerate(old)}
    tails: list[int] = []  # the longest run that keeps its order
    for n in (rank[i] for i in new):
        at = bisect_left(tails, n)
        tails[at : at + 1] = [n]
    return len(new) - len(tails)


# -- what the marks imply ------------------------------------------------------------------------------


def _side(lab: Lab, marks: Collection[str]) -> int:
    """Which way your marks lift a lab against others of its AI fit: 1, 0 or -1."""
    if "not doing" in marks:
        return -1
    if lab.own is not None and lab.ai is not None and lab.own != lab.ai:
        return 1 if lab.own > lab.ai else -1
    return 1 if {"star", "liked"} & set(marks) else 0


def _spread(rows: Sequence[str], n: int) -> list[str]:
    """``n`` of ``rows``, evenly over all of them."""
    if len(rows) <= n:
        return list(rows)
    return [rows[int((k + 0.5) * len(rows) / n)] for k in range(n)]


def implied(today: Sequence[Lab], marks: Sequence[Mark], home: str) -> list[Pair]:
    """The pairs of labs of one fit that your marks decide, at most ``PAIRS_EACH`` for a lab. ``today``
    are the labs as the page sorts them (``by_fit``), ``marks`` the newest first.

    A lab you placed is below the ``NEAR`` above it and above the ``NEAR`` below it. A starred lab, or
    one you rated higher than the AI, is above labs of its AI fit, taken evenly over today's order; "not
    doing" or rated lower is below them. The other lab of a pair never has a mark itself: an order
    that only repeats the marks it was shown would else pass for one that learned from them. When two
    lists say the opposite the newer move stands."""
    by_id = {lab.id: lab for lab in today}
    kinds: dict[str, set[str]] = {}
    for m in marks:
        kinds.setdefault(m.lab, set()).add(m.kind)
    found: dict[str, dict[str, Pair]] = {}  # marked lab -> the other lab -> the pair

    def add(one: str, other: str, better: bool) -> None:
        mine = found.setdefault(one, {})
        if other not in mine and len(mine) < PAIRS_EACH:
            mine[other] = Pair(*((one, other) if better else (other, one)), one)

    moves = _moves_of(marks)
    shown = {}
    for name in moves:
        belongs = listed(name, home)
        shown[name] = sequence([lab.id for lab in today if belongs(lab)], moves[name])
    for m in marks:
        fit = by_id[m.lab].fit
        if m.kind != "move" or fit not in LEVELS or m.lab not in shown[m.list]:
            continue
        peers = [
            i
            for i in shown[m.list]
            if i == m.lab or (by_id[i].fit == by_id[i].ai == fit and i not in kinds)
        ]
        at = peers.index(m.lab)
        for i in reversed(peers[max(0, at - NEAR) : at]):
            add(m.lab, i, False)
        for i in peers[at + 1 : at + 1 + NEAR]:
            add(m.lab, i, True)
    for one in dict.fromkeys(m.lab for m in marks):
        lab = by_id[one]
        side = _side(lab, kinds[one])
        if side and lab.ai in LEVELS:
            plain = [x.id for x in today if x.ai == lab.ai and x.id not in kinds]
            for other in _spread(plain, PAIRS_EACH):
                add(one, other, side > 0)
    return [p for mine in found.values() for p in mine.values()]


def draw(lab: str) -> str:
    """Chance that is the same every time: labs sorted by this are in no order that means anything."""
    return hashlib.sha256(lab.encode()).hexdigest()


def hold_out(pairs: Sequence[Pair], shown: Collection[str]) -> set[str]:
    """The marked labs the model is not told about: at least ``HOLD_OUT`` of the pairs and
    ``MIN_HELD`` labs, drawn by a hash of the id. One that the order in use was made from (``shown``)
    is never taken: that order would be tested on what it knows, and the new one not."""
    size: dict[str, int] = {}
    for p in pairs:
        size[p.by] = size.get(p.by, 0) + 1
    out: set[str] = set()
    for one in sorted((i for i in size if i not in shown), key=draw):
        if sum(size[i] for i in out) >= HOLD_OUT * len(pairs) and len(out) >= MIN_HELD:
            break
        out.add(one)
    return out


def judge(
    pairs: Sequence[Pair], learned: Callable[[Pair], bool], today: Callable[[Pair], bool]
) -> Test:
    """Does the ``learned`` order, as the page would use it, lose more of the held back labs than it wins?
    Each function says whether its order has the better one of a pair first. The test is a veto: the order
    passes unless it is worse (docs/rating.md says why).

    You move a lab because today's order is wrong about it, so on moves any other order, a random one
    too, beats today's. A lab is therefore won when the new order is right about more of its pairs than
    today's order and than a coin (half of them), whichever is higher, and lost when about fewer."""
    votes: dict[str, list[int]] = {}
    for p in pairs:
        n = votes.setdefault(p.by, [0, 0, 0])
        n[0] += learned(p)
        n[1] += today(p)
        n[2] += 1
    right, before, total = (sum(v[k] for v in votes.values()) for k in range(3))
    bars = [(v[0], max(v[1], v[2] / 2)) for v in votes.values()]
    won, lost = sum(a > b for a, b in bars), sum(a < b for a, b in bars)
    return Test(total, len(votes), right, before, won >= lost)
