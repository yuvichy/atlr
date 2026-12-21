"""Saved user records that match no item are re-attached to the person they belong to."""

import json
import os
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.models import Opportunity, OppType, canonical_url, make_opportunity
from atelier.orphans import (
    MAX_HISTORY_BYTES,
    find_orphans,
    load_history,
    orphan_notes,
    repair_orphans,
    repair_tracking_orphans,
)
from atelier.pipeline import Paths, _orphan_notes
from atelier.site import build_payload
from atelier.state import MAX_FORMER_IDS

TODAY = date(2026, 12, 21)
WORK = "Deep Learning For Ocean Models"


def person(name: str, *urls: str, **kw: object) -> Opportunity:
    return make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        source_urls=tuple(urls),
        **kw,  # type: ignore[arg-type]
    )


def repair(
    items: list[Opportunity],
    orphans: list[str],
    history: dict[str, dict[str, object]],
    skip: frozenset[str] = frozenset(),
) -> tuple[list[Opportunity], dict[str, str]]:
    return repair_orphans(items, orphans, history, skip, today=TODAY)  # type: ignore[arg-type]


def write_tracking(
    path: Path, records: dict[str, dict[str, object]], manual: list[str] = ()
) -> None:  # type: ignore[assignment]
    path.write_text(
        json.dumps(
            {"version": 2, "items": records, "lenses": [], "manual": [{"id": m} for m in manual]}
        )
    )


def write_history(path: Path, *items: Opportunity) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "items": [_hist(i) for i in items],
            }
        )
    )


def test_find_orphans_skips_known_ids_kits_and_manual_entries(tmp_path: Path) -> None:
    here = person("Azra Example", "https://d.example/azra")
    old = replace(person("Zach Example"), former_ids=("f1",), merged_ids=("m1",))
    t = tmp_path / "tracking.json"
    write_tracking(
        t,
        {
            here.id: {"star": True},
            "f1": {},
            "m1": {},
            "kit:a.md": {},
            "grant:x": {},
            "mine": {},
            "gone": {},
        },
        manual=["mine"],
    )
    assert find_orphans(t, [here, old]) == ["gone"]


def test_find_orphans_without_a_readable_file(tmp_path: Path) -> None:
    assert find_orphans(tmp_path / "none.json", []) == []
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    assert find_orphans(bad, []) == []
    bad.write_text('{"items": []}')
    assert find_orphans(bad, []) == []


def test_load_history_reads_every_state_file_and_skips_bad_ones(tmp_path: Path) -> None:
    a, b = person("Azra Example"), person("Zach Example")
    write_history(tmp_path / "x" / "state.json", a)
    write_history(tmp_path / "state.json.pre-import", b)
    (tmp_path / "state.json.bad").write_text("{")
    (tmp_path / "state.json.shape").write_text('{"items": [1, {"id": 3}]}')
    got = load_history(tmp_path, {a.id, b.id, "other"})
    assert set(got) == {a.id, b.id}
    assert load_history(tmp_path / "missing", {a.id}) == {}
    assert load_history(tmp_path, set()) == {}


def test_repair_matches_by_shared_openalex_url() -> None:
    cur = person("Azra Example", "https://d.example/azra", "https://openalex.org/A1")
    other = person("Zach Example", "https://d.example/ben")
    old = person("A. Example", "https://openalex.org/A1")
    items, fixed = repair([cur, other], [old.id], {old.id: _hist(old)})
    assert fixed == {old.id: cur.id}
    assert items[0].merged_ids == (old.id,) and items[1] == other


def test_repair_matches_by_name_with_a_shared_work_when_the_old_record_had_no_profile() -> None:
    cur = person(
        "Azra Example", "https://d.example/azra", recent_works=("Deep Learning For Ocean Models",)
    )
    old = person(
        "Azra  Example",
        "https://openalex.org/A1",
        recent_works=("deep learning  for ocean models",),
    )
    items, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {old.id: cur.id} and items[0].merged_ids == (old.id,)


