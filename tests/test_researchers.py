"""The research signal and the researchers-only view (atelier.researchers)."""

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from atelier import researchers as r
from atelier.enrich.contacts import Entry
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_SEARCH,
    Contacts,
    DatedWork,
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    make_opportunity,
)
from atelier.profile import Researchers

TODAY = date(2026, 12, 19)
CONFIG = Researchers()


def person(name: str, **kw: object) -> Opportunity:
    slug = name.split()[-1].lower()
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=f"https://dept.uchicago.edu/{slug}",
    )
    return replace(item, **kw)  # type: ignore[arg-type]


READ = Contacts(page_read=True, checked=TODAY)


def entry(contacts: Contacts = READ, works: int | None = 0) -> Entry:
    return Entry(contacts, works=works, works_checked=TODAY if works is not None else None)


def test_since_year() -> None:
    assert r.since_year(TODAY, CONFIG) == 2024
    assert r.since_year(TODAY, Researchers(recent_years=1)) == 2026


def test_each_signal() -> None:
    lab = replace(READ, lab_url="https://lab.example", lab_status=LAB_FROM_PAGE)
    grant = Grant("NIH", "Engines", 1000, date(2028, 1, 1), "https://reporter.nih.gov/x")
    cases = [
        (person("A B"), entry(works=3), ("3 works since 2024 (OpenAlex)",)),
        (person("A B", recent_works=("w1", "w2")), None, ("2 recent works listed",)),
        (person("A B"), entry(lab, works=None), ("lab page: https://lab.example",)),
        (
            person("A B", profile=_profile("https://prof-lab.example")),
            None,
            ("lab page: https://prof-lab.example",),
        ),
        (
            person("A B", extras=Enrichment(grants=(grant,))),
            None,
            ("active NIH grant: Engines",),
        ),
        (
            person("A B"),
            entry(replace(READ, research_text=True), works=None),
            ("profile describes research",),
        ),
    ]
    for item, cached, evidence in cases:
        assert r.research_signal(item, cached, CONFIG, TODAY) == (True, evidence)


def _profile(lab: str) -> LabProfile:
    return LabProfile(
        lab_url=lab,
        summary=None,
        own_words=None,
        own_words_url=None,
        tags=(),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=TODAY,
    )


def test_false_only_when_every_check_answered() -> None:
    assert r.research_signal(person("A B"), entry(works=1), CONFIG, TODAY) == (False, ())
    # OpenAlex unknown, page unread, or nothing cached: unknown.
    assert r.research_signal(person("A B"), entry(works=None), CONFIG, TODAY) == (None, ())
    unread = entry(Contacts(checked=TODAY), works=1)
    assert r.research_signal(person("A B"), unread, CONFIG, TODAY) == (None, ())
    assert r.research_signal(person("A B"), None, CONFIG, TODAY) == (None, ())


QUIET = "no OpenAlex work since 2024"


def test_quiet_when_openalex_answered_with_no_work_in_the_window() -> None:
    # OpenAlex answered with nothing since 2024: quiet, whether or not the page was read
    assert r.research_signal(person("A B"), entry(works=0), CONFIG, TODAY) == (False, (QUIET,))
    unread = entry(Contacts(checked=TODAY), works=0)
    assert r.research_signal(person("A B"), unread, CONFIG, TODAY) == (False, (QUIET,))
    # the yearly counts answered: last work in 2023
    stats = Enrichment(works_24mo=0, last_work_year=2023)
    assert r.research_signal(person("A B", extras=stats), None, CONFIG, TODAY) == (
        False,
        (QUIET,),
    )
    never = Enrichment(works_24mo=0)
    assert r.research_signal(person("A B", extras=never), None, CONFIG, TODAY)[0] is False


def test_quiet_keeps_its_other_evidence_so_the_person_stays_visible() -> None:
    lab = replace(READ, lab_url="https://lab.example", lab_status=LAB_FROM_PAGE)
    linked = person("A B", source_urls=("https://openalex.org/A1",))
    got = r.research_signal(linked, entry(lab, works=0), CONFIG, TODAY)
    assert got == (False, (QUIET, "lab page: https://lab.example"))
    roster_url = "https://cns.uchicago.edu/program/faculty"
    roster = person("A B", source_urls=("https://openalex.org/A1", roster_url))
    got = r.research_signal(roster, entry(works=0), CONFIG, TODAY)
    assert got == (False, (QUIET, f"on a research roster: {roster_url}"))


