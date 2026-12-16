import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from atelier.collectors import openalex
from atelier.collectors.openalex import (
    MAX_PAGES,
    UCHICAGO_INSTITUTION_IDS,
    collect_labs,
    make_client,
)
from atelier.models import DeadlineKind, OppType, SourceFailure, Status, make_id

FIXTURE = Path(__file__).parent.parent / "fixtures" / "openalex_authors.json"
TODAY = date(2026, 12, 16)
UCHICAGO_ID = UCHICAGO_INSTITUTION_IDS[0]
MEDICINE_ID = "I4210087865"


def load() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text())
    return data


def client_for(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def last_page() -> dict[str, Any]:
    page = load()
    page["meta"]["next_cursor"] = None
    return page


def work(wid: str, title: str, day: str, authors: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{wid}",
        "display_name": title,
        "publication_date": day,
        "authorships": [
            {
                "author": {"id": f"https://openalex.org/{a}", "display_name": a},
                "institutions": [{"id": f"https://openalex.org/{i}"}],
            }
            for a, i in authors
        ],
    }


def page_of(works: list[dict[str, Any]], cursor: str | None = None) -> dict[str, Any]:
    return {"meta": {"next_cursor": cursor}, "results": works}


def test_maps_authors_to_lab_opportunities() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=last_page())

    opps = collect_labs(client_for(handler), ("machine learning",), TODAY, warnings=[])

    names = [o.title for o in opps]
    # only UChicago authorships (incl. the Medicine affiliates), in order of appearance
    assert names == [
        "Ione R. Placeholder",
        "Bram Specimen",
        "Livo Fixture",
        "Wrenna Testcase",
        "Odile Sample-Fixture",
    ]
    person = opps[1]  # Medicine-only authors are included too
    assert person.type is OppType.LAB
    assert person.deadline is None
    assert person.deadline_kind is DeadlineKind.NONE
    assert person.status is Status.ACTIVE
    assert person.first_seen == person.last_checked == TODAY
    assert person.fields == ("machine learning",)
    assert person.recent_works == ("Example study 105",)
    assert person.source_urls[0].startswith("https://openalex.org/A")
    assert person.id == make_id("Bram Specimen", key_url=person.source_urls[0])
    assert person.origin == "openalex"
    assert person.sources == ("OpenAlex: machine learning",)
    assert person.contact_name is None and person.contact_email is None
    assert person.contact_url is None and person.evidence_quote is None
    assert person.why_match == "" and person.score == 0.0
    assert not person.maybe and not person.new and not person.needs_login
    assert person.restrictions == () and person.paid is None
    # Request shape: institution + topic filter, cursor paging, no personal data.
    req = seen[0]
    assert req.url.host == "api.openalex.org" and req.url.path == "/works"
    flt = req.url.params["filter"]
    assert f"authorships.institutions.id:{'|'.join(UCHICAGO_INSTITUTION_IDS)}" in flt
    assert "from_publication_date:2023-12-16" in flt
    assert 'title_and_abstract.search:"machine learning"' in flt
    assert req.url.params["cursor"] == "*"
    assert "mailto" not in req.url.params


INCOMPLETE = Path(__file__).parent.parent / "fixtures" / "openalex_incomplete_authorships.json"