def test_shared_fields_are_no_evidence_of_one_person() -> None:
    cur = person("Wenxi Example", "https://openalex.org/A1", fields=("ML", "AI", "Vision"))
    old = person("Wenxi Example", "https://openalex.org/A2", fields=("ml", "ai", "vision"))
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {}


def test_name_alone_never_places_a_person() -> None:
    cur = person("Azra Example", "https://d.example/azra", fields=("optics",))
    old = person("Azra Example", "https://openalex.org/A1", fields=("optics",), recent_works=("A",))
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {}  # one shared field and no shared work is no evidence


def test_an_old_record_with_its_own_directory_profile_is_never_placed_by_name() -> None:
    cur = person("Azra Example", "https://d.example/new", recent_works=(WORK,))
    old = person("Azra Example", "https://d.example/old", recent_works=(WORK,))
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {}


def test_different_directory_profiles_reject_even_a_shared_openalex_url() -> None:
    cur = person("Azra Example", "https://d.example/new", "https://openalex.org/A1")
    old = person("Azra Example", "https://d.example/old", "https://openalex.org/A1")
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {}
    gone = person("Azra Example", "https://openalex.org/A1", recent_works=(WORK,))
    same_url = person("Azra Example", "https://d.example/new", "https://openalex.org/A1")
    different = replace(same_url, contact_url="https://other.example/azra")
    _, fixed = repair([different], [gone.id], {gone.id: _hist(gone)})
    assert fixed == {gone.id: different.id}  # the old record had no profile to disagree with


def test_listing_urls_identify_nobody() -> None:
    listing = "https://d.example/people"
    cur = person("Azra Example", listing, "https://d.example/azra")
    old = person("Azra Example", listing)
    skip = frozenset({f"lab:{canonical_url(listing)}", f"item:{canonical_url(listing)}"})
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)}, skip)
    assert fixed == {}
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {old.id: cur.id}


def test_a_non_labs_contact_url_is_no_identity() -> None:
    cur = make_opportunity(
        type=OppType.FUNDING,
        title="Summer Grant Program",
        today=TODAY,
        contact_url="https://c.example/x",
    )
    old = {"id": "o", "type": "funding", "title": "Other", "contact_url": "https://c.example/x"}
    _, fixed = repair([cur], ["o"], {"o": old})
    assert fixed == {}


def test_repair_leaves_ambiguous_and_unknown_orphans_alone() -> None:
    one = person("Azra Example", "https://d.example/one", fields=("a", "b"))
    two = person("Azra Example", "https://e.example/two", fields=("a", "b"))
    old = person("Azra Example", "https://openalex.org/A1", fields=("a", "b"))
    shared_a = person("Cy One", "https://openalex.org/A9")
    shared_b = person("Di Two", "https://openalex.org/A9")
    old_u = person("Zed Zed", "https://openalex.org/A9")
    nameless = person("Q")
    hist = {old.id: _hist(old), old_u.id: _hist(old_u), nameless.id: _hist(nameless)}
    items, fixed = repair(
        [one, two, shared_a, shared_b], [old.id, old_u.id, "no-history", nameless.id], hist
    )
    assert fixed == {} and all(not i.merged_ids for i in items)


def test_repair_keeps_existing_merged_ids_and_other_types_need_the_same_type() -> None:
    cur = replace(
        person("Azra Example", "https://d.example/azra", recent_works=(WORK,)), merged_ids=("m0",)
    )
    prog = make_opportunity(type=OppType.FUNDING, title="Azra Example", today=TODAY)
    old = person("Azra Example", recent_works=(WORK,))
    items, fixed = repair([prog, cur], [old.id], {old.id: _hist(old)})
    assert fixed == {old.id: cur.id} and items[1].merged_ids == (old.id, "m0")
    assert items[0].merged_ids == ()


