import itertools
import json
import os
import re
import subprocess
from dataclasses import fields, replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from atelier import state
from atelier.models import (
    DeadlineClaim,
    DeadlineKind,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    make_opportunity,
)
from atelier.normalize import PROGRAM_PAGES, apply_status, refresh_deadline
from atelier.state import (
    DEFAULT_DISMISSED_PATH,
    DEFAULT_STATE_PATH,
    carry_over,
    follow_moved,
    keep_marked,
    load_dismissed,
    load_state,
    save_dismissed,
    save_state,
)

TODAY = date(2026, 12, 16)
OLD = date(2026, 6, 1)


def item(title: str = "Fellowship", **kw: object) -> Opportunity:
    args: dict[str, object] = {
        "type": OppType.FUNDING,
        "title": title,
        "today": TODAY,
        "source_urls": (f"https://x.example/{title.lower().replace(' ', '-')}",),
        "sources": ("src",),
    }
    args.update(kw)
    return make_opportunity(**args)  # type: ignore[arg-type]


def run(
    prev: list[Opportunity],
    cur: list[Opportunity],
    *,
    dismissed: set[str] | None = None,
    unavailable: set[str] | None = None,
) -> list[Opportunity]:
    return carry_over(
        prev, cur, TODAY, dismissed=dismissed or set(), unavailable=unavailable or set()
    )


def test_first_seen_preserved() -> None:
    prev = [replace(item(), first_seen=OLD)]
    out = run(prev, [item()])
    assert out[0].first_seen == OLD
    assert out[0].new is False


def test_first_seen_earliest_of_match_and_current() -> None:
    prev = replace(item(), first_seen=date(2026, 5, 1))
    cur = replace(item(), first_seen=date(2026, 3, 1))
    assert run([prev], [cur])[0].first_seen == date(2026, 3, 1)


def test_dismissed_persists() -> None:
    cur = item()
    out = run([], [cur], dismissed={cur.id})
    assert out[0].status is Status.DISMISSED
    # still dismissed after status recomputation
    assert apply_status(out, TODAY)[0].status is Status.DISMISSED


def test_previous_dismissed_status_carries() -> None:
    prev = [replace(item(), status=Status.DISMISSED)]
    assert run(prev, [item()])[0].status is Status.DISMISSED


def test_dismissed_applies_to_carried_item() -> None:
    prev = item()
    out = run([prev], [], dismissed={prev.id}, unavailable={"src"})
    assert out[0].status is Status.DISMISSED


def test_vanished_real_future_becomes_stale_unconfirmed() -> None:
    prev = item(deadline=TODAY + timedelta(days=5), deadline_kind=DeadlineKind.REAL)
    out = run([prev], [])
    assert len(out) == 1
    assert out[0].stale is True
    assert out[0].deadline_kind is DeadlineKind.UNCONFIRMED
    assert out[0].deadline == prev.deadline
    assert out[0].new is False


def test_vanished_deadline_today_is_future() -> None:
    prev = item(deadline=TODAY, deadline_kind=DeadlineKind.UNCONFIRMED)
    out = run([prev], [])
    assert out[0].stale is True


def test_vanished_past_item_archived_not_deleted() -> None:
    prev = item(deadline=TODAY - timedelta(days=3), deadline_kind=DeadlineKind.REAL)
    out = apply_status(run([prev], []), TODAY)
    assert len(out) == 1
    assert out[0].status is Status.PAST
    assert out[0].deadline_kind is DeadlineKind.REAL


def event(day: date, title: str = "Winter school", **kw: object) -> Opportunity:
    """An event with a page of its own; its id is its title and date."""
    given: dict[str, object] = {"type": OppType.EVENT, "deadline": day}
    return item(title, **{**given, "deadline_kind": DeadlineKind.REAL, **kw})


JAN = date(2027, 1, 20)


def test_an_event_that_was_moved_is_the_same_one() -> None:
    old = replace(event(JAN), former_ids=("older",), first_seen=OLD)
    for day in (date(2027, 1, 12), date(2027, 1, 28)):
        new = event(day)
        kept = replace(old, stale=True)  # what carry_over makes of it
        (out,) = follow_moved([new, kept], [old], {new.id}, TODAY)
        assert (out.id, out.deadline) == (new.id, day)
        assert out.former_ids == (old.id, "older")
        assert (out.first_seen, out.new, out.status) == (OLD, False, Status.ACTIVE)
        # dropped from the list already (talks and campus events are replaced): the same
        assert follow_moved([new], [old], {new.id}, TODAY) == [out]
    gone = replace(old, status=Status.DISMISSED)
    (out,) = follow_moved([new, gone], [gone], {new.id}, TODAY)
    assert out.status is Status.DISMISSED