def test_authorships_without_an_id_or_a_name_are_skipped_and_counted() -> None:
    body = json.loads(INCOMPLETE.read_text())
    warnings: list[str] = []
    coauthors: dict[str, set[str]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    topics = ("quantum", "qubits")
    opps = collect_labs(client_for(handler), topics, TODAY, warnings=warnings, coauthors=coauthors)
    assert [o.title for o in opps] == ["Dagmar Example"]
    assert opps[0].fields == topics
    assert coauthors == {}
    assert warnings == [
        "OpenAlex topic 'quantum': skipped 2 authorships without an author id or name",
        "OpenAlex topic 'qubits': skipped 2 authorships without an author id or name",
    ]


def _ship(author: object, institutions: object = None) -> dict[str, Any]:
    insts = (
        [{"id": f"https://openalex.org/{UCHICAGO_ID}"}] if institutions is None else institutions
    )
    return {"author": author, "institutions": insts}


def test_bad_works_and_authorships_are_skipped_and_counted() -> None:
    dagmar = {"id": "https://openalex.org/A3", "display_name": "Dagmar Example"}
    good = {"id": "W1", "display_name": "Fake qubits", "authorships": [_ship(dagmar)]}
    works: list[object] = [
        good,
        "not a work",
        {"display_name": "No id", "authorships": [_ship(dagmar)]},
        {"id": "W2", "display_name": None, "authorships": [_ship(dagmar)]},
        {"id": "W3", "display_name": "Bad list", "authorships": {}},
        {
            "id": "W4",
            "display_name": "Bad authorships",
            "authorships": [
                1,
                _ship(None),
                _ship(dagmar, institutions="x"),
                _ship(dagmar, institutions=[1, {"id": f"https://openalex.org/{UCHICAGO_ID}"}]),
            ],
        },
    ]
    warnings: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": works})

    opps = collect_labs(client_for(handler), ("quantum",), TODAY, warnings=warnings)
    assert [(o.title, o.recent_works) for o in opps] == [
        ("Dagmar Example", ("Fake qubits", "Bad authorships"))
    ]
    assert warnings == [
        (
            "OpenAlex topic 'quantum': skipped 4 works without an id, a title or an authorship "
            "list; skipped 3 authorships without an author id or name"
        )
    ]


def test_pagination_followed() -> None:
    cursors: list[str] = []
    p1 = page_of([work("W1", "Paper one", "2026-01-01", [("Alice", UCHICAGO_ID)])], "CUR2")
    p2 = page_of([work("W2", "Paper two", "2026-02-01", [("Alice", UCHICAGO_ID)])], None)

    def handler(request: httpx.Request) -> httpx.Response:
        cur = request.url.params["cursor"]
        cursors.append(cur)
        return httpx.Response(200, json=p1 if cur == "*" else p2)

    opps = collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])

    assert cursors == ["*", "CUR2"]
    assert len(opps) == 1
    assert opps[0].recent_works == ("Paper two", "Paper one")


def test_pagination_capped() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        w = work(f"W{calls}", f"P{calls}", "2026-01-01", [("Alice", UCHICAGO_ID)])
        return httpx.Response(200, json=page_of([w], f"C{calls}"))

    collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])
    assert calls == MAX_PAGES


def test_http_error_returns_empty_and_raises_sourcefailure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with pytest.raises(SourceFailure, match="500"):
        collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])


def test_rate_limit_raises_sourcefailure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="slow down")

    with pytest.raises(SourceFailure, match="429"):
        collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])


def test_transport_error_raises_sourcefailure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(SourceFailure, match="down"):
        collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"results": "x", "meta": {}}',
        b'{"results": [], "meta": []}',
    ],
)
def test_malformed_response_raises_sourcefailure(body: bytes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    with pytest.raises(SourceFailure):
        collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])


def test_multiple_topics_merge_fields_and_cap_recent_works() -> None:
    by_topic = {
        '"ml"': [
            work(f"W{n}", f"T{n}", f"2026-0{n}-01", [("Alice", UCHICAGO_ID)]) for n in range(1, 7)
        ],
        '"nlp"': [
            work("W6", "T6", "2026-06-01", [("Alice", UCHICAGO_ID), ("Bob", "I999")]),
            work("W9", "Bob only", "2026-09-01", [("Bob", "I999")]),
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        flt = request.url.params["filter"]
        topic = '"ml"' if '"ml"' in flt else '"nlp"'
        return httpx.Response(200, json=page_of(by_topic[topic]))

    opps = collect_labs(client_for(handler), ("ml", "nlp"), TODAY, warnings=[])

    assert [o.title for o in opps] == ["Alice"]
    alice = opps[0]
    assert alice.fields == ("ml", "nlp")
    assert alice.sources == ("OpenAlex: ml", "OpenAlex: nlp")
    assert alice.recent_works == ("T6", "T5", "T4", "T3", "T2")


def test_collected_works_keep_their_dates_for_freshness() -> None:
    works = [
        work("W1", "Old", "2023-01-05", [("Alice", UCHICAGO_ID)]),
        work("W2", "Newest", "2026-11-30", [("Alice", UCHICAGO_ID)]),
        work("W3", "Middle", "2025-02-01", [("Alice", UCHICAGO_ID)]),
        work("W4", "Undated", "", [("Alice", UCHICAGO_ID)]),
        work("W5", "Bad date", "2026-13-45", [("Alice", UCHICAGO_ID)]),
        work("W6", "Only bad", "nope", [("Bob", UCHICAGO_ID)]),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page_of(works))

    alice, bob = collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])
    assert alice.extras is not None
    assert alice.extras.last_work_date == date(2026, 11, 30)
    # topic-filtered works are not the author's whole output: the yearly counts
    # (apply_author_stats) give the window count and last year, never these few works
    assert alice.extras.last_work_year is None and alice.extras.works_24mo is None
    assert [(w.title, w.date.isoformat()) for w in alice.extras.recent_works_dated] == [
        ("Newest", "2026-11-30"),
        ("Middle", "2025-02-01"),
        ("Old", "2023-01-05"),
    ]
    assert bob.extras is None  # no dated work: freshness unknown, nothing claimed