def test_a_fix_that_would_be_cut_by_the_cap_is_not_counted() -> None:
    cur = person("Azra Example", "https://d.example/azra", recent_works=(WORK,))
    many = [
        {"id": f"o{n}", "type": "lab", "title": "Azra Example", "recent_works": [WORK]}
        for n in range(20)
    ]
    hist = {r["id"]: r for r in many}
    items, fixed = repair([cur], list(hist), hist)
    assert len(items[0].merged_ids) == MAX_FORMER_IDS
    assert set(fixed) == set(items[0].merged_ids) and len(fixed) == MAX_FORMER_IDS


def test_a_bad_url_in_an_old_file_places_nothing() -> None:
    cur = person("Azra Example", "https://d.example/azra")
    old = {"id": "o", "type": "lab", "title": "Azra Example", "source_urls": ["http://[bad"]}
    _, fixed = repair([cur], ["o"], {"o": old})
    assert fixed == {}


def test_a_program_matches_by_title_with_the_same_deadline_or_organisation() -> None:
    cur = replace(
        make_opportunity(
            type=OppType.FUNDING,
            title="Summer Research Grant",
            today=TODAY,
            deadline=date(2027, 3, 1),
        ),
        organisation="Dept Of Physics",
    )
    base = {"id": "o", "type": "funding", "title": "summer  research grant"}
    for extra, want in [
        ({"deadline": "2027-03-01"}, True),
        ({"organisation": "dept of physics"}, False),  # undated: never onto a dated cycle
        ({"deadline": "2027-04-01", "organisation": "Chem"}, False),
        ({}, False),
        ({"title": "Grant"}, False),
    ]:
        _, fixed = repair([cur], ["o"], {"o": {**base, **extra}})
        assert bool(fixed) is want, extra
    undated = replace(cur, deadline=None)
    for org, want in [("dept of physics", True), ("Chem", False), (None, False)]:
        _, fixed = repair([undated], ["o"], {"o": {**base, "organisation": org}})
        assert bool(fixed) is want, org


def test_load_history_skips_symlinks_deep_files_and_huge_files(tmp_path: Path) -> None:
    a = person("Azra Example")
    write_history(tmp_path / "deep" / "er" / "state.json", a)
    real = tmp_path / "elsewhere.json"
    write_history(real, a)
    (tmp_path / "state.json.link").symlink_to(real)
    (tmp_path / "state.json.dir").mkdir()
    assert load_history(tmp_path, {a.id}) == {}
    big = tmp_path / "state.json.big"
    write_history(big, a)
    with big.open("ab") as f:
        f.truncate(MAX_HISTORY_BYTES + 1)
    assert load_history(tmp_path, {a.id}) == {}
    write_history(tmp_path / "ok" / "state.json", a)
    assert set(load_history(tmp_path, {a.id})) == {a.id}


def test_load_history_prefers_the_newest_file_and_ignores_odd_records(tmp_path: Path) -> None:
    old_file, new_file = tmp_path / "state.json.old", tmp_path / "state.json.new"
    for path, title in ((old_file, "Old Title"), (new_file, "New Title")):
        path.write_text(
            json.dumps({"items": [1, {"id": 5}, {"id": "k", "title": title, "type": "lab"}]})
        )
    os.utime(old_file, (1, 1))
    assert load_history(tmp_path, {"k", "zz"})["k"]["title"] == "New Title"


def test_repair_tracking_orphans_end_to_end(tmp_path: Path) -> None:
    cur = person("Azra Example", "https://d.example/azra", "https://openalex.org/A1")
    old = person("A. Example", "https://openalex.org/A1")
    t = tmp_path / "local" / "tracking.json"
    t.parent.mkdir()
    write_tracking(t, {old.id: {"star": True}, cur.id: {}})
    write_history(t.parent / "backups" / "s" / "state.json", old)
    before = t.read_text()
    warnings: list[str] = []
    listing = frozenset({"https://d.example/people"})
    items = repair_tracking_orphans([cur], t, t.parent / "backups", warnings, listing, today=TODAY)
    assert items[0].merged_ids == (old.id,)
    assert warnings == ["Saved records re-attached to the person they belong to: 1"]
    assert t.read_text() == before  # the tracking file is never written here
    # nothing to repair: the same list comes back, no history read
    assert (
        repair_tracking_orphans(items, t, tmp_path / "no-backups", warnings, today=TODAY) is items
    )