@pytest.mark.parametrize(
    ("old", "now", "why"),
    [
        ([event(JAN)], [event(JAN)], "the date is the same"),
        ([event(TODAY)], [event(JAN)], "it takes place today: this is the next one"),
        ([event(JAN)], [event(JAN), event(date(2027, 1, 27))], "the old date is still listed"),
        ([event(JAN), event(date(2027, 1, 27))], [event(date(2027, 2, 3))], "it repeats"),
        ([event(JAN)], [event(date(2027, 2, 3)), event(date(2027, 2, 10))], "it repeats now"),
        ([event(JAN)], [event(date(2027, 2, 3), "Summer school")], "another name"),
        (
            [event(JAN)],
            [event(date(2027, 2, 3), source_urls=("https://y.example/other",))],
            "another page",
        ),
        ([item(deadline=JAN)], [event(date(2027, 2, 3), "Fellowship")], "no event before"),
    ],
)
def test_another_event_never_takes_the_marks(
    old: list[Opportunity], now: list[Opportunity], why: str
) -> None:
    items = [*now, *(o for o in old if o.id not in {n.id for n in now})]
    assert follow_moved(items, old, {n.id for n in now}, TODAY) == items, why


@pytest.mark.parametrize(
    "title",
    [
        "RESCHEDULED: Winter school",
        "Postponed - Winter school",
        "[Rescheduled] Winter school",
        "NEW DATE! Winter school",
        "Winter school (postponed)",
        "Winter school - RESCHEDULED",
    ],
)
def test_a_title_that_says_it_was_moved_is_the_same_name(title: str) -> None:
    old = event(JAN)
    new = event(date(2027, 1, 28), title, source_urls=old.source_urls)
    (out,) = follow_moved([new, old], [old], {new.id}, TODAY)
    assert (out.id, out.former_ids) == (new.id, (old.id,))
    # postponed on the day itself, or read a few days later: the title says that it is that one
    for day in (TODAY, TODAY - timedelta(days=6)):
        held = event(day)
        (out,) = follow_moved([new], [held], {new.id}, TODAY)
        assert out.former_ids == (held.id,)
    long_ago = event(TODAY - timedelta(days=8))
    assert follow_moved([new], [long_ago], {new.id}, TODAY) == [new]


def test_a_marked_event_that_is_not_listed_for_once_stays() -> None:
    """Then it is still known when it comes back with another date."""
    marked, other, over = event(JAN), event(JAN, "Other"), event(TODAY - timedelta(days=1), "Over")
    before = [marked, other, over, item("Grant", deadline=JAN)]
    (kept,) = keep_marked([], before, {marked.id, over.id, "feed"}, TODAY)
    assert (kept.id, kept.stale, kept.deadline_kind) == (marked.id, True, DeadlineKind.UNCONFIRMED)
    # also by an id it had before; not when it is there, or went on as another one
    old = replace(marked, former_ids=("older",))
    assert [i.id for i in keep_marked([], [old], {"older"}, TODAY)] == [marked.id]
    assert keep_marked([marked], [marked], {marked.id}, TODAY) == [marked]
    moved = replace(event(date(2027, 1, 28)), former_ids=(marked.id,))
    assert keep_marked([moved], [marked], {marked.id}, TODAY) == [moved]
    gone = replace(marked, status=Status.DISMISSED)
    assert keep_marked([], [gone], {marked.id}, TODAY) == []


def test_vanished_placeholder_item_removed() -> None:
    placeholder = item(deadline=TODAY + timedelta(days=9), deadline_kind=DeadlineKind.PLACEHOLDER)
    undated = item("Undated")
    assert run([placeholder, undated], []) == []


def test_vanished_without_sources_follows_date_rules() -> None:
    dated = item(
        "Dated",
        sources=(),
        deadline=TODAY + timedelta(days=2),
        deadline_kind=DeadlineKind.REAL,
    )
    undated = item("Undated", sources=())
    out = run([dated, undated], [], unavailable={"src"})
    assert [o.id for o in out] == [dated.id]
    assert out[0].stale is True


def test_items_of_failed_source_carried_unchanged() -> None:
    old_check = date(2026, 11, 1)
    prev = replace(
        item("Undated", sources=("a",)),
        last_checked=old_check,
        deadline=TODAY + timedelta(days=14),
        deadline_kind=DeadlineKind.PLACEHOLDER,
    )
    multi = replace(item("Multi", sources=("a", "b")), last_checked=old_check)
    partial = item("Partial", sources=("a", "ok"))
    out = run([prev, multi, partial], [], unavailable={"a", "b"})
    assert out == [prev, multi]
    assert out[0].last_checked == old_check
    assert out[0].stale is False


def test_current_item_with_deadline_never_stale() -> None:
    prev = replace(item(), stale=True)
    cur = replace(item(), stale=True)
    assert run([prev], [cur])[0].stale is False


def test_new_recomputed_not_copied() -> None:
    prev = replace(item("Old"), new=True)
    cur_old = replace(item("Old"), new=True)
    cur_new = replace(item("Fresh"), new=False)
    out = run([prev], [cur_old, cur_new])
    assert [o.new for o in out] == [False, True]


def test_lab_id_change_matched_by_contact_url_keeps_first_seen_and_dismissal() -> None:
    prev = replace(
        make_opportunity(
            type=OppType.LAB,
            title="Prof X",
            today=TODAY,
            source_urls=("https://openalex.org/A1",),
            sources=("openalex",),
        ),
        first_seen=OLD,
    )
    cur = make_opportunity(
        type=OppType.LAB,
        title="Prof X",
        today=TODAY,
        source_urls=("https://openalex.org/A1",),
        contact_url="https://lab.example/x/",
        sources=("openalex",),
    )
    cur = replace(cur, id="newid")
    assert cur.id != prev.id
    out = run([prev], [cur], dismissed={prev.id})
    assert len(out) == 1
    assert out[0].id == "newid"
    assert out[0].first_seen == OLD
    assert out[0].new is False
    assert out[0].status is Status.DISMISSED


