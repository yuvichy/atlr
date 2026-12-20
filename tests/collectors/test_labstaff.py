import json
import zlib
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from atelier.collectors import labstaff
from atelier.collectors.labstaff import (
    ARGONNE,
    FERMILAB,
    JOINT_DEPARTMENT,
    STAFF_LABS,
    StaffLab,
    collect_lab_staff,
    is_lab_staff,
    merge_lab_staff,
    staff_source,
)
from atelier.collectors.openalex import UCHICAGO_INSTITUTION_IDS, make_client
from atelier.models import OppType, make_opportunity

FIXTURE = Path(__file__).parent.parent / "fixtures" / "openalex_argonne_works.json"
TODAY = date(2026, 12, 19)
UCHICAGO = UCHICAGO_INSTITUTION_IDS[0]
ANL = ARGONNE.institution_id
FNAL = FERMILAB.institution_id


def fixture_page() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text())
    return data


def aid(name: str) -> str:
    return f"https://openalex.org/A{zlib.crc32(name.encode())}"


def work(
    wid: str,
    title: str,
    day: str,
    authors: list[tuple[str, tuple[str, ...]]],
    *,
    team: int | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    """The named authors first (the first one is first author, the last one is last author),
    padded with outside authors up to ``team`` people."""
    people = [*authors]
    if team is not None:
        people[1:1] = [(f"Pad {n}", ("I999",)) for n in range(team - len(authors))]
    last = len(people) - 1
    return {
        "id": f"https://openalex.org/{wid}",
        "display_name": title,
        "publication_date": day,
        "is_authors_truncated": truncated,
        "authorships": [
            {
                "author_position": "first" if n == 0 else "last" if n == last else "middle",
                "author": {"id": aid(name), "display_name": name},
                "institutions": [{"id": f"https://openalex.org/{i}"} for i in insts],
            }
            for n, (name, insts) in enumerate(people)
        ],
    }


def page(*works: dict[str, Any], cursor: str | None = None) -> dict[str, Any]:
    return {"meta": {"next_cursor": cursor}, "results": list(works)}


def record(name: str, years: int = 0, *, last: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "id": aid(name),
        "counts_by_year": [{"year": 2026 - n, "works_count": 3} for n in range(years)],
        "last_known_institutions": [{"id": f"https://openalex.org/{i}"} for i in last],
    }


def run(
    handler: Any,
    labs: tuple[StaffLab, ...] = (ARGONNE,),
    topics: tuple[str, ...] = ("quantum computing",),
    authors: list[Any] | httpx.Response | None = None,
    **kw: Any,
) -> tuple[list[Any], list[str], list[str]]:
    def wrapped(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/authors":
            if isinstance(authors, httpx.Response):
                return authors
            return httpx.Response(200, json={"results": authors or []})
        return handler(request)  # type: ignore[no-any-return]

    warnings: list[str] = []
    failed: list[str] = []
    people = collect_lab_staff(
        make_client(transport=httpx.MockTransport(wrapped)),
        labs,
        topics,
        TODAY,
        warnings=warnings,
        failed=failed,
        **kw,
    )
    return people, warnings, failed


def serve(*works: dict[str, Any]) -> Any:
    return lambda request: httpx.Response(200, json=page(*works))


def titles(people: list[Any]) -> list[str]:
    return [p.title for p in people]


def test_institution_ids_were_resolved_from_openalex() -> None:
    assert (ARGONNE.institution_id, ARGONNE.label) == ("I1282105669", "Argonne")
    assert (FERMILAB.institution_id, FERMILAB.label) == ("I1314696892", "Fermilab")
    assert STAFF_LABS == (ARGONNE, FERMILAB)
    assert labstaff.DEFAULT_CAP == 150 and labstaff.DEFAULT_MIN_WORKS == 2


def test_recorded_fixture_maps_lab_authors_only_and_marks_the_uchicago_joint_one() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=fixture_page())

    joint: set[str] = set()
    people, warnings, failed = run(handler, min_works=1, joint=joint)
    # UChicago-joint people first, then more last-author works, then the later latest work.
    assert titles(people) == [
        "Tovah Placeholder",
        "Halloran Specimen",
        "Marisol Dummy",
        "Corin Mockett",
    ]  # "Quenby Testcase" is at another institution; the rest are not Argonne authors
    assert warnings == [] and failed == []
    placeholder = people[0]
    assert placeholder.type is OppType.LAB and placeholder.origin == "openalex"
    assert placeholder.departments == ("Argonne", JOINT_DEPARTMENT)
    assert placeholder.sources == (staff_source(ARGONNE),) and is_lab_staff(placeholder)
    assert placeholder.fields == ("quantum computing",)
    assert placeholder.source_urls[0].startswith("https://openalex.org/A")
    assert joint == {placeholder.source_urls[0]}
    specimen = people[1]
    assert specimen.departments == ("Argonne",)
    assert sorted(specimen.recent_works) == ["Example study 201", "Example study 206"]
    # a middle author on an 11-person team does not qualify; an unlabelled position on a
    # two-person team counts as middle and does
    assert people[3].recent_works == ("Example study 217",)
    request = seen[0]
    flt = request.url.params["filter"]
    assert f"authorships.institutions.id:{ANL}" in flt
    assert 'title_and_abstract.search:"quantum computing"' in flt
    assert "from_publication_date:2023-12-19" in flt
    assert "is_authors_truncated" in request.url.params["select"]
    assert request.headers["user-agent"] == "research-atelier/0.1"
    assert "mailto" not in str(request.url)


def test_collaboration_papers_are_ignored_for_counts_and_topics() -> None:
    lab = (ANL,)
    big = work("W1", "Big", "2026-01-01", [("Ailsa Leung", lab), ("Zed Last", lab)], team=31)
    huge = work(
        "W2",
        "Huge",
        "2026-01-02",
        [("Ailsa Leung", lab), ("Zed Last", lab)],
        team=100,
        truncated=True,
    )
    flagged = work(
        "W3",
        "Flagged",
        "2026-01-03",
        [("Ailsa Leung", lab), ("Zed Last", lab)],
        team=5,
        truncated=True,
    )
    small = work("W4", "Small", "2026-01-04", [("Ailsa Leung", lab), ("Zed Last", lab)], team=30)

    def handler(request: httpx.Request) -> httpx.Response:
        topic = request.url.params["filter"]
        works = [big, huge, flagged] if "dark matter" in topic else [small]
        return httpx.Response(200, json=page(*works))

    people, _, _ = run(handler, topics=("quantum computing", "dark matter"), min_works=1)
    assert sorted(titles(people)) == ["Ailsa Leung", "Zed Last"]
    assert people[0].fields == ("quantum computing",)  # the topic only came from collaborations
    assert people[0].recent_works == ("Small",)
    none, _, _ = run(serve(big, huge, flagged, small), min_works=2)
    assert none == []  # one small-team work is below the minimum


def test_qualifying_roles() -> None:
    lab = (ANL,)
    mid_big = work(
        "W1",
        "Mid 25",
        "2026-01-01",
        [("Fi Rst", ("I9",)), ("Mid Dle", lab), ("La St", ("I9",))],
        team=25,
    )
    first_big = work(
        "W2", "First 25", "2026-01-02", [("Mid Dle", lab), ("Pi Boss", ("I9",))], team=25
    )
    mid_small = work(
        "W3",
        "Mid 10",
        "2026-01-03",
        [("Fi Rst", ("I9",)), ("Mid Dle", lab), ("La St", ("I9",))],
        team=10,
    )
    mid_11 = work(
        "W4",
        "Mid 11",
        "2026-01-04",
        [("Fi Rst", ("I9",)), ("Mid Dle", lab), ("La St", ("I9",))],
        team=11,
    )
    solo = work("W5", "Solo", "2026-01-05", [("Mid Dle", lab)])
    people, _, _ = run(serve(mid_big, first_big, mid_small, mid_11, solo))
    # Mid Dle: W1 middle on 25 (no), W2 first on 25 (yes), W3 middle on 10 (yes), W4 no, W5 solo (yes)
    assert titles(people) == ["Mid Dle"]
    assert people[0].recent_works == ("Solo", "Mid 10", "First 25")


def test_ranking_joint_first_then_pi_like_then_last_author_then_works() -> None:
    lab = (ANL,)
    junior = ("Jun Ior", ("I9",))

    def led(wid: str, lead: str, *, last: bool, extra: tuple[str, ...] = ()) -> dict[str, Any]:
        pair = [junior, (lead, lab + extra)]
        return work(wid, f"paper {wid}", "2026-03-01", pair if last else pair[::-1])

    ws = [
        led("W1", "Joint Prof", last=True, extra=(UCHICAGO,)),
        led("W2", "Joint Prof", last=True),
        led("W3", "Pi Senior", last=True),
        led("W4", "Pi Senior", last=True),
        *[led(f"W{n}", "Short Lead", last=True) for n in range(5, 9)],
        *[led(f"W{n}", "Lone Wolf", last=False) for n in range(9, 12)],
    ]
    authors = [
        record("Pi Senior", 8),
        record("Joint Prof", 2),
        record("Short Lead", 3),
        record("Lone Wolf", 9),
    ]
    evidence: dict[str, str] = {}
    people, _, _ = run(serve(*ws), authors=authors, evidence=evidence)
    assert titles(people) == ["Joint Prof", "Pi Senior", "Short Lead", "Lone Wolf"]
    assert people[0].departments == ("Argonne", JOINT_DEPARTMENT)
    assert "UChicago joint affiliation" in evidence[people[0].source_urls[0]]
    pi_line = evidence[people[1].source_urls[0]]
    assert "2 qualifying small-team works (2 as last author, 0 as first)" in pi_line
    assert "8 active publication years" in pi_line and "PI-like" in pi_line
    # A long record without a last-author work is not PI-like; a lone first author counts as
    # first only on a team of two or more.
    assert "PI-like" not in evidence[people[3].source_urls[0]]
    assert "3 as first" in evidence[people[3].source_urls[0]]


def test_last_known_uchicago_institution_counts_as_joint_and_lookup_failure_is_survivable() -> None:
    lab = (ANL,)
    ws = [
        work("W1", "t1", "2026-01-01", [("Ailsa Leung", lab), ("Bo Chan", lab)]),
        work("W2", "t2", "2026-01-02", [("Ailsa Leung", lab), ("Bo Chan", lab)]),
    ]
    people, _, _ = run(serve(*ws), authors=[record("Bo Chan", 6, last=(UCHICAGO,))])
    assert titles(people) == ["Bo Chan", "Ailsa Leung"]
    assert JOINT_DEPARTMENT in people[0].departments
    people, warnings, _ = run(serve(*ws), authors=httpx.Response(500))
    assert sorted(titles(people)) == ["Ailsa Leung", "Bo Chan"]  # no joint, no record: by name
    assert any("lab staff records" in w for w in warnings)
    people, _, _ = run(
        serve(*ws),
        authors=[
            {
                "id": aid("Ailsa Leung"),
                "counts_by_year": "x",
                "last_known_institutions": ["x", {"id": None}],
            }
        ],
    )
    assert len(people) == 2


def test_cap_and_old_or_future_years_do_not_count() -> None:
    lab = (ANL,)
    ws = [
        work(f"W{n}", f"t{n}", f"2026-01-{n:02d}", [(f"P{n // 2}", lab), ("Q", lab)])
        for n in range(1, 7)
    ]
    capped, _, _ = run(serve(*ws), cap=1)
    assert len(capped) == 1
    odd = {
        "id": aid("Q"),
        "counts_by_year": [
            {"year": 2999, "works_count": 5},
            {"year": 2020, "works_count": 0},
            {"year": 2021, "works_count": 1},
            {"year": "x", "works_count": 1},
            "bad",
        ],
    }
    ev: dict[str, str] = {}
    run(serve(*ws), authors=[odd], evidence=ev)
    assert "1 active publication years" in ev[aid("Q")]


def test_topics_union_and_work_dedupe() -> None:
    inst = (ANL,)
    one = work("W1", "A", "2026-01-01", [("Ailsa Leung", inst), ("Bo Chan", inst)])
    two = work("W2", "B", "2026-02-01", [("Ailsa Leung", inst), ("Bo Chan", inst)])

    def handler(request: httpx.Request) -> httpx.Response:
        topic = request.url.params["filter"]
        return httpx.Response(200, json=page(one if "quantum" in topic else two, one))

    people, _, _ = run(handler, topics=("quantum computing", "machine learning"))
    assert sorted(titles(people)) == ["Ailsa Leung", "Bo Chan"]
    assert people[0].fields == ("quantum computing", "machine learning")
    assert people[0].recent_works == ("B", "A")


def test_two_labs_share_one_person() -> None:
    both = work("W1", "A", "2026-01-01", [("Pat Roe", (ANL, FNAL)), ("Sy Qo", (FNAL,))])
    more = work("W2", "B", "2026-02-01", [("Pat Roe", (FNAL,)), ("Sy Qo", (ANL,))])
    people, _, _ = run(serve(both, more), labs=STAFF_LABS)
    by = {p.title: p for p in people}
    assert by["Pat Roe"].departments == ("Argonne", "Fermilab")
    assert by["Pat Roe"].sources == (staff_source(ARGONNE), staff_source(FERMILAB))


def test_paging_follows_cursor_and_truncation_warns() -> None:
    inst = (ANL,)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["cursor"])
        w = work(f"W{len(calls)}", "t", "2026-01-01", [("Ailsa Leung", inst), ("Bo Chan", inst)])
        return httpx.Response(200, json=page(w, cursor="next"))

    people, warnings, _ = run(handler, max_pages=2)
    assert calls == ["*", "next"]
    assert sorted(titles(people)) == ["Ailsa Leung", "Bo Chan"]
    assert any("truncated" in w for w in warnings)


