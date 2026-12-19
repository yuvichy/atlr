"""The AISafety.com Data API collector (training, events, funding, student jobs; CC-BY 4.0).
Fixtures are invented records in the feeds' shape."""

import json
from datetime import date
from pathlib import Path

import pytest

from atelier.collectors.aisafety import (
    ATTRIBUTION,
    FEEDS,
    collect_aisafety,
    parse_feed,
)
from atelier.models import DeadlineKind, OppType, SourceFailure, make_id

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TODAY = date(2026, 12, 19)


def fixture(name: str) -> str:
    return (FIXTURES / f"aisafety_{name}.json").read_text(encoding="utf-8")


def feed(name: str):  # type: ignore[no-untyped-def]
    return next(f for f in FEEDS if f.endpoint == name)


def by_title(name: str) -> dict[str, object]:
    return {i.title: i for i in parse_feed(feed(name), fixture(name), TODAY)}


def test_feeds_are_the_public_v1_endpoints() -> None:
    assert [f.endpoint for f in FEEDS] == ["training", "events", "funding", "jobs"]
    assert all(f.url == f"https://aisafety.com/api/v1/{f.endpoint}" for f in FEEDS)
    assert all(f.source.startswith("AISafety.com ") for f in FEEDS)


def test_training_records_become_items() -> None:
    items = parse_feed(feed("training"), fixture("training"), TODAY)
    assert len(items) == 8
    quill = next(i for i in items if i.title == "Quill Research Fellowship: Summer 2027")
    assert quill.id == make_id("aisafety recEXAMPLE0000101")
    assert quill.type is OppType.POSITION and quill.opp_type == "fellowship"
    assert quill.deadline == date(2027, 1, 15) and quill.deadline_kind is DeadlineKind.UNCONFIRMED
    assert quill.source_urls == ("https://quill.example.org/fellowship/summer-2027",)
    assert quill.category == "ai_safety" and quill.verified == "unverified"
    assert quill.open_status == "open" and quill.first_year == "unclear"
    assert quill.paid is True and quill.sources == ("AISafety.com training",)
    assert quill.eligibility is not None and "Entry bar" in quill.eligibility
    assert quill.description and "AI safety" in quill.fields


def test_training_statuses_and_types() -> None:
    items = {i.title: i for i in parse_feed(feed("training"), fixture("training"), TODAY)}
    pretext = items["Draftwork: practise by writing"]
    assert pretext.paid is False and pretext.opp_type == "other"
    harrow = items["Harrow Intensive"]  # an evergreen program description: no current round
    assert harrow.open_status == "unknown" and harrow.cadence == "recurring (typically 3 weeks)"
    assert harrow.opp_type == "bootcamp" and harrow.deadline is None
    brightline = items["Brightline Fellowship: 2027"]
    assert brightline.open_status == "next_year"  # closed, recurring
    lasr = items["Coastline Safety Labs: Summer 2027"]
    assert lasr.open_status == "upcoming"  # not yet open


def test_events_use_the_application_date_when_there_is_one() -> None:
    items = {i.title: i for i in parse_feed(feed("events"), fixture("events"), TODAY)}
    sprint = items["Model Audit Research Sprint"]
    assert sprint.opp_type == "hackathon" and sprint.type is OppType.POSITION
    assert sprint.deadline == date(2027, 1, 20)
    conf = items["Example Forum on AI Policy 2027"]
    assert conf.opp_type == "conference_travel" and conf.deadline == date(2027, 2, 5)


def test_an_event_without_an_application_date_is_dated_by_its_start() -> None:
    raw = json.loads(fixture("events"))
    rec = dict(raw["data"][0], applicationsClose=None, type=["Talk"], startDate="2027-02-02")
    (item,) = parse_feed(feed("events"), json.dumps({"data": [rec]}), TODAY)
    assert item.type is OppType.EVENT and item.deadline == date(2027, 2, 2)
    assert item.opp_type == "other"


@pytest.mark.parametrize("host", [{"x": 1}, 3, ["Org"], "  ", None])
def test_a_non_text_event_host_is_no_organisation(host: object) -> None:
    # a non-text value would be saved to the state and make the next load set it aside
    raw = json.loads(fixture("events"))
    (item,) = parse_feed(
        feed("events"), json.dumps({"data": [dict(raw["data"][0], host=host)]}), TODAY
    )
    assert item.organisation is None


def test_an_event_host_is_trimmed_text() -> None:
    raw = json.loads(fixture("events"))
    rec = dict(raw["data"][0], host="  Example Sprints ")
    (item,) = parse_feed(feed("events"), json.dumps({"data": [rec]}), TODAY)
    assert item.organisation == "Example Sprints"