def test_lab_matches_previous_contact_url() -> None:
    prev = make_opportunity(
        type=OppType.LAB,
        title="P",
        today=TODAY,
        contact_url="https://lab.example/p",
        sources=("openalex",),
    )
    cur = replace(
        make_opportunity(
            type=OppType.LAB,
            title="P",
            today=TODAY,
            source_urls=("https://LAB.example/p/",),
            sources=("openalex",),
        ),
        id="other",
    )
    assert run([prev], [cur])[0].new is False


def test_shared_listing_url_does_not_cross_match() -> None:
    listing = ("https://x.example/listing",)
    p1 = item("One", source_urls=listing)
    p2 = item("Two", source_urls=listing)
    c1 = item("Three", source_urls=listing)
    c2 = item("Four", source_urls=listing)
    out = run([p1, p2], [c1, c2])
    assert [o.new for o in out[:2]] == [True, True]
    # a URL held by one previous but two current items is also ambiguous
    out2 = run([p1], [c1, c2])
    assert [o.new for o in out2[:2]] == [True, True]
    # and one current but two previous
    out3 = run([p1, p2], [c1])
    assert out3[0].new is True


def test_lab_and_item_url_spaces_do_not_meet() -> None:
    prev = make_opportunity(
        type=OppType.LAB, title="L", today=TODAY, contact_url="https://x.example/p"
    )
    cur = replace(item("Item", source_urls=("https://x.example/p",)), id="zzz")
    assert run([prev], [cur])[0].new is True


def test_output_order_deterministic() -> None:
    far = TODAY + timedelta(days=30)
    kw: dict[str, object] = {"deadline": far, "deadline_kind": DeadlineKind.REAL}
    v1 = item("V1", **kw)
    v2 = item("V2", **kw)
    keep = item("Keep")
    c1 = item("C1")
    c2 = item("Keep")
    prev = [v1, keep, v2]
    out = run(prev, [c1, c2])
    assert [o.title for o in out] == ["C1", "Keep", "V1", "V2"]
    assert run(prev, [c1, c2]) == out


def test_state_round_trip_all_fields(tmp_path: Path) -> None:
    full = Opportunity(
        id="abc",
        type=OppType.EVENT,
        title="Talk",
        source_urls=("https://a.example", "https://b.example"),
        deadline=date(2027, 1, 2),
        deadline_kind=DeadlineKind.REAL,
        evidence_quote="due Jan 2",
        fields=("physics", "math"),
        restrictions=("us-only",),
        paid=True,
        score=0.75,
        maybe=True,
        status=Status.PAST,
        first_seen=date(2026, 1, 1),
        last_checked=date(2026, 2, 2),
        needs_login=True,
        new=True,
        contact_name="N",
        contact_url="https://c.example",
        contact_email="n@c.example",
        recent_works=("w1", "w2"),
        why_match="because",
        sources=("s1", "s2"),
        stale=True,
        term="Winter",
        origin="ai",
        in_directory=True,
        general=True,
        source_snapshot=date(2026, 1, 30),
        merged_ids=("dup",),
        faculty_check="affiliation",
        faculty_status="unverified",
        faculty_note="unverified: not in a UChicago faculty directory",
        link_status=(("https://a.example", "broken"), ("https://b.example", "bot_blocked")),
        deadline_claims=(
            DeadlineClaim(date(2027, 1, 2), DeadlineKind.REAL, "due Jan 2", "https://a", "s1"),
            DeadlineClaim(date(2027, 1, 4), DeadlineKind.UNCONFIRMED, None, "https://b", "s2"),
        ),
    )
    minimal = item("Min")
    path = tmp_path / "sub" / "dir" / "state.json"
    save_state(path, [full, minimal])
    assert load_state(path, today=TODAY, warnings=[]) == [full, minimal]
    assert {f.name for f in fields(Opportunity)} == set(json.loads(path.read_text())["items"][0])
    assert json.loads(path.read_text())["version"] == 1
    assert [p.name for p in path.parent.iterdir()] == ["state.json"]