def test_a_name_search_zero_never_overrides_other_research_evidence() -> None:
    # no linked OpenAlex author: the count came from a name search (it can hit a split
    # same-name record), so a verified lab page or profile research wording wins
    lab = replace(READ, lab_url="https://lab.example", lab_status=LAB_FROM_PAGE)
    got = r.research_signal(person("A B"), entry(lab, works=0), CONFIG, TODAY)
    assert got == (True, ("lab page: https://lab.example",))
    text = replace(READ, research_text=True)
    got = r.research_signal(person("A B"), entry(text, works=0), CONFIG, TODAY)
    assert got == (True, ("profile describes research",))
    # a weak signal alone stays unknown, as before
    roster = person("A B", source_urls=("https://cns.uchicago.edu/program/faculty",))
    assert r.research_signal(roster, entry(works=0), CONFIG, TODAY)[0] is None
    # the yearly counts of a linked author still say quiet
    stats = Enrichment(works_24mo=0, last_work_year=2023)
    got = r.research_signal(person("A B", extras=stats), entry(lab, works=0), CONFIG, TODAY)
    assert got == (False, (QUIET, "lab page: https://lab.example"))


def test_dated_work_in_the_last_24_months_is_active() -> None:
    fresh = Enrichment(
        last_work_date=date(2025, 3, 2),
        last_work_year=2025,
        works_24mo=1,
        recent_works_dated=(DatedWork("P", date(2025, 3, 2)),),
    )
    got = r.research_signal(person("A B", extras=fresh), entry(works=0), CONFIG, TODAY)
    assert got == (True, ("last work Mar 2025 (OpenAlex)",))
    counted = Enrichment(works_24mo=3, last_work_year=2026)
    assert r.research_signal(person("A B", extras=counted), None, CONFIG, TODAY) == (
        True,
        ("3 works in the last 24 months (OpenAlex)",),
    )


def test_old_dated_work_is_neither_fresh_nor_quiet() -> None:
    # last work 2024-06 (30 months ago) and nothing counted since: inside the 3-year window
    old = Enrichment(last_work_date=date(2024, 6, 1), last_work_year=2024, works_24mo=0)
    assert r.research_signal(person("A B", extras=old), None, CONFIG, TODAY) == (None, ())
    assert r.research_signal(person("A B", extras=old), entry(works=None), CONFIG, TODAY) == (
        None,
        (),
    )


def test_an_active_grant_outranks_quiet_and_an_ended_one_does_not_count() -> None:
    live = Grant("NIH", "Engines", None, date(2027, 1, 1), "https://reporter.nih.gov/x", 2026)
    ended = replace(live, title="Old", end=date(2026, 1, 1))
    item = person("A B", extras=Enrichment(grants=(live,), works_24mo=0))
    assert r.research_signal(item, entry(works=0), CONFIG, TODAY) == (
        True,
        ("active NIH grant: Engines",),
    )
    item = person("A B", extras=Enrichment(grants=(ended,), works_24mo=0))
    assert r.research_signal(item, entry(works=0), CONFIG, TODAY) == (False, (QUIET,))


