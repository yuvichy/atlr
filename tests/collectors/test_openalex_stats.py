"""OpenAlex author stats (batched lookups) and co-authorship from already-fetched works.
Every response is a fake shaped like the real /authors and /works responses (checked
2026-12-17); nothing touches the network."""

from dataclasses import replace
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from atelier.collectors.openalex import (
    AUTHOR_BATCH,
    LARGE_COLLAB_AUTHORS,
    LARGE_COLLAB_CHECK_PER_YEAR,
    UCHICAGO_INSTITUTION_IDS,
    AuthorStat,
    apply_author_stats,
    author_institutions,
    author_stats,
    author_urls,
    collect_labs,
)
from atelier.models import DatedWork, Enrichment, OppType, make_opportunity

TODAY = date(2026, 12, 17)
UC = UCHICAGO_INSTITUTION_IDS[0]


def author_json(aid: str, h: object = 10, cites: object = 100) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{aid}",
        "display_name": f"Person {aid}",
        "cited_by_count": cites,
        "summary_stats": {"2yr_mean_citedness": 1.5, "h_index": h, "i10_index": 3},
    }


def ids_in(request: httpx.Request) -> list[str]:
    flt = parse_qs(urlsplit(str(request.url)).query)["filter"][0]
    assert flt.startswith("ids.openalex:")
    return flt.removeprefix("ids.openalex:").split("|")


def serving(stats: dict[str, tuple[object, object]], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        results = [author_json(a, *stats[a]) for a in ids_in(request) if a in stats]
        return httpx.Response(200, json={"meta": {"count": len(results)}, "results": results})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_batches_at_most_fifty_ids_per_request() -> None:
    assert AUTHOR_BATCH == 50
    ids = [f"A{n}" for n in range(1, 121)]
    seen: list[httpx.Request] = []
    client = serving({a: (n, n * 10) for n, a in enumerate(ids, 1)}, seen)
    warnings: list[str] = []
    got = author_stats(client, [f"https://openalex.org/{a}" for a in ids], warnings=warnings)
    assert len(seen) == 3
    assert [len(ids_in(r)) for r in seen] == [50, 50, 20]
    assert got["https://openalex.org/A1"] == AuthorStat(1, 10)
    assert len(got) == 120 and warnings == []
    query = parse_qs(urlsplit(str(seen[0].url)).query)
    assert query["per-page"] == ["50"]
    assert "summary_stats" in query["select"][0] and "cited_by_count" in query["select"][0]
    assert "counts_by_year" in query["select"][0]  # freshness comes free with the stats
    assert "mailto" not in str(seen[0].url) and "api_key" not in str(seen[0].url)


def test_dedups_ignores_non_author_urls_and_makes_no_request_when_empty() -> None:
    seen: list[httpx.Request] = []
    client = serving({"A1": (3, 30)}, seen)
    got = author_stats(
        client,
        [
            "https://openalex.org/A1",
            "https://openalex.org/A1",
            "https://openalex.org/W5",
            "https://cs.example.edu/azra",
        ],
        warnings=[],
    )
    assert got == {"https://openalex.org/A1": AuthorStat(3, 30)} and len(seen) == 1
    seen.clear()
    assert author_stats(client, [], warnings=[]) == {} and seen == []


def test_missing_or_malformed_values_are_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    author_json("A1", h="many", cites=True),
                    {"id": "https://openalex.org/A2", "cited_by_count": 7},
                    {"id": "https://openalex.org/A3", "summary_stats": "x", "cited_by_count": -1},
                    {"id": 5},
                    "junk",
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    urls = [f"https://openalex.org/A{n}" for n in (1, 2, 3)]
    got = author_stats(client, urls, warnings=[])
    assert got == {
        "https://openalex.org/A1": AuthorStat(None, None),
        "https://openalex.org/A2": AuthorStat(None, 7),
        "https://openalex.org/A3": AuthorStat(None, None),
    }


def test_failed_batches_give_one_warning_and_keep_the_others() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503)
        if calls["n"] == 2:
            return httpx.Response(200, content=b"not json")
        if calls["n"] == 3:
            return httpx.Response(200, json={"results": "nope"})
        if calls["n"] == 4:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"results": [author_json(i) for i in ids_in(request)]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    urls = [f"https://openalex.org/A{n}" for n in range(1, 252)]  # 6 batches
    warnings: list[str] = []
    got = author_stats(client, urls, warnings=warnings)
    assert len(got) == 51  # 5th and 6th batches (50 + 1)
    assert len(warnings) == 1
    assert "4 of 6" in warnings[0] and "HTTP 503" in warnings[0]