def test_no_topics_makes_no_requests() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    warnings: list[str] = []
    assert collect_labs(client_for(handler), (), TODAY, warnings=warnings) == []
    assert warnings == ["OpenAlex: no openalex_topics configured; no labs collected"]


def test_topic_with_comma_or_quote_is_sanitized() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params["filter"])
        return httpx.Response(200, json=page_of([]))

    collect_labs(client_for(handler), ('a, "b"',), TODAY, warnings=[])
    assert 'title_and_abstract.search:"a b"' in seen[0]


def test_make_client_uses_generic_user_agent_and_no_mailto() -> None:
    with make_client() as client:
        assert client.headers["user-agent"] == "research-atelier/0.1"
        assert "mailto" not in str(client.base_url)
    assert UCHICAGO_ID == "I40347166"
    assert {"I4210087865", "I4390039251"} <= set(UCHICAGO_INSTITUTION_IDS)
    assert openalex.PER_PAGE > 0


def test_truncation_warning_when_cap_hit() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = page_of([work(f"W{calls}", "P", "2026-01-01", [("A", UCHICAGO_ID)])], f"C{calls}")
        body["meta"]["count"] = 1873
        return httpx.Response(200, json=body)

    warnings: list[str] = []
    collect_labs(client_for(handler), ("ml",), TODAY, warnings=warnings)
    assert warnings == [f"OpenAlex topic 'ml': truncated at {MAX_PAGES} of 1873 works"]


def test_no_warning_when_last_page_has_no_cursor() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=last_page())

    warnings: list[str] = []
    collect_labs(client_for(handler), ("ml",), TODAY, warnings=warnings)
    assert warnings == []


def test_truncation_with_unknown_count() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page_of([], "C"))

    warnings: list[str] = []
    collect_labs(client_for(handler), ("ml",), TODAY, warnings=warnings)
    assert warnings == ["OpenAlex topic 'ml': truncated at 0 of unknown works"]


def test_medicine_only_author_included_and_other_institution_not() -> None:
    page = page_of(
        [
            work("W1", "Med paper", "2026-01-01", [("Doc", MEDICINE_ID), ("Other", "I999")]),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page)

    assert [o.title for o in collect_labs(client_for(handler), ("ml",), TODAY, warnings=[])] == [
        "Doc"
    ]


def test_since_years_sets_date_filter() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params["filter"])
        return httpx.Response(200, json=page_of([]))

    collect_labs(client_for(handler), ("ml",), date(2024, 2, 29), since_years=1, warnings=[])
    assert "from_publication_date:2023-02-28" in seen[0]


# ---- per-topic isolation (6b) --------------------------------------------------------------


def topic_handler(
    pages: dict[str, list[httpx.Response]],
) -> Callable[[httpx.Request], httpx.Response]:
    """Serve responses per topic (in order of requests for that topic)."""

    def handler(request: httpx.Request) -> httpx.Response:
        flt = request.url.params["filter"]
        topic = next(t for t in pages if f'"{t}"' in flt)
        return pages[topic].pop(0)

    return handler


def ok(works: list[dict[str, Any]], cursor: str | None = None) -> httpx.Response:
    return httpx.Response(200, json=page_of(works, cursor))


def test_one_failing_topic_does_not_drop_the_others() -> None:
    handler = topic_handler(
        {
            "quantum computing": [ok([work("W1", "Qubits", "2026-01-01", [("Ann", UCHICAGO_ID)])])],
            "robotics": [httpx.Response(500, text="boom")],
            "photonics": [ok([work("W2", "Light", "2026-02-01", [("Bea", UCHICAGO_ID)])])],
        }
    )
    warnings: list[str] = []
    failed: list[str] = []
    opps = collect_labs(
        client_for(handler),
        ("quantum computing", "robotics", "photonics"),
        TODAY,
        warnings=warnings,
        failed=failed,
    )
    assert [o.title for o in opps] == ["Ann", "Bea"]
    assert len(warnings) == 1 and "robotics" in warnings[0] and "500" in warnings[0]
    assert failed == ["OpenAlex: robotics"]