def test_an_ai_profile_that_describes_a_research_program_keeps_but_never_activates() -> None:
    # shape: AI summary of the lab, no lab link, one work since 2024. Research words are
    # common in any summary, so this keeps the person on the site (evidence) without
    # marking them active (None, not True)
    described = replace(
        _profile(""),
        lab_url=None,
        summary="Runs a modeling and computational neuroscience group that models memory.",
    )
    item = person("A B", profile=described, recent_works=("One paper",))
    got = r.research_signal(item, entry(works=1), CONFIG, TODAY)
    assert got == (None, ("AI profile describes research",))
    kept, moved = r.researchers_only(
        [replace(item, research_active=got[0], research_evidence=got[1], contacts=READ)],
        set(),
        CONFIG,
        [],
    )
    assert moved == [] and len(kept) == 1
    # a stub (one-liner from paper titles only) or a summary without research words: no
    stub = replace(described, stub=True)
    assert r.research_signal(replace(item, profile=stub), entry(works=1), CONFIG, TODAY)[0] is False
    bare = replace(described, summary="Teaches the core sequence and builds tools.")
    assert r.research_signal(replace(item, profile=bare), entry(works=1), CONFIG, TODAY)[0] is False
    teaching = replace(
        described, summary="A teaching-focused professor; her earlier research built models."
    )
    got = r.research_signal(replace(item, profile=teaching), entry(works=1), CONFIG, TODAY)
    assert got[0] is False
    liner = replace(described, summary=None, one_liner="Spiking network models of memory")
    got = r.research_signal(replace(item, profile=liner), entry(works=1), CONFIG, TODAY)
    assert got == (None, ("AI profile describes research",))
    # a lab link or research text on their own page still makes them active, as before
    lab = replace(READ, lab_url="https://lab.example", lab_status=LAB_FROM_PAGE)
    got = r.research_signal(item, entry(lab, works=1), CONFIG, TODAY)
    assert got == (True, ("lab page: https://lab.example", "AI profile describes research"))
    off = Researchers(profile_text_counts=False)
    assert r.research_signal(item, entry(works=1), off, TODAY)[0] is False


def test_a_research_roster_listing_counts_and_keeps_the_person() -> None:
    listed = person(
        "A B",
        source_urls=("https://profiles.uchicago.edu/x", "https://cns.uchicago.edu/program/faculty"),
    )
    got = r.research_signal(listed, entry(works=1), CONFIG, TODAY)
    assert got == (None, ("on a research roster: https://cns.uchicago.edu/program/faculty",))
    # a name-search zero leaves a listed person unknown; a linked author's zero is quiet
    assert r.research_signal(listed, entry(works=0), CONFIG, TODAY)[0] is None
    listed = replace(listed, source_urls=(*listed.source_urls, "https://openalex.org/A1"))
    quiet = r.research_signal(listed, entry(works=0), CONFIG, TODAY)
    assert quiet == (
        False,
        (QUIET, "on a research roster: https://cns.uchicago.edu/program/faculty"),
    )
    kept, moved = r.researchers_only(
        [replace(listed, research_active=quiet[0], research_evidence=quiet[1], contacts=READ)],
        set(),
        CONFIG,
        [],
    )
    assert moved == [] and len(kept) == 1


def test_switched_off_signals_and_search_hits_do_not_count() -> None:
    off = Researchers(lab_page_counts=False, profile_text_counts=False, grant_counts=False)
    lab = replace(READ, lab_url="https://lab.example", lab_status=LAB_FROM_PAGE, research_text=True)
    grant = Grant("NSF", "T", None, date(2028, 1, 1), "https://nsf.gov/x")
    item = person("A B", extras=Enrichment(grants=(grant,)))
    assert r.research_signal(item, entry(lab, works=1), off, TODAY) == (False, ())
    found = replace(READ, lab_url="https://lab.example", lab_status=LAB_FROM_SEARCH)
    assert r.research_signal(person("A B"), entry(found, works=1), CONFIG, TODAY) == (False, ())


def test_mark_research_sets_fields_on_people_only() -> None:
    program = make_opportunity(type=OppType.FUNDING, title="Fund", today=TODAY)
    active = person("Ada Lovelace")
    quiet = person("Grace Hopper")
    unknown = person("Kat Johnson", contact_url=None)
    cache = {
        "https://dept.uchicago.edu/lovelace": entry(works=5),
        "https://dept.uchicago.edu/hopper": entry(works=0),
    }
    got = r.mark_research([program, active, quiet, unknown], cache, CONFIG, TODAY)
    assert got[0] == program
    assert (got[1].research_active, got[1].research_evidence) == (
        True,
        ("5 works since 2024 (OpenAlex)",),
    )
    assert got[2].research_active is False
    assert got[2].research_evidence == (QUIET,)
    assert got[3].research_active is None


