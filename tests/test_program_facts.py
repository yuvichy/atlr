"""The facts record of a program: the one schema, the check of an answer, and what a new answer
does to an older one. Every program, group and place here is invented."""

import json
from datetime import date
from typing import Any

import pytest

from atelier.program_facts import (
    MAX_AGE,
    NAMES,
    clean_record,
    due,
    facts_schema,
    interests_key,
    make_entry,
    merge,
    text_key,
    valid_entry,
)

TODAY = date(2026, 12, 22)
PAGE = "https://frostlab.example.org/summer"


def record(**facts: Any) -> dict[str, Any]:
    return clean_record({"id": "a" * 16, **facts})


def entry(by: str = "pages", key: str = "k", interests: str = "i", **facts: Any) -> dict[str, Any]:
    return make_entry(record(**facts), key=key, interests=interests, on=TODAY, by=by)


PLACE = {"online": False, "city": "Lima", "region": None, "country": "PE", "source": PAGE}
PRIZE = {"usd": 900, "words": "$900", "source": "record"}
TOPIC = {
    "words": "ice cores",
    "subjects": ["environment"],
    "interests": [{"name": "Ice", "how": "main"}],
    "source": "record",
}


# -- the schema ---------------------------------------------------------------------------------


def test_the_schema_names_every_fact_and_the_interests() -> None:
    schema = facts_schema({"Ice": ("pack ice", "glaciers"), "Kites": ()})
    assert schema["required"] == ["id", *NAMES]
    interests = schema["properties"]["topic"]["properties"]["interests"]
    assert interests["items"]["properties"]["name"] == {"enum": ["Ice", "Kites"]}
    assert interests["description"].endswith("What each name means: Ice: pack ice, glaciers")
    for name in NAMES:
        fact = schema["properties"][name]
        assert fact["type"] == ["object", "null"] and "source" in fact["required"]
    json.dumps(schema)


def test_without_interests_any_name_may_be_given() -> None:
    interests = facts_schema()["properties"]["topic"]["properties"]["interests"]
    assert "enum" not in interests["items"]["properties"]["name"]


# -- checking an answer --------------------------------------------------------------------------


def test_a_good_record_is_kept_and_the_facts_not_given_are_unknown() -> None:
    got = record(place=PLACE, prize=PRIZE, topic=TOPIC)
    assert got["place"]["city"] == "Lima" and got["place"]["quote"] is None
    assert got["prize"]["usd"] == 900
    assert got["topic"]["interests"] == [{"name": "Ice", "how": "main"}]
    assert got["who"] is None and set(got) == set(NAMES)


@pytest.mark.parametrize(
    "source",
    [None, 7, "", "somebody said so", "http://127.0.0.1/x", "ftp://x.example.org", "knowledge"],
)
def test_a_fact_without_a_real_source_is_unknown(source: object) -> None:
    problems: list[str] = []
    got = clean_record({"prize": {**PRIZE, "source": source}}, problems)
    assert got["prize"] is None and problems == ["prize: no source"]


def test_general_knowledge_answers_only_how_well_known_and_how_rare() -> None:
    organizer = {"name": "Frost Lab", "standing": "well_known", "source": "knowledge"}
    rare = {"value": True, "what": "pack ice", "source": "knowledge"}
    got = record(organizer=organizer, unusual=rare)
    assert got["organizer"]["standing"] == "well_known" and got["unusual"]["value"] is True


def test_wrong_values_are_unknown_and_a_fact_of_words_alone_is_nothing() -> None:
    problems: list[str] = []
    got = clean_record(
        {
            "place": {"online": "no", "city": 5, "region": " ", "country": "Peru", "source": PAGE},
            "size": {"admitted": True, "attending": -4, "percent": 12, "source": PAGE},
            "prize": {"usd": "a lot", "words": "a lot", "source": PAGE},
            "who": "everybody",
            "form": {"value": "party", "source": PAGE},
        },
        problems,
    )
    assert got["place"] is None and got["prize"] is None and got["form"] is None
    assert got["size"]["admitted"] is None and got["size"]["attending"] is None
    assert got["size"]["percent"] == 12
    assert sorted(problems) == [
        "form: nothing usable",
        "place: nothing usable",
        "prize: nothing usable",
        "who: no source",
    ]


def test_lists_keep_their_valid_entries_once_and_an_empty_one_means_none() -> None:
    who = {
        "levels": ["phd", "phd"],
        "countries": ["pe"],
        "schools": ["  North   College "],
        "groups": [],
        "source": PAGE,
    }
    got = record(who=who)["who"]
    assert got["levels"] == ["phd"] and got["years"] is None
    assert got["countries"] == ["PE"] and got["schools"] == ["North College"]
    assert got["groups"] == []
    topic = {"subjects": ["environment", "wizardry"], "interests": [], "source": "record"}
    assert record(topic=topic)["topic"]["subjects"] == ["environment"]
    half = {"subjects": ["environment"], "interests": [{"name": "Ice"}], "source": "record"}
    assert record(topic=half)["topic"]["interests"] is None


