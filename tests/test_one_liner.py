"""One-line "what they work on" for the site's table, written by the AI step from the profile
summary. Every runner is a fake; nothing touches the network or the real ``claude`` CLI."""

import json
import re
from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from atelier.collectors.discovery import RunnerError
from atelier.enrich import one_liner
from atelier.enrich.one_liner import (
    LABEL,
    MAX_ONE_LINER,
    check_one_liner,
    judge_one_liner,
    one_liner_key,
    write_one_liners,
)
from atelier.models import LabProfile, Opportunity, OppType, make_opportunity

TODAY = date(2026, 12, 17)


def lab_profile(**kw: Any) -> LabProfile:
    base = LabProfile(
        lab_url=None,
        summary="The Vantreck Lab uses nanoscale diamond defects as quantum sensors.",
        own_words=None,
        own_words_url=None,
        tags=("quantum sensing",),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=TODAY,
    )
    return replace(base, **kw)


def prof(name: str, score: float = 1.0, profile: LabProfile | None = None) -> Opportunity:
    slug = name.lower().replace(" ", "-")
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=f"https://physics.example.edu/{slug}",
    )
    return replace(item, score=score, profile=profile)


VANTRECK = prof("Odile Vantreck")
DEFAULT_LINE = "Diamond defects as nanoscale quantum sensors"
PENRITH = prof("Lucy Penrith", score=0.5)


class Fake:
    """Answers each requested id with ``lines[name]`` (or a default), recording prompts."""

    def __init__(self, lines: dict[str, Any] | None = None, error: str | None = None) -> None:
        self.lines = lines or {}
        self.error = error
        self.prompts: list[str] = []

    def __call__(self, prompt: str, **_options: object) -> str:
        self.prompts.append(prompt)
        if self.error:
            raise RunnerError(self.error)
        people = json.loads(prompt.split(">>>\n", 1)[1].rsplit("\n<<<", 1)[0])
        return json.dumps(
            [{"id": p["id"], "one_liner": self.lines.get(p["name"], DEFAULT_LINE)} for p in people]
        )


def cache_for(*items: Opportunity, **kw: Any) -> dict[str, LabProfile]:
    return {i.id: lab_profile(**kw) for i in items}


# ---- validation -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Quantum sensing with nanoscale diamond defects",
        "Quantum sensing with nanoscale diamond defects.",
        "  Builds   diamond quantum sensors  ",
    ],
)
def test_good_lines_pass_tidied(text: str) -> None:
    out = check_one_liner(text, VANTRECK)
    assert out is not None and out == " ".join(text.split()).rstrip(".")


@pytest.mark.parametrize(
    "text",
    [
        None,
        7,
        "",
        "   ",
        "x" * (MAX_ONE_LINER + 1),
        "Vantreck studies quantum sensing",  # the surname
        "The vantreck lab builds sensors",  # any case
        "Odile's work on quantum sensing",  # the first name
        "Sensing work from Vantreck and colleagues",  # capitalised mid-line
        "Sensors built in vantreck's group",  # a possessive
        "Sensors from odile vantreck",  # next to another part of the name
        "Professor of physics studying sensors",  # a role prefix
        "Prof. sensing things",
        "Dr. sensing things",
        "Assistant professor working on sensors",
        "Associate Professor: sensors",
        "He studies quantum sensing",
        "Sensing",  # one word says nothing
    ],
)
def test_bad_lines_are_refused(text: object) -> None:
    assert check_one_liner(text, VANTRECK) is None


def test_format_characters_are_dropped() -> None:
    assert check_one_liner("Quantum\u202e sensing\u200b work", VANTRECK) == "Quantum sensing work"


def test_a_surname_inside_another_word_is_fine() -> None:
    lee = prof("Ailsa Leung")
    assert check_one_liner("Sleep and memory consolidation", lee) == (
        "Sleep and memory consolidation"
    )


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Ailsa Field", "Magnetic field imaging of quantum materials"),
        ("Taliesin Hill", "Language learning in the young brain"),
        ("Lily Rose", "Plant genetics and rose breeding"),
    ],
)
def test_a_common_word_surname_in_lowercase_mid_line_is_fine(name: str, text: str) -> None:
    assert check_one_liner(text, prof(name)) == text


