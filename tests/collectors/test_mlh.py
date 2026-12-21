"""MLH's hackathon season list, on invented responses in its shape (tests/fixtures/mlh/):
page 1 is the HTML with the Inertia payload, pages 2 and 3 the scroll JSON."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from atelier.collectors import mlh
from atelier.collectors.mlh import MAX_PAGES, parse_first, parse_more, start_day
from atelier.collectors.public import collect_public, load_sources
from atelier.models import DeadlineKind, OppType, SourceFailure

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "mlh"
TODAY = date(2026, 12, 21)
SOURCE = next(
    s
    for s in load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    if s.name == "MLH hackathons"
)
HTML = (FIX / "events.html").read_text()
PAGE2 = (FIX / "page2.json").read_text()
PAGE3 = (FIX / "page3.json").read_text()
LAST = json.dumps({"props": {"upcomingEvents": []}, "scrollProps": {}})


def test_registry_entry() -> None:
    assert SOURCE.url == "https://www.mlh.com/seasons/2027/events"
    assert (SOURCE.adapter, SOURCE.fetch, SOURCE.automation) == ("mlh_events", "http", "auto")
    assert mlh.API_PARSERS == {"mlh_events": mlh.mlh_events}


@pytest.mark.parametrize(
    ("starts", "shown", "day"),
    [
        (date(2027, 1, 16), "JAN 15 - 17", date(2027, 1, 15)),  # UTC timestamp is a day late
        (date(2027, 1, 30), "JAN 30 - FEB 01", date(2027, 1, 30)),
        (date(2027, 1, 1), "DEC 31 - JAN 02", date(2026, 12, 31)),
        (date(2027, 1, 8), "soon", date(2027, 1, 8)),
        (date(2027, 1, 8), None, date(2027, 1, 8)),
        (date(2027, 1, 8), "XXX 08", date(2027, 1, 8)),
        (date(2027, 1, 8), "FEB 30", date(2027, 1, 8)),
        (date(2027, 1, 8), "JUN 08", date(2027, 1, 8)),
    ],
)
def test_start_day(starts: date, shown: object, day: date) -> None:
    assert start_day(starts, shown) == day


def test_first_page_comes_from_the_html() -> None:
    events, version, nxt = parse_first(HTML, SOURCE)
    assert [e["name"] for e in events] == ["Maplefield Hacks 2027", "CodeHer+ 4", "RiverHacks"]
    assert len(version) == 40 and nxt == 2


def test_later_pages_come_from_the_scroll_json() -> None:
    events, nxt = parse_more(PAGE2, SOURCE)
    assert len(events) == 3 and nxt == 3
    assert parse_more(PAGE3, SOURCE)[1] is None


@pytest.mark.parametrize(
    "html",
    [
        "<html>nothing</html>",
        '<script data-page="app" type="application/json">nope</script>',
        '<script data-page="app" type="application/json">{"props": {}}</script>',
        (
            '<script data-page="app" type="application/json">{"version": 3, "props": '
            '{"upcomingEvents": []}}</script>'
        ),
    ],
)
def test_changed_first_page_is_a_source_failure(html: str) -> None:
    with pytest.raises(SourceFailure):
        parse_first(html, SOURCE)


@pytest.mark.parametrize("text", ["nope", "[]", "{}", '{"props": {"upcomingEvents": 3}}'])
def test_changed_scroll_json_is_a_source_failure(text: str) -> None:
    with pytest.raises(SourceFailure):
        parse_more(text, SOURCE)


def _client(
    more: dict[str, httpx.Response | str], robots: str = "User-agent: *\nDisallow:\n"
) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        seen.append(request)
        page = request.url.params.get("upcoming_page")
        if page is None:
            return httpx.Response(200, text=HTML)
        answer = more.get(page, LAST)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, text=answer)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_collect_public_reads_every_page_with_the_inertia_headers() -> None:
    client, seen = _client({"2": PAGE2, "3": PAGE3})
    items, failed, skipped = collect_public(client, [SOURCE], TODAY, delay=0)
    assert failed == [] and skipped == [] and len(items) == 8
    assert [r.url.params.get("upcoming_page") for r in seen] == [None, "2", "3"]
    assert "x-inertia" not in seen[0].headers
    assert (
        seen[1].headers["x-inertia"] == "true" and len(seen[1].headers["x-inertia-version"]) == 40
    )
    assert seen[1].headers["x-inertia-partial-data"] == "upcomingEvents"
    assert seen[1].headers["user-agent"] == "research-atelier/0.1"


def test_events_map_to_dated_hackathons() -> None:
    client, _ = _client({"2": PAGE2, "3": PAGE3})
    items, _, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    first = items[0]
    assert first.type is OppType.EVENT and first.opp_type == "hackathon"
    assert first.title == "Maplefield Hacks 2027"
    assert first.source_urls == ("https://maplefield.example.org",)
    assert (first.deadline, first.deadline_kind) == (date(2027, 1, 15), DeadlineKind.REAL)
    assert first.evidence_quote == "MLH lists the event on JAN 15 - 17 2027"
    assert first.description == "In person · Kingston, Ontario · JAN 15 - 17 · Hardware"
    assert first.organisation == "Major League Hacking" and first.paid is None
    assert {"hackathon", "software", "hardware"} <= set(first.fields)
    assert first.sources == ("MLH hackathons",) and first.apply_url == first.source_urls[0]
    codeher = next(i for i in items if i.title.startswith("CodeHer"))
    assert codeher.restrictions == ("Women Only",)


def _event(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "name": "X Hack",
        "slug": "x-hack-2027",
        "startsAt": "2027-02-01T10:00:00Z",
        "endsAt": "2027-02-02T10:00:00Z",
        "dateRange": "FEB 01 - 02",
        "websiteUrl": "https://x.example/?utm_source=mlh",
        "formatType": "digital",
        "customFields": {"hackathon_focus": ["Women Only", "AI"], "x": "y", "z": [3]},
        "organizationName": "Uni",
    }
    return {**base, **over}


def _page(*events: object) -> str:
    page = {"version": "v", "props": {"upcomingEvents": list(events)}, "scrollProps": {}}
    return f'<script data-page="app" type="application/json">{json.dumps(page)}</script>'


def _run(*events: object) -> list[object]:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=_page(*events))

    return collect_public(
        httpx.Client(transport=httpx.MockTransport(handler)), [SOURCE], TODAY, delay=0
    )[0]  # type: ignore[return-value]


def test_odd_events() -> None:
    (online,) = _run(_event())
    assert online.description == "Online · FEB 01 - 02 · Women Only, AI"  # type: ignore[attr-defined]
    assert online.restrictions == ("Women Only",) and online.organisation == "Uni"  # type: ignore[attr-defined]
    assert online.source_urls == ("https://x.example",)  # type: ignore[attr-defined]
    (bare,) = _run(
        _event(
            websiteUrl=None,
            dateRange=None,
            formatType="?",
            customFields=None,
            organizationName=None,
        )
    )
    assert bare.source_urls == ("https://www.mlh.com/events/x-hack-2027",)  # type: ignore[attr-defined]
    assert bare.evidence_quote is None and bare.description is None  # type: ignore[attr-defined]
    assert _run(_event(name=" "), _event(startsAt="x"), _event(startsAt=4), "x") == []
    assert _run(_event(endsAt="2026-12-01T00:00:00Z", startsAt="2026-11-30T00:00:00Z")) == []
    assert (
        _run(_event(websiteUrl="javascript:1", slug="Bad Slug"), _event(slug=None, websiteUrl=3))
        == []
    )
    assert len(_run(_event(), _event())) == 1
    (ongoing,) = _run(_event(startsAt="2026-12-20T10:00:00Z", endsAt="2026-12-22T10:00:00Z"))
    assert ongoing.deadline == date(2026, 12, 20)  # type: ignore[attr-defined]
    (no_end,) = _run(_event(endsAt=None))
    assert no_end.title == "X Hack"  # type: ignore[attr-defined]


def test_paging_stops_at_the_cap_and_a_later_failure_keeps_earlier_pages(
    caplog: pytest.LogCaptureFixture,
) -> None:
    endless = json.loads(PAGE2)
    endless["scrollProps"] = {"upcomingEvents": {"nextPage": 2}}
    client, seen = _client({str(n): json.dumps(endless) for n in range(2, 40)})
    collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(seen) == MAX_PAGES
    client, _ = _client({"2": httpx.Response(500)})
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(items) == 3 and failed == [] and "page 2 failed" in caplog.text


def test_first_page_failure_and_robots_fail_the_source() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        return (
            httpx.Response(200, text="User-agent: *\nDisallow:\n")
            if request.url.path == "/robots.txt"
            else httpx.Response(500)
        )

    client = httpx.Client(transport=httpx.MockTransport(broken))
    assert collect_public(client, [SOURCE], TODAY, delay=0)[1] == [SOURCE.name]
    client, seen = _client({}, robots="User-agent: *\nDisallow: /seasons\n")
    assert collect_public(client, [SOURCE], TODAY, delay=0)[1] == [SOURCE.name] and seen == []
