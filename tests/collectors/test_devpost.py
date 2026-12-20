"""Devpost hackathons from its public JSON listing, on invented responses in the API's shape
(tests/fixtures/devpost/)."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from atelier.collectors import devpost
from atelier.collectors.devpost import MAX_PAGES, parse_page, submission_end
from atelier.collectors.public import collect_public, load_sources
from atelier.models import DeadlineKind, OppType, SourceFailure

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "devpost"
TODAY = date(2026, 12, 20)
SOURCE = next(
    s
    for s in load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    if s.name == "Devpost hackathons"
)
PAGE1 = (FIX / "page1.json").read_text()
LAST = (FIX / "last_page.json").read_text()
EMPTY = json.dumps({"hackathons": [], "meta": {"total_count": 0}})


def test_the_registry_reads_the_api_not_the_walled_page() -> None:
    assert SOURCE.url == "https://devpost.com/api/hackathons?status[]=upcoming&status[]=open"
    assert (SOURCE.adapter, SOURCE.fetch, SOURCE.automation) == ("devpost_api", "http", "auto")
    assert devpost.API_PARSERS == {"devpost_api": devpost.devpost_api}


@pytest.mark.parametrize(
    ("text", "end"),
    [
        ("Oct 19 - Dec 29, 2026", date(2026, 12, 29)),
        ("Nov 16, 2026 - Jan 18, 2027", date(2027, 1, 18)),
        ("Dec 14 - 21, 2026", date(2026, 12, 21)),
        ("Mar 13, 2027", date(2027, 3, 13)),
        ("Feb 30, 2027", None),
        ("Foo 3, 2027", None),
        ("Dec 20 - 27", None),
        ("", None),
    ],
)
def test_submission_end(text: str, end: date | None) -> None:
    assert submission_end(text) == end


def test_first_page_maps_to_hackathon_events() -> None:
    items, total = parse_page(PAGE1, SOURCE, TODAY)
    assert total == 131 and len(items) == 3
    first = items[0]
    assert first.type is OppType.EVENT and first.opp_type == "hackathon"
    assert first.title.startswith("Relaywright 2026")
    assert first.source_urls == ("https://relaywright2026.devpost.com",)
    assert (first.deadline, first.deadline_kind) == (date(2026, 12, 29), DeadlineKind.REAL)
    assert first.evidence_quote == "Submission period: Oct 19 - Dec 29, 2026"
    assert first.organisation == "Example Cloud Co"
    assert first.description == "Online · $75,000 in prizes · by Example Cloud Co"
    assert {"hackathon", "software", "machine learning/ai", "enterprise"} <= set(first.fields)
    assert first.sources == ("Devpost hackathons",)


def test_in_person_event_without_prize_names_its_place() -> None:
    items, _ = parse_page(LAST, SOURCE, TODAY)
    assert items[0].description is not None
    assert items[0].description.startswith("Example College - Hall of Science")
    assert "prizes" not in items[0].description
    assert items[1].deadline == date(2027, 3, 13)


def test_entries_without_a_title_or_a_devpost_link_are_dropped_and_dates_are_optional() -> None:
    good = {"title": "X Hack", "url": "https://x.devpost.com/"}
    odd = {"title": "Y", "url": "https://evil.example.com/", "submission_period_dates": "x"}
    text = json.dumps(
        {"hackathons": [good, odd, {"url": "https://a.devpost.com/"}, {"title": 3}, 7]}
    )
    items, total = parse_page(text, SOURCE, TODAY)
    assert total is None and [i.title for i in items] == ["X Hack"]
    assert items[0].deadline is None and items[0].deadline_kind is DeadlineKind.NONE
    assert items[0].organisation == "Devpost" and items[0].description is None
    http = json.dumps({"hackathons": [{"title": "Z", "url": "http://z.devpost.com/"}]})
    assert parse_page(http, SOURCE, TODAY)[0] == []


@pytest.mark.parametrize("text", ["not json", "[]", '{"hackathons": 3}', '{"other": 1}'])
def test_unexpected_responses_are_source_failures(text: str) -> None:
    with pytest.raises(SourceFailure):
        parse_page(text, SOURCE, TODAY)


def _client(
    pages: dict[str, httpx.Response | str], robots: str = "User-agent: *\nDisallow:\n"
) -> tuple[httpx.Client, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        seen.append(request.url.query.decode())
        page = request.url.params.get("page", "1")
        answer = pages.get(page, EMPTY)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, text=answer)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_collect_public_pages_until_total_count_is_reached() -> None:
    page1 = json.loads(PAGE1)
    page1["meta"]["total_count"] = 5
    last = json.loads(LAST)
    last["meta"]["total_count"] = 5
    client, seen = _client({"1": json.dumps(page1), "2": json.dumps(last)})
    items, failed, skipped = collect_public(client, [SOURCE], TODAY, delay=0)
    assert [i.title for i in items][-1] == "Saltmarsh Hacks 2027" and len(items) == 5
    assert failed == [] and skipped == []
    assert len(seen) == 2 and seen[1].endswith("&page=2")  # stops at total_count: no page 3


def test_paging_stops_at_an_empty_page_and_at_the_cap() -> None:
    client, seen = _client({"1": PAGE1})  # total 131, but page 2 is empty
    items, _, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(items) == 3 and len(seen) == 2
    endless = json.loads(PAGE1)
    endless["meta"] = {}
    client, seen = _client({str(n): json.dumps(endless) for n in range(1, 60)})
    items, _, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(seen) == MAX_PAGES and len(items) == 3 * MAX_PAGES


def test_a_later_page_failing_keeps_what_was_read(caplog: pytest.LogCaptureFixture) -> None:
    client, _ = _client({"1": PAGE1, "2": httpx.Response(500)})
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(items) == 3 and failed == []
    assert "page 2 failed" in caplog.text


def test_first_page_failure_and_robots_block_fail_the_source(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, _ = _client({"1": httpx.Response(500)})
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert items == [] and failed == [SOURCE.name] and "fetch failed" in caplog.text
    client, seen = _client({"1": PAGE1}, robots="User-agent: *\nDisallow: /api/\n")
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert items == [] and failed == [SOURCE.name] and seen == []


def test_adapter_rules_are_checked_at_load(tmp_path: Path) -> None:
    def load(extra: str) -> None:
        path = tmp_path / "s.toml"
        path.write_text(
            '[[source]]\nname = "A"\nurl = "https://a.example.edu/api"\nkind = "event"\n'
            f'adapter = "devpost_api"\n{extra}'
        )
        load_sources(path)

    load("")  # automatic http source: fine
    with pytest.raises(ValueError, match="adapter must be"):
        load('automation = "manual"\n')
    with pytest.raises(ValueError, match="adapter must be"):
        load('selector_hint = "h2"\n')


def _one(entry: dict[str, object]) -> str:
    base = {
        "title": "T",
        "url": "https://x.devpost.com/",
        "submission_period_dates": "Mar 20, 2027",
    }
    return json.dumps({"hackathons": [{**base, **entry}], "meta": {"total_count": 1}})


@pytest.mark.parametrize(
    "url",
    ["https://devpost.com.evil.example/", "https://evildevpost.com/", "https://x.devpost.co/"],
)
def test_only_devpost_hosts_are_linked(url: str) -> None:
    assert parse_page(_one({"url": url}), SOURCE, TODAY)[0] == []


def test_a_subdomain_of_devpost_is_linked() -> None:
    assert len(parse_page(_one({}), SOURCE, TODAY)[0]) == 1


@pytest.mark.parametrize("loc", ["Chicago", 3, ["x"]])
def test_an_odd_location_shape_is_ignored_not_fatal(loc: object) -> None:
    items, _ = parse_page(_one({"displayed_location": loc}), SOURCE, TODAY)
    assert len(items) == 1


def test_a_malformed_hackathon_is_skipped_not_fatal() -> None:
    ok = {"title": "Fine", "url": "https://fine.devpost.com/"}
    bad = {"title": "Bad", "url": "https://bad.devpost.com/", "themes": 5}
    items, _ = parse_page(json.dumps({"hackathons": [bad, ok]}), SOURCE, TODAY)
    assert [i.title for i in items] == ["Fine"]


def test_an_unexpected_error_in_one_api_source_does_not_take_down_the_others(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from dataclasses import replace

    real = devpost.devpost_api

    def flaky(fetcher: object, source: object, today: date) -> list[object]:
        if getattr(source, "name", "") == "Odd":
            raise TypeError("boom")
        return real(fetcher, source, today)  # type: ignore[arg-type,return-value]

    monkeypatch.setitem(devpost.API_PARSERS, "devpost_api", flaky)
    odd = replace(SOURCE, name="Odd")
    client, _ = _client({"1": PAGE1})
    items, failed, _ = collect_public(client, [odd, SOURCE], TODAY, delay=0)
    assert failed == ["Odd"] and len(items) == 3
    assert "Odd" in caplog.text