def test_no_orphans_reads_no_history(tmp_path: Path) -> None:
    t = tmp_path / "tracking.json"
    write_tracking(t, {})
    items = [person("Azra Example")]
    assert repair_tracking_orphans(items, t, tmp_path / "b", [], today=TODAY) is items


def test_orphans_with_no_history_change_nothing(tmp_path: Path) -> None:
    t = tmp_path / "tracking.json"
    write_tracking(t, {"zzz": {"level": "replied"}})
    items = [person("Azra Example")]
    warnings: list[str] = []
    assert repair_tracking_orphans(items, t, tmp_path / "b", warnings, today=TODAY) is items
    assert warnings == []


def _hist(item: Opportunity) -> dict[str, object]:
    return {
        "id": item.id,
        "type": item.type.value,
        "title": item.title,
        "source_urls": list(item.source_urls),
        "contact_url": item.contact_url,
        "recent_works": list(item.recent_works),
        "fields": list(item.fields),
        "deadline": item.deadline.isoformat() if item.deadline else None,
        "organisation": item.organisation,
    }


def test_a_program_url_shared_by_two_items_places_nothing() -> None:
    url = "https://p.example/grant"
    one = make_opportunity(type=OppType.FUNDING, title="Grant One", today=TODAY, source_urls=(url,))
    two = make_opportunity(type=OppType.FUNDING, title="Grant Two", today=TODAY, source_urls=(url,))
    old = {"id": "o", "type": "funding", "title": "Old", "source_urls": [url]}
    _, fixed = repair([one, two], ["o"], {"o": old})
    assert fixed == {}


def test_a_state_file_that_vanishes_while_listing_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_history(tmp_path / "state.json", person("Azra Example"))

    def boom(self: Path) -> os.stat_result:
        raise FileNotFoundError(str(self))

    monkeypatch.setattr(Path, "lstat", boom)
    assert load_history(tmp_path, {"x"}) == {}


def _event(title: str, when: date, *urls: str, org: str | None = None) -> Opportunity:
    made = make_opportunity(
        type=OppType.EVENT, title=title, today=TODAY, deadline=when, source_urls=urls
    )
    return replace(made, organisation=org)


def test_a_past_talk_never_joins_the_next_talk_in_its_series() -> None:
    series = "https://d.example/seminar"
    nxt = _event("Physics Colloquium", date(2027, 1, 8), series, org="Dept Of Physics")
    past = _event("Physics Colloquium", date(2026, 12, 4), series, org="Dept Of Physics")
    _, fixed = repair([nxt], [past.id], {past.id: _hist(past)})
    assert fixed == {}  # same series URL, different date
    moved = _event(
        "Physics Colloquium", date(2026, 12, 4), "https://x.example/a", org="Dept Of Physics"
    )
    _, fixed = repair([nxt], [moved.id], {moved.id: _hist(moved)})
    assert fixed == {}  # same title and organisation, different date


def test_an_event_with_no_date_of_its_own_is_never_placed() -> None:
    series = "https://d.example/seminar"
    nxt = _event("Physics Colloquium", date(2027, 1, 8), series)
    old = {"id": "o", "type": "event", "title": "Physics Colloquium", "source_urls": [series]}
    _, fixed = repair([nxt], ["o"], {"o": old})
    assert fixed == {}


def test_an_event_on_the_same_date_is_placed() -> None:
    nxt = _event("Physics Colloquium", date(2027, 1, 8), "https://d.example/talk")
    old = {
        "id": "o",
        "type": "event",
        "title": "Physics Colloquium",
        "deadline": "2027-01-08",
        "source_urls": ["https://d.example/talk"],
    }
    _, fixed = repair([nxt], ["o"], {"o": old})
    assert fixed == {"o": nxt.id}