def test_bad_records_are_skipped() -> None:
    lab = (ANL,)
    good = work("W1", "A", "2026-01-01", [("Ailsa Leung", lab), ("Bo Chan", lab)])
    good2 = work("W2", "B", "2026-01-02", [("Ailsa Leung", lab), ("Bo Chan", lab)])
    odd: list[Any] = [
        "not an object",
        {"id": "https://openalex.org/W9", "display_name": "x", "authorships": "bad"},
        {
            "id": "https://openalex.org/W8",
            "display_name": "y",
            "authorships": [
                "bad",
                {
                    "author": {"id": None, "display_name": "No Id"},
                    "institutions": [{"id": "https://openalex.org/" + ANL}],
                },
                {
                    "author": {"id": "https://openalex.org/A1", "display_name": "Bad Insts"},
                    "institutions": "x",
                },
                {
                    "author": {"id": "https://openalex.org/A2", "display_name": "Odd Inst"},
                    "institutions": ["x", {"id": 3}],
                },
            ],
        },
    ]
    body = {"meta": {"next_cursor": None}, "results": [*odd, good, good2]}
    people, warnings, _ = run(lambda r: httpx.Response(200, json=body))
    assert sorted(titles(people)) == ["Ailsa Leung", "Bo Chan"]
    assert any("skipped" in w for w in warnings)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=[1]),
        httpx.Response(200, json={"meta": {}, "results": "x"}),
    ],
)
def test_failed_lab_is_reported(response: httpx.Response) -> None:
    people, warnings, failed = run(lambda r: response)
    assert people == []
    assert failed == [staff_source(ARGONNE)]
    assert any("Argonne" in w for w in warnings)