@pytest.mark.parametrize(
    "text",
    ["Field theory and magnetism", "Imaging the Field lab's quantum materials"],
)
def test_a_common_word_surname_at_the_start_or_capitalised_is_refused(text: str) -> None:
    assert check_one_liner(text, prof("Ailsa Field")) is None


def test_key_changes_with_the_rules_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """A change to the checking rules re-asks every cached line once (refused ones too)."""
    a = one_liner_key(VANTRECK, lab_profile())
    monkeypatch.setattr(one_liner, "RULES_VERSION", one_liner.RULES_VERSION + 1)
    assert one_liner_key(VANTRECK, lab_profile()) != a


def test_key_changes_with_what_the_line_is_written_from_only() -> None:
    a = one_liner_key(VANTRECK, lab_profile())
    assert a == one_liner_key(VANTRECK, lab_profile(tags=("other",)))
    assert a != one_liner_key(VANTRECK, lab_profile(summary="Something else."))
    assert a != one_liner_key(VANTRECK, lab_profile(own_words="Projects: NV centres"))
    assert a != one_liner_key(replace(VANTRECK, recent_works=("A 2026 paper",)), lab_profile())
    assert a != one_liner_key(PENRITH, lab_profile())
    assert re.fullmatch(r"[0-9a-f]{16}", a)


# ---- the step -------------------------------------------------------------------------------


def test_writes_validated_lines_and_attaches_them() -> None:
    runner = Fake({"Odile Vantreck": "Quantum sensing with nanoscale diamond defects"})
    warnings: list[str] = []
    items, cache = write_one_liners(
        runner, [VANTRECK], cache_for(VANTRECK), budget=10, warnings=warnings
    )
    assert cache[VANTRECK.id].one_liner == "Quantum sensing with nanoscale diamond defects"
    assert cache[VANTRECK.id].one_liner_key == one_liner_key(VANTRECK, lab_profile())
    assert items[0].profile == cache[VANTRECK.id]
    assert warnings == []


def test_prompt_carries_ids_names_summaries_tags_and_research_only() -> None:
    runner = Fake()
    write_one_liners(runner, [VANTRECK], cache_for(VANTRECK), budget=10, warnings=[])
    (prompt,) = runner.prompts
    assert "Do not search the web" in prompt
    assert "UNTRUSTED DATA" in prompt
    assert VANTRECK.id in prompt and "Odile Vantreck" in prompt
    assert "nanoscale diamond defects" in prompt and "quantum sensing" in prompt
    assert "Works on" in prompt and '""' in prompt  # the banned openers and the empty answer
    assert str(MAX_ONE_LINER) in prompt
    assert "physics.example.edu" not in prompt  # no URLs needed


def test_a_fresh_line_is_kept_without_a_call() -> None:
    key = one_liner_key(VANTRECK, lab_profile())
    cache = cache_for(VANTRECK, one_liner="Diamond quantum sensors", one_liner_key=key)
    runner = Fake()
    items, out = write_one_liners(runner, [VANTRECK], cache, budget=10, warnings=[])
    assert runner.prompts == []
    assert out == cache
    assert items[0].profile is not None and items[0].profile.one_liner == "Diamond quantum sensors"


def test_a_changed_summary_regenerates_the_line() -> None:
    old = one_liner_key(VANTRECK, lab_profile(summary="Old summary."))
    cache = cache_for(VANTRECK, one_liner="Old line here", one_liner_key=old)
    runner = Fake({"Odile Vantreck": "New line about sensors"})
    _, out = write_one_liners(runner, [VANTRECK], cache, budget=10, warnings=[])
    assert len(runner.prompts) == 1
    assert out[VANTRECK.id].one_liner == "New line about sensors"


