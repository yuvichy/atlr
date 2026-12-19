import copy
import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from atelier.collectors import reporter
from atelier.models import OppType, SourceFailure

FIXTURE = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "reporter_projects.json").read_text()
)
TODAY = date(2026, 12, 19)


def _client(handler: Any) -> httpx.Client:
    return reporter.make_client(transport=httpx.MockTransport(handler))


def _ok(body: Any = None) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body if body is not None else FIXTURE)

    return handler


def _run(client: httpx.Client, **kw: Any) -> tuple[list[Any], list[str]]:
    warnings: list[str] = []
    items = reporter.collect_reporter(client, TODAY, warnings=warnings, sleep=lambda s: None, **kw)
    return items, warnings


def test_fiscal_year_starts_in_october() -> None:
    assert reporter.fiscal_year(date(2026, 9, 30)) == 2026
    assert reporter.fiscal_year(date(2026, 10, 1)) == 2027


def test_people_from_fixture() -> None:
    items, warnings = _run(_client(_ok()))
    names = [i.title for i in items]
    assert "Perpetua N Mockett" not in names  # F32 fellowship: a trainee
    # Wendeline P Placeholder: untitled non-contact PI, left out (may be at another institution)
    assert names == [
        "Ambrose Testcase",
        "Bertram K Specimen-Lowe",
        "Corisande M. Sample",
        "Isidore Q. Exemplar",
        "Liesel R Dummy",
        "Ottilie Fixture",
    ]
    assert warnings == []
    exemplar = next(i for i in items if i.title == "Isidore Q. Exemplar")
    assert exemplar.type is OppType.LAB
    assert exemplar.origin == "reporter"
    assert exemplar.departments == ("Nutrition",)
    assert exemplar.sources == (reporter.SOURCE,)
    assert exemplar.source_urls[0].startswith("https://reporter.nih.gov/project-details/")
    assert exemplar.recent_works == ()  # NIH projects are grants, never papers
    assert exemplar.fields


def test_department_title_case_and_missing() -> None:
    items, _ = _run(_client(_ok()))
    ampersand = next(i for i in items if i.title == "Ottilie Fixture")
    assert ampersand.departments == ("Plant and Soil Sciences",)
    no_dept = next(i for i in items if i.title == "Liesel R Dummy")
    assert no_dept.departments == ()
    counts = reporter.by_department(items)
    assert counts["Nutrition"] == 1


def test_request_is_exact_org_two_fiscal_years_generic_agent() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=FIXTURE)

    _run(_client(handler))
    (request,) = seen
    body = json.loads(request.content)
    assert body["criteria"]["fiscal_years"] == [2026, 2027]
    assert "UNIVERSITY OF CHICAGO" in body["criteria"]["org_names_exact_match"]
    assert "org_names" not in body["criteria"]
    assert body["limit"] == 100
    assert request.headers["user-agent"] == "research-atelier/0.1"


def test_same_pi_merges_projects_and_picks_modal_department() -> None:
    data = copy.deepcopy(FIXTURE)
    first = data["results"][1]
    second = copy.deepcopy(first)
    second["project_num"] = "5R01XX000002-05"
    second["fiscal_year"] = 2027
    second["project_title"] = "Newer project"
    second["project_detail_url"] = "https://reporter.nih.gov/project-details/1"
    dup = copy.deepcopy(first)  # same project number in an older year: the newer year wins
    dup["fiscal_year"] = 2025
    data["results"] += [second, dup]
    for raw in (first, second, dup):
        raw["project_end_date"] = "2029-06-30T00:00:00Z"
    items, _ = _run(_client(_ok(data)))
    person = next(i for i in items if i.title == "Corisande M. Sample")
    assert person.extras is not None
    assert person.extras.grants[0].title == "Newer project"
    assert person.extras.grants[0].fiscal_year == 2027
    assert len(person.extras.grants) == 2
    assert len(person.source_urls) == 2


