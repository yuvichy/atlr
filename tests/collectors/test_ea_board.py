"""The EA Opportunities Board adapter, on an invented response in its JSON list's shape
(tests/fixtures/ea_board/)."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from atelier.collectors import ea_board
from atelier.collectors.ea_board import parse_listing, relevant
from atelier.collectors.public import collect_public, load_sources
from atelier.models import DeadlineKind, Opportunity, OppType, SourceFailure

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 21)
SOURCE = next(
    s
    for s in load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    if s.name == "EA Opportunities Board"
)
TEXT = (ROOT / "tests" / "fixtures" / "ea_board" / "opportunities.json").read_text()


def _titled(text: str = TEXT) -> dict[str, Opportunity]:
    return {i.title: i for i in parse_listing(text, SOURCE, TODAY)}


def _entry(**over: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "title": "Analyst",
        "applicationLink": "https://x.example/a?utm_source=ea",
        "opportunityTypes": ["Fellowship"],
    }
    return {**base, **over}


def _parse(*entries: object) -> list[Opportunity]:
    return parse_listing(json.dumps(list(entries)), SOURCE, TODAY)


def test_registry_entry() -> None:
    assert SOURCE.url == "https://www.effectivealtruism.org/api/opportunities"
    assert (SOURCE.adapter, SOURCE.fetch, SOURCE.automation) == ("ea_board_api", "http", "auto")
    assert ea_board.API_PARSERS == {"ea_board_api": ea_board.ea_board_api}


def test_programs_map_with_types_deadlines_and_tags() -> None:
    items = _titled()
    assert not any(t.startswith("Doctoral Policy Fellow") for t in items)  # needs a doctorate
    assert not any(t.startswith("Standards Lead, Model Safety") for t in items)  # senior job
    fellow = items["Starter Fellowship in Priorities Research"]
    assert fellow.opp_type == "fellowship" and fellow.type is OppType.POSITION
    assert (fellow.deadline, fellow.deadline_kind) == (date(2026, 12, 30), DeadlineKind.REAL)
    assert items["Field Survey Assistant"].deadline_kind is DeadlineKind.NONE
    assert fellow.eligibility == "Experience asked: Entry-level"
    mentored = items["Mentored Alignment Fellow"]
    assert (mentored.deadline, mentored.deadline_kind) == (date(2027, 1, 22), DeadlineKind.REAL)
    assert mentored.evidence_quote == "Application deadline 2027-01-22 (EA Opportunities Board)"
    assert (
        mentored.sources == ("EA Opportunities Board",)
        and mentored.apply_url == mentored.source_urls[0]
    )
    summit = items["Example Community Summit: Porto 2027"]
    assert summit.type is OppType.EVENT and summit.opp_type == "conference_travel"
    assert items["Call for Partner Agencies, Example Mobility Pilot"].type is (OppType.FUNDING)


def test_entry_level_jobs_and_volunteering_are_kept() -> None:
    items = _titled()
    assert items["Field Survey Assistant"].opp_type == "other"
    both = items["Volunteers & Interns"]
    assert both.opp_type == "internship" and both.paid is None


def test_selection_rules() -> None:
    assert relevant(_entry()) is True
    assert relevant(_entry(opportunityTypes=["Full-time"])) is False
    assert relevant(_entry(opportunityTypes=["Full-time"], experience=["Entry-level"])) is True
    assert relevant(_entry(opportunityTypes=["Full-time"], title="Research Assistant")) is True
    assert relevant(_entry(opportunityTypes=["Full-time"], title=None)) is False
    assert relevant(_entry(education=["Graduate degree"])) is False
    assert relevant(_entry(education=["Graduate degree", "High school"])) is True


def test_odd_entries_dates_and_fallbacks() -> None:
    assert _parse(_entry(applicationDeadline="2020-01-01")) == []  # past
    assert _parse(_entry(applicationDeadline="soon"))[0].deadline is None
    assert _parse(_entry(applicationDeadline=5))[0].deadline is None
    assert _parse(_entry(applicationLink="javascript:1"), _entry(applicationLink=None)) == []
    assert _parse(_entry(title=" "), "x", 3) == []
    twice = _parse(_entry(), _entry(title="Analyst"))
    assert len(twice) == 1
    plain = _parse(_entry(opportunityTypes=["Advising"], organization=None, salaryOriginal=4))[0]
    assert plain.organisation is None and plain.opp_type == "other" and plain.paid is None
    event = _parse(_entry(opportunityTypes=["Event"], title="Summer meetup"))[0]
    assert event.opp_type == "other" and event.type is OppType.EVENT
    mixed = _parse(_entry(opportunityTypes=["Event", "Internship"], title="Intern retreat"))[0]
    assert mixed.type is OppType.POSITION and mixed.opp_type == "internship"
    untyped = _parse(_entry(opportunityTypes=["Volunteer"], title="Summer intern"))[0]
    assert untyped.opp_type == "internship"
    paid = _parse(
        _entry(salaryOriginal="$20 per hour", causeAreas=["AI safety & policy"], skillSet=["Data"])
    )[0]
    assert paid.paid is True and paid.category == "ai_safety"
    assert {"AI safety", "data science"} <= set(paid.fields)
    unpaid = _parse(_entry(opportunityTypes=["Volunteer"], salaryOriginal="$5 stipend"))[0]
    assert unpaid.paid is None


@pytest.mark.parametrize("text", ["nope", "{}", '"x"'])
def test_unexpected_responses_are_source_failures(text: str) -> None:
    with pytest.raises(SourceFailure):
        parse_listing(text, SOURCE, TODAY)


def _client(
    answer: httpx.Response | str, robots: str = "User-agent: *\nDisallow:\n"
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, text=answer)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_collect_public_reads_the_list_once_and_reports_failures() -> None:
    items, failed, skipped = collect_public(_client(TEXT), [SOURCE], TODAY, delay=0)
    assert len(items) == len(_titled()) and failed == [] and skipped == []
    assert collect_public(_client(httpx.Response(500)), [SOURCE], TODAY, delay=0)[1] == [
        SOURCE.name
    ]
    blocked = _client(TEXT, robots="User-agent: *\nDisallow: /api\n")
    assert collect_public(blocked, [SOURCE], TODAY, delay=0)[1] == [SOURCE.name]