def test_last_years_funding_cycle_never_joins_this_years() -> None:
    url = "https://f.example/grant"
    new = replace(
        make_opportunity(
            type=OppType.FUNDING,
            title="Summer Research Grant",
            today=TODAY,
            deadline=date(2027, 2, 1),
            source_urls=(url,),
        ),
        organisation="Dept Of Physics",
    )
    old = {
        "id": "o",
        "type": "funding",
        "title": "Summer Research Grant",
        "organisation": "Dept Of Physics",
        "deadline": "2026-02-01",
        "source_urls": [url],
    }
    _, fixed = repair([new], ["o"], {"o": old})
    assert fixed == {}
    _, fixed = repair([new], ["o"], {"o": {**old, "source_urls": []}})
    assert fixed == {}


def test_a_record_whose_deadline_has_passed_is_never_placed() -> None:
    url = "https://f.example/grant"
    cur = make_opportunity(
        type=OppType.FUNDING,
        title="Summer Research Grant",
        today=TODAY,
        deadline=date(2026, 12, 1),
        source_urls=(url,),
    )
    old = {
        "id": "o",
        "type": "funding",
        "title": "x",
        "deadline": "2026-12-01",
        "source_urls": [url],
    }
    _, fixed = repair([cur], ["o"], {"o": old})
    assert fixed == {}
    for bad in ("not a date", 5):
        _, fixed = repair([cur], ["o"], {"o": {**old, "deadline": bad}})
        assert fixed == {}  # a date that cannot be read is no proof of the same cycle


def test_a_shared_lab_site_is_no_shared_profile() -> None:
    lab = "https://pilab.example.edu"
    pi = replace(person("Azra Example", "https://chem.example.edu/azra-pi"), contact_url=lab)
    gone = replace(person("Bo Example", "https://chem.example.edu/bo-postdoc"), contact_url=lab)
    _, fixed = repair([pi], [gone.id], {gone.id: _hist(gone)})
    assert fixed == {}
    no_profile = replace(person("Bo Example", "https://openalex.org/A7"), contact_url=lab)
    _, fixed = repair([pi], [no_profile.id], {no_profile.id: _hist(no_profile)})
    assert fixed == {}  # a contact URL alone never places a person


def test_a_profile_the_candidate_lacks_is_a_clash() -> None:
    cur = person("Azra Example", "https://d.example/azra", "https://openalex.org/A1")
    old = person(
        "Azra Example",
        "https://d.example/azra",
        "https://d.example/other",
        "https://openalex.org/A1",
    )
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {}
    sub = person("Azra Example", "https://d.example/azra")
    _, fixed = repair([cur], [sub.id], {sub.id: _hist(sub)})
    assert fixed == {sub.id: cur.id}  # every profile of the old record is on the candidate


def test_find_orphans_ignores_odd_shapes(tmp_path: Path) -> None:
    t = tmp_path / "tracking.json"
    t.write_text(json.dumps({"items": [1, 2]}))
    assert find_orphans(t, []) == []
    t.write_text(
        json.dumps({"items": {"a": {}, "kit:b": {}}, "manual": [1, {"id": 2}, {"id": "a"}]})
    )
    assert find_orphans(t, []) == []
    t.write_text(json.dumps({"items": {"a": {}}, "manual": "x"}))
    assert find_orphans(t, []) == ["a"]


def test_load_history_skips_a_symlinked_directory(tmp_path: Path) -> None:
    a = person("Azra Example")
    elsewhere = tmp_path / "elsewhere"
    write_history(elsewhere / "state.json", a)
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "x").symlink_to(elsewhere)
    assert load_history(backups, {a.id}) == {}


def test_read_state_refuses_what_is_not_a_regular_file(tmp_path: Path) -> None:
    from atelier.orphans import _read_state

    with pytest.raises(OSError):
        _read_state(tmp_path)  # a directory put where a file was
    real = tmp_path / "real.json"
    real.write_text("{}")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    with pytest.raises(OSError):
        _read_state(link)  # a symlink swapped in after the listing
    assert _read_state(real) == "{}"