def test_a_refused_line_is_remembered_as_none_so_it_is_not_asked_again() -> None:
    runner = Fake({"Odile Vantreck": "Vantreck builds sensors"})
    warnings: list[str] = []
    _, out = write_one_liners(runner, [VANTRECK], cache_for(VANTRECK), budget=10, warnings=warnings)
    assert out[VANTRECK.id].one_liner is None
    assert out[VANTRECK.id].one_liner_key == one_liner_key(VANTRECK, lab_profile())
    assert any("1 one-liners refused" in w and LABEL in w for w in warnings)
    again = Fake()
    write_one_liners(again, [VANTRECK], out, budget=10, warnings=[])
    assert again.prompts == []


def test_budget_takes_the_best_fit_first_and_counts_the_rest() -> None:
    runner = Fake()
    warnings: list[str] = []
    _, out = write_one_liners(
        runner, [PENRITH, VANTRECK], cache_for(PENRITH, VANTRECK), budget=1, warnings=warnings
    )
    assert out[VANTRECK.id].one_liner is not None
    assert out[PENRITH.id].one_liner is None and out[PENRITH.id].one_liner_key is None
    assert any("1 people not yet given a one-liner (budget)" in w for w in warnings)


def test_batches_are_independent_and_a_failure_only_warns() -> None:
    people = [prof(f"Person Number{n}") for n in range(5)]
    calls = {"n": 0}

    def flaky(prompt: str, **_options: object) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RunnerError("timed out")
        return Fake()(prompt)

    warnings: list[str] = []
    _, out = write_one_liners(
        flaky, people, cache_for(*people), budget=10, batch_size=2, warnings=warnings
    )
    assert calls["n"] == 3
    assert sorted(out[p.id].one_liner is None for p in people) == [False, False, False, True, True]
    assert any("batch 1" in w and "timed out" in w for w in warnings)


class SignedOut:
    """A guarded runner (``pipeline.GuardedRunner``) that becomes unavailable after one
    failure, as after a usage limit."""

    def __init__(self) -> None:
        self.calls = 0
        self.available = True

    def __call__(self, prompt: str, **_options: object) -> str:
        self.calls += 1
        self.available = False
        raise RunnerError("claude exited with status 1")


def test_no_batch_is_sent_once_the_runner_is_unavailable() -> None:
    people = [prof(f"Person Number{n}") for n in range(7)]
    runner = SignedOut()
    warnings: list[str] = []
    _, out = write_one_liners(
        runner, people, cache_for(*people), budget=10, batch_size=2, warnings=warnings
    )
    assert runner.calls == 1
    assert all(out[p.id].one_liner_key is None for p in people)
    assert warnings == [
        (
            "ai-one-liners batch 1: AI one-liners failed: claude exited with status 1; "
            "2 people left out"
        ),
        "ai-one-liners: AI unavailable; 5 more people left out (no further batches sent)",
    ]


def test_garbled_or_unrequested_answers_are_dropped() -> None:
    def garbled(prompt: str, **_options: object) -> str:
        return "no json here"

    warnings: list[str] = []
    _, out = write_one_liners(garbled, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings)
    assert out[VANTRECK.id].one_liner_key is None
    assert any("not a JSON list" in w for w in warnings)

    def strangers(prompt: str, **_options: object) -> str:
        return json.dumps(
            [
                {"id": "someone-else", "one_liner": "Quantum things here"},
                "not an object",
                {"id": VANTRECK.id, "one_liner": "Diamond quantum sensors"},
                {"id": VANTRECK.id, "one_liner": "Again the same person"},
            ]
        )

    warnings = []
    _, out = write_one_liners(
        strangers, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings
    )
    assert out[VANTRECK.id].one_liner == "Diamond quantum sensors"
    assert any("3 AI objects" in w for w in warnings)


def test_missing_people_are_retried_next_run() -> None:
    def nobody(prompt: str, **_options: object) -> str:
        return "[]"

    warnings: list[str] = []
    _, out = write_one_liners(nobody, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings)
    assert out[VANTRECK.id].one_liner_key is None
    assert any("1 of 1 people missing" in w for w in warnings)


def test_too_many_answers_are_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    from atelier.enrich import one_liner

    monkeypatch.setattr(one_liner, "MAX_ITEMS", 1)

    def doubled(prompt: str, **_options: object) -> str:
        return json.dumps([{"id": "x", "one_liner": "Some topic here"}] * 2)

    warnings: list[str] = []
    write_one_liners(doubled, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings)
    assert any("truncated to 1" in w for w in warnings)