def test_load_missing_keys_and_unknown_keys(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    raw = {
        "version": 1,
        "items": [{"type": "lab", "title": "T", "future_field": 1, "source_urls": ["u"]}],
    }
    path.write_text(json.dumps(raw))
    (got,) = load_state(path, today=TODAY, warnings=[])
    assert got.first_seen == TODAY
    assert got.last_checked == TODAY
    assert got.title == "T"
    assert got.source_urls == ("u",)
    assert got.type is OppType.LAB
    assert got.sources == ()
    assert got.deadline is None
    assert got.deadline_kind is DeadlineKind.NONE


def test_load_missing_file_returns_empty(tmp_path: Path) -> None:
    assert load_state(tmp_path / "nope.json", today=TODAY, warnings=[]) == []
    assert load_dismissed(tmp_path / "nope.json", today=TODAY, warnings=[]) == set()


@pytest.mark.parametrize(
    "content",
    [
        b"{not json",
        b"\xff\xfe\x00",
        b"[1, 2]",
        b'{"version": 2, "items": []}',
        b'{"version": 1, "items": {}}',
        b'{"version": 1, "items": [{"title": "no type"}]}',
        b'{"version": 1, "items": [{"type": "lab", "title": "T", "deadline": "nope"}]}',
    ],
)
def test_corrupt_state_file_backed_up_not_overwritten(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "state.json"
    path.write_bytes(content)
    assert load_state(path, today=TODAY, warnings=[]) == []
    assert not path.exists()
    backup = tmp_path / f"state.json.corrupt-{TODAY.isoformat()}"
    assert backup.read_bytes() == content


def test_corrupt_backup_never_overwrites_existing(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    stem = f"state.json.corrupt-{TODAY.isoformat()}"
    (tmp_path / stem).write_text("first")
    path.write_text("second{")
    assert load_state(path, today=TODAY, warnings=[]) == []
    path.write_text("third{")
    assert load_state(path, today=TODAY, warnings=[]) == []
    assert (tmp_path / stem).read_text() == "first"
    assert (tmp_path / f"{stem}.1").read_text() == "second{"
    assert (tmp_path / f"{stem}.2").read_text() == "third{"


def test_unreadable_state_is_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.mkdir()  # reading a directory raises OSError
    assert load_state(path, today=TODAY, warnings=[]) == []
    assert not path.exists()


def test_dismissed_round_trip_and_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "local" / "dismissed.json"
    save_dismissed(path, {"b", "a"})
    assert load_dismissed(path, today=TODAY, warnings=[]) == {"a", "b"}
    assert json.loads(path.read_text())["dismissed"] == ["a", "b"]
    path.write_text("garbage")
    assert load_dismissed(path, today=TODAY, warnings=[]) == set()
    assert (tmp_path / "local" / f"dismissed.json.corrupt-{TODAY.isoformat()}").exists()
    path.write_text('{"version": 1, "dismissed": [1]}')
    assert load_dismissed(path, today=TODAY, warnings=[]) == set()
    path.write_text('{"version": 1, "dismissed": "x"}')
    assert load_dismissed(path, today=TODAY, warnings=[]) == set()


def test_save_is_atomic_and_cleans_up_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item("Keep")])
    before = path.read_text()

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("disk")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        save_state(path, [item("Other")])
    assert path.read_text() == before
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_default_paths_are_gitignored() -> None:
    root = Path(state.__file__).resolve().parents[2]
    for p in (DEFAULT_STATE_PATH, DEFAULT_DISMISSED_PATH):
        result = subprocess.run(
            ["git", "check-ignore", "-q", str(p)], cwd=root, capture_output=True, check=False
        )
        assert result.returncode == 0, f"{p} is not gitignored"


def test_corrupt_state_warns_naming_backup(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{bad")
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert len(warnings) == 1
    assert f"state.json.corrupt-{TODAY.isoformat()}" in warnings[0]
    dpath = tmp_path / "dismissed.json"
    dpath.write_text("{bad")
    dw: list[str] = []
    assert load_dismissed(dpath, today=TODAY, warnings=dw) == set()
    assert f"dismissed.json.corrupt-{TODAY.isoformat()}" in dw[0]
    ok: list[str] = []
    assert load_state(tmp_path / "none.json", today=TODAY, warnings=ok) == []
    assert ok == []


def test_recurring_event_dates_kept_apart() -> None:
    page = ("https://x.example/seminar",)
    dec1 = item(
        "Seminar",
        type=OppType.EVENT,
        source_urls=page,
        deadline=date(2026, 12, 1),
        deadline_kind=DeadlineKind.REAL,
    )
    dec30 = item(
        "Seminar",
        type=OppType.EVENT,
        source_urls=page,
        deadline=date(2026, 12, 30),
        deadline_kind=DeadlineKind.REAL,
    )
    assert dec1.id != dec30.id
    out = run([dec1], [dec30])
    assert [o.id for o in out] == [dec30.id, dec1.id]
    assert out[0].new is True
    archived = apply_status(out, TODAY)
    assert archived[1].status is Status.PAST


def test_single_item_listing_does_not_absorb_or_spread_dismissal() -> None:
    listing = ("https://x.example/grants",)
    old = item(
        "Old Grant",
        source_urls=listing,
        id="old",
        deadline=date(2026, 12, 1),
        deadline_kind=DeadlineKind.REAL,
    )
    new = item(
        "New Grant",
        source_urls=listing,
        id="new",
        deadline=date(2027, 3, 1),
        deadline_kind=DeadlineKind.REAL,
    )
    out = run([replace(old, status=Status.DISMISSED)], [new], dismissed={"old"})
    assert [o.id for o in out] == ["new", "old"]
    assert out[0].new is True
    assert out[0].status is Status.ACTIVE
    assert out[1].status is Status.DISMISSED


def test_listing_urls_excluded_from_url_matching() -> None:
    listing = "https://x.example/grants/"
    prev = item("A", source_urls=(listing,), id="a")
    cur = item("B", source_urls=(listing,), id="b")
    assert run([prev], [cur])[0].new is False  # unique URL, no deadlines: matched
    out = carry_over(
        [prev],
        [cur],
        TODAY,
        dismissed=set(),
        unavailable=set(),
        listing_urls=frozenset({"https://x.example/grants"}),
    )
    assert out[0].new is True


def test_url_match_requires_same_deadline_but_id_match_may_cross() -> None:
    url = ("https://x.example/p",)
    prev = item(
        "P",
        source_urls=url,
        id="p",
        deadline=date(2027, 1, 1),
        deadline_kind=DeadlineKind.UNCONFIRMED,
    )
    moved = item(
        "P2",
        source_urls=url,
        id="q",
        deadline=date(2027, 2, 1),
        deadline_kind=DeadlineKind.REAL,
    )
    assert run([prev], [moved])[0].new is True
    same_id = replace(moved, id="p")
    assert run([prev], [same_id])[0].new is False
    same_date = replace(moved, deadline=date(2027, 1, 1))
    assert run([prev], [same_date])[0].new is False
    # a previous placeholder date does not block a URL match
    placeholder = replace(prev, deadline_kind=DeadlineKind.PLACEHOLDER)
    assert run([placeholder], [moved])[0].new is False


def test_vanished_carried_item_new_cleared() -> None:
    prev = replace(item(), new=True)
    out = run([prev], [], unavailable={"src"})
    assert out[0].new is False
    assert out[0] == replace(prev, new=False)


def test_matching_is_one_to_one() -> None:
    prev = replace(item("P", id="p", source_urls=("https://x.example/p",)), first_seen=OLD)
    by_id = item("P", id="p", source_urls=("https://x.example/other",))
    by_url = item("Q", id="q", source_urls=("https://x.example/p",))
    out = run([prev], [by_id, by_url], dismissed={"p"})
    assert out[0].new is False
    assert out[0].first_seen == OLD
    assert out[1].new is True
    assert out[1].first_seen == TODAY
    assert out[1].status is Status.ACTIVE
    # order independence: id match claims first even when the URL item comes first
    out2 = run([prev], [by_url, by_id])
    assert [o.new for o in out2] == [True, False]


def _p_a_b() -> tuple[Opportunity, Opportunity, Opportunity]:
    p = item("P", id="p", source_urls=("https://x.example/k1", "https://x.example/k2"))
    a = item("A", id="a", source_urls=("https://x.example/k1",))
    b = item("B", id="b", source_urls=("https://x.example/k2",))
    return p, a, b


def test_url_matching_is_order_independent() -> None:
    p, a, b = _p_a_b()
    for cur in itertools.permutations([a, b]):
        out = run([p], list(cur), unavailable={"src"})
        assert {o.id: o.new for o in out if o.id in {"a", "b"}} == {"a": True, "b": True}
        assert out[-1].id == "p"  # P vanished, not absorbed


def test_url_matching_mirror_case_matches_none() -> None:
    _p, a, b = _p_a_b()
    # one current item (holding both URLs) is a candidate for two previous items
    pa = replace(a, id="pa")
    pb = replace(b, id="pb")
    cur = item("C", id="c", source_urls=("https://x.example/k1", "https://x.example/k2"))
    for prev in itertools.permutations([pa, pb]):
        out = run(list(prev), [cur], unavailable={"src"})
        assert out[0].new is True
        assert {o.id for o in out[1:]} == {"pa", "pb"}


# ---- professor-first fields (10a) -------------------------------------------------------


def _profile(checked: date) -> LabProfile:
    return LabProfile(
        lab_url="https://lab.example.edu/",
        summary="Studies example systems.",
        own_words="We build example things.",
        own_words_url="https://lab.example.edu/about",
        tags=("examples", "testing"),
        undergrad_quote="Undergraduates are welcome.",
        undergrad_quote_url="https://lab.example.edu/join",
        undergrad_policy="welcomes",
        strict_rule_quote="Must be a junior or above.",
        strict_rule_url="https://lab.example.edu/join",
        checked=checked,
    )


def test_state_round_trips_profile_and_departments(tmp_path: Path) -> None:
    lab = replace(
        item("Azra Example", type=OppType.LAB, origin="directory"),
        departments=("Computer Science", "Statistics"),
        profile=_profile(date(2026, 12, 1)),
    )
    bare = replace(item("Zach Sample", type=OppType.LAB), profile=None)
    path = tmp_path / "state.json"
    save_state(path, [lab, bare])
    raw = json.loads(path.read_text())["items"]
    assert raw[0]["departments"] == ["Computer Science", "Statistics"]
    assert raw[0]["profile"]["checked"] == "2026-12-01"
    assert raw[0]["profile"]["tags"] == ["examples", "testing"]
    assert raw[1]["profile"] is None
    assert load_state(path, today=TODAY, warnings=[]) == [lab, bare]


def test_old_state_without_new_fields_loads(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    old = {"version": 1, "items": [{"type": "lab", "title": "Old Lab", "source_urls": ["u"]}]}
    path.write_text(json.dumps(old))
    warnings: list[str] = []
    (got,) = load_state(path, today=TODAY, warnings=warnings)
    assert got.departments == () and got.profile is None
    assert warnings == []


@pytest.mark.parametrize(
    "profile",
    [
        {"undergrad_policy": "maybe"},
        {"checked": "not a date"},
        {"summary": 5},
        {"lab_url": ["https://lab.example.edu/"]},
        {"tags": "examples"},
        {"tags": ["ok", 7]},
        {"email": 5},
        {"one_liner": 5},
        {"one_liner_key": ["x"]},
        {"one_liner_tried": 3},
        {"checked": 20261201},
        "not an object",
    ],
)
def test_malformed_profile_is_corrupt_state(tmp_path: Path, profile: object) -> None:
    good = state._to_json(replace(item("P", type=OppType.LAB), profile=_profile(TODAY)))
    if isinstance(profile, dict):
        good["profile"].update(profile)
    else:
        good["profile"] = profile
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 1, "items": [good]}))
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


def test_profile_email_round_trips_and_old_profiles_without_email_load(tmp_path: Path) -> None:
    with_email = replace(_profile(TODAY), email="azra.example@example.edu")
    lab = replace(item("Azra Example", type=OppType.LAB), profile=with_email)
    path = tmp_path / "state.json"
    save_state(path, [lab])
    assert load_state(path, today=TODAY, warnings=[]) == [lab]

    raw = json.loads(path.read_text())
    del raw["items"][0]["profile"]["email"]  # a file written before profiles had an email
    path.write_text(json.dumps(raw))
    warnings: list[str] = []
    (got,) = load_state(path, today=TODAY, warnings=warnings)
    assert got.profile is not None and got.profile.email is None
    assert warnings == []


def test_profile_one_liner_round_trips_and_old_profiles_without_it_load(tmp_path: Path) -> None:
    lined = replace(
        _profile(TODAY),
        one_liner="Example things",
        one_liner_key="0123456789abcdef",
        one_liner_model="opus",
        one_liner_tried="haiku",
    )
    lab = replace(item("Azra Example", type=OppType.LAB), profile=lined)
    path = tmp_path / "state.json"
    save_state(path, [lab])
    assert load_state(path, today=TODAY, warnings=[]) == [lab]
    raw = json.loads(path.read_text())
    for key in ("one_liner", "one_liner_key", "one_liner_model", "one_liner_tried"):
        del raw["items"][0]["profile"][key]
    path.write_text(json.dumps(raw))
    (got,) = load_state(path, today=TODAY, warnings=[])
    assert got.profile is not None and got.profile.one_liner is None
    assert got.profile.one_liner_tried is None


# ---- stable identity across re-keys (final review I1) ----------------------------------------


def person(
    key_url: str, *, contact: str | None = None, sources: tuple[str, ...] = ()
) -> Opportunity:
    return make_opportunity(
        type=OppType.LAB,
        title="Azra Example",
        today=TODAY,
        key_url=key_url,
        contact_url=contact,
        source_urls=("https://openalex.org/A1",),
        sources=sources or ("OpenAlex: x",),
    )


def test_a_re_keyed_person_records_the_old_id_as_a_former_id() -> None:
    before = replace(person("https://openalex.org/A1"), first_seen=OLD)
    page = "https://cs.uchicago.edu/people/azra"
    after = person(page, contact=page)  # found a contact page: the id contract re-keys it
    assert after.id != before.id
    (out,) = run([before], [after])
    assert out.id == after.id
    assert out.former_ids == (before.id,)
    assert out.first_seen == OLD
    # the alias survives the next run (an id match) and a further re-key keeps the chain
    (again,) = run([out], [after])
    assert again.former_ids == (before.id,)
    third = person("https://physics.uchicago.edu/people/azra", contact=page)
    (moved,) = run([again], [third])
    assert moved.former_ids == (after.id, before.id)


def test_former_ids_are_capped_and_never_include_the_current_id() -> None:
    old = replace(item(), former_ids=tuple(f"{n:016x}" for n in range(40)))
    cur = replace(item(), id="f" * 16)
    (out,) = run([old], [cur])
    assert len(out.former_ids) == state.MAX_FORMER_IDS
    assert out.former_ids[0] == old.id and cur.id not in out.former_ids
    back = replace(item(), id=old.former_ids[0])  # re-keyed back to an earlier id
    (out2,) = run([out], [back])
    assert back.id not in out2.former_ids and out.id in out2.former_ids


def test_a_merged_copys_old_item_follows_the_program_instead_of_lingering() -> None:
    dated = {"deadline": date(2027, 2, 23), "deadline_kind": DeadlineKind.UNCONFIRMED}
    old_copy = item("TKSQ guessed page", **dated)  # dated: it would be carried as stale
    dismissed_copy = item("Other copy")
    cur = replace(item("TKSQ"), former_ids=(old_copy.id, dismissed_copy.id))
    out = run([old_copy, dismissed_copy], [cur], dismissed={dismissed_copy.id})
    assert [o.id for o in out] == [cur.id]
    assert out[0].status is Status.DISMISSED  # dismissed under a former id: still dismissed
    assert out[0].new is False  # matched through a former id: not a new card


def test_an_absorbed_copy_hands_its_tracking_to_the_program() -> None:
    copy = replace(item("Guessed page copy"), first_seen=OLD)
    cur = replace(item("TKSQ"), former_ids=(copy.id,))
    (out,) = run([copy], [cur])
    assert out.first_seen == OLD and out.new is False  # matched through the former id
    assert out.former_ids == (copy.id,)


def test_a_dismissed_program_never_hides_a_distinct_one() -> None:
    summer = item("Commons Scholars (Summer)")
    year = item("Commons Scholars (Academic Year)")
    out = run([summer, year], [summer, year], dismissed={summer.id})
    assert [o.status for o in out] == [Status.DISMISSED, Status.ACTIVE]


def test_former_ids_round_trip_through_the_state_file(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    save_state(path, [replace(item(), former_ids=("a" * 16, "b" * 16))])
    (loaded,) = load_state(path, today=TODAY, warnings=[])
    assert loaded.former_ids == ("a" * 16, "b" * 16)


def test_former_ids_that_are_not_strings_make_the_state_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item()])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["items"][0]["former_ids"] = "abc"
    path.write_text(json.dumps(data), encoding="utf-8")
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


