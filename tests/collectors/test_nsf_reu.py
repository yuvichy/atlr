"""NSF REU sites from the NSF Award API, on invented responses with the API's printFields
(tests/fixtures/nsf_reu/)."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest

from atelier.collectors import nsf_reu
from atelier.collectors.nsf_reu import (
    MAX_PAGES,
    _hits,
    _is_site,
    _site_url,
    _started,
    _tidy,
    dedupe,
    parse_page,
)
from atelier.collectors.public import collect_public, load_sources
from atelier.models import DeadlineKind, OppType, SourceFailure

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "nsf_reu"
TODAY = date(2026, 12, 20)
SOURCE = next(
    s
    for s in load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    if s.name == "NSF REU sites"
)
PAGE1 = (FIX / "page1.json").read_text()
PAGE2 = (FIX / "page2.json").read_text()
EMPTY = json.dumps({"response": {"metadata": {"totalCount": 0}}})


def test_the_registry_reads_the_award_api_with_the_discipline_filter() -> None:
    assert SOURCE.url.startswith("https://api.nsf.gov/services/v1/awards.json?")
    assert (SOURCE.adapter, SOURCE.fetch, SOURCE.automation) == ("nsf_reu_api", "http", "auto")
    fields = dict(SOURCE.disciplines)
    assert {"machine learning", "mathematics", "physics"} <= set(fields)
    assert nsf_reu.API_PARSERS == {"nsf_reu_api": nsf_reu.nsf_reu_api}


def _titles(text: str) -> list[str]:
    rows, _, _ = parse_page(text, SOURCE, TODAY)
    return [i.title for i, _ in rows]


def test_page_keeps_relevant_sites_and_drops_centres_supplements_and_other_fields() -> None:
    assert _titles(PAGE1) == [
        "REU Site: Example Bridge Inspection with AI (EBIA)",
        "REU Site: Example Mathematics of Puzzles and Games",
        "REU Site: Example Neuroscience of Fish Schooling (ENFS)",
        "REU Site: Example Cognition of Everyday Memory (ECEM)",
        "REU Site: Example Fair Machine Learning (EFML)",
        "REU/RET Site: Example Optics and Physics for Teachers",
    ]  # not the two prairie soil awards (a field the filter does not list)
    assert _titles(PAGE2) == []  # a pond insect site, a river ice grant, a centre, a supplement


def test_a_site_becomes_an_undated_research_program_position() -> None:
    rows, count, total = parse_page(PAGE1, SOURCE, TODAY)
    assert (count, total) == (8, 12)
    ai = next(i for i, _ in rows if "EBIA" in i.title)
    assert ai.type is OppType.POSITION and ai.opp_type == "research_program"
    assert (ai.deadline, ai.deadline_kind, ai.evidence_quote) == (None, DeadlineKind.NONE, None)
    assert ai.organisation == "Example Technical Institute"
    assert ai.description is not None
    assert ai.description.startswith(
        "Example Technical Institute · Ashvale, OR · PI Ottilie J Brennock"
    )
    assert ai.restrictions == ("US citizens or permanent residents",)
    assert ai.eligibility == nsf_reu.ELIGIBILITY and ai.first_year == "unclear"
    assert ai.paid is None and ai.apply_url is None
    assert ai.source_urls == ("https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000101",)
    assert {"research", "REU", "machine learning"} <= set(ai.fields)
    assert ai.sources == ("NSF REU sites",)


def test_fields_follow_the_discipline_table() -> None:
    rows, _, _ = parse_page(PAGE1, SOURCE, TODAY)
    by = {i.title: set(i.fields) for i, _ in rows}
    assert "neuroscience" in by["REU Site: Example Neuroscience of Fish Schooling (ENFS)"]
    assert "mathematics" in by["REU Site: Example Mathematics of Puzzles and Games"]
    assert any("physics" in f for t, f in by.items() if "Physics" in t)


def test_without_disciplines_every_site_is_kept() -> None:
    everything = replace(SOURCE, disciplines=())
    rows, _, _ = parse_page(PAGE1, everything, TODAY)
    assert any("Prairie Soil Field" in i.title for i, _ in rows)
    assert any("Pond Insect" in i.title for i, _ in parse_page(PAGE2, everything, TODAY)[0])


@pytest.mark.parametrize(
    ("title", "site"),
    [
        ("REU Site: Foo", True),
        ("REU/RET Site: Foo", True),
        ("REU-Site: Foo", True),
        ("REU Accessible Information and Communication Technologies", True),
        ("LRAO/KBO Research Experience for Undergraduates", True),
        ("Research Infrastructure: REU Site: Foo", True),
        ("Collaborative Research: REU Site: Foo", True),
        ("Collaborative Research: REU: Example Tree-Ring Records", False),
        ("Example MRSEC", False),
    ],
)
def test_is_site(title: str, site: bool) -> None:
    assert _is_site(title) is site


def test_tidy_and_titles() -> None:
    assert _tidy("OHIO STATE UNIVERSITY, THE") == "The Ohio State University"
    assert _tidy("  Rutgers   University Newark ") == "Rutgers University Newark"
    rows, _, _ = parse_page(
        json.dumps(
            {
                "response": {
                    "metadata": {"totalCount": 1},
                    "award": [_award(title="Renewal: REU Site: Machine Learning")],
                }
            }
        ),
        SOURCE,
        TODAY,
    )
    assert rows[0][0].title == "REU Site: Machine Learning"


def _award(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "1",
        "title": "REU Site: Machine Learning",
        "awardeeName": "OHIO STATE UNIVERSITY, THE",
        "awardeeCity": "COLUMBUS",
        "awardeeStateCode": "OH",
        "pdPIName": "A B",
        "startDate": "01/02/2027",
        "abstractText": "",
    }
    return {**base, **over}


def _one(**over: object) -> tuple[list[tuple[nsf_reu.Opportunity, date]], int, int]:
    body = {"response": {"metadata": {"totalCount": 1}, "award": [_award(**over)]}}
    return parse_page(json.dumps(body), SOURCE, TODAY)


def test_host_place_and_missing_details() -> None:
    item = _one()[0][0][0]
    assert item.organisation == "The Ohio State University"
    assert item.description is not None and "Columbus, OH" in item.description
    bare = _one(awardeeName=None, awardeeCity=None, awardeeStateCode="OH", pdPIName=None)[0][0][0]
    assert bare.organisation == "NSF" and bare.description is not None
    assert "PI" not in bare.description and "OH" in bare.description


def test_site_url_stipend_and_odd_awards() -> None:
    abstract = (
        "Apply at https://etap.nsf.gov and see https://reu.example.edu/ml. Students receive a "
        "stipend."
    )
    item = _one(abstractText=abstract)[0][0][0]
    assert item.source_urls == ("https://reu.example.edu/ml",) and item.paid is True
    assert item.apply_url == "https://reu.example.edu/ml" and item.apply_source == "page"
    assert _one(id=5)[0] == [] and _one(title=5)[0] == []
    assert _one(abstractText=None)[0][0][0].paid is None


def test_site_url_skips_nsf_doi_and_private_hosts() -> None:
    text = (
        "https://www.nsf.gov/cise https://etap.nsf.gov https://www.nsfetap.org/ "
        "https://doi.org/10.1/x http://localhost/x http://epms.example.edu."
    )
    assert _site_url(text) == "http://epms.example.edu"
    assert _site_url("nothing here") is None


def test_abstract_needs_two_keywords_but_a_title_needs_one() -> None:
    words = ("machine learning", "neural network", "AI")
    assert _hits(words, "A neural network and machine learning") == 2
    assert _hits(words, "It is in the air") == 0 and _hits(words, "Use AI.") == 1
    assert _one(title="REU Site: Basket Weaving", abstractText="machine learning only")[0] == []
    two = _one(title="REU Site: Basket Weaving", abstractText="machine learning, neural network")
    assert "machine learning" in two[0][0][0].fields


def test_renewals_are_one_site_and_the_latest_award_wins() -> None:
    rows, _, _ = parse_page(PAGE1, replace(SOURCE, disciplines=()), TODAY)
    ecology = [i for i, _ in rows if "Prairie Soil Field" in i.title]
    assert len(ecology) == 2
    assert [i.title for i in dedupe(rows)].count(ecology[0].title) == 1
    kept = next(i for i in dedupe(rows) if "Prairie Soil Field" in i.title)
    assert kept.source_urls[0].endswith("9000108")  # started 2026-09-01, not 2023-06-15


def test_started_date_parsing() -> None:
    assert _started({"startDate": "11/01/2026"}) == date(2026, 11, 1)
    assert _started({"startDate": "soon"}) == date.min and _started({}) == date.min


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"response": 3}',
        '{"response": {"award": 3, "metadata": {"totalCount": 1}}}',
        '{"response": {"award": [{}], "metadata": {"totalCount": "x"}}}',
        '{"response": {"serviceNotification": [{"notificationType": "ERROR"}]}}',
        '{"other": 1}',
    ],
)
def test_unexpected_responses_are_source_failures(text: str) -> None:
    with pytest.raises(SourceFailure):
        parse_page(text, SOURCE, TODAY)


def _client(
    pages: dict[str, httpx.Response | str], robots: str = ""
) -> tuple[httpx.Client, list[httpx.URL]]:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404 if not robots else 200, text=robots)
        seen.append(request.url)
        answer = pages.get(request.url.params.get("offset", "1"), EMPTY)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, text=answer)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_collect_public_pages_by_offset_until_total_count() -> None:
    client, seen = _client({"1": PAGE1, "9": PAGE2})
    items, failed, skipped = collect_public(client, [SOURCE], TODAY, delay=0)
    assert failed == [] and skipped == []
    titles = [i.title for i in items]
    assert len(titles) == len(set(titles)) == 6
    assert [u.params["offset"] for u in seen] == ["1", "9"]  # stops at totalCount: no page 3
    assert seen[0].params["expDateStart"] == "12/20/2026"
    assert seen[0].params["keyword"] == '"REU Site"'


def test_paging_stops_at_an_empty_page_and_at_the_cap() -> None:
    page = json.loads(PAGE1)
    page["response"]["metadata"]["totalCount"] = 99
    client, seen = _client({"1": json.dumps(page)})  # page 2 is empty
    items, _, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(seen) == 2 and items
    page["response"]["metadata"]["totalCount"] = 10**6
    endless = {str(1 + 8 * n): json.dumps(page) for n in range(MAX_PAGES + 5)}
    client, seen = _client(endless)
    collect_public(client, [SOURCE], TODAY, delay=0)
    assert len(seen) == MAX_PAGES


def test_a_later_page_failing_keeps_what_was_read(caplog: pytest.LogCaptureFixture) -> None:
    client, _ = _client({"1": PAGE1, "9": httpx.Response(500)})
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert items and failed == [] and "page 2 failed" in caplog.text


def test_first_page_failure_and_robots_block_fail_the_source(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, _ = _client({"1": httpx.Response(500)})
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert items == [] and failed == [SOURCE.name] and "fetch failed" in caplog.text
    client, seen = _client({"1": PAGE1}, robots="User-agent: *\nDisallow: /services/\n")
    items, failed, _ = collect_public(client, [SOURCE], TODAY, delay=0)
    assert items == [] and failed == [SOURCE.name] and seen == []


def test_discipline_table_is_validated(tmp_path: Path) -> None:
    def load(extra: str) -> None:
        path = tmp_path / "s.toml"
        path.write_text(
            f'[[source]]\nname = "A"\nurl = "https://a.example.edu/api"\nkind = "position"\n{extra}'
        )
        load_sources(path)

    load('[source.disciplines]\nphysics = ["quantum"]\n')
    for bad in (
        "disciplines = 3\n",
        "[source.disciplines]\nphysics = []\n",
        '[source.disciplines]\nphysics = [""]\n',
        '[source.disciplines]\nphysics = "x"\n',
    ):
        with pytest.raises(ValueError, match="disciplines must"):
            load(bad)


def test_a_malformed_award_is_skipped_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    real = nsf_reu._item

    def odd(entry: dict[str, object], source: object, today: date) -> object:
        if entry.get("id") == "bad":
            raise TypeError("wrong-typed field")
        return real(entry, source, today)  # type: ignore[arg-type]

    monkeypatch.setattr(nsf_reu, "_item", odd)
    awards = [{"id": "bad", "title": "REU Site: X"}, {"id": "1", "title": "REU Site: Y"}]
    text = json.dumps({"response": {"award": awards, "metadata": {"totalCount": 2}}})
    rows, read, total = nsf_reu.parse_page(text, replace(SOURCE, disciplines=()), TODAY)
    assert (read, total) == (2, 2) and [r[0].title for r in rows] == ["REU Site: Y"]