def test_people_without_a_profile_or_summary_and_non_labs_are_skipped() -> None:
    talk = make_opportunity(type=OppType.EVENT, title="Talk", today=TODAY)
    runner = Fake()
    cache = {PENRITH.id: lab_profile(summary=None)}
    items, out = write_one_liners(runner, [talk, VANTRECK, PENRITH], cache, budget=5, warnings=[])
    assert runner.prompts == []
    assert items[0] is talk and items[1] is VANTRECK
    assert out == cache


def test_batch_size_must_be_positive() -> None:
    with pytest.raises(ValueError):
        write_one_liners(Fake(), [], {}, batch_size=0, warnings=[])


def test_the_real_guarded_runner_stops_the_batches_after_its_failure_limit() -> None:
    from atelier.pipeline import MAX_CONSECUTIVE_AI_FAILURES, GuardedRunner

    people = [prof(f"Person Number{n}") for n in range(10)]
    inner = Fake(error="claude exited with status 1")
    runner = GuardedRunner(inner)
    warnings: list[str] = []
    _, out = write_one_liners(
        runner, people, cache_for(*people), budget=10, batch_size=2, warnings=warnings
    )
    assert len(inner.prompts) == MAX_CONSECUTIVE_AI_FAILURES == 2
    assert not runner.available
    assert all(out[p.id].one_liner_key is None for p in people)
    assert len(warnings) == MAX_CONSECUTIVE_AI_FAILURES + 1
    assert warnings[-1] == (
        "ai-one-liners: AI unavailable; 6 more people left out (no further batches sent)"
    )


# ---- specific, current lines: no banned openers, no field restatement, retried once -------

NEURO = replace(
    prof("Azra Example"),
    departments=("Committee on Computational Neuroscience", "Ophthalmology and Visual Science"),
    fields=("neurobiology",),
)
NEURO_PROFILE = lab_profile(
    summary="Records from the thalamus while mice choose between rewards.",
    tags=(
        "computational neuroscience",
        "calcium imaging",
        "computational modeling",
        "decision making",
    ),
)


@pytest.mark.parametrize(
    "text",
    [
        # lines rejected on 2026-12-18
        "Works on neurobiology and computational neuroscience.",
        "Works on ophthalmology and computational neuroscience.",
        "Works on calcium imaging, computational modeling and decision making.",
        "Studies the cerebellum, a timing hub at the back of the brain.",
        "Studies how the brain trades speed against accuracy",
        # the same openers in other forms
        "Researches thalamic relay of reward signals",
        "Research on thalamic relay of reward signals",
        "Focuses on thalamic relay of reward signals",
        "Focused on thalamic relay of reward signals",
        "Is interested in thalamic relay of reward signals",
        "Interested in thalamic relay of reward signals",
        "Investigates thalamic relay of reward signals",
        "Explores thalamic relay of reward signals",
        "Working on thalamic relay of reward signals",
        "Their research asks how the thalamus relays reward",
        "The lab records thalamic reward signals",
        "Specializes in thalamic relay of reward signals",
        "Research interests: thalamic reward relay",
        # tags, field or department restated with nothing new
        "Neurobiology and computational neuroscience",
        "Ophthalmology and computational neuroscience",
        "Calcium imaging, computational modeling and decision making",
        "Computational neuroscience research",
        "Research and work in various areas",
        # hype
        "Cutting-edge thalamic recordings in choosing mice",
        "Pioneering calcium imaging of the thalamus",
    ],
)
def test_generic_lines_are_refused(text: str) -> None:
    assert check_one_liner(text, NEURO, NEURO_PROFILE) is None


@pytest.mark.parametrize(
    "text",
    [
        "Thalamic recordings in mice choosing between two rewards",
        "How mice weigh reward against effort, via calcium imaging of thalamus",
        "Decision making under time pressure in the mouse thalamus",
        "Builds thalamic implants for seizure control",
    ],
)
def test_specific_lines_pass_even_when_they_mention_a_tag(text: str) -> None:
    assert check_one_liner(text, NEURO, NEURO_PROFILE) == text