def test_nih_projects_become_dated_grants_not_recent_works() -> None:
    data = copy.deepcopy(FIXTURE)
    live = data["results"][1]
    live["project_end_date"] = "2028-08-31T00:00:00Z"
    live["award_amount"] = 412_000
    ended = copy.deepcopy(live)
    ended["project_num"] = "5R01XX000002-09"
    ended["project_title"] = "Finished project"
    ended["project_detail_url"] = "https://reporter.nih.gov/project-details/2"
    ended["project_end_date"] = "2026-01-31T00:00:00Z"
    odd = copy.deepcopy(live)
    odd["project_num"] = "5R01XX000002-03"
    odd["project_title"] = "No usable end"
    odd["project_detail_url"] = "https://reporter.nih.gov/project-details/3"
    odd["project_end_date"] = "someday"
    data["results"] += [ended, odd]
    items, _ = _run(_client(_ok(data)))
    person = next(i for i in items if i.title == "Corisande M. Sample")
    assert person.recent_works == ()
    assert person.extras is not None
    (grant,) = person.extras.grants  # ended and undated projects are no active grant
    assert grant.source == "NIH"
    assert grant.title == live["project_title"]
    assert grant.end == date(2028, 8, 31)
    assert grant.amount == 412_000
    assert grant.fiscal_year == live["fiscal_year"]
    assert grant.url == live["project_detail_url"]
    # every project page stays a source, active or not
    assert "https://reporter.nih.gov/project-details/2" in person.source_urls
    no_dept = next(i for i in items if i.title == "Liesel R Dummy")
    assert no_dept.extras is None  # no end date in the answer: no grant claimed


def test_request_asks_for_end_dates_and_amounts() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=FIXTURE)

    _run(_client(handler))
    fields = json.loads(seen[0].content)["include_fields"]
    assert "ProjectEndDate" in fields and "AwardAmount" in fields


def test_missing_terms_give_no_fields() -> None:
    data = copy.deepcopy(FIXTURE)
    data["results"][4]["pref_terms"] = None
    items, _ = _run(_client(_ok(data)))
    assert next(i for i in items if i.title == "Isidore Q. Exemplar").fields == ()


def test_trainee_titles_excluded() -> None:
    data = copy.deepcopy(FIXTURE)
    data["results"][0]["principal_investigators"][0]["title"] = "GRADUATE STUDENT"
    items, _ = _run(_client(_ok(data)))
    assert "Ottilie Fixture" not in [i.title for i in items]


def test_upper_case_names_are_title_cased() -> None:
    data = copy.deepcopy(FIXTURE)
    data["results"][0]["principal_investigators"][1]["full_name"] = "JUNE  HOLT"
    items, _ = _run(_client(_ok(data)))
    assert "June Holt" in [i.title for i in items]


def test_unusable_records_are_skipped_with_a_warning() -> None:
    data = copy.deepcopy(FIXTURE)
    data["results"] += ["nope", {"project_num": "R01"}]
    data["results"][0]["principal_investigators"] += [
        "x",
        {"profile_id": "7", "full_name": "No Id"},
        {"profile_id": 9, "full_name": "Dr."},
    ]
    items, warnings = _run(_client(_ok(data)))
    assert len(items) >= 5
    assert warnings == ["NIH RePORTER: skipped 2 unusable project records"]


def test_one_unusable_record_warns_in_singular() -> None:
    data = copy.deepcopy(FIXTURE)
    data["results"].append(3)
    _, warnings = _run(_client(_ok(data)))
    assert warnings == ["NIH RePORTER: skipped 1 unusable project record"]


def test_paging_waits_between_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reporter, "PAGE", 2)
    offsets: list[int] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        offsets.append(json.loads(request.content)["offset"])
        body = copy.deepcopy(FIXTURE)
        body["meta"]["total"] = 5
        return httpx.Response(200, json=body)

    warnings: list[str] = []
    reporter.collect_reporter(_client(handler), TODAY, warnings=warnings, sleep=sleeps.append)
    assert offsets == [0, 2, 4]
    assert sleeps == [1.0, 1.0]