def test_transport_error_is_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    _, warnings, failed = run(handler)
    assert failed == [staff_source(ARGONNE)]
    assert any("boom" in w for w in warnings)


def test_rate_limit_skips_the_rest_but_keeps_earlier_people() -> None:
    inst = (ANL,)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["filter"])
        if len(calls) == 1:
            ws = [
                work("W1", "A", "2026-01-01", [("Ailsa Leung", inst), ("Bo Chan", inst)]),
                work("W2", "B", "2026-01-02", [("Ailsa Leung", inst), ("Bo Chan", inst)]),
            ]
            return httpx.Response(200, json=page(*ws))
        return httpx.Response(429)

    people, warnings, failed = run(
        handler, labs=STAFF_LABS, topics=("quantum computing", "machine learning")
    )
    assert sorted(titles(people)) == ["Ailsa Leung", "Bo Chan"]
    assert len(calls) == 2  # no request after the 429
    assert failed == [staff_source(ARGONNE), staff_source(FERMILAB)]
    assert any("HTTP 429" in w for w in warnings)


def test_later_page_failure_keeps_earlier_pages() -> None:
    inst = (ANL,)
    n = {"i": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        n["i"] += 1
        if n["i"] == 1:
            w = [
                work("W1", "A", "2026-01-01", [("Ailsa Leung", inst)]),
                work("W2", "B", "2026-01-02", [("Ailsa Leung", inst)]),
            ]
            return httpx.Response(200, json=page(*w, cursor="c"))
        return httpx.Response(500)

    people, warnings, failed = run(handler, min_works=1)
    assert titles(people) == ["Ailsa Leung"]
    assert failed == [staff_source(ARGONNE)]
    assert any("stopped after" in w for w in warnings)


def test_no_topics_and_bad_arguments() -> None:
    people, warnings, _ = run(lambda r: httpx.Response(500), topics=())
    assert people == [] and "no openalex_topics" in warnings[0]
    with pytest.raises(ValueError, match="since_years"):
        run(lambda r: httpx.Response(500), since_years=0)


def person(
    name: str,
    *,
    works: tuple[str, ...] = (),
    departments: tuple[str, ...] = (),
    url: str = "https://x.edu/p",
) -> Any:
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        source_urls=(url,),
        recent_works=works,
        sources=("Physics",),
        origin="directory",
    )
    return replace(item, departments=departments, in_directory=True)