ODD = {"x": 1}
_TEXT_FIELDS = {
    "training": (
        "description",
        "mode",
        "location",
        "entryBar",
        "timeCommitment",
        "stipend",
        "typicalLength",
        "applicationStatus",
    ),
    "events": ("description", "mode", "location", "host", "applicationStatus"),
    "funding": ("description", "acceptingApplications", "applicationStatus", "grantSize"),
    "jobs": ("description", "summary", "organization", "minimumExperience", "location"),
}


@pytest.mark.parametrize("name", sorted(_TEXT_FIELDS))
def test_non_text_feed_fields_never_reach_an_item_as_text(name: str) -> None:
    # every saved text attribute stays clean text: no repr of a dict, no non-str value
    raw = json.loads(fixture(name))
    base = next(
        r
        for r in raw["data"]
        if name != "jobs" or "Internship" in r["roleType"]
        if name != "funding" or "Individuals" in r["whoCanApply"]
    )
    rec = dict(base, **{k: ODD for k in _TEXT_FIELDS[name]})
    if name == "funding":
        rec["whoCanApply"] = ["Individuals", ODD]
        rec["applicationStatus"] = "Applications open"
    (item,) = parse_feed(feed(name), json.dumps({"data": [rec]}), TODAY)
    for attr in ("organisation", "description", "eligibility", "cadence", "open_status"):
        value = getattr(item, attr)
        assert value is None or (isinstance(value, str) and "{" not in value), (attr, value)
    assert item.organisation is None
    assert item.description is None


def test_funding_who_can_apply_must_be_a_list_of_text() -> None:
    raw = json.loads(fixture("funding"))
    base = next(r for r in raw["data"] if "Individuals" in r["whoCanApply"])
    for who in ("Individuals", 3, {"Individuals": 1}, None):
        text = json.dumps({"data": [dict(base, whoCanApply=who)]})
        assert parse_feed(feed("funding"), text, TODAY) == []


def test_funding_open_to_individuals_only() -> None:
    items = {i.title: i for i in parse_feed(feed("funding"), fixture("funding"), TODAY)}
    assert "Example Foundation: Directed Grants" not in items  # invite only
    assert "Organisations-Only Safety Fund" not in items  # orgs only
    sunlight = items["Kestrel Microgrants"]
    assert sunlight.type is OppType.FUNDING and sunlight.opp_type == "grant"
    assert sunlight.open_status == "rolling" and sunlight.paid is True
    assert sunlight.eligibility is not None and "$2k" in sunlight.eligibility
    assert items["Lantern Grants for Long-Run AI"].open_status == "closed"
    stof = items["Wayfarer Transition Grants"]
    assert stof.deadline == date(2027, 1, 15) and stof.open_status == "open"


def test_jobs_keep_internships_only() -> None:
    items = parse_feed(feed("jobs"), fixture("jobs"), TODAY)
    assert {i.title for i in items} == {
        "Intern, Benchmark Operations",
        "Research Intern, Model Robustness",
    }
    intern = next(i for i in items if i.title.startswith("Research Intern"))
    assert intern.opp_type == "internship" and intern.organisation == "Example Labs"


@pytest.mark.parametrize(
    "text",
    ["not json", "[]", '{"data": {}}', '{"data": [3]}', '{"data": [{"id": "x"}]}'],
)
def test_a_malformed_feed_is_a_source_failure(text: str) -> None:
    with pytest.raises(SourceFailure):
        parse_feed(feed("training"), text, TODAY)


def test_a_record_without_a_usable_url_is_skipped() -> None:
    raw = json.loads(fixture("training"))
    raw["data"][0]["url"] = "javascript:alert(1)"
    items = parse_feed(feed("training"), json.dumps(raw), TODAY)
    assert len(items) == 7


def test_collect_reads_every_feed_and_reports_coverage() -> None:
    asked: list[tuple[str, str]] = []

    def fetch(name: str, url: str) -> str:
        asked.append((name, url))
        endpoint = url.rsplit("/", 1)[1]
        if endpoint == "jobs":
            raise SourceFailure("HTTP 503")
        return fixture(endpoint)

    items, failed, coverage = collect_aisafety(fetch, TODAY)
    assert [u for _, u in asked] == [f.url for f in FEEDS]
    assert failed == ["AISafety.com jobs"]
    assert len(items) == 8 + 2 + 3
    rows = {c.unit: c for c in coverage}
    assert (
        rows["AISafety.com training"].people == 8 and rows["AISafety.com training"].status == "ok"
    )
    assert rows["AISafety.com jobs"].status == "failed"
    assert ATTRIBUTION in rows["AISafety.com training"].note