def test_truncation_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reporter, "MAX_PAGES", 1)
    monkeypatch.setattr(reporter, "PAGE", 2)
    body = copy.deepcopy(FIXTURE)
    body["meta"]["total"] = 9
    _, warnings = _run(_client(_ok(body)))
    assert warnings == ["NIH RePORTER: truncated at 2 of 9 projects"]


def test_missing_total_counts_as_one_page() -> None:
    body = {"meta": {}, "results": FIXTURE["results"]}
    items, warnings = _run(_client(_ok(body)))
    assert items and warnings == []


@pytest.mark.parametrize("bad", [{"meta": {"total": 1}}, {"results": []}])
def test_malformed_first_page_raises(bad: Any) -> None:
    with pytest.raises(SourceFailure, match="malformed"):
        _run(_client(_ok(bad)))


def test_non_object_body_raises() -> None:
    with pytest.raises(SourceFailure, match="not an object"):
        _run(_client(_ok([1])))


def test_non_json_and_http_errors_raise() -> None:
    def text(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>")

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    def busy(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with pytest.raises(SourceFailure, match="invalid JSON"):
        _run(_client(text))
    with pytest.raises(SourceFailure, match="request failed"):
        _run(_client(boom))
    with pytest.raises(SourceFailure, match="HTTP 503"):
        _run(_client(busy))


def test_later_page_failure_keeps_earlier_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reporter, "PAGE", 2)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            body = copy.deepcopy(FIXTURE)
            body["meta"]["total"] = 9
            return httpx.Response(200, json=body)
        if calls["n"] == 2:
            return httpx.Response(500)
        return httpx.Response(200, json={"meta": {}, "results": "x"})

    items, warnings = _run(_client(handler))
    assert items
    assert warnings == ["NIH RePORTER: HTTP 500; stopped after 2 projects"]


def test_later_malformed_page_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reporter, "PAGE", 2)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            body = copy.deepcopy(FIXTURE)
            body["meta"]["total"] = 9
            return httpx.Response(200, json=body)
        return httpx.Response(200, json={"meta": {}, "results": "x"})

    items, warnings = _run(_client(handler))
    assert items
    assert warnings == ["NIH RePORTER: malformed page 2; stopped"]


def test_ids_are_stable_per_profile() -> None:
    first, _ = _run(_client(_ok()))
    again, _ = _run(_client(_ok()))
    assert [i.id for i in first] == [i.id for i in again]
    assert len({i.id for i in first}) == len(first)


def test_boilerplate_terms_are_dropped_and_rare_ones_kept() -> None:
    results = []
    for n in range(60):
        results.append(
            {
                "fiscal_year": 2026,
                "project_num": f"5R01XX{n:06d}-01",
                "project_title": f"Project {n}",
                "project_detail_url": f"https://reporter.nih.gov/project-details/{n}",
                "organization": {"org_name": "UNIVERSITY OF CHICAGO", "dept_type": "NEUROLOGY"},
                "principal_investigators": [
                    {"profile_id": n + 1, "full_name": f"Person{n} Example", "title": "PROFESSOR"}
                ],
                "pref_terms": f"Address;Zebrafish{n};Common{n % 5}",
            }
        )
    body = {"meta": {"total": 60}, "results": results}
    items, _ = _run(_client(_ok(body)))
    assert items[0].title == "Person0 Example"
    assert items[0].fields == ("Zebrafish0",)  # "Address" and the shared "Common" are boilerplate


def test_default_client_is_pinned_and_does_not_follow_redirects() -> None:
    client = reporter.make_client()
    assert client.follow_redirects is False
    assert isinstance(client._transport, httpx.HTTPTransport)
    pool = client._transport._pool  # type: ignore[attr-defined]
    assert type(pool._network_backend).__name__ == "PinnedBackend"


def test_redirect_is_a_failure_not_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/x"})

    with pytest.raises(SourceFailure, match="HTTP 302"):
        _run(_client(handler))


def test_declared_oversize_response_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reporter, "MAX_RESPONSE_BYTES", 100)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "101"}, content=b"{}")

    with pytest.raises(SourceFailure, match="larger than 100 bytes"):
        _run(_client(handler))


