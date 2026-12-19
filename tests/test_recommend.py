"""Recommendation levels (red: act this week, yellow: worth a look) and seeded applications."""

import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from atelier.catalogue import entry_id
from atelier.models import Assessment, DeadlineKind, Opportunity, OppType, Status, make_opportunity
from atelier.recommend import (
    STAGES,
    Application,
    Recommend,
    RecommendConfig,
    Topic,
    annotate,
    load_recommend,
)

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 19)

CONFIG = RecommendConfig(
    red_days=14,
    topics=(
        Topic("tides", ("tides", "moonlight", "spring tide")),
        Topic("looms", ("weaving", "loom design")),
        Topic("glaciers", ("ice cores",)),
    ),
    strong_topics=("tides", "looms"),
    strong_first_year=("yes",),
    yellow_categories=("travel",),
    avoid=("mineral", "tourism"),
)


def opp(
    title: str = "Fake Safety Fellowship",
    *,
    days: int | None = 5,
    kind: DeadlineKind = DeadlineKind.REAL,
    **kw: object,
) -> Opportunity:
    base = make_opportunity(
        type=OppType.POSITION,
        title=title,
        today=TODAY,
        id=str(kw.pop("id", title)),
        deadline=None if days is None else TODAY + timedelta(days=days),
        deadline_kind=kind if days is not None else DeadlineKind.NONE,
        source_urls=("https://x.example/p",),
    )
    defaults: dict[str, object] = {
        "category": "ai_safety",
        "first_year": "yes",
        "fields": ("tides",),
        "open_status": "open",
    }
    defaults.update(kw)
    return replace(base, **defaults)  # type: ignore[arg-type]


def rec(item: Opportunity, config: RecommendConfig = CONFIG) -> Opportunity:
    (out,) = annotate([item], Recommend(config, ()), TODAY, warnings=[])
    return out


# ---- levels -------------------------------------------------------------------------------


def test_a_strong_match_closing_within_the_window_is_red() -> None:
    out = rec(opp(days=14))
    assert out.rec_level == "red"
    assert out.rec_why == "tides · first-year eligible · closes Jan 2"


def test_a_strong_match_closing_later_is_yellow() -> None:
    out = rec(opp(days=15))
    assert out.rec_level == "yellow" and out.rec_why is not None
    assert out.rec_why.endswith("closes Jan 3")


def test_an_unconfirmed_date_is_marked_and_still_counts() -> None:
    out = rec(opp(days=3, kind=DeadlineKind.UNCONFIRMED, paid=True))
    assert out.rec_level == "red"
    assert out.rec_why == "tides · first-year eligible · funded · closes Dec 22?"


def test_today_counts_as_within_the_window() -> None:
    assert rec(opp(days=0)).rec_level == "red"


def test_a_weak_topic_match_is_yellow_even_when_soon() -> None:
    item = opp("Fake Ice School", fields=("ice cores",), category="other")
    out = rec(item)
    assert out.rec_level == "yellow" and out.rec_why is not None
    assert out.rec_why.startswith("glaciers")


def test_unclear_first_year_is_never_red() -> None:
    out = rec(opp(first_year="unclear"))
    assert out.rec_level == "yellow" and out.rec_why is not None
    assert "first-year: unclear" in out.rec_why


def test_a_worth_a_look_category_without_a_topic_is_yellow() -> None:
    out = rec(opp("Fake Travel Grant", fields=(), category="travel", days=None))
    assert out.rec_level == "yellow"
    assert out.rec_why == "funded travel · first-year eligible"


def test_rolling_entries_say_so() -> None:
    item = opp(days=None, open_status="rolling")
    assert rec(item).rec_why == "tides · first-year eligible · rolling"
    placeholder = opp(days=14, kind=DeadlineKind.PLACEHOLDER)
    out = rec(placeholder)
    assert out.rec_level == "yellow"  # a placeholder date is never "closing soon"
    assert out.rec_why == "tides · first-year eligible"


def test_events_say_when_they_happen() -> None:
    event = replace(opp(days=4), type=OppType.EVENT)
    assert rec(event).rec_why == "tides · first-year eligible · on Dec 23"


@pytest.mark.parametrize(
    "change",
    [
        {"first_year": "no"},
        {"open_status": "next_year"},
        {"open_status": "closed"},
        {"status": Status.PAST},
        {"status": Status.DISMISSED},
        {"fields": (), "category": "industry"},
        {"fields": ("tourism", "tides"), "title": "Fake"},  # a topic hit beats avoid
    ],
)
def test_no_recommendation(change: dict[str, object]) -> None:
    item = replace(opp(), **change)  # type: ignore[arg-type]
    expected = "yellow" if "tourism" in str(change.get("fields")) else None
    if expected:
        item = replace(item, deadline=TODAY + timedelta(days=30))
    assert rec(item).rec_level == expected