def test_rate_limit_stops_the_remaining_batches() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 2:
            return httpx.Response(429, json={"error": "Rate limit exceeded"})
        return httpx.Response(200, json={"results": [author_json(i) for i in ids_in(request)]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    urls = [f"https://openalex.org/A{n}" for n in range(1, 252)]  # 6 batches
    warnings: list[str] = []
    got = author_stats(client, urls, warnings=warnings)
    assert len(seen) == 2  # nothing is sent after the 429
    assert len(got) == 50
    assert len(warnings) == 1
    assert "HTTP 429" in warnings[0] and "4 remaining batches skipped" in warnings[0]


def test_non_object_body_is_a_failure() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    warnings: list[str] = []
    assert author_stats(client, ["https://openalex.org/A1"], warnings=warnings) == {}
    assert len(warnings) == 1


def person(name: str, *urls: str) -> Any:
    return make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_url=f"https://cs.example.edu/{name.split()[0].lower()}",
        source_urls=(f"https://cs.example.edu/{name.split()[0].lower()}", *urls),
    )


def test_author_urls_and_apply_stats() -> None:
    azra = person("Azra Example", "https://openalex.org/A1", "https://openalex.org/A2")
    ben = person("Zach Sample", "https://openalex.org/A3")
    cy = person("Cy Nobody")
    event = make_opportunity(type=OppType.EVENT, title="Talk", today=TODAY)
    assert author_urls(azra) == ("https://openalex.org/A1", "https://openalex.org/A2")
    assert author_urls(cy) == ()
    stats = {
        "https://openalex.org/A1": AuthorStat(20, 1000),
        "https://openalex.org/A2": AuthorStat(5, None),
        "https://openalex.org/A3": AuthorStat(None, None),
    }
    ben = replace(ben, extras=Enrichment(title="Professor"))
    out = apply_author_stats([azra, ben, cy, event], stats)
    assert out[0].extras == Enrichment(h_index=20, citations=1000, citations_checked=TODAY)
    assert out[1].extras == Enrichment(title="Professor")
    assert out[2].extras is None and out[3].extras is None


def test_author_stats_read_the_yearly_work_counts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        rec = author_json("A1")
        rec["counts_by_year"] = [
            {"year": 2026, "works_count": 3},
            {"year": 2024, "works_count": 0},
            {"year": 2023, "works_count": 5},
            {"year": "2022", "works_count": 1},
            {"year": 2021, "works_count": -2},
            "junk",
        ]
        bare = author_json("A2")
        bare["counts_by_year"] = "nope"
        return httpx.Response(200, json={"results": [rec, bare]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    got = author_stats(client, ["https://openalex.org/A1", "https://openalex.org/A2"], warnings=[])
    assert got["https://openalex.org/A1"].years == ((2023, 5), (2024, 0), (2026, 3))
    assert got["https://openalex.org/A2"].years == ()


def test_apply_stats_sets_freshness_from_the_yearly_counts() -> None:
    azra = person("Azra Example", "https://openalex.org/A1", "https://openalex.org/A2")
    ben = person("Zach Quiet", "https://openalex.org/A3")
    cy = person("Cy Unknown", "https://openalex.org/A4")
    stats = {
        # 24 months before 2026-12-17 is 2024-12-17: only 2025 and 2026 count whole
        "https://openalex.org/A1": AuthorStat(20, 1000, ((2024, 9), (2025, 2), (2026, 1))),
        "https://openalex.org/A2": AuthorStat(5, None, ((2026, 4),)),
        "https://openalex.org/A3": AuthorStat(7, 70, ((2019, 3), (2020, 0))),
        "https://openalex.org/A4": AuthorStat(1, 1),
    }
    out = apply_author_stats([azra, ben, cy], stats, today=TODAY)
    assert out[0].extras is not None
    assert (out[0].extras.works_24mo, out[0].extras.last_work_year) == (7, 2026)
    assert out[1].extras is not None
    assert (out[1].extras.works_24mo, out[1].extras.last_work_year) == (0, 2019)
    assert out[2].extras is not None
    assert (out[2].extras.works_24mo, out[2].extras.last_work_year) == (None, None)


def test_apply_stats_keeps_dated_works_and_the_larger_window_count() -> None:
    seen = Enrichment(
        last_work_date=date(2026, 3, 1),
        recent_works_dated=(
            DatedWork("Fresh", date(2026, 3, 1)),
            DatedWork("Also fresh", date(2025, 1, 2)),
            DatedWork("Old", date(2023, 5, 1)),
        ),
    )
    azra = replace(person("Azra Example", "https://openalex.org/A1"), extras=seen)
    stats = {"https://openalex.org/A1": AuthorStat(3, 30, ((2024, 4), (2025, 0)))}
    got = apply_author_stats([azra], stats, today=TODAY)[0].extras
    assert got is not None
    # the yearly counts miss early 2025 and all of 2026 here; two dated works are in the window
    assert got.works_24mo == 2 and got.last_work_year == 2026
    assert got.recent_works_dated == seen.recent_works_dated
    assert got.last_work_date == date(2026, 3, 1)


def test_apply_stats_defaults_today_to_the_items_check_day() -> None:
    azra = replace(person("Azra Example", "https://openalex.org/A1"), last_checked=date(2025, 6, 1))
    stats = {"https://openalex.org/A1": AuthorStat(3, 30, ((2023, 1), (2024, 2), (2026, 5)))}
    got = apply_author_stats([azra], stats)[0].extras
    assert got is not None and got.works_24mo == 2  # 2024 only: 2026 is after that day


def big_works_client(big: dict[str, object], seen: list[str]) -> httpx.Client:
    """/authors answers from ``author_json`` with 90 works a year; /works with the number of
    each author's works with more than 100 authors (``big``: an int, an HTTP status, or
    "garbage")."""

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(urlsplit(str(request.url)).query)
        flt = query["filter"][0]
        if request.url.path == "/authors":
            results = []
            for a in ids_in(request):
                rec = author_json(a, 150, 90_000)
                rec["counts_by_year"] = [{"year": y, "works_count": 90} for y in range(2020, 2027)]
                results.append(rec)
            return httpx.Response(200, json={"results": results})
        aid = flt.split(",")[0].removeprefix("author.id:")
        seen.append(flt)
        assert query["per-page"] == ["1"]
        reply = big[aid]
        if reply == "garbage":
            return httpx.Response(200, text="nope")
        if reply == "down":
            raise httpx.ConnectError("down")
        if reply == "no count":
            return httpx.Response(200, json={"meta": {}, "results": []})
        if reply in (429, 503):
            return httpx.Response(reply)
        assert isinstance(reply, int)
        return httpx.Response(200, json={"meta": {"count": reply}, "results": []})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_a_large_collaboration_is_found_by_its_author_lists() -> None:
    seen: list[str] = []
    big = {"A1": 380, "A2": 12}  # of 450 works in 2021-2025
    urls = ["https://openalex.org/A1", "https://openalex.org/A2"]
    stats = author_stats(big_works_client(big, seen), urls, warnings=[], today=TODAY)
    assert sorted(seen) == [
        f"author.id:{a},authors_count:>{LARGE_COLLAB_AUTHORS},"
        "from_publication_date:2021-01-01,to_publication_date:2025-12-31"
        for a in ("A1", "A2")
    ]
    assert stats[urls[0]].big_works == 380 and stats[urls[1]].big_works == 12
    collab = person("Dee Collab", urls[0])
    prolific = person("Eve Prolific", urls[1])  # 90 works a year, small author lists
    out = apply_author_stats([collab, prolific], stats, today=TODAY)
    assert out[0].extras is not None and out[0].extras.large_collab is True
    assert out[1].extras is not None and out[1].extras.large_collab is False


def test_only_prolific_profiles_are_checked_for_large_author_lists() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/works":
            seen.append(str(request.url))
        rec = author_json("A1")
        per_year = LARGE_COLLAB_CHECK_PER_YEAR
        rec["counts_by_year"] = [{"year": y, "works_count": per_year} for y in range(2021, 2026)]
        return httpx.Response(200, json={"results": [rec]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    got = author_stats(client, ["https://openalex.org/A1"], warnings=[], today=TODAY)
    assert seen == [] and got["https://openalex.org/A1"].big_works is None


def test_a_failed_author_list_check_flags_nobody_and_stops_after_429() -> None:
    seen: list[str] = []
    big: dict[str, object] = {"A1": 500, "A2": 429, "A3": 450, "A4": "garbage"}
    urls = [f"https://openalex.org/{a}" for a in ("A1", "A2", "A3")]
    warnings: list[str] = []
    stats = author_stats(big_works_client(big, seen), urls, warnings=warnings, today=TODAY)
    assert [s.split(",")[0] for s in seen] == ["author.id:A1", "author.id:A2"]
    assert [stats[u].big_works for u in urls] == [500, None, None]
    assert len(warnings) == 1 and "HTTP 429" in warnings[0] and "1 profile" in warnings[0]
    out = apply_author_stats([person("Gus Unchecked", urls[2])], stats, today=TODAY)
    assert out[0].extras is not None and out[0].extras.large_collab is False
    # bad JSON and other HTTP errors lose only that profile
    warnings = []
    stats = author_stats(
        big_works_client({"A4": "garbage", "A5": 503, "A1": 1, "A6": "no count", "A7": "down"}, []),
        [f"https://openalex.org/{a}" for a in ("A4", "A5", "A1", "A6", "A7")],
        warnings=warnings,
        today=TODAY,
    )
    assert [
        stats[f"https://openalex.org/{a}"].big_works for a in ("A1", "A4", "A5", "A6", "A7")
    ] == [
        1,
        None,
        None,
        None,
        None,
    ]
    assert len(warnings) == 1 and "4 of 5" in warnings[0]


def test_split_profiles_add_their_large_author_list_counts() -> None:
    years = tuple((y, 50) for y in range(2021, 2026))  # 250 works in the span
    stats = {
        "https://openalex.org/A1": AuthorStat(80, 9_000, years, 100),
        "https://openalex.org/A2": AuthorStat(70, 8_000, years, None),
        "https://openalex.org/A3": AuthorStat(70, 8_000, years, 200),
    }
    two = person("Hal Split", "https://openalex.org/A1", "https://openalex.org/A3")
    half = person("Ivy Half", "https://openalex.org/A1", "https://openalex.org/A2")
    out = apply_author_stats([two, half], stats, today=TODAY)
    assert out[0].extras is not None and out[0].extras.large_collab is True  # 300 of 500
    assert out[1].extras is not None and out[1].extras.large_collab is False  # 100 of 500


def work(wid: str, authors: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{wid}",
        "display_name": f"Work {wid}",
        "publication_date": "2026-01-01",
        "authorships": [
            {
                "author": {"id": f"https://openalex.org/{a}", "display_name": f"Person {a}"},
                "institutions": [{"id": f"https://openalex.org/{i}"}],
            }
            for a, i in authors
        ],
    }


def test_collect_labs_records_uchicago_coauthors() -> None:
    works = [
        work("W1", [("A1", UC), ("A2", UC), ("A9", "I999")]),
        work("W2", [("A2", UC), ("A3", UC)]),
        work("W3", [("A4", UC)]),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": works})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    coauthors: dict[str, set[str]] = {}
    collect_labs(client, ("widgets",), TODAY, warnings=[], coauthors=coauthors)
    a = "https://openalex.org/"
    assert coauthors == {
        f"{a}A1": {f"{a}A2"},
        f"{a}A2": {f"{a}A1", f"{a}A3"},
        f"{a}A3": {f"{a}A2"},
    }
    collect_labs(client, ("widgets",), TODAY, warnings=[])  # optional: no mapping needed


# ---- UChicago work ids and last known institutions (faculty check) -----------------------


def test_collect_labs_records_uchicago_work_ids_per_author() -> None:
    works = [
        work("W1", [("A1", UC), ("A2", UC), ("A3", "I999")]),
        work("W2", [("A1", UC)]),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": works})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    author_works: dict[str, set[str]] = {}
    collect_labs(client, ("quantum", "qubits"), TODAY, warnings=[], author_works=author_works)
    assert author_works == {
        "https://openalex.org/A1": {"https://openalex.org/W1", "https://openalex.org/W2"},
        "https://openalex.org/A2": {"https://openalex.org/W1"},
    }


def test_collect_labs_records_the_latest_uchicago_work_date_per_author() -> None:
    old, new = work("W1", [("A1", UC), ("A2", UC)]), work("W2", [("A1", UC)])
    old["publication_date"], new["publication_date"] = "2024-03-01", "2025-06-15"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": [old, new]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    latest: dict[str, str] = {}
    collect_labs(client, ("quantum", "qubits"), TODAY, warnings=[], author_latest=latest)
    assert latest == {
        "https://openalex.org/A1": "2025-06-15",
        "https://openalex.org/A2": "2024-03-01",
    }


def institutions_json(aid: str, insts: object) -> dict[str, Any]:
    return {"id": f"https://openalex.org/{aid}", "last_known_institutions": insts}


def test_author_institutions_reads_last_known_institution_ids() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    institutions_json("A1", [{"id": f"https://openalex.org/{UC}"}, {"id": 3}]),
                    institutions_json("A2", "junk"),
                    institutions_json("A3", [{"id": "https://openalex.org/I999"}, "x"]),
                    {"id": 7},
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    urls = [f"https://openalex.org/A{n}" for n in (1, 2, 3)]
    warnings: list[str] = []
    got = author_institutions(client, urls, warnings=warnings)
    assert got == {
        "https://openalex.org/A1": frozenset({UC}),
        "https://openalex.org/A2": frozenset(),
        "https://openalex.org/A3": frozenset({"I999"}),
    }
    assert warnings == [] and len(seen) == 1
    query = parse_qs(urlsplit(str(seen[0].url)).query)
    assert query["select"] == ["id,last_known_institutions,summary_stats"]
    assert ids_in(seen[0]) == ["A1", "A2", "A3"]


def test_author_institutions_failure_warns_and_loses_only_that_batch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    warnings: list[str] = []
    urls = [f"https://openalex.org/A{n}" for n in range(1, 60)]
    assert author_institutions(client, urls, warnings=warnings) == {}
    assert len(warnings) == 1
    assert "last known institutions" in warnings[0] and "HTTP 429" in warnings[0]
    assert "1 remaining batches skipped" in warnings[0]


def test_author_institutions_also_reports_h_indexes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        a1 = institutions_json("A1", [])
        a1["summary_stats"] = {"h_index": 17}
        a2 = institutions_json("A2", [])
        a2["summary_stats"] = "junk"
        return httpx.Response(200, json={"results": [a1, a2]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    h: dict[str, int | None] = {}
    urls = ["https://openalex.org/A1", "https://openalex.org/A2"]
    author_institutions(client, urls, warnings=[], h_indexes=h)
    assert h == {"https://openalex.org/A1": 17, "https://openalex.org/A2": None}