def staff(
    name: str, *, works: tuple[str, ...] = (), lab: StaffLab = ARGONNE, aid: str = "A1"
) -> Any:
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        source_urls=(f"https://openalex.org/{aid}",),
        fields=("quantum computing",),
        recent_works=works,
        sources=(staff_source(lab),),
        origin="openalex",
    )
    return replace(item, departments=(lab.label,))


def test_merge_joint_appointee_by_flag() -> None:
    prof = person("Tovah Placeholder", departments=("Physics",))
    other = person("Someone Else", url="https://x.edu/o")
    joint_staff = staff("Tovah Placeholder", aid="A7")
    merged = merge_lab_staff([prof, other], [joint_staff], joint={"https://openalex.org/A7"})
    assert len(merged) == 2
    m = merged[0]
    assert m.id == prof.id and m.title == "Tovah Placeholder"
    assert m.departments == ("Physics", "Argonne")
    assert m.sources == ("Physics", staff_source(ARGONNE))
    assert "https://openalex.org/A7" in m.source_urls
    assert m.fields == ("quantum computing",)
    assert m.in_directory is True


def test_merge_by_shared_work_title_and_keep_separate_otherwise() -> None:
    prof = person("Wenxi Tsai", works=("A Shared Paper",))
    shared = staff("Wenxi Tsai", works=("a shared paper",), aid="A1")
    merged = merge_lab_staff([prof], [shared], joint=set())
    assert len(merged) == 1 and merged[0].departments == ("Argonne",)
    stranger = staff("Wenxi Tsai", works=("Unrelated",), aid="A2")
    kept = merge_lab_staff([prof], [stranger], joint=set())
    assert len(kept) == 2 and kept[1] is stranger