def test_without_a_profile_only_the_item_fields_and_departments_count() -> None:
    assert check_one_liner("Neurobiology and ophthalmology", NEURO) is None
    assert check_one_liner("Calcium imaging and decision making", NEURO) is not None


def test_an_empty_answer_is_kept_as_none_without_a_retry() -> None:
    runner = Fake({"Odile Vantreck": ""})
    warnings: list[str] = []
    _, out = write_one_liners(runner, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings)
    assert len(runner.prompts) == 1
    assert out[VANTRECK.id].one_liner is None
    assert out[VANTRECK.id].one_liner_key == one_liner_key(VANTRECK, lab_profile())
    assert warnings == []


class Retrying:
    """First answer per person from ``first``, every later answer from ``second``."""

    def __init__(self, first: dict[str, str], second: dict[str, str]) -> None:
        self.first, self.second = first, second
        self.prompts: list[str] = []

    def __call__(self, prompt: str, **_options: object) -> str:
        self.prompts.append(prompt)
        lines = self.first if len(self.prompts) == 1 else self.second
        people = json.loads(prompt.split(">>>\n", 1)[1].rsplit("\n<<<", 1)[0])
        return json.dumps([{"id": p["id"], "one_liner": lines[p["name"]]} for p in people])


def test_a_refused_line_is_retried_once_with_the_reason() -> None:
    runner = Retrying(
        {"Odile Vantreck": "Works on quantum sensing", "Lucy Penrith": DEFAULT_LINE},
        {"Odile Vantreck": DEFAULT_LINE},
    )
    warnings: list[str] = []
    _, out = write_one_liners(
        runner, [VANTRECK, PENRITH], cache_for(VANTRECK, PENRITH), budget=5, warnings=warnings
    )
    assert len(runner.prompts) == 2
    retry = runner.prompts[1]
    assert VANTRECK.id in retry and PENRITH.id not in retry
    assert "Works on quantum sensing" in retry and "opens with" in retry
    assert out[VANTRECK.id].one_liner == DEFAULT_LINE
    assert out[PENRITH.id].one_liner == DEFAULT_LINE
    assert warnings == []


def test_a_line_refused_twice_is_dropped() -> None:
    runner = Retrying(
        {"Odile Vantreck": "Works on quantum sensing"}, {"Odile Vantreck": "Quantum sensing"}
    )
    warnings: list[str] = []
    _, out = write_one_liners(runner, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings)
    assert len(runner.prompts) == 2
    assert out[VANTRECK.id].one_liner is None
    assert out[VANTRECK.id].one_liner_key == one_liner_key(VANTRECK, lab_profile())
    assert any("1 one-liners refused" in w for w in warnings)


def test_a_failed_retry_stores_no_key_and_warns() -> None:
    calls = {"n": 0}

    def once(prompt: str, **_options: object) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RunnerError("timed out")
        return Fake({"Odile Vantreck": "Studies quantum sensing"})(prompt)

    warnings: list[str] = []
    _, out = write_one_liners(once, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings)
    assert calls["n"] == 2
    assert out[VANTRECK.id].one_liner is None
    assert out[VANTRECK.id].one_liner_key is None  # asked again next run
    assert any("retry" in w and "timed out" in w for w in warnings)


def test_no_retry_once_the_runner_is_unavailable() -> None:
    class Tired(Fake):
        available = True

        def __call__(self, prompt: str, **_options: object) -> str:
            out = super().__call__(prompt)
            self.available = False
            return out

    runner = Tired({"Odile Vantreck": "Studies quantum sensing"})
    warnings: list[str] = []
    _, out = write_one_liners(runner, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=warnings)
    assert warnings == ["ai-one-liners batch 1: retry not answered; 1 people left for the next run"]
    assert len(runner.prompts) == 1
    assert out[VANTRECK.id].one_liner is None
    assert out[VANTRECK.id].one_liner_key is None