@pytest.mark.parametrize(
    ("part", "given"),
    [
        ("levels", ["undergraduates", "phd"]),
        ("years", [1, 9]),
        ("class_of", [2034, "2035"]),
        ("countries", ["USA", "CA"]),
        ("countries", [f"{a}{b}" for a in "ABCDE" for b in "ABCDEFGHI"]),
        ("schools", ["North College", 3]),
        ("groups", ["women", "wizards"]),
    ],
)
def test_a_list_of_who_may_apply_holds_as_a_whole_or_not_at_all(
    part: str, given: list[Any]
) -> None:
    """One entry that cannot be read must not narrow the list to the others."""
    problems: list[str] = []
    who = {"words": "keen people", "schools": [], "groups": [], part: given, "source": PAGE}
    got = clean_record({"who": who}, problems)["who"]
    assert got[part] is None and got["words"] == "keen people"
    assert problems == [f"who: {part} holds an entry that cannot be used, so it counts as unknown"]


def test_text_loses_its_addresses_and_is_cut() -> None:
    words = "see https://x.example.org or a@x.example.org " + "word " * 60
    got = record(prize={"usd": 5, "words": words, "source": PAGE})["prize"]["words"]
    assert "example" not in got and len(got) <= 90


@pytest.mark.parametrize("raw", [None, 3, "text", []])
def test_an_answer_that_is_no_object_is_all_unknown(raw: object) -> None:
    assert clean_record(raw) == dict.fromkeys(NAMES)


# -- the saved entry -----------------------------------------------------------------------------


def test_keys_follow_the_text_and_the_names_of_the_interests() -> None:
    assert text_key({"title": "A"}) != text_key({"title": "B"})
    assert interests_key(["Ice", "Kites"]) == interests_key(["kites", "ice"])
    assert interests_key(["Ice"]) != interests_key(["Kites"])


def test_a_program_is_due_when_its_text_or_your_interests_change_or_it_grows_old() -> None:
    saved = entry(prize=PRIZE)
    assert due(None, key="k", interests="i", today=TODAY)
    assert not due(saved, key="k", interests="i", today=TODAY)
    assert due(saved, key="other", interests="i", today=TODAY)
    assert due(saved, key="k", interests="other", today=TODAY)
    assert due(saved, key="k", interests="i", today=date(2027, 12, 22))


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"facts": 1},
        {**entry(), "key": 4},
        {**entry(), "on": "yesterday"},
        {**entry(), "facts": {"who": "x"}},
    ],
)
def test_a_broken_entry_is_not_valid(bad: object) -> None:
    assert not valid_entry(bad)


def test_the_rating_step_fills_only_what_the_pages_left_open() -> None:
    old = entry(prize=PRIZE)
    new = entry(by="rating", prize={**PRIZE, "usd": 1}, place=PLACE)
    got = merge(old, new)
    assert valid_entry(got) and got["by"] == "pages" and got["on"] == old["on"]
    assert got["facts"]["prize"]["usd"] == 900 and got["facts"]["place"]["city"] == "Lima"


def test_a_changed_text_renews_what_it_says_and_forgets_nothing() -> None:
    old = entry(prize=PRIZE, place=PLACE)
    got = merge(old, entry(by="rating", key="k2", prize={**PRIZE, "usd": 1}))
    assert got["facts"]["prize"]["usd"] == 1 and got["facts"]["place"]["city"] == "Lima"
    assert got["key"] == "k2"


def test_changed_interests_renew_only_the_topic() -> None:
    other = {**TOPIC, "interests": [{"name": "Kites", "how": "main"}]}
    old = entry(prize=PRIZE, topic=TOPIC)
    new = entry(by="rating", interests="i2", prize={**PRIZE, "usd": 1}, topic=other)
    got = merge(old, new)
    assert got["facts"]["topic"]["interests"][0]["name"] == "Kites"
    assert got["facts"]["prize"]["usd"] == 900


def test_an_older_answer_of_the_rating_step_or_an_expired_one_is_replaced() -> None:
    new = entry(by="rating", place=PLACE)
    assert merge(None, new) is new
    assert merge(entry(by="rating", prize=PRIZE), new) is new
    expired = {**entry(prize=PRIZE), "on": "2025-01-01"}
    assert (TODAY - date(2025, 1, 1)).days > MAX_AGE and merge(expired, new) is new