@pytest.mark.parametrize(
    "bad",
    [
        "x",
        [5],
        [{"deadline": "2027-01-02", "kind": "real", "quote": None, "url": "u"}],
        [{"deadline": "soon", "kind": "real", "quote": None, "url": "u", "source": "s"}],
        [{"deadline": "2027-01-02", "kind": "maybe", "quote": None, "url": "u", "source": "s"}],
        [{"deadline": "2027-01-02", "kind": "real", "quote": 3, "url": "u", "source": "s"}],
        [{"deadline": "2027-01-02", "kind": "real", "quote": None, "url": 1, "source": "s"}],
    ],
)
def test_malformed_deadline_claims_make_the_state_corrupt(tmp_path: Path, bad: object) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item()])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["items"][0]["deadline_claims"] = bad
    path.write_text(json.dumps(data), encoding="utf-8")
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


@pytest.mark.parametrize("bad", ["broken", [["https://a.example"]], [["u", 3]], [5]])
def test_malformed_link_status_makes_the_state_corrupt(tmp_path: Path, bad: object) -> None:
    path = tmp_path / "state.json"
    save_state(path, [item()])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["items"][0]["link_status"] = bad
    path.write_text(json.dumps(data), encoding="utf-8")
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


# ---- stale AI duplicates (re-titled between runs) ---------------------------------------