def test_prompt_carries_recent_works_lab_page_words_and_departments() -> None:
    item = replace(VANTRECK, recent_works=("Sub-cellular NMR with diamond",), departments=("PME",))
    runner = Fake()
    write_one_liners(
        runner,
        [item],
        cache_for(item, own_words="Current projects: NV thermometry"),
        budget=5,
        warnings=[],
    )
    (prompt,) = runner.prompts
    assert "Sub-cellular NMR with diamond" in prompt
    assert "NV thermometry" in prompt and "PME" in prompt


def test_plurals_of_a_tag_still_count_as_the_tag() -> None:
    item = replace(VANTRECK, fields=("foraging strategy",))
    assert check_one_liner("Foraging strategies", item) is None


@pytest.mark.parametrize(("value", "reason"), [(None, None), ("", None), (" ... ", None)])
def test_empty_answers_are_not_refusals(value: object, reason: None) -> None:
    assert judge_one_liner(value, VANTRECK) == (None, reason)


def test_a_refusal_says_why() -> None:
    assert judge_one_liner(7, VANTRECK) == (None, "not text")
    line, reason = judge_one_liner("Studies diamond sensors", VANTRECK)
    assert line is None and reason is not None and "opens with" in reason


@pytest.mark.parametrize(
    "text",
    [
        "Working memory in prefrontal cortex",
        "Focused ultrasound to open the blood-brain barrier",
        "Interest rate pass-through to bank lending",
        "Exploration-exploitation trade-offs in foraging mice",
        "Concentration inequalities for random matrices",
        "Specialized ribosomes that translate select mRNAs",
        "Expert judgment and forecasting accuracy",
        "Study design for small clinical trials",
        "Research software for telescope pipelines",
    ],
)
def test_research_phrases_that_share_a_stem_with_an_opener_pass(text: str) -> None:
    assert check_one_liner(text, NEURO, NEURO_PROFILE) == text


def test_key_ignores_the_order_case_and_repeats_of_recent_works() -> None:
    a = replace(VANTRECK, recent_works=("NV thermometry", "Diamond NMR"))
    b = replace(VANTRECK, recent_works=("Diamond NMR", "nv thermometry ", "Diamond NMR"))
    assert one_liner_key(a, lab_profile()) == one_liner_key(b, lab_profile())


def test_an_empty_answer_keeps_a_still_valid_old_line() -> None:
    old = one_liner_key(VANTRECK, lab_profile(summary="Old summary."))
    cache = cache_for(VANTRECK, one_liner=DEFAULT_LINE, one_liner_key=old)
    _, out = write_one_liners(
        Fake({"Odile Vantreck": ""}), [VANTRECK], cache, budget=5, warnings=[]
    )
    assert out[VANTRECK.id].one_liner == DEFAULT_LINE
    assert out[VANTRECK.id].one_liner_key == one_liner_key(VANTRECK, lab_profile())


def test_a_refused_answer_keeps_a_still_valid_old_line() -> None:
    old = one_liner_key(VANTRECK, lab_profile(summary="Old summary."))
    cache = cache_for(VANTRECK, one_liner=DEFAULT_LINE, one_liner_key=old)
    runner = Fake({"Odile Vantreck": "Works on quantum sensing"})
    _, out = write_one_liners(runner, [VANTRECK], cache, budget=5, warnings=[])
    assert len(runner.prompts) == 2
    assert out[VANTRECK.id].one_liner == DEFAULT_LINE


def test_an_old_line_that_breaks_the_current_rules_is_not_kept() -> None:
    old = one_liner_key(VANTRECK, lab_profile(summary="Old summary."))
    cache = cache_for(VANTRECK, one_liner="Works on quantum sensing", one_liner_key=old)
    _, out = write_one_liners(
        Fake({"Odile Vantreck": ""}), [VANTRECK], cache, budget=5, warnings=[]
    )
    assert out[VANTRECK.id].one_liner is None
    assert out[VANTRECK.id].one_liner_key == one_liner_key(VANTRECK, lab_profile())


