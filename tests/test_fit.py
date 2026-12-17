"""The adjustable fit: ``[fit]`` in local/profile.toml and the pluggable scorer in rank.py."""

import re
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.models import DeadlineKind, Opportunity, OppType, Status, make_id
from atelier.profile import FIT_METHODS, FitConfig, Profile, load_profile
from atelier.rank import SCORERS, rank, score

TODAY = date(2026, 12, 16)
ROOT = Path(__file__).resolve().parent.parent

PROFILE = Profile(
    class_year=2028,
    citizenship="international",
    pay="paid",
    include_fields=("marine engineering", "geology", "sound design", "AI"),
    exclude_fields=("botany", "tourism"),
)


def opp(**kw: object) -> Opportunity:
    base = Opportunity(
        id=make_id("Lab A"),
        type=OppType.LAB,
        title="Lab A",
        source_urls=("https://a.example",),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        evidence_quote=None,
        fields=(),
        restrictions=(),
        paid=None,
        score=0.0,
        maybe=False,
        status=Status.ACTIVE,
        first_seen=TODAY,
        last_checked=TODAY,
        needs_login=False,
        new=False,
        contact_name=None,
        contact_url=None,
        contact_email=None,
        recent_works=(),
        why_match="",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


# ---- a frozen copy of the scorer as it was before the fit became adjustable ------------------


def _legacy_term_in(term: str, text: str) -> bool:
    words = term.lower().split()
    return bool(words) and all(re.search(rf"\b{re.escape(w)}(?:s|es)?\b", text) for w in words)


def _legacy_score(item: Opportunity, profile: Profile) -> Opportunity:
    text = " ".join((*item.fields, item.title, *item.recent_works)).lower()
    hits = [t.lower() for t in profile.include_fields if _legacy_term_in(t, text)]
    if hits:
        value = 0.5 + (1 - 0.5) * min(1.0, len(hits) / 3)
        if item.type is OppType.LAB:
            n_works = sum(
                any(_legacy_term_in(t, w.lower()) for t in profile.include_fields)
                for w in item.recent_works
            )
            value += min(0.1, 0.03 * n_works)
        return replace(
            item,
            score=min(1.0, value),
            maybe=False,
            why_match=f"Matches your interests: {', '.join(hits)}",
        )
    if item.general:
        return replace(item, score=0.5, maybe=False, why_match="Open to all fields")
    excluded = [t.lower() for t in profile.exclude_fields if _legacy_term_in(t, text)]
    if excluded:
        return replace(
            item,
            score=0.05,
            maybe=True,
            why_match=f"Mostly outside your interests ({', '.join(excluded)})",
        )
    return replace(item, score=0.1, maybe=False, why_match="")


def _corpus() -> list[Opportunity]:
    titles = ("Lab A", "Sound Design Fellowship", "Medieval Art", "AI for science", "Qubits")
    field_sets: tuple[tuple[str, ...], ...] = (
        (),
        ("Geology",),
        ("Botany",),
        ("Tourism", "Geology"),
        ("Marine Engineering", "Geology", "Sound Design"),
        ("History",),
    )
    works_sets: tuple[tuple[str, ...], ...] = (
        (),
        ("A geology of qubits",),
        ("Geology of X", "More geology Y", "Geology Z", "sound design W") * 3,
    )
    items: list[Opportunity] = []
    for title in titles:
        for fields in field_sets:
            for works in works_sets:
                for kind in (OppType.LAB, OppType.POSITION):
                    for general in (False, True):
                        items.append(
                            opp(
                                id=make_id(f"{title}{fields}{works}{kind}{general}"),
                                title=title,
                                fields=fields,
                                recent_works=works,
                                type=kind,
                                general=general,
                            )
                        )
    return items


def test_default_fit_is_byte_identical_to_the_previous_scorer() -> None:
    for item in _corpus():
        assert repr(score(item, PROFILE)) == repr(_legacy_score(item, PROFILE))


def test_default_rank_is_identical_to_the_previous_rank() -> None:
    corpus = _corpus()
    legacy = sorted(
        (_legacy_score(i, PROFILE) for i in corpus),
        key=lambda i: (-i.score, i.deadline is None, i.deadline or date.max, i.title),
    )
    ranked = rank(corpus, PROFILE)
    assert {i.faculty_status for i in ranked} <= {"core", None}  # no profiles: all core
    assert [replace(i, faculty_status=None) for i in ranked] == legacy


def test_example_profile_scores_identically_with_and_without_fit_table() -> None:
    example = load_profile(ROOT / "profile.example.toml")
    assert example.fit == FitConfig()
    for item in _corpus():
        assert repr(score(item, example)) == repr(_legacy_score(item, example))


# ---- loading [fit] -------------------------------------------------------------------------

HEAD = 'class_year = 1\ncitizenship = "x"\npay = "any"\ninclude_fields = ["geology", "AI"]\n'


def _load(tmp_path: Path, fit: str) -> Profile:
    p = tmp_path / "profile.toml"
    p.write_text(HEAD + fit)
    return load_profile(p)


def test_missing_fit_table_gives_defaults(tmp_path: Path) -> None:
    fit = _load(tmp_path, "").fit
    assert fit == FitConfig()
    assert (fit.method, fit.base_match, fit.full_match_terms) == ("keywords", 0.5, 3)
    assert (fit.works_bonus_per_hit, fit.works_bonus_cap) == (0.03, 0.1)
    assert (fit.no_match_score, fit.general_score, fit.excluded_score) == (0.1, 0.5, 0.05)
    assert fit.term_weights == {}


def test_fit_table_overrides_every_knob(tmp_path: Path) -> None:
    fit = _load(
        tmp_path,
        "[fit]\n"
        'method = "keywords"\nbase_match = 0.4\nfull_match_terms = 2\n'
        "works_bonus_per_hit = 0.05\nworks_bonus_cap = 0.2\nno_match_score = 0.2\n"
        "general_score = 0.3\nexcluded_score = 0\n"
        "[fit.term_weights]\ngeology = 2\nai = 0.5\n",
    ).fit
    assert fit == FitConfig(
        method="keywords",
        base_match=0.4,
        full_match_terms=2,
        works_bonus_per_hit=0.05,
        works_bonus_cap=0.2,
        no_match_score=0.2,
        general_score=0.3,
        excluded_score=0.0,
        term_weights={"geology": 2.0, "ai": 0.5},
    )


@pytest.mark.parametrize(
    ("fit", "message"),
    [
        ("fit = 3\n", "must be a table"),
        ('[fit]\nmethod = "ai"\n', "method"),
        ("[fit]\nmethod = 1\n", "method"),
        ("[fit]\nbase_match = 1.5\n", "base_match"),
        ('[fit]\nbase_match = "high"\n', "base_match"),
        ("[fit]\nbase_match = true\n", "base_match"),
        ("[fit]\nno_match_score = -0.1\n", "no_match_score"),
        ("[fit]\ngeneral_score = 2\n", "general_score"),
        ("[fit]\nexcluded_score = 1.01\n", "excluded_score"),
        ("[fit]\nworks_bonus_per_hit = -1\n", "works_bonus_per_hit"),
        ("[fit]\nworks_bonus_cap = 3\n", "works_bonus_cap"),
        ("[fit]\nfull_match_terms = 0\n", "full_match_terms"),
        ("[fit]\nfull_match_terms = 2.5\n", "full_match_terms"),
        ("[fit]\nfull_match_terms = true\n", "full_match_terms"),
        ("[fit]\nbase_mach = 0.4\n", "unknown"),
        ("[fit]\nterm_weights = 3\n", "term_weights"),
        ("[fit.term_weights]\ngeology = -1\n", "term_weights"),
        ('[fit.term_weights]\ngeology = "a lot"\n', "term_weights"),
        ("[fit.term_weights]\ngeology = true\n", "term_weights"),
        ("[fit.term_weights]\ngeology = inf\n", "term_weights"),  # TOML allows inf and nan
        ("[fit.term_weights]\ngeology = nan\n", "term_weights"),
        ("[fit]\nbase_match = nan\n", "base_match"),
        ("[fit]\nworks_bonus_cap = inf\n", "works_bonus_cap"),
        ("[fit.term_weights]\nhistory = 2\n", "not in include_fields"),
    ],
)
def test_bad_fit_settings_are_rejected(tmp_path: Path, fit: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _load(tmp_path, fit)


def test_term_weight_keys_are_case_insensitive(tmp_path: Path) -> None:
    fit = _load(tmp_path, '[fit.term_weights]\n"Geology" = 2\n').fit
    assert fit.term_weights == {"geology": 2.0}


def test_example_profile_documents_the_fit_table() -> None:
    text = (ROOT / "profile.example.toml").read_text()
    assert "[fit]" in text and 'method = "keywords"' in text


# ---- scoring with custom knobs -------------------------------------------------------------


def _with(**kw: object) -> Profile:
    return replace(PROFILE, fit=replace(FitConfig(), **kw))  # type: ignore[arg-type]


def test_custom_scores_for_no_match_general_and_excluded() -> None:
    p = _with(no_match_score=0.2, general_score=0.7, excluded_score=0.0)
    assert score(opp(fields=("Art",)), p).score == 0.2
    assert score(opp(title="Fellowship", general=True), p).score == 0.7
    assert score(opp(fields=("Botany",)), p).score == 0.0


def test_custom_base_match_and_full_match_terms() -> None:
    p = _with(base_match=0.2, full_match_terms=1)
    assert score(opp(type=OppType.POSITION, fields=("Geology",)), p).score == 1.0
    p = _with(base_match=0.2, full_match_terms=4)
    assert score(opp(type=OppType.POSITION, fields=("Geology",)), p).score == pytest.approx(0.4)


def test_custom_works_bonus() -> None:
    p = _with(works_bonus_per_hit=0.1, works_bonus_cap=0.15)
    one = opp(fields=("Geology",), recent_works=("geology a",))
    many = replace(one, recent_works=("geology a", "geology b", "geology c"))
    plain = score(opp(fields=("Geology",)), p).score
    assert score(one, p).score == pytest.approx(plain + 0.1)
    assert score(many, p).score == pytest.approx(plain + 0.15)


def test_term_weights_scale_each_hit() -> None:
    p = _with(term_weights={"geology": 3.0})
    heavy = score(opp(type=OppType.POSITION, fields=("Geology",)), p)
    assert heavy.score == 1.0  # one hit weighted 3 fills the three-term match
    light = score(opp(type=OppType.POSITION, fields=("AI",)), p)
    assert light.score == pytest.approx(0.5 + 0.5 / 3)  # unweighted terms count 1


def test_zero_weight_term_is_ignored() -> None:
    p = _with(term_weights={"geology": 0.0})
    out = score(opp(fields=("Geology",), recent_works=("geology a",)), p)
    assert out.why_match == "" and out.score == 0.1
    both = score(opp(fields=("Geology", "AI"), recent_works=("geology a",)), p)
    assert both.why_match == "Matches your interests: ai"
    assert both.score == pytest.approx(0.5 + 0.5 / 3)  # the geology work earns no bonus


def test_every_fit_method_has_a_scorer() -> None:
    assert set(SCORERS) == set(FIT_METHODS)


def test_rank_uses_the_profiles_fit_method(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake(items: list[Opportunity], profile: Profile) -> list[Opportunity]:
        calls.append(profile.fit.method)
        return [replace(i, score=0.9) for i in items]

    monkeypatch.setitem(SCORERS, "keywords", fake)
    out = rank([opp(), opp(title="B")], PROFILE)
    assert calls == ["keywords"] and [o.score for o in out] == [0.9, 0.9]