def test_avoided_topics_without_a_hit_are_not_recommended() -> None:
    item = opp("Mineral survey travel grant", fields=(), category="travel")
    assert rec(item).rec_level is None


def test_a_passed_deadline_is_not_closing_soon() -> None:
    assert rec(opp(days=-1)).rec_level == "yellow"


def test_people_are_never_recommended_here() -> None:
    lab = replace(opp(), type=OppType.LAB)
    assert rec(lab).rec_level is None


def test_items_without_catalogue_fields_are_matched_on_their_text() -> None:
    item = replace(opp("Moonlight reading group"), category=None, first_year=None, fields=())
    out = rec(item)
    assert out.rec_level == "yellow"  # first-year eligibility unknown: never red
    assert out.rec_why == "tides · closes Dec 24"


def test_matching_reads_the_description_and_ignores_partial_words() -> None:
    hit = replace(opp("Fake", fields=()), description="Mentored moonlight research")
    assert rec(hit).rec_level == "red"
    miss = replace(opp("Fake", fields=(), category="other"), description="moonlighting")
    assert rec(miss).rec_level is None


def test_disabled_recommendations_annotate_nothing() -> None:
    assert rec(opp(), replace(CONFIG, enabled=False)).rec_level is None


def test_empty_strong_topics_make_every_topic_strong() -> None:
    item = opp("Fake Ice School", fields=("ice cores",), category="other")
    assert rec(item, replace(CONFIG, strong_topics=())).rec_level == "red"


# ---- applications -------------------------------------------------------------------------


def test_chosen_applications_are_marked_with_stage_and_kit() -> None:
    quill = opp("QUILL", id=entry_id("quill-summer-2027"), days=36)
    app = Application("quill-summer-2027", "2027-01-24-quill.md", "not started")
    (out,) = annotate([quill], Recommend(CONFIG, (app,)), TODAY, warnings=[])
    assert out.application is True and out.stage == "not started"
    assert out.kit == "2027-01-24-quill.md"
    assert out.rec_level is None  # already in To do and not due within the window


def test_a_chosen_application_due_soon_is_red_whatever_its_fit() -> None:
    neurocomp = opp("Neurocomp", id=entry_id("neurocomp"), days=1, fields=(), category="other")
    app = Application("neurocomp", None, "working")
    (out,) = annotate([neurocomp], Recommend(CONFIG, (app,)), TODAY, warnings=[])
    assert out.rec_level == "red" and out.rec_why == "your application · closes Dec 20"
    assert out.kit is None and out.stage == "working"


def test_an_application_follows_its_item_through_a_merge() -> None:
    merged = replace(opp("QUILL", id="other"), former_ids=(entry_id("quill"),))
    app = Application("quill", None, "not started")
    (out,) = annotate([merged], Recommend(CONFIG, (app,)), TODAY, warnings=[])
    assert out.application is True


def test_a_chosen_entry_that_is_not_there_is_a_warning() -> None:
    warnings: list[str] = []
    app = Application("gone", None, "not started")
    annotate([opp()], Recommend(CONFIG, (app,)), TODAY, warnings=warnings)
    assert warnings == ["Chosen application 'gone' is not in the opportunity catalogue"]


# ---- the config file ----------------------------------------------------------------------


def test_the_example_config_loads_with_no_chosen_applications() -> None:
    loaded = load_recommend(ROOT / "recommend.example.toml")
    assert loaded.config.red_days == 14 and loaded.config.enabled
    assert {t.label for t in loaded.config.topics} >= {"ML ethics", "robotics", "quantum"}
    assert loaded.applications == ()


def test_a_minimal_config(tmp_path: Path) -> None:
    path = tmp_path / "recommend.toml"
    path.write_text("", encoding="utf-8")
    loaded = load_recommend(path)
    assert loaded == Recommend(RecommendConfig(), ())