def test_a_shared_lab_or_department_page_never_places_a_different_person() -> None:
    dept = "https://physics.example.edu/research/biophysics"
    azra = person("Azra Pi", dept, "https://physics.example.edu/people/azra")
    old = person("Calla Smith Lab", dept)
    _, fixed = repair([azra], [old.id], {old.id: _hist(old)})
    assert fixed == {}
    lab = "https://pilab.example.edu/"
    pi = person("Azra Pi", "https://chem.example.edu/azra-pi", lab)
    postdoc = person("Bo Postdoc", lab)
    _, fixed = repair([pi], [postdoc.id], {postdoc.id: _hist(postdoc)})
    assert fixed == {}
    same = person("Azra Pi", lab)
    _, fixed = repair([pi], [same.id], {same.id: _hist(same)})
    assert fixed == {same.id: pi.id}  # the same name on the shared page


def test_different_openalex_authors_are_different_people() -> None:
    cur = person("Wenxi Tamsett", "https://openalex.org/A1", recent_works=(WORK,))
    old = person("Wenxi Tamsett", "https://openalex.org/A2", recent_works=(WORK,))
    _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {}
    page = "https://d.example/wenxi"
    cur2 = person("Wenxi Tamsett", page, "https://openalex.org/A1")
    old2 = person("Wenxi Tamsett", page, "https://openalex.org/A2")
    _, fixed = repair([cur2], [old2.id], {old2.id: _hist(old2)})
    assert fixed == {}


def test_a_short_or_generic_work_title_is_no_evidence() -> None:
    for work in ("Editorial", "Correction", "Erratum", "Preface", "Two Words"):
        cur = person("Wenxi Tamsett", "https://d.example/wenxi", recent_works=(work,))
        old = person("Wenxi Tamsett", "https://openalex.org/A2", recent_works=(work,))
        _, fixed = repair([cur], [old.id], {old.id: _hist(old)})
        assert fixed == {}, work


def test_an_undated_record_never_joins_a_dated_cycle() -> None:
    url = "https://f.example/grant"
    new = make_opportunity(
        type=OppType.FUNDING,
        title="Summer Research Grant",
        today=TODAY,
        deadline=date(2027, 2, 1),
        source_urls=(url,),
    )
    old = {"id": "o", "type": "funding", "title": "Summer Research Grant", "source_urls": [url]}
    _, fixed = repair([new], ["o"], {"o": old})
    assert fixed == {}
    undated = replace(new, deadline=None)
    _, fixed = repair([undated], ["o"], {"o": old})
    assert fixed == {"o": undated.id}


def test_a_series_url_never_joins_two_talks_on_one_date() -> None:
    series = "https://d.example/colloquium"
    when = date(2027, 1, 8)
    cur = _event("Physics Colloquium", when, series)
    old = {
        "id": "o",
        "type": "event",
        "title": "Talk A",
        "deadline": when.isoformat(),
        "source_urls": [series],
    }
    _, fixed = repair([cur], ["o"], {"o": old})
    assert fixed == {}


def test_a_program_url_also_on_another_current_item_identifies_nothing() -> None:
    url = "https://p.example/grants"
    when = date(2027, 3, 1)
    one = make_opportunity(
        type=OppType.FUNDING, title="Grant One", today=TODAY, deadline=when, source_urls=(url,)
    )
    other = make_opportunity(
        type=OppType.FUNDING,
        title="Grant Two",
        today=TODAY,
        deadline=date(2027, 4, 1),
        source_urls=(url,),
    )
    old = {
        "id": "o",
        "type": "funding",
        "title": "Grant One",
        "deadline": "2027-03-01",
        "source_urls": [url],
    }
    _, fixed = repair([one, other], ["o"], {"o": old})
    assert fixed == {}
    _, fixed = repair([one], ["o"], {"o": old})
    assert fixed == {"o": one.id}


