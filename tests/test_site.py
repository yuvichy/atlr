import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from atelier import site
from atelier.models import (
    LAB_FROM_PAGE,
    Contacts,
    Coverage,
    DatedWork,
    DeadlineClaim,
    DeadlineKind,
    DigestItem,
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    Quote,
    Status,
    make_opportunity,
)
from atelier.site import extras_json, write_site
from atelier.state import extras_from_json, profile_from_json

TODAY = date(2026, 12, 17)
NOW = datetime(2026, 12, 17, 9, 30, tzinfo=UTC)


def item(title: str, **kw: Any) -> Opportunity:
    changes = {
        k: kw.pop(k) for k in ("score", "maybe", "status", "new", "stale", "why_match") if k in kw
    }
    args: dict[str, Any] = {
        "type": OppType.FUNDING,
        "title": title,
        "today": TODAY,
        "source_urls": (f"https://college.uchicago.edu/{title.lower().replace(' ', '-')}",),
    }
    args.update(kw)
    return replace(make_opportunity(**args), **changes)


def sample() -> list[Opportunity]:
    return [
        item(
            "Real fellowship",
            deadline=date(2027, 1, 15),
            deadline_kind=DeadlineKind.REAL,
            score=3.0,
        ),
        item("Maybe grant", maybe=True, score=0.5),
        item(
            "Old deadline",
            deadline=date(2026, 10, 1),
            deadline_kind=DeadlineKind.REAL,
            status=Status.PAST,
        ),
        item("Hidden by me", status=Status.DISMISSED),
        item(
            "Vanished listing",
            deadline=date(2027, 2, 1),
            deadline_kind=DeadlineKind.UNCONFIRMED,
            stale=True,
        ),
        item("Unconfirmed undated", deadline_kind=DeadlineKind.UNCONFIRMED),
        item(
            "Jurek Doe",
            type=OppType.LAB,
            source_urls=("https://openalex.org/A123",),
            recent_works=("Paper one",),
            score=2.0,
        ),
    ]


def profile(**kw: Any) -> LabProfile:
    values: dict[str, Any] = {
        "lab_url": "https://quantum.uchicago.edu/lab",
        "summary": "Builds qubits. Also teaches.",
        "own_words": "We build better qubits.",
        "own_words_url": "https://quantum.uchicago.edu/lab/about",
        "tags": ("Quantum", "qubits"),
        "undergrad_quote": "Undergraduates are welcome to apply.",
        "undergrad_quote_url": "https://quantum.uchicago.edu/lab/join",
        "undergrad_policy": "welcomes",
        "strict_rule_quote": "Must be a junior or above.",
        "strict_rule_url": "https://quantum.uchicago.edu/lab/join",
        "checked": date(2026, 12, 1),
        "email": "prof@uchicago.edu",
    }
    values.update(kw)
    return LabProfile(**values)


def coverage() -> list[Coverage]:
    return [
        Coverage("Physics", "https://physics.uchicago.edu/people", "ok", 40, ""),
        Coverage("Computer Science", "https://cs.uchicago.edu/people", "failed", 0, "HTTP 503"),
    ]


def build(tmp_path: Path, items: list[Opportunity] | None = None, **kw: Any) -> Path:
    args: dict[str, Any] = {
        "coverage": [],
        "failed": [],
        "needs_check": [],
        "warnings": [],
        "out_dir": tmp_path,
        "now": NOW,
    }
    args.update(kw)
    return write_site(sample() if items is None else items, **args)