def test_a_full_config(tmp_path: Path) -> None:
    path = tmp_path / "recommend.toml"
    path.write_text(
        """
[recommend]
enabled = false
red_days = 7
strong_topics = ["tides"]
strong_first_year = ["yes", "unclear"]
yellow_categories = ["travel"]
yellow_tiers = ["core"]
yellow_maybe_days = 30
yellow_days = 45
yellow_undated_first_year = ["yes"]
avoid = ["tourism"]

[recommend.topics]
"tides" = ["moonlight"]

[applications]
default_stage = "working"

[[applications.chosen]]
entry = "quill-summer-2027"
kit = "quill.md"

[[applications.chosen]]
entry = "sper-spring-2027"
stage = "submitted"
""",
        encoding="utf-8",
    )
    loaded = load_recommend(path)
    assert loaded.config == RecommendConfig(
        enabled=False,
        red_days=7,
        topics=(Topic("tides", ("moonlight",)),),
        strong_topics=("tides",),
        strong_first_year=("yes", "unclear"),
        yellow_categories=("travel",),
        avoid=("tourism",),
        yellow_tiers=("core",),
        yellow_maybe_days=30,
        yellow_days=45,
        yellow_undated_first_year=("yes",),
    )
    assert loaded.applications == (
        Application("quill-summer-2027", "quill.md", "working"),
        Application("sper-spring-2027", None, "submitted"),
    )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[recommend]\nred_days = -1\n", "red_days"),
        ("[recommend]\nred_days = true\n", "red_days"),
        ("[recommend]\nenabled = 1\n", "enabled"),
        ('[recommend]\nstrong_topics = "AI"\n', "strong_topics"),
        ('[recommend]\nstrong_topics = ["Nope"]\n', "strong_topics"),
        ('[recommend]\nyellow_categories = ["nope"]\n', "yellow_categories"),
        ('[recommend]\nstrong_first_year = ["maybe"]\n', "strong_first_year"),
        ('[recommend]\nyellow_tiers = ["off-topic"]\n', "yellow_tiers"),
        ('[recommend]\nyellow_tiers = "core"\n', "yellow_tiers"),
        ("[recommend]\nyellow_days = -1\n", "yellow_days"),
        ("[recommend]\nyellow_days = false\n", "yellow_days"),
        ('[recommend]\nyellow_undated_first_year = ["maybe"]\n', "yellow_undated_first_year"),
        ("[recommend]\nyellow_maybe_days = -1\n", "yellow_maybe_days"),
        ("[recommend]\nyellow_maybe_days = true\n", "yellow_maybe_days"),
        ('[recommend.topics]\n"AI" = "ai"\n', "topics"),
        ('[recommend.topics]\n"AI" = []\n', "topics"),
        ('recommend = "on"\n', "recommend"),
        ('[recommend]\ntopics = ["x"]\n', "topics"),
        ('applications = "x"\n', "applications"),
        ('[applications]\nchosen = "x"\n', "chosen"),
        ("[applications]\nchosen = [1]\n", "chosen"),
        ('[[applications.chosen]]\nentry = "Bad Slug"\n', "entry"),
        ('[[applications.chosen]]\nentry = "a"\nkit = "../secret.md"\n', "kit"),
        ('[[applications.chosen]]\nentry = "a"\nkit = "notes/a.md"\n', "kit"),
        ('[[applications.chosen]]\nentry = "a"\nkit = ".hidden.md"\n', "kit"),
        ('[[applications.chosen]]\nentry = "a"\nkit = "a.txt"\n', "kit"),
        ('[[applications.chosen]]\nentry = "a"\nstage = "done"\n', "stage"),
        ('[applications]\ndefault_stage = "done"\n', "default_stage"),
        ('[[applications.chosen]]\nentry = "a"\n[[applications.chosen]]\nentry = "a"\n', "twice"),
        ("not toml [", "recommend.toml"),
    ],
)
def test_bad_configs_are_refused(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "recommend.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_recommend(path)


def test_stages() -> None:
    assert STAGES == ("not started", "working", "submitted", "result")


# ---- yellow follows the fit tier ------------------------------------------------------------

TIERED = replace(CONFIG, red_days=3, yellow_tiers=("core",), yellow_maybe_days=21)


def tiered(tier: str | None, **kw: object) -> Opportunity:
    days = kw.pop("days", 30)
    assert days is None or isinstance(days, int)
    return rec(opp(days=days, fit_tier=tier, **kw), TIERED)


def test_a_core_item_is_yellow() -> None:
    assert tiered("core").rec_level == "yellow"


def test_an_off_topic_item_is_never_yellow() -> None:
    assert tiered("off-topic").rec_level is None
    assert tiered("off-topic", fields=("ice cores",)).rec_level is None
    allowing = replace(TIERED, yellow_tiers=("core", "maybe"))
    assert rec(opp(days=30, fit_tier="off-topic"), allowing).rec_level is None


def test_a_maybe_item_is_yellow_only_when_it_closes_soon() -> None:
    assert tiered("maybe", days=30).rec_level is None
    assert tiered("maybe", days=None).rec_level is None
    assert tiered("maybe", days=21).rec_level == "yellow"
    assert tiered("maybe", days=4).rec_level == "yellow"
    late = tiered("maybe", days=21, kind=DeadlineKind.PLACEHOLDER)
    assert late.rec_level is None  # a placeholder date is not a deadline


def test_a_tier_listed_in_yellow_tiers_needs_no_deadline() -> None:
    both = replace(TIERED, yellow_tiers=("core", "maybe"))
    assert rec(opp(days=None, fit_tier="maybe"), both).rec_level == "yellow"


def test_maybe_days_zero_means_never_for_a_maybe_item() -> None:
    never = replace(TIERED, yellow_maybe_days=0)
    assert rec(opp(days=4, fit_tier="maybe"), never).rec_level is None


def test_red_ignores_the_tier() -> None:
    assert tiered("maybe", days=3).rec_level == "red"
    assert tiered("off-topic", days=3).rec_level == "red"


def test_without_a_tier_the_old_rules_apply() -> None:
    assert tiered(None).rec_level == "yellow"
    travel = opp("Fake Travel Grant", fields=(), category="travel", days=None, fit_tier="maybe")
    assert rec(travel, TIERED).rec_level is None
    core_travel = replace(travel, fit_tier="core")
    assert rec(core_travel, TIERED).rec_level == "yellow"


# ---- yellow timing ----------------------------------------------------------------------------

TIMED = replace(TIERED, yellow_days=30, yellow_undated_first_year=("yes",))


def timed(days: int | None, tier: str | None = "core", **kw: object) -> Opportunity:
    return rec(opp(days=days, fit_tier=tier, **kw), TIMED)


def test_a_dated_item_is_yellow_only_within_yellow_days() -> None:
    assert timed(30).rec_level == "yellow"
    assert timed(31).rec_level is None
    assert timed(31, tier=None).rec_level is None  # also without a fit tier


def test_a_far_off_core_item_with_a_weak_topic_is_not_yellow_either() -> None:
    item = opp("Fake Ice School", fields=("ice cores",), category="other")
    far = replace(item, fit_tier="core", deadline=TODAY + timedelta(days=90))
    assert rec(far, TIMED).rec_level is None


def test_an_undated_item_needs_an_allowed_first_year_status() -> None:
    assert timed(None).rec_level == "yellow"
    assert timed(None, first_year="unclear").rec_level is None
    open_ended = replace(TIMED, yellow_undated_first_year=("yes", "unclear"))
    assert rec(opp(days=None, first_year="unclear", fit_tier="core"), open_ended).rec_level


def test_a_placeholder_date_counts_as_undated() -> None:
    held = timed(60, kind=DeadlineKind.PLACEHOLDER, first_year="unclear")
    assert held.rec_level is None


def test_zero_yellow_days_means_no_limit() -> None:
    assert rec(opp(days=300, fit_tier="core"), replace(TIMED, yellow_days=0)).rec_level


def test_core_needs_to_be_listed_too() -> None:
    only_maybe = replace(TIMED, yellow_tiers=("maybe",))
    assert rec(opp(days=20, fit_tier="core"), only_maybe).rec_level is None
    assert rec(opp(days=20, fit_tier="maybe"), only_maybe).rec_level == "yellow"


# ---- the exact deadline instant (assessment.deadline_at) ----------------------------------


@pytest.fixture
def new_york(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The machine's clock in New York, so a local day is a known one."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def at(item: Opportunity, instant: str) -> Opportunity:
    found = Assessment(
        open_score=3,
        open_label="unclear",
        open_reason="not stated",
        open_quote=None,
        open_by="code",
        provenance="page",
        confidence="high",
        funded=False,
        deadline_at=instant,
    )
    return replace(item, assessment=found)


def test_an_aoe_deadline_counts_to_the_next_local_morning(new_york: None) -> None:
    # Jan 2 23:59 AoE is Jan 3 6:59 AM in New York,
    # 15 days after TODAY, so outside the 14-day red window, and the why names Jan 3.
    item = at(opp(days=14), "2027-01-02T23:59:00-12:00")
    out = rec(item)
    assert out.rec_level == "yellow"
    assert out.rec_why is not None and out.rec_why.endswith("closes Jan 3")


def test_an_instant_earlier_in_the_day_keeps_its_local_day(new_york: None) -> None:
    item = at(opp(days=14), "2027-01-02T17:00:00+00:00")  # noon in New York
    out = rec(item)
    assert out.rec_level == "red"
    assert out.rec_why == "tides · first-year eligible · closes Jan 2"


def test_a_bad_instant_falls_back_to_the_deadline_day(new_york: None) -> None:
    assert rec(at(opp(days=14), "not a time")).rec_level == "red"


def test_the_postdoc_tier_ships_off_by_default() -> None:
    import tomllib

    example = ROOT / "recommend.example.toml"
    raw = tomllib.loads(example.read_text(encoding="utf-8"))
    assert raw["people"] == {"postdoc_tier": False, "postdoc_sources": []}
    assert load_recommend(example).config.enabled  # the extra table never breaks loading