TULI_DATE = TODAY + timedelta(days=21)


def _slug(title: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", title.lower()))


def _tuli(title: str, **kw: object) -> Opportunity:
    args: dict[str, object] = {
        "origin": "ai",
        "type": OppType.POSITION,
        # one page per title: a shared page would match the copies by URL already
        "source_urls": (f"https://internships.example.org/{_slug(title)}",),
        "deadline": TULI_DATE,
        "deadline_kind": DeadlineKind.REAL,
    }
    args.update(kw)
    return item(title, **args)


def test_retitled_ai_item_is_not_carried_as_a_stale_duplicate() -> None:
    old = _tuli("Harbor Lab Tidal Upper Lagoon Internship (TULI) – Summer 2027")
    cur = _tuli("Tidal Upper Lagoon Internship (TULI) at Harbor Lab – Summer 2027")
    other = item("Other Fellowship")
    out = run([old, other], [cur, other])
    assert [o.id for o in out] == [cur.id, other.id]
    # tracking saved under the old id follows the current copy
    assert old.id in out[0].former_ids
    assert out[0].stale is False


def test_stale_ai_duplicate_with_superset_title_is_dropped() -> None:
    old = _tuli("Tidal Upper Lagoon Internship Summer 2027 at Pier House ($7,000)")
    cur = _tuli("Tidal Upper Lagoon Internship at Pier House")
    out = run([old], [cur])
    assert [o.id for o in out] == [cur.id]


@pytest.mark.parametrize(
    "change",
    [
        {"deadline": TULI_DATE + timedelta(days=1)},  # another date: another cycle
        {"source_urls": ("https://www.anl.gov/tuli",)},  # another site
        {"title": "Science Laboratory Internship Fall"},  # titles not nested
        {"type": OppType.LAB},
    ],
)
def test_stale_ai_item_kept_unless_clearly_the_same(change: dict[str, object]) -> None:
    old = _tuli("Science Laboratory Internship Summer")
    cur = replace(_tuli("Science Laboratory Internship Summer at Pier House"), **change)  # type: ignore[arg-type]
    out = run([old], [cur])
    assert {o.id for o in out} == {old.id, cur.id}


def test_stale_item_kept_when_not_from_ai_or_too_short_or_dismissed() -> None:
    cur = _tuli("Science Laboratory Internship Summer at Pier House")
    parsed = _tuli("Science Laboratory Internship Summer", origin="parser")
    short = _tuli("Internship Fermilab")
    assert len(run([parsed], [cur])) == 2
    assert len(run([short], [cur])) == 2
    old = _tuli("Science Laboratory Internship Summer")
    assert len(run([old], [cur], dismissed={old.id})) == 2


def test_stale_ai_item_kept_when_two_current_items_match() -> None:
    old = _tuli("Science Laboratory Internship")
    a = _tuli("Science Laboratory Internship Summer")
    b = _tuli("Science Laboratory Internship Winter")
    out = run([old], [a, b])
    assert len(out) == 3


# ---- merged duplicates: tracking follows, dismissal never does ----------------------------


def test_a_dismissed_merged_duplicate_never_dismisses_the_person() -> None:
    dup = item("Azra Example (Neurobiology)", type=OppType.LAB)
    person = item("Azra Example", type=OppType.LAB)
    old_person = replace(person, first_seen=OLD)
    cur = replace(person, merged_ids=(dup.id,))
    out = run([old_person, replace(dup, status=Status.DISMISSED)], [cur], dismissed={dup.id})
    assert [o.id for o in out] == [person.id]
    assert out[0].status is not Status.DISMISSED
    assert out[0].first_seen == OLD and out[0].merged_ids == (dup.id,)


def test_merged_ids_are_kept_from_the_matched_previous_item() -> None:
    person = item("Azra Example", type=OppType.LAB)
    out = run([replace(person, merged_ids=("old",))], [replace(person, merged_ids=("new",))])
    assert out[0].merged_ids == ("new", "old")


def test_an_absorbed_copy_hands_over_first_seen_and_clears_new() -> None:
    old = replace(_tuli("Science Laboratory Internship Summer"), first_seen=OLD)
    cur = _tuli("Science Laboratory Internship Summer at Pier House")
    [out] = run([old], [cur])
    assert out.id == cur.id and out.first_seen == OLD and out.new is False


def test_an_absorbed_copy_hands_over_its_deadline_claims() -> None:
    other = DeadlineClaim(
        TULI_DATE + timedelta(days=5), DeadlineKind.REAL, None, "https://anl.gov/tuli", "anl"
    )
    old = _tuli("Science Laboratory Internship Summer")
    mine = DeadlineClaim(TULI_DATE, DeadlineKind.REAL, None, old.source_urls[0], "src")
    old = replace(old, deadline_claims=(mine, other))
    cur = _tuli("Science Laboratory Internship Summer at Pier House")
    [out] = run([old], [cur])
    assert out.deadline == TULI_DATE
    assert {c.deadline for c in out.deadline_claims} == {TULI_DATE, other.deadline}
    # copies that agree add no claims
    [plain] = run([_tuli("Science Laboratory Internship Summer")], [cur])
    assert plain.deadline_claims == ()


@pytest.mark.parametrize("on", ["current", "absorbed"])
def test_an_absorb_keeps_a_program_page_claim_through_a_light_refresh(on: str) -> None:
    # the listing states no date; a program page filled it (one kept claim, as branch A's
    # follow_program_pages leaves it). Folding in an agreeing earlier wording must keep that
    # claim, or the next light refresh of the dateless listing wipes the date (C1).
    old = _tuli("Science Laboratory Internship Summer")
    cur = _tuli("Science Laboratory Internship Summer at Pier House")
    page = DeadlineClaim(TULI_DATE, DeadlineKind.REAL, "Due", "https://fnal.gov/p", PROGRAM_PAGES)
    if on == "current":
        cur = replace(cur, deadline_claims=(page,))
    else:
        old = replace(old, deadline_claims=(page,))
    [out] = run([old], [cur])
    assert out.deadline == TULI_DATE and out.deadline_claims == (page,)
    dateless = replace(cur, deadline=None, deadline_kind=DeadlineKind.NONE, deadline_claims=())
    later = refresh_deadline(out, dateless, TODAY + timedelta(days=3))
    assert (later.deadline, later.deadline_kind) == (TULI_DATE, DeadlineKind.REAL)


def test_malformed_faculty_check_is_corrupt_state(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    raw = {"version": 1, "items": [{"type": "lab", "title": "Azra", "faculty_check": 3}]}
    path.write_text(json.dumps(raw))
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == []
    assert warnings


def test_a_merged_id_that_was_the_persons_only_earlier_record_hands_over_only_first_seen() -> None:
    """A person who had no record of their own last run (the merged id was their only one,
    matched by URL) carries over that record's first_seen, but never its dismissal, and the id
    does not become a former id; a merged duplicate never dismisses the person."""
    url = "https://example.edu/a"
    earlier = replace(
        item("Azra E.", type=OppType.LAB, source_urls=(url,), id="earlier"), first_seen=OLD
    )
    person = item("Azra Example", type=OppType.LAB, source_urls=(url,))
    cur = replace(person, merged_ids=(earlier.id,))
    out = run([replace(earlier, status=Status.DISMISSED)], [cur], dismissed={earlier.id})
    assert [o.id for o in out] == [person.id]
    assert out[0].first_seen == OLD and out[0].new is False
    assert out[0].status is not Status.DISMISSED and out[0].former_ids == ()
    assert out[0].merged_ids == (earlier.id,)


def test_a_merged_duplicate_never_makes_a_re_keyed_persons_own_record_ambiguous() -> None:
    """A person re-keyed this run keeps their own earlier record (and its dismissal) even when
    a merged duplicate of theirs also shares one of their URLs."""
    own_url, dup_url = "https://example.edu/azra", "https://example.org/A1"
    own = replace(
        item("Azra E. Example", type=OppType.LAB, source_urls=(own_url,), id="own"),
        first_seen=OLD,
    )
    dup = replace(
        item("A. Example", type=OppType.LAB, source_urls=(dup_url,), id="dup"), first_seen=OLD
    )
    cur = item(
        "Azra Example", type=OppType.LAB, source_urls=("https://new.example/azra", own_url, dup_url)
    )
    cur = replace(cur, merged_ids=(dup.id,))
    out = run([own, dup], [cur], dismissed={own.id})
    assert [o.id for o in out] == [cur.id]
    assert out[0].new is False and out[0].status is Status.DISMISSED
    assert out[0].former_ids == (own.id,)
