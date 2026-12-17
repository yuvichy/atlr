"""Connections: similar professors, collaborators, talks and funding routes (pure)."""

from dataclasses import replace
from datetime import date

from atelier.enrich.connections import (
    MAX_ROUTES,
    MAX_SIMILAR,
    apply_connections,
    jaccard,
    link_talks,
    name_in_text,
)
from atelier.models import (
    Enrichment,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    make_opportunity,
)

TODAY = date(2026, 12, 17)
OA = "https://openalex.org/"


def prof(
    name: str,
    fields: tuple[str, ...] = (),
    *,
    tags: tuple[str, ...] = (),
    authors: tuple[str, ...] = (),
) -> Opportunity:
    url = f"https://cs.example.edu/{name.lower().replace(' ', '-')}"
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=url,
        source_urls=(url, *(f"{OA}{a}" for a in authors)),
        fields=fields,
    )
    if tags:
        profile = LabProfile(
            lab_url=None,
            summary=None,
            own_words=None,
            own_words_url=None,
            tags=tags,
            undergrad_quote=None,
            undergrad_quote_url=None,
            undergrad_policy="not_mentioned",
            strict_rule_quote=None,
            strict_rule_url=None,
            checked=TODAY,
        )
        item = replace(item, profile=profile)
    return item


def event(title: str, quote: str | None = None, *, status: Status = Status.ACTIVE) -> Opportunity:
    item = make_opportunity(
        type=OppType.EVENT,
        title=title,
        today=TODAY,
        deadline=date(2027, 1, 10),
        source_urls=(f"https://events.example.edu/{len(title)}",),
        evidence_quote=quote,
    )
    return replace(item, status=status)


def fund(
    title: str,
    fields: tuple[str, ...] = (),
    *,
    score: float = 0.5,
    general: bool = False,
    type: OppType = OppType.FUNDING,
) -> Opportunity:
    item = make_opportunity(
        type=type,
        title=title,
        today=TODAY,
        key_url=f"https://college.example.edu/{title.lower().replace(' ', '-')}",
        fields=fields,
        general=general,
    )
    return replace(item, score=score)


def extras(items: list[Opportunity], title: str) -> Enrichment:
    found = next(i for i in items if i.title == title).extras
    assert found is not None
    return found


def test_jaccard() -> None:
    assert jaccard({"a", "b"}, {"b", "c"}) == 1 / 3
    assert jaccard(set(), set()) == 0.0


def test_similar_top_five_casefolded_ties_by_id_threshold() -> None:
    azra = prof("Azra Example", ("Quantum Widgets", "theory"), tags=("ml",))
    others = [prof(f"Peer {n}", ("quantum widgets",)) for n in range(7)]
    close = prof("Close Peer", ("QUANTUM WIDGETS", "Theory"), tags=("ML",))
    far = prof("Far Away", ("botany",))
    items = [azra, *others, close, far]
    out = apply_connections(items)
    similar = extras(out, "Azra Example").similar
    assert len(similar) == MAX_SIMILAR == 5
    assert similar[0] == close.id
    tied = sorted(o.id for o in others)
    assert list(similar[1:]) == tied[:4]
    assert far.id not in similar and azra.id not in similar
    assert extras(out, "Far Away").similar == ()


def test_collaborators_map_coauthors_to_swept_ids() -> None:
    azra = prof("Azra Example", authors=("A1", "A2"))
    ben = prof("Zach Sample", authors=("A3",))
    cy = prof("Cy Third", authors=("A4",))
    dup1, dup2 = prof("Dup One", authors=("A5",)), prof("Dup Two", authors=("A5",))
    coauthors = {
        f"{OA}A1": {f"{OA}A3", f"{OA}A9"},
        f"{OA}A2": {f"{OA}A4", f"{OA}A1", f"{OA}A5"},
        f"{OA}A3": {f"{OA}A1"},
    }
    out = apply_connections([azra, ben, cy, dup1, dup2], coauthors=coauthors)
    assert extras(out, "Azra Example").collaborators == tuple(sorted([ben.id, cy.id]))
    assert extras(out, "Zach Sample").collaborators == (azra.id,)
    assert extras(out, "Cy Third").collaborators == (azra.id,)  # read both ways
    assert extras(out, "Dup One").collaborators == ()  # A5 is on two people: ambiguous


