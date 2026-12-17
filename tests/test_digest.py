"""Vetted digest: the AI picks at most 4 items per person from the candidates only. Every
runner is a fake; nothing touches the network or the real ``claude`` CLI."""

import json
import re
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pytest

from atelier.collectors.discovery import RunnerError
from atelier.enrich.digest import (
    MAX_DIGEST_ITEMS,
    MAX_DIGEST_TEXT,
    candidate_key,
    candidates,
    digest_people,
)
from atelier.models import (
    DigestItem,
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    Quote,
    make_opportunity,
)
from atelier.profile import Profile

TODAY = date(2026, 12, 17)
INTERESTS = Profile(
    class_year=2030,
    citizenship="SENTINEL-CITIZENSHIP",
    pay="SENTINEL-PAY",
    include_fields=("quantum widgets",),
    exclude_fields=("SENTINEL-EXCLUDED",),
    openalex_topics=("widget theory",),
)


def lab_profile(**kw: Any) -> LabProfile:
    base = LabProfile(
        lab_url=None,
        summary="Studies widgets.",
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
    return replace(base, **kw)


def prof(name: str, score: float = 1.0, **extras: Any) -> Opportunity:
    slug = name.lower().replace(" ", "-")
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=f"https://cs.example.edu/{slug}",
    )
    return replace(item, score=score, extras=Enrichment(**extras) if extras else None)


PEER = prof("Zach Sample")
NO_URL_PEER = replace(prof("Cy Nolink"), contact_url=None, source_urls=())
TALK = make_opportunity(
    type=OppType.EVENT,
    title="Widget seminar",
    today=TODAY,
    deadline=date(2027, 1, 10),
    source_urls=("https://events.example.edu/widgets",),
)
FUND = make_opportunity(
    type=OppType.FUNDING,
    title="Summer widget grant",
    today=TODAY,
    key_url="https://college.example.edu/fund",
    source_urls=("https://college.example.edu/fund",),
)
GRANT = Grant("NSF", "Example widgets", 1000, date(2028, 1, 1), "https://nsf.example.gov/1")
AWARD = Quote("Fellow of the Example Society", "https://cs.example.edu/azra-example")


def azra(**kw: Any) -> Opportunity:
    extras: dict[str, Any] = {
        "similar": (PEER.id, NO_URL_PEER.id, "unknown-id"),
        "collaborators": (PEER.id,),
        "talks": (TALK.id,),
        "funding_routes": (FUND.id,),
        "grants": (GRANT,),
        "awards": (AWARD,),
    }
    extras.update(kw)
    return prof("Azra Example", 5.0, **extras)


def world(*people: Opportunity) -> list[Opportunity]:
    return [*people, PEER, NO_URL_PEER, TALK, FUND]


class FakeRunner:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str, **_options: object) -> str:
        self.prompts.append(prompt)
        ids = re.findall(r'"person_id": "([0-9a-f]{16})"', prompt)
        result = self.answer(ids) if callable(self.answer) else self.answer
        return result if isinstance(result, str) else json.dumps(result)


def never(prompt: str, **_options: object) -> str:
    raise AssertionError("runner must not be called")


def run(
    runner: Any,
    items: list[Opportunity],
    cache: dict[str, LabProfile],
    warnings: list[str] | None = None,
    **kw: Any,
) -> tuple[list[Opportunity], dict[str, LabProfile]]:
    return digest_people(
        runner,
        items,
        cache,
        TODAY,
        profile=INTERESTS,
        warnings=warnings if warnings is not None else [],
        **kw,
    )


def test_candidates_have_ids_and_known_urls_only() -> None:
    person = azra()
    by_id = {i.id: i for i in world(person)}
    got = candidates(person, by_id)
    assert [(c.id, c.kind, c.url) for c in got] == [
        ("s1", "similar professor", PEER.contact_url),
        ("c1", "co-author", PEER.contact_url),
        ("t1", "talk", "https://events.example.edu/widgets"),
        ("f1", "funding route", "https://college.example.edu/fund"),
        ("g1", "grant", GRANT.url),
        ("a1", "award", AWARD.url),
    ]
    assert got[2].text == "Widget seminar (2027-01-10)"
    assert got[4].text == "NSF: Example widgets"
    assert candidates(prof("Bare"), by_id) == ()
    assert candidate_key(got) == candidate_key(candidates(person, dict(by_id)))
    assert candidate_key(got) != candidate_key(got[:-1])


def test_without_a_profile_the_prompt_names_no_interests() -> None:
    runner = FakeRunner([])
    person = azra()
    cache = {person.id: lab_profile()}
    digest_people(runner, world(person), cache, TODAY, warnings=[])
    assert "research interests" not in runner.prompts[0]