def test_an_item_at_the_cap_keeps_its_merged_ids() -> None:
    full = tuple(f"m{n}" for n in range(MAX_FORMER_IDS))
    cur = replace(
        person("Azra Example", "https://d.example/azra", recent_works=(WORK,)), merged_ids=full
    )
    old = person("Azra Example", recent_works=(WORK,))
    items, fixed = repair([cur], [old.id], {old.id: _hist(old)})
    assert fixed == {} and items[0].merged_ids == full
    room = replace(cur, merged_ids=full[1:])
    hist = {
        f"o{n}": {"id": f"o{n}", "type": "lab", "title": "Azra Example", "recent_works": [WORK]}
        for n in range(3)
    }
    items, fixed = repair([room], list(hist), hist)
    assert items[0].merged_ids == ("o0", *full[1:]) and fixed == {"o0": room.id}


def test_a_shared_program_page_never_places_a_differently_titled_program() -> None:
    """One page often carries several programs: with no date to tell them apart, a vanished
    program must not land on the one other program left on its page."""
    url = "https://p.example/internships"
    for when in (None, date(2027, 3, 1)):
        left = make_opportunity(
            type=OppType.POSITION,
            title="Example Summer Internship",
            today=TODAY,
            deadline=when,
            source_urls=(url,),
        )
        old = {
            "id": "o",
            "type": "position",
            "title": "Example Prize",
            "deadline": when.isoformat() if when else None,
            "source_urls": [url],
        }
        _, fixed = repair([left], ["o"], {"o": old})
        assert fixed == {}, when
        _, fixed = repair([left], ["o"], {"o": {**old, "title": "example  summer internship"}})
        assert fixed == {"o": left.id}, when


# ---- what the Status page can say about an orphan (P11, DESIGN.md 43) ---------------------------