def test_name_in_text_exact_after_normalisation() -> None:
    assert name_in_text("azra example", "Seminar: Prof. AZRA EXAMPLE (UChicago) on widgets")
    assert name_in_text("joren nunez", "Talk by Jorén Núñez")
    assert not name_in_text("azra example", "Adam Example speaks")
    assert not name_in_text("azra example", "Azra Examples")
    assert not name_in_text("", "anything")


def test_talks_match_full_name_in_title_or_evidence() -> None:
    azra = prof("Azra Example")
    solo = prof("Cher")  # one-token names never match running text
    t1 = event("Widget seminar: Azra Example")
    t2 = event("Physics colloquium", "Speaker: azra  example, University of Chicago")
    t3 = event("Adam Example on widgets")
    past = event("Azra Example retrospective", status=Status.PAST)
    cher = event("Cher sings")
    out = apply_connections([azra, solo, t1, t2, t3, past, cher])
    assert set(extras(out, "Azra Example").talks) == {t1.id, t2.id}
    assert extras(out, "Cher").talks == ()


def test_shared_names_get_no_talks() -> None:
    a1 = prof("Azra Example")
    a2 = replace(prof("Azra Example"), id="other", contact_url="https://x.example.edu/azra")
    t1 = event("Seminar: Azra Example")
    out = apply_connections([a1, a2, t1])
    assert all(o.extras is None or o.extras.talks == () for o in out if o.type is OppType.LAB)


def test_talks_with_named_speakers_go_to_the_speakers_only() -> None:
    azra, ben = prof("Azra Example"), prof("Zach Sample")
    twins = [prof("Bo Twin"), replace(prof("Bo Twin"), id="twin2")]
    talk = replace(event("Zach Sample Lab update: Azra Example"), speakers=("Azra Example",))
    twin_talk = replace(event("Seminar: Bo Twin"), speakers=("Bo Twin",))
    out = apply_connections([azra, ben, *twins, talk, twin_talk])
    assert extras(out, "Azra Example").talks == (talk.id,)
    assert extras(out, "Zach Sample").talks == ()  # named in the title, but not a speaker
    assert all(extras(out, "Bo Twin").talks == () for _ in twins)


def test_link_talks_sets_only_talks_from_active_events() -> None:
    azra = replace(prof("Azra Example"), extras=Enrichment(h_index=7, similar=("x",)))
    plain = prof("Zach Sample")
    talk = replace(event("Talk"), speakers=("Azra Example",))
    past = replace(event("Old", status=Status.PAST), speakers=("Azra Example",))
    out = link_talks([azra, plain, talk, past])
    got = extras(out, "Azra Example")
    assert got.talks == (talk.id,) and got.h_index == 7 and got.similar == ("x",)
    assert extras(out, "Zach Sample").talks == ()
    assert out[2:] == [talk, past]


def test_funding_routes_overlap_or_general_capped_by_score() -> None:
    azra = prof("Azra Example", ("Quantum Widgets",), tags=("theory",))
    routes = [fund(f"Fund {n}", ("quantum widgets",), score=n / 10) for n in range(6)]
    general = fund("Open Fund", general=True, score=0.55)
    tag_match = fund("Theory Fund", ("THEORY",), score=0.05)
    job = fund("RA job", ("quantum widgets",), score=0.95, type=OppType.POSITION)
    off = fund("Botany Fund", ("botany",), score=0.99)
    dismissed = replace(fund("Gone", ("quantum widgets",), score=1.0), status=Status.DISMISSED)
    out = apply_connections([azra, *routes, general, tag_match, job, off, dismissed])
    got = extras(out, "Azra Example").funding_routes
    assert len(got) == MAX_ROUTES == 5
    assert got == (job.id, general.id, routes[5].id, routes[4].id, routes[3].id)


def test_existing_extras_kept_and_non_labs_unchanged() -> None:
    azra = replace(prof("Azra Example", ("x",)), extras=Enrichment(h_index=7))
    talk = event("Talk")
    out = apply_connections([azra, talk])
    assert out[0].extras is not None and out[0].extras.h_index == 7
    assert out[1] == talk


def test_deterministic_regardless_of_input_order() -> None:
    items = [prof(f"P {n}", (f"f{n % 3}", "shared")) for n in range(9)]
    a = {o.id: o.extras for o in apply_connections(items)}
    b = {o.id: o.extras for o in apply_connections(list(reversed(items)))}
    assert a == b