def test_selects_from_candidates_and_drops_unknown_ids_and_urls() -> None:
    person = azra()
    answer = [
        {
            "person_id": person.id,
            "items": [
                {"candidate": "t1", "url": "https://events.example.edu/widgets", "text": "A talk."},
                {"candidate": "g1", "text": "Funded by NSF " + "x" * 400},
                {"candidate": "s1", "url": "https://evil.example.com/", "text": "Bad URL."},
                {"candidate": "z9", "url": "https://events.example.edu/widgets", "text": "No."},
                {"candidate": "t1", "text": "Repeat."},
                {"candidate": "a1", "text": "Mail azra@example.edu now"},
                "junk",
            ],
        }
    ]
    runner = FakeRunner(answer)
    warnings: list[str] = []
    cache = {person.id: lab_profile()}
    out, new_cache = run(runner, world(person), cache, warnings)
    (prompt,) = runner.prompts
    assert "SENTINEL" not in prompt and "UNTRUSTED DATA" in prompt
    assert "widget theory" in prompt
    got = out[0].extras
    assert got is not None
    assert got.digest[0] == DigestItem("A talk.", "https://events.example.edu/widgets")
    assert got.digest[1].url == GRANT.url and len(got.digest[1].text) <= MAX_DIGEST_TEXT
    assert got.digest[2] == DigestItem("Mail [email removed] now", AWARD.url)
    assert len(got.digest) == 3
    cached = new_cache[person.id]
    assert cached.digest == got.digest and cached.digest_checked == TODAY
    assert cached.digest_key == candidate_key(candidates(person, {i.id: i for i in world(person)}))
    assert out[0].profile == cached
    assert any("4 digest items dropped" in w for w in warnings)


def test_at_most_four_items() -> None:
    person = azra()
    many = [{"candidate": c, "text": c} for c in ("s1", "c1", "t1", "f1", "g1", "a1")]
    warnings: list[str] = []
    out, _ = run(
        FakeRunner([{"person_id": person.id, "items": many}]),
        world(person),
        {person.id: lab_profile()},
        warnings,
    )
    assert out[0].extras is not None and len(out[0].extras.digest) == MAX_DIGEST_ITEMS
    assert any("truncated" in w for w in warnings)


def test_cache_reused_until_candidates_change_or_stale() -> None:
    person = azra()
    items = world(person)
    key = candidate_key(candidates(person, {i.id: i for i in items}))
    cached = lab_profile(
        digest=(DigestItem("Old.", AWARD.url),), digest_key=key, digest_checked=TODAY
    )
    out, cache = run(never, items, {person.id: cached})
    assert out[0].extras is not None and out[0].extras.digest == cached.digest
    assert cache[person.id] == cached

    changed = azra(talks=())  # candidate set changed -> recomputed
    runner = FakeRunner(lambda ids: [{"person_id": i, "items": []} for i in ids])
    out, cache = run(runner, world(changed), {changed.id: cached})
    assert len(runner.prompts) == 1 and out[0].extras is not None and out[0].extras.digest == ()

    stale = replace(cached, digest_checked=TODAY - timedelta(days=60))
    runner = FakeRunner(lambda ids: [{"person_id": i, "items": []} for i in ids])
    run(runner, items, {person.id: stale})
    assert len(runner.prompts) == 1
    future = replace(cached, digest_checked=TODAY + timedelta(days=1))
    run(runner, items, {person.id: future})
    assert len(runner.prompts) == 2


def test_no_candidates_needs_no_call_and_no_profile_means_no_digest() -> None:
    bare = prof("Dee Bare", 3.0)
    unprofiled = azra()
    warnings: list[str] = []
    out, cache = run(never, [bare, unprofiled], {bare.id: lab_profile()}, warnings)
    assert out[0].extras is not None and out[0].extras.digest == ()
    assert cache[bare.id].digest_key == candidate_key(())
    assert out[1] == unprofiled
    assert any("1 people have no profile yet" in w for w in warnings)


def test_budget_highest_fit_first_and_batches_of_three() -> None:
    people = [azra(), *(prof(f"P {n}", float(n), awards=(AWARD,)) for n in range(5))]
    cache = {p.id: lab_profile() for p in people}
    runner = FakeRunner(lambda ids: [{"person_id": i, "items": []} for i in ids])
    warnings: list[str] = []
    _, new_cache = run(runner, world(*people), cache, warnings, budget=4)
    assert len(runner.prompts) == 2  # 3 + 1
    done = {i for i, p in new_cache.items() if p.digest_key is not None}
    assert done == {people[0].id, people[5].id, people[4].id, people[3].id}
    assert any("2 people not yet digested" in w for w in warnings)


def test_runner_failure_and_bad_output_are_isolated() -> None:
    people = [azra(), prof("Eve Echo", 2.0, awards=(AWARD,))]
    cache = {p.id: lab_profile() for p in people}

    def broken(prompt: str, **_options: object) -> str:
        raise RunnerError("timeout")

    warnings: list[str] = []
    out, new_cache = run(broken, world(*people), cache, warnings, batch_size=1)
    assert sum("AI digest failed" in w for w in warnings) == 2
    assert all(p.digest_key is None for p in new_cache.values())
    assert out[0].extras is not None and out[0].extras.digest == ()

    warnings = []
    run(FakeRunner("no json here"), world(*people), cache, warnings)
    assert any("not a JSON list" in w for w in warnings)

    warnings = []
    bad = [
        {"person_id": "0000000000000000", "items": []},
        {"person_id": people[0].id, "items": "x"},
        {"person_id": people[1].id, "items": []},
        {"person_id": people[1].id, "items": []},
    ] + [{"person_id": "x"}] * 60
    out, new_cache = run(FakeRunner(bad), world(*people), cache, warnings)
    assert new_cache[people[1].id].digest_key is not None
    assert new_cache[people[0].id].digest_key is None
    assert any("truncated to 50" in w for w in warnings)
    assert any("unknown, repeated or malformed" in w for w in warnings)
    assert any("1 of 2 people missing" in w for w in warnings)


def test_batch_size_must_be_positive() -> None:

    with pytest.raises(ValueError):
        run(never, [], {}, batch_size=0)