def test_every_topic_failing_raises_with_reasons() -> None:
    handler = topic_handler(
        {
            "robotics": [httpx.Response(503)],
            "photonics": [httpx.Response(500)],
        }
    )
    warnings: list[str] = []
    with pytest.raises(SourceFailure, match="every topic failed") as info:
        collect_labs(client_for(handler), ("robotics", "photonics"), TODAY, warnings=warnings)
    assert "503" in str(info.value) and "500" in str(info.value)
    assert len(warnings) == 2


def test_rate_limit_stops_the_remaining_topics() -> None:
    requested: list[str] = []
    pages = {
        "quantum computing": [ok([work("W1", "Qubits", "2026-01-01", [("Ann", UCHICAGO_ID)])])],
        "robotics": [httpx.Response(429, text="slow down")],
        "photonics": [ok([work("W2", "Light", "2026-02-01", [("Bea", UCHICAGO_ID)])])],
        "optics": [ok([])],
    }
    serve = topic_handler(pages)

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params["filter"])
        return serve(request)

    warnings: list[str] = []
    failed: list[str] = []
    opps = collect_labs(
        client_for(handler),
        ("quantum computing", "robotics", "photonics", "optics"),
        TODAY,
        warnings=warnings,
        failed=failed,
    )
    assert len(requested) == 2  # nothing after the 429
    assert [o.title for o in opps] == ["Ann"]  # results gathered before it are kept
    assert failed == ["OpenAlex: robotics", "OpenAlex: photonics", "OpenAlex: optics"]
    assert any("429" in w and "robotics" in w for w in warnings)
    assert any("skipped" in w and "photonics" in w and "optics" in w for w in warnings)


def test_rate_limit_on_a_later_page_keeps_its_pages_and_stops() -> None:
    requested: list[str] = []
    pages = {
        "robotics": [
            ok([work("W1", "Arms", "2026-01-01", [("Ann", UCHICAGO_ID)])], "C2"),
            httpx.Response(429),
        ],
        "photonics": [ok([work("W2", "Light", "2026-02-01", [("Bea", UCHICAGO_ID)])])],
    }
    serve = topic_handler(pages)

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params["filter"])
        return serve(request)

    warnings: list[str] = []
    failed: list[str] = []
    opps = collect_labs(
        client_for(handler), ("robotics", "photonics"), TODAY, warnings=warnings, failed=failed
    )
    assert len(requested) == 2
    assert [o.title for o in opps] == ["Ann"]
    assert failed == ["OpenAlex: robotics", "OpenAlex: photonics"]


def test_rate_limit_on_the_first_topic_fails_every_topic() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(429)

    failed: list[str] = []
    with pytest.raises(SourceFailure, match="429"):
        collect_labs(
            client_for(handler), ("robotics", "photonics"), TODAY, warnings=[], failed=failed
        )
    assert len(requested) == 1
    assert failed == ["OpenAlex: robotics", "OpenAlex: photonics"]


def test_malformed_topic_is_isolated() -> None:
    handler = topic_handler(
        {
            "robotics": [httpx.Response(200, content=b'{"results": "x", "meta": {}}')],
            "photonics": [ok([work("W2", "Light", "2026-02-01", [("Bea", UCHICAGO_ID)])])],
        }
    )
    warnings: list[str] = []
    opps = collect_labs(client_for(handler), ("robotics", "photonics"), TODAY, warnings=warnings)
    assert [o.title for o in opps] == ["Bea"]
    assert "robotics" in warnings[0] and "malformed" in warnings[0]


def test_later_page_failure_keeps_earlier_pages_and_warns() -> None:
    handler = topic_handler(
        {
            "robotics": [
                ok([work("W1", "Arms", "2026-01-01", [("Ann", UCHICAGO_ID)])], "C2"),
                httpx.Response(503),
            ],
        }
    )
    warnings: list[str] = []
    failed: list[str] = []
    opps = collect_labs(client_for(handler), ("robotics",), TODAY, warnings=warnings, failed=failed)
    assert [o.title for o in opps] == ["Ann"]
    assert warnings == [
        "OpenAlex topic 'robotics': stopped after 1 works: openalex: HTTP 503 for topic 'robotics'"
    ]
    assert failed == ["OpenAlex: robotics"]  # incomplete, so its labs must not look vanished


@pytest.mark.parametrize("years", [0, -1])
def test_since_years_must_be_at_least_one(years: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with pytest.raises(ValueError, match="since_years"):
        collect_labs(client_for(handler), ("ml",), TODAY, warnings=[], since_years=years)
