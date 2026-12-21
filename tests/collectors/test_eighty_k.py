"""The 80,000 Hours job board adapter, on invented responses in its search API's shape
(tests/fixtures/eighty_k/)."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from atelier.collectors import eighty_k
from atelier.collectors.eighty_k import board_config, parse_page, relevant, search_url
from atelier.collectors.public import collect_public, load_sources
from atelier.models import DeadlineKind, OppType, SourceFailure

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "eighty_k"
TODAY = date(2026, 12, 21)
SOURCE = next(
    s
    for s in load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    if s.name == "80,000 Hours job board"
)
BOARD = (FIX / "board.html").read_text()
HITS = (FIX / "hits_page1.json").read_text()


def _by_title(text: str = HITS) -> dict[str, object]:
    items, _ = parse_page(text, SOURCE, TODAY)
    return {i.title: i for i in items}


def test_the_registry_entry_is_an_automatic_api_source() -> None:
    assert SOURCE.url == "https://jobs.80000hours.org/"
    assert (SOURCE.adapter, SOURCE.fetch, SOURCE.automation) == ("eighty_k_api", "http", "auto")
    assert eighty_k.API_PARSERS == {"eighty_k_api": eighty_k.board_api}


def test_board_config_is_read_from_the_page() -> None:
    app, key, index = board_config(BOARD)
    assert (app, index) == ("EXAMPLEAPP1", "jobs_example") and len(key) == 32
    url = search_url(app, key, index, 2)
    assert url.startswith("https://EXAMPLEAPP1-dsn.algolia.net/1/indexes/jobs_example?")
    assert "&page=2&" in url and "attributesToRetrieve=title,company_name," in url
    with pytest.raises(SourceFailure):
        board_config("<html>no config</html>")


def test_programs_and_entry_level_roles_are_kept_with_their_dates() -> None:
    items = _by_title()
    # the Master's/doctorate postings and the senior full-time role are dropped
    assert not any("Arms Control Policy Fellow" in t for t in items)
    assert not any(t.startswith("Research Assistant, Example Disarmament") for t in items)
    assert not any(t.startswith("Head of Standards, Model Policy") for t in items)
    taar = next(i for t, i in items.items() if t.startswith("Applied Alignment Bootcamp"))
    assert taar.opp_type == "course" and taar.type is OppType.POSITION  # type: ignore[attr-defined]
    assert taar.deadline == date(2027, 1, 26)  # type: ignore[attr-defined]
    assert taar.deadline_kind is DeadlineKind.REAL  # type: ignore[attr-defined]
    assert "80,000 Hours" in (taar.evidence_quote or "")  # type: ignore[attr-defined]
    assert taar.category == "ai_safety" and "AI governance" in taar.fields  # type: ignore[attr-defined]
    assert taar.apply_url and "utm_" not in taar.apply_url  # type: ignore[attr-defined]
    assert taar.source_urls == (taar.apply_url,)  # type: ignore[attr-defined]
    assert taar.sources == ("80,000 Hours job board",)  # type: ignore[attr-defined]


def test_internship_funding_and_volunteering_mapping() -> None:
    items = _by_title()
    intern = next(i for t, i in items.items() if t.startswith("Intern, Policy, Research"))
    assert intern.opp_type == "internship" and intern.paid is True  # type: ignore[attr-defined]
    assert intern.deadline == date(2027, 2, 5)  # type: ignore[attr-defined]
    undated = next(i for t, i in items.items() if t.startswith("Directory of Recurring"))
    assert undated.deadline is None and undated.deadline_kind is DeadlineKind.NONE  # type: ignore[attr-defined]
    funding = items["Short Film Fund"]
    assert funding.type is OppType.FUNDING and funding.opp_type == "grant"  # type: ignore[attr-defined]
    volunteer = items["Campus Ambassador"]
    assert volunteer.paid is None and volunteer.opp_type == "other"  # type: ignore[attr-defined]
    assert volunteer.eligibility == "Experience asked: Entry-level"  # type: ignore[attr-defined]


def _hit(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "title": "Analyst",
        "url_external": "https://x.example/jobs/1?utm_source=80000hours&ref=a",
        "tags_role_type": ["Full-time"],
        "tags_exp_required": ["Mid (5-9 years experience)"],
        "tags_degree_required": ["Undergraduate degree or less"],
    }
    return {**base, **over}


@pytest.mark.parametrize(
    ("hit", "keep"),
    [
        (_hit(), False),
        (_hit(tags_role_type=["Internship"]), True),
        (_hit(tags_exp_required=["Entry-level"]), True),
        (_hit(career_development_role=True), True),
        (_hit(title="Research Assistant"), True),
        (_hit(title=None), False),
        (_hit(tags_role_type=["Internship"], tags_degree_required=["Doctoral degree"]), False),
        (_hit(tags_role_type=["Internship"], tags_degree_required=[]), True),
    ],
)
def test_relevance(hit: dict[str, object], keep: bool) -> None:
    assert relevant(hit) is keep


def test_dates_closed_evergreen_and_bad_entries() -> None:
    def parse(*hits: object) -> list[object]:
        return parse_page(json.dumps({"hits": list(hits), "nbPages": 1}), SOURCE, TODAY)[0]

    ok = _hit(tags_role_type=["Internship"], url_external="https://x.example/a")
    assert len(parse(ok)) == 1
    assert parse({**ok, "closes_at": 1_700_000_000}) == []  # closed in 2023
    evergreen = parse({**ok, "closes_at": 1_900_000_000, "evergreen": True})
    assert evergreen[0].deadline is None  # type: ignore[attr-defined]
    assert parse({**ok, "closes_at": 10**30})[0].deadline is None  # type: ignore[attr-defined]
    assert parse({**ok, "closes_at": True})[0].deadline is None  # type: ignore[attr-defined]
    assert parse({**ok, "url_external": "javascript:1"}, {**ok, "url_external": None}) == []
    assert parse({**ok, "title": "  "}, "x", 3) == []
    assert parse({**ok, "company_name": 4, "salary": 4})[0].organisation is None  # type: ignore[attr-defined]
    unpaid = parse({**ok, "salary": "Unpaid"}, {**ok, "salary": "$20/hour", "title": "B"})
    assert [i.paid for i in unpaid] == [False, True]  # type: ignore[attr-defined]
    vol = {**ok, "tags_role_type": ["Volunteering"], "salary": "$5 stipend"}
    assert parse(vol)[0].paid is None  # type: ignore[attr-defined]
    area = parse({**ok, "tags_area": ["Climate change"], "tags_skill": ["Policy", "Other"]})
    assert {"climate change", "policy"} <= set(area[0].fields)  # type: ignore[attr-defined]
    assert area[0].category is None  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "text", ["nope", "[]", '{"hits": 3, "nbPages": 1}', '{"hits": [], "nbPages": "x"}', "{}"]
)
def test_unexpected_responses_are_source_failures(text: str) -> None:
    with pytest.raises(SourceFailure):
        parse_page(text, SOURCE, TODAY)


def _client(
    search: dict[str, httpx.Response | str],
    *,
    robots: str = "User-agent: *\nDisallow:\n",
    board: httpx.Response | str = BOARD,
) -> tuple[httpx.Client, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        if request.url.host == "jobs.80000hours.org":
            return board if isinstance(board, httpx.Response) else httpx.Response(200, text=board)
        page = request.url.params.get("page", "0")
        seen.append(page)
        answer = search.get(page, '{"hits": [], "nbPages": 1}')
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, text=answer)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def _pages(n: int) -> str:
    data = json.loads(HITS)
    data["nbPages"] = n
    return json.dumps(data)


def test_collect_public_pages_through_the_search_and_dedupes_repeats() -> None:
    client, seen = _client({"0": _pages(2), "1": _pages(2)})
    items, failed, skipped = collect_public(client, [SOURCE], TODAY, delay=0)
    assert seen == ["0", "1"] and failed == [] and skipped == []
    assert len(items) == len(parse_page(HITS, SOURCE, TODAY)[0])  # page 2 repeated page 1


def test_paging_stops_at_the_cap() -> None:
    client, seen = _client({str(n): _pages(99) for n in range(30)})
    collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(seen) == eighty_k.MAX_PAGES


def test_a_later_page_failing_keeps_what_was_read(caplog: pytest.LogCaptureFixture) -> None:
    client, _ = _client({"0": _pages(3), "1": httpx.Response(500)})
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert items and failed == [] and "page 1 failed" in caplog.text


def test_first_page_failure_a_changed_board_and_robots_fail_the_source() -> None:
    client, _ = _client({"0": httpx.Response(500)})
    assert collect_public(client, [SOURCE], TODAY, delay=0)[1] == [SOURCE.name]
    client, _ = _client({}, board="<html>redesigned</html>")
    assert collect_public(client, [SOURCE], TODAY, delay=0)[1] == [SOURCE.name]
    client, seen = _client({"0": HITS}, robots="User-agent: *\nDisallow: /\n")
    assert collect_public(client, [SOURCE], TODAY, delay=0)[1] == [SOURCE.name] and seen == []