def load(tmp_path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    return data


def test_returns_index_and_writes_all_files(tmp_path: Path) -> None:
    index = build(tmp_path)
    assert index == tmp_path / "index.html"
    for name in (
        "index.html",
        "theme.js",
        "smart.js",
        "ds.js",
        "app.js",
        "style.css",
        "data.json",
        "data.js",
    ):
        assert (tmp_path / name).is_file(), name


def test_every_item_is_included(tmp_path: Path) -> None:
    build(tmp_path)
    titles = {i["title"] for i in load(tmp_path)["items"]}
    assert titles == {i.title for i in sample()}


def test_status_and_flags_are_kept(tmp_path: Path) -> None:
    build(tmp_path)
    by_title = {i["title"]: i for i in load(tmp_path)["items"]}
    assert by_title["Maybe grant"]["maybe"] is True
    assert by_title["Old deadline"]["status"] == "past"
    assert by_title["Hidden by me"]["status"] == "dismissed"
    assert by_title["Vanished listing"]["stale"] is True
    assert by_title["Jurek Doe"]["type"] == "lab"
    assert by_title["Jurek Doe"]["recent_works"] == ["Paper one"]


def test_failures_warnings_and_needs_check_are_listed(tmp_path: Path) -> None:
    build(
        tmp_path,
        failed=["openalex: timeout"],
        warnings=["state was corrupt"],
        needs_check=[("Handshake", "https://uchicago.joinhandshake.com")],
    )
    data = load(tmp_path)
    assert data["failed"] == ["openalex: timeout"]
    assert data["warnings"] == ["state was corrupt"]
    assert data["needs_check"] == [
        {"name": "Handshake", "url": "https://uchicago.joinhandshake.com"}
    ]


def test_dates_round_trip(tmp_path: Path) -> None:
    build(tmp_path)
    data = load(tmp_path)
    assert datetime.fromisoformat(data["generated_at"]) == NOW
    by_title = {i["title"]: i for i in data["items"]}
    real = by_title["Real fellowship"]
    assert date.fromisoformat(real["deadline"]) == date(2027, 1, 15)
    assert real["deadline_kind"] == "real"
    assert date.fromisoformat(real["first_seen"]) == TODAY
    assert date.fromisoformat(real["last_checked"]) == TODAY
    assert by_title["Unconfirmed undated"]["deadline"] is None
    assert by_title["Unconfirmed undated"]["deadline_kind"] == "unconfirmed"


def test_data_js_matches_json_and_escapes_script_close(tmp_path: Path) -> None:
    hostile = item("x </script><script>alert(1)</script> \u2028 café")
    build(tmp_path, [hostile])
    js = (tmp_path / "data.js").read_text(encoding="utf-8")
    prefix = "window.ATELIER_DATA = "
    assert js.startswith(prefix)
    assert js.endswith(";\n")
    assert "</" not in js
    assert js.isascii()
    body = js[len(prefix) : -2]
    assert json.loads(body) == load(tmp_path)
    assert json.loads(body)["items"][0]["title"].startswith("x </script><script>")


def test_control_and_format_characters_are_stripped(tmp_path: Path) -> None:
    sneaky = item(
        "Safe\u202etxt.exe\u200b title\x07",
        why_match="line\nbreak",
        restrictions=("US\u2066 only",),
        contact_email="a\u202e@uchicago.edu",
    )
    build(
        tmp_path,
        [sneaky],
        warnings=["warn\u202eing"],
        needs_check=[("Hand\u200bshake", "https://x")],
    )
    data = load(tmp_path)
    got = data["items"][0]
    assert got["title"] == "Safetxt.exe title"
    assert got["why_match"] == "line break"
    assert got["restrictions"] == ["US only"]
    assert got["contact_email"] == "a@uchicago.edu"
    assert data["warnings"] == ["warning"]
    assert data["needs_check"][0]["name"] == "Handshake"


def profiled_sample() -> list[Opportunity]:
    prof = item(
        "Azra Qubit",
        type=OppType.LAB,
        contact_url="https://physics.uchicago.edu/people/azra",
        score=0.9,
    )
    prof = replace(
        prof,
        departments=("Physics", "Chicago Quantum Exchange (Argonne)"),
        profile=profile(),
        in_directory=True,
    )
    return [*sample(), prof]


def test_output_is_deterministic_except_generated_at(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    build(a, profiled_sample(), coverage=coverage())
    build(
        b,
        list(reversed(profiled_sample())),
        coverage=list(reversed(coverage())),
        now=datetime(2027, 1, 1, tzinfo=UTC),
    )
    da, db = load(a), load(b)
    assert da.pop("generated_at") != db.pop("generated_at")
    assert da == db
    # byte-identical once generated_at is fixed
    build(b, list(reversed(profiled_sample())), coverage=list(reversed(coverage())))
    assert (a / "data.json").read_bytes() == (b / "data.json").read_bytes()
    assert (a / "data.js").read_bytes() == (b / "data.js").read_bytes()


def test_items_ordered_by_score_then_date_then_title(tmp_path: Path) -> None:
    items = [
        item("B", score=1.0),
        item("A", score=1.0),
        item("Later", score=1.0, deadline=date(2027, 3, 1)),
        item("Sooner", score=1.0, deadline=date(2027, 2, 1)),
        item("Top", score=5.0),
    ]
    build(tmp_path, items)
    assert [i["title"] for i in load(tmp_path)["items"]] == ["Top", "Sooner", "Later", "A", "B"]


def test_static_files_copied_from_repo_site(tmp_path: Path) -> None:
    build(tmp_path)
    for name in site.STATIC_FILES:
        assert (tmp_path / name).read_bytes() == (site.STATIC_DIR / name).read_bytes()


def test_writing_into_static_dir_keeps_static_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    static = tmp_path / "static"
    static.mkdir()
    for name in site.STATIC_FILES:
        (static / name).write_text(f"/* {name} */", encoding="utf-8")
    monkeypatch.setattr(site, "STATIC_DIR", static)
    index = build(tmp_path, out_dir=static)
    assert index == static / "index.html"
    assert (static / "app.js").read_text(encoding="utf-8") == "/* app.js */"
    assert (static / "data.json").is_file()


def test_static_site_security_basics() -> None:
    html = (site.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = "\n".join(
        (site.STATIC_DIR / name).read_text(encoding="utf-8")
        for name in ("app.js", "smart.js", "theme.js", "ds.js")
    )
    css = (site.STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert "Content-Security-Policy" in html
    assert "default-src 'none'" in html
    assert '<script src="data.js"></script>' in html
    # the smart-filter matcher loads before the app that uses it
    assert html.index('<script src="smart.js"></script>') < html.index('src="app.js"')
    assert html.index('<script src="ds.js"></script>') < html.index('src="app.js"')
    # the pinned appearance is applied by a tiny external script that runs first in <head>
    # (before the stylesheet and the data), because the CSP allows no inline script
    assert html.index('<script src="theme.js"></script>') < html.index('rel="stylesheet"')
    assert html.index('<script src="theme.js"></script>') < html.index('src="data.js"')
    assert "<script>" not in html
    for bad in ("innerHTML", "insertAdjacentHTML", "document.write", "outerHTML", "eval("):
        assert bad not in js, bad
    # the SVG namespace (ds.js, the sidebar's icons, v17) is a name, never fetched
    assert js.count('"http://www.w3.org/2000/svg"') == 1
    for text in (html, js.replace('"http://www.w3.org/2000/svg"', ""), css):
        assert "http://" not in text.replace("'http:'", "")
        assert "@import" not in text
        assert "fonts.googleapis" not in text


def test_payload_carries_coverage_sorted_by_unit(tmp_path: Path) -> None:
    build(tmp_path, coverage=coverage())
    assert load(tmp_path)["coverage"] == [
        {
            "note": "HTTP 503",
            "people": 0,
            "status": "failed",
            "unit": "Computer Science",
            "url": "https://cs.uchicago.edu/people",
        },
        {
            "note": "",
            "people": 40,
            "status": "ok",
            "unit": "Physics",
            "url": "https://physics.uchicago.edu/people",
        },
    ]


def test_departments_and_profile_are_serialised(tmp_path: Path) -> None:
    build(tmp_path, profiled_sample())
    by_title = {i["title"]: i for i in load(tmp_path)["items"]}
    azra = by_title["Azra Qubit"]
    assert azra["departments"] == ["Physics", "Chicago Quantum Exchange (Argonne)"]
    assert azra["in_directory"] is True
    got = azra["profile"]
    assert got["tags"] == ["Quantum", "qubits"]
    assert got["email"] == "prof@uchicago.edu"
    assert got["undergrad_policy"] == "welcomes"
    assert got["checked"] == "2026-12-01"
    # the profile round-trips through the state reader, dates included
    assert profile_from_json(got) == profile()
    assert by_title["Jurek Doe"]["profile"] is None
    assert by_title["Jurek Doe"]["departments"] == []


def test_every_item_carries_its_search_blob(tmp_path: Path) -> None:
    build(tmp_path, profiled_sample())
    by_title = {i["title"]: i for i in load(tmp_path)["items"]}
    blob = by_title["Azra Qubit"]["search_blob"]
    assert blob["tag"].startswith("quantum | qubits")
    assert blob["department"] == "physics | chicago quantum exchange argonne"
    assert "azra" not in json.dumps(blob)
    assert isinstance(by_title["Jurek Doe"]["search_blob"], dict)


def test_a_stub_profile_is_flagged_and_carries_no_check_date(tmp_path: Path) -> None:
    stub = replace(
        item("Cy Stub", type=OppType.LAB),
        profile=profile(summary=None, stub=True, checked=date(2000, 1, 1), one_liner="Qubit noise"),
    )
    build(tmp_path, [stub, *profiled_sample()])
    by_title = {i["title"]: i for i in load(tmp_path)["items"]}
    got = by_title["Cy Stub"]["profile"]
    assert got["stub"] is True
    assert got["checked"] is None
    assert got["one_liner"] == "Qubit noise"
    assert by_title["Azra Qubit"]["profile"]["stub"] is False
    assert by_title["Azra Qubit"]["profile"]["checked"] == "2026-12-01"


def test_an_uncited_departure_claim_is_never_published(tmp_path: Path) -> None:
    claimed = replace(
        item("Ed Claim", type=OppType.LAB),
        profile=profile(departure_claim="He has left UChicago."),
    )
    build(tmp_path, [claimed, *profiled_sample()])
    by_title = {i["title"]: i for i in load(tmp_path)["items"]}
    got = by_title["Ed Claim"]["profile"]
    assert "departure_claim" not in got and got["needs_review"] is True
    assert by_title["Azra Qubit"]["profile"]["needs_review"] is False
    assert "left UChicago" not in (tmp_path / "data.json").read_text()


def test_freshness_contract_fields_are_exported(tmp_path: Path) -> None:
    extras = Enrichment(
        grants=(Grant("NIH", "Rare events", None, date(2028, 1, 1), "https://r.example/1", 2027),),
        last_work_date=date(2026, 11, 3),
        last_work_year=2026,
        works_24mo=4,
        recent_works_dated=(DatedWork("A paper", date(2026, 11, 3), "https://doi.org/1"),),
        works_checked=date(2026, 12, 1),
    )
    quiet = replace(
        item("Di Quiet", type=OppType.LAB),
        extras=extras,
        research_active=False,
        status_note="no work since 2023",
    )
    build(tmp_path, [quiet])
    got = load(tmp_path)["items"][0]
    assert got["research_active"] is False
    assert got["status_note"] == "no work since 2023"
    assert got["extras"]["last_work_date"] == "2026-11-03"
    assert got["extras"]["works_24mo"] == 4
    work = {"title": "A paper", "date": "2026-11-03", "url": "https://doi.org/1"}
    assert got["extras"]["recent_works_dated"] == [work]
    # and in the words of the Research contract (enrich.facts.fill_facts)
    assert got["recent"] == [{"date": work["date"], "what": work["title"], "url": work["url"]}]
    assert got["checked_facts"] == {"recent": "2026-12-01"}
    assert got["extras"]["grants"][0]["fiscal_year"] == 2027


def test_profile_text_is_cleaned(tmp_path: Path) -> None:
    sneaky = replace(
        item("Bo", type=OppType.LAB),
        departments=("Neuro\u202ebiology",),
        profile=profile(summary="Line\nbreak\u200b here", tags=("A\u2066I",)),
    )
    build(tmp_path, [sneaky])
    got = load(tmp_path)["items"][0]
    assert got["departments"] == ["Neurobiology"]
    assert got["profile"]["summary"] == "Line break here"
    assert got["profile"]["tags"] == ["AI"]


def test_coverage_text_is_cleaned(tmp_path: Path) -> None:
    build(tmp_path, coverage=[Coverage("Ma\u202eth", "https://x", "empty", 0, "no\nrows")])
    row = load(tmp_path)["coverage"][0]
    assert row["unit"] == "Math"
    assert row["note"] == "no rows"


# ---- enrichment (Task 10d) ----------------------------------------------------------------


def test_payload_serialises_extras_and_round_trips() -> None:
    extras = Enrichment(
        title="Professor of Examples",
        h_index=12,
        citations=3456,
        grants=(Grant("NSF", "Widgets", 1000, date(2028, 1, 1), "https://nsf.example.gov/1"),),
        grants_checked=True,
        awards=(Quote("Example Prize", "https://cs.example.edu/azra"),),
        similar=("s1",),
        collaborators=("c1",),
        talks=("t1",),
        funding_routes=("f1",),
        digest=(DigestItem("A relevant talk.", "https://events.example.edu/1"),),
        prestige=0.55,
        prestige_parts=(("h-index", 0.25, "h-index 12 (100th pct)"), ("title", 0.1, "x (full)")),
    )
    rich = replace(item("Azra Example", type=OppType.LAB), extras=extras)
    dirty = replace(
        item("Zach Sample", type=OppType.LAB),
        extras=Enrichment(digest=(DigestItem("Hi\u202ethere\u200b", "https://x.example.edu/"),)),
    )
    bare = item("Plain fellowship")
    payload = site.build_payload(
        [rich, dirty, bare], coverage=[], failed=[], needs_check=[], warnings=[], now=NOW
    )
    by_title = {i["title"]: i for i in payload["items"]}
    got = by_title["Azra Example"]["extras"]
    assert got == extras_json(extras)
    assert got["prestige_parts"][0] == ["h-index", 0.25, "h-index 12 (100th pct)"]
    assert extras_from_json(json.loads(site.data_js(payload).split(" = ", 1)[1][:-2])["items"][0]["extras"]) == extras  # fmt: skip
    assert by_title["Zach Sample"]["extras"]["digest"][0]["text"] == "Hithere"
    assert by_title["Plain fellowship"]["extras"] is None
    assert extras_json(None) is None


def test_payload_lists_each_items_former_ids() -> None:
    moved = replace(item("Azra Example", type=OppType.LAB), former_ids=("a" * 16, "b" * 16))
    payload = site.build_payload(
        [moved, item("Plain")], coverage=[], failed=[], needs_check=[], warnings=[], now=NOW
    )
    by_title = {i["title"]: i for i in payload["items"]}
    assert by_title["Azra Example"]["former_ids"] == ["a" * 16, "b" * 16]
    assert by_title["Plain"]["former_ids"] == []


def test_payload_lists_disagreeing_deadline_claims() -> None:
    claim = DeadlineClaim(date(2027, 1, 29), DeadlineKind.REAL, "Jan 29", "https://a.edu/", "A")
    payload = site.build_payload(
        [replace(item("Commons"), deadline_claims=(claim,)), item("Plain")],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=NOW,
    )
    by_title = {i["title"]: i for i in payload["items"]}
    assert by_title["Commons"]["deadline_claims"] == [
        {
            "deadline": "2027-01-29",
            "kind": "real",
            "quote": "Jan 29",
            "url": "https://a.edu/",
            "source": "A",
        }
    ]
    assert by_title["Plain"]["deadline_claims"] == []


def test_payload_maps_each_marked_link_to_its_status() -> None:
    """Additive and backward compatible: old pages ignore the key; every item has one."""
    marked = replace(
        item("Azra Example", type=OppType.LAB),
        link_status=(("https://a.edu/x", "broken"), ("https://lab.org/", "bot_blocked")),
    )
    payload = site.build_payload(
        [marked, item("Plain")], coverage=[], failed=[], needs_check=[], warnings=[], now=NOW
    )
    by_title = {i["title"]: i for i in payload["items"]}
    assert by_title["Azra Example"]["link_status"] == {
        "https://a.edu/x": "broken",
        "https://lab.org/": "bot_blocked",
    }
    assert by_title["Plain"]["link_status"] == {}


def test_unverified_people_come_last_in_the_payload(tmp_path: Path) -> None:
    items = [
        replace(item("Unverified", score=5.0), faculty_status="unverified"),
        replace(item("Adjunct", score=5.0), faculty_status="adjunct", faculty_note="adjunct"),
        item("Low", score=0.1),
        replace(item("Listed", score=1.0), faculty_status="core"),
    ]
    build(tmp_path, items)
    rows = load(tmp_path)["items"]
    assert [i["title"] for i in rows] == ["Listed", "Low", "Adjunct", "Unverified"]
    assert rows[2]["faculty_status"] == "adjunct" and rows[2]["faculty_note"] == "adjunct"
    assert rows[1]["faculty_status"] is None


@pytest.mark.parametrize(
    "lab,profile_lab,expected",
    [
        ("http://127.0.0.1:8000/lab", None, None),  # loopback from a page
        ("https://lab.internal/azra", None, None),  # internal name
        ("https://quantum.uchicago.edu:8443/lab", None, None),  # explicit port
        ("https://quantum.uchicago.edu/lab", None, "https://quantum.uchicago.edu/lab"),
        (
            "http://10.0.0.5/",
            "https://quantum.uchicago.edu/lab",
            "https://quantum.uchicago.edu/lab",
        ),
    ],
)
def test_lab_link_on_the_page_must_pass_public_url(
    lab: str, profile_lab: str | None, expected: str | None
) -> None:
    base = item("Lab opening")
    contacts = Contacts(lab_url=lab, lab_status=LAB_FROM_PAGE, checked=TODAY)
    entry = replace(base, contacts=contacts, profile=profile(lab_url=profile_lab))
    assert site.lab_url(entry) == expected
    assert site._item_json(entry)["lab_url"] == expected


def test_item_json_drops_a_profile_lab_link_that_fails_public_url() -> None:
    # The page reads profile.lab_url directly, so an unsafe one must not reach the JSON at all.
    base = item("Lab opening")
    entry = replace(base, profile=profile(lab_url="http://127.0.0.1:8080/admin"))
    out = site._item_json(entry)
    assert out["profile"]["lab_url"] is None
    assert out["lab_url"] is None
