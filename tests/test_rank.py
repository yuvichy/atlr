from dataclasses import replace
from datetime import date
from pathlib import Path

from atelier.models import DeadlineKind, Opportunity, OppType, Status, make_id
from atelier.profile import Profile, load_profile
from atelier.rank import rank, score

TODAY = date(2026, 12, 16)

PROFILE = Profile(
    class_year=2028,
    citizenship="international",
    pay="paid",
    include_fields=("marine engineering", "geology", "sound design"),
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


def test_matching_field_outranks_nonmatching() -> None:
    good = opp(title="Good", fields=("Geology",))
    bad = opp(title="Bad", fields=("History",))
    ranked = rank([bad, good], PROFILE)
    assert [o.title for o in ranked] == ["Good", "Bad"]
    assert ranked[0].score > ranked[1].score


def test_excluded_field_is_maybe_not_dropped() -> None:
    bio = score(opp(fields=("Botany",)), PROFILE)
    assert bio.maybe is True
    assert bio.score < score(opp(fields=("Geology",)), PROFILE).score
    assert len(rank([opp(fields=("Botany",))], PROFILE)) == 1


def test_excluded_but_included_field_is_not_maybe() -> None:
    both = score(opp(fields=("Tourism", "Geology")), PROFILE)
    assert both.maybe is False
    assert both.score > 0.3


def test_restrictions_do_not_change_score() -> None:
    a = opp(fields=("Geology",))
    b = replace(a, restrictions=("juniors+", "US citizens only"))
    assert score(a, PROFILE).score == score(b, PROFILE).score


def test_paid_flag_does_not_change_score() -> None:
    a = opp(fields=("Geology",), paid=True)
    for paid in (False, None):
        assert score(replace(a, paid=paid), PROFILE).score == score(a, PROFILE).score


def test_rank_never_returns_fewer_items_than_input() -> None:
    items = [
        opp(title="A", fields=("Geology",)),
        opp(title="B", fields=("Botany",)),
        opp(title="C", fields=()),
        opp(title="D", fields=("Art",)),
    ]
    assert len(rank(items, PROFILE)) == len(items)
    assert rank([], PROFILE) == []


def test_why_match_names_the_matching_fields() -> None:
    out = score(opp(fields=("Marine Engineering", "Geology")), PROFILE)
    assert out.why_match == "Matches your interests: marine engineering, geology"


def test_why_match_for_no_match_is_silent() -> None:
    """D180, turned round: it said "", and every page repeated it."""
    out = score(opp(fields=("Art",)), PROFILE)
    assert out.why_match == ""
    assert out.maybe is False
    assert 0.0 <= out.score <= 1.0


def test_why_match_for_excluded() -> None:
    out = score(opp(fields=("Botany",)), PROFILE)
    assert "botany" in out.why_match
    assert "Matches" not in out.why_match


def test_title_and_recent_works_match() -> None:
    by_title = score(opp(title="Sound Design Fellowship"), PROFILE)
    assert "sound design" in by_title.why_match
    by_work = score(opp(recent_works=("A geology of qubits",)), PROFILE)
    assert "geology" in by_work.why_match


def test_word_boundary_matching() -> None:
    out = score(opp(fields=("Hydrogeologyish",)), PROFILE)
    assert out.why_match == ""


def test_recent_works_raise_lab_score_modestly() -> None:
    plain = opp(fields=("Geology",))
    busy = replace(
        plain,
        recent_works=("Geology of X", "More geology Y", "Geology Z"),
    )
    assert score(busy, PROFILE).score > score(plain, PROFILE).score
    assert score(busy, PROFILE).score - score(plain, PROFILE).score <= 0.15
    pos = replace(busy, type=OppType.POSITION)
    assert score(pos, PROFILE).score <= score(busy, PROFILE).score


def test_score_capped_at_one() -> None:
    o = opp(
        fields=("Geology", "Marine Engineering", "Sound Design"),
        recent_works=("geology",) * 10,
    )
    assert score(o, PROFILE).score <= 1.0


def test_empty_include_fields() -> None:
    p = replace(PROFILE, include_fields=())
    out = score(opp(fields=("Geology",)), p)
    assert out.score == 0.1
    assert out.why_match == ""


def test_score_does_not_mutate_input() -> None:
    o = opp(fields=("Geology",))
    score(o, PROFILE)
    assert o.score == 0.0 and o.why_match == ""


def test_ties_break_by_deadline_then_title() -> None:
    a = opp(title="B", fields=("Geology",), deadline=date(2027, 1, 5))
    b = opp(title="C", fields=("Geology",), deadline=date(2027, 1, 1))
    c = opp(title="A", fields=("Geology",), deadline=None)
    d = opp(title="Z", fields=("Geology",), deadline=None)
    ranked = rank([d, c, a, b], PROFILE)
    assert [o.title for o in ranked] == ["C", "B", "A", "Z"]


def test_short_terms_match_whole_words_only() -> None:
    p = replace(PROFILE, include_fields=("ai", "ml"))
    for title in ("Air Quality", "Aid Program", "Aircraft Lab", "MLOps Intern"):
        assert score(opp(title=title), p).why_match == ""


def test_short_terms_still_match_whole_words() -> None:
    p = replace(PROFILE, include_fields=("AI",))
    assert "ai" in score(opp(title="AI for science"), p).why_match
    assert "ai" in score(opp(fields=("ai",)), p).why_match


def test_plural_suffix_allowed() -> None:
    p = replace(PROFILE, include_fields=("fossil", "qubit"))
    assert "fossil" in score(opp(fields=("Fossils",)), p).why_match
    assert "qubit" in score(opp(title="Qubits and gates"), p).why_match
    assert score(opp(title="Fossilist"), p).why_match == ""


def test_example_profile_aliases_cover_common_titles() -> None:
    root = Path(__file__).resolve().parent.parent
    prof = load_profile(root / "profile.example.toml")
    no_match = score(opp(title="Medieval Art"), prof).score
    for name in (
        "Mathematics",
        "Applied Mathematics",
        "Geology",
        "Historical Linguistics",
        "Labor Economics",
        "Earth Science",
    ):
        for kw in ({"title": name}, {"fields": (name,)}):
            assert score(opp(**kw), prof).score > no_match, name
    assert score(opp(title="Radio Astronomy"), prof).maybe is True


def test_general_item_with_no_topical_match_scores_half() -> None:
    item = score(opp(title="College Summer Fellowship", general=True), PROFILE)
    assert item.score == 0.5
    assert item.why_match == "Open to all fields" and item.maybe is False


def test_general_score_ignores_restrictions_and_pay() -> None:
    plain = score(opp(title="Fellowship", general=True), PROFILE)
    restricted = score(
        opp(title="Fellowship", general=True, restrictions=("US citizens only",), paid=False),
        PROFILE,
    )
    assert plain.score == restricted.score == 0.5


def test_general_item_with_topical_match_scores_as_a_match() -> None:
    item = score(opp(title="Geology fellowship", general=True), PROFILE)
    assert item.score > 0.5 and item.why_match.startswith("Matches your interests")


def test_general_item_mentioning_an_excluded_field_still_scores_half() -> None:
    item = score(opp(title="Tourism and more fellowship", general=True), PROFILE)
    assert item.score == 0.5 and not item.maybe


def test_source_fields_make_posted_items_rankable() -> None:
    bare = score(opp(title="Fenwick Internship"), PROFILE)
    tagged = score(opp(title="Fenwick Internship", fields=("geology",)), PROFILE)
    assert tagged.score > bare.score


def test_unverified_people_sort_last_and_say_so() -> None:
    star = opp(title="Unverified star", fields=("Geology", "sound design"))
    star = replace(star, faculty_check="affiliation")
    kept = replace(opp(title="Tracked", fields=("Geology",)), faculty_check="tracked")
    listed = replace(opp(title="Listed", fields=("History",)), faculty_check="listed")
    plain = opp(title="Plain", fields=("History",))
    ranked = rank([star, kept, listed, plain], PROFILE)
    assert [o.title for o in ranked] == ["Listed", "Plain", "Unverified star", "Tracked"]
    assert ranked[2].why_match.startswith("Unverified: not in a UChicago faculty directory. ")
    assert ranked[2].score > ranked[0].score  # the fit itself is unchanged
    assert not ranked[0].why_match.startswith("Unverified")
    again = rank(ranked, PROFILE)
    assert again[2].why_match.count("Unverified") == 1
