"""Grants from the NSF Award Search API and NIH RePORTER, read as whole lists (DESIGN 59). Every response is a fake shaped like
the real ones (checked 2026-12-17); names are synthetic; nothing touches the network."""

import copy
import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from atelier.enrich import grants as g
from atelier.enrich.grants import NIH_URL, NSF_URL, active_awards, collect_grants, grants_due
from atelier.models import Enrichment, Grant, Opportunity, OppType, make_opportunity

TODAY = date(2026, 12, 17)
FIXTURES = Path(__file__).parent / "fixtures"


def nsf_body() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "nsf_awards.json").read_text())
    return data


def nih_body() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "nih_projects.json").read_text())
    return data


def client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": "ua"})


def fixed(body: object, status: int = 200) -> httpx.Client:
    return client(lambda r: httpx.Response(status, json=body))


AZRA_NSF = Grant(
    "NSF",
    "Collaborative Research: Example Widgets at Scale",
    737081,
    date(2029, 12, 31),
    "https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000014",
)
AZRA_NIH = Grant(
    "NIH",
    "Example cells in example tissue",
    456789,
    date(2029, 3, 31),
    "https://reporter.nih.gov/project-details/90000001",
    2026,
)
EMPTY_NSF = {"response": {"metadata": {"totalCount": 0}, "award": []}}
EMPTY_NIH = {"meta": {"total": 0}, "results": []}


class Api:
    """Fake NSF + NIH answering from the fixtures, recording requests. TTIC's list is empty."""

    def __init__(self, nsf: Any = None, nih: Any = None) -> None:
        self.nsf = nsf or (lambda r: httpx.Response(200, json=nsf_body()))
        self.nih = nih or (lambda r: httpx.Response(200, json=nih_body()))
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if "nsf.gov" not in str(request.url):
            found: httpx.Response = self.nih(request)
        elif "Toyota" in str(request.url):
            found = httpx.Response(200, json=EMPTY_NSF)
        else:
            found = self.nsf(request)
        return found


def awards(api: Api, warnings: list[str] | None = None) -> g.Awards:
    return active_awards(
        client(api), TODAY, warnings=[] if warnings is None else warnings, sleep=lambda s: None
    )


def nsf_only(body: object) -> Api:
    return Api(
        nsf=lambda r: httpx.Response(200, json=body),
        nih=lambda r: httpx.Response(200, json=EMPTY_NIH),
    )


def nih_only(body: object) -> Api:
    return Api(
        nsf=lambda r: httpx.Response(200, json=EMPTY_NSF),
        nih=lambda r: httpx.Response(200, json=body),
    )


# ---- the two lists -----------------------------------------------------------------------


def test_the_whole_list_is_asked_for_never_a_person() -> None:
    api = Api()
    got = awards(api)
    assert got.complete
    assert got.by_name["azra example"] == (AZRA_NSF, AZRA_NIH)
    uchicago, ttic, nih = api.requests
    query = parse_qs(urlsplit(str(uchicago.url)).query)
    assert str(uchicago.url).startswith(NSF_URL)
    assert query["awardeeName"] == ['"University of Chicago"']
    assert query["expDateStart"] == ["12/17/2026"] and query["ActiveAwards"] == ["true"]
    assert "pdPIName" not in query
    assert "Toyota" in str(ttic.url)
    assert nih.method == "POST" and str(nih.url) == NIH_URL
    sent = json.loads(nih.content)
    assert "pi_names" not in sent["criteria"]
    assert sent["criteria"]["org_names_exact_match"] == [a.upper() for a in g.AWARDEES]
    assert sent["criteria"]["project_end_date"]["from_date"] == "2026-12-17"
    for request in api.requests:
        assert request.headers["User-Agent"] == "ua"
        assert b"@" not in request.content and "%40" not in str(request.url)


def test_nsf_awardee_variants_amount_fallback_and_bad_rows() -> None:
    body = nsf_body()
    first = body["response"]["award"][0]
    first["awardeeName"] = "The University of Chicago"
    del first["estimatedTotalAmt"]
    body["response"]["award"] = [
        first,
        dict(first, id="9000017", fundsObligatedAmt="n/a", title="No amount"),
        dict(
            first, id="9000020", estimatedTotalAmt="-5", fundsObligatedAmt="1e999999", title="Odd"
        ),
        dict(first, id="9000030", estimatedTotalAmt=7, title="Whole"),
        dict(first, id="9000031", estimatedTotalAmt=True, fundsObligatedAmt=None, title="Flag"),
        dict(first, id="not-a-number"),
        dict(first, id="9000018", expDate="2029-12-31"),
        dict(first, id="9000013", expDate="01/01/2020"),
        dict(first, id="9000019", title=""),
        dict(first, awardeeName=None),
        dict(first, title=7),
        dict(first, pdPIName=None),
        "junk",
    ]
    got = awards(nsf_only(body)).by_name["azra example"]
    assert [(a.title, a.amount) for a in got] == [
        ("Collaborative Research: Example Widgets at Scale", 500000),
        ("Whole", 7),
        ("Flag", None),
        ("No amount", None),
        ("Odd", None),
    ]