def openalex(results: dict[str, int], seen: list[str]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        name = parse_qs(urlsplit(str(request.url)).query)["search"][0]
        seen.append(name)
        n = results.get(name)
        rows = (
            []
            if n is None
            else [
                {
                    "id": "https://openalex.org/A1",
                    "display_name": name,
                    "counts_by_year": [{"year": 2025, "works_count": n}],
                }
            ]
        )
        return httpx.Response(200, json={"results": rows})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lookup_works_asks_for_everyone_without_a_known_freshness() -> None:
    lab = replace(READ, lab_url="https://lab.example", lab_status=LAB_FROM_PAGE)
    old = TODAY - timedelta(days=90)
    cache = {
        "https://dept.uchicago.edu/lovelace": entry(lab, works=None),  # a lab: asked too
        "https://dept.uchicago.edu/hopper": entry(works=None),  # looked up
        "https://dept.uchicago.edu/johnson": Entry(READ, works=0, works_checked=old),  # stale
        "https://dept.uchicago.edu/curie": entry(works=4),  # fresh: kept
    }
    known = Enrichment(works_24mo=2, last_work_year=2026)
    items = [
        person("Ada Lovelace"),
        person("Grace Hopper"),
        person("Kat Johnson"),
        person("Marie Curie"),
        person("Nobody Cached"),  # no entry yet: one is made to keep the count in
        person("Has Counts", extras=known),  # the yearly counts already answered
        person("Has Works", recent_works=("a", "b")),
    ]
    seen: list[str] = []
    warnings: list[str] = []
    got = r.lookup_works(
        openalex({"Grace Hopper": 2, "Ada Lovelace": 5, "Nobody Cached": 0}, seen),
        items,
        cache,
        CONFIG,
        TODAY,
        warnings=warnings,
    )
    # people with no other evidence first, then the rest
    assert seen == ["Grace Hopper", "Kat Johnson", "Nobody Cached", "Ada Lovelace"]
    assert got["https://dept.uchicago.edu/hopper"].works == 2
    assert got["https://dept.uchicago.edu/hopper"].works_checked == TODAY
    assert got["https://dept.uchicago.edu/johnson"].works == 0
    assert got["https://dept.uchicago.edu/curie"] == cache["https://dept.uchicago.edu/curie"]
    assert got["https://dept.uchicago.edu/lovelace"].works == 5
    made = got["https://dept.uchicago.edu/cached"]
    assert made.contacts == Contacts() and made.works == 0 and made.works_checked == TODAY
    assert "https://dept.uchicago.edu/counts" not in got


def test_lookup_works_budget_and_unknown() -> None:
    cache = {
        "https://dept.uchicago.edu/hopper": entry(works=None),
        "https://dept.uchicago.edu/johnson": entry(works=None),
    }
    seen: list[str] = []
    warnings: list[str] = []

    def failing(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(500)

    client = httpx.Client(transport=httpx.MockTransport(failing))
    got = r.lookup_works(
        client,
        [person("Grace Hopper"), person("Kat Johnson")],
        cache,
        Researchers(budget=1),
        TODAY,
        warnings=warnings,
    )
    assert len(seen) == 1
    assert got["https://dept.uchicago.edu/hopper"].works_checked is None  # unknown: retried
    assert any("budget" in w for w in warnings)


def test_researchers_only_moves_quiet_people_but_never_tracked() -> None:
    quiet = person("Grace Hopper", research_active=False, contacts=READ)
    starred = person("Kat Johnson", research_active=False, former_ids=("old-kat",), contacts=READ)
    unknown = person("Ada Lovelace", research_active=None)
    active = person("Marie Curie", research_active=True)
    program = make_opportunity(type=OppType.FUNDING, title="Fund", today=TODAY)
    # quiet but with a lab page, or quiet with an unread profile page: shown, never moved
    labbed = person(
        "Lab Quiet",
        research_active=False,
        research_evidence=(QUIET, "lab page: https://lab.example"),
        contacts=READ,
    )
    unread = person("Page Unread", research_active=False, research_evidence=(QUIET,))
    nothing = person("No Work", research_active=False, research_evidence=(QUIET,), contacts=READ)
    items = [quiet, starred, unknown, active, program, labbed, unread, nothing]
    warnings: list[str] = []
    kept, moved = r.researchers_only(items, {"old-kat"}, CONFIG, warnings)
    assert moved == [quiet, nothing]
    assert kept == [starred, unknown, active, program, labbed, unread]
    assert warnings == []
    kept, moved = r.researchers_only(items, set(), Researchers(only_active=False), warnings)
    assert moved == [] and kept == items
    kept, moved = r.researchers_only(items, None, CONFIG, warnings)
    assert moved == [] and kept == items
    assert any("tracking file" in w for w in warnings)


def test_save_non_research(tmp_path: Path) -> None:
    quiet = person(
        "Grace Hopper",
        research_active=False,
        departments=("Medicine: Cardiology",),
        contacts=replace(READ, title="Clinical Associate Professor"),
    )
    silent = person("Kat Silent", research_active=False, research_evidence=(QUIET,))
    path = tmp_path / "data" / "non_research_faculty.json"
    r.save_non_research(path, [quiet, silent], TODAY, CONFIG)
    data = json.loads(path.read_text())
    assert data["version"] == 1 and data["saved"] == "2026-12-19"
    row, other = data["people"]
    assert other["reason"] == (
        "no OpenAlex work since 2024, no lab link, no active grant and no research described "
        "on the profile page or in the AI profile"
    )
    assert row == {
        "id": quiet.id,
        "name": "Grace Hopper",
        "url": "https://dept.uchicago.edu/hopper",
        "departments": ["Medicine: Cardiology"],
        "title": "Clinical Associate Professor",
        "reason": (
            "fewer than 2 OpenAlex works since 2024, no lab link, no active grant and no "
            "research described on the profile page or in the AI profile"
        ),
    }
    r.save_non_research(path, [person("No Contacts")], TODAY, CONFIG)
    assert json.loads(path.read_text())["people"][0]["title"] is None


def test_lookup_works_nothing_due() -> None:
    cache = {"https://dept.uchicago.edu/curie": entry(works=4)}
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500)))
    got = r.lookup_works(client, [person("Marie Curie")], cache, CONFIG, TODAY, warnings=[])
    assert got == cache and got is not cache