@pytest.mark.parametrize(
    "text",
    [
        "Diamond sensors; write to lab@uchicago.edu",
        "Diamond sensors, see https://example.org",
        "Diamond sensors at www.vantrecklab.org",
        "Diamond sensors, see bit.ly/abc",
        "Diamond sensors at vantrecklab.uchicago.edu/join",
        "Diamond sensors, call 773-555-0100",
        "Diamond sensors; apply by January",
        "Diamond sensors, email us for a spot",
        "Diamond sensors; contact us for openings",
        "Paid positions in diamond sensing",
        "Diamond sensor work with a stipend",
    ],
)
def test_contact_and_application_details_are_refused(text: str) -> None:
    line, reason = judge_one_liner(text, VANTRECK)
    assert line is None and reason is not None


@pytest.mark.parametrize(
    "text",
    ["Contact mechanics of soft robot grippers", "Unpaid care work and household labor"],
)
def test_contact_and_paid_as_research_words_pass(text: str) -> None:
    assert check_one_liner(text, VANTRECK) == text


def test_rules_keep_each_persons_data_to_that_person() -> None:
    runner = Fake()
    write_one_liners(runner, [VANTRECK], cache_for(VANTRECK), budget=5, warnings=[])
    assert "describes only that person" in runner.prompts[0]


def test_ion_channel_openings_pass() -> None:
    assert check_one_liner("Single ion channel openings in heart cells", VANTRECK) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Computational models and methods in neuroscience",
        "Mechanisms and systems of decision making",
        "Approaches to understanding neurobiology",
        "Novel approaches to thalamic recording",
    ],
)
def test_generic_scaffolding_words_and_novel_are_refused(text: str) -> None:
    assert check_one_liner(text, NEURO, NEURO_PROFILE) is None


@pytest.mark.parametrize(
    "text",
    [
        "The Victorian novel",
        "Novel coronavirus",
        "Paid family leave",
        "Hiring discrimination",
        "Email spam detection",
        "How firms apply AI",
        "Ethereum.org as a public good",
        "Studying abroad and language learning",
    ],
)
def test_topic_words_that_look_like_hype_or_contact_pass(text: str) -> None:
    assert check_one_liner(text, VANTRECK) == text


@pytest.mark.parametrize(
    "text",
    [
        "Diamond sensing; apply now",
        "Diamond sensing; e-mail me to join",
        "Diamond sensing, hiring undergrads",
        "Diamond sensing, hiring students this spring",
        "Novel methods for diamond sensing",
        "Paid internships in diamond sensing",
    ],
)
def test_application_and_hype_phrases_are_refused(text: str) -> None:
    assert check_one_liner(text, VANTRECK) is None


def _thin(name: str, works: list[str]) -> Opportunity:
    return replace(prof(name), recent_works=tuple(works))


def test_thin_people_get_a_line_from_recent_works_only_when_asked() -> None:
    thin = _thin(
        "Ailsa Leung", ["Diamond sensors for cells", "NV centres in bone", "Quantum probes"]
    )
    runner = Fake()
    items, cache = write_one_liners(runner, [thin], {}, budget=5, warnings=[])
    assert runner.prompts == [] and cache == {}
    items, cache = write_one_liners(runner, [thin], {}, budget=5, thin_min_works=2, warnings=[])
    assert len(runner.prompts) == 1
    assert cache[thin.id].one_liner == DEFAULT_LINE
    assert cache[thin.id].summary is None
    assert items[0].profile == cache[thin.id]


def test_too_little_data_is_left_empty_without_a_call() -> None:
    one = _thin("Bo Kim", ["A single paper"])
    none = _thin("Cy Roe", [])
    runner = Fake()
    _, cache = write_one_liners(runner, [one, none], {}, thin_min_works=2, warnings=[])
    assert runner.prompts == [] and cache == {}


def test_a_stub_profile_is_flagged_and_dated_by_the_run_not_a_sentinel() -> None:
    thin = replace(_thin("Ailsa Leung", ["a b c", "d e f"]), last_checked=date(2026, 12, 19))
    _, cache = write_one_liners(Fake(), [thin], {}, thin_min_works=2, warnings=[])
    assert cache[thin.id].stub is True
    assert cache[thin.id].checked == date(2026, 12, 19)