def test_ambiguous_names_and_new_people_are_appended() -> None:
    a = person("Wenxi Tsai", url="https://x.edu/a")
    b = person("Wenxi Tsai", url="https://x.edu/b")
    w = staff("Wenxi Tsai", aid="A1")
    new = staff("Zed Quark", aid="A2")
    merged = merge_lab_staff([a, b], [w, new], joint={"https://openalex.org/A1"})
    assert [p.title for p in merged] == ["Wenxi Tsai", "Wenxi Tsai", "Wenxi Tsai", "Zed Quark"]
    assert merged[2] is w and merged[3] is new


def test_merge_ignores_previous_lab_staff_as_targets() -> None:
    old = staff("Zed Quark", aid="A2")
    again = staff("Zed Quark", aid="A2", lab=FERMILAB)
    merged = merge_lab_staff([old], [again], joint={"https://openalex.org/A2"})
    assert len(merged) == 2


def test_merge_does_not_copy_the_joint_marker_onto_a_directory_person() -> None:
    prof = person("Tovah Placeholder", departments=("Physics",))
    joint_staff = replace(
        staff("Tovah Placeholder", aid="A7"), departments=("Argonne", JOINT_DEPARTMENT)
    )
    merged = merge_lab_staff([prof], [joint_staff], joint={"https://openalex.org/A7"})
    assert merged[0].departments == ("Physics", "Argonne")