def _notes_world(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    local = tmp_path / "local"
    local.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    return local / "tracking.json", local / "backups", data / "profiles.json", data / "dedupe.json"


def test_orphan_notes_name_the_record_and_offer_a_move_only_with_evidence(tmp_path: Path) -> None:
    t, backups, profiles, dedupe = _notes_world(tmp_path)
    halloway_now = person("Corin Halloway", "https://d.example/halloway")
    halloway_old = person("Corin A. Halloway", "https://old.example/cah")
    twin_old = person("Pat Lee", "https://old.example/pat")
    folded_old = person("Tam Orrell", "https://old.example/tam")
    tamsin_now = person("Tamsin Orrell", "https://d.example/tam")
    pats = [person("Pat Lee", "https://d.example/p1"), person("Pat Lee", "https://d.example/p2")]
    write_tracking(
        t,
        {
            halloway_old.id: {"star": True},
            twin_old.id: {"star": True},
            folded_old.id: {"level": "replied"},
            "nohistory000000a": {"level": "interested"},
        },
    )
    write_history(backups / "s" / "state.json", halloway_old, twin_old, folded_old)
    profiles.write_text(
        json.dumps(
            {
                "version": 1,
                "profiles": {
                    halloway_old.id: {
                        "one_liner": "How tide pools recover after storms",
                        "one_liner_key": "k1",
                    },
                    twin_old.id: {"one_liner": "unchecked line", "one_liner_key": None},
                },
            }
        )
    )
    dedupe.write_text(
        json.dumps(
            {
                "version": 1,
                "merged": [
                    "odd",
                    {"ids": [folded_old.id], "survivor": None},
                    {"ids": [tamsin_now.id, folded_old.id], "survivor": tamsin_now.id},
                ],
                "ambiguous": [],
            }
        )
    )
    items = [halloway_now, tamsin_now, *pats]
    notes = orphan_notes(t, items, backups, profiles, dedupe)
    assert notes[halloway_old.id] == {
        "name": "Corin A. Halloway",
        "kind": "person",
        "one_liner": "How tide pools recover after storms",
        "move_to": halloway_now.id,
        # the two names differ on screen ("Corin A. Halloway", "Corin Halloway"), so the evidence
        # says how they match, never a bare "same name"
        "evidence": "same name without the middle initial",
    }
    # two current people share the name: no move is offered; an unchecked one-liner is not used
    assert notes[twin_old.id]["move_to"] is None and notes[twin_old.id]["one_liner"] == ""
    assert notes[folded_old.id]["move_to"] == tamsin_now.id
    assert notes[folded_old.id]["evidence"] == "merged"
    # no history: nothing to say but the id is still listed, with no move
    assert notes["nohistory000000a"] == {
        "name": "",
        "kind": "",
        "one_liner": "",
        "move_to": None,
        "evidence": "",
    }


def test_orphan_notes_say_how_the_names_match(tmp_path: Path) -> None:
    t, backups, profiles, dedupe = _notes_world(tmp_path)
    cases = [
        ("Wystan Example", "Wystan Example", "same name"),
        ("Corin A. Halloway", "Corin Halloway", "same name without the middle initial"),
        ("Corin Halloway", "Corin A. Halloway", "same name with a middle initial"),
        ("Corin A. B. Halloway", "Corin Halloway", "same name without the middle initials"),
        ("Dr. Rosa Díaz", "Rosa Diaz", "same name, written differently"),
        # two different middle initials are two people: no move
        ("Corin B. Halloway", "Corin A. Halloway", None),
    ]
    for n, (was, now_name, evidence) in enumerate(cases):
        old = person(was, f"https://old.example/{n}")
        now = person(now_name, f"https://d.example/{n}")
        write_tracking(t, {old.id: {"star": True}})
        write_history(backups / f"s{n}" / "state.json", old)
        note = orphan_notes(t, [now], backups, profiles, dedupe)[old.id]
        if evidence is None:
            assert note["move_to"] is None and note["evidence"] == "", (was, now_name)
        else:
            assert note["move_to"] == now.id and note["evidence"] == evidence, (was, now_name)


def test_orphan_notes_never_move_by_a_why_text_or_onto_a_program(tmp_path: Path) -> None:
    t, backups, profiles, dedupe = _notes_world(tmp_path)
    old = person("Corin A. Halloway")
    talk = make_opportunity(
        type=OppType.EVENT, title="Corin Halloway", today=TODAY, source_urls=("https://e.example",)
    )
    write_tracking(t, {old.id: {"star": True}})
    write_history(backups / "s" / "state.json", old)
    notes = orphan_notes(t, [talk], backups, profiles, dedupe)
    assert notes[old.id]["move_to"] is None  # an event of the same name is not the person
    assert notes[old.id]["name"] == "Corin A. Halloway"


def test_orphan_notes_without_orphans_or_readable_files(tmp_path: Path) -> None:
    t, backups, profiles, dedupe = _notes_world(tmp_path)
    write_tracking(t, {})
    assert orphan_notes(t, [person("Wystan Example")], backups, profiles, dedupe) == {}
    write_tracking(t, {"gone00000000000a": {"star": True}})
    profiles.write_text("{not json")
    dedupe.write_text(json.dumps({"merged": "odd"}))
    assert orphan_notes(t, [], backups, profiles, dedupe)["gone00000000000a"]["name"] == ""


def test_the_pipeline_reads_orphan_notes_from_its_own_files(tmp_path: Path) -> None:
    paths = Paths.under(tmp_path)
    paths.tracking.parent.mkdir(parents=True)
    old = person("Corin A. Halloway")
    now = person("Corin Halloway")
    write_tracking(paths.tracking, {old.id: {"star": True}})
    write_history(paths.tracking.with_name("backups") / "s" / "state.json", old)
    notes = _orphan_notes(paths, [now])
    assert notes[old.id]["move_to"] == now.id
    at = datetime(2026, 12, 21)

    def payload(orphans: dict[str, dict[str, object]]) -> Any:
        return build_payload(
            [now], coverage=[], failed=[], needs_check=[], warnings=[], now=at, orphans=orphans
        )

    assert payload(notes)["orphans"] == notes
    assert "orphans" not in payload({})