def test_lists_are_read_to_the_end_with_a_wait_before_every_page() -> None:
    one = nsf_body()["response"]["award"][0]
    row = nih_body()["results"][0]
    events: list[str] = []

    def nsf(request: httpx.Request) -> httpx.Response:
        offset = int(parse_qs(urlsplit(str(request.url)).query)["offset"][0])
        events.append(f"nsf {offset}")
        found = [dict(one, id=str(2700000 + offset + n)) for n in range(25 if offset < 25 else 3)]
        return httpx.Response(
            200, json={"response": {"metadata": {"totalCount": 28}, "award": found}}
        )

    def nih(request: httpx.Request) -> httpx.Response:
        offset = json.loads(request.content)["offset"]
        events.append(f"nih {offset}")
        size = 100 if offset == 0 else 2
        rows = [dict(row, core_project_num=f"C{offset + n}") for n in range(size)]
        return httpx.Response(200, json={"meta": {"total": 102}, "results": rows})

    got = active_awards(
        client(Api(nsf, nih)),
        TODAY,
        warnings=[],
        delay=2.5,
        sleep=lambda s: events.append(f"wait {s}"),
    )
    assert got.complete and len(got.by_name["azra example"]) == 28 + 102
    assert events == ["nsf 0", "wait 2.5", "nsf 25", "wait 2.5", "nih 0", "wait 2.5", "nih 100"]


def test_nih_one_award_per_core_project_and_bad_rows() -> None:
    body = nih_body()
    good = body["results"][0]
    good["principal_investigators"].insert(0, {"profile_id": 9, "full_name": "Zabryrk Sample"})
    body["results"] = [
        good,
        dict(good, fiscal_year=2020, project_title="An older year of it"),
        dict(good, core_project_num="R01X", award_amount="lots", project_num="P2"),
        dict(good, core_project_num="B", award_amount=True, fiscal_year="2026"),
        dict(good, core_project_num="R01Y", project_detail_url="http://evil.example/x"),
        dict(good, core_project_num="R01Z", project_end_date=None),
        dict(good, core_project_num="R01S", project_end_date="someday"),
        dict(good, core_project_num="R01O", project_end_date="2020-01-01"),
        dict(good, core_project_num="R01W", principal_investigators="x"),
        dict(good, core_project_num="R01U", principal_investigators=[]),
        dict(good, core_project_num="R01V", organization=None),
        dict(good, core_project_num=None, project_num=None, project_title="No number"),
        "junk",
    ]
    got = awards(nih_only(body)).by_name
    assert [(a.title, a.amount, a.fiscal_year) for a in got["azra example"]] == [
        ("Example cells in example tissue", 456789, 2026),
        ("No number", 456789, 2026),
        ("Example cells in example tissue", None, 2026),
        ("Example cells in example tissue", None, None),
    ]
    assert len(got["zabryrk sample"]) == 4  # every PI of a project has it


def test_nih_two_profiles_with_one_name_are_two_people_and_get_nothing() -> None:
    body = nih_body()
    twin = copy.deepcopy(body["results"][0])
    twin["core_project_num"] = "R01GM999999"
    twin["principal_investigators"][0]["profile_id"] = 222
    body["results"].append(twin)
    assert "azra example" not in awards(nih_only(body)).by_name


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ([], "not an object"),
        ({"response": "x"}, "no response object"),
        ({"response": {"award": "x"}}, "no award list"),
        ({"response": {"award": []}}, "no total"),
    ],
)
def test_a_malformed_nsf_list_is_not_complete(body: object, why: str) -> None:
    warnings: list[str] = []
    assert not awards(nsf_only(body), warnings).complete
    assert len(warnings) == 1 and why in warnings[0]


@pytest.mark.parametrize("body", [{"results": "x"}, {"meta": "x", "results": []}])
def test_a_malformed_nih_list_is_not_complete(body: object) -> None:
    warnings: list[str] = []
    assert not awards(nih_only(body), warnings).complete
    assert len(warnings) == 1 and warnings[0].startswith("NIH grants: stopped after 0 awards")


def test_a_page_is_asked_for_once_more_before_giving_up() -> None:
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("name not known")
        return httpx.Response(200, json=nih_body())

    warnings: list[str] = []
    assert awards(Api(nih=flaky), warnings).complete
    assert warnings == [] and calls["n"] == 2
    down = Api(nih=lambda r: httpx.Response(200, content=b"<html>"))
    assert not awards(down, warnings).complete and "invalid JSON" in warnings[0]