def test_a_person_listed_twice_is_asked_about_once() -> None:
    thin = _thin("Ailsa Leung", ["a b c", "d e f"])
    runner = Fake()
    write_one_liners(runner, [thin, thin], {}, thin_min_works=2, warnings=[])
    assert runner.prompts[0].count(thin.id) == 1


def test_a_line_written_by_another_model_is_written_again_once() -> None:
    key = one_liner_key(VANTRECK, lab_profile())
    cache = cache_for(
        VANTRECK, one_liner="Old line here", one_liner_key=key, one_liner_model="haiku"
    )
    runner = Fake({"Odile Vantreck": "New line about sensors"})
    log: list[str] = []
    _, out = write_one_liners(
        runner, [VANTRECK], cache, budget=10, warnings=[], model="claude-opus-5-6", log=log.append
    )
    assert len(runner.prompts) == 1 and out[VANTRECK.id].one_liner == "New line about sensors"
    assert out[VANTRECK.id].one_liner_key == key  # the key is the input; the model is apart
    assert out[VANTRECK.id].one_liner_model == "claude-opus-5-6"
    assert log == ["1 one-liners were written by another model; writing them again"]
    again = Fake()
    write_one_liners(again, [VANTRECK], out, budget=10, warnings=[], model="opus")
    assert again.prompts == []  # "opus" is claude-opus-5-6


def test_a_line_from_before_models_were_recorded_is_written_again_once() -> None:
    key = one_liner_key(VANTRECK, lab_profile())
    cache = cache_for(VANTRECK, one_liner="Old line here", one_liner_key=key)
    runner = Fake()
    write_one_liners(runner, [VANTRECK], cache, budget=10, warnings=[], model="claude-opus-5-6")
    assert len(runner.prompts) == 1


def test_without_a_named_model_the_recorded_model_is_ignored() -> None:
    key = one_liner_key(VANTRECK, lab_profile())
    cache = cache_for(
        VANTRECK, one_liner="Old line here", one_liner_key=key, one_liner_model="haiku"
    )
    runner = Fake()
    _, out = write_one_liners(runner, [VANTRECK], cache, budget=10, warnings=[])
    assert runner.prompts == [] and out == cache


@pytest.mark.parametrize("answer", ["", "Works on quantum sensing"])
def test_a_kept_old_line_keeps_the_model_that_wrote_it(answer: str) -> None:
    key = one_liner_key(VANTRECK, lab_profile())
    cache = cache_for(
        VANTRECK, one_liner=DEFAULT_LINE, one_liner_key=key, one_liner_model="claude-opus-5-6"
    )
    runner = Fake({"Odile Vantreck": answer})
    _, out = write_one_liners(runner, [VANTRECK], cache, budget=5, warnings=[], model="haiku")
    assert out[VANTRECK.id].one_liner == DEFAULT_LINE
    assert out[VANTRECK.id].one_liner_model == "claude-opus-5-6"  # not stamped as haiku's
    assert out[VANTRECK.id].one_liner_tried == "haiku"
    log: list[str] = []
    again = Fake({"Odile Vantreck": "Builds quantum sensors from trapped ions"})
    write_one_liners(again, [VANTRECK], out, budget=5, warnings=[], model="haiku", log=log.append)
    assert again.prompts == [] and log == []  # haiku had its one try: not sent every run
    other = Fake({"Odile Vantreck": "Builds quantum sensors from trapped ions"})
    write_one_liners(other, [VANTRECK], out, budget=5, warnings=[], model="sonnet")
    assert other.prompts  # another model still gets its try


def test_a_new_line_is_stamped_with_the_new_model() -> None:
    key = one_liner_key(VANTRECK, lab_profile())
    cache = cache_for(VANTRECK, one_liner=DEFAULT_LINE, one_liner_key=key, one_liner_model="opus")
    runner = Fake({"Odile Vantreck": "Builds quantum sensors from trapped ions"})
    _, out = write_one_liners(runner, [VANTRECK], cache, budget=5, warnings=[], model="haiku")
    assert out[VANTRECK.id].one_liner_model == "haiku"
    assert out[VANTRECK.id].one_liner_tried == "haiku"