def test_undeclared_oversize_response_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reporter, "MAX_RESPONSE_BYTES", 100)

    def handler(request: httpx.Request) -> httpx.Response:
        chunks = iter([b'{"results": []}', b" " * 200])  # no Content-Length: a stream
        return httpx.Response(200, content=chunks)

    with pytest.raises(SourceFailure, match="larger than 100 bytes"):
        _run(_client(handler))


def test_total_byte_cap_stops_paging_and_keeps_earlier_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reporter, "PAGE", 2)
    size = len(json.dumps({**FIXTURE, "meta": {"total": 9}}).encode())
    monkeypatch.setattr(reporter, "MAX_TOTAL_BYTES", size + 10)
    body = {**FIXTURE, "meta": {"total": 9}}
    items, warnings = _run(_client(_ok(body)))
    assert items
    assert warnings == [
        f"NIH RePORTER: more than {size + 10} bytes in total; stopped after 2 projects"
    ]


def test_untitled_non_contact_pi_of_a_multi_pi_project_is_not_a_person() -> None:
    # collaborators from another institution on a UChicago-led project: no title, no contact
    data = copy.deepcopy(FIXTURE)
    data["results"][1]["principal_investigators"] += [
        {
            "profile_id": 5,
            "full_name": "Brisk T Outsider",
            "title": "",
            "is_contact_pi": False,
        },
        {"profile_id": 6, "full_name": "Nell  Partner", "is_contact_pi": False},
    ]
    names = [i.title for i in _run(_client(_ok(data)))[0]]
    assert "Brisk T Outsider" not in names and "Nell Partner" not in names
    assert "Wendeline P Placeholder" not in names  # the fixture's own untitled co-PI


def test_non_contact_pi_is_kept_when_also_contact_pi_elsewhere() -> None:
    data = copy.deepcopy(FIXTURE)
    other = copy.deepcopy(data["results"][1])
    other["project_num"] = "5R01XX000001-01"
    other["project_detail_url"] = "https://reporter.nih.gov/project-details/2"
    other["principal_investigators"] = [
        {"profile_id": 6, "full_name": "Nell Partner", "is_contact_pi": False},
        {"profile_id": 7, "full_name": "Lead Person", "is_contact_pi": True},
    ]
    lead = copy.deepcopy(other)
    lead["project_num"] = "5R01XX000002-01"
    lead["project_detail_url"] = "https://reporter.nih.gov/project-details/3"
    lead["principal_investigators"] = [
        {"profile_id": 6, "full_name": "Nell Partner", "is_contact_pi": True}
    ]
    data["results"] += [other, lead]
    assert "Nell Partner" in [i.title for i in _run(_client(_ok(data)))[0]]


def test_projects_of_other_organisations_are_ignored() -> None:
    data = copy.deepcopy(FIXTURE)
    foreign = copy.deepcopy(data["results"][1])
    foreign["organization"] = {"org_name": "UNIVERSITY OF COLORADO DENVER", "org_duns": ["1"]}
    foreign["principal_investigators"] = [
        {"profile_id": 9, "full_name": "Foreign Pi", "is_contact_pi": True, "title": "PROFESSOR"}
    ]
    ours_by_id = copy.deepcopy(foreign)  # name differs, but the UEI is the university's
    ours_by_id["organization"] = {"org_name": "CHICAGO MED", "org_ueis": ["ZUE9HKT2CLC9", 3]}
    ours_by_id["principal_investigators"][0].update(profile_id=10, full_name="Uei Pi")
    bad_ids = copy.deepcopy(foreign)
    bad_ids["organization"] = {"org_name": 4, "org_ueis": "ZUE9HKT2CLC9", "org_duns": None}
    bad_ids["principal_investigators"][0].update(profile_id=11, full_name="Bad Ids")
    data["results"] += [foreign, ours_by_id, bad_ids]
    items, warnings = _run(_client(_ok(data)))
    names = [i.title for i in items]
    assert "Foreign Pi" not in names and "Bad Ids" not in names
    assert "Uei Pi" in names
    assert warnings == []