def test_a_list_longer_than_we_read_is_not_complete(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(g, "MAX_PAGES", 1)
    body = nsf_body()
    body["response"]["metadata"]["totalCount"] = 26
    warnings: list[str] = []
    assert not awards(nsf_only(body), warnings).complete
    assert "the list is longer" in warnings[0]


# ---- collect_grants ----------------------------------------------------------------------


def person(name: str, score: float = 1.0, **fields: Any) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=f"https://cs.example.edu/{name.lower().replace(' ', '-')}",
    )
    return replace(item, score=score, **fields)


def collect(api: Api, items: list[Opportunity]) -> tuple[list[Opportunity], list[str]]:
    warnings: list[str] = []
    out = collect_grants(client(api), items, TODAY, warnings=warnings, sleep=lambda s: None)
    return out, warnings


def test_everybody_is_checked_with_three_requests() -> None:
    """It was 2 requests a person and 60 people a run, so 2,372 stayed unknown (DESIGN 59)."""
    azra = person("Prof. Azra Example")
    others = [person(f"Zach Sample{'x' * n}", extras=Enrichment(h_index=n)) for n in range(200)]
    event = make_opportunity(type=OppType.EVENT, title="Azra Example talk", today=TODAY)
    api = Api()
    out, warnings = collect(api, [azra, *others, event])
    assert len(api.requests) == 3 and warnings == []
    assert out[0].extras == Enrichment(
        grants=(AZRA_NSF, AZRA_NIH), grants_checked=True, grants_checked_on=TODAY
    )
    checked = [o.extras.grants_checked_on for o in out[:-1] if o.extras is not None]
    assert checked == [TODAY] * 201
    assert out[1].extras is not None and out[1].extras.h_index == 0
    assert out[-1] is event


def test_nobody_to_ask_about_sends_nothing() -> None:
    event = make_opportunity(type=OppType.EVENT, title="A talk", today=TODAY)
    api = Api()
    assert collect(api, [event, person("Dr.")])[0][0] is event
    assert api.requests == []


def test_a_name_two_directory_people_share_gets_nothing() -> None:
    a1, a2 = person("Azra Example"), person("Azra  B. Example")
    listed = [replace(a, in_directory=True) for a in (a1, a2)]
    out, warnings = collect(Api(), listed)
    assert out == listed
    assert len(warnings) == 1 and "2 people share a name" in warnings[0]


def test_a_second_record_on_no_page_does_not_stand_in_the_way() -> None:
    listed = replace(person("Azra Example"), in_directory=True)
    copy_of = replace(person("Azra B. Example"), in_directory=False)
    out, warnings = collect(Api(), [copy_of, listed])
    assert warnings == [] and out[0] is copy_of
    assert out[1].extras is not None and out[1].extras.grants == (AZRA_NSF, AZRA_NIH)


def test_people_only_at_a_national_laboratory_stay_unknown() -> None:
    """The Department of Energy pays them, which neither list covers: never "none found"."""
    lab = person("Lee Reactor", departments=("Argonne", "Chicago Quantum Exchange (Argonne)"))
    both = person("Kit Reactor", departments=("Argonne", "Physics"))
    out, _ = collect(Api(), [lab, both])
    assert out[0].extras is None
    assert out[1].extras is not None and out[1].extras.grants_checked_on == TODAY


def test_after_a_failure_what_was_found_is_added_and_nobody_counts_as_checked() -> None:
    before = Enrichment(grants=(replace(AZRA_NIH, title="Known"),), grants_checked=True)
    api = Api(nih=lambda r: httpx.Response(500))
    azra, ben = person("Azra Example", extras=before), person("Zach Sample")
    out, warnings = collect(api, [azra, ben])
    assert len(warnings) == 1 and "NIH" in warnings[0] and "HTTP 500" in warnings[0]
    assert out[0].extras is not None and out[1].extras is not None
    assert [a.title for a in out[0].extras.grants] == ["Known", AZRA_NSF.title]
    assert out[0].extras.grants_checked and out[0].extras.grants_checked_on is None
    assert not out[1].extras.grants_checked


def test_grants_are_due_two_weeks_after_the_last_reading() -> None:
    def seen(day: date | None) -> list[Opportunity]:
        return [person("Azra Example"), person("Zach", extras=Enrichment(grants_checked_on=day))]

    assert grants_due([], TODAY) and grants_due(seen(None), TODAY)
    assert grants_due(seen(date(2026, 12, 3)), TODAY)
    assert not grants_due(seen(date(2026, 12, 4)), TODAY)