def test_topic_works_alone_never_make_a_person_quiet() -> None:
    # collect_labs saw one topic-matching work from Dec 2023; the author's whole output is
    # unknown until the yearly counts answer, so they are looked up, not called quiet
    seen = Enrichment(
        last_work_date=date(2023, 12, 28),
        recent_works_dated=(DatedWork("Topic paper", date(2023, 12, 28)),),
    )
    item = person("Pat Topic", extras=seen)
    assert r.research_signal(item, None, CONFIG, TODAY) == (None, ())
    asked: list[str] = []
    got = r.lookup_works(openalex({"Pat Topic": 3}, asked), [item], {}, CONFIG, TODAY, warnings=[])
    assert asked == ["Pat Topic"] and got["https://dept.uchicago.edu/topic"].works == 3


def test_people_sharing_a_name_key_are_never_looked_up_or_counted() -> None:
    one = person("Jerry Same", contact_url=None, id="a" * 16)
    two = person("Jerry Same", contact_url=None, id="b" * 16, departments=("Physics",))
    solo = person("Lee Solo", contact_url=None)
    asked: list[str] = []
    warnings: list[str] = []
    got = r.lookup_works(
        openalex({"Jerry Same": 9, "Lee Solo": 2}, asked),
        [one, two, solo, one],  # a repeated copy of one item is still one person
        {},
        CONFIG,
        TODAY,
        warnings=warnings,
    )
    assert asked == ["Lee Solo"] and "name:jerry same" not in got
    assert any("share a name" in w and "1 name" in w for w in warnings)
    # an older count cached under the shared key belongs to neither of them
    cache = {"name:jerry same": entry(works=9), "name:lee solo": entry(works=2)}
    marked = r.mark_research([one, two, solo], cache, CONFIG, TODAY)
    assert [m.research_active for m in marked] == [None, None, True]
